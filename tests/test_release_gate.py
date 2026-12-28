from copy import deepcopy
import math
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
import wave

from voice_reference_router.core import scan_pcm
from voice_reference_router.output_audit import audit_output
from voice_reference_router.pronunciation import targets, listening_blocks
from voice_reference_router.release_gate import AXES, file_digest, gate_release


class ReleaseGateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which("ffmpeg"):
            raise unittest.SkipTest("FFmpeg not available")
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        d = Path(cls.tmp.name)
        cls.source = d / "source.wav"
        cls.media = d / "film.mp4"
        cls.export = d / "heard.wav"
        signal = [int(7500*math.sin(i*2*math.pi*240/48000)) for i in range(48000)]
        with wave.open(str(cls.source), "wb") as f:
            f.setparams((1, 2, 48000, 0, "NONE", ""))
            f.writeframes(struct.pack("<48000h", *signal))
        subprocess.run(["ffmpeg","-v","error","-i",str(cls.source),"-c:a","aac",str(cls.media)],check=True)
        subprocess.run(["ffmpeg","-v","error","-i",str(cls.media),"-map","0:a:0",
                        "-af","atrim=start=0.000:end=1.000,asetpts=PTS-STARTPTS","-ar","48000","-ac","1",
                        "-c:a","pcm_s16le",str(cls.export)],check=True)

    def setUp(self):
        sh, mh, eh = map(file_digest,(self.source,self.media,self.export))
        fields={k:"pass" for k in AXES}
        self.review={
            "binding":{"source_wav_sha256":sh,"final_media_sha256":mh,"export_wav_sha256":eh,
                       "decode":{"start_ms":0,"end_ms":1000,"audio_track":0}},
            "source":{"phase":"source","method":"native_audio_blind","wav_sha256":sh,
                      "decision":"pass","evidence_id":"fixture:source","checks":dict(fields)},
            "export":{"phase":"export","method":"native_audio_blind","wav_sha256":eh,
                      "final_media_sha256":mh,"decision":"pass","evidence_id":"fixture:export","checks":dict(fields)},
            "readback":{"status":"pass","wav_sha256":sh,"evidence_id":"fixture:independent"}
        }

    def run_gate(self):
        return gate_release(self.source,self.media,self.export,self.review)

    def packet(self, text="こんにちは。", *, words=False):
        # Synthetic receipts test validation only. The tone is not speech.
        review = self.review
        audits = {}
        for phase, path in (("source", self.source), ("export", self.export)):
            row = review[phase]
            metrics = scan_pcm(path)
            row.update(reviewer="fixture-" + phase, pcm_sha256=metrics["pcm_sha256"],
                       role="role_a", language="ja", reason="fixture", heard=text, findings=[])
            if words:
                row["word_listening"] = [
                    dict(id=t["id"], text=t["text"], start=i * .35, end=i * .35 + .3,
                         wav_sha256=row["wav_sha256"], heard=t["text"], reason="fixture",
                         checks={k: "pass" for k in t["axes"]})
                    for i,t in enumerate(targets(text, "ja"))]
            report = audit_output(metrics, "normalized_exact", [row], role="role_a",
                                  language="ja", require_listener=True, require_readback=True,
                                  expected_text=text)
            audits[phase] = dict(audit=report, raw_asr=text, phone_equal=True,
                                 strict_text_comparison="normalized_exact", direct_decision="pass",
                                 receipt=deepcopy(row))
        self.review = dict(slot=dict(jp=text, hash=file_digest(self.source)), review=review, audits=audits)

    def test_all_attested_exact_cut_passes(self):
        self.packet()
        got = self.run_gate()
        self.assertEqual(got["result"], "PASS", got["reasons"])

    def test_old_thin_receipt_never_authorizes(self):
        got = self.run_gate()
        self.assertEqual(got["result"], "HOLD")
        self.assertIn("target_missing", got["reasons"])
        for phase in ("source", "export"):
            self.assertIn(phase + ":strict_audit_missing", got["reasons"])

    def test_both_strict_audits_required_even_when_phones_match(self):
        self.packet()
        for phase in ("source", "export"):
            saved = deepcopy(self.review)
            audit = self.review["audits"][phase]
            audit["audit"].update(gate="needs_review", blocks=["readback_uncertain"])
            got = self.run_gate()
            self.assertEqual(got["result"], "HOLD")
            self.assertIn(phase + ":strict_audit_unresolved", got["reasons"])
            self.review = saved

    def test_raw_text_disagreement_cannot_be_relabelled_exact(self):
        self.packet("お疲れさま。")
        self.review["audits"]["export"]["raw_asr"] = "お疲れ様。"
        self.assertIn("export:strict_readback_unresolved", self.run_gate()["reasons"])

    def test_recycled_review_wrong_source_and_same_reviewer(self):
        self.packet()
        self.review["slot"]["hash"] = "0" * 64
        self.review["review"]["export"]["reviewer"] = " FIXTURE-SOURCE  "
        issues = self.run_gate()["reasons"]
        self.assertIn("target_unbound", issues)
        self.assertIn("independent_listeners_unresolved", issues)
        self.assertIn("export:audit_receipt_mismatch", issues)

    def test_missing_local_review_even_with_good_global_axes(self):
        self.packet("応援してる！")
        result = self.run_gate()
        self.assertEqual(result["result"], "HOLD")
        self.assertEqual(len(result["word_targets"]), 2)
        self.assertIn("source:word_missing:ouen@0", result["reasons"])
        self.assertIn("export:word_missing:shiteru@2", result["reasons"])
        self.assertEqual(self.review["audits"]["source"]["audit"]["gate"], "needs_review")

    def test_word_checks_are_specific_to_stage(self):
        self.packet("応援してる！", words=True)
        result = self.run_gate()
        self.assertEqual(result["result"], "PASS", result["reasons"])
        src, exp = (self.review["review"][s] for s in ("source", "export"))
        exp["word_listening"] = deepcopy(src["word_listening"])
        self.review["audits"]["export"]["receipt"] = deepcopy(exp)
        self.assertIn("export:word_unresolved:ouen@0", self.run_gate()["reasons"])

    def test_word_flags_and_intervals(self):
        text = "おーえんしてる！"
        self.packet(text, words=True)
        row = self.review["review"]["source"]
        self.assertEqual(listening_blocks(text, "ja", row, 1), [])
        for index, change in [(0,dict(start=False)),(0,dict(end=2)),(1,dict(end=float("nan"))),
                              (0,dict(end=.8)), (1,dict(start=0)), (0,dict(reason=" ")),
                              (1,dict(human_rejected=True)), (0,dict(status="uncertain")),
                              (0,dict(checks={"long_vowel":"pass"})),(1,dict(findings=[{}])),
                              (0,dict(text="おん")), (0,dict(checks=None))]:
            test = deepcopy(row)
            test["word_listening"][index].update(change)
            self.assertTrue(listening_blocks(text, "ja", test, 1), change)
        for index,target in enumerate(targets(text,"ja")):
            for axis in target["axes"]:
                test = deepcopy(row)
                test["word_listening"][index]["checks"][axis] = "uncertain"
                self.assertIn("word_check:" + target["id"] + ":" + axis,
                              listening_blocks(text, "ja", test, 1))
        row["word_listening"].append(row["word_listening"][0])
        self.assertTrue(listening_blocks(text, "ja", row, 1))

    def test_aliases_repetitions_and_no_irrelevant_targets(self):
        self.assertEqual([t["id"] for t in targets("応援、応援してる！", "ja")],
                         ["ouen@0", "ouen@3", "shiteru@5"])
        for phrase in ("オーエン", "ｵｰｴﾝ", "おうえん", "応 援", "おおえん"):
            self.assertEqual(len(targets(phrase, "ja")), 1)
        self.assertFalse(targets("話してるところだよ。", "ja"))
        self.assertFalse(targets("普通の台詞。", "ja"))
        self.assertFalse(targets("応援", "zh"))

    def test_direct_objection_and_protected_pcm_cannot_be_cleared(self):
        from unittest.mock import patch
        self.packet()
        self.review["audits"]["source"]["direct_decision"] = "review"
        self.assertIn("source:direct_review_unresolved", self.run_gate()["reasons"])
        self.review["audits"]["source"]["direct_decision"] = "pass"
        with patch("voice_reference_router.release_gate.veto_reason", return_value="prior_complaint"):
            self.assertIn("source:protected:prior_complaint", self.run_gate()["reasons"])


    def test_good_script_cannot_clear_bad_articulation_and_rhythm(self):
        self.review["export"]["checks"].update(articulation="fail",rhythm="fail",artifact="not_run")
        self.review["export"]["decision"]="re_record"
        got=self.run_gate()
        self.assertEqual(got["result"],"RE_RECORD")
        self.assertIn("export:articulation",got["reasons"])
        self.assertIn("export:artifact:not_run",got["reasons"])

    def test_unknown_or_transcript_only_never_passes(self):
        self.review["source"]["checks"]["performance"]="uncertain"
        self.review["export"]["method"]="asr_only"
        self.assertEqual(self.run_gate()["result"],"HOLD")

    def test_new_media_or_wrong_cut_invalidates_review(self):
        self.review["binding"]["decode"]["end_ms"]=960
        self.assertEqual(self.run_gate()["reasons"],["export_decode_unverified"])
        self.review["binding"]["final_media_sha256"]="0"*64
        self.assertEqual(self.run_gate()["reasons"],["asset_identity_mismatch"])

    def test_mismatched_negative_receipt_does_not_force_rerecord(self):
        self.review["export"].update(decision="re_record",wav_sha256="0"*64)
        self.assertEqual(self.run_gate()["result"],"HOLD")
