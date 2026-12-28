import base64, importlib.util,json,os,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from voice_reference_router import build_index,review_index
from voice_reference_router.astra import MODEL, review_waves,parse
p=Path(__file__).resolve().parents[1]/"examples/make_demo.py"
spec=importlib.util.spec_from_file_location("synthetic",p)
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)

def mocked(x):
    return {"status":"completed","output":[{"role":"assistant","type":"message","content":[{"type":"output_text","text":json.dumps(x)}]}]}
class Astra(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.d=Path(self.tmp.name);roles=mod.scene(self.d);self.root=self.d/"audio"
        self.ix=build_index(self.root,roles)
    def test_dry_run_network_never_called(self):
        p=review_waves(self.ix,self.root,limit=2,transport=lambda *x:self.fail("dry run called network"))
        self.assertEqual(p["audio_sent"],0);self.assertEqual(len(p["clips"]),2)
    def test_missing_key_fails_before_send(self):
        with patch.dict(os.environ,{},clear=True), self.assertRaisesRegex(ValueError,"OPENAI_API_KEY"):
            review_waves(self.ix,self.root,allow_network=True,transport=lambda *x:self.fail("no key called network"))
    def test_contract_wav_and_bounded_calls(self):
        calls=[]
        def fake(body,key):
            calls.append(body)
            self.assertEqual(body["model"],MODEL)
            self.assertFalse(body["store"])
            audio=body["input"][0]["content"][0]
            self.assertEqual(audio["type"],"input_audio")
            self.assertTrue(audio["audio_url"].startswith("data:audio/wav;base64,"))
            received=base64.b64decode(audio["audio_url"].split(",")[1])
            self.assertEqual(received,(self.root/"role_a/hard-zero.wav").read_bytes())
            return mocked(dict(decision="review",tone="unknown",reason="Ambiguous.",findings=[
                       dict(kind="dropout",start=.6,end=.72,evidence="Brief hard gap.")]))
        with patch.dict(os.environ,{"OPENAI_API_KEY":"offline-fixture-not-a-key"}):
            rr=review_waves(self.ix,self.root,limit=1,role="role_a",only_flagged=True,allow_network=True,transport=fake)
        self.assertEqual(len(calls),1)
        self.assertEqual(rr[0]["findings"][0]["end"],.72)
        ix=review_index(self.ix,rr)
        x=next(a for a in ix["assets"] if a["path"]=="role_a/hard-zero.wav")
        self.assertEqual(x["quality"]["external_review"]["findings"][0]["kind"],"dropout")
    def test_changed_sample_and_hard_reject_protected(self):
        mod.wav(self.root/"role_a/hard-zero.wav",frequency=488)
        with patch.dict(os.environ,{"OPENAI_API_KEY":"offline"}), self.assertRaisesRegex(ValueError,"changed"):
            review_waves(self.ix,self.root,limit=1,role="role_a",only_flagged=True,allow_network=True,transport=lambda *x:self.fail("sent changed audio"))
        p=review_waves(self.ix,self.root,role="role_a",limit=10)
        self.assertFalse(any("clipped" in x["path"] for x in p["clips"]))
    def test_out_of_clip_and_conflicts_do_not_pass(self):
        f={"kind":"metallic_or_buzz","start":.2,"end":5.0,"evidence":"buzz"}
        x=dict(decision="pass",tone="neutral",reason="possible buzz",findings=[f])
        with self.assertRaisesRegex(ValueError,"exceed"):
            parse(mocked(x),2)
        x["findings"][0]["end"]=1
        self.assertEqual(parse(mocked(x),2)["decision"],"review")
