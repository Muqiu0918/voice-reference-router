import importlib.util
from copy import deepcopy
import json
import shutil
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from voice_reference_router import build_index, choose, render_with_retry, scan_pcm
from voice_reference_router.gpt_sovits import gpt_sovits_loopback

file=Path(__file__).resolve().parents[1]/"examples"/"make_demo.py"
spec=importlib.util.spec_from_file_location("retry_synthetic",file)
fixture=importlib.util.module_from_spec(spec)
spec.loader.exec_module(fixture)

class BoundedRetry(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.d=Path(tmp.name)
        self.roles=fixture.scene(self.d)
        self.root=self.d/"audio"
        self.idx=build_index(self.root,self.roles)
        self.text="うーん、どうしよう。"
        self.calls=[]
    def run_case(self, engine=None, readback=None, **kwargs):
        return render_with_retry(self.idx,"role_a","ja",self.text,root=self.root,output_dir=self.d,
                                  render=engine or self.engine,readback=readback,**kwargs)
    def engine(self, req, kind=None, frequency=None):
        self.assertEqual((req.role,req.language,req.text),("role_a","ja",self.text))
        self.assertEqual(scan_pcm(req.reference_path)["pcm_sha256"],req.reference_pcm_sha256)
        self.calls.append(req)
        f=frequency or 543+req.attempt
        if kind is None: fixture.wav(req.output_path,frequency=f)
        else: fixture.wav(req.output_path,frequency=f,kind=kind)
    def exact(self, req, technical):
        return {"status":"transcribed","text":req.text}
    def test_imported_index_owner_conflict_blocks_before_engine(self):
        owned=next(x for x in self.idx["assets"] if x["role"]=="role_b" and x["quality"]["state"]=="pass_basic")
        original=Path(owned["path"])
        for alias in (str(original),original.parent.as_posix()+"/./"+original.name):
            with self.subTest(alias=alias):
                tampered={**deepcopy(owned),"role":"role_a","path":alias}
                index={**self.idx,"assets":[owned,tampered]}
                plan=choose(index,"role_a","ja",self.text,root=self.root)
                self.assertEqual(plan["status"],"no_reference")
                self.assertEqual(plan["filtered"],{"reference_owner_conflict":1})
                engine=Mock()
                out=render_with_retry(index,"role_a","ja",self.text,root=self.root,
                                      output_dir=self.d,render=engine,readback=self.exact)
                self.assertEqual(out["status"],"no_reference")
                engine.assert_not_called()
        self.assertTrue(choose(self.idx,"role_a","ja",self.text,root=self.root)["candidates"])
    def test_path_ownership_also_blocks_when_declared_digests_conflict(self):
        own=next(x for x in self.idx["assets"] if x["role"]=="role_a" and x["quality"]["state"]=="pass_basic")
        path=Path(own["path"])
        other={**deepcopy(own),"role":"role_b","path":path.parent.as_posix()+"/./"+path.name,"source_sha256":"a"*64}
        other["quality"]["pcm_sha256"]="b"*64
        got=choose({**self.idx,"assets":[own,other]},"role_a","ja",self.text,root=self.root)
        self.assertEqual(got["filtered"],{"reference_owner_conflict":1})
    def test_natural_laughs_reach_the_mock_engine_without_removal(self):
        for t in ("ふふふ、いい色になったな。","あはは、やったね！","ふふっ。"):
            with self.subTest(t=t):
                self.text=t
                self.calls.clear()
                self.assertEqual(self.run_case(readback=self.exact)["status"],"passed")
                self.assertEqual([request.text for request in self.calls],[t])
    def test_asr_only_never_clears_a_watched_phrase(self):
        self.text = "応援してる！"
        out = self.run_case(readback=self.exact)
        self.assertEqual(out["status"], "needs_review", out)
        self.assertIsNone(out["selected_output"])
        self.assertFalse(out["approved_for_release"])
        self.assertEqual(len(self.calls), 1)
        self.assertIn("word_missing:ouen@0", out["attempts"][0]["audit"]["blocks"])

    def test_initial_pass_calls_once_and_keeps_history(self):
        out=self.run_case(readback=self.exact)
        self.assertEqual(out["status"],"passed")
        self.assertEqual(len(self.calls),1)
        self.assertTrue(Path(out["selected_output"]).exists())
        self.assertFalse(self.calls[0].reference_path.exists())
        self.assertEqual(out["attempts"][0]["readback"],"normalized_exact")
    def test_hard_technical_reject_uses_one_distinct_reference(self):
        out=self.run_case(engine=lambda q:self.engine(q,"clip" if q.attempt==1 else None),readback=self.exact)
        self.assertEqual(out["status"],"passed")
        self.assertEqual(len(self.calls),2)
        self.assertNotEqual(self.calls[0].reference_pcm_sha256,self.calls[1].reference_pcm_sha256)
        self.assertEqual(out["attempts"][0]["audit"]["blocks"],["technical_reject","readback_missing"])
        self.assertIn("output-2",out["selected_output"])
    def test_explicit_mismatch_and_second_uncertain_stop(self):
        def read(req,q):
            if req.attempt==1:
                return {"status":"confirmed_mismatch","evidence":"alignment has entire clause missing"}
            return {"status":"uncertain"}
        out=self.run_case(readback=read)
        self.assertEqual([x["readback"] for x in out["attempts"]],["confirmed_mismatch","uncertain"])
        self.assertEqual(out["status"],"stopped")
        self.assertIsNone(out["selected_output"])
        self.assertEqual(len(self.calls),2)
    def test_different_asr_text_alone_not_retry(self):
        out=self.run_case(readback=lambda req,technical: {"status":"transcribed","text":"違う文字。"})
        self.assertEqual(out["status"],"needs_review")
        self.assertEqual(len(self.calls),1)
        self.assertEqual(out["attempts"][0]["audit"]["blocks"],["readback_uncertain"])
    def test_missing_and_soft_flags_alone_not_retry(self):
        out=self.run_case()
        self.assertEqual(out["reason"],"required_verification_callback_missing")
        self.assertEqual(self.calls,[])
        out=self.run_case(engine=lambda q:self.engine(q,"gap"),readback=self.exact)
        self.assertEqual(out["status"],"needs_review")
        self.assertEqual(len(self.calls),1)
        self.assertEqual(out["attempts"][0]["audit"]["blocks"],["technical_review"])
    def test_wrong_role_or_language_alternates_and_copies_never_render(self):
        primary=choose(self.idx,"role_a","ja",self.text,root=self.root)["candidates"][0]
        keep=next(r for r in self.idx["assets"] if r["path"]==primary["path"])
        self.idx["assets"]=[keep]+[r for r in self.idx["assets"] if r["role"]=="role_b"]
        shutil.copyfile(self.root/keep["path"],self.root/"role_a/replica.wav")
        self.idx["assets"].extend(({**keep,"path":"role_a/replica.wav"},
                                    {**self.idx["assets"][1],"role":"role_a","language":"en"}))
        out=self.run_case(engine=lambda q:self.engine(q,"clip"),readback=self.exact)
        self.assertEqual(out["reason"],"no_distinct_same_role_language_reference")
        self.assertEqual(len(self.calls),1)
    def test_repeat_output_pcm_never_cleared(self):
        def read(req,q):
            return {"status":"confirmed_mismatch","evidence":"whole clause absent"} if req.attempt==1 else self.exact(req,q)
        out=self.run_case(engine=lambda q:self.engine(q,frequency=814),readback=read)
        self.assertEqual(out["reason"],"reused_output_pcm")
        self.assertEqual(len(self.calls),2)
        self.assertIsNone(out["selected_output"])
    def test_reference_echo_never_cleared(self):
        out=self.run_case(engine=lambda q:shutil.copyfile(q.reference_path,q.output_path),readback=self.exact)
        self.assertEqual(out["reason"],"reused_output_pcm")
        self.assertIsNone(out["selected_output"])
    def test_engine_failure_or_no_file_not_retry(self):
        bad=Mock(side_effect=TimeoutError)
        out=self.run_case(engine=bad,readback=self.exact)
        self.assertEqual(bad.call_count,1)
        self.assertEqual(out["reason"],"engine_error_not_a_verified_defect")
        out=self.run_case(engine=lambda q:None,readback=self.exact)
        self.assertEqual(out["reason"],"render_output_missing_or_unsafe")
        self.assertEqual(len(out["attempts"]),1)

    def test_engine_match_reports_receipt_without_substituting_transcript(self):
        def read(req,metrics):
            return {"status":"verified_match","source":"resident-asgi","evidence":"X-Engine-Reading: match",
                    "pcm_sha256":metrics["pcm_sha256"]}
        out=self.run_case(readback=read)
        self.assertEqual(out["status"],"passed")
        self.assertEqual(len(self.calls),1)
        self.assertEqual(out["attempts"][0]["readback"],"engine_match")
        self.assertEqual(out["attempts"][0]["engine_readback"]["source"],"resident-asgi")
        self.assertNotIn("actual_transcript",out["attempts"][0])
    def test_engine_match_with_missing_provenance_or_wrong_hash_blocks(self):
        for params in ({},{"source":"fixture","evidence":"X-Engine-Reading: match","pcm_sha256":"0"*64}):
            with self.subTest(params=params):
                out=self.run_case(readback=lambda q,m:{"status":"verified_match",**params})
                self.assertEqual(out["reason"],"invalid_or_unavailable_verification_evidence")
                self.assertEqual(len(out["attempts"]),1)
                self.assertIsNone(out["selected_output"])
    def test_malformed_wav_is_not_a_signal_defect(self):
        broken=Mock(side_effect=lambda q:q.output_path.write_bytes(b"not WAV"))
        out=self.run_case(engine=broken,readback=self.exact)
        self.assertEqual(broken.call_count,1)
        self.assertEqual(out["reason"],"render_format_or_unverified_signal_fault")
        self.assertEqual(out["attempts"][0]["technical"]["issues"][0]["code"],"unreadable_pcm16")
        self.assertIsNone(out["selected_output"])
    def test_model_review_reject_not_technical_and_no_retry(self):
        def listener(q,m):
            return [{"pcm_sha256":m["pcm_sha256"],"role":q.role,"language":q.language,
                     "reviewer":"fixture","decision":"reject","findings":[]}]
        out=self.run_case(readback=self.exact,listener=listener,require_listener=True)
        self.assertEqual(len(self.calls),1)
        self.assertEqual(out["status"],"needs_review")
        self.assertIn("listener_reject",out["attempts"][0]["audit"]["blocks"])
    def test_fail_closed_when_wav_changes_during_readback(self):
        def listener(q,m):
            fixture.wav(q.output_path,frequency=821)
            return []
        out=self.run_case(readback=self.exact,listener=listener)
        self.assertEqual(out["reason"],"render_output_changed_during_audit")
        self.assertIsNone(out["selected_output"])
    def test_loopback_schema_and_endpoint_fence(self):
        for addr in ("https://127.0.0.1:9880/tts","http://localhost:9880/tts","http://192.0.2.1:9880/tts",
                     "http://u@127.0.0.1:9880/tts","http://127.0.0.1:9880/tts?remote=x","http://127.0.0.1:9880/else"):
            with self.subTest(addr=addr),self.assertRaises(ValueError):
                gpt_sovits_loopback(addr,engine_role="role_a",language="ja")
        wav=self.d/"mock-audio.wav"
        fixture.wav(wav,frequency=816)
        response=Mock(status=200)
        response.read.return_value=wav.read_bytes()
        response.getheader.return_value="audio/wav"
        with patch("voice_reference_router.gpt_sovits.http.client.HTTPConnection") as transport:
            conn=transport.return_value
            conn.getresponse.return_value=response
            adapter=gpt_sovits_loopback("http://127.0.0.1:9880/tts",engine_role="role_a",language="ja")
            result=self.run_case(engine=adapter,readback=self.exact)
            self.assertEqual(result["status"],"passed")
            args,kw=conn.request.call_args
            self.assertEqual(args,("POST","/tts"))
            packet=json.loads(kw["body"])
            self.assertEqual(set(packet),{"text","text_lang","ref_audio_path","prompt_lang","prompt_text",
                                          "text_split_method","media_type","streaming_mode"})
            self.assertEqual(packet["text"],self.text)
            self.assertEqual(packet["prompt_lang"],"ja")
            self.assertFalse(packet["streaming_mode"])
            self.assertEqual(transport.call_count,1)
