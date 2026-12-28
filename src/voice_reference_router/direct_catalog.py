"""Direct source-WAV attitude receipts for an opt-in audition lane.
A heard reference label is evidence of the *source*, not a text prediction or final TTS approval.
"""
from collections import Counter
from hashlib import sha256
import re
import math
from .evidence import index_conflict, span_ok
import unicodedata
from . import core
from .evidence import adverse_findings, unresolved
from .calibration import LABELS, text_scope
from .utterance_shape import shape,similarity,measures
SHA=re.compile("[a-f0-9]{64}")

def _key(r):
    fields=(r.get("role"),r.get("language"),r.get("pcm_sha256"))
    if not all(isinstance(x,str) and x.strip() for x in fields) or not SHA.fullmatch(fields[-1]):
        raise ValueError("invalid direct review identity")
    return fields

def _number(v):
    return type(v) in (int,float) and math.isfinite(v)

def _delivery_policy(p):
    """Explicit caller intent, never an inferred target audio or an invented perceptual score."""
    if p is None:return None
    if not isinstance(p,dict) or set(p)-{"intensity","intensity_tolerance","pace_units_per_sec","reference_seconds","verify_onset","reason"}:
        raise ValueError("invalid delivery policy")
    if not isinstance(p.get("reason"),str) or not p["reason"].strip():
        raise ValueError("delivery preference needs an explicit reason")
    result=dict(p)
    if "verify_onset" in p and type(p["verify_onset"]) is not bool:raise ValueError("verify_onset must be boolean")
    if "intensity" in p:
        if not _number(p["intensity"]) or not 1<=p["intensity"]<=5 or not _number(p.get("intensity_tolerance")) or not 0<=p["intensity_tolerance"]<=4:
            raise ValueError("explicit 1–5 intensity and tolerance required")
    elif "intensity_tolerance" in p:raise ValueError("tolerance without target intensity")
    for field,hi in (("pace_units_per_sec",100),("reference_seconds",90)):
        if field in p:
            v=p[field]
            if not isinstance(v,(tuple,list)) or len(v)!=2 or not all(_number(i) for i in v) or not 0<v[0]<=v[1]<=hi:
                raise ValueError("invalid explicit delivery range")
    return result

def _delivery_fit(policy,receipt,asset):
    """Separate actual heard intensity and measured speech rate; missing means HOLD."""
    parts={}
    if policy is None:return parts,None
    if "reference_seconds" in policy:
        sec=asset["quality"].get("seconds");lo,hi=policy["reference_seconds"]
        if not _number(sec) or not lo<=sec<=hi:return None,"engine_reference_duration"
        parts["source_duration_seconds"]=sec
    if "intensity" in policy:
        v=receipt.get("intensity")
        if receipt.get("intensity_scale")!=5 or not _number(v) or not 1<=v<=5:
            return None,"missing_heard_intensity"
        d=abs(v-policy["intensity"])
        if d>policy["intensity_tolerance"]:return None,"heard_intensity_outside_target"
        parts.update(heard_intensity=v,heard_intensity_difference=d,heard_intensity_scale=5)
    if "pace_units_per_sec" in policy:
        m,why=measures(asset)
        if m is None:return None,"missing_measured_pace"
        v=m["active_units_per_s"];lo,hi=policy["pace_units_per_sec"]
        if not lo<=v<=hi:return None,"measured_pace_outside_target"
        parts.update(active_units_per_sec=v,measured_pace_provenance=why,
                     measured_pace_center_distance=abs(math.log(v/math.sqrt(lo*hi))))
    return parts,None

def _verified_onset(wanted, receipt, duration=None):
    """A literal transcript cue cannot certify the heard initial filler."""
    proof=receipt.get("onset_review_sha256")
    if (not isinstance(proof,str) or not SHA.fullmatch(proof) or
        receipt.get("onset_review_method") not in ("native_audio_blind","human_audio") or
        not isinstance(receipt.get("onset_evidence"),str) or not receipt["onset_evidence"].strip()):
        return "missing_actual_onset_review"
    kind=receipt.get("onset_kind")
    if kind not in ("lexical","nonlexical","none","uncertain") or kind=="uncertain":
        return "heard_onset_uncertain"
    if (receipt.get("onset_disambiguation_uncertainty","") not in ("",None,"无明显疑点")
            or receipt.get("onset_uncertainty","") not in ("",None,"无明显疑点")
            or receipt.get("onset_human_rejected",False) is not False):
        return "heard_onset_uncertain"
    if "onset_syllables" in receipt:
        count=receipt["onset_syllables"]
        if type(count) is not int or count<0 or (kind=="lexical" and count==0):
            return "invalid_onset_syllables"
    if "onset_approx_start" in receipt or "onset_approx_end" in receipt:
        start,end=receipt.get("onset_approx_start"),receipt.get("onset_approx_end")
        absent=(kind=="none" and "onset_approx_start" in receipt and "onset_approx_end" in receipt
                and start is None and end is None)
        if not absent and not span_ok(start,end,duration):
            return "invalid_onset_interval"
    tokens=[x for x,at in wanted["fillers"] if at<=.08]
    if not tokens:
        if kind!="none":return "unexpected_heard_onset"
        count=receipt.get("onset_syllables",0)
        if receipt.get("heard_onset") not in ("",None) or count!=0:
            return "inconsistent_absent_onset"
        return None
    if kind!="lexical":return "nonlexical_or_missing_heard_filler"
    heard=receipt.get("heard_onset")
    norm=lambda x:unicodedata.normalize("NFKC",x).strip().casefold() if isinstance(x,str) else ""
    if norm(heard)!=norm(tokens[0]):return "heard_filler_mismatch"
    return None

def direct_reference_preview(dictionary, role, language, text, *, root, target_intent,
                             desired_label, target_reason, direct_reviews, allowed=None, permit_neutral=False, top=20, delivery=None):
    """Rank verified same-role WAVs by heard label, then utterance shape.
    Source transcript can disagree with heard attitude. Target scope cannot.
    Every returned source remains an audition candidate requiring independent output review.
    """
    if (dictionary.get("schema")!="voice-dictionary-v1" or language not in core.LANGS or
        not isinstance(text,str) or not text.strip() or len(text)>1500 or
        not isinstance(target_reason,str) or not target_reason.strip() or
        desired_label not in LABELS or not type(permit_neutral) is bool or type(top) is not int or not 1<=top<=20):
        raise ValueError("invalid direct audition request")
    delivery=_delivery_policy(delivery)
    scope=text_scope(target_intent,allowed)
    if desired_label not in scope:
        return {"status":"hold","reason":"target_intent_conflict","candidates":[],"held":{"target_intent_conflict":1},
                "eligible_before_display_limit":0,"approved_for_release":False,"reference_selection":"direct_source_audio_audition"}
    records={}
    other_identity=set()
    for r in direct_reviews:
        k=_key(r)
        if k[:2]!=(role,language):other_identity.add(k[-1])
        if k in records:raise ValueError("duplicate source review")
        if (not isinstance(r.get("source_sha256"),str) or not SHA.fullmatch(r["source_sha256"])
            or r.get("method") not in ("native_audio_blind","human_audio")
            or not isinstance(r.get("reviewer"),str) or not r["reviewer"].strip()
            or not isinstance(r.get("reason"),str) or not r["reason"].strip()
            or r.get("label") not in LABELS|{None} or r.get("domain")!="reference"
            or r.get("review_state") not in ("audition","hold")):
            raise ValueError("invalid source review receipt")
        records[k]=r
    assets=dictionary["index"]["assets"]; _,conflict=core.reference_ownership(assets,root)
    wanted=shape(core,text,language);out=[];held=Counter()
    for a in assets:
        if (a["role"],a["language"])!=(role,language):continue
        q=a["quality"];h=q.get("pcm_sha256")
        if index_conflict(q) or q.get("state")!="pass_basic" or conflict(a,role,language) or not a["transcript"].strip():
            held["technical_or_identity"]+=1;continue
        r=records.get((role,language,h))
        if (not r or h in other_identity or unresolved(r,states=("audition",)) or adverse_findings(r,q.get("seconds"))
                or r.get("target_hidden",True) is not True or r["label"] is None
                or r.get("heard_label",r["label"])!=r["label"]):
            held["missing_or_uncertain_direct_review"]+=1;continue
        if r["source_sha256"]!=a.get("source_sha256"):
            held["source_binding_mismatch"]+=1;continue
        label=r["label"]
        if label==desired_label:tier=0
        elif permit_neutral and label=="neutral" and "neutral" in scope:tier=1
        else:held["incompatible_target_emotion"]+=1;continue
        try:
            p=core.safe_path(root,a["path"])
            if sha256(p.read_bytes()).hexdigest()!=a["source_sha256"] or core.scan_pcm(p)["pcm_sha256"]!=h:
                held["source_or_pcm_changed"]+=1;continue
        except (ValueError,OSError):held["source_unavailable"]+=1;continue
        delivery_fit,why=_delivery_fit(delivery,r,a)
        if why:held[why]+=1;continue
        if delivery is not None and delivery.get("verify_onset",False):
            why=_verified_onset(wanted,r,q.get("seconds"))
            if why:held[why]+=1;continue
            delivery_fit["actual_onset_verified"]=True
        ref=shape(core,a["transcript"],language)
        f=similarity(wanted["fillers"],ref["fillers"]) if wanted["fillers"] or ref["fillers"] else 1.
        if f<.74:held["filler_mismatch"]+=1;continue
        s=(float(wanted["ending"]==ref["ending"])+min(wanted["units"],ref["units"])/max(1,wanted["units"],ref["units"])+similarity(wanted["breaks"],ref["breaks"])+f)/4
        if s<.55:held["structure_mismatch"]+=1;continue
        out.append({"role":role,"language":language,"path":a["path"],"reference_text":a["transcript"],"pcm_sha256":h,
                    "emotion_tier":tier,"label":label,"structure_distance":round(10*(1-s),4),
                    "delivery_fit":delivery_fit,"source_stance":r.get("stance"),
                    "decision":"direct_reviewed_candidate","audio_reason":r["reason"],"text_reason":target_reason,
                    "source_evidence_method":r["method"],"approved_for_release":False})
    out.sort(key=lambda c:(c["emotion_tier"], c["delivery_fit"].get("heard_intensity_difference",0), c["delivery_fit"].get("measured_pace_center_distance",0), c["structure_distance"],c["pcm_sha256"],c["path"]))
    unique={}
    for c in out:unique.setdefault(c["pcm_sha256"],c)
    out=list(unique.values())
    return {"status":"audition_candidate" if out else "hold","candidates":out[:top],"held":dict(held),
            "eligible_before_display_limit":len(out),"approved_for_release":False,
            "reference_selection":"direct_source_audio_audition"}
