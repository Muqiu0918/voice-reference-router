import unittest,importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
from voice_reference_router import *
class DirectCatalog(unittest.TestCase):
    def setUp(self):
        self.temp=TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.p=Path(self.temp.name)
        fs=importlib.util.spec_from_file_location("fixture",Path(__file__).resolve().parents[1]/"examples/make_demo.py")
        fixture=importlib.util.module_from_spec(fs);fs.loader.exec_module(fixture)
        self.root=self.p/"audio"
        self.d=compile_dictionary(build_index(self.root,fixture.scene(self.p)))
        self.a=next(a for a in self.d["index"]["assets"] if a["path"]=="role_a/initial.wav")
        self.r={"role":self.a["role"],"language":self.a["language"],"pcm_sha256":self.a["quality"]["pcm_sha256"],
                "source_sha256":self.a["source_sha256"],"method":"native_audio_blind","reviewer":"fixture","reason":"synthetic verified source receipt",
                "label":"happy","domain":"reference","review_state":"audition"}
    def policy(self,**kw):
        return {"target_intent":"tease","desired_label":"happy","target_reason":"warm joking context","direct_reviews":[self.r],**kw}
    def plan(self,**kw):
        return plan_engine(self.d,EngineSpec("generic","reference","role_a","ja"),self.a["transcript"],root=self.root,direct_policy=self.policy(**kw))
    def test_heard_source_label_is_not_lexical_guess(self):
        q=self.plan()
        self.assertEqual(q["status"],"audition_candidate")
        self.assertEqual(q["candidates"][0]["label"],"happy")
        self.assertFalse(q["approved_for_release"])
    def test_target_scope_conflict(self):
        self.assertEqual(self.plan(target_intent="comfort")["status"],"hold")
    def test_uncertain_and_wrong_file_hold(self):
        for patch in ({"label":None},{"review_state":"hold"},{"source_sha256":"f"*64},{"role":"wrong"}):
            self.assertEqual(self.plan(direct_reviews=[{**self.r,**patch}])["status"],"hold")
    def test_neutral_explicit_only(self):
        r={**self.r,"label":"neutral"}
        self.assertEqual(self.plan(direct_reviews=[r])["status"],"hold")
        self.assertEqual(self.plan(direct_reviews=[r],permit_neutral=True)["candidates"][0]["emotion_tier"],1)
        self.assertEqual(self.plan(direct_reviews=[r],permit_neutral=True,allowed=["happy"])["status"],"hold")
    def test_opposite_never_fallback(self):
        self.assertEqual(self.plan(direct_reviews=[{**self.r,"label":"sad"}],permit_neutral=True)["status"],"hold")
    def test_duplicate_fails(self):
        with self.assertRaises(ValueError):self.plan(direct_reviews=[self.r,self.r])
    def test_source_changed_holds(self):
        p=self.root/self.a["path"]
        with p.open("ab") as f:f.write(b"changed")
        self.assertEqual(self.plan()["status"],"hold")
    def test_output_review_stays_required(self):
        r=render_universal(self.d,EngineSpec("generic","reference","role_a","ja"),self.a["transcript"],root=self.root,
                           output_dir=self.p,direct_policy=self.policy(),render=lambda req:self.fail("cannot render without output judges"))
        self.assertEqual(r["reason"],"independent_readback_and_listener_required")
