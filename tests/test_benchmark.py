import unittest
from copy import deepcopy
from voice_reference_router.benchmark import score_bench
def event(kind,start,end):return {"kind":kind,"start":start,"end":end}
T={"schema_version":1,"clips":[
    {"id":"clean","duration":3,"events":[]},
    {"id":"soft","duration":3,"events":[event("metallic_or_buzz",1.47,2.03)]},
    {"id":"shift","duration":4,"timingOf":"soft","pad_seconds":1,"events":[event("metallic_or_buzz",2.47,3.03)]},
    {"id":"natural","duration":3,"events":[event("normal_pause",1.11,1.52)]},
]}
P=[
    {"id":"clean","verdict":"clean","findings":[]},
    {"id":"natural","verdict":"clean","findings":[event("normal_pause",1.1,1.56)]},
    {"id":"soft","verdict":"artifact","findings":[event("metallic_or_buzz",1.4,1.95)]},
    {"id":"shift","verdict":"artifact","findings":[event("metallic_or_buzz",2.5,3.1)]},
]
class Bench(unittest.TestCase):
    def test_padded_not_counted_twice(self):
        r=score_bench(T,P)
        self.assertEqual(r["independent_clips"],3)
        self.assertEqual(r["counts"]["tp"],1)
        self.assertEqual(r["counts"]["tn"],2)
        self.assertEqual(r["timing_pairs"][0]["shift_error_ms"],[100.,150.])
    def test_abstention_distinct_from_miss(self):
        r=score_bench(T,P[:2]);self.assertEqual(r["counts"]["abstain_positive"],1)
        self.assertEqual(r["counts"]["fn"],0)
        self.assertEqual(r["timing_pairs"][0]["status"],"unresolved")
    def test_wrong_span_rejected(self):
        p=deepcopy(P);p[-1]["findings"][0]["end"]=17
        with self.assertRaises(ValueError):score_bench(T,p)
    def test_invalid_padding_detected(self):
        t=deepcopy(T);t["clips"][2]["pad_seconds"]=.5
        with self.assertRaises(ValueError):score_bench(t,P)
    def test_natural_pause_false_alarm_countable(self):
        p=deepcopy(P);p[1].update(verdict="artifact",findings=[event("dropout",1.10,1.56)])
        self.assertEqual(score_bench(T,p)["counts"]["fp"],1)
