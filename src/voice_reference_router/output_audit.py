"""Post-synthesis evidence. Neither lack of anomalies nor ASR equals a listening test."""
from __future__ import annotations
from .reconcile import link_timing
from .evidence import quality_conflict
from .pronunciation import listening_blocks, targets

def audit_output(technical, readback, decisions, *, role=None, language=None, require_readback=False, require_listener=False, expected_emotion=None, expected_text=None, recording=None, output_digest=None):
    if readback not in ("not_run","needs_review","normalized_exact","uncertain","confirmed_mismatch","engine_match") or not isinstance(decisions,list):
        raise ValueError("invalid generated-audio review or transcript status")
    if (decisions or require_listener) and (not role or language not in ("ja","zh","en")):
        raise ValueError("listener reports require both --role and --language")
    h=technical.get("pcm_sha256")
    if any(not isinstance(x,dict) for x in decisions):
        raise ValueError("invalid listener report rows")
    candidates=[x for x in decisions if h and x.get("pcm_sha256")==h and x.get("role")==role
                and x.get("language")==language]
    if len(candidates)>1:raise ValueError("conflicting listener reports for the same generated WAV")
    rec=candidates[0] if candidates else None
    seen=["technical"]
    blocked=[]
    if technical["state"]!="pass_basic": blocked.append("technical_"+technical["state"])
    if readback!="not_run":seen.append("readback")
    if readback in ("needs_review","confirmed_mismatch"):blocked.append("readback_mismatch")
    if readback=="uncertain":blocked.append("readback_uncertain")
    if require_readback and readback=="not_run": blocked.append("readback_missing")
    if decisions and not rec:blocked.append("listener_report_not_for_this_wav")
    if any(row.get("pcm_sha256")==h and (row.get("role"),row.get("language"))!=(role,language)
           for row in decisions):
        blocked.append("conflicting_listener_identity")
    if require_listener and not rec:blocked.append("listener_missing")
    listener=None
    if rec:
        if rec.get("decision") not in ("pass","review","reject") or not isinstance(rec.get("findings",[]),list) or not rec.get("reviewer"):
            raise ValueError("malformed listener decision")
        links=link_timing(technical.get("issues",[]),rec.get("findings",[]),technical.get("seconds"))
        listener={"source":rec["reviewer"],"decision":rec["decision"],"reason":rec.get("reason",""),"timing_links":links}
        seen.append("listener")
        if rec["decision"]!="pass":blocked.append("listener_"+rec["decision"])
        elif quality_conflict(rec, strict=require_listener, expected_emotion=expected_emotion, duration=technical.get("seconds")):
            blocked.append("listener_conflicting_or_incomplete_evidence")
            listener["decision"]="review"
    prompts = targets(expected_text, language)
    if expected_text:
        blocked.extend(listening_blocks(expected_text,language,rec or {},technical.get("seconds")))
        if prompts and rec and output_digest and rec.get("source_sha256",rec.get("wav_sha256")) != output_digest:
            blocked.append("word_receipt_unbound")
    if recording is not None and technical["state"] == "pass_basic":
        from .guard import veto_reason
        reason = veto_reason(recording)
        if reason:
            blocked.append("protected:" + reason)
    if technical["state"]=="reject" or (listener and listener["decision"]=="reject"):gate="reject"
    else:gate="needs_review" if blocked else "pass_configured_checks"
    return {"approved_for_release":False,"word_targets":prompts,"gate":gate,"blocks":blocked,"checks_performed":seen,
            "listener":listener,"perceptual":listener["decision"] if listener else "not_run",
            "provenance":"This report describes this rendered WAV, not the reference that produced it."}
