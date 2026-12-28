"""Experimental acoustic emotion evidence; never converts a model prediction into a
human/direct-WAV review or exact fine-grained speech-intent label."""
from __future__ import annotations
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
import math
from .evidence import index_conflict
import re
import tempfile
from . import core
from .utterance_shape import shape, similarity

EMOTIONS={"angry","disgusted","fearful","happy","neutral","other","sad","surprised","unknown"}
USEFUL=EMOTIONS-{"other","unknown"}
HASH=re.compile(r"[a-f0-9]{64}")

def emotion2vec_scores(raw):
    """Parse FunASR emotion2vec+ labels/scores without importing or loading weights.
    Accepts known bilingual labels or the empty final unknown label; no guessed ordering."""
    if not isinstance(raw,list) or len(raw)!=1 or not isinstance(raw[0],dict):
        raise ValueError("expected exactly one FunASR result for one WAV")
    labels,scores=raw[0].get("labels"),raw[0].get("scores")
    if not isinstance(labels,list) or scores is None or len(labels)!=len(scores) or not labels:
        raise ValueError("invalid classifier output")
    result={}
    for label,score in zip(labels,scores):
        if not isinstance(label,str):raise ValueError("invalid label")
        key=label.split("/")[-1].strip().lower() or "unknown"
        if key in {"<unk>","emo_unknown","unknown_emo"}: key="unknown"
        if key not in EMOTIONS or key in result:raise ValueError("unknown or repeated acoustic label")
        if isinstance(score,bool):raise ValueError("invalid score")
        try: v=float(score)
        except (TypeError,ValueError):raise ValueError("invalid score") from None
        if not math.isfinite(v) or not 0<=v<=1:raise ValueError("out-of-range score")
        result[key]=v
    if not {"neutral","sad","happy","angry"}<=set(result) or not .95<=sum(result.values())<=1.05:
        raise ValueError("missing classes or scores not normalized")
    return result

def assess_scores(scores, *, min_score=.75, min_margin=.2):
    """Thresholds are configurable, uncalibrated defaults, not probabilities of truth."""
    if not 0<min_score<=1 or not 0<min_margin<=1:raise ValueError("invalid thresholds")
    ranked=sorted(scores.items(),key=lambda x:(-x[1],x[0]))
    top,second=ranked[:2]
    margin=top[1]-second[1]
    passed=top[0] in USEFUL and top[1]>=min_score and margin>=min_margin
    return {"label":top[0] if passed else None,"top_label":top[0],"top_score":top[1],"margin":margin,
            "status":"model_candidate" if passed else "uncertain",
            "uncalibrated":True,"scores":scores}

def annotate_dictionary(dictionary, root, *, classify, provider_id, model_revision,
                        role=None, min_score=.75, min_margin=.2, limit=None):
    """A caller-supplied local classifier reads a frozen WAV; no network in core.
    The result is bound to exact current PCM and source bytes. Existing text-side
    metadata, review fields and rank are not modified."""
    if dictionary.get("schema")!="voice-dictionary-v1":raise ValueError("dictionary schema")
    if not isinstance(provider_id,str) or not provider_id.strip() or not isinstance(model_revision,str) or not model_revision.strip():
        raise ValueError("provider and actual pinned revision required")
    if limit is not None and (type(limit) is not int or limit<1):raise ValueError("invalid limit")
    data=deepcopy(dictionary); assets=data["index"]["assets"]
    _,conflict=core.reference_ownership(assets,root)
    counts={"processed":0,"model_candidate":0,"uncertain":0,"held":0}
    for row in assets:
        if role and row["role"]!=role:continue
        if limit is not None and counts["processed"]>=limit:break
        row.pop("acoustic_emotion",None)
        q=row["quality"];h=q.get("pcm_sha256")
        if index_conflict(q) or q.get("state")!="pass_basic" or not isinstance(h,str) or not HASH.fullmatch(h) or conflict(row,row["role"],row["language"]):
            counts["held"]+=1;continue
        counts["processed"]+=1
        try:
            original=core.safe_path(root,row["path"]).read_bytes()
            if sha256(original).hexdigest()!=row["source_sha256"]:raise ValueError("changed source")
            with tempfile.TemporaryDirectory(prefix="acoustic-evidence-") as folder:
                frozen=Path(folder)/"input.wav";frozen.write_bytes(original)
                if core.scan_pcm(frozen)["pcm_sha256"]!=h:raise ValueError("PCM mismatch")
                raw=classify(frozen)
                if sha256(frozen.read_bytes()).hexdigest()!=row["source_sha256"]:raise ValueError("changed classifier input")
            result=assess_scores(emotion2vec_scores(raw),min_score=min_score,min_margin=min_margin)
            row["acoustic_emotion"]={**result,"provider":provider_id,"model_revision":model_revision,
                "role":row["role"],"language":row["language"],"pcm_sha256":h,
                "source_sha256":row["source_sha256"],"evidence_type":"local_audio_model_prediction_not_listening"}
            counts[result["status"]]+=1
        except Exception as error:
            row["acoustic_emotion"]={"status":"unavailable","error_type":type(error).__name__}
            counts["held"]+=1
    data["acoustic_summary"]={"counts":counts,"provider":provider_id,"model_revision":model_revision,
                               "thresholds":{"min_score":min_score,"min_margin":min_margin}}
    return data

def acoustic_preview(dictionary, role, language, text, *, root, target_emotion,
                     provider_id, model_revision, permit_neutral=False, top=20):
    """Full-pool experimental ranker; audio emotion first, then utterance shape.
    It only proposes audition candidates, never claims fine-grained emotion or final release."""
    if (dictionary.get("schema")!="voice-dictionary-v1" or target_emotion not in USEFUL or
        language not in core.LANGS or not text.strip() or len(text)>1500 or not 1<=top<=20 or type(permit_neutral) is not bool
        or not provider_id or not model_revision):
        raise ValueError("invalid acoustic preview request")
    assets=dictionary["index"]["assets"]; _,conflict=core.reference_ownership(assets,root)
    wanted=shape(core,text,language);candidates=[];rejected=0
    for a in assets:
        if (a["role"],a["language"])!=(role,language):continue
        r=a.get("acoustic_emotion",{});q=a["quality"]
        if (r.get("evidence_type")!="local_audio_model_prediction_not_listening" or r.get("status")!="model_candidate"
            or r.get("provider")!=provider_id or r.get("model_revision")!=model_revision
            or (r.get("role"),r.get("language"))!=(role,language)
            or r.get("pcm_sha256")!=q.get("pcm_sha256") or r.get("source_sha256")!=a.get("source_sha256")
            or index_conflict(q) or q.get("state")!="pass_basic" or conflict(a,role,language) or not a["transcript"].strip()):
            rejected+=1;continue
        try:
            parsed=emotion2vec_scores([{"labels":list(r["scores"]),"scores":list(r["scores"].values())}])
            top_label=max(parsed,key=parsed.get)
            if (r.get("label") != top_label or r.get("top_score") != parsed[top_label] or
                r.get("label") not in USEFUL):raise ValueError("invalid evidence")
        except (ValueError,TypeError,KeyError,AttributeError):
            rejected+=1;continue
        label=r.get("label")
        if label==target_emotion:tier=0
        elif permit_neutral and label=="neutral":tier=1
        else:rejected+=1;continue
        try:
            if sha256(core.safe_path(root,a["path"]).read_bytes()).hexdigest()!=a["source_sha256"]:
                rejected+=1;continue
        except (OSError,ValueError):rejected+=1;continue
        ref=shape(core,a["transcript"],language)
        parts=[float(wanted["ending"]==ref["ending"]),
               min(wanted["units"],ref["units"])/max(1,wanted["units"],ref["units"]),
               similarity(wanted["breaks"],ref["breaks"])]
        if wanted["fillers"] or ref["fillers"]:
            filler_fit=similarity(wanted["fillers"],ref["fillers"])
            if filler_fit<.74:rejected+=1;continue
            parts.append(filler_fit)
        score=sum(parts)/len(parts)
        if score<.55:rejected+=1;continue
        # Keep prosody scoring separate: neither model label nor words prove target inflection.
        candidates.append({"role":role,"language":language,"path":a["path"],"reference_text":a["transcript"],
                           "pcm_sha256":q["pcm_sha256"],"emotion_tier":tier,"acoustic_label":label,
                           "uncalibrated_model_score":r["top_score"],"structure_distance":round(10*(1-score),4),
                           "reviewed":q.get("external_review",{}).get("decision")=="pass"})
    candidates.sort(key=lambda x:(x["emotion_tier"],x["structure_distance"],-x["uncalibrated_model_score"],x["path"]))
    uniq={}
    for c in candidates:uniq.setdefault(c["pcm_sha256"],c)
    ordered=list(uniq.values())
    return {"status":"audition_candidate" if ordered else "hold","candidates":ordered[:top],
            "eligible_before_display_limit":len(ordered),"rejected":rejected,"target_emotion":target_emotion,
            "approved_for_release":False,"evidence":"uncalibrated audio classification; separate independent listening required"}
