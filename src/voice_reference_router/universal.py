"""Engine-independent dictionary, capability negotiation and bounded audit loop.

No network or model SDK is imported here. Engines are caller-owned callbacks.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
import math
import re
import tempfile

from . import core
from .output_audit import audit_output
from .evidence import QUALITY_AXES, OUTPUT_DOMAINS, adverse_findings, index_conflict, span_ok, unresolved, vetoed
from .retry import _readback, RETRYABLE_SIGNAL_REJECTS
from .utterance_shape import preview_select

SCHEMA = "voice-dictionary-v1"
MODES = {"reference", "reference_instruction", "voice_instruction", "voice_only"}
LANGUAGES = core.LANGS
HASH = re.compile(r"[0-9a-f]{64}")
# Only documented explicit audio findings can cause a new attempt.
DEFECTS = {"metallic_or_buzz", "dropout", "clipping"}
PERFORMANCE_LABELS={"neutral","happy","sad","angry","fearful","surprised","disgusted"}

def compile_dictionary(index):
    """Portable manifest. Preserve measured WAV features and provenance exactly;
    never invent acoustic emotion, speaker identity or a verified transcript."""
    if not isinstance(index, dict) or index.get("schema_version") != core.SCHEMA:
        raise ValueError("unsupported reference index")
    groups = {}
    for a in index["assets"]:
        key = (a["role"], a["language"])
        q = a["quality"]
        g = groups.setdefault(key, {"role":key[0],"language":key[1],"total":0,
                                    "basic_pass":0,"reviewed_pass":0,"tones":{}})
        g["total"] += 1
        g["basic_pass"] += q["state"] == "pass_basic"
        g["reviewed_pass"] += q["state"] == "pass_basic" and not index_conflict(q) and q.get("external_review",{}).get("decision") == "pass"
        t = a["profile"]["tone"]
        g["tones"][t] = g["tones"].get(t,0)+1
    return {"schema":SCHEMA,"summary":list(groups.values()),"index":deepcopy(index),
            "provenance":"local observed audio features and caller-provided labels; not direct listening unless reviewed"}

@dataclass(frozen=True)
class EngineSpec:
    name: str
    mode: str
    role: str
    language: str
    voice_id: str | None = None
    # A remote/custom engine must not get implicit paid retries.
    allow_retry: bool = False
    def __post_init__(self):
        if not self.name.strip() or self.mode not in MODES or not self.role.strip() or self.language not in LANGUAGES:
            raise ValueError("invalid declared engine capability or identity")
        if self.mode.startswith("voice_") and (not isinstance(self.voice_id,str) or not self.voice_id.strip()):
            raise ValueError("voice-ID engines require a caller-approved voice binding")
        if type(self.allow_retry) is not bool:
            raise ValueError("allow_retry must be explicit boolean")

@dataclass(frozen=True)
class UniversalRequest:
    attempt: int
    engine: str
    mode: str
    role: str
    language: str
    text: str
    direction: str | None
    voice_id: str | None
    reference_path: Path | None
    reference_text: str | None
    reference_pcm_sha256: str | None
    output_path: Path

def _index(dictionary):
    if dictionary.get("schema") != SCHEMA:
        raise ValueError("unsupported voice dictionary")
    return dictionary["index"]

def plan_engine(dictionary, spec, text, *, root=None, tone=None, direction=None,
                attitude_policy=None, acoustic_policy=None, calibrated_policy=None, direct_policy=None, tempo=None, context=None, priority_policy=None):
    """Plan locally. A native voice engine does not pretend it selected a WAV.
    The caller provides the contextual expression instruction, not the user's mood."""
    if not isinstance(text,str) or not text.strip() or len(text)>1500:
        raise ValueError("bounded nonempty target required")
    if spec.mode.endswith("instruction"):
        if not isinstance(direction,str) or not direction.strip() or len(direction)>500:
            raise ValueError("instruction-capable engine needs explicit delivery direction")
    elif direction is not None:
        raise ValueError("engine does not accept delivery instructions")
    if spec.mode.startswith("voice_"):
        if attitude_policy is not None or acoustic_policy is not None or calibrated_policy is not None or direct_policy is not None or priority_policy is not None or tempo is not None or tone is not None:
            raise ValueError("reference-only settings cannot be used with voice-ID mode; use direction when supported")
        return {"status":"ready","engine":spec.name,"mode":spec.mode,"reference_selection":"not_supported",
                "role":spec.role,"language":spec.language,"voice_id":spec.voice_id,
                "text":text,"direction":direction,"candidates":[]}
    if root is None: raise ValueError("reference engine requires audio root")
    ix = _index(dictionary)
    if priority_policy is not None:
        from .priority import priority_reference_preview
        if any(x is not None for x in (attitude_policy,acoustic_policy,calibrated_policy,direct_policy,tone,tempo,context)):
            raise ValueError("priority source policy is a separate explicit lane")
        p=priority_reference_preview(dictionary,spec.role,spec.language,text,root=root,**priority_policy)
        return {"status":p["status"],"engine":spec.name,"mode":spec.mode,"role":spec.role,"language":spec.language,
                "reference_selection":p["reference_selection"],"text":text,"direction":direction,
                "candidates":p["candidates"],"selection":p,"approved_for_release":False}
    if direct_policy is not None:
        from .direct_catalog import direct_reference_preview
        if any(x is not None for x in (attitude_policy,acoustic_policy,calibrated_policy,tone,tempo)):
            raise ValueError("direct source policy is a separate explicit lane")
        p=direct_reference_preview(dictionary,spec.role,spec.language,text,root=root,**direct_policy)
        return {"status":p["status"],"engine":spec.name,"mode":spec.mode,"role":spec.role,"language":spec.language,
                "reference_selection":p["reference_selection"],"text":text,"direction":direction,
                "candidates":p["candidates"],"selection":p,"approved_for_release":False}
    if calibrated_policy is not None:
        from .calibration import calibrated_reference_preview
        if attitude_policy is not None or acoustic_policy is not None or tone is not None or tempo is not None:
            raise ValueError("calibrated reference policy is a separate explicit lane")
        p=calibrated_reference_preview(dictionary,spec.role,spec.language,text,root=root,**calibrated_policy)
        return {"status":p["status"],"engine":spec.name,"mode":spec.mode,"role":spec.role,"language":spec.language,
                "reference_selection":p["reference_selection"],"text":text,"direction":direction,
                "candidates":p["candidates"],"selection":p,"approved_for_release":False}
    if acoustic_policy is not None:
        from .acoustic_emotion import acoustic_preview
        if attitude_policy is not None or tone is not None or tempo is not None:
            raise ValueError("acoustic audition is a separate explicit experimental lane")
        p=acoustic_preview(dictionary,spec.role,spec.language,text,root=root,**acoustic_policy)
        return {"status":p["status"],"engine":spec.name,"mode":spec.mode,"role":spec.role,"language":spec.language,
                "reference_selection":"experimental_acoustic_audition","text":text,"direction":direction,
                "candidates":p["candidates"],"selection":p,"approved_for_release":False}
    # Coarse path remains existing behavior, but universal entry requires reviewed audio.
    if attitude_policy is not None:
        p = preview_select(ix,spec.role,spec.language,text,root=root,attitude_policy=attitude_policy,
                           tempo=tempo,context=context,strict_review=True)
        ordered = p["candidates"] if p.get("path_for_optional_local_audition") else []
        status = "audition_candidate" if ordered else "hold"
        by_path = {a["path"]:a for a in ix["assets"] if a["role"]==spec.role and a["language"]==spec.language}
        candidates = [{**x,"reference_text":by_path[x["path"]]["transcript"],
                       "pcm_sha256":by_path[x["path"]]["quality"]["pcm_sha256"]} for x in ordered]
        selection = p
    else:
        if tempo is not None: raise ValueError("tempo requires reviewed attitude policy")
        p = core.choose(ix,spec.role,spec.language,text,tone,root=root,top=20,strict_review=True,context=context,_all=True)
        candidates = p["candidates"]
        # Never allow a neutral fallback to outrank exact attitude because of syllable shape.
        candidates.sort(key=lambda c:(c["tone"]!=p["target"]["tone"],-c["score"],c["path"]))
        status = "audition_candidate" if candidates else "hold"
        selection = {**p,"eligible_before_display_limit":len(candidates),"candidates":candidates[:20]}
        candidates = candidates[:20]
    return {"status":status,"engine":spec.name,"mode":spec.mode,"role":spec.role,"language":spec.language,
            "reference_selection":"reviewed_reference_audition","text":text,"direction":direction,
            "candidates":candidates,"selection":selection,
            "approved_for_release":False}

def elevenlabs_payload(req, model_id="eleven_v4"):
    """Prepare, not send, the documented text/voice-ID API request.
    No reference WAV or local path can escape via this adapter."""
    if req.mode!="voice_instruction" or req.reference_path is not None or not req.voice_id:
        raise ValueError("voice-instruction request required")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}",req.voice_id):
        raise ValueError("invalid voice identifier")
    if model_id not in {"eleven_v4","eleven_v4_turbo","eleven_v3"}:
        raise ValueError("model does not have declared tag support")
    if not req.direction or any(c in req.direction for c in "[]\r\n"):
        raise ValueError("delivery direction must be a single unbracketed instruction")
    if "[" in req.text or "]" in req.text: raise ValueError("target contains ambiguous audio tags")
    return {"voice_id":req.voice_id,"body":{"model_id":model_id,"text":f"[{req.direction}] {req.text}"}}

def cosyvoice_arguments(req, *, language_frontend=None):
    """Prepare inference_instruct2 args, never call SDK or silently rewrite text.
    Japanese model-specific conversion must be an explicit caller-owned frontend."""
    if req.mode!="reference_instruction" or req.reference_path is None or not req.direction:
        raise ValueError("reference + instruction request required")
    if "<|endofprompt|>" in req.direction or "<|endofprompt|>" in req.text:
        raise ValueError("reserved separator in input")
    if req.language=="ja" and language_frontend is None:
        raise ValueError("Japanese CosyVoice requires an explicitly supplied version-appropriate frontend")
    text = language_frontend(req.text,req.language) if language_frontend else req.text
    if not isinstance(text,str) or not text.strip() or "<|endofprompt|>" in text:
        raise ValueError("invalid explicit frontend result")
    return (text,req.direction+"<|endofprompt|>",str(req.reference_path))

def _retry_uncertain(rows, duration):
    """Only a single, internally consistent disposition can trigger another render."""
    if len(rows)!=1:
        return True
    row=rows[0]
    if row.get("decision")=="pass":
        return unresolved(row) or adverse_findings(row,duration)
    if row.get("decision")!="reject" or row.get("domain","output") not in OUTPUT_DOMAINS:
        return True
    findings=row.get("findings")
    if not isinstance(findings,list) or not findings:
        return True
    failed=set()
    for f in findings:
        if not isinstance(f,dict):
            return True
        if f.get("kind")=="normal_pause":
            if adverse_findings({"findings":[f]},duration):return True
            continue
        if (f.get("kind") not in DEFECTS|{"performance_mismatch"} or f.get("certainty")!="confirmed"
                or not isinstance(f.get("evidence"),str) or not f["evidence"].strip()
                or "findings" in f or "checks" in f or unresolved(f)
                or not span_ok(f.get("start"),f.get("end"),duration)):
            return True
        failed.add("performance" if f["kind"]=="performance_mismatch" else "artifact")
    if len(failed)!=1 or unresolved(row,decision="reject",omit=failed):
        return True
    checks=row.get("checks",{})
    return any(checks.get(k)!=("fail" if k in failed else "pass") for k in QUALITY_AXES)

def _confirmed_artifact(rows, metrics, spec):
    h=metrics.get("pcm_sha256"); duration=metrics.get("seconds")
    if not h or not duration or _retry_uncertain(rows,duration): return False
    r=rows[0]
    if (r.get("decision")!="reject" or r.get("pcm_sha256")!=h or
        r.get("role")!=spec.role or r.get("language")!=spec.language or
        not isinstance(r.get("reason"),str) or not r["reason"].strip() or
        r.get("method") not in {"native_audio_blind","human_audio"}): return False
    for x in r.get("findings",[]):
        if not isinstance(x,dict): continue
        s,e=x.get("start"),x.get("end")
        if (x.get("kind") in DEFECTS and all(type(v) in (int,float) and math.isfinite(v) for v in (s,e))
            and 0<=s<e<=duration and isinstance(x.get("evidence"),str) and x["evidence"].strip()):
            return True
    return False

def _confirmed_performance(rows,metrics,spec,expected):
    """Only bounded independent direct evidence of one actual performance mismatch permits retry."""
    if expected not in PERFORMANCE_LABELS or _retry_uncertain(rows,metrics.get("seconds")):return False
    r=rows[0];h=metrics.get("pcm_sha256");duration=metrics.get("seconds")
    if not h or not duration or (r.get("decision"),r.get("role"),r.get("language"),r.get("pcm_sha256"))!=("reject",spec.role,spec.language,h):
        return False
    if r.get("method") not in {"native_audio_blind","human_audio"} or not isinstance(r.get("reason"),str) or not r["reason"].strip():return False
    for x in r.get("findings",[]):
        if not isinstance(x,dict) or x.get("kind")!="performance_mismatch" or x.get("certainty")!="confirmed":continue
        a,b=x.get("start"),x.get("end");heard=x.get("heard_label")
        if (x.get("expected_label")==expected and heard in PERFORMANCE_LABELS and heard!=expected
            and all(type(v) in (int,float) and math.isfinite(v) for v in (a,b)) and 0<=a<b<=duration
            and isinstance(x.get("evidence"),str) and x["evidence"].strip()):return True
    return False

def audit_wav(path, *, role, language, text, readback=None, listener=None, spectral=False, _request=None, expected_emotion=None):
    """Standalone strict quality gate for ANY engine's normalized PCM16 WAV."""
    if not isinstance(role,str) or not role.strip() or language not in LANGUAGES or not isinstance(text,str) or not text.strip():
        raise ValueError("valid role, supported language and target text required")
    if expected_emotion is not None and expected_emotion not in PERFORMANCE_LABELS:raise ValueError("invalid explicit expected emotion")
    p=Path(path)
    if p.is_symlink() or not p.is_file(): raise ValueError("unsafe audio path")
    digest=sha256(p.read_bytes()).hexdigest()
    metrics=core.scan_pcm(p,spectral=spectral); h=metrics.get("pcm_sha256")
    req=_request or UniversalRequest(1,"external","voice_only",role,language,text,None,None,None,None,None,p)
    rb="not_run"; rows=[]
    if metrics["state"]!="reject" and readback is not None:
        observation=readback(req,deepcopy(metrics))
        if observation.get("source_sha256",digest)!=digest:
            raise ValueError("stale readback source")
        rb=_readback(observation,text,h,role=role,language=language,digest=digest)
    if metrics["state"]!="reject" and listener is not None:
        rows=deepcopy(listener(req,deepcopy(metrics)))
        if not isinstance(rows,list) or any(not isinstance(r,dict) for r in rows):
            raise ValueError("malformed listener result")
        for r in rows:
            if r.get("pcm_sha256")!=h:continue
            if r.get("source_sha256",digest)!=digest:
                raise ValueError("stale listener source")
            if (r.get("method") not in {"native_audio_blind","human_audio"} or
                not isinstance(r.get("reason"),str) or not r["reason"].strip()):
                raise ValueError("listener requires actual-audio method and rationale")
            checks=r.get("checks",{})
            if r.get("decision")=="pass" and (
                not isinstance(checks,dict) or any(checks.get(k)!="pass" for k in
                ("reading","articulation","rhythm","performance","artifact"))):
                r["decision"]="review"
            if r.get("decision")=="pass" and any(isinstance(x,dict) and x.get("kind") in DEFECTS|{"performance_mismatch"} for x in r.get("findings",[])):
                r["decision"]="review"
    result=audit_output(metrics,rb,rows,role=role,language=language,require_readback=True,
                        require_listener=True,expected_emotion=expected_emotion,
                        expected_text=text,recording=p,output_digest=digest)
    rows=[r for r in rows if r.get("pcm_sha256")==h]
    if p.is_symlink() or sha256(p.read_bytes()).hexdigest()!=digest or (h and core.scan_pcm(p)["pcm_sha256"]!=h):
        raise ValueError("audio changed during review")
    return {"approved_for_release":False,"technical":metrics,"readback":rb,"audit":result,"pcm_sha256":h,"source_sha256":digest,
            "retry_uncertain":metrics["state"]!="reject" and (
                any("word_" in b or b.startswith("protected:") for b in result["blocks"]) or
                _retry_uncertain(rows,metrics.get("seconds")) or rb in ("not_run","uncertain") or
                any(x.startswith("listener_") and x!="listener_reject" or x=="conflicting_listener_identity" for x in result["blocks"])),
            "human_rejected":any(vetoed(r) for r in rows) or (readback is not None and metrics["state"]!="reject" and vetoed(observation)),
            "confirmed_artifact":_confirmed_artifact(rows,metrics,EngineSpec("audit","voice_only",role,language,"external")),
            "confirmed_performance_mismatch":_confirmed_performance(rows,metrics,EngineSpec("audit","voice_only",role,language,"external"),expected_emotion)}

def render_universal(dictionary, spec, text, *, render, output_dir, root=None,
                     readback=None, listener=None, tone=None, direction=None,
                     attitude_policy=None, acoustic_policy=None, calibrated_policy=None, direct_policy=None, tempo=None, context=None, spectral=False, expected_emotion=None, priority_policy=None, priority_target=None, priority_listener=None,
                     blind_listener=None, context_listener=None):
    """Explicit local audition/verified delivery. No auto release, no API call
    without caller-owned render. Strict gate requires actual output evidence."""
    split=blind_listener is not None or context_listener is not None
    if split and (priority_listener is not None or not callable(blind_listener) or not callable(context_listener)):
        raise ValueError("use one receipt loader or both isolated callbacks")
    if priority_policy is not None:
        if not isinstance(priority_policy,dict):raise ValueError("invalid priority policy")
        if priority_target is not None and priority_target!=priority_policy.get("target"):
            raise ValueError("conflicting priority target")
        priority_target=priority_policy.get("target")
        if priority_target is None:raise ValueError("missing priority target")
    if priority_target is not None:
        from .priority import validate_priority_target
        if context is not None:raise ValueError("use the context inside the priority target")
        priority_target=validate_priority_target(priority_target,spec.role,spec.language,text)
        if spec.mode.startswith("reference") and priority_policy is None:
            raise ValueError("priority reference rendering requires priority source policy")
        if expected_emotion is not None and expected_emotion!=priority_target["emotion"]:
            raise ValueError("conflicting priority emotion")
        expected_emotion=priority_target["emotion"]
    elif priority_listener is not None or split:raise ValueError("priority listener needs target")
    planned_emotion=direct_policy.get("desired_label") if isinstance(direct_policy,dict) else None
    if planned_emotion is not None and expected_emotion is not None and planned_emotion!=expected_emotion:raise ValueError("conflicting explicit target emotion")
    expected_emotion=expected_emotion or planned_emotion
    if expected_emotion is not None and expected_emotion not in PERFORMANCE_LABELS:raise ValueError("invalid target emotion")
    plan=plan_engine(dictionary,spec,text,root=root,tone=tone,direction=direction,
                     attitude_policy=attitude_policy,acoustic_policy=acoustic_policy,calibrated_policy=calibrated_policy,direct_policy=direct_policy,tempo=tempo,context=context,priority_policy=priority_policy)
    report={"engine":spec.name,"mode":spec.mode,"plan_status":plan["status"],"selection":plan["reference_selection"],
            "attempts":[],"selected_output":None}
    def finish(status,reason): return {**report,"status":status,"reason":reason,"approved_for_release":False}
    if plan["status"]=="hold": return finish("hold","no_safe_reference")
    if priority_target is not None and not split and not callable(priority_listener):
        return finish("hold","independent_emotion_and_context_listener_required")
    if not callable(readback) or not callable(listener):
        return finish("hold","independent_readback_and_listener_required")
    reference=spec.mode.startswith("reference")
    ix=_index(dictionary) if reference or dictionary.get("schema")==SCHEMA else {"assets":[]}
    all_hashes={a["quality"].get("pcm_sha256") for a in ix["assets"] if a["quality"].get("pcm_sha256")}
    # Both reference and voice-ID routes share the same output gate and budget.
    attempts=2 if spec.allow_retry else 1
    if reference: attempts=min(attempts,len(plan["candidates"]))
    folder=Path(tempfile.mkdtemp(prefix="universal-tts-",dir=Path(output_dir).resolve()))
    used=set()
    for n in range(1,attempts+1):
        ref=h=rt=None
        try:
            if reference:
                c=plan["candidates"][n-1]; h=c["pcm_sha256"]
                owners=[a for a in ix["assets"] if a["path"]==c["path"] or a["quality"].get("pcm_sha256")==h]
                if not isinstance(h,str) or not HASH.fullmatch(h) or any((a["role"],a["language"])!=(spec.role,spec.language) for a in owners):
                    return finish("hold","reference_identity_conflict")
                same=[a for a in owners if a["path"]==c["path"] and a["quality"].get("pcm_sha256")==h]
                if len(same)!=1: return finish("hold","ambiguous_reference")
                source=core.safe_path(root,c["path"]).read_bytes()
                if sha256(source).hexdigest()!=same[0]["source_sha256"]: return finish("hold","reference_changed")
                ref=folder/f"ref-{n}.wav"; ref.write_bytes(source);rt=c["reference_text"]
                if core.scan_pcm(ref)["pcm_sha256"]!=h: return finish("hold","reference_pcm_mismatch")
            out=folder/f"output-{n}.wav"
            req=UniversalRequest(n,spec.name,spec.mode,spec.role,spec.language,text,direction,spec.voice_id,ref,rt,h,out)
            row={"attempt":n,"reference_pcm_sha256":h,"reference_candidate":deepcopy(c) if reference else None,"output":str(out)}
            report["attempts"].append(row)
            render(req)
        except Exception as exc:
            return finish("hold","engine_or_reference_failure:"+type(exc).__name__)
        finally:
            if ref: ref.unlink(missing_ok=True)
        if priority_target is not None:
            from .priority import priority_output_review
            try:
                if out.is_symlink() or not out.is_file():
                    return finish("hold","missing_or_unsafe_output")
                raw=out.read_bytes()
                digest=sha256(raw).hexdigest()
                if split:
                    # No path, role, script, model or target is sent to the blind reviewer.
                    blind=deepcopy(blind_listener(raw))
                    if not isinstance(blind,list) or not blind or any(not isinstance(r,dict) for r in blind):
                        return finish("hold","missing_actual_output_review")
                    for r in blind:
                        r.setdefault("role",spec.role)
                        r.setdefault("language",spec.language)
                    from .output_performance import performance_disposition
                    perf=performance_disposition(out,role=spec.role,language=spec.language,
                        target_intent=priority_target["intent"],target_label=priority_target["emotion"],
                        target_reason=priority_target["reason"],receipts=blind,
                        allow_calm_fallback=priority_target["allow_calm_fallback"],
                        target_intensity=priority_target["intensity"],intensity_tolerance=priority_target["intensity_tolerance"])
                    if perf["disposition"]=="hold":
                        row["blind_review"]=perf
                        return finish("hold",perf["reason"])
                    proof=dict(blind_reviews=blind,context_reviews=context_listener(req,deepcopy(priority_target)))
                else:
                    # Compatibility path: load already frozen reviews. Never conduct a blind audition here.
                    proof=priority_listener(req,deepcopy(priority_target))
                priority=priority_output_review(out,target=priority_target,**proof)
            except Exception as exc:
                return finish("hold","priority_review_failure:"+type(exc).__name__)
            if digest!=priority["emotion"].get("source_sha256"):
                return finish("hold","audio_changed_during_review")
            row["priority_review"]=priority
            if priority["disposition"]=="hold":return finish("hold",priority["reason"])
        try:
            check=audit_wav(out,role=spec.role,language=spec.language,text=text,
                            readback=readback,listener=listener,spectral=spectral,_request=req,expected_emotion=expected_emotion)
        except Exception as exc:
            return finish("hold","audit_failure:"+type(exc).__name__)
        row["check"]=check; oh=check["pcm_sha256"]
        if not oh or oh in used or oh in all_hashes: return finish("hold","missing_or_reused_output_pcm")
        used.add(oh)
        if check["human_rejected"]:return finish("hold","human_listening_rejection")
        if priority_target is not None and (check["source_sha256"]!=digest or oh!=priority["emotion"]["pcm_sha256"]):
            return finish("hold","different_output_between_reviews")
        if check["audit"]["gate"]=="pass_configured_checks":
            if priority_target is not None:
                if priority["disposition"]!="exact_context_pass" or (reference and c.get("priority_disposition")!="exact_source_candidate"):
                    return finish("hold","compatible_fallback_preview_not_exact")
                report["selected_output"]=str(out);return finish("passed","emotion_context_and_configured_quality_checks")
            report["selected_output"]=str(out);return finish("passed","configured_checks_only")
        hard={x["code"] for x in check["technical"]["issues"] if x["severity"]=="reject"}
        verified=(bool(hard) and hard<=RETRYABLE_SIGNAL_REJECTS or check["readback"]=="confirmed_mismatch"
                  or check["confirmed_artifact"] or check["confirmed_performance_mismatch"])
        if not verified or check["retry_uncertain"]: return finish("hold","no_confirmed_retry_trigger")
    return finish("hold","verified_defect_or_retry_limit")
