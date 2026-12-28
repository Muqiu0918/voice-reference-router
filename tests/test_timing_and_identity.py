"""Counterexamples for receipt identity, timing, label conflicts and retry."""
import unittest
from copy import deepcopy

from voice_reference_router import EngineSpec, map_legacy_observation, plan_engine, render_universal
from voice_reference_router.direct_catalog import _verified_onset
from voice_reference_router.evidence import chronology, quality_conflict
import test_priority

def stamp(start, end):
    return dict(presented_utc=f"2026-12-26T01:02:{start:02}Z",
                recorded_utc=f"2026-12-26T01:02:{end:02}+00:00")


class TimingTests(unittest.TestCase):
    def test_stages(self):
        self.assertEqual(chronology([{}],[{}]), "not_supplied")
        self.assertEqual(chronology([stamp(1,2),stamp(1,4)],[stamp(5,6)]), "ordered")
        for bad in ({}, stamp(1,2), stamp(6,5), {"presented_utc":"bad"},
                    dict(stamp(5,6), recorded_utc="2026-12-26T01:02:06")):
            self.assertEqual(chronology([stamp(2,3)],[bad]), "invalid")

    def test_legacy_observation_is_not_clearance(self):
        observed=dict(artifact="no",uncertainty="free-form note")
        clone=deepcopy(observed)
        mapped=map_legacy_observation(observed)
        self.assertEqual(observed,clone)
        self.assertEqual(mapped["legacy_observation"]["artifact"],"no")
        self.assertEqual(mapped["uncertainty"],clone["uncertainty"])
        self.assertNotIn("checks",mapped)
        self.assertTrue(quality_conflict(map_legacy_observation({"artifact":"no"}), strict=True))
        for observation in ("yes","uncertain","unknown"):
            self.assertTrue(quality_conflict(map_legacy_observation({"artifact":observation}), strict=False))

    def test_lexical_observations(self):
        valid = dict(onset_kind="lexical",heard_onset="うん",onset_review_sha256="a"*64,
                     onset_review_method="native_audio_blind",onset_evidence="test",onset_syllables=2,
                     onset_approx_start=0,onset_approx_end=.3)
        wanted = {"fillers":[("うん",0)]}
        self.assertIsNone(_verified_onset(wanted,valid,1))
        for extra in (dict(onset_syllables=0),dict(onset_syllables=False),
                      dict(onset_disambiguation_uncertainty="HOLD"),dict(onset_human_rejected=True),
                      dict(onset_approx_start=.4),dict(onset_approx_end=1.1)):
            self.assertIsNotNone(_verified_onset(wanted,dict(valid,**extra),1))


class SourceIdentity(unittest.TestCase):
    setUp=test_priority.PrioritySource.setUp
    target=test_priority.PrioritySource.target
    receipt=test_priority.PrioritySource.receipt
    plan=test_priority.PrioritySource.plan

    def test_foreign_identity_scope(self):
        target=self.target()
        for phase in ("direct_reviews","stance_reviews"):
            for same in (True,False):
                policy=dict(target=target,direct_reviews=[self.r],stance_reviews=[self.receipt(target)])
                source=policy[phase][0]
                policy[phase].append(dict(source,role="role_b",human_rejected=True,
                                          pcm_sha256=source["pcm_sha256"] if same else "f"*64))
                result=plan_engine(self.d,EngineSpec("fake","reference","role_a","ja"),
                                   self.a["transcript"],root=self.root,priority_policy=policy)
                self.assertEqual(result["status"],"hold" if same else "audition_candidate")

    def test_unbound_or_cross_phase_conflict(self):
        t=self.target()
        for key in ("review_record_id","review_record_sha256"):
            r=dict(self.r)
            del r[key]
            self.assertEqual(self.plan(t,r)["status"],"hold")
        self.assertEqual(self.plan(t,receipt=[dict(self.receipt(t),label="sad")])["status"],"hold")
        self.assertEqual(self.plan(t,dict(self.r,**stamp(1,2)))["status"],"hold")
        good=self.plan(t,dict(self.r,**stamp(1,2)),[dict(self.receipt(t),**stamp(3,4))])
        self.assertEqual(good["candidates"][0]["review_timeline"],"ordered")


class OutputIdentity(unittest.TestCase):
    setUp=test_priority.PriorityOutput.setUp
    target=test_priority.PriorityOutput.target
    evidence=test_priority.PriorityOutput.evidence
    render=test_priority.PriorityOutput.render
    read=test_priority.PriorityOutput.read
    listen=test_priority.PriorityOutput.listen
    run_priority=test_priority.PriorityOutput.run_priority

    def test_conflicting_label_intensity_and_time(self):
        for change in (dict(label="happy"),dict(heard_intensity=5),stamp(1,2),stamp(4,3)):
            def proof(req,t):
                rows=self.evidence(req,t)
                rows["blind_reviews"][0].update(stamp(2,3))
                rows["context_reviews"][0].update({**stamp(4,5),**change})
                return rows
            self.assertEqual(self.run_priority(self.target(),proof)["status"],"hold")

    def test_pause_must_be_a_bounded_leaf(self):
        good=dict(kind="normal_pause",start=.2,end=.4,evidence="fixture")
        for change in (dict(state="fail"),dict(human_rejected=True),dict(start=1),
                       dict(end=12),dict(findings=[dict(kind="metallic_or_buzz",human_rejected=True)])):
            def listen(req,m):
                return [dict(self.listen(req,m)[0],findings=[dict(good,**change)])]
            self.assertEqual(self.run_priority(self.target(),self.evidence,listener=listen)["status"],"hold")

    def test_retry_requires_corresponding_failure(self):
        for check,certainty,veto,attempts in (("fail","confirmed",False,2),("pass","confirmed",False,1),
                                               ("fail","confirmed",True,1),("fail","uncertain",False,1)):
            def listen(req,m):
                r=self.listen(req,m)[0]
                if req.attempt==1:
                    r["checks"]["artifact"]=check
                    r.update(decision="reject",human_rejected=veto,findings=[
                        dict(kind="metallic_or_buzz",certainty=certainty,start=.1,end=.2,evidence="test")])
                return [r]
            result=render_universal(self.dictionary,EngineSpec("fixture","voice_only","role_a","ja","test",True),
                                    self.line,root=self.root,output_dir=self.d,render=self.render,readback=self.read,
                                    listener=listen,priority_target=self.target(),priority_listener=self.evidence)
            self.assertEqual(len(result["attempts"]),attempts)
            self.assertEqual(result["status"],"passed" if attempts==2 else "hold")
