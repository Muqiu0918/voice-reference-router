import unittest
from hashlib import sha256
from copy import deepcopy
from voice_reference_router import *
from voice_reference_router.priority import CONTEXT_AXES, SOURCE_AXES
import test_direct_catalog
import test_universal
from voice_reference_router.priority import validate_priority_target

def checked(axes):
    return {k:{"state":"pass","evidence":"fixture for "+k} for k in axes}

class PrioritySource(unittest.TestCase):
    def setUp(self):
        test_direct_catalog.DirectCatalog.setUp(self)
        self.r.update(target_hidden=True,review_record_id="direct",review_record_sha256="3"*64)
    def target(self, **kw):
        args=dict(role="role_a",language="ja",text=self.a["transcript"],emotion="happy",
                  intent="tease",reason="warm teasing",context=["speaker and listener know each other"])
        return make_priority_target(**{**args,**kw})
    def receipt(self,t, r=None):
        r=r or self.r
        return {**{k:r[k] for k in ("role","language","pcm_sha256","source_sha256","method","reviewer")},
                "reviewer":"fixture_source_context","context_sha256":t["context_sha256"],"review_record_sha256":"f"*64,"review_record_id":"src",
                "evidence":"synthetic context test","checks":checked(SOURCE_AXES)}
    def plan(self,t,src=None,receipt=None):
        src=self.r if src is None else src
        return plan_engine(self.d,EngineSpec("generic","reference","role_a","ja"),self.a["transcript"],root=self.root,
           priority_policy={"target":t,"direct_reviews":[src],"stance_reviews":[self.receipt(t,src)] if receipt is None else receipt})
    def test_exact_source_context(self):
        r=self.plan(self.target()); self.assertEqual(r["status"],"audition_candidate")
        self.assertEqual(r["candidates"][0]["priority_disposition"],"exact_source_candidate")
    def test_missing_context_proof(self):
        q=self.plan(self.target(),receipt=[]); self.assertEqual(q["status"],"hold")
    def test_wrong_attitude_same_emotion(self):
        t=self.target();r=self.receipt(t);r["checks"]["attitude"]["state"]="fail"
        self.assertEqual(self.plan(t,receipt=[r])["status"],"hold")
    def test_wrong_prosody_same_emotion(self):
        t=self.target();r=self.receipt(t);r["checks"]["prosody"]["state"]="uncertain"
        self.assertEqual(self.plan(t,receipt=[r])["status"],"hold")
    def test_fallback_incompatible_attitude(self):
        t=self.target(allow_calm_fallback=True);src={**self.r,"label":"neutral"};r=self.receipt(t,src)
        r["checks"]["attitude"]["state"]="fail"
        self.assertEqual(self.plan(t,src,receipt=[r])["status"],"hold")
    def test_neutral_preview_explicit_only(self):
        src={**self.r,"label":"neutral"}
        self.assertEqual(self.plan(self.target(),src)["status"],"hold")
        t=self.target(allow_calm_fallback=True)
        self.assertEqual(self.plan(t,src)["candidates"][0]["priority_disposition"],"compatible_fallback_preview")
    def test_opposite_never_eligible(self):
        t=self.target(allow_calm_fallback=True);self.assertEqual(self.plan(t,{**self.r,"label":"sad"})["status"],"hold")
    def test_context_reuse_denied(self):
        a=self.target();b=self.target(context=["stranger, tense disagreement"])
        self.assertEqual(self.plan(b,receipt=[self.receipt(a)])["status"],"hold")
    def test_modified_target_denied(self):
        t=self.target();t["context"].append("changed")
        with self.assertRaises(ValueError): self.plan(t)
    def test_missing_or_duplicate_review_hold(self):
        t=self.target();r=self.receipt(t)
        self.assertEqual(self.plan(t,receipt=[r,r])["status"],"hold")

class PriorityOutput(unittest.TestCase):
    setUp=test_universal.UniversalTests.setUp
    render=test_universal.UniversalTests.render
    listen=test_universal.UniversalTests.listen
    read=test_universal.UniversalTests.read
    def target(self, **kw):
        args=dict(role="role_a",language="ja",text=self.line,emotion="sad",intent="comfort",
                  reason="comfort a disappointed friend",context=["A friend lost a competition", "Stay close and reassure quietly"])
        return make_priority_target(**{**args,**kw})
    def evidence(self,req,t,label="sad",veto=False,fail=None,missing=False):
        p=req.output_path; m=scan_pcm(p)
        base=dict(role=req.role,language=req.language,pcm_sha256=m["pcm_sha256"],source_sha256=sha256(p.read_bytes()).hexdigest(),
                  method="human_audio",reviewer="blind_fixture",review_record_sha256="a"*64,review_record_id="out",
                  evidence="synthetic fixture",target_hidden=True,review_state="confirmed",heard_label=label,heard_intensity=2,intensity_scale=5)
        contextual={**base,"context_sha256":t["context_sha256"],"reviewer":"context_fixture","review_record_id":"ctx",
                    "checks":checked(CONTEXT_AXES),"human_rejected":veto}
        if fail:contextual["checks"][fail]["state"]="fail"
        return {"blind_reviews":[base],"context_reviews":[] if missing else [contextual]}
    def run_priority(self,t,proof,readback=None,listener=None):
        return render_universal(self.dictionary,self.voice,self.line,root=self.root,output_dir=self.d,
          render=self.render,listener=listener or self.listen,readback=readback or self.read,direction="gentle",
          priority_target=t,priority_listener=proof)
    def test_exact_context_and_readback(self):
        log=[]
        def proof(req,t):log.append("emotion_context");return self.evidence(req,t)
        def read(req,m):log.append("reading");return self.read(req,m)
        r=self.run_priority(self.target(),proof,read);self.assertEqual(r["status"],"passed");self.assertEqual(log,["emotion_context","reading"])
    def test_emotion_mismatch_blocks_readback(self):
        def forbidden(*args): self.fail("later quality must not override emotion")
        r=self.run_priority(self.target(),lambda req,t:self.evidence(req,t,label="happy"),forbidden)
        self.assertEqual(r["reason"],"confirmed_performance_mismatch")
    def test_uncertain_emotion_blocks(self):
        r=self.run_priority(self.target(),lambda req,t:self.evidence(req,t,label="uncertain"))
        self.assertEqual(r["status"],"hold")
    def test_neutral_is_not_exact_even_clean_audio(self):
        r=self.run_priority(self.target(allow_calm_fallback=True),lambda req,t:self.evidence(req,t,label="neutral"))
        self.assertEqual(r["status"],"hold");self.assertEqual(r["reason"],"compatible_fallback_preview_not_exact")
        self.assertIsNone(r["selected_output"])
    def test_context_axis_veto(self):
        for axis in CONTEXT_AXES:
            r=self.run_priority(self.target(),lambda req,t:self.evidence(req,t,fail=axis))
            self.assertEqual(r["reason"],axis+"_not_confirmed")
    def test_human_rejection_gate(self):
        r=self.run_priority(self.target(),lambda req,t:self.evidence(req,t,veto=True))
        self.assertEqual(r["reason"],"human_listening_rejection")
    def test_missing_context_holds(self):
        r=self.run_priority(self.target(),lambda req,t:self.evidence(req,t,missing=True))
        self.assertEqual(r["reason"],"missing_contextual_output_review")
    def test_context_conflict_holds(self):
        def wrong(req,t):
            p=self.evidence(req,t);p["context_reviews"][0]["context_sha256"]="0"*64;return p
        self.assertEqual(self.run_priority(self.target(),wrong)["reason"],"context_review_identity_mismatch")
    def test_readback_remains_mandatory(self):
        r=self.run_priority(self.target(),lambda req,t:self.evidence(req,t),readback=lambda req,m:{"status":"transcribed","text":"wrong"})
        self.assertEqual(r["status"],"hold")
    def test_target_intensity_is_independent(self):
        t=self.target(intensity=5,intensity_tolerance=1)
        r=self.run_priority(t,lambda req,t:self.evidence(req,t))
        self.assertEqual(r["reason"],"heard_intensity_outside_target")
    def test_missing_priority_listener_prevents_render(self):
        r=self.run_priority(self.target(),None)
        self.assertEqual(r["reason"],"independent_emotion_and_context_listener_required")
        self.assertEqual(len(self.calls),0)
