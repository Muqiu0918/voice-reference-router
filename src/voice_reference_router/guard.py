"""Opt-in local whole-utterance review. The host authenticates reviewers and engine.
No score, match, exception, timeout, diagnostic or retry authorizes playback.
"""
from __future__ import annotations
import json
import re
import secrets
import wave
from copy import deepcopy
from datetime import datetime, timezone
from hashlib import sha256
from pathlib import Path

from . import core
from .pronunciation import listening_blocks
from ._protected import BLOCKED, TRIMMED
from .evidence import OUTPUT_DOMAINS, chronology, reviewer_id, window, span_ok, unresolved, adverse_findings
from .priority import priority_output_review, validate_priority_target, METHODS
from .retry import reading_key, _readback
from .universal import EngineSpec

GATES = ("binding", "attitude", "reading", "voice", "artifact", "natural")
AUDIBLE = ("reading", "voice", "burst", "mechanical", "natural")
HEX = re.compile("[0-9a-f]{64}")
ISSUES = {"reading": "reading", "burst": "artifact", "mechanical": "artifact", "voice": "voice"}


def _id(value):
    data = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(data.encode()).hexdigest()


def _text(x):
    return isinstance(x, str) and bool(x.strip())


def _require(condition, code):
    if not condition:
        raise ValueError(code)


def _utc():
    return datetime.now(timezone.utc)


def _time(s):
    dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
    _require(dt.utcoffset() == timezone.utc.utcoffset(None), "utc_required")
    return dt


def _core_id(path):
    with wave.open(str(path),"rb") as w:
        data=w.readframes(w.getnframes())
        width=2*w.getnchannels()
    first=(len(data)-len(data.lstrip(b"\0")))//width*width
    last=len(data)-(len(data)-len(data.rstrip(b"\0")))//width*width
    return sha256(data[first:last]).hexdigest()


def veto_reason(path):
    """Raw PCM survives renaming, metadata edits and harmless rewrapping."""
    p = Path(path)
    if p.is_symlink() or not p.is_file():
        return "unavailable"
    try:
        with wave.open(str(p), "rb") as w:
            n = w.getnframes()
            if w.getsampwidth() != 2 or w.getnchannels() not in (1, 2) or not (
                8000 <= w.getframerate() <= 96000 and 0 < n <= core.MAX_SECONDS * w.getframerate()
            ):
                return "unsupported_pcm"
            data = w.readframes(n)
            if len(data) != n * 2 * w.getnchannels():
                return "truncated_pcm"
            exact = BLOCKED.get(sha256(data).hexdigest())
            if exact:
                return exact
            # Preserve sample boundaries, discard only digital zero frames.
            width = 2 * w.getnchannels()
            first = (len(data)-len(data.lstrip(b"\0"))) // width * width
            last = len(data) - (len(data)-len(data.rstrip(b"\0"))) // width * width
            return TRIMMED.get(sha256(data[first:last]).hexdigest())
    except (OSError, EOFError, wave.Error, ValueError):
        return "unreadable_pcm"


def length_hint(engine, language, semantic_steps, expected_kana):
    """Only for the local GPT-SoVITS Japanese 40-ms profile, normalized kana supplied by host."""
    if (engine, language) != ("gpt-sovits-40ms", "ja"):
        return "NOT_APPLICABLE"
    if type(semantic_steps) is not int or semantic_steps < 0 or not _text(expected_kana):
        return "UNKNOWN"
    return "HOLD_short" if semantic_steps < len(expected_kana) else "NO_SIGNAL"


def transcript_hint(expected, heard):
    """Never drop interjections, ruby, or symbols to turn a discrepancy into an exact read."""
    if not _text(heard) or not _text(expected):
        return "missing"
    if reading_key(heard) == reading_key(expected) and reading_key(expected):
        return "surface_match"
    if re.search(r"[一-龯][（(][ぁ-ゖァ-ヺー]+[）)]", heard + expected):
        return "reading_annotation"
    if re.search("ふふ|あは|笑い|笑声|笑う|[（(]笑[）)]", heard + expected):
        return "laughter"
    if re.search("吸気|息継ぎ|呼吸|气口|吸气|吐息|[（(]息[）)]", heard + expected):
        return "breath"
    particle = r"(?:^|[、。！？…,.!?「『\s])(?:あ[ーあっ]?|ん|えっ|エッ|え|えっと|うん|ふっ|うっ|うーん|あの|ええ|えーと|いや|あら)(?=$|[、。！？…,.!?」』\s])"
    if re.search(particle,heard) or re.search(particle,expected):
        return "interjection"
    return "possible_reading_or_omission"


def request(spec, target, *, model, seed, attempt=0, reference=None):
    """Host creates an independent request before rendering, never from a returned WAV."""
    _require(isinstance(spec, EngineSpec) and _text(model), "missing_engine")
    validate_priority_target(target, spec.role, spec.language, target["text"])
    _require(target["text"] in target["context"] and any(
        s.strip() != target["text"].strip() for s in target["context"]
    ), "whole_text_and_context_required")
    _require(target["intensity"] is not None and target["allow_calm_fallback"] is False, "exact_target_required")
    _require(type(seed) is int and 0 <= seed < 2**32 and type(attempt) is int and 0 <= attempt <= 2, "invalid_attempt")
    if spec.mode.startswith("reference"):
        _require(isinstance(reference, dict) and reference.get("context_sha256") == target["context_sha256"]
                 and (reference.get("role"), reference.get("language")) == (spec.role, spec.language)
                 and reference.get("priority_disposition") == "exact_source_candidate"
                 and reference.get("label") == target["emotion"] and _text(reference.get("reference_text"))
                 and all(HEX.fullmatch(reference[k]) for k in ("source_sha256", "pcm_sha256")), "reference_not_bound")
    else:
        _require(reference is None, "unexpected_reference")
    _require(not attempt or spec.allow_retry, "unauthorized_attempt")
    return dict(allow_retry=spec.allow_retry, engine=spec.name, mode=spec.mode, model=model, voice_id=spec.voice_id, role=spec.role,
                language=spec.language, text=target["text"], context_sha256=target["context_sha256"],
                seed=seed, attempt=attempt, request_id=secrets.token_hex(16), issued_utc=_utc().isoformat(),
                reference=None if reference is None else {k:reference[k] for k in
                    ("source_sha256","pcm_sha256","reference_text")})


def _valid_ticket(t):
    _require(set(t)=={"engine","mode","role","language","voice_id","request_id","issued_utc","attempt",
                      "allow_retry","text","context_sha256","model","seed","reference"}, "invalid_ticket_shape")
    spec=EngineSpec(t["engine"],t["mode"],t["role"],t["language"],t["voice_id"],t["allow_retry"])
    _require(type(t["seed"]) is int and 0<=t["seed"]<2**32 and _text(t["model"]) and _text(t["text"])
             and re.fullmatch("[0-9a-f]{32}",t["request_id"]) and HEX.fullmatch(t["context_sha256"])
             and type(t["attempt"]) is int and 0<=t["attempt"]<=2 and (spec.allow_retry or t["attempt"]==0),
             "incomplete_ticket")
    _time(t["issued_utc"])
    ref=t["reference"]
    if spec.mode.startswith("voice_"):
        _require(ref is None, "unexpected_reference")
    else:
        _require(isinstance(ref,dict) and set(ref)=={"pcm_sha256","source_sha256","reference_text"}
                 and _text(ref["reference_text"]) and HEX.fullmatch(ref["pcm_sha256"]) and HEX.fullmatch(ref["source_sha256"]),
                 "missing_source_identity")


def binding(path, ticket):
    """Construct a binding for an engine that actually honored ticket. Host must check engine output."""
    p = Path(path)
    _valid_ticket(ticket)
    why = veto_reason(p)
    _require(why is None, why)
    digest = sha256(p.read_bytes()).hexdigest()
    tech = core.scan_pcm(p)
    _require(tech["state"] == "pass_basic" and tech.get("pcm_sha256"), "technical_review")
    if ticket["reference"]:
        _require(tech["pcm_sha256"]!=ticket["reference"]["pcm_sha256"] and
                 digest!=ticket["reference"]["source_sha256"],"source_echo")
    return dict(request=deepcopy(ticket), source_sha256=digest, pcm_sha256=tech["pcm_sha256"])


def _hold(reason):
    return dict(status="HOLD", blocks=[reason], gates={k:"UNKNOWN" for k in GATES},
                retryable=False, approved_for_release=False)


def _review(path, ticket, target, envelope, now, max_age_s):
    p = Path(path)
    bound = binding(p, ticket)
    _require(_id(bound) == _id(envelope["binding"]), "stale_or_misbound_output")
    validate_priority_target(target, ticket["role"], ticket["language"], ticket["text"])
    _require(ticket["context_sha256"] == target["context_sha256"] and target["intensity"] is not None
             and not target["allow_calm_fallback"], "wrong_target")
    _require(type(ticket["attempt"]) is int and 0<=ticket["attempt"]<=2
             and _text(ticket["request_id"]) and _text(ticket["model"])
             and type(ticket["allow_retry"]) is bool and ticket["text"] in target["context"]
             and any(x.strip()!=ticket["text"].strip() for x in target["context"]), "invalid_ticket")
    issued = _time(ticket["issued_utc"])
    _require(type(max_age_s) is int and 0 <= (now-issued).total_seconds() <= max_age_s, "expired_request")
    _require(all(envelope.get(k,ticket[k])==ticket[k] for k in
                 ("model","engine","text","context_sha256","role","language","seed","attempt","request_id")),
             "wrong_top_level_binding")
    _require(envelope.get("domain","output") in OUTPUT_DOMAINS and envelope.get("status","confirmed")=="confirmed",
             "conflicting_envelope")
    _require(envelope.get("whole_utterance") is True and envelope.get("human_rejected") is False,
             "missing_final_utterance_or_veto")
    _require(not unresolved(envelope) and not adverse_findings(envelope), "conflicting_verdict")
    blind, context = envelope["blind"], envelope["context"]
    _require(isinstance(blind,list) and isinstance(context,list) and len(blind)==len(context)==2
             and chronology(blind,context)=="ordered", "two_ordered_reviews_required")
    duration = core.scan_pcm(p)["seconds"]
    bid = _id(bound)
    def linked(r):
        _require(r["binding_sha256"] == bid and all(r[k]==v for k,v in (
            ("role",ticket["role"]),("language",ticket["language"]),
            ("source_sha256",bound["source_sha256"]),("pcm_sha256",bound["pcm_sha256"]))),
            "wrong_receipt_binding")
        _require(r.get("domain","output") in OUTPUT_DOMAINS and not r.get("recheck26_flags")
                 and r.get("onset_human_rejected",False) is False, "wrong_domain_or_conflict")
        if r is not envelope.get("readback") and r is not envelope.get("voice"):
            _require(r.get("status","confirmed") in ("pass","confirmed"), "unconfirmed_receipt")
        _require(all(r.get("target_"+k,target[k])==target[k] for k in
                     ("context_sha256","role","language","intent","emotion","intensity","text")) and
                 r.get("intent",target["intent"])==target["intent"] and
                 r.get("context",target["context"])==target["context"], "contradictory_target")
        if r is not envelope["readback"]:
            _require(r.get("text",target["text"])==target["text"], "conflicting_text")
        for item in r.get("checks",{}).values():
            if isinstance(item,dict):
                _require(item.get("status","pass") in ("pass","confirmed") and
                         not item.get("recheck26_flags") and item.get("onset_human_rejected",False) is False,
                         "conflicting_axis")
        interval=window(r)
        _require(interval and issued<=interval[0]<interval[1]<=now, "stale_receipt")
        _require(r.get("whole_utterance",True) is True and
                 ("context_sha256" not in r or r["context_sha256"]==target["context_sha256"]),
                 "partial_or_wrong_target")
        _require(not unresolved(r) and not adverse_findings(r,duration), "unresolved_or_vetoed_receipt")
    for r in blind+context:
        linked(r)
        _require(window(r) and window(r)[0] >= issued and _text(r["heard"]), "missing_hearing")
    _require(len({reviewer_id(r) for r in blind+context}) == 4 and
             len({r["review_record_sha256"] for r in blind+context}) == 4, "reused_review")
    _require(all(r.get("target_hidden") is True and r.get("transcript_hidden") is True and "context_sha256" not in r for r in blind)
             and all(r.get("target_hidden") is False and r.get("transcript_hidden",False) is False and r.get("context_sha256")==target["context_sha256"]
                     for r in context), "wrong_review_stage")
    perf = priority_output_review(p,target=target,blind_reviews=blind,context_reviews=context)
    blocks = {gate:[] for gate in GATES}
    # Only contextual listeners see the script. Keep the blind task blind.
    for r in context:
        blocks["reading"].extend(listening_blocks(ticket["text"],ticket["language"],r,duration))
    if perf["disposition"] != "exact_context_pass":
        blocks["attitude"].append(perf["reason"])
    if any(r.get("heard_intent") != target["intent"] for r in blind+context):
        blocks["attitude"].append("blind_intent")
    rb, voice = envelope["readback"], envelope["voice"]
    for r in (rb,voice):
        linked(r)
        _require(_text(r.get("source")) and _text(r.get("evidence")), "missing_provenance")
    read = _readback(rb, ticket["text"], bound["pcm_sha256"], role=ticket["role"],
                     language=ticket["language"],digest=bound["source_sha256"])
    if read not in ("normalized_exact","engine_match"):
        blocks["reading"].append("readback_"+read)
    hints = [transcript_hint(ticket["text"], r["heard"]) for r in blind]
    if any(s!="surface_match" for s in hints):
        blocks["reading"].append("blind_transcript")
    context_hints = [transcript_hint(ticket["text"],r["heard"]) for r in context]
    if any(h!="surface_match" for h in context_hints):
        blocks["reading"].append("context_transcript")
    if voice["status"] != "no_cue":
        blocks["voice"].append("voice_unresolved")
    for r in blind+context:
        q=r["audible"]
        _require(isinstance(q,dict) and set(q)==set(AUDIBLE), "incomplete_audio_axes")
        for name in AUDIBLE:
            if q[name]!="pass":
                blocks[ISSUES.get(name,name)].append(name+"_"+str(q[name]))
        for event in r.get("observations",[]):
            _require(set(event)=={"kind","start","end","evidence"} and _text(event["evidence"]) and
                     span_ok(event["start"],event["end"],duration), "invalid_event")
            if event["kind"] not in ("natural_breath","natural_pause","natural_laugh","natural_fricative"):
                blocks["artifact"].append("review_event")
    hint = length_hint(ticket["engine"], ticket["language"], envelope.get("semantic_steps"),
                       envelope.get("expected_kana"))
    if hint=="HOLD_short":
        blocks["reading"].append("short_sequence")
    failed=[k for k,v in blocks.items() if v]
    # A retry needs timed independent agreement and separate confirmation. Unknown is never a fault.
    retry=False
    confirm=envelope.get("confirmation")
    if confirm is not None:
        linked(confirm)
        k=confirm["kind"]
        _require(k in ISSUES and confirm["method"] in METHODS and confirm["review_state"]=="confirmed"
                 and _text(confirm["reviewer"]) and _text(confirm["evidence"])
                 and reviewer_id(confirm) not in {reviewer_id(r) for r in blind+context}
                 and window(confirm)[0]>=max(window(r)[1]for r in context)
                 and HEX.fullmatch(confirm["review_record_sha256"]) and _text(confirm["review_record_id"])
                 and confirm["review_record_sha256"] not in {r["review_record_sha256"] for r in context+blind}
                 and span_ok(confirm["start"],confirm["end"],duration), "invalid_confirmation")
        reports=[r.get("fault")for r in context]+[r["fault"] for r in blind if "fault" in r]
        matching=all(isinstance(e,dict)and set(e)=={"kind","start","end"} and e["kind"]==k and
                     span_ok(e["start"],e["end"],duration)for e in reports)
        same=matching and max(e["start"]for e in reports+[confirm]) < min(e["end"]for e in reports+[confirm])
        definite=all(r["audible"][k]=="fail" for r in context+blind)
        clean=all(r["audible"][a]=="pass" for r in blind+context for a in AUDIBLE if a!=k)
        aligned=(read=="confirmed_mismatch" and _text(rb.get("text")) and
                 all(h=="possible_reading_or_omission" for h in hints+context_hints) and
                 len({reading_key(r["heard"]) for r in blind+context}|{reading_key(rb["text"])})==1)
        if k=="reading":
            # Only an independently located missing lexical span can justify a seed change.
            pos=confirm.get("omission")
            valid=isinstance(pos,dict) and set(pos)=={"start_char","end_char","lexical","missing"} and (
                pos["lexical"] is True and type(pos["start_char"]) is int and type(pos["end_char"]) is int
                and 0<=pos["start_char"]<pos["end_char"]<=len(ticket["text"])
                and ticket["text"][pos["start_char"]:pos["end_char"]]==pos["missing"]
                and any(c.isalnum()for c in pos["missing"]))
            corroborated=aligned and valid and (
                reading_key(ticket["text"][:pos["start_char"]]+ticket["text"][pos["end_char"]:])==
                reading_key(rb["text"]))
        else:
            corroborated=read in ("normalized_exact","engine_match")
        retry=bool(same and definite and clean and corroborated and failed==[ISSUES[k]]
                   and ticket["attempt"]<2 and ticket["allow_retry"] is True
                   and voice["status"]=="no_cue" and hint!="HOLD_short"
                   and not any("review_event" in flags for flags in blocks.values()))
        _require(failed and ISSUES[k] in failed, "contradictory_confirmation")
    elif any("fault" in r for r in blind+context):
        _require(failed, "contradictory_fault")
    _require(binding(p,ticket)==bound,"output_changed")
    return dict(status="HOLD" if failed else "REVIEW_CANDIDATE",
                gates={k:"HOLD" if v else "PASS"for k,v in blocks.items()},
                blocks=[k+"."+reason for k,v in blocks.items()for reason in sorted(set(v))],
                retryable=retry, readback=read, hints=hints, semantic_hint=hint, binding_sha256=bid,
                approved_for_release=False)


def evaluate(path, *, ticket, target, envelope, max_age_s=86400):
    """Check a trusted host's original ticket against supplied evidence. Never approves release."""
    try:
        return _review(path, deepcopy(ticket), deepcopy(target), deepcopy(envelope), _utc(), max_age_s)
    except (OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError, IndexError, EOFError, wave.Error) as e:
        return _hold(str(e) if type(e) is ValueError else "missing_or_invalid_receipt")


def receipt_link(bound):
    """Common identity fields for a trusted local evidence collector, without target text."""
    req = bound["request"]
    return dict(binding_sha256=_id(bound), role=req["role"], language=req["language"],
                pcm_sha256=bound["pcm_sha256"], source_sha256=bound["source_sha256"])


def run_guarded(spec, target, *, model, seed, render, review, directory,
                sources=None, retries=0, max_age_s=86400):
    """One local single-shot renderer per fresh ticket. No implicit backend retry.
    render(ticket, destination, reference_path) returns its observed binding.
    review(path, binding, target) runs a trusted listening coordinator, not a blind reviewer.
    Never streams or replaces files. A stopped session cannot be resumed by changing evidence.
    """
    history=[]
    result=_hold("no_attempt")
    try:
        _require(type(retries) is int and 0<=retries<=2 and (not retries or spec.allow_retry), "invalid_budget")
        _require(type(max_age_s) is int and max_age_s>0, "invalid_expiry")
        _require(type(seed) is int and 0<=seed<2**32-137*retries, "invalid_seed")
        target=deepcopy(target)
        selected=ref=None
        if spec.mode.startswith("reference"):
            from .coverage import coverage
            _require(isinstance(sources,dict) and "root" in sources, "source_policy_required")
            route=coverage(target=target,**sources)
            _require(route["status"]=="CANDIDATE", "no_compatible_source")
            selected=route["candidates"][0]
            ref=core.safe_path(sources["root"],selected["path"])
        else:
            _require(sources is None, "incompatible_source_policy")
        folder=Path(directory)
        folder.mkdir(parents=True,exist_ok=False)
        require_source=lambda: ref is None or (
            veto_reason(ref) is None and sha256(ref.read_bytes()).hexdigest()==selected["source_sha256"]
            and core.scan_pcm(ref)["pcm_sha256"]==selected["pcm_sha256"])
        seen=set()
        library=set()
        if ref is not None:
            library={a["quality"].get("pcm_sha256")for a in sources["dictionary"]["index"]["assets"]}
            eligible={r["pcm_sha256"] for r in sources["direct_reviews"]
                      if (r["role"],r["language"])==(spec.role,spec.language)}
            for a in sources["dictionary"]["index"]["assets"]:
                if a["quality"].get("state")=="pass_basic" and a["quality"].get("pcm_sha256") in eligible:
                    f=core.safe_path(sources["root"],a["path"])
                    if f.is_file() and not f.is_symlink():
                        seen.add(_core_id(f))
        for i in range(retries+1):
            _require(require_source(),"source_changed")
            ticket=request(spec,target,model=model,seed=seed+137*i,attempt=i,reference=selected)
            out=folder/f"attempt-{i}.wav"
            _require(not out.exists() and not out.is_symlink(), "existing_output")
            row=dict(attempt=i,seed=ticket["seed"],file=out.name)
            history.append(row)
            returned=render(deepcopy(ticket),out,ref)
            _require(require_source(),"source_changed")
            bound=binding(out,ticket)
            _require(_id(returned)==_id(bound),"engine_receipt_conflict")
            row.update(sha256=bound["source_sha256"],pcm_sha256=bound["pcm_sha256"])
            ident=_core_id(out)
            _require(ident not in seen and bound["pcm_sha256"] not in library, "repeated_or_reference_pcm")
            seen.add(ident)
            answer=review(out,deepcopy(bound),deepcopy(target))
            result=evaluate(out,ticket=ticket,target=target,envelope=answer,max_age_s=max_age_s)
            _require(require_source(),"source_changed")
            for prev in history:
                old=folder/prev["file"]
                _require(not old.is_symlink() and sha256(old.read_bytes()).hexdigest()==prev["sha256"],
                         "archive_changed")
            row["assessment"]=deepcopy(result)
            if not result["retryable"] or i>=retries:
                break
    except Exception as e:
        result=_hold(str(e) if type(e) is ValueError else "adapter_or_evidence_error")
    return dict(status=result["status"],blocks=result["blocks"],attempts=history,
                approved_for_release=False, retries_used=max(0,len(history)-1))
