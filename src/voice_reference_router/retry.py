"""Bounded local synthesizer orchestration. Engine and readback are injected; no network in this module."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import re
import unicodedata
from .evidence import adverse_findings, unresolved
import tempfile

from .core import choose, safe_path, scan_pcm
from .output_audit import audit_output

MAX_ATTEMPTS = 2
RETRYABLE_SIGNAL_REJECTS = {"sustained_full_scale","little_audible_signal","too_short"}

@dataclass(frozen=True)
class RenderRequest:
    attempt: int
    role: str
    language: str
    text: str
    reference_path: Path
    reference_text: str
    reference_pcm_sha256: str
    output_path: Path

def reading_key(text):
    """Ignore ordinary separators, retain spoken symbols and numeric punctuation."""
    text=unicodedata.normalize("NFC",text).casefold()
    # Preserve word boundaries, decimal separators, minus signs and leading decimals.
    text=" ".join(text.split())
    text=re.sub(r"(?<!\d)[.,．，:：](?!\s*\d)", "", text)
    return re.sub(r"[。、!?！？…;；「」『』“”]", "", text).strip()

def _readback(answer, expected, pcm_sha256, *, role=None, language=None, digest=None):
    # Exact normalized reads can clear a transcript check; a different ASR string
    # alone is not proof of a misreading and must not start another synthesis.
    if not isinstance(answer, dict):
        raise ValueError("readback callback must return a dictionary")
    norm=reading_key
    if "pcm_sha256" in answer and answer["pcm_sha256"]!=pcm_sha256:
        raise ValueError("readback PCM mismatch")
    if any(x is not None and answer.get(k,x)!=x for k,x in
           (("role",role),("language",language),("source_sha256",digest))):
        return "uncertain"
    if unresolved(answer) or adverse_findings(answer):
        return "uncertain"
    s, evidence, heard = answer.get("status"),answer.get("evidence"),answer.get("text")
    if s == "transcribed":
        if not isinstance(heard,str):
            raise ValueError("readback callback must return transcript text")
        want=norm(expected)
        return "normalized_exact" if want and norm(heard)==want else "uncertain"
    if s == "verified_match":
        source=answer.get("source")
        if (not pcm_sha256 or answer.get("pcm_sha256")!=pcm_sha256 or not isinstance(source,str) or not source.strip()
                or not isinstance(evidence,str) or not evidence.strip()):
            raise ValueError("engine match needs source, evidence and binding to this output PCM")
        if "text" in answer and (not isinstance(heard,str) or not norm(expected) or norm(heard)!=norm(expected)):
            return "uncertain"
        return "engine_match"
    if s == "confirmed_mismatch":
        if not isinstance(evidence, str) or not evidence.strip() or (heard is not None and
                (not isinstance(heard,str) or norm(heard)==norm(expected))):
            raise ValueError("confirmed mismatch needs explicit, noncontradictory evidence")
        return "confirmed_mismatch"
    if s in ("not_run","uncertain"):
        return s
    raise ValueError("unsupported readback evidence")

def _ranked(index, role, language, text, *, root, tone, strict_review, context):
    plan = choose(index,role,language,text,tone,root=root,top=20,strict_review=strict_review,context=context)
    # The manifest defines identity. Require both the requested namespace and a
    # stable original-PCM reference; do not accept an alternate supplied by the engine.
    rows = index["assets"]
    all_hashes = {a["quality"].get("pcm_sha256") for a in rows}
    candidates=[]
    for c in plan["candidates"]:
        h = c["pcm_sha256"]
        if c["role"] != role or c["language"] != language or not isinstance(h,str) or not re.fullmatch(r"[a-f0-9]{64}",h):
            continue
        owners = [a for a in rows if a["path"] == c["path"] or a["quality"].get("pcm_sha256") == h]
        if any(a["role"] != role or a["language"] != language for a in owners):
            continue
        matches = [a for a in owners if a["path"] == c["path"] and a["quality"].get("pcm_sha256") == h]
        if len(matches) == 1:
            candidates.append((c, matches[0]["source_sha256"]))
    return plan, candidates, all_hashes

def render_with_retry(index, role, language, text, *, root, render, output_dir,
                      readback=None, listener=None, require_readback=True, require_listener=False,
                      tone=None, strict_review=False, context=None, spectral=False):
    """Call render(RenderRequest) locally, reusing the existing output-audit gate.

    render writes request.output_path once. A readback callback has signature
    readback(request, technical_metrics) and returns status 'transcribed' with
    text, 'uncertain', 'not_run', 'verified_match' with a PCM-bound
    engine receipt, or 'confirmed_mismatch' with explicit evidence.
    listener(request, technical_metrics) returns a list of normal audit rows
    referencing the observed generated PCM, not the input reference PCM.
    """
    plan, candidates, all_refs = _ranked(index,role,language,text,root=root,tone=tone,
                                        strict_review=strict_review,context=context)
    report=dict(schema_version=1,policy="same-identity-positive-defect-once",max_attempts=MAX_ATTEMPTS,
                role=role,language=language,selection_status=plan["status"],attempts=[],selected_output=None,
                require_readback=bool(require_readback),require_listener=bool(require_listener))
    def finish(status, reason):
        return {**report,"status":status,"reason":reason,"approved_for_release":False}
    if not candidates:
        return finish("no_reference","no_eligible_same_role_language_reference")
    if (require_readback and readback is None or require_listener and listener is None):
        return finish("needs_review","required_verification_callback_missing")
    # User controls where outputs are kept. Individual names are owned by this
    # transaction and never overwrite engine outputs or index/source files.
    folder=Path(tempfile.mkdtemp(prefix="vr-attempts-",dir=Path(output_dir).resolve()))
    used_refs=set()
    used_outputs=set()
    for number in (1,2):
        if number == 1:
            picked=candidates[0]
        else:
            picked=next((x for x in candidates if x[0]["pcm_sha256"] not in used_refs),None)
        if picked is None:
            return finish("stopped","no_distinct_same_role_language_reference")
        c, expected_sha = picked
        h=c["pcm_sha256"]
        # Pin to exact validated bytes before calling the engine. A changed path
        # never silently triggers another synthesis.
        try:
            source=safe_path(root,c["path"]).read_bytes()
        except (ValueError,OSError):
            return finish("stopped","reference_unavailable")
        if sha256(source).hexdigest() != expected_sha:
            return finish("stopped","reference_changed")
        ref=folder/f"input-{number}.wav"
        out=folder/f"output-{number}.wav"
        try:
            with ref.open("xb") as f: f.write(source)
            if scan_pcm(ref)["pcm_sha256"] != h:
                return finish("stopped","reference_pcm_mismatch")
            req=RenderRequest(number,role,language,text,ref,c["reference_text"],h,out)
            attempt={"attempt":number,"reference":c,"output":str(out),"readback":"not_run","audit":None}
            report["attempts"].append(attempt)
            used_refs.add(h)
            try: render(req)
            except Exception as error:
                attempt["fault"]=type(error).__name__
                return finish("stopped","engine_error_not_a_verified_defect")
        finally:
            ref.unlink(missing_ok=True)
        if out.is_symlink() or not out.is_file():
            return finish("stopped","render_output_missing_or_unsafe")
        metrics=scan_pcm(out,spectral=spectral)
        audio_hash=metrics.get("pcm_sha256")
        attempt["technical"]=metrics
        if audio_hash and (audio_hash in used_outputs or audio_hash in all_refs):
            attempt["fault"]="reused_output_pcm"
            return finish("stopped","reused_output_pcm")
        if audio_hash:
            used_outputs.add(audio_hash)
        output_digest=sha256(out.read_bytes()).hexdigest()
        rb="not_run";decisions=[]
        try:
            if metrics["state"]!="reject":
                if readback is not None:
                    observation=readback(req,deepcopy(metrics))
                    rb=_readback(observation,text,audio_hash,role=role,language=language,digest=output_digest)
                    attempt["readback"]=rb
                    if rb=="engine_match":
                        attempt["engine_readback"]={k:observation[k] for k in ("source","evidence","pcm_sha256")}
                    if rb=="confirmed_mismatch":
                        attempt["readback_evidence"]=observation["evidence"]
                if listener is not None:
                    decisions=listener(req,deepcopy(metrics))
            attempt["audit"]=audit_output(metrics,rb,decisions,role=role,language=language,
                                          require_readback=require_readback,require_listener=require_listener,
                                          expected_text=text,recording=out,output_digest=output_digest)
            # A callback must not replace the verified output while judging it.
            if audio_hash and (out.is_symlink() or sha256(out.read_bytes()).hexdigest()!=output_digest
                               or scan_pcm(out)["pcm_sha256"] != audio_hash):
                return finish("stopped","render_output_changed_during_audit")
        except Exception as error:
            attempt["fault"]=type(error).__name__
            return finish("stopped","invalid_or_unavailable_verification_evidence")
        gate=attempt["audit"]
        if gate["gate"]=="pass_configured_checks":
            report["selected_output"]=str(out)
            return finish("passed","passed_configured_checks_only")

        if any(b.startswith(("word_", "protected:", "duplicate_or_invalid_word", "unbound_word",
                             "invalid_word")) for b in gate["blocks"]) and metrics["state"]!="reject":
            return finish("needs_review","direct_review_required")
        hard_codes={i["code"] for i in metrics["issues"] if i["severity"]=="reject"}
        # A corrupt container or unknown format is an engine/transport fault,
        # not evidence that another reference will help.
        if metrics["state"]=="reject" and (not audio_hash or not hard_codes or hard_codes-RETRYABLE_SIGNAL_REJECTS):
            return finish("stopped","render_format_or_unverified_signal_fault")
        verified_defect=metrics["state"]=="reject" or (rb=="confirmed_mismatch" and not any(
            b.startswith("listener_") for b in gate["blocks"]))
        if number==MAX_ATTEMPTS:
            return finish("stopped","retry_verification_did_not_pass")
        if not verified_defect:
            return finish("needs_review","no_confirmed_retry_trigger")
    raise AssertionError("unreachable attempt state")
