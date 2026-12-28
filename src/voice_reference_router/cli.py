
from __future__ import annotations
import argparse, json, sys
from hashlib import sha256
from pathlib import Path
import tempfile, os
from .core import build_index, choose, review_index, scan_pcm

def read(p): return json.loads(Path(p).read_text(encoding="utf-8"))
def render(obj,p):
    s=json.dumps(obj,ensure_ascii=False,indent=2,allow_nan=False)+"\n"
    if not p: print(s,end="");return
    path=Path(p)
    t=None
    try:
        with tempfile.NamedTemporaryFile("w",encoding="utf-8",dir=path.parent,delete=False) as f:
            t=Path(f.name);f.write(s)
        os.replace(t,path)
    finally:
        if t and t.exists(): t.unlink()

def optional_asr(model_dir):
    if not model_dir: return None
    m=Path(model_dir)
    if not m.is_dir(): raise ValueError("--asr-model must point to a local CTranslate2 model directory")
    try: from faster_whisper import WhisperModel
    except ImportError as exc: raise ValueError("ASR is optional: install .[asr] or supply transcripts") from exc
    model=WhisperModel(str(m.resolve()),device="cpu",compute_type="int8",local_files_only=True)
    def provider(path,lang):
        segments,_=model.transcribe(str(path),language=lang,word_timestamps=True,condition_on_previous_text=False)
        pieces=[]; spans=[];offset=0
        for seg in segments:
            if not seg.words:
                pieces.append(seg.text);offset+=len(seg.text);continue
            for w in seg.words:
                s=w.word; clean=s.strip().strip("、。，！？；：,.!?;:…—「」『』“”").strip()
                if clean and len(s)>0:
                    a=offset+s.find(clean)
                    spans.append({"text":clean,"start":w.start,"end":w.end,"char_start":a,"char_end":a+len(clean)})
                pieces.append(s);offset+=len(s)
        return {"text":"".join(pieces),"spans":spans}
    return provider

def main(argv=None):
    pa=argparse.ArgumentParser(prog="voice-ref",description="Offline character-reference index and selector")
    sub=pa.add_subparsers(dest="command",required=True)
    ix=sub.add_parser("index",help="Scan role directories, measure audio and index utterance cues")
    ix.add_argument("--root",required=True);ix.add_argument("--roles",required=True)
    ix.add_argument("--out",required=True);ix.add_argument("--jobs",type=int,default=3)
    ix.add_argument("--asr-model",help="Optional local faster-whisper CTranslate2 directory; no auto-download")
    ix.add_argument("--spectral",action="store_true",help="Optional narrow-band flag; requires .[spectral]")
    se=sub.add_parser("select",help="Select same-role, same-language reference without manual choices")
    se.add_argument("--index",required=True);se.add_argument("--root",required=True)
    se.add_argument("--role",required=True);se.add_argument("--language",required=True)
    se.add_argument("--text",required=True);se.add_argument("--context",help="Previous dialogue or stage context")
    se.add_argument("--tone",help="Optional explicit planner target, not needed for ordinary selection")
    se.add_argument("--top",type=int,default=3);se.add_argument("--require-review",action="store_true")
    se.add_argument("--out")
    se.add_argument("--utterance-shape",action="store_true",help="Opt-in local structural audition hint, not approval")
    se.add_argument("--preview-tempo",nargs=2,type=float,metavar=("MIN","MAX"),
                    help="Explicit per-language text units per active second, only for opt-in preview")
    se.add_argument("--attitude-policy",help="Optional local verified role-card JSON for emotion-priority audition preview")
    ba=sub.add_parser("batch-select",help="Select references across any roles and languages in one batch")
    ba.add_argument("--index",required=True);ba.add_argument("--root",required=True)
    ba.add_argument("--requests",required=True);ba.add_argument("--out",required=True)
    ba.add_argument("--require-review",action="store_true")
    ba.add_argument("--utterance-shape",action="store_true",
                    help="Opt-in preview; each row may include reviewed attitude_policy and preview_tempo")
    ex=sub.add_parser("review-packet",help="Export local WAV references for an optional tool or listener; sends nothing")
    ex.add_argument("--index",required=True);ex.add_argument("--role")
    ex.add_argument("--all",action="store_true",help="Include technically passing audio for calibration")
    ex.add_argument("--out",required=True)
    ad=sub.add_parser("review",help="Import optional reviewer JSON array keyed by role, language and PCM hash")
    ad.add_argument("--index",required=True);ad.add_argument("--decisions",required=True);ad.add_argument("--out",required=True)
    ar=sub.add_parser("astra-review",help="Optional direct-WAV GPT-6.3 Astra review; default is a local plan only")
    ar.add_argument("--index",required=True);ar.add_argument("--root",required=True)
    ar.add_argument("--role");ar.add_argument("--limit",type=int,default=5)
    ar.add_argument("--only-flagged",action="store_true")
    ar.add_argument("--send-audio",action="store_true",help="Explicitly send listed WAVs to OpenAI and incur API usage")
    ar.add_argument("--out",required=True)
    bm=sub.add_parser("score-bench",help="Score frozen synthetic/real labeled WAV evaluation without network")
    bm.add_argument("--truth",required=True);bm.add_argument("--predictions",required=True);bm.add_argument("--out",required=True)
    ve=sub.add_parser("verify",help="Measure generated WAV and optionally perform conservative speech readback")
    ve.add_argument("wav");ve.add_argument("--expected");ve.add_argument("--language",choices=("zh","en","ja"))
    ve.add_argument("--asr-model");ve.add_argument("--spectral",action="store_true");ve.add_argument("--out")
    ve.add_argument("--listener",help="Optional local JSON list of WAV-review decisions, matched by PCM hash")
    ve.add_argument("--role",help="Role to match in the supplied listener report")
    ve.add_argument("--require-readback",action="store_true",help="Do not clear a draft if transcript was not verified")
    ve.add_argument("--require-listener",action="store_true",help="Do not clear a draft without a passing, matching listener report")

    ve.add_argument("--priority-evidence", help="Frozen target, blind_reviews and context_reviews JSON. Requires strict listener and readback.")
    ve.add_argument("--readback-receipt", help="Independent local transcript or verified_match JSON bound to PCM and source SHA-256")

    export=sub.add_parser("audit-export",help="Compare raw and exported PCM without regenerating")
    export.add_argument("--raw",required=True);export.add_argument("--exported",required=True)
    export.add_argument("--raw-pcm",help="Pre-export raw PCM fingerprint from the render receipt")
    export.add_argument("--spectral",action="store_true");export.add_argument("--out")
    release=sub.add_parser("release-gate",help="Require independent reading and direct listening of exact source and final cut")
    release.add_argument("--source",required=True);release.add_argument("--media",required=True)
    release.add_argument("--exported",required=True);release.add_argument("--review",required=True);release.add_argument("--out")

    local=sub.add_parser("render-local",help="Optional GPT-SoVITS loopback render with one verified same-role retry")
    local.add_argument("--index",required=True);local.add_argument("--root",required=True)
    local.add_argument("--role",required=True);local.add_argument("--language",choices=("ja","zh","en"),required=True)
    local.add_argument("--text",required=True);local.add_argument("--tone");local.add_argument("--context")
    local.add_argument("--require-review",action="store_true");local.add_argument("--spectral",action="store_true")
    local.add_argument("--endpoint",required=True,help="Existing GPT-SoVITS /tts on numeric loopback")
    local.add_argument("--engine-role",required=True,help="Confirm the role of the server's already-loaded weights")
    local.add_argument("--out-dir",required=True,help="Existing directory for new attempt folders")
    local.add_argument("--out",help="Optional report JSON")
    verification=local.add_mutually_exclusive_group(required=True)
    verification.add_argument("--asr-model",help="Local ASR model for conservative readback")
    verification.add_argument("--technical-only",action="store_true",help="Explicitly allow basic check only, no readback or listening")
    dic=sub.add_parser("dictionary",help="Create engine-independent dictionary from local WAV index")
    dic.add_argument("--index",required=True);dic.add_argument("--out",required=True)
    eng=sub.add_parser("engine-plan",help="Preview local reference or voice-ID route; never sends audio")
    eng.add_argument("--dictionary");eng.add_argument("--root")
    eng.add_argument("--engine",required=True);eng.add_argument("--mode",required=True,
                     choices=("reference","reference_instruction","voice_instruction","voice_only"))
    eng.add_argument("--role",required=True);eng.add_argument("--language",required=True)
    eng.add_argument("--text",required=True);eng.add_argument("--tone");eng.add_argument("--context")
    eng.add_argument("--direction");eng.add_argument("--voice-id");eng.add_argument("--attitude-policy")
    eng.add_argument("--acoustic-policy",help="Opt-in model-based WAV audition policy JSON");eng.add_argument("--calibrated-policy",help="Text scope + independent audio evidence policy JSON");eng.add_argument("--out")
    eng.add_argument("--priority-policy", help="Context-bound source policy JSON for reference engines")
    a=pa.parse_args(argv)
    try:
        if getattr(a,"spectral",False):
            try: import numpy
            except ImportError as exc: raise ValueError("install .[spectral] or omit --spectral") from exc
        if a.command=="dictionary":
            from .universal import compile_dictionary
            if Path(a.out).resolve()==Path(a.index).resolve(): raise ValueError("dictionary must not replace source")
            render(compile_dictionary(read(a.index)),a.out)
        elif a.command=="engine-plan":
            from .universal import EngineSpec, plan_engine
            if a.out and any(Path(a.out).resolve()==Path(x).resolve() for x in (a.dictionary,a.attitude_policy,a.acoustic_policy,a.calibrated_policy,a.priority_policy) if x):
                raise ValueError("plan must not replace its input")
            if a.priority_policy and (not a.dictionary or a.context is not None):
                raise ValueError("priority planning requires a dictionary and context inside the target")
            spec=EngineSpec(a.engine,a.mode,a.role,a.language,a.voice_id)
            d=read(a.dictionary) if a.dictionary else {}
            policy=read(a.priority_policy) if a.priority_policy else None
            if a.priority_policy and not isinstance(policy,dict):
                raise ValueError("invalid priority policy")
            r=plan_engine(d,spec,a.text,root=a.root,tone=a.tone,direction=a.direction,
                          attitude_policy=read(a.attitude_policy) if a.attitude_policy else None,acoustic_policy=read(a.acoustic_policy) if a.acoustic_policy else None,calibrated_policy=read(a.calibrated_policy) if a.calibrated_policy else None,context=a.context,
                          priority_policy=policy)
            render(r,a.out);return 3 if r["status"]=="hold" else 0
        elif a.command=="index":
            if Path(a.out).resolve()==Path(a.roles).resolve(): raise ValueError("index must not replace role input")
            render(build_index(a.root,read(a.roles)["roles"],a.jobs,optional_asr(a.asr_model),spectral=a.spectral),a.out)
        elif a.command=="select":
            if a.out and Path(a.out).resolve()==Path(a.index).resolve(): raise ValueError("select output must not replace index")
            if a.attitude_policy and a.out and Path(a.out).resolve()==Path(a.attitude_policy).resolve():
                raise ValueError("select output must not replace the attitude policy")
            if a.utterance_shape or a.attitude_policy:
                from .utterance_shape import preview_select
                p=read(a.attitude_policy) if a.attitude_policy else None
                if a.attitude_policy and not isinstance(p,dict):
                    raise ValueError("attitude policy must be an object")
                r=preview_select(read(a.index),a.role,a.language,a.text,a.tone,root=a.root,
                                 tempo=a.preview_tempo,strict_review=a.require_review,context=a.context,attitude_policy=p)
            else:
                if a.preview_tempo is not None:
                    raise ValueError("preview tempo requires --utterance-shape or --attitude-policy")
                r=choose(read(a.index),a.role,a.language,a.text,a.tone,root=a.root,top=a.top,strict_review=a.require_review,context=a.context)
            render(r,a.out);return 3 if r["status"] in ("no_reference","hold") else 0
        elif a.command=="batch-select":
            if Path(a.out).resolve() in (Path(a.index).resolve(),Path(a.requests).resolve()): raise ValueError("batch output must not overwrite input")
            ix=read(a.index);rows=read(a.requests)
            if not isinstance(rows,list) or len(rows)>10000: raise ValueError("expected a request array of up to 10000 entries")
            result=[]
            for no,r in enumerate(rows):
                try:
                    if not isinstance(r,dict) or any(not isinstance(r.get(k),str) for k in ("role","language","text")):
                        raise ValueError("role, language and text must be strings")
                    if any(r.get(k) is not None and not isinstance(r[k],str) for k in ("tone","context")):
                        raise ValueError("optional tone and context must be strings")
                    if a.utterance_shape:
                        from .utterance_shape import preview_select
                        item=preview_select(ix,r["role"],r["language"],r["text"],r.get("tone"),root=a.root,
                                      context=r.get("context"),strict_review=a.require_review,
                                      tempo=r.get("preview_tempo"),attitude_policy=r.get("attitude_policy"))
                    else:
                        item=choose(ix,r["role"],r["language"],r["text"],r.get("tone"),root=a.root,
                                    context=r.get("context"),top=r.get("top",3),strict_review=a.require_review)
                except (TypeError, KeyError, ValueError) as exc:
                    item={"status":"invalid_request","error":str(exc)}
                result.append({"id":r.get("id",no) if isinstance(r,dict) else no,**item})
            render(result,a.out)
        elif a.command=="review-packet":
            if Path(a.out).resolve()==Path(a.index).resolve(): raise ValueError("packet must not overwrite index")
            docs=[]
            for row in read(a.index)["assets"]:
                q=row["quality"];h=q["pcm_sha256"]
                if (a.role and row["role"]!=a.role) or not h or (not a.all and q["state"]!="review"): continue
                docs.append(dict(role=row["role"],language=row["language"],path=row["path"],pcm_sha256=h,
                                 transcript=row["transcript"],profile=row["profile"],kind="reference_source",
                                 technical_findings=q["issues"],allowed_decisions=["pass","review","reject"]))
            render(docs,a.out)
        elif a.command=="astra-review":
            from .astra import review_waves
            if Path(a.out).resolve()==Path(a.index).resolve(): raise ValueError("review must not overwrite input index")
            render(review_waves(read(a.index),a.root,role=a.role,limit=a.limit,
                                only_flagged=a.only_flagged,allow_network=a.send_audio),a.out)
        elif a.command=="review":
            if Path(a.out).resolve() in (Path(a.index).resolve(),Path(a.decisions).resolve()): raise ValueError("review writes a new index")
            render(review_index(read(a.index),read(a.decisions)),a.out)
        elif a.command=="score-bench":
            from .benchmark import score_bench
            if Path(a.out).resolve() in (Path(a.truth).resolve(),Path(a.predictions).resolve()):
                raise ValueError("evaluation output must not replace inputs")
            render(score_bench(read(a.truth),read(a.predictions)),a.out)

        elif a.command=="release-gate":
            if a.out and (Path(a.out).suffix!=".json" or Path(a.out).resolve() in
                          {Path(p).resolve() for p in (a.source,a.media,a.exported,a.review)}):
                raise ValueError("release report must be a separate JSON file")
            from .release_gate import gate_release
            from .guard_cli import load as load_strict
            result=gate_release(a.source,a.media,a.exported,load_strict(a.review))
            render(result,a.out)
            return 0 if result["result"]=="PASS" else 3
        elif a.command=="audit-export":
            if a.out and (Path(a.out).suffix!=".json" or Path(a.out).resolve() in
                          (Path(a.raw).resolve(),Path(a.exported).resolve())):
                raise ValueError("export audit must be saved to a separate JSON file")
            from .export_audit import compare_export
            report=compare_export(a.raw,a.exported,expected_raw_pcm=a.raw_pcm,spectral=a.spectral)
            render(report,a.out)
            return 0 if report["result"]=="same_pcm_no_export_change" else 3
        elif a.command=="render-local":
            if a.role!=a.engine_role: raise ValueError("requested role must match the fixed server's declared role")
            if a.out and (Path(a.out).suffix!=".json" or Path(a.out).resolve()==Path(a.index).resolve()):
                raise ValueError("render report must be a separate JSON file")
            from .retry import render_with_retry
            from .gpt_sovits import gpt_sovits_loopback
            provider=optional_asr(a.asr_model)
            readback=(lambda req,metrics: {"status":"transcribed","text":provider(req.output_path,req.language)["text"]}) if provider else None
            r=render_with_retry(read(a.index),a.role,a.language,a.text,root=a.root,tone=a.tone,context=a.context,
                                strict_review=a.require_review,spectral=a.spectral,output_dir=a.out_dir,
                                require_readback=not a.technical_only,readback=readback,
                                render=gpt_sovits_loopback(a.endpoint,engine_role=a.engine_role,language=a.language))
            render(r,a.out)
            return 0 if r["status"]=="passed" else 3
        else:
            if a.out and Path(a.out).resolve() in {Path(x).resolve() for x in
                    (a.wav,a.listener,a.priority_evidence,a.readback_receipt) if x}:
                raise ValueError("verify output must not replace its inputs")
            from .retry import _readback
            digest=sha256(Path(a.wav).read_bytes()).hexdigest()
            if a.readback_receipt and (a.asr_model or not a.expected):
                raise ValueError("receipt requires --expected and cannot be combined with --asr-model")
            if a.asr_model and (not a.expected or not a.language): raise ValueError("--asr-model requires --expected and --language")
            metrics=scan_pcm(a.wav,spectral=a.spectral)
            r={"technical":metrics,"readback":"not_run","perceptual":"not_run"}
            if a.priority_evidence:
                from .priority import validate_priority_target,priority_output_review
                proof=read(a.priority_evidence)
                if not isinstance(proof,dict) or set(proof)!={"target","blind_reviews","context_reviews"}:
                    raise ValueError("invalid priority evidence")
                validate_priority_target(proof["target"],a.role,a.language,a.expected)
                a.require_readback=a.require_listener=True
                review=priority_output_review(a.wav,**proof)
                r["priority_review"]=review
                if review["disposition"]!="exact_context_pass":
                    r.update(gate="needs_review",blocks=[review["reason"]],approved_for_release=False)
                    render(r,a.out)
                    return 3
            if a.readback_receipt:
                receipt=read(a.readback_receipt)
                if (not isinstance(receipt,dict) or receipt.get("pcm_sha256")!=metrics.get("pcm_sha256") or
                        not metrics.get("pcm_sha256") or receipt.get("source_sha256")!=digest or
                        not isinstance(receipt.get("evidence"),str) or not receipt["evidence"].strip()):
                    raise ValueError("missing or stale readback receipt")
                r["readback"]=_readback(receipt,a.expected,metrics["pcm_sha256"],role=a.role,language=a.language,digest=digest)
            if a.asr_model and metrics["state"]!="reject":
                txt=optional_asr(a.asr_model)(Path(a.wav),a.language)["text"]
                rb=_readback({"status":"transcribed","text":txt},a.expected,metrics["pcm_sha256"])
                r.update(readback=rb,actual_transcript=txt)
            from .output_audit import audit_output
            rows=read(a.listener) if a.listener else []
            if not isinstance(rows,list) or any(not isinstance(row,dict) or
                    (row.get("pcm_sha256")==metrics.get("pcm_sha256") and row.get("source_sha256",digest)!=digest) for row in rows):
                raise ValueError("invalid or stale listener report")
            if sha256(Path(a.wav).read_bytes()).hexdigest()!=digest:
                raise ValueError("audio changed during verification")
            r.update(source_sha256=digest,approved_for_release=False)
            r.update(audit_output(metrics,r["readback"],rows,
                                  role=a.role,language=a.language,require_readback=a.require_readback,
                                  require_listener=a.require_listener,
                                  expected_emotion=proof["target"]["emotion"] if a.priority_evidence else None,
                                  expected_text=a.expected,recording=a.wav,output_digest=digest))
            render(r,a.out)
            return 3 if r["gate"]!="pass_configured_checks" else 0
    except (ValueError, OSError, KeyError, TypeError, RuntimeError) as exc:
        print(f"voice-ref: {exc}",file=sys.stderr);return 2
    return 0
