
"""Offline reference indexing and deterministic sample selection (schema 1)."""
from __future__ import annotations
from array import array
from .evidence import adverse_findings, index_conflict, unresolved, vetoed
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from pathlib import Path
import json, math, re, sys, wave

SCHEMA = 1
MAX_SECONDS = 90
LANGS = {"ja", "zh", "en"}
TONES = {"neutral", "warm", "playful", "hesitant", "firm", "question", "unknown"}
WORDS = {
    "ja": ("ええと","えーと","えっと","うーん","あの","うん","はい","ああ","ええ","ふふふ","ふふっ","ふふ","あはは","じゃーん","あっ","えっ"),
    "zh": ("这个嘛","那个嘛","嗯","呃","额","唔","哦","啊","哎","嘿嘿","呵呵"),
    "en": ("uh-huh","hmm","well","um","uh","ah","oh","haha"),
}
DELIMS = r"[\s、。，！？；：,.!?;:…—〜～「」『』“”‘’()（）\-]"
SEP = re.compile(DELIMS + "+")
# Conservative cues; these are labels for ranking, not inferred internal emotions.
CUES = {
    "ja": {"warm":r"無理しない|大丈夫だよ|一緒に|気にしないで",
           "playful":r"冗談|ふふ|なんちゃって", "firm":r"やめてくれ|今すぐ|絶対に",
           "hesitant":r"迷[うっ]|どうしよう|かもしれない"},
    "zh": {"warm":r"别勉强|我陪你|慢慢来|不用着急",
           "playful":r"开玩笑|嘿嘿|逗你的", "firm":r"立刻|现在就|别再",
           "hesitant":r"不知道该|我不确定|要不然|有点犹豫"},
    "en": {"warm":r"take your time|i.m here for you|no rush",
           "playful":r"just kidding|haha|gotcha", "firm":r"right now|stop that|do not",
           "hesitant":r"not sure|i wonder if|might be"},
}

def interjections(text, lang, spans=()):
    """Find deliberately punctuated fillers. Timing only comes from actual alignment."""
    if not text.strip(): return []
    options = "|".join(map(re.escape, WORDS.get(lang, ())))
    if not options: return []
    pat = re.compile(r"(?<![^" + DELIMS[1:-1] + r"])(" + options + r")(?=$|" + DELIMS + ")", re.I)
    spans = [s for s in spans if isinstance(s, dict) and all(k in s for k in ("text","start","end"))]
    # A span is accepted only when it explicitly carries exact character offsets.
    aligned = {(s.get("char_start"),s.get("char_end")):s for s in spans
               if isinstance(s.get("char_start"), int) and isinstance(s.get("char_end"), int)}
    pos = []
    for m in pat.finditer(text):
        left,right = SEP.sub("",text[:m.start()]), SEP.sub("",text[m.end():])
        place = "standalone" if not left and not right else "initial" if not left else "final" if not right else "medial"
        s = aligned.get(m.span())
        timing = None
        if s and s["text"] == m[0]:
            start,end = s["start"],s["end"]
            if all(isinstance(x,(int,float)) and math.isfinite(x) for x in (start,end)) and 0 <= start < end:
                timing={"start":round(start,3),"end":round(end,3)}
        pos.append({"token":m[0],"position":place,"chars":list(m.span()),"timing":timing})
    return pos

def text_profile(text, lang, explicit=None, spans=()):
    if explicit is not None and explicit not in TONES: raise ValueError("unsupported tone")
    words = interjections(text,lang,spans)
    hits=[k for k,v in CUES.get(lang,{}).items() if re.search(v,text,re.I)]
    if not hits and re.search(r"[？?]\s*[」”]?$",text): hits=["question"]
    tone = explicit or (hits[0] if len(hits)==1 else "unknown")
    evidence = "declared" if explicit else "lexical_hint" if tone!="unknown" else "insufficient"
    return {"tone":tone,"tone_evidence":evidence,"cue_conflicts":hits if len(hits)>1 else [],
            "interjections":words,"text_units":len(SEP.sub("",text)) if lang!="en" else len(text.split())}

def state(issues):
    if any(i["severity"]=="reject" for i in issues): return "reject"
    if issues: return "review"
    return "pass_basic"

def scan_pcm(path, *, spectral=False):
    """PCM16 WAV. Technical triage, never a perceptual quality guarantee."""
    issues=[]; pauses=[]; flags=[]
    def flag(code,severity,*,start=None,end=None):
        issues.append(dict(code=code,severity=severity,start=start,end=end))
    try:
        with wave.open(str(path),"rb") as f:
            hz,ch,w,n=f.getframerate(),f.getnchannels(),f.getsampwidth(),f.getnframes()
            if w!=2 or not 1<=ch<=2 or not 8000<=hz<=96000:
                raise ValueError("expected PCM16 mono/stereo, 8–96 kHz")
            if n/hz>MAX_SECONDS: raise ValueError(f"clip longer than {MAX_SECONDS}s")
            raw=f.readframes(n)
            if len(raw)!=n*ch*2 or n==0: raise ValueError("truncated or empty PCM")
    except (OSError,EOFError,wave.Error,ValueError) as exc:
        flag("unreadable_pcm16","reject")
        return {"state":"reject","issues":issues,"details":str(exc),"pcm_sha256":None,"pauses":[]}
    a=array("h",raw)
    if sys.byteorder!="little": a.byteswap()
    step=max(1,round(hz*.02))
    peak=max(abs(x) for x in a)
    for start in range(0,n,step):
        values=a[start*ch:min(start+step,n)*ch]
        rms=math.sqrt(sum(x*x for x in values)/len(values))/32768
        zero=all(x==0 for x in values)
        dB=20*math.log10(max(rms,1e-8))
        sat=sum(abs(x)>=32760 for x in values)/len(values)
        flags.append((start,min(start+step,n),dB,zero,sat))
    audible=[x for x in flags if x[2]>=-43]
    def runs(pred):
        i=0
        while i<len(flags):
            if not pred(flags[i]): i+=1; continue
            j=i+1
            while j<len(flags) and pred(flags[j]): j+=1
            yield i,j
            i=j
    sec=lambda p: round(p/hz,4)
    if n/hz<.35: flag("too_short","reject")
    if not audible or sum(x[1]-x[0] for x in audible)/hz<.16: flag("little_audible_signal","reject")
    for i,j in runs(lambda x:x[4]>=.035):
        if j-i>=2:
            flag("sustained_full_scale","reject",start=sec(flags[i][0]),end=sec(flags[j-1][1]))
    if peak>=32760 and not any(i["code"]=="sustained_full_scale" for i in issues):
        flag("isolated_peak_saturation","review")
    for i,j in runs(lambda x:x[2]<-49):
        a0,b=flags[i][0],flags[j-1][1]
        if (b-a0)/hz>=.14:
            pauses.append({"start":sec(a0),"end":sec(b),"position":"initial" if i==0 else "final" if j==len(flags) else "medial"})
    for i,j in runs(lambda x:x[3]):
        a0,b=flags[i][0],flags[j-1][1]
        # Silence is not a reject. Short hard-zero gaps bordered by loud audio can be an edit or dropout.
        if i>0 and j<len(flags) and .04<=(b-a0)/hz<=.25 and min(flags[i-1][2],flags[j][2])>-34:
            flag("internal_hard_zero_candidate","review",start=sec(a0),end=sec(b))
    if spectral:
        from .spectral import stable_high_tone
        issues.extend(stable_high_tone(a,hz,ch))
    fps = sum(x[1]-x[0] for x in audible)/hz
    return dict(state=state(issues),issues=issues,seconds=sec(n),active_seconds=round(fps,4),
                sample_rate=hz,channels=ch,peak_dbfs=round(20*math.log10(max(peak/32768,1e-8)),2),
                pauses=pauses,pcm_sha256=sha256(f"pcm16le:{hz}:{ch}:".encode()+raw).hexdigest(),
                perceptual_review="not_performed",spectral_check=bool(spectral))

def safe_path(root, name):
    if not isinstance(name,str) or not name or "\\" in name: raise ValueError("expected POSIX relative path")
    p=Path(name)
    if p.is_absolute() or ".." in p.parts: raise ValueError("path must remain inside audio root")
    r=Path(root).resolve(); q=(r/p).resolve()
    if not q.is_relative_to(r): raise ValueError("symlink escapes audio root")
    return q

def reference_ownership(rows, root):
    """Conservative identity evidence for an imported index, not an authorization manifest."""
    owners=defaultdict(set)
    keys={}
    root=Path(root).resolve()
    for row in rows:
        name=row["path"]
        if name not in keys:
            try:
                keys[name]=safe_path(root,name)
            except (OSError,RuntimeError,ValueError):
                keys[name]=None
        owner=(row["role"],row["language"])
        for kind,key in (("path",keys[name]),("pcm",row["quality"].get("pcm_sha256")),
                         ("source",row.get("source_sha256"))):
            if key:
                owners[kind,key].add(owner)
    def conflict(row, role, language):
        requested=(role,language)
        return any(owners[kind,key]-{requested} for kind,key in
                   (("path",keys.get(row["path"])),("pcm",row["quality"].get("pcm_sha256")),
                    ("source",row.get("source_sha256"))) if key)
    return keys,conflict

def open_input(root, manifests, asr=None):
    rows=[]; seen=set()
    for role in manifests:
        ident=role["id"]; lang=role["language"]; base=role["directory"]
        if not re.fullmatch(r"[A-Za-z0-9_-]+",ident) or lang not in LANGS or ident in seen:
            raise ValueError("each role needs a unique safe id and supported language")
        seen.add(ident)
        folder=safe_path(root,base)
        if not folder.is_dir(): raise ValueError(f"missing audio directory for role {ident}: {base}")
        meta=role.get("samples",{})
        for item in sorted(folder.rglob("*")):
            if item.suffix.lower()!=".wav" or not item.is_file(): continue
            rel=item.relative_to(Path(root).resolve()).as_posix()
            sample=meta.get(item.relative_to(folder).as_posix(),{})
            rows.append((ident,lang,rel,sample))
    if not rows: raise ValueError("no WAV files found")
    return rows

def build_index(root, roles, jobs=2, asr=None, spectral=False):
    """asr(path, language) -> {text, spans?}; provider optional, no network in core."""
    root=Path(root).resolve()
    inputs=open_input(root,roles)
    def one(x):
        ident,lang,rel,m=x
        try:
            p=safe_path(root,rel)
        except ValueError:
            return dict(role=ident,language=lang,path=rel,source_sha256=None,transcript="",transcript_source="missing",
                        quality=dict(state="reject",issues=[dict(code="path_escape",severity="reject")],pcm_sha256=None,pauses=[]),
                        profile=text_profile("",lang),spoken_units_per_second=None)
        q=scan_pcm(p,spectral=spectral)
        text=m.get("text",""); spans=m.get("spans",[])
        src="manifest" if text else "missing"
        if not text and asr and q["state"]!="reject":
            try:
                a=asr(p,lang);text=a["text"];spans=a.get("spans",[]);src="local_asr" if text else "missing"
            except Exception:
                q["issues"].append(dict(code="asr_failed",severity="review"))
                q["state"]=state(q["issues"]);src="failed"
        prof=text_profile(text,lang,m.get("tone"),spans)
        # Timings outside the recording are never authoritative.
        for mark in prof["interjections"]:
            if mark["timing"] and mark["timing"]["end"]>q.get("seconds",0)+.02:
                mark["timing"]=None
        if not text.strip() and q["state"]!="reject":
            q["issues"].append(dict(code="missing_reference_transcript",severity="review"))
            q["state"]=state(q["issues"])
        return dict(role=ident,language=lang,path=rel,source_sha256=sha256(p.read_bytes()).hexdigest() if q["pcm_sha256"] else None,
                    transcript=text,transcript_source=src,quality=q,profile=prof,
                    spoken_units_per_second=round(prof["text_units"]/q["active_seconds"],2) if q.get("active_seconds") and text else None)
    # A provider can be stateful (e.g. one local ASR process); serialize its calls.
    with ThreadPoolExecutor(max_workers=1 if asr else max(1,min(jobs,16))) as pool:
        rows=list(pool.map(one,inputs))
    roles_by_hash=defaultdict(set); paths=defaultdict(set)
    for r in rows:
        h=r["quality"]["pcm_sha256"]
        if h:roles_by_hash[h].add(r["role"])
        paths[r["path"]].add(r["role"])
    for r in rows:
        h=r["quality"]["pcm_sha256"]
        if len(roles_by_hash.get(h,()))>1 or len(paths[r["path"]])>1:
            r["quality"]["issues"].append(dict(code="cross_role_duplicate_pcm",severity="reject"))
            r["quality"]["state"]="reject"
    return dict(schema_version=SCHEMA,analysis_version="offline-rules-0.1",assets=rows)

def review_index(index, reviews):
    """Merge optional local/model/human reviews by role, language, exact PCM hash."""
    by={}
    for r in reviews:
        key=(r["role"],r["language"],r["pcm_sha256"])
        if key in by: raise ValueError("duplicate review for same identity and PCM")
        if not re.fullmatch("[a-f0-9]{64}",key[2]) or r["decision"] not in ("pass","review","reject"):
            raise ValueError("invalid reviewer decision or PCM hash")
        if not isinstance(r["reviewer"],str) or not r["reviewer"].strip():
            raise ValueError("review provenance required")
        if "tone" in r and r["tone"] not in TONES: raise ValueError("unsupported reviewed tone")
        allowed={"stable_narrow_high_band_candidate","isolated_peak_saturation","internal_hard_zero_candidate"}
        flags=r.get("resolved_flags",[])
        if not isinstance(flags,list) or set(flags)-allowed or (flags and (r["decision"]!="pass" or not r.get("reason"))):
            raise ValueError("clearing a soft signal warning requires pass and a documented reason")
        if vetoed(r):
            # Preserve vetoes through index serialization even on contradictory "pass" records.
            r={**r,"decision":"reject","resolved_flags":[]}
        elif r["decision"]=="pass" and (unresolved(r) or adverse_findings(r)):
            r={**r,"decision":"review","resolved_flags":[]}
        by[key]=r
    copy=json.loads(json.dumps(index)); matched=set()
    for row in copy["assets"]:
        q=row["quality"]
        k=(row["role"],row["language"],q["pcm_sha256"])
        if k not in by: continue
        r=by[k];matched.add(k)
        if vetoed(q.get("external_review",{})):
            # A later score/pass does not silently erase a prior veto.
            q["state"]="reject"
            continue
        if r["decision"]=="pass" and adverse_findings(r,q.get("seconds")):
            r={**r,"decision":"review","resolved_flags":[]}
        if "source_sha256" in r and r["source_sha256"]!=row.get("source_sha256"):
            raise ValueError("index reviewer source hash mismatch")
        q["external_review"]={f:r[f] for f in ("reviewer","decision","reason","findings","human_rejected",
                          "checks","review_state","certainty","uncertainty","source_sha256") if f in r}
        if "findings" in r:
            from .reconcile import link_timing
            if not isinstance(r["findings"],list): raise ValueError("invalid findings")
            q["external_review"]["timing_links"]=link_timing(q["issues"],r["findings"],q.get("seconds"))
        # Keep original technical evidence while explicitly adjudicating a soft warning.
        cleared=set(r.get("resolved_flags",[]))
        if cleared:
            q["external_review"]["resolved_flags"]=sorted(cleared)
            for i in q["issues"]:
                if i["severity"]=="review" and i["code"] in cleared: i["resolved_by"]=r["reviewer"]
            q["state"]=state([i for i in q["issues"] if not i.get("resolved_by")])
        # A reviewer can block a sample but cannot bypass clipping/identity/missing transcript.
        if r["decision"]!="pass":
            q["issues"].append(dict(code="external_"+r["decision"],severity=r["decision"]))
            q["state"]=state(q["issues"])
        if "tone" in r:
            row["profile"].update(tone=r["tone"],tone_evidence="external_review")
    if matched != set(by): raise ValueError("a review does not match the current sample identity or content")
    return copy

def choose(index, role, lang, text, tone=None, *, root, top=3, strict_review=False, context=None, _all=False):
    if index.get("schema_version")!=SCHEMA: raise ValueError("incompatible index schema")
    if not 1<=top<=20 or lang not in LANGS or not text.strip(): raise ValueError("invalid request")
    target=text_profile(text,lang,tone)
    if not tone and target["tone"]=="unknown" and context:
        c=text_profile(context,lang)
        if c["tone"]!="unknown": target.update(tone=c["tone"],tone_evidence="context_hint")
    prefer=target["tone"]
    marks={(x["token"].casefold(),x["position"]) for x in target["interjections"]}
    veto=defaultdict(int); choices=[]
    def rejected(reason): veto.__setitem__(reason,veto[reason]+1)
    paths,conflict=reference_ownership(index["assets"],root)
    for a in index["assets"]:
        if a["role"]!=role or a["language"]!=lang: continue
        q=a["quality"]; p=a["profile"]
        if vetoed(q.get("external_review",{})): rejected("human_rejected");continue
        if q["state"]!="pass_basic": rejected(q["state"]);continue
        if conflict(a,role,lang): rejected("reference_owner_conflict");continue
        if index_conflict(q): rejected("conflicting_external_review");continue
        if strict_review and q.get("external_review",{}).get("decision")!="pass": rejected("unreviewed");continue
        if not a["transcript"].strip(): rejected("transcript_missing");continue
        if p["tone"]!=prefer and p["tone"]!="neutral": rejected("unconfirmed_tone");continue
        if prefer=="unknown" and p["tone"]=="unknown": rejected("unconfirmed_tone");continue
        try:
            path=paths[a["path"]]
            if path is None:
                rejected("sample_unavailable");continue
            if sha256(path.read_bytes()).hexdigest()!=a["source_sha256"]:
                rejected("sample_changed");continue
        except (OSError,ValueError): rejected("sample_unavailable");continue
        refs={(x["token"].casefold(),x["position"]) for x in p["interjections"]}
        positions={x[1] for x in marks}; have={x[1] for x in refs}
        tone_hit=prefer==p["tone"] and prefer!="unknown"
        full_match=marks<=refs
        why=["same_role","same_language","basic_checks_passed","exact_tone" if tone_hit else "neutral_fallback"]
        if marks:
            why.append("all_fillers_and_positions_match" if full_match else "position_only" if positions<=have else "filler_position_unmatched")
        elif not refs: why.append("no_extra_fillers")
        if q.get("external_review",{}).get("decision")=="pass": why.append("external_review_pass")
        ratio=min(p["text_units"],target["text_units"])/max(1,p["text_units"],target["text_units"])
        # Tone match first, then exact filler/position; a neutral reference with the intended filler can beat an uneven fallback.
        score=(55 if tone_hit else 22)+20*len(marks&refs)/max(1,len(marks))+10*len(positions&have)/max(1,len(positions))+8*ratio
        if not marks and refs: score-=14
        if marks and not full_match: score-=17
        if why[-1]=="external_review_pass":score+=5
        fallback=not tone_hit or not full_match
        choices.append(dict(role=role,language=lang,path=a["path"],reference_text=a["transcript"],
                            tone=p["tone"],why=why,score=round(score,2),fallback=fallback,pcm_sha256=q["pcm_sha256"]))
    choices.sort(key=lambda x:(-x["score"],x["path"]))
    unique={};ordered=[]
    for c in choices:
        if c["pcm_sha256"] in unique: rejected("duplicate_pcm");continue
        unique[c["pcm_sha256"]]=True;ordered.append(c)
    choices=ordered
    return dict(schema_version=SCHEMA,status=("selected_with_fallback" if choices[0]["fallback"] else "selected") if choices else "no_reference",
                role=role,language=lang,target=target,candidates=choices if _all else choices[:top],filtered=dict(veto),
                verify_after_render=["technical_triage","transcript_readback","optional_perceptual_review"])
