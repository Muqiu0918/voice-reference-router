import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from voice_reference_router import *
from voice_reference_router.acoustic_emotion import assess_scores

ss=importlib.util.spec_from_file_location("fixture",Path(__file__).resolve().parents[1]/"examples/make_demo.py")
fixture=importlib.util.module_from_spec(ss);ss.loader.exec_module(fixture)
def prediction(label):
    labels=["angry","happy","neutral","sad","unknown"]
    return [{"labels":labels,"scores":[.9 if k==label else .025 for k in labels]}]
class Acoustic(unittest.TestCase):
    def setUp(self):
        t=TemporaryDirectory();self.addCleanup(t.cleanup);self.d=Path(t.name);self.root=self.d/"audio"
        self.dictionary=compile_dictionary(build_index(self.root,fixture.scene(self.d)))
        self.calls=[]
    def classify(self,path):
        self.calls.append(path)
        self.assertTrue(path.is_file())
        h=scan_pcm(path)["pcm_sha256"]
        original=next(a for a in self.dictionary["index"]["assets"] if a["quality"]["pcm_sha256"]==h)
        return prediction("sad" if original["path"].endswith("initial.wav") else "happy")
    def annotate(self,fn=None):
        return annotate_dictionary(self.dictionary,self.root,classify=fn or self.classify,provider_id="mock",model_revision="fixture-v1")
    def preview(self,d,target="sad",**kw):
        return acoustic_preview(d,"role_a","ja","うーん、どうしよう。",root=self.root,target_emotion=target,provider_id="mock",model_revision="fixture-v1",**kw)
    def test_scores_are_not_listening(self):
        raw=[{"labels":["生气/angry","开心/happy","中立/neutral","难过/sad",""],"scores":[.01,.91,.03,.04,.01]}]
        self.assertEqual(assess_scores(emotion2vec_scores(raw))["label"],"happy")
        self.assertIsNone(assess_scores(emotion2vec_scores([{"labels":["angry","happy","neutral","sad","unknown"],"scores":[.22,.26,.24,.24,.04]}]))["label"])
    def test_label_uses_pcm_not_lexical_and_preserves_review(self):
        d=self.annotate()
        self.assertTrue(self.calls);self.assertTrue(all(not p.exists() for p in self.calls))
        self.assertEqual(self.preview(d)["candidates"][0]["path"],"role_a/initial.wav")
        a=d["index"]["assets"][0]
        original=self.dictionary["index"]["assets"][0]
        self.assertEqual(a["quality"],original["quality"]);self.assertEqual(a["profile"],original["profile"])
    def test_opposite_rejected_and_neutral_explicit(self):
        d=self.annotate(lambda p:prediction("happy"))
        self.assertEqual(self.preview(d)["status"],"hold")
        d=self.annotate(lambda p:prediction("neutral"))
        self.assertEqual(self.preview(d)["status"],"hold")
        self.assertEqual(self.preview(d,permit_neutral=True)["candidates"][0]["emotion_tier"],1)
    def test_malformed_and_unknown_hold(self):
        self.assertEqual(self.preview(self.annotate(lambda p:prediction("unknown")))["status"],"hold")
        d=self.annotate(lambda p:[{"labels":["happy"],"scores":[1]}])
        self.assertEqual(self.preview(d)["status"],"hold");self.assertGreater(d["acoustic_summary"]["counts"]["held"],0)
    def test_model_revision_and_source_binding(self):
        d=self.annotate()
        self.assertEqual(acoustic_preview(d,"role_a","ja","うーん、どうしよう。",root=self.root,target_emotion="sad",provider_id="mock",model_revision="different")["status"],"hold")
        fixture.wav(self.root/"role_a/initial.wav",777)
        self.assertEqual(self.preview(d)["status"],"hold")
    def test_explicit_engine_route_not_release(self):
        d=self.annotate()
        p=plan_engine(d,EngineSpec("gsv","reference","role_a","ja"),"うーん、どうしよう。",root=self.root,
            acoustic_policy={"target_emotion":"sad","provider_id":"mock","model_revision":"fixture-v1"})
        self.assertEqual(p["reference_selection"],"experimental_acoustic_audition")
        self.assertFalse(p["approved_for_release"])
        called=[]
        out=render_universal(d,EngineSpec("gsv","reference","role_a","ja"),"うーん、どうしよう。",root=self.root,output_dir=self.d,
            acoustic_policy={"target_emotion":"sad","provider_id":"mock","model_revision":"fixture-v1"},render=lambda r:called.append(r))
        self.assertEqual(out["status"],"hold");self.assertEqual(called,[])
