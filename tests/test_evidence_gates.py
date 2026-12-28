"""Synthetic regression fixtures. A positive case checks data flow only."""
from contextlib import redirect_stdout
from hashlib import sha256
from io import StringIO
import json
import unittest
from unittest.mock import patch

import test_onset_review
import test_priority
import test_release_gate
from voice_reference_router import (EngineSpec, UniversalRequest, cosyvoice_arguments,
                                    plan_engine, render_universal, scan_pcm)
from voice_reference_router.cli import main
from voice_reference_router.gpt_sovits import gpt_sovits_loopback
from voice_reference_router.retry import _readback
from test_universal import fixture


class SourceEvidence(unittest.TestCase):
    setUp = test_priority.PrioritySource.setUp
    target = test_priority.PrioritySource.target
    receipt = test_priority.PrioritySource.receipt
    plan = test_priority.PrioritySource.plan

    def policy(self):
        target = self.target()
        return dict(target=target, direct_reviews=[self.r], stance_reviews=[self.receipt(target)])

    def test_aggregate_before_filter(self):
        for opinion in (dict(label="sad"), dict(label=None, review_state="hold")):
            policy = self.policy()
            policy["direct_reviews"].append({**self.r, **opinion, "reviewer": "second"})
            result = plan_engine(self.d, EngineSpec("test", "reference", "role_a", "ja"),
                                 self.a["transcript"], root=self.root, priority_policy=policy)
            self.assertEqual(result["status"], "hold")
            self.assertEqual(result["selection"]["priority_review_exclusions"], {"conflicting_direct_review": 1})

    def test_source_veto(self):
        target = self.target()
        for modification in (dict(human_rejected=True), dict(target_hidden=False)):
            self.assertEqual(self.plan(target, {**self.r, **modification})["status"], "hold")
        for modification in (dict(human_rejected=True), dict(review_state="hold"), dict(heard_label="sad")):
            proof = {**self.receipt(target), **modification}
            self.assertEqual(self.plan(target, receipt=[proof])["status"], "hold")

    def test_cli_plan(self):
        ix, policy, output = [self.p / (key+".json") for key in ("ix", "policy", "out")]
        ix.write_text(json.dumps(self.d))
        args = ["engine-plan", "--engine", "fixture", "--role", "role_a", "--language", "ja",
                "--mode", "reference", "--text", self.a["transcript"], "--root", str(self.root),
                "--dictionary", str(ix), "--priority-policy", str(policy), "--out", str(output)]
        for reject, code in ((False, 0), (True, 3)):
            doc = self.policy()
            doc["stance_reviews"][0]["human_rejected"] = reject
            policy.write_text(json.dumps(doc))
            self.assertEqual(main(args), code)
            self.assertEqual(json.loads(output.read_text())["reference_selection"], "emotion_context_priority")


class OutputEvidence(unittest.TestCase):
    setUp = test_priority.PriorityOutput.setUp
    target = test_priority.PriorityOutput.target
    evidence = test_priority.PriorityOutput.evidence
    render = test_priority.PriorityOutput.render
    read = test_priority.PriorityOutput.read
    listen = test_priority.PriorityOutput.listen
    run_priority = test_priority.PriorityOutput.run_priority

    def test_priority_veto_and_domains(self):
        for stage, update in (("blind_reviews", dict(human_rejected=True)),
                              ("blind_reviews", dict(domain="reference")),
                              ("context_reviews", dict(review_state="hold")),
                              ("context_reviews", dict(domain="reference"))):
            def proof(req, target):
                receipt = self.evidence(req, target)
                receipt[stage][0].update(update)
                return receipt
            self.assertEqual(self.run_priority(self.target(), proof)["status"], "hold")

    def test_reuse_record_or_reviewer(self):
        for field in ("review_record_id", "reviewer"):
            def proof(req, target):
                receipt = self.evidence(req, target)
                blind = receipt["blind_reviews"][0]
                receipt["context_reviews"][0][field] = " " + blind[field] + " "
                return receipt
            self.assertEqual(self.run_priority(self.target(), proof)["reason"], "duplicate_context_review")

    def test_separate_callbacks(self):
        for veto in (True, False):
            order = []
            def blind(wav):
                self.assertIs(type(wav), bytes)
                self.assertTrue(wav.startswith(b"RIFF"))
                order.append("blind")
                row = self.evidence(self.calls[-1], self.target())["blind_reviews"][0]
                row.pop("role")
                row.pop("language")
                row["human_rejected"] = veto
                return [row]
            def context(req, target):
                order.append("context")
                return self.evidence(req, target)["context_reviews"]
            result = render_universal(self.dictionary, self.voice, self.line, root=self.root,
                                      output_dir=self.d, render=self.render, listener=self.listen,
                                      readback=self.read, direction="gentle", priority_target=self.target(),
                                      blind_listener=blind, context_listener=context)
            self.assertEqual(order, ["blind"] if veto else ["blind", "context"])
            self.assertEqual(result["status"], "hold" if veto else "passed")

    def test_quality_contradictions(self):
        for kind in ("masking_or_muffle", "omission", "wrong_reading", "other", "normal_pause", "veto"):
            def listen(req, metrics):
                record = self.listen(req, metrics)[0]
                if kind == "veto":
                    record["human_rejected"] = True
                else:
                    record["findings"] = [dict(kind=kind, start=.1, end=.2, evidence="test")]
                return [record]
            result = self.run_priority(self.target(), self.evidence, listener=listen)
            self.assertEqual(result["status"], "passed" if kind == "normal_pause" else "hold")

    def test_header_change_during_listener(self):
        def listener(req, metrics):
            with req.output_path.open("ab") as file:
                file.write(b"JUNK\0\0\0\0")
            return self.listen(req, metrics)
        result = self.run_priority(self.target(), self.evidence, listener=listener)
        self.assertEqual(result["status"], "hold")

    def test_reading_boundaries(self):
        self.assertEqual(_readback(dict(status="transcribed", text="15"), "1.5", "a"*64), "uncertain")
        self.assertEqual(_readback(dict(status="transcribed", text="15"), "-15", "a"*64), "uncertain")
        with self.assertRaises(ValueError):
            _readback(dict(status="transcribed", text="a", pcm_sha256="b"*64), "a", "a"*64)
        self.assertEqual(_readback(dict(status="verified_match", text="違う", pcm_sha256="a"*64,
                                        evidence="fixture", source="test"), "a", "a"*64), "uncertain")

    def test_cli_priority_verify(self):
        wav = self.d / "candidate.wav"
        fixture.wav(wav, 411)
        req = UniversalRequest(1, "fake", "voice_only", "role_a", "ja", self.line,
                               None, "fixture", None, None, None, wav)
        proof, readback, listener = [self.d / (name+".json") for name in ("proof", "readback", "listener")]
        target = self.target()
        proof.write_text(json.dumps(dict(target=target, **self.evidence(req, target))))
        metrics = scan_pcm(wav)
        readback.write_text(json.dumps(dict(status="transcribed", text=self.line, evidence="test",
                                            pcm_sha256=metrics["pcm_sha256"], source_sha256=sha256(wav.read_bytes()).hexdigest())))
        args = ["verify",str(wav),"--expected",self.line,"--role","role_a","--language","ja",
                "--priority-evidence",str(proof),"--readback-receipt",str(readback),"--listener",str(listener)]
        for reject, code in ((False, 0), (True, 3)):
            rows = self.listen(req, metrics)
            rows[0]["human_rejected"] = reject
            listener.write_text(json.dumps(rows))
            with redirect_stdout(StringIO()) as printed:
                self.assertEqual(main(args), code)
            self.assertFalse(json.loads(printed.getvalue())["approved_for_release"])
        with redirect_stdout(StringIO()):
            self.assertEqual(main(args[:-2]), 3)
            self.assertEqual(main(args[:-4] + args[-2:]), 3)

    def test_adapters(self):
        req = UniversalRequest(1,"test","reference_instruction","role_a","ja",self.line,"gently",None,
                               self.root / "role_a/initial.wav", self.line,"f"*64,self.d / "unused.wav")
        with self.assertRaises(ValueError):
            cosyvoice_arguments(req, language_frontend=lambda t,l: t+"<|endofprompt|>")
        backend = gpt_sovits_loopback("http://127.0.0.1:9876/tts",engine_role="role_a",language="ja")
        with patch("http.client.HTTPConnection") as mocked, self.assertRaises(ValueError):
            backend(req)
        mocked.assert_not_called()


class OnsetEvidence(unittest.TestCase):
    setUp = test_onset_review.IndependentOnsetTests.setUp
    tearDown = test_onset_review.IndependentOnsetTests.tearDown
    run_review = test_onset_review.IndependentOnsetTests.run_review

    def test_zero_syllables_without_timing(self):
        self.row.update(method="blind full native WAV node_repl.emitAudio SHA256 verified",
                        uncertainty="无明显疑点", approx_onset_s=None, approx_end_s=None)
        self.assertEqual(self.run_review()["onset_kind"], "none")

    def test_insufficient_onset_evidence(self):
        base = dict(self.row)
        for change in (dict(first_word="明日"), dict(uncertainty="uncertain"), dict(review_state="hold"),
                       dict(approx_onset_s=-1), dict(approx_end_s=7), dict(human_rejected=True), dict(syllable_count=False)):
            self.row = {**base, **change}
            self.assertEqual(self.run_review()["onset_kind"], "uncertain")
        for change in (dict(method="unblinded emitAudio"),dict(role="wrong"),dict(language="zh")):
            self.row = {**base, **change}
            with self.assertRaises(ValueError):
                self.run_review()


class ReleaseEvidence(unittest.TestCase):
    def test_release_veto(self):
        fixture_class = test_release_gate.ReleaseGateTest
        fixture_class.setUpClass()
        self.addCleanup(fixture_class.doClassCleanups)
        for phase in ("source", "export", "readback"):
            case = fixture_class()
            case.setUp()
            case.review[phase]["human_rejected"] = True
            self.assertEqual(case.run_gate()["result"], "HOLD")


class ReviewIndexVeto(unittest.TestCase):
    setUp = test_priority.PrioritySource.setUp

    def test_review_does_not_drop_veto(self):
        from voice_reference_router import review_index
        row = dict(self.r, human_rejected=True, decision="pass")
        index = review_index(self.d["index"], [row])
        quality = next(a["quality"] for a in index["assets"] if a["path"] == self.a["path"])
        self.assertEqual(quality["state"], "reject")
        self.assertTrue(quality["external_review"]["human_rejected"])
