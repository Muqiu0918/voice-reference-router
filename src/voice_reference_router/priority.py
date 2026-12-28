"""Opt-in emotion-first, context-bound review for references and actual output.

No automatic audio interpretation, no scores as approval and no network. The
caller supplies real independent listening receipts. Missing evidence is HOLD.
"""
from __future__ import annotations
import json
import math
import re
from hashlib import sha256
from pathlib import Path
from . import core
from .evidence import chronology, OUTPUT_DOMAINS, adverse_findings, receipt_id, reviewer_id, unresolved, vetoed
from .calibration import LABELS, text_scope
from .direct_catalog import direct_reference_preview
from .output_performance import performance_disposition

METHODS = {"native_audio_blind", "human_audio"}
HEX = re.compile(r"[a-f0-9]{64}")
CONTEXT_AXES = ("attitude", "prosody", "continuity", "naturalness")
SOURCE_AXES = ("attitude", "prosody")
def _str(v): return isinstance(v, str) and bool(v.strip())
def _sha(v): return isinstance(v, str) and bool(HEX.fullmatch(v))
def _digest(v):
    return sha256(json.dumps(v, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()

def make_priority_target(*, role, language, text, emotion, intent, reason, context, allow_calm_fallback=False, intensity=None, intensity_tolerance=None):
    """Lock a request's whole context; text establishes the target, not the heard label."""
    if (not _str(role) or language not in core.LANGS or not _str(text) or len(text)>1500
        or emotion not in LABELS or emotion not in text_scope(intent) or not _str(reason)
        or not isinstance(context,list) or not context or any(not _str(x) for x in context)
        or type(allow_calm_fallback) is not bool):
        raise ValueError("explicit compatible emotion, intent and conversation context required")
    num=lambda v: type(v) in (int,float) and math.isfinite(v)
    if intensity is None:
        if intensity_tolerance is not None:raise ValueError("tolerance without intensity")
    elif not(num(intensity) and 1<=intensity<=5 and num(intensity_tolerance) and 0<=intensity_tolerance<=4):
        raise ValueError("explicit intensity and tolerance required")
    base=dict(role=role,language=language,text=text,emotion=emotion,intent=intent,reason=reason,
              context=list(context),allow_calm_fallback=allow_calm_fallback,intensity=intensity,intensity_tolerance=intensity_tolerance)
    return {**base,"context_sha256":_digest(base)}

def validate_priority_target(target, role, language, text):
    if not isinstance(target,dict):raise ValueError("missing priority target")
    fields=("role","language","text","emotion","intent","reason","context","allow_calm_fallback","intensity","intensity_tolerance")
    if set(target)!=set(fields)|{"context_sha256"}:raise ValueError("malformed priority target")
    rebuilt=make_priority_target(**{k:target[k]for k in fields})
    if rebuilt!=target or (target["role"],target["language"],target["text"])!=(role,language,text):
        raise ValueError("priority target context or identity changed")
    return rebuilt

def _receipt_ok(r, target, pcm, source):
    return (isinstance(r,dict) and (r.get("role"),r.get("language"),r.get("pcm_sha256"),r.get("source_sha256"),r.get("context_sha256"))
            ==(target["role"],target["language"],pcm,source,target["context_sha256"])
            and r.get("method") in METHODS and _str(r.get("reviewer"))
            and _sha(r.get("review_record_sha256")) and _str(r.get("review_record_id"))
            and _str(r.get("evidence")))

def _axis_reason(r, axes):
    checks=r.get("checks")
    if not isinstance(checks,dict):return "missing_contextual_checks"
    for axis in axes:
        c=checks.get(axis)
        if not isinstance(c,dict) or not _str(c.get("evidence")):return "missing_"+axis+"_evidence"
        if c.get("state")!="pass" or unresolved(c) or adverse_findings(c):return axis+"_not_confirmed"
    return None

def priority_reference_preview(dictionary, role, language, text, *, root, target, direct_reviews,
                               stance_reviews, delivery=None, top=20):
    """Require heard emotion then target-specific source stance/prosody, before shape.
    Neutral is a separately marked fallback only if none of the exact candidates
    survives all source gates. Free-text stance or text classification alone is not proof.
    """
    target=validate_priority_target(target,role,language,text)
    if not isinstance(stance_reviews,list) or not isinstance(direct_reviews,list):raise ValueError("review lists required")
    indexed={};foreign=set();timelines={}
    durations={a["quality"].get("pcm_sha256"):a["quality"].get("seconds")
               for a in dictionary["index"]["assets"] if (a.get("role"),a.get("language"))==(role,language)}
    for r in stance_reviews:
        if not isinstance(r,dict):raise ValueError("invalid source contextual review")
        k=(r.get("role"),r.get("language"),r.get("pcm_sha256"))
        if k[:2]!=(role,language):foreign.add(k[-1])
        indexed.setdefault(k,[]).append(r)
    chosen=[];held={}
    def hold(reason):held[reason]=held.get(reason,0)+1
    # Aggregate first. Filtering by target before this step hides opposing reviews.
    groups={}
    for r in direct_reviews:
        if not isinstance(r,dict):raise ValueError("invalid source review")
        if (r.get("role"),r.get("language"))!=(role,language):
            foreign.add(r.get("pcm_sha256"));continue
        groups.setdefault(r.get("pcm_sha256"),[]).append(r)
    for group in groups.values():
        if len(group)!=1:
            hold("conflicting_direct_review");continue
        r=group[0]
        if r.get("pcm_sha256") in foreign:
            hold("conflicting_source_identity");continue
        if (unresolved(r,states=("audition",)) or adverse_findings(r)
                or not _sha(r.get("review_record_sha256")) or not _str(r.get("review_record_id"))
                or r.get("target_hidden") is not True
                or not _str(r.get("reviewer")) or r.get("heard_label",r.get("label"))!=r.get("label")):
            hold("unresolved_direct_review");continue
        hear=r.get("label")
        if hear!=target["emotion"] and not (target["allow_calm_fallback"] and hear=="neutral" and "neutral" in text_scope(target["intent"])):
            hold("incompatible_target_emotion");continue
        candidates=indexed.get((role,language,r.get("pcm_sha256")),[])
        if len(candidates)!=1 or not _receipt_ok(candidates[0],target,r.get("pcm_sha256"),r.get("source_sha256")):
            hold("missing_or_conflicting_contextual_source_review");continue
        stance=candidates[0]
        timeline=chronology([r],[stance])
        if (timeline=="invalid" or unresolved(stance,omit=SOURCE_AXES) or adverse_findings(stance,durations.get(r["pcm_sha256"]))
                or stance.get("label",hear)!=hear
                or ("heard_intensity" in stance and
                    (type(stance["heard_intensity"]) not in (int,float) or not 1<=stance["heard_intensity"]<=5
                     or stance.get("intensity_scale")!=5 or r.get("intensity_scale")!=5
                     or stance["heard_intensity"]!=r.get("intensity")))
                or reviewer_id(stance)==reviewer_id(r)
                or stance.get("domain","reference")!="reference" or stance.get("heard_label",hear)!=hear
                or (r.get("review_record_sha256"),str(r.get("review_record_id")).strip())==receipt_id(stance)):
            hold("unresolved_or_reused_contextual_source_review");continue
        why=_axis_reason(stance,SOURCE_AXES)
        if why:hold(why);continue
        timelines[r["pcm_sha256"]]=timeline
        chosen.append(r)
    if target["intensity"] is not None:
        delivery=dict(delivery or {"reason":target["reason"]})
        for k,v in (("intensity",target["intensity"]),("intensity_tolerance",target["intensity_tolerance"])):
            if k in delivery and delivery[k]!=v:raise ValueError("contradictory target intensity")
            delivery[k]=v
    # Legacy technical binding, full same-role scan, and utterance structure remain required.
    result=direct_reference_preview(dictionary,role,language,text,root=root,target_intent=target["intent"],
        desired_label=target["emotion"],target_reason=target["reason"],direct_reviews=chosen,
        permit_neutral=target["allow_calm_fallback"],top=top,delivery=delivery)
    # Per-review exclusions and per-asset counts overlap. Never sum the two.
    result["priority_review_exclusions"]=held
    result["delivery_constraints"]=dict(delivery or {})
    exact=[c for c in result["candidates"] if c["emotion_tier"]==0]
    result["candidates"]=exact or result["candidates"]
    for c in result["candidates"]:
        c["priority_disposition"]="exact_source_candidate" if c["emotion_tier"]==0 else "compatible_fallback_preview"
        c["context_sha256"]=target["context_sha256"]
        c["review_timeline"]=timelines[c["pcm_sha256"]]
    result["reference_selection"]="emotion_context_priority"
    result["target_context_sha256"]=target["context_sha256"]
    return result

def priority_output_review(path, *, target, blind_reviews, context_reviews):
    """Check actual hidden-target emotion first; contextual attitude and phrase flow next.
    All contextual axes must separately pass. Later pronunciation/artifact checks
    remain mandatory; this function itself never approves release.
    """
    target=validate_priority_target(target,target["role"],target["language"],target["text"])
    p=Path(path)
    perf=performance_disposition(p,role=target["role"],language=target["language"],target_intent=target["intent"],
        target_label=target["emotion"],target_reason=target["reason"],receipts=blind_reviews,
        allow_calm_fallback=target["allow_calm_fallback"],target_intensity=target["intensity"],intensity_tolerance=target["intensity_tolerance"])
    timeline="not_checked"
    def result(state,reason):
        return {"disposition":state,"reason":reason,"emotion":perf,"review_timeline":timeline,"context_sha256":target["context_sha256"],
                "approved_for_release":False}
    if perf["disposition"]=="hold":return result("hold",perf["reason"])
    if not isinstance(context_reviews,list) or not context_reviews:return result("hold","missing_contextual_output_review")
    timeline=chronology(blind_reviews,context_reviews)
    if timeline=="invalid":return result("hold","invalid_review_timeline")
    duration=core.scan_pcm(p).get("seconds")
    ids={receipt_id(r) for r in blind_reviews};reviewers={reviewer_id(r) for r in blind_reviews}
    for r in context_reviews:
        if not _receipt_ok(r,target,perf["pcm_sha256"],perf["source_sha256"]):return result("hold","context_review_identity_mismatch")
        identity=receipt_id(r)
        if identity in ids or reviewer_id(r) in reviewers:return result("hold","duplicate_context_review")
        ids.add(identity);reviewers.add(reviewer_id(r))
        if vetoed(r):return result("hold","human_listening_rejection")
        if unresolved(r,omit=CONTEXT_AXES) or adverse_findings(r,duration) or r.get("domain","output") not in OUTPUT_DOMAINS:
            return result("hold","context_review_not_confirmed")
        if r.get("heard_label")!=perf.get("heard_label") or r.get("label",r["heard_label"])!=r["heard_label"]:
            return result("hold","context_and_blind_emotion_disagreement")
        if "heard_intensity" in r and (r.get("intensity_scale")!=5 or type(r["heard_intensity"]) not in (int,float)
            or not 1<=r["heard_intensity"]<=5 or any(b.get("heard_intensity")!=r["heard_intensity"]
            or b.get("intensity_scale")!=5 for b in blind_reviews)):
            return result("hold","context_and_blind_intensity_disagreement")
        why=_axis_reason(r,CONTEXT_AXES)
        if why:return result("hold",why)
    if sha256(p.read_bytes()).hexdigest()!=perf["source_sha256"] or core.scan_pcm(p)["pcm_sha256"]!=perf["pcm_sha256"]:
        return result("hold","audio_changed_during_context_review")
    state="exact_context_pass" if perf["disposition"]=="target_match" else "compatible_fallback_preview"
    return result(state,"next_run_pronunciation_and_artifact_checks")
