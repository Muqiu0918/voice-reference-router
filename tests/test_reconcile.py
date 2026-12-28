import unittest
from voice_reference_router.reconcile import link_timing

def obs(code,start,end):return dict(code=code,start=start,end=end)
def heard(kind,start,end):return dict(kind=kind,start=start,end=end)

class LinkTests(unittest.TestCase):
    def test_local_support_preserves_both_clocks(self):
        q=link_timing([obs("internal_hard_zero_candidate",.82,.98)],[heard("dropout",.81,.97)],3.25)[0]
        self.assertEqual(q["local_interval"],[.82,.98])
        self.assertEqual(q["listener_interval"],[.81,.97])
        self.assertEqual(q["listener_minus_local_ms"],[-10.,-10.])
        self.assertFalse(q["usable_as_trim_point"])
    def test_ambiguous_stays_unlinked(self):
        q=link_timing([obs("stable_narrow_high_band_candidate",1.00,1.22),obs("stable_narrow_high_band_candidate",1.30,1.52)],[heard("metallic_or_buzz",1.10,1.40)],4)[0]
        self.assertEqual(q["link"],"ambiguous")
        self.assertIsNone(q["local_interval"])
    def test_no_artificial_local_match(self):
        q=link_timing([obs("internal_hard_zero_candidate",.8,.98)],[heard("dropout",1.20,1.40)],4)[0]
        self.assertEqual(q["link"],"listener_only")
    def test_natural_pause_never_autoflagged(self):
        self.assertEqual(link_timing([obs("internal_hard_zero_candidate",.8,.98)],[heard("normal_pause",.8,.98)],4),[])
    def test_two_listener_claims_do_not_share_one_signal(self):
        o=[obs("stable_narrow_high_band_candidate",1.0,1.6)]
        f=[heard("metallic_or_buzz",1,1.5),heard("metallic_or_buzz",1.1,1.6)]
        self.assertEqual([x["link"] for x in link_timing(o,f,4)],["ambiguous","ambiguous"])
