"""Text scope + actual audio evidence calibration. All three channels are distinct:
context/text suggestion, local audio-model prediction, independent direct review.
No self-reported model confidence is accepted as ground-truth confidence."""
from __future__ import annotations
from collections import defaultdict,Counter
import math
from .evidence import index_conflict
import re

LABELS={"neutral","happy","sad","angry","fearful","disgusted","surprised"}
TIMBRE_INTENTS={"daily","comfort","encourage","question","tease","compliment","hesitate","apology","gratitude","explain","refuse","warn","complain","excited","other"}
SHA=re.compile("[0-9a-f]{64}")
METHODS={"native_audio_blind","human_audio"}
# These are default *text-side candidate ranges*, not a universal mapping from
# words to emotion. The planner may explicitly narrow the list using context.
SCOPE={
    "daily":("neutral",), "comfort":("neutral","sad"), "encourage":("neutral","happy"),
    "question":("neutral","surprised"), "tease":("neutral","happy"),
    "compliment":("neutral","happy"), "hesitate":("neutral","fearful"),
    "apology":("neutral","sad"), "gratitude":("neutral","happy"),
    "explain":("neutral",), "refuse":("neutral","angry"),
    "warn":("neutral","angry","fearful"), "complain":("neutral","angry","sad","disgusted"),
    "excited":("happy","surprised"), "other":(),
}
def text_scope(intent, proposed=None):
    if intent not in TIMBRE_INTENTS:raise ValueError("unknown speech intent")
    broad=SCOPE[intent]
    if proposed is None:return list(broad)
    if not isinstance(proposed,list) or len(set(proposed))!=len(proposed) or any(x not in broad for x in proposed):
        raise ValueError("text planner may narrow its allowed scope, not silently replace it")
    return proposed[:]

def sensevoice_tag(raw):
    """Read only prefix tokens emitted from the audio model, not recognized words.
    No numerical score: the provider's tag does not include calibrated confidence."""
    if not isinstance(raw,list) or len(raw)!=1 or not isinstance(raw[0],dict) or not isinstance(raw[0].get("text"),str):
        raise ValueError("expected one audio inference result")
    prefix=re.match(r"(?:<\|[^|>]+\|>)+",raw[0]["text"])
    tags=re.findall(r"<\|([^|>]+)\|>",prefix.group(0)) if prefix else []
    emos=[t.lower() for t in tags if t.lower() in LABELS or t.upper() in {"EMO_UNKNOWN","UNKNOWN_EMO"}]
    return {"label":emos[0] if len(emos)==1 and emos[0] in LABELS else None,
            "tags":tags,"confidence":None,"source":"raw_audio_tags_not_transcript"}

def _binding(row):
    if not isinstance(row,dict):raise ValueError("invalid evidence row")
    h=row.get("pcm_sha256");role=row.get("role");lang=row.get("language")
    if not isinstance(h,str) or not SHA.fullmatch(h) or not isinstance(role,str) or not role.strip() or not isinstance(lang,str) or not lang.strip():
        raise ValueError("missing role/language/PCM binding")
    return (role,lang,h)

def _direct(row):
    # Direct review only; a model's generic classifier cannot claim human listening.
    if (row.get("method") not in METHODS or not isinstance(row.get("reason"),str) or not row["reason"].strip()
        or not isinstance(row.get("reviewer"),str) or not row["reviewer"].strip()):
        raise ValueError("missing independent listening evidence")
    label=row.get("label")
    if label is not None and label not in LABELS:raise ValueError("invalid direct label")
    return label

def _model(row):
    if not all(isinstance(row.get(k),str) and row[k].strip() for k in ("provider","revision")):
        raise ValueError("missing model provenance")
    label=row.get("label")
    if label is not None and label not in LABELS:raise ValueError("invalid model label")
    return label

def build_calibration(pairs, *, minimum=10, min_precision=.8, split="calibration"):
    """Role+language+model+predicted-label calibration. Sparse cells never pass.
    A simple conservative Wilson lower bound prevents tiny samples from promoting
    an overconfident model; split is explicit and duplicated PCM forbidden."""
    if type(minimum) is not int or minimum<5 or not .5<=min_precision<=1 or split not in {"calibration","holdout"}:
        raise ValueError("invalid calibration thresholds")
    counts=defaultdict(Counter);seen=set();abstain=0
    for p in pairs:
        b=_binding(p["model"]);d=_binding(p["direct"])
        if b!=d or b[2] in seen:raise ValueError("duplicate or mismatched PCM")
        seen.add(b[2])
        if p.get("split")!=split:raise ValueError("do not mix tuning and held-out examples")
        if p.get("domain") not in {"reference","generated"}:raise ValueError("calibration needs explicit audio domain")
        a=_model(p["model"]);truth=_direct(p["direct"])
        if a is None or truth is None:abstain+=1;continue
        key=(b[0],b[1],p["model"]["provider"],p["model"]["revision"],p["domain"],a)
        counts[key][truth]+=1
    rows=[]
    for key,c in sorted(counts.items()):
        n=sum(c.values());correct=c[key[-1]];v=correct/n
        # 95% Wilson score interval: small n should remain held, even at 100%.
        z=1.96;den=1+z*z/n;lower=(v+z*z/(2*n)-z*math.sqrt((v*(1-v)+z*z/(4*n))/n))/den
        rows.append({"role":key[0],"language":key[1],"provider":key[2],"revision":key[3],"domain":key[4],"predicted_label":key[5],
                     "counts":dict(c),"n":n,"observed_precision":v,"wilson_lower":max(0.,lower),
                     "usable":split=="calibration" and n>=minimum and lower>=min_precision})
    return {"schema":"audio-attitude-calibration-v1","split":split,"minimum":minimum,"min_precision":min_precision,
            "rows":rows,"distinct_pcm":len(seen),"abstain":abstain,
            "training_pcm_sha256":sorted(seen),"notes":"Not global accuracy; role-specific held-out testing required before adoption"}

def reconcile_attitude(text_hint, audio, *, direct=None, calibration=None, domain="reference"):
    """Resolve per-utterance allowable labels without collapsing evidence sources.
    Direct confirmed audio may refine a reference label; a conflicting target text
    intent must remain HOLD, never be silently reworded or overwritten."""
    if domain not in {"reference","generated"}:raise ValueError("invalid audio domain")
    b=_binding(audio);label=_model(audio)
    scope=text_scope(text_hint["intent"],text_hint.get("allowed"))
    if not isinstance(text_hint.get("reason"),str) or not text_hint["reason"].strip():
        raise ValueError("text hint needs explicit context rationale")
    if direct is not None:
        if _binding(direct)!=b:raise ValueError("direct review bound to a different WAV")
        heard=_direct(direct)
        if heard is None:return {"status":"hold","reason":"direct_audio_uncertain","allowed":scope}
        if heard not in scope:return {"status":"hold","reason":"direct_audio_outside_text_scope","allowed":scope,"audio_label":heard}
        return {"status":"direct_reviewed_candidate","label":heard,"allowed":scope,
                "reason":"direct_audio_supports_context","audio_reason":direct["reason"],"text_reason":text_hint["reason"],
                "approved_for_release":False}
    if label is None or label not in scope:return {"status":"hold","reason":"model_uncertain_or_outside_text_scope","allowed":scope}
    if (not calibration or calibration.get("schema")!="audio-attitude-calibration-v1" or calibration.get("split")!="calibration"):
        return {"status":"hold","reason":"no_role_calibration","allowed":scope}
    if b[2] in calibration.get("training_pcm_sha256",[]):
        return {"status":"hold","reason":"training_sample_not_independent","allowed":scope}
    cells=[x for x in calibration["rows"] if (x["role"],x["language"],x["provider"],x["revision"],x["domain"],x["predicted_label"])==(b[0],b[1],audio["provider"],audio["revision"],domain,label)]
    if len(cells)!=1 or not cells[0]["usable"]:
        return {"status":"hold","reason":"insufficient_role_specific_direct_evidence","allowed":scope}
    return {"status":"calibrated_audition_candidate","label":label,"allowed":scope,"text_reason":text_hint["reason"],
            "approved_for_release":False}


def calibrated_reference_preview(dictionary, role, language, text, *, root, desired_label,
                                 text_hints, audio_predictions, direct_reviews,
                                 calibration=None, permit_neutral=False, top=20):
    """Full-pool reference search through the independent text/audio evidence gate.
    Text and listening evidence are per-reference, while desired_label is contextual
    intent for the new line. No unsafe candidate ever becomes a release decision."""
    from hashlib import sha256
    from . import core
    from .utterance_shape import shape, similarity
    if (dictionary.get("schema")!="voice-dictionary-v1" or desired_label not in LABELS or
        language not in core.LANGS or not isinstance(text,str) or not text.strip() or
        not 1<=top<=20 or type(permit_neutral) is not bool):
        raise ValueError("invalid calibrated preview")
    def build_map(rows):
        out={}
        for r in rows:
            b=_binding(r)
            if b in out:raise ValueError("duplicate evidence")
            out[b]=r
        return out
    hints=build_map(text_hints);preds=build_map(audio_predictions);direct=build_map(direct_reviews)
    assets=dictionary["index"]["assets"];_,conflict=core.reference_ownership(assets,root)
    wanted=shape(core,text,language);out=[];held=Counter()
    for a in assets:
        if (a["role"],a["language"])!=(role,language):continue
        q=a["quality"];h=q.get("pcm_sha256");k=(role,language,h)
        if index_conflict(q) or q.get("state")!="pass_basic" or conflict(a,role,language) or not a["transcript"].strip():
            held["technical_or_identity"]+=1;continue
        if k not in hints or k not in preds:
            held["missing_independent_evidence"]+=1;continue
        v=reconcile_attitude(hints[k],preds[k],direct=direct.get(k),calibration=calibration,domain="reference")
        if v["status"]=="hold":
            held[v["reason"]]+=1;continue
        label=v["label"]
        if label==desired_label:tier=0
        elif permit_neutral and label=="neutral":tier=1
        else:held["incompatible_target_emotion"]+=1;continue
        try:
            if sha256(core.safe_path(root,a["path"]).read_bytes()).hexdigest()!=a["source_sha256"]:
                held["source_changed"]+=1;continue
        except (OSError,ValueError):held["source_unavailable"]+=1;continue
        ref=shape(core,a["transcript"],language)
        f=similarity(wanted["fillers"],ref["fillers"]) if wanted["fillers"] or ref["fillers"] else 1.
        if f<.74:held["filler_mismatch"]+=1;continue
        s=(float(wanted["ending"]==ref["ending"])+min(wanted["units"],ref["units"])/max(1,wanted["units"],ref["units"])+similarity(wanted["breaks"],ref["breaks"])+f)/4
        if s<.55:held["structure_mismatch"]+=1;continue
        out.append({"role":role,"language":language,"path":a["path"],"reference_text":a["transcript"],"pcm_sha256":h,
                    "emotion_tier":tier,"label":label,"structure_distance":round(10*(1-s),4),
                    "decision":v["status"],"text_reason":v.get("text_reason"),"audio_reason":v.get("audio_reason")})
    out.sort(key=lambda c:(c["emotion_tier"],c["decision"]!="direct_reviewed_candidate",c["structure_distance"],c["path"]))
    unique={}
    for c in out:unique.setdefault(c["pcm_sha256"],c)
    out=list(unique.values())
    return {"status":"audition_candidate" if out else "hold","candidates":out[:top],"held":dict(held),
            "eligible_before_display_limit":len(out),"approved_for_release":False,
            "reference_selection":"text_scope_and_independent_audio_calibration"}

def suggest_scope_revisions(pairs, *, support_minimum=3):
    """Report reasoned context-range expansions for review, never auto-apply.
    Each proposal requires several independent actual-audio reviews, same role,
    language, speech intent and domain. Opposite desired emotions are never
    automatically admitted even if a range suggestion exists."""
    if type(support_minimum) is not int or support_minimum<3:raise ValueError("minimum needs three or more")
    cells=defaultdict(list);seen=set()
    for p in pairs:
        b=_binding(p["direct"]);hint=p["text"]
        if p.get("domain") not in {"reference","generated"} or p.get("split")!="calibration":
            raise ValueError("scope suggestions require explicit calibration domain")
        if b[2] in seen or _binding(hint)!=b:raise ValueError("duplicate or mismatched WAV")
        seen.add(b[2]);label=_direct(p["direct"]);intent=hint["intent"]
        allowed=text_scope(intent,hint.get("allowed"))
        if label is not None and label not in allowed:
            cells[(b[0],b[1],intent,p["domain"],label)].append(
                {"pcm_sha256":b[2],"text_reason":hint.get("reason",""),"direct_reason":p["direct"]["reason"]})
    return [{"role":k[0],"language":k[1],"intent":k[2],"domain":k[3],"observed_outside_label":k[4],
             "distinct_support":len(v),"status":"review_proposal" if len(v)>=support_minimum else "insufficient",
             "evidence":v,"automatically_approved":False} for k,v in sorted(cells.items())]
