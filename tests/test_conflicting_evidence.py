"""Regression tests for conflicting evidence. Only synthetic fixture signals are used."""
import unittest
import test_priority
import test_release_gate
from voice_reference_router import core, EngineSpec, render_universal
from voice_reference_router.direct_catalog import _verified_onset
from voice_reference_router.retry import _readback


class SourceConflicts(unittest.TestCase):
    setUp = test_priority.PrioritySource.setUp
    target = test_priority.PrioritySource.target
    receipt = test_priority.PrioritySource.receipt
    plan = test_priority.PrioritySource.plan

    def test_default_legacy_review_and_veto_retention(self):
        row = {k: self.r[k] for k in ("role", "language", "pcm_sha256", "reviewer")}
        passed = dict(row,decision="pass")
        source = self.d["index"]
        accepted = core.review_index(source, [passed])
        def quality(index):
            return next(a["quality"] for a in index["assets"] if a["path"]==self.a["path"])
        self.assertEqual(quality(accepted)["state"], "pass_basic")
        reject = core.review_index(accepted, [dict(passed,human_rejected=True)])
        later = core.review_index(reject, [passed])
        self.assertEqual(quality(later)["state"], "reject")
        self.assertTrue(quality(later)["external_review"]["human_rejected"])

    def test_extra_negative_fields_block_source(self):
        original = self.d["index"]
        row = {k: self.r[k] for k in ("role", "language", "pcm_sha256", "reviewer")}
        for defect in (dict(checks=dict(artifact="fail")),dict(uncertainty="free-form comment"),
                       dict(findings=[dict(kind="metallic_or_buzz",certainty="confirmed")])):
            self.d["index"] = core.review_index(original, [dict(row,decision="pass",**defect)])
            self.assertEqual(self.plan(self.target())["status"], "hold")
            q = next(a["quality"] for a in self.d["index"]["assets"] if a["path"]==self.a["path"])
            for k,v in defect.items():
                self.assertEqual(q["external_review"][k], v)

    def test_no_same_reviewer_or_missing_blind(self):
        t = self.target()
        c = self.receipt(t)
        c["reviewer"] = self.r["reviewer"].upper()
        self.assertEqual(self.plan(t,receipt=[c])["status"], "hold")
        no_blind = {k:v for k,v in self.r.items() if k!="target_hidden"}
        self.assertEqual(self.plan(t,no_blind)["status"], "hold")
        self.assertEqual(self.plan(t,dict(self.r,heard_label="sad"))["status"], "hold")

    def test_no_filler_must_not_contain_syllables(self):
        r=dict(onset_kind="none",onset_evidence="synthetic",onset_review_sha256="a"*64,
               onset_review_method="native_audio_blind")
        for evidence in (dict(heard_onset="うん"),dict(onset_syllables=2),dict(onset_syllables=False)):
            self.assertIsNotNone(_verified_onset({"fillers":[]},dict(r,**evidence)))


class OutputConflicts(unittest.TestCase):
    setUp = test_priority.PriorityOutput.setUp
    target = test_priority.PriorityOutput.target
    evidence = test_priority.PriorityOutput.evidence
    render = test_priority.PriorityOutput.render
    read = test_priority.PriorityOutput.read
    listen = test_priority.PriorityOutput.listen
    run_priority = test_priority.PriorityOutput.run_priority

    def test_additional_checks(self):
        for key,extras in (("blind_reviews",dict(artifact="yes")),
                           ("blind_reviews",dict(checks=dict(artifact="fail"))),
                           ("context_reviews",dict(checks=dict(artifact=dict(state="pass",human_rejected=True))))):
            def proof(req,t):
                receipt = self.evidence(req,t)
                r=receipt[key][0]
                if "checks" in extras:
                    r.setdefault("checks",{}).update(extras["checks"])
                else:
                    r.update(extras)
                return receipt
            self.assertEqual(self.run_priority(self.target(),proof)["status"], "hold")

    def test_disagreeing_final_listener(self):
        for extra in (dict(heard_label="happy"), dict(findings=[dict(kind="normal_pause",certainty="uncertain")])):
            def listen(req,m):
                return [dict(self.listen(req,m)[0],**extra)]
            self.assertEqual(self.run_priority(self.target(),self.evidence,listener=listen)["status"],"hold")

    def test_identity_scope(self):
        for other,expected in ((dict(role="role_b"),"hold"),(dict(pcm_sha256="f"*64),"passed")):
            def listen(req,m):
                row = self.listen(req,m)[0]
                return [row,dict(row,human_rejected=True,**other)]
            self.assertEqual(self.run_priority(self.target(),self.evidence,listener=listen)["status"],expected)

    def test_reading_ambiguities(self):
        for written,heard in ((".5","5"),("1. 5","15"),("a part","apart")):
            self.assertEqual(_readback(dict(status="transcribed",text=heard),written,"f"*64),"uncertain")
        for extra in (dict(role="role_b"),dict(language="zh"),dict(checks=dict(reading="fail"))):
            def read(req,m):
                return dict(self.read(req,m),**extra)
            self.assertEqual(self.run_priority(self.target(),self.evidence,readback=read)["status"],"hold")

    def test_ambiguous_defect_cannot_initiate_retry(self):
        for mode in ("voice_only", "voice_instruction"):
            for uncertain in ("top","event"):
                def listen(req,m):
                    row = self.listen(req,m)[0]
                    fault = dict(kind="metallic_or_buzz",start=.1,end=.2,evidence="test")
                    if uncertain=="top":
                        row.update(uncertainty="HOLD")
                    else:
                        fault.update(certainty="uncertain")
                    row.update(decision="reject",findings=[fault])
                    return [row]
                opts = {"direction":"gentle"} if mode.endswith("instruction") else {}
                spec = EngineSpec("fake",mode,"role_a","ja","fake",True)
                r = render_universal(self.dictionary,spec,self.line,root=self.root,output_dir=self.d,
                    render=self.render,readback=self.read,listener=listen,priority_target=self.target(),
                    priority_listener=self.evidence,**opts)
                self.assertEqual(r["status"],"hold")
                self.assertEqual(len(r["attempts"]),1)


class ReleaseConflicts(unittest.TestCase):
    def test_extra_findings_and_checks(self):
        cls = test_release_gate.ReleaseGateTest
        cls.setUpClass()
        self.addCleanup(cls.doClassCleanups)
        for key,extra in ((None,dict(findings=[dict(kind="metallic_or_buzz")])),
                          ("readback",dict(checks=dict(reading="fail"))),
                          ("export",dict(findings=[dict(kind="normal_pause",certainty="uncertain")]))):
            case=cls()
            case.setUp()
            row=case.review[key] if key else case.review
            row.update(extra)
            self.assertEqual(case.run_gate()["result"],"HOLD")
