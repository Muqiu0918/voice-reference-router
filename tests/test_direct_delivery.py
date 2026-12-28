import unittest
import test_direct_catalog
from voice_reference_router.direct_catalog import _delivery_policy, _delivery_fit, _verified_onset
class DeliveryTests(unittest.TestCase):
    setUp=test_direct_catalog.DirectCatalog.setUp
    plan=test_direct_catalog.DirectCatalog.plan
    policy=test_direct_catalog.DirectCatalog.policy
    def test_invalid_policy_rejected(self):
        for x in [{},{'reason':'x','intensity':3},{'reason':'x','reference_seconds':[10,3]},{'reason':'x','invented':3}]:
            with self.assertRaises(ValueError):_delivery_policy(x)
    def test_heard_intensity_required_and_banded(self):
        p={'reason':'gentle excitement','intensity':2,'intensity_tolerance':1}
        self.assertEqual(self.plan(delivery=p)['status'],'hold')
        self.r.update(intensity=5,intensity_scale=5)
        self.assertEqual(self.plan(delivery=p)['status'],'hold')
        self.r.update(intensity=2)
        report=self.plan(delivery=p)
        self.assertEqual(report['status'],'audition_candidate')
        self.assertEqual(report['candidates'][0]['delivery_fit']['heard_intensity_difference'],0)
        self.assertFalse(report['approved_for_release'])
    def test_duration_is_engine_explicit(self):
        p={'reason':'backend min seconds','reference_seconds':[80,90]}
        report=self.plan(delivery=p)
        self.assertEqual(report['status'],'hold')
        self.assertGreater(report['selection']['held']['engine_reference_duration'],0)
    def test_measured_pace_not_guessed(self):
        m={'quality':{'seconds':3,'active_seconds':1,'pauses':[]},'profile':{'text_units':8}}
        p=_delivery_policy({'reason':'natural conversation','pace_units_per_sec':[5,10]})
        self.assertEqual(_delivery_fit(p,{},m)[0]['active_units_per_sec'],8)
        self.assertEqual(_delivery_fit(p,{}, {'quality':{},'profile':{}})[1],'missing_measured_pace')
        self.assertEqual(_delivery_fit(_delivery_policy({'reason':'slow','pace_units_per_sec':[1,2]}),{},m)[1],'measured_pace_outside_target')
    def test_explicit_direct_onset_requires_actual_evidence(self):
        r=dict(onset_review_sha256='0'*64,onset_review_method='native_audio_blind',onset_kind='lexical',heard_onset='ふふっ',onset_evidence='clear syllables')
        w={'fillers':[('ふふっ',0)]}
        self.assertEqual(_verified_onset(w,{}),'missing_actual_onset_review')
        self.assertIsNone(_verified_onset(w,r))
        self.assertEqual(_verified_onset(w,{**r,'onset_kind':'nonlexical'}),'nonlexical_or_missing_heard_filler')
        self.assertEqual(_verified_onset(w,{**r,'heard_onset':'うん'}),'heard_filler_mismatch')
        self.assertEqual(_verified_onset(w,{**r,'onset_kind':'uncertain'}),'heard_onset_uncertain')
        self.assertEqual(_verified_onset({'fillers':[]},r),'unexpected_heard_onset')
    def test_direct_onset_gate_integrated(self):
        p={'reason':'require clearly spoken opening','verify_onset':True}
        self.assertEqual(self.plan(delivery=p)['status'],'hold')
        r={**self.r,'onset_review_sha256':'0'*64,'onset_review_method':'native_audio_blind',
           'onset_kind':'lexical','heard_onset':'えっ','onset_evidence':'clear start'}
        from voice_reference_router.utterance_shape import shape
        from voice_reference_router import core
        wanted=shape(core,self.a['transcript'],'ja')
        tokens=[x for x,at in wanted['fillers']if at<=.08]
        if tokens:r['heard_onset']=tokens[0]
        else:r['onset_kind']='none'
        self.assertEqual(self.plan(delivery=p,direct_reviews=[r])['status'],'audition_candidate')
