import importlib.util,json,os,shutil,subprocess,sys,tempfile,unittest
from pathlib import Path
from voice_reference_router import build_index,choose,interjections,review_index,scan_pcm
from voice_reference_router.core import text_profile
p=Path(__file__).resolve().parents[1]/"examples/make_demo.py"
spec=importlib.util.spec_from_file_location("synthetic",p)
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)

class Checks(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.d=Path(self.temp.name);self.roles=mod.scene(self.d);self.root=self.d/"audio"
        self.idx=build_index(self.root,self.roles)
    def asset(self,rel):return next(r for r in self.idx["assets"] if r["path"]==rel)
    def select(self,role="role_a",lang="ja",text="うーん、どうしよう。",**kw):
        return choose(self.idx,role,lang,text,root=self.root,**kw)
    def test_filler_positions(self):
        self.assertEqual([interjections(txt,"zh")[0]["position"] for txt in ("嗯，我来了。","说吧……嗯，还是等等。","我来了，嗯。","嗯。")],["initial","medial","final","standalone"])
        self.assertEqual(interjections("我没有嗯声。","zh"),[])
        self.assertEqual(interjections("これはうーんじゃない。","ja"),[])
    def test_not_inferred_timestamps(self):
        self.assertIsNone(interjections("うーん、行こう。","ja",[{"text":"うーん","start":0,"end":0.3}])[0]["timing"])
        aligned=[{"text":"うーん","start":0.11,"end":0.42,"char_start":0,"char_end":3}]
        self.assertEqual(interjections("うーん、行こう。","ja",aligned)[0]["timing"],{"start":.11,"end":.42})
    def test_natural_laugh_variants_are_whole_tokens_without_invented_timing(self):
        cases=(("ふふふ、いい色になったな。","ふふふ","initial"),
               ("あはは、やったね！","あはは","initial"),("ふふっ。","ふふっ","standalone"),
               ("えっ、ほんと？　ふふ、嬉しいな。うん。","ふふ","medial"),
               ("じゃーん！　飛び出しちゃった！","じゃーん","initial"))
        for text,token,position in cases:
            with self.subTest(text=text):
                match=next((x for x in interjections(text,"ja") if x["token"]==token),None)
                self.assertIsNotNone(match)
                self.assertEqual(match["position"],position)
                self.assertEqual(text[slice(*match["chars"])],token)
                self.assertIsNone(match["timing"])
        self.assertEqual(interjections("ふふっと笑った。","ja"),[])
    def test_clip_reject(self):
        self.assertEqual(self.asset("role_a/clipped.wav")["quality"]["state"],"reject")
    def test_hard_zero_review(self):
        self.assertEqual(self.asset("role_a/hard-zero.wav")["quality"]["state"],"review")
    def test_normal_pause_pass(self):
        q=self.asset("role_a/natural-pause.wav")["quality"]
        self.assertEqual(q["state"],"pass_basic");self.assertTrue(any(x["position"]=="medial" for x in q["pauses"]))
    def test_quiet_reject(self):
        p=self.d/"zero.wav";mod.wav(p,kind="quiet")
        self.assertEqual(scan_pcm(p)["state"],"reject")
    def test_wave_format_reject(self):
        p=self.d/"broken.wav";p.write_text("nope")
        self.assertEqual(scan_pcm(p)["state"],"reject")
    def test_two_positions_rank(self):
        self.assertTrue(self.select()["candidates"][0]["path"].endswith("initial.wav"))
        self.assertTrue(self.select(text="そうだね、うーん、どうしよう。")["candidates"][0]["path"].endswith("medial.wav"))
    def test_language_fence(self):
        self.assertEqual(self.select(lang="en",text="Hello.")["status"],"no_reference")
    def test_role_fence(self):
        self.assertEqual(self.select(role="unknown")["status"],"no_reference")
    def test_fallback_reports_neutral(self):
        r=self.select(role="role_b",text="こんにちは。")
        self.assertEqual(r["status"],"selected_with_fallback")
        self.assertIn("neutral_fallback",r["candidates"][0]["why"])
    def test_changed_wav_is_not_used(self):
        mod.wav(self.root/"role_a/initial.wav",frequency=454)
        self.assertTrue(all("initial.wav" not in r["path"] for r in self.select()["candidates"]))
        self.assertEqual(self.select()["filtered"]["sample_changed"],1)
    def test_cross_role_duplicate_pcm_rejected(self):
        shutil.copy2(self.root/"role_a/initial.wav",self.root/"role_b/borrow.wav")
        self.roles[1]["samples"]["borrow.wav"]={"text":"うーん、どうしよう。"}
        self.idx=build_index(self.root,self.roles)
        self.assertEqual(self.asset("role_a/initial.wav")["quality"]["state"],"reject")
        self.assertEqual(self.asset("role_b/borrow.wav")["quality"]["state"],"reject")
    def test_symlink_escape_rejected(self):
        outside=self.d/"elsewhere.wav";mod.wav(outside)
        try:
            (self.root/"role_a/outside.wav").symlink_to(outside)
        except OSError as exc:
            if os.name == "nt" and getattr(exc, "winerror", None) in (5, 1314):
                self.skipTest("Windows runner cannot create symlinks")
            raise
        self.idx=build_index(self.root,self.roles)
        self.assertEqual(self.asset("role_a/outside.wav")["quality"]["issues"][0]["code"],"path_escape")
    def test_empty_transcript_waits_or_local_backend_usable(self):
        mod.wav(self.root/"role_a/unlabeled.wav",frequency=381)
        self.idx=build_index(self.root,self.roles)
        self.assertEqual(self.asset("role_a/unlabeled.wav")["quality"]["state"],"review")
        self.idx=build_index(self.root,self.roles,asr=lambda p,l:{"text":"うーん、どうしよう。"})
        self.assertEqual(self.asset("role_a/unlabeled.wav")["transcript_source"],"local_asr")
    def test_reviewer_optional_gating(self):
        r=self.asset("role_a/initial.wav")
        self.assertEqual(self.select(strict_review=True)["status"],"no_reference")
        decisions=[dict(role="role_a",language="ja",pcm_sha256=r["quality"]["pcm_sha256"],reviewer="external:fixture",decision="pass")]
        self.idx=review_index(self.idx,decisions)
        self.assertEqual(self.select(strict_review=True)["status"],"selected")
    def test_reviewer_pass_cannot_override_hard_gate(self):
        q=self.asset("role_a/clipped.wav")["quality"]
        d=[{"role":"role_a","language":"ja","pcm_sha256":q["pcm_sha256"],"reviewer":"fixture","decision":"pass"}]
        self.idx=review_index(self.idx,d)
        self.assertEqual(self.asset("role_a/clipped.wav")["quality"]["state"],"reject")
        d[0]["pcm_sha256"]="0"*64
        with self.assertRaises(ValueError):review_index(self.idx,d)
    def test_conflicting_cues_do_not_assert_emotion(self):
        self.assertEqual(text_profile("我陪你。别再开玩笑。","zh")["tone"],"unknown")
    def test_batch_cli_end_to_end(self):
        cmd=[sys.executable,"-m","voice_reference_router"]; env=dict(os.environ,PYTHONPATH=str(p.parents[1]/"src"))
        i=self.d/"index.json";o=self.d/"result.json"
        subprocess.run(cmd+["index","--root",str(self.root),"--roles",str(self.d/"roles.json"),"--out",str(i)],check=True,env=env)
        subprocess.run(cmd+["batch-select","--root",str(self.root),"--index",str(i),"--requests",str(self.d/"requests.json"),"--out",str(o)],check=True,env=env)
        rows=json.loads(o.read_text(encoding="utf-8"))
        self.assertEqual([r["status"] for r in rows],["selected","selected","selected_with_fallback","selected_with_fallback","selected","no_reference"])
        self.assertEqual(rows[0]["candidates"][0]["path"],"role_a/initial.wav")
        self.assertEqual(rows[1]["candidates"][0]["path"],"role_a/medial.wav")
        verify=subprocess.run(cmd+["verify",str(self.root/"role_a/clipped.wav")],env=env,capture_output=True)
        self.assertEqual(verify.returncode,3)
        self.assertEqual(json.loads(verify.stdout)["readback"],"not_run")
