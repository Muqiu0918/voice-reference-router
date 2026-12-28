import unittest
from voice_reference_router.output_audit import audit_output
Q={"pcm_sha256":"123","state":"review","seconds":3.2,
   "issues":[{"code":"internal_hard_zero_candidate","start":.82,"end":.98}]}
R={"pcm_sha256":"123","role":"role_d","language":"ja","reviewer":"test",
   "decision":"review","findings":[{"kind":"dropout","start":.81,"end":.97}]}
class OutputAudit(unittest.TestCase):
    def test_wait_when_no_required_evidence(self):
        q={**Q,"state":"pass_basic"}
        x=audit_output(q,"not_run",[],role="role_d",language="ja",require_readback=True,require_listener=True)
        self.assertEqual(x["gate"],"needs_review")
        self.assertEqual(x["blocks"],["readback_missing","listener_missing"])
    def test_retains_review_and_two_intervals(self):
        x=audit_output(Q,"normalized_exact",[R],role="role_d",language="ja")
        self.assertEqual(x["gate"],"needs_review")
        link=x["listener"]["timing_links"][0]
        self.assertEqual(link["local_interval"],[.82,.98])
        self.assertEqual(link["listener_interval"],[.81,.97])
        self.assertFalse(link["usable_as_trim_point"])
    def test_hash_mismatch_never_silently_passes(self):
        x=audit_output({**Q,"state":"pass_basic","pcm_sha256":"other"},"normalized_exact",[R],role="role_d",language="ja")
        self.assertEqual(x["gate"],"needs_review")
        self.assertIn("listener_report_not_for_this_wav",x["blocks"])
    def test_no_proof_about_source(self):
        x=audit_output({**Q,"state":"pass_basic"},"not_run",[])
        self.assertEqual(x["perceptual"],"not_run")
        self.assertIn("not the reference",x["provenance"])
    def test_perceptual_pass_cannot_override_signal(self):
        good={**R,"decision":"pass","findings":[]}
        x=audit_output({**Q,"state":"reject"},"normalized_exact",[good],role="role_d",language="ja")
        self.assertEqual(x["gate"],"reject")
    def test_readback_warning_not_hidden_by_listener_pass(self):
        good={**R,"decision":"pass","findings":[]}
        self.assertEqual(audit_output({**Q,"state":"pass_basic"},"needs_review",[good],role="role_d",language="ja")["gate"],"needs_review")
