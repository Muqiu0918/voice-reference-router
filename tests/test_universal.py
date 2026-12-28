import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock,patch
from voice_reference_router import *
from voice_reference_router.cli import main
from voice_reference_router import core
from voice_reference_router.universal import UniversalRequest

spec=importlib.util.spec_from_file_location("fixture",Path(__file__).resolve().parents[1]/"examples/make_demo.py")
fixture=importlib.util.module_from_spec(spec);spec.loader.exec_module(fixture)

class UniversalTests(unittest.TestCase):
    def setUp(self):
        temp=TemporaryDirectory();self.addCleanup(temp.cleanup)
        self.d=Path(temp.name);self.root=self.d/"audio"
        index=build_index(self.root,fixture.scene(self.d))
        decisions=[dict(role=a["role"],language=a["language"],pcm_sha256=a["quality"]["pcm_sha256"],
                        reviewer="synthetic fixture",decision="pass")
                   for a in index["assets"] if a["quality"]["state"]=="pass_basic"]
        self.index=core.review_index(index,decisions)
        self.dictionary=compile_dictionary(self.index)
        self.ref=EngineSpec("gsv","reference","role_a","ja",allow_retry=True)
        self.voice=EngineSpec("elevenlabs","voice_instruction","role_a","ja","demo_voice")
        self.line="うーん、どうしよう。"
        self.calls=[]
    def render(self,req):
        self.calls.append(req)
        if req.reference_path:
            self.assertEqual(scan_pcm(req.reference_path)["pcm_sha256"],req.reference_pcm_sha256)
        fixture.wav(req.output_path,600+req.attempt)
    def read(self,req,m): return {"status":"transcribed","text":req.text}
    def listen(self,req,m):
        return [dict(role=req.role,language=req.language,pcm_sha256=m["pcm_sha256"],
                     reviewer="fixture",method="human_audio",reason="synthetic test only",decision="pass",
                     checks={k:"pass" for k in ("reading","articulation","rhythm","performance","artifact")},findings=[])]
    def run_case(self,engine,render=None,listener=None,readback=None,**kwargs):
        return render_universal(self.dictionary,engine,self.line,root=self.root,output_dir=self.d,
                                render=render or self.render,listener=listener or self.listen,readback=readback or self.read,**kwargs)
    def test_dictionary_preserves_full_index_and_reviewed_count(self):
        self.assertEqual(self.dictionary["index"],self.index)
        self.assertEqual(sum(x["total"] for x in self.dictionary["summary"]),len(self.index["assets"]))
    def test_reference_incompatible_role_holds(self):
        s=EngineSpec("gsv","reference","other","ja")
        self.assertEqual(plan_engine(self.dictionary,s,self.line,root=self.root)["status"],"hold")
    def test_reference_route_no_network_and_real_pcm(self):
        with patch("socket.socket.connect",side_effect=AssertionError("network forbidden")):
            r=self.run_case(self.ref,tone="hesitant")
        self.assertEqual(r["status"],"passed");self.assertEqual(len(self.calls),1)
        self.assertFalse(self.calls[0].reference_path.exists())
    def test_global_listening_does_not_clear_watched_words(self):
        self.line = "応援してる！"
        r = self.run_case(self.voice, direction="gently")
        self.assertEqual(r["status"], "hold", r)
        self.assertFalse(r["approved_for_release"])
        self.assertEqual(len(self.calls), 1)
        self.assertIsNone(r["selected_output"])

    def test_instruction_only_no_wav(self):
        r=self.run_case(self.voice,direction="gently")
        self.assertEqual(r["status"],"passed");self.assertIsNone(self.calls[0].reference_path)
        p=elevenlabs_payload(self.calls[0]);self.assertEqual(p["body"]["text"],"[gently] "+self.line)
        self.assertNotIn("reference",str(p))
    def test_cosy_callback_instruction(self):
        engine=EngineSpec("cosy","reference_instruction","role_a","ja")
        def renderer(req):
            args=cosyvoice_arguments(req,language_frontend=lambda text,lang: text)
            self.assertEqual(args[:2],(self.line,"slowly<|endofprompt|>"))
            self.assertTrue(Path(args[2]).is_file()); self.render(req)
        self.assertEqual(self.run_case(engine,render=renderer,direction="slowly",tone="hesitant")["status"],"passed")
    def test_no_review_no_synthesis(self):
        cb=Mock()
        r=render_universal(self.dictionary,self.voice,self.line,direction="soft",output_dir=self.d,render=cb)
        self.assertEqual(r["status"],"hold");cb.assert_not_called()
    def test_partial_review_never_passes(self):
        def listen(req,m):
            r=self.listen(req,m);del r[0]["checks"]["artifact"];return r
        self.assertEqual(self.run_case(self.voice,listener=listen,direction="soft")["status"],"hold")
    def test_reused_audio_holds(self):
        def render(req):
            req.output_path.write_bytes(req.reference_path.read_bytes())
        self.assertEqual(self.run_case(self.ref,render=render,tone="hesitant")["reason"],"missing_or_reused_output_pcm")
    def test_fault_retry_same_role_different_pcm(self):
        def listen(req,m):
            r=self.listen(req,m)
            if req.attempt==1:
                r[0]["checks"]["artifact"]="fail"
                r[0].update(decision="reject",findings=[dict(kind="metallic_or_buzz",certainty="confirmed",start=.1,end=.3,evidence="synthetic marked defect")])
            return r
        r=self.run_case(self.ref,listener=listen,tone="hesitant")
        self.assertEqual(r["status"],"passed")
        self.assertEqual(len(self.calls),2)
        self.assertNotEqual(self.calls[0].reference_pcm_sha256,self.calls[1].reference_pcm_sha256)
    def test_voice_remote_default_no_retry(self):
        def read(req,m): return {"status":"confirmed_mismatch","evidence":"synthetic marked wrong reading"}
        r=self.run_case(self.voice,direction="gentle",readback=read)
        self.assertEqual(r["status"],"hold");self.assertEqual(len(self.calls),1)
    def test_voice_unconfirmed_mismatch_no_retry(self):
        s=EngineSpec("local","voice_only","role_a","ja","id",True)
        r=self.run_case(s,readback=lambda req,m:{"status":"transcribed","text":"違う"})
        self.assertEqual(r["status"],"hold");self.assertEqual(len(self.calls),1)
    def test_no_silent_direction_drop(self):
        with self.assertRaises(ValueError):
            plan_engine(self.dictionary,self.ref,self.line,root=self.root,direction="happy")
    def test_cli_voice_plan_without_index(self):
        import json
        out=self.d/"plan.json"
        with patch("socket.socket.connect",side_effect=AssertionError("network forbidden")):
            ret=main(["engine-plan","--engine","any","--mode","voice_instruction","--role","role_a","--language","ja","--voice-id","id","--text",self.line,"--direction","gently","--out",str(out)])
        self.assertEqual(ret,0);self.assertEqual(json.loads(out.read_text())["reference_selection"],"not_supported")
