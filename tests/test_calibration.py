import unittest
from voice_reference_router import *
from voice_reference_router.acoustic_emotion import emotion2vec_scores
def rows(n,truth="happy",role="a",split="calibration"):
    return [dict(split=split,domain="reference",model=dict(role=role,language="ja",pcm_sha256=f"{i+1:064x}",provider="audio",revision="v1",label="happy"),
        direct=dict(role=role,language="ja",pcm_sha256=f"{i+1:064x}",method="native_audio_blind",reviewer="fixture",reason="synthetic direct receipt",label=truth)) for i in range(n)]
class Calibration(unittest.TestCase):
    def test_real_unk_format(self):
        v=emotion2vec_scores([{"labels":["生气/angry","开心/happy","中立/neutral","难过/sad","<unk>"],"scores":[.1,.6,.1,.1,.1]}])
        self.assertEqual(v["unknown"],.1)
    def test_sensevoice_tag_reads_prefix_not_words(self):
        self.assertIsNone(sensevoice_tag([{"text":"<|ja|><|EMO_UNKNOWN|><|Speech|>happy"}])["label"])
        self.assertEqual(sensevoice_tag([{"text":"<|ja|><|HAPPY|><|Speech|>sad"}])["label"],"happy")
        self.assertIsNone(sensevoice_tag([{"text":"hello <|HAPPY|>"}])["label"])
    def test_two_labels_reject(self):
        self.assertIsNone(sensevoice_tag([{"text":"<|ja|><|HAPPY|><|SAD|>abc"}])["label"])
    def test_ranges_no_swap(self):
        self.assertEqual(text_scope("daily"),["neutral"])
        with self.assertRaises(ValueError):text_scope("comfort",["angry"])
    def test_small_sample_high_confidence_not_usable(self):
        self.assertFalse(build_calibration(rows(7))["rows"][0]["usable"])
    def test_model_predicted_happy_actual_sad_never_promoted(self):
        self.assertFalse(build_calibration(rows(30,"sad"))["rows"][0]["usable"])
    def test_direct_agreement_not_release(self):
        pair=rows(1)[0]
        hint={"intent":"compliment","reason":"explicit context"}
        x=reconcile_attitude(hint,pair["model"],direct=pair["direct"])
        self.assertEqual(x["status"],"direct_reviewed_candidate");self.assertFalse(x["approved_for_release"])
        self.assertEqual(reconcile_attitude({"intent":"daily","reason":"plain answer"},pair["model"],direct=pair["direct"])["status"],"hold")
    def test_no_model_promote_without_calibration(self):
        pair=rows(1)[0]
        self.assertEqual(reconcile_attitude({"intent":"tease","reason":"text"},pair["model"])["reason"],"no_role_calibration")
    def test_wilson_good_cell_only_heldout(self):
        c=build_calibration(rows(30))
        self.assertTrue(c["rows"][0]["usable"])
        p=rows(1)[0]["model"]
        self.assertEqual(reconcile_attitude({"intent":"tease","reason":"text"},p,calibration=c)["reason"],"training_sample_not_independent")
        p={**p,"pcm_sha256":"f"*64}
        self.assertEqual(reconcile_attitude({"intent":"tease","reason":"text"},p,calibration=c)["status"],"calibrated_audition_candidate")
        self.assertEqual(reconcile_attitude({"intent":"tease","reason":"text"},p,calibration=c,domain="generated")["status"],"hold")
        self.assertEqual(reconcile_attitude({"intent":"tease","reason":"text"},{**p,"role":"b"},calibration=c)["status"],"hold")
    def test_holdout_never_fit(self):
        self.assertFalse(build_calibration(rows(30,split="holdout"),split="holdout")["rows"][0]["usable"])
        with self.assertRaises(ValueError):build_calibration(rows(30,split="holdout"))
    def test_duplicate_and_bad_binding(self):
        r=rows(1)[0]
        with self.assertRaises(ValueError):build_calibration([r,r])
        r["direct"]["pcm_sha256"]="a"*64
        with self.assertRaises(ValueError):build_calibration([r])

class Integrated(unittest.TestCase):
    def test_real_wav_candidate_and_strict_output_gate(self):
        import importlib.util
        from pathlib import Path
        from tempfile import TemporaryDirectory
        fs=importlib.util.spec_from_file_location("fixture",Path(__file__).resolve().parents[1]/"examples/make_demo.py")
        fixture=importlib.util.module_from_spec(fs);fs.loader.exec_module(fixture)
        with TemporaryDirectory() as t:
            p=Path(t);d=compile_dictionary(build_index(p/"audio",fixture.scene(p)))
            a=next(a for a in d["index"]["assets"] if a["path"]=="role_a/initial.wav")
            b={"role":a["role"],"language":a["language"],"pcm_sha256":a["quality"]["pcm_sha256"]}
            pol={"desired_label":"neutral","text_hints":[{**b,"intent":"hesitate","reason":"test context"}],
                 "audio_predictions":[{**b,"provider":"mock","revision":"v1","label":"fearful"}],
                 "direct_reviews":[{**b,"method":"native_audio_blind","reviewer":"fixture","reason":"direct neutral hesitation fixture","label":"neutral"}]}
            spec=EngineSpec("generic","reference","role_a","ja")
            r=plan_engine(d,spec,"うーん、どうしよう。",root=p/"audio",calibrated_policy=pol)
            self.assertEqual(r["candidates"][0]["decision"],"direct_reviewed_candidate")
            self.assertFalse(r["approved_for_release"])
            result=render_universal(d,spec,"うーん、どうしよう。",root=p/"audio",output_dir=p,calibrated_policy=pol,render=lambda req: self.fail("must hold without output judge"))
            self.assertEqual(result["status"],"hold")
    def test_scope_suggestion_requires_multiple_actual_reviews(self):
        rr=[]
        for i in range(3):
            p=rows(1,"happy")[0];p["direct"]["pcm_sha256"]=f"{i+1:064x}"
            p["text"]={"role":"a","language":"ja","pcm_sha256":f"{i+1:064x}","intent":"daily","reason":"text context"}
            rr.append(p)
        a=suggest_scope_revisions(rr)
        self.assertEqual(a[0]["status"],"review_proposal")
        self.assertFalse(a[0]["automatically_approved"])
        self.assertEqual(suggest_scope_revisions(rr[:1])[0]["status"],"insufficient")
