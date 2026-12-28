"""Target-hidden actual-output listening evidence, separate from source selection and delivery.

This diagnostic cannot approve delivery. A calm fallback is not an exact target match.
"""
from __future__ import annotations
import re
import math
import unicodedata
from hashlib import sha256
from pathlib import Path
from . import core
from .evidence import OUTPUT_DOMAINS, adverse_findings, receipt_id, reviewer_id, unresolved, vetoed
from .calibration import LABELS,text_scope
SHA=re.compile(r"[a-f0-9]{64}")
METHODS={"native_audio_blind","human_audio"}
def _hex(v):return isinstance(v,str) and SHA.fullmatch(v) is not None
def _number(v):return type(v) in (int,float) and math.isfinite(v)
def _text(v):return isinstance(v,str) and bool(v.strip())
def performance_disposition(path, *, role, language, target_intent, target_label,
                            target_reason, receipts, allow_calm_fallback=False,
                            target_intensity=None, intensity_tolerance=None):
    """Check actual rendering, not the selected reference or a text-derived emotion.

    Every independent reviewer must supply a definite consistent label or HOLD.
    The caller elects calm fallback in the target scope; it is always reported
    separately. Intensity is optional, explicit, on the same 1–5 heard scale.
    """
    if not _text(role) or language not in core.LANGS or target_label not in LABELS or not _text(target_reason) or type(allow_calm_fallback) is not bool:
        raise ValueError("invalid target identity or policy")
    if target_intensity is None:
        if intensity_tolerance is not None:raise ValueError("tolerance without intensity")
    elif not(_number(target_intensity) and 1<=target_intensity<=5 and _number(intensity_tolerance) and 0<=intensity_tolerance<=4):
        raise ValueError("explicit target intensity and tolerance required")
    scope=text_scope(target_intent)
    p=Path(path)
    if p.is_symlink() or not p.is_file():raise ValueError("unsafe audio path")
    raw=p.read_bytes();source=sha256(raw).hexdigest();q=core.scan_pcm(p);pcm=q.get("pcm_sha256")
    def result(state,reason,**extra):
        return dict(disposition=state,reason=reason,pcm_sha256=pcm,source_sha256=source,target_label=target_label,approved_for_release=False,**extra)
    if target_label not in scope:return result("hold","target_context_conflict")
    if q["state"]!="pass_basic":return result("hold","technical_unqualified")
    if not isinstance(receipts,list) or not receipts:return result("hold","missing_actual_output_review")
    ids=set();labels=[];intensities=[];held=False
    for r in receipts:
        if not isinstance(r,dict):raise ValueError("malformed review")
        expected=(role,language,pcm,source)
        if (r.get("role"),r.get("language"),r.get("pcm_sha256"),r.get("source_sha256"))!=expected:return result("hold","output_binding_mismatch")
        if (r.get("method") not in METHODS or not _text(r.get("reviewer"))or not _hex(r.get("review_record_sha256"))or not _text(r.get("review_record_id"))or not _text(r.get("evidence"))):
            return result("hold","missing_independent_evidence")
        if r.get("target_hidden") is not True:return result("hold","target_not_hidden")
        if vetoed(r):return result("hold","human_listening_rejection")
        if r.get("domain","output") not in OUTPUT_DOMAINS:return result("hold","wrong_receipt_domain")
        key=receipt_id(r)
        if key in ids or reviewer_id(r) in {reviewer_id(x) for x in receipts[:len(ids)]}:return result("hold","duplicate_review")
        ids.add(key)
        if (unresolved(r) or adverse_findings(r,q.get("seconds")) or r.get("review_state")!="confirmed"
            or r.get("heard_label") not in LABELS or r.get("label",r.get("heard_label"))!=r.get("heard_label")):
            held=True;continue
        labels.append(r["heard_label"])
        v=r.get("heard_intensity")
        if r.get("intensity_scale")==5 and _number(v) and 1<=v<=5:intensities.append(v)
    if p.read_bytes()!=raw or core.scan_pcm(p)["pcm_sha256"]!=pcm:return result("hold","audio_changed_during_review")
    if held or len(labels)!=len(receipts):return result("hold","uncertain_actual_performance")
    if len(set(labels))!=1:return result("hold","independent_label_disagreement",heard_labels=labels)
    heard=labels[0]
    if heard!=target_label:
        if heard=="neutral" and allow_calm_fallback and "neutral"in scope:
            return result("safe_calm_fallback","actual_neutral_not_target",heard_label=heard)
        return result("hold","confirmed_performance_mismatch",heard_label=heard)
    if target_intensity is not None:
        if len(intensities)!=len(labels):return result("hold","missing_heard_intensity",heard_label=heard)
        if any(abs(v-target_intensity)>intensity_tolerance for v in intensities):
            return result("hold","heard_intensity_outside_target",heard_label=heard,heard_intensities=intensities)
    return result("target_match","actual_target_confirmed",heard_label=heard,heard_intensities=intensities)

def frontend_disagreement(expected,heard, *, phone_alignment_matches):
    """Classify punctuation/space-only text discrepancy for review, not acceptance.

    No phoneme inference, no automatic retry, no override of actual listening.
    """
    if not isinstance(expected,str) or not isinstance(heard,str) or type(phone_alignment_matches) is not bool:
        raise ValueError("invalid readback observation")
    # Only punctuation and whitespace, never a long-vowel kana or other symbol.
    norm=lambda s:"".join(c for c in unicodedata.normalize("NFC",s) if not(c.isspace() or unicodedata.category(c).startswith("P")))
    e,h=norm(expected),norm(heard)
    if not e or not h:state="missing_readback"
    elif phone_alignment_matches:state="existing_phone_match"
    elif e==h:state="possible_frontend_boundary_disagreement"
    else:state="actual_written_difference"
    return dict(disposition=state,requires_actual_listening=True,approved_for_release=False)
