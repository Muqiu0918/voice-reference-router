"""Optional offline structural/attitude audition preview. Legacy choose is unmodified.

No TTS call, reference selection for production, speech recognition, or pitch inference.
"""
from __future__ import annotations

import math
from .evidence import index_conflict
import re
import unicodedata

TIE_MARGIN=.055
COMFORT_GAP_RATIO_MAX=.42
SHORTLIST=20

def norm(s):
    return unicodedata.normalize("NFKC",s).strip()

def ending(text):
    s=norm(text).rstrip("\"'”’」』）)】 ]")
    if re.search(r"[!?]+$",s):
        return "question" if s[-1]=="?" else "emphasis"
    if re.search(r"(?:\.{2,}|…+|[ー〜~])$",s):
        return "suspend"
    s=s.rstrip("。.")
    if re.search(r"(?:ですか|ますか|のか|かい|かな|かしら|よっか|ようか|吗|么|呢)$",s):
        return "question_word"
    if re.search(r"(?:よね|だね|ですね|ね|吧|啦)$",s):
        return "soft_particle"
    if re.search(r"(?:です|ます|でした|ました)$",s):
        return "polite_statement"
    return "ordinary_statement"

def shape(core,text,lang):
    spoken=norm(text)
    units=lambda v: len(core.SEP.sub("",v)) if lang!="en" else len(re.findall(r"[\w']+",v))
    total=max(1,units(spoken))
    ratio=lambda n:min(1.,units(spoken[:n])/total)
    cues=[]
    for category,pattern in core.CUES.get(lang,{}).items():
        for m in re.finditer(pattern,spoken,re.I):
            cues.append((m.start(),(category,(ratio(m.start())+ratio(m.end()))/2)))
    # Retain repeats and order; reference alignment times are optional and not inferred.
    fill_at=[(m["chars"][0],m["token"].casefold()) for m in core.interjections(spoken,lang)]
    if lang=="ja":
        # Plain isolated 「あ」 is missing from the legacy filler lexicon.
        lone=re.compile(r"(?<![^"+core.DELIMS[1:-1]+r"])(?:あ[ーぁ〜~]+|あ)(?=$|"+core.DELIMS+r")")
        fill_at.extend((m.start(),m[0]) for m in lone.finditer(spoken))
    fillers=[(token,ratio(at)) for at,token in sorted(set(fill_at))]
    marks=[]
    for m in re.finditer(r"(?:(?:\.{2,}|…+)|[、,。.!?;:])+|[\r\n]+",spoken):
        at=ratio(m.start())
        if not 0.<at<1.:
            continue
        kind="major" if re.search(r"[。.!?…\r\n]",m[0]) else "minor"
        marks.append((kind,at))
    # A small lexical inventory distinguishes formulaic wording within one
    # broad attitude. It deliberately does not infer a clause's meaning when
    # the literal pattern is not present, or classify the audible delivery.
    act_patterns={
        "ja":{
            "reassurance_wording":r"大丈夫だよ(?:ね)?|無理しないで|気にしないで|心配しないで",
            "invitation_wording":r"一緒に[^。.!?、,]{0,5}(?:行こ(?:う|っか)?|帰ろ(?:う|っか)?|歩こ(?:う|っか)?|遊ぼ(?:う|っか)?)",
        }
    }
    acts=[]
    for tag, pattern in act_patterns.get(lang,{}).items():
        for m in re.finditer(pattern,spoken):
            acts.append((m.start(),(tag,(ratio(m.start())+ratio(m.end()))/2)))
    return {"units":total,"breaks":marks,"phrases":len(marks)+1,"ending":ending(spoken),
            "lexical_cues":[v for _,v in sorted(cues)],"fillers":fillers,
            "speech_act_wording":[v for _,v in sorted(acts)],
            "speech_act_evidence":"known_literal_patterns_only" if acts else "unknown_no_covered_pattern"}

def similarity(xs,ys,placement=True):
    """Ordered soft subsequence: reordering, omissions, repetitions and displacement matter."""
    if not xs and not ys:return 1.
    m=len(ys)
    row=[0.]*(m+1)
    for key,where in xs:
        new=[0.]
        for j,(other,ref) in enumerate(ys,1):
            match=(max(0.,1.-abs(where-ref)/COMFORT_GAP_RATIO_MAX) if placement else 1.) if key==other else 0.
            new.append(max(row[j],new[-1],row[j-1]+match))
        row=new
    return row[-1]/max(1,len(xs),m)

def valid_num(k):
    return isinstance(k,(int,float)) and not isinstance(k,bool) and math.isfinite(k)

def measures(asset):
    """Extract only serialized measured descriptors, not PCM samples."""
    q=asset["quality"]
    active=q.get("active_seconds")
    duration=q.get("seconds")
    units=asset.get("profile",{}).get("text_units")
    if not all(valid_num(v) for v in (active,duration,units)) or not .16<=active<=duration<=90 or units<=0:
        return None,"absent_or_invalid_measured_active_time"
    pauses=q.get("pauses")
    if not isinstance(pauses,list):
        return None,"absent_measured_pause_table"
    left,right=0.,duration; internal=[]
    previous_end=0.; pause_s=0.
    for p in pauses:
        if not isinstance(p,dict):
            return None,"invalid_pause_table"
        a,b,k=p.get("start"),p.get("end"),p.get("position")
        if not valid_num(a) or not valid_num(b) or not 0<=a<b<=duration+.01 or k not in {"initial","medial","final"}:
            return None,"invalid_pause_table"
        if a < previous_end-.001:
            return None,"overlapping_or_unsorted_pause_table"
        previous_end=b
        pause_s+=b-a
        if k=="initial":
            if a>.02 or left!=0.:
                return None,"invalid_initial_pause_extent"
            left=b
        elif k=="final":
            if abs(b-duration)>.021 or right!=duration:
                return None,"invalid_final_pause_extent"
            right=a
        else:internal.append((a,b))
    if active+pause_s>duration+.021:
        return None,"active_time_plus_pauses_exceeds_clip_duration"
    if right<=left or any(not left<=a<b<=right for a,b in internal):
        return None,"inconsistent_pause_table"
    # A measured low-energy region is not identified as breath or emotion.
    mapped=[("gap",((a+b)/2-left)/(right-left)) for a,b in sorted(internal)]
    return {"active_units_per_s":units/active,"pause_ratio_bins":mapped,
            "pause_count":len(mapped),"duration_s":duration},"measured_index_v1"

def rerank(core,index,role,lang,text,tone,root,*,tempo=None,strict_review=False,context=None,allow_filler_variance=False):
    if len(text)>1500 or (context and len(context)>3000):
        raise ValueError("preview only accepts a bounded input utterance/context")
    if tempo is not None and (len(tempo)!=2 or not all(valid_num(v) for v in tempo) or not 0<tempo[0]<=tempo[1]<=100):
        raise ValueError("tempo must be a positive units/s range")
    old=core.choose(index,role,lang,text,tone,root=root,top=SHORTLIST,strict_review=strict_review,context=context)
    target=shape(core,text,lang)
    coarse=old.get("target",{})
    info={
      "mode":"isolated_utterance_shape_preview_v1","role":role,"language":lang,
      "prior_top":old["candidates"][0]["path"] if old["candidates"] else None,
      "prior_status":old["status"],"prior_filters":old["filtered"],
      "shortlist_may_be_truncated":len(old["candidates"])==SHORTLIST,
      "coarse_attitude":coarse.get("tone"),"coarse_attitude_source":coarse.get("tone_evidence"),
      "audible_attitude_status":"abstain_no_target_audio_and_no_independent_listening",
      "target_pitch":"not_inferred_from_text","tempo_range_units_per_s":tempo,
      "target_shape":target,"original_target_text":text,"structural_candidates":[],"suggested_structure_path":None,
      "action":"none_preview_only","approved_for_synthesis":False,"gate":"unchanged",
      "not_a_reviewed_attitude_decision":True,
    }
    if old["status"]=="no_reference":
        return {**info,"shape_status":"abstain_no_safe_reference"}
    if coarse.get("tone") in ("unknown",None) or (coarse.get("cue_conflicts") and not allow_filler_variance):
        return {**info,"shape_status":"abstain_unknown_or_conflicting_coarse_attitude"}
    local_assets=[a for a in index["assets"] if a["role"]==role and a["language"]==lang]
    by_path={a["path"]:a for a in local_assets}
    if len(local_assets)!=len(by_path):
        raise ValueError("ambiguous duplicate reference path in requested scope")
    skipped={}
    scores=[]
    for c in old["candidates"]:
        a=by_path.get(c["path"])
        if a is None or (c["fallback"] and (not allow_filler_variance or c["tone"]!=coarse["tone"])):
            skipped[c["path"]]="fallback_not_promoted";continue
        if a.get("transcript_source")!="manifest":
            skipped[c["path"]]="unverified_transcript_provenance";continue
        measured,why=measures(a)
        if measured is None:
            skipped[c["path"]]=why;continue
        if len(c["reference_text"])>1500:
            skipped[c["path"]]="reference_transcript_outside_preview_bound";continue
        ref=shape(core,c["reference_text"],lang)
        if coarse["tone"] not in ("neutral","question") and not (ref["lexical_cues"] or a["profile"]["tone_evidence"] in ("declared","external_review")):
            skipped[c["path"]]="unsubstantiated_coarse_label";continue
        parts={"ending":(float(target["ending"]==ref["ending"]),.22),
               "phrase_count":(min(target["phrases"],ref["phrases"])/max(target["phrases"],ref["phrases"]),.14),
               "punctuation_layout":(similarity(target["breaks"],ref["breaks"]),.17),
               "text_length":(min(target["units"],ref["units"])/max(target["units"],ref["units"]),.07)}
        if target["fillers"] or ref["fillers"]:
            parts["ordered_fillers"]=(similarity(target["fillers"],ref["fillers"]),.18)
        if target["lexical_cues"] or ref["lexical_cues"]:
            parts["ordered_lexical_cues"]=(similarity(target["lexical_cues"],ref["lexical_cues"]),.19)
        if target["speech_act_wording"] and ref["speech_act_wording"]:
            parts["ordered_speech_act_wording"]=(similarity(target["speech_act_wording"],ref["speech_act_wording"]),.23)
        if target["breaks"] or measured["pause_ratio_bins"]:
            parts["estimated_pause_layout"]=(similarity([("gap",at) for _,at in target["breaks"]],
                                                       measured["pause_ratio_bins"]),.13)
        if tempo is not None:
            rate=measured["active_units_per_s"];lo,hi=tempo
            v=1. if lo<=rate<=hi else math.exp(-2*abs(math.log(rate/(lo if rate<lo else hi))))
            parts["explicit_measured_tempo_fit"]=(v,.21)
        val=sum(v*w for v,w in parts.values())/sum(w for _,w in parts.values())
        scores.append({"path":c["path"],"prior_score":c["score"],"structure_score":round(val,5),
                       "explain":{k:round(v,4) for k,(v,_) in parts.items()},"reference_shape":ref,
                       "measured":measured,"measure_provenance":why,
                       "reference_attitude_source":a["profile"]["tone_evidence"],
                       "filler_location_mismatch":bool(target["fillers"] or ref["fillers"]) and similarity(target["fillers"],ref["fillers"])<.74,
                       "reference_exact_filler_timings":sum(bool(m.get("timing")) for m in a["profile"].get("interjections",[])),
                       "target_filler_audio_timing":"unknown_text_only"})
    scores.sort(key=lambda row:(-row["structure_score"],-row["prior_score"],row["path"]))
    info.update(structural_candidates=scores,skipped=skipped)
    if not scores:
        return {**info,"shape_status":"abstain_no_measured_nonfallback_reference"}
    if scores[0]["structure_score"]<.55 or len(scores)>1 and scores[0]["structure_score"]-scores[1]["structure_score"]<TIE_MARGIN:
        return {**info,"shape_status":"abstain_insufficient_or_tied_structure"}
    return {**info,"shape_status":"structural_hint_not_audibly_verified","suggested_structure_path":scores[0]["path"],
            "degraded":scores[0]["filler_location_mismatch"]}

def with_attitude_policy(core,index,role,lang,text,root,policy,*,tempo=None,context=None):
    """Experimental tiered fallback using a caller-reviewed, PCM-bound role card."""
    ident=lambda s:isinstance(s,str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,39}",s) is not None
    if (policy.get("schema")!="utterance-attitude-fallback-v1" or policy.get("role")!=role
          or policy.get("language")!=lang or not isinstance(policy.get("policy_provenance"),str)
          or not policy["policy_provenance"].strip()):
        raise ValueError("attitude policy does not match this role/language or lacks provenance")
    g=policy["target"]
    compatibility=policy.get("compatibility",[])
    sources=policy.get("receipts",[])
    if not isinstance(g,dict) or not isinstance(compatibility,list) or not isinstance(sources,list):
        raise ValueError("target, compatibility and receipts must use the declared object/array shapes")
    if not all(isinstance(x,dict) for x in compatibility+sources):
        raise ValueError("compatibility and receipt entries must be objects")
    level=lambda n:type(n) is int and 0<=n<=3
    valences={"positive","negative","neutral"}
    if not ident(g.get("label")) or not ident(g.get("family")) or not level(g.get("intensity")) or g.get("coarse") not in core.TONES-{"unknown"} or g.get("valence") not in valences:
        raise ValueError("malformed desired attitude")
    near={}
    for a in compatibility:
        if (not ident(a.get("label")) or not a.get("family")==g["family"] or a.get("valence")!=g["valence"]
             or a.get("coarse") not in core.TONES-{"unknown","neutral"} or not valid_num(a.get("distance"))
             or not 0<a["distance"]<=5 or a["label"] in near or not isinstance(a.get("evidence"),str)
             or not a["evidence"].strip()):
            raise ValueError("uncalibrated neighboring attitude")
        near[a["label"]]=a
    neu=policy.get("vetted_neutral")
    if neu is not None and (not isinstance(neu,dict) or not valid_num(neu.get("distance")) or not 5<neu["distance"]<=10
                            or not isinstance(neu.get("evidence"),str) or not neu["evidence"].strip()):
        raise ValueError("unreviewed neutral fallback")
    receipts={}
    for a in sources:
        sha=a.get("pcm_sha256")
        if (not isinstance(sha,str) or not re.fullmatch(r"[0-9a-f]{64}",sha) or sha in receipts
             or not ident(a.get("family")) or not ident(a.get("label")) or not level(a.get("intensity"))
             or a.get("coarse") not in core.TONES-{"unknown"} or a.get("valence") not in valences
             or a.get("stability") not in {"reviewed_stable","unstable","not_reviewed"}
             or not isinstance(a.get("reviewer"),str) or not a["reviewer"].strip()
             or not isinstance(a.get("evidence"),str) or not a["evidence"].strip()):
            raise ValueError("missing or invalid PCM-bound review")
        receipts[sha]=a
    # Admission before the legacy display limit. Audit ownership on the FULL
    # import before grouping, otherwise filtering the index could hide a
    # conflicting path/PCM from another role or language.
    assets=index["assets"]
    if index.get("schema_version")!=core.SCHEMA or lang not in core.LANGS or not text.strip():
        raise ValueError("invalid preview index or request")
    local_assets=[a for a in assets if a["role"]==role and a["language"]==lang]
    by_path={a["path"]:a for a in local_assets}
    if len(local_assets)!=len(by_path):
        raise ValueError("ambiguous duplicate reference path in requested scope")
    _, conflict=core.reference_ownership(assets,root)
    eligible=[]
    blocked=[]
    lanes={}
    prior_by_path={}
    for row in local_assets:
        path=row["path"]; q=row["quality"]
        r=receipts.get(q.get("pcm_sha256"))
        def block(reason):
            blocked.append({"path":path,"reason":reason,"prosody_structure_distance":None})
        if conflict(row,role,lang):
            block("reference_owner_conflict")
            continue
        if index_conflict(q) or q.get("state")!="pass_basic" or q.get("external_review",{}).get("decision")!="pass":
            block("technical_or_external_review_not_passed")
            continue
        if not r or r["coarse"]!=row["profile"]["tone"] or r["stability"]!="reviewed_stable":
            block("no_matching_stable_audition_receipt")
            continue
        if r["coarse"]=="neutral" and r["valence"]!="neutral":
            block("neutral_receipt_has_incompatible_valence")
            continue
        n=near.get(r["label"])
        if (r["label"],r["family"],r["coarse"],r["intensity"],r["valence"])==(g["label"],g["family"],g["coarse"],g["intensity"],g["valence"]):
            tier=0; distance_a=0.
        elif (n and r["coarse"]==n["coarse"] and r["family"]==g["family"] and r["valence"]==g["valence"] and r["intensity"]<g["intensity"]):
            tier=1; distance_a=float(n["distance"])
        elif (neu and r["coarse"]=="neutral" and r["family"]=="neutral" and
              r["label"]=="neutral" and r["intensity"]==0 and r["valence"]=="neutral"):
            tier=2; distance_a=float(neu["distance"])
        else:
            block("not_declared_compatible_or_not_lower_intensity")
            continue
        prior_by_path[path]=(tier,distance_a)
        lanes.setdefault(r["coarse"],[]).append(row)
    for lane, group in sorted(lanes.items()):
        # Preserve the real legacy source-hash/fence/measurement workflow. Each
        # admitted row is examined: the top-20 limit now only bounds one chunk.
        for i in range(0,len(group),SHORTLIST):
            subset={**index,"assets":group[i:i+SHORTLIST]}
            result=rerank(core,subset,role,lang,text,lane,root,tempo=tempo,strict_review=True,
                          context=context,allow_filler_variance=True)
            scored=result["structural_candidates"]
            seen={x["path"] for x in scored}
            for row in subset["assets"]:
                if row["path"] not in seen:
                    blocked.append({"path":row["path"],"reason":result.get("skipped",{}).get(
                        row["path"],"no_source_verified_structural_descriptor"),
                        "prosody_structure_distance":None})
            for x in scored:
                path=x["path"]
                tier,distance_a=prior_by_path[path]
                distance=round(10*(1-x["structure_score"]),4)
                if distance>4.5:
                    blocked.append({"path":path,"reason":"structural_distance_above_guardrail",
                                   "prosody_structure_distance":distance})
                    continue
                reason=("exact_reviewed_attitude","declared_compatible_lower_intensity","vetted_same_role_neutral")[tier]
                eligible.append({**x,"tier":tier,"reason":reason,"degraded":tier!=0 or x["filler_location_mismatch"],
                                 "attitude_distance":distance_a,"prosody_structure_distance":distance,
                                 "confidence":"reviewed_reference_metadata_not_audible_target_match"})
    eligible.sort(key=lambda x:(x["tier"],x["attitude_distance"],x["prosody_structure_distance"],x["path"]))
    key=lambda x:by_path[x["path"]]["quality"]["pcm_sha256"]
    unique={}
    for row in eligible:
        unique.setdefault(key(row),row)
    eligible=list(unique.values())
    picked=eligible[0] if eligible else None
    # If two candidates are genuinely close in the same audited tier, don't
    # present alphabetical order as a recommendation.
    if len(eligible)>=2 and eligible[1]["tier"]==picked["tier"] and eligible[1]["attitude_distance"]==picked["attitude_distance"] and eligible[1]["prosody_structure_distance"]-picked["prosody_structure_distance"]<.55:
        picked=None
    return {
      "mode":"isolated_tiered_attitude_preview_v1","role":role,"language":lang,
      "requested_attitude":g,"original_target_text":text,
      "target_filler_audio_timing":"unknown_text_only","ranking_status":"audition_candidate" if picked else "hold_no_safe_distinct_candidate",
      "path_for_optional_local_audition":picked["path"] if picked else None,
      "degraded":picked["degraded"] if picked else None,"candidates":eligible[:SHORTLIST],
      "eligible_after_exact_pcm_dedup":len(eligible),"display_limit":SHORTLIST,
      "blocked":sorted(blocked,key=lambda x:x["path"]),
      "distance_semantics":{"attitude":"0 exact, otherwise caller-declared step in role card, not quality score",
                            "prosody_structure":"0–10 deterministic text/pause/rate mismatch; not perceptual prosody quality"},
      "audible_attitude_status":"abstain_no_target_audio_and_no_independent_listening",
      "action":"none_preview_only","approved_for_synthesis":False,"gate":"unchanged",
    }


def preview_select(index,role,language,text,tone=None,*,root,tempo=None,strict_review=False,context=None,attitude_policy=None):
    """Rank a local audition only. Never trim, synthesize, or authorize a release."""
    from . import core
    if attitude_policy is not None:
        if tone is not None or not isinstance(attitude_policy,dict):
            raise ValueError("provide one reviewed attitude policy, not an independent tone override")
        r=with_attitude_policy(core,index,role,language,text,root,attitude_policy,tempo=tempo,context=context)
        r["status"]="preview_only" if r["path_for_optional_local_audition"] else "hold"
    else:
        r=rerank(core,index,role,language,text,tone,root,tempo=tempo,strict_review=strict_review,context=context)
        r["status"]="preview_only" if r["suggested_structure_path"] else "hold"
    return r
