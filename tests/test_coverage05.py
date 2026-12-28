"""Strict source coverage regressions. All audio and review evidence is synthetic."""
import contextlib
import io
import json
import unittest
import wave
from copy import deepcopy
from hashlib import sha256
from unittest.mock import patch

import test_guard05
import test_priority
from voice_reference_router import EngineSpec, guard, guard_cli, priority_reference_preview
from voice_reference_router.coverage import coverage
from voice_reference_router.guard import BLOCKED, request


def times(start, end):
    return dict(presented_utc=f"2026-01-01T01:00:{start:02}Z",
                recorded_utc=f"2026-01-01T01:00:{end:02}Z")


class CoverageTests(unittest.TestCase):
    target = test_priority.PrioritySource.target
    receipt = test_priority.PrioritySource.receipt

    def setUp(self):
        test_priority.PrioritySource.setUp(self)
        self.t = self.target(context=["between two friends", self.a["transcript"]],
                             intensity=3, intensity_tolerance=1)
        self.r.update(intensity=3, intensity_scale=5, transcript_hidden=True,
                      heard_intent="tease", **times(1, 2))
        self.s = dict(self.receipt(self.t), **times(3, 4),
                      reference_text_sha256=sha256(self.a["transcript"].encode()).hexdigest())

    def check(self, **options):
        args = dict(root=self.root, target=self.t, direct_reviews=[self.r], stance_reviews=[self.s])
        result = coverage(self.d, **{**args, **options})
        self.assertFalse(result["approved_for_release"])
        self.assertEqual(result, json.loads(json.dumps(result, allow_nan=False)))
        return result

    def held(self, **options):
        result = self.check(**options)
        self.assertEqual(result["status"], "HOLD")
        self.assertEqual(result["candidates"], [])
        self.assertTrue(result["held"])

    def test_context_and_listening_remain_separate_and_fit_guard_request(self):
        before = deepcopy((self.r, self.s, self.t, self.d))
        result = self.check()
        self.assertEqual(result["status"], "CANDIDATE")
        self.assertEqual(result["semantic"]["intent"], self.t["intent"])
        self.assertEqual(result["counts"]["eligible"], 1)
        c, = result["candidates"]
        self.assertEqual(c["listening"]["blind"]["evidence"], self.r["reason"])
        self.assertEqual(c["listening"]["contextual"]["checks"], self.s["checks"])
        self.assertFalse(c["approved_for_release"])
        ticket = request(EngineSpec("generic", "reference", "role_a", "ja"),
                         self.t, model="fixture", seed=15, reference=c)
        for field in ("source_sha256", "pcm_sha256"):
            self.assertEqual(ticket["reference"][field], self.r[field])
        self.assertEqual(before, (self.r, self.s, self.t, self.d))

    def test_target_must_be_exact_and_bound_to_the_whole_line(self):
        for change in (dict(context=[self.t["text"]]), dict(context=["friend", "うーん"]),
                       dict(allow_calm_fallback=True), dict(intensity=None, intensity_tolerance=None)):
            t = self.target(**{**dict(context=self.t["context"], intensity=3, intensity_tolerance=1),
                               **change})
            self.held(target=t, stance_reviews=[dict(self.s, context_sha256=t["context_sha256"])])
        self.held(target=dict(self.t, intent="excited"))
        self.held(target=self.target(context=["another scene", self.t["text"]],
                                     intensity=3, intensity_tolerance=1))

    def test_missing_receipts_or_partial_dates_never_count(self):
        for absent in ([], None):
            self.held(direct_reviews=absent)
            self.held(stance_reviews=absent)
        for field in ("target_hidden", "transcript_hidden", "heard_intent"):
            self.held(direct_reviews=[{k:v for k,v in self.r.items() if k != field}])
        for axis in ("attitude", "prosody"):
            contextual = deepcopy(self.s)
            contextual["checks"][axis]["state"] = "uncertain"
            self.held(stance_reviews=[contextual])
        strip = lambda r: {k: v for k, v in r.items() if not k.endswith("_utc")}
        self.held(direct_reviews=[strip(self.r)], stance_reviews=[strip(self.s)])
        self.held(stance_reviews=[dict(self.s, **times(1, 3))])
        self.held(direct_reviews=[dict(self.r, recorded_utc=None)])
        self.held(stance_reviews=[dict(self.s, **{k:v.replace("2026", "2099")
                                                  for k,v in times(3, 4).items()})])

    def test_incomplete_and_conflicting_receipts(self):
        for patch_data in (dict(label="neutral"), dict(target_hidden=False), dict(transcript_hidden=False),
                           dict(intensity=None), dict(intensity=5), dict(heard_intensity=4), dict(heard_intent="warn"),
                           dict(review_record_sha256=""), dict(human_rejected=True),
                           dict(source_sha256="a"*64), dict(pcm_sha256="b"*64)):
            self.held(direct_reviews=[dict(self.r, **patch_data)])
        for patch_data in (dict(language="en"), dict(role="role_b"), dict(checks={}),
                           dict(target_hidden=True), dict(context_sha256="a"*64), dict(intent="warn"),
                           dict(source_sha256="a"*64), dict(reviewer=self.r["reviewer"]),
                           dict(heard_intensity=2, intensity_scale=5)):
            self.held(stance_reviews=[dict(self.s, **patch_data)])
        self.held(direct_reviews=[self.r, dict(self.r, human_rejected=True)])
        self.held(stance_reviews=[self.s, dict(self.s, language="en")])
        self.held(direct_reviews=[self.r, dict(self.r, role="role_b")])
        self.held(direct_reviews=[self.r, dict(self.r, pcm_sha256="f"*64)])

    def test_reference_text_and_unresolved_evidence(self):
        self.held(stance_reviews=[{k: v for k, v in self.s.items() if k != "reference_text_sha256"}])
        self.held(stance_reviews=[dict(self.s, reference_text_sha256="f"*64)])
        for change in (dict(status="hold"), dict(recheck26_flags=["unresolved"]),
                       dict(onset_human_rejected=True), dict(target_intent="warn"),
                       dict(target_text="different"), dict(heard_intent="explain")):
            self.held(direct_reviews=[dict(self.r, **change)])
            self.held(stance_reviews=[dict(self.s, **change)])
        for change in (dict(human_rejected=True), dict(issues=["unresolved"])):
            with patch.dict(self.a["quality"], change):
                self.held()
        with patch.dict(self.a, transcript=self.a["transcript"] + " "):
            self.held()
        # Stale imported quality lies about a clipped WAV. Even matching hashes cannot clear it.
        clipped = next(a for a in self.d["index"]["assets"] if a["path"] == "role_a/clipped.wav")
        clipped["quality"].update(state="pass_basic", issues=[])
        left = dict(pcm_sha256=clipped["quality"]["pcm_sha256"], source_sha256=clipped["source_sha256"])
        self.held(direct_reviews=[dict(self.r, **left)], stance_reviews=[dict(self.s, **left)])

    def test_conflicting_index_ownership_and_changed_audio(self):
        rows = self.d["index"]["assets"]
        rows.append(dict(self.a, role="role_b"))
        self.held()
        rows.pop()
        path = self.root / self.a["path"]
        original = path.read_bytes()
        path.write_bytes(original + b"metadata")
        self.held()
        changed = bytearray(original)
        changed[-1] ^= 1
        path.write_bytes(changed)
        digest = sha256(changed).hexdigest()
        self.a["source_sha256"] = digest
        self.held(direct_reviews=[dict(self.r, source_sha256=digest)],
                  stance_reviews=[dict(self.s, source_sha256=digest)])

    def test_veto_by_raw_pcm_blocks_candidate(self):
        with wave.open(str(self.root / self.a["path"]), "rb") as f:
            raw = sha256(f.readframes(f.getnframes())).hexdigest()
        with patch.dict(BLOCKED, {raw: "isolated_reference"}):
            self.held()
            self.assertEqual(self.check()["strict_exclusions"], {"protected_source_veto": 1})

    def test_reference_adapter_and_cli_on_the_same_policy(self):
        spec = EngineSpec("generic", "reference", "role_a", "ja")
        policy = dict(dictionary=self.d, direct_reviews=[self.r], stance_reviews=[self.s])
        path = self.p / "policy.json"
        path.write_text(json.dumps(dict(policy, target=self.t)), encoding="utf-8")
        calls = []

        def render(ticket, out, ref):
            calls.append(ref)
            if out.parent.name == "replay":
                out.write_bytes((self.root / "role_a/natural-pause.wav").read_bytes())
            else:
                with wave.open(str(out), "wb") as f:
                    f.setparams((1, 2, 16000, 16000, "NONE", "not compressed"))
                    f.writeframes((b"\x00\x10" * 20 + b"\x00\xf0" * 20) * 400)
            return guard.binding(out, ticket)

        def run(name):
            stdout = io.StringIO()
            with contextlib.redirect_stdout(stdout):
                code = guard_cli.main(["coverage", str(path), "--root", str(self.root)])
            result = guard.run_guarded(spec, self.t, model="mock", seed=10,
                                       sources=dict(policy, root=self.root), directory=self.p / name,
                                       render=render, review=lambda p, b, t: test_guard05.proof(b, t))
            self.assertFalse(result["approved_for_release"])
            return code, json.loads(stdout.getvalue())["status"], result["status"]

        self.assertEqual(run("available"), (0, "CANDIDATE", "REVIEW_CANDIDATE"))
        self.assertEqual(run("replay"), (0, "CANDIDATE", "HOLD"))
        with wave.open(str(self.root / self.a["path"]), "rb") as f:
            raw = sha256(f.readframes(f.getnframes())).hexdigest()
        with patch.dict(BLOCKED, {raw: "isolated_reference"}):
            self.assertEqual(run("held"), (3, "HOLD", "HOLD"))
        self.assertEqual(calls, [(self.root / self.a["path"]).resolve()] * 2)

    def test_acoustic_hints_cannot_override_order_or_hold(self):
        b = next(a for a in self.d["index"]["assets"] if a["path"] == "role_a/medial.wav")
        b["transcript"] = self.a["transcript"]
        r = dict(self.r, source_sha256=b["source_sha256"], pcm_sha256=b["quality"]["pcm_sha256"],
                 review_record_id="b", intensity=2, emotion2vec_score=1.0)
        s = dict(self.s, source_sha256=r["source_sha256"], pcm_sha256=r["pcm_sha256"],
                 review_record_id="context-b")
        args = dict(direct_reviews=[r, self.r], stance_reviews=[self.s, s])
        baseline = priority_reference_preview(self.d, "role_a", "ja", self.t["text"],
                                              root=self.root, target=self.t, **args)
        expected = [c["pcm_sha256"] for c in baseline["candidates"]]
        self.assertEqual(expected, [self.r["pcm_sha256"], r["pcm_sha256"]])
        result = self.check(**args)
        self.assertEqual([c["pcm_sha256"] for c in result["candidates"]], expected)
        self.assertEqual(self.check(top=1, **args)["counts"]["eligible"], 2)
        args["direct_reviews"][1] = dict(self.r, transcript_hidden=False)
        self.assertEqual(self.check(top=1, **args)["candidates"][0]["pcm_sha256"], expected[1])
        self.held(acoustic_rerank=True)

    def test_partial_or_wrong_stage(self):
        self.held(stance_reviews=[dict(self.s,whole_utterance=False)])
        self.held(stance_reviews=[dict(self.s,transcript_hidden=True)])
