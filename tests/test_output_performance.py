import unittest,tempfile,wave,math,struct
from pathlib import Path
from hashlib import sha256
from voice_reference_router import core
from voice_reference_router.output_performance import performance_disposition,frontend_disagreement
class ActualPerformance(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.p=Path(self.tmp.name)/'a.wav'
  with wave.open(str(self.p),'wb')as f:
   f.setnchannels(1);f.setsampwidth(2);f.setframerate(16000);f.writeframes(b''.join(struct.pack('<h',int(6000*math.sin(i*2*math.pi*440/16000)))for i in range(16000)))
  q=core.scan_pcm(self.p);assert q['state']=='pass_basic'
  self.r=dict(role='role_a',language='ja',pcm_sha256=q['pcm_sha256'],source_sha256=sha256(self.p.read_bytes()).hexdigest(),reviewer='reviewer_a',method='native_audio_blind',review_record_sha256='a'*64,review_record_id='01',evidence='synthetic fixture only',target_hidden=True,review_state='confirmed',heard_label='sad',heard_intensity=2,intensity_scale=5)
 def run_case(self,rows=None,**kw):
  args=dict(role='role_a',language='ja',target_intent='comfort',target_label='sad',target_reason='fixture context',receipts=[self.r]if rows is None else rows)
  args.update(kw);return performance_disposition(self.p,**args)
 def test_exact_not_release(self):
  x=self.run_case();self.assertEqual(x['disposition'],'target_match');self.assertFalse(x['approved_for_release'])
 def test_neutral_fallback_not_exact(self):
  self.r['heard_label']='neutral';self.assertEqual(self.run_case(allow_calm_fallback=True)['disposition'],'safe_calm_fallback')
  self.assertEqual(self.run_case()['disposition'],'hold')
 def test_no_opposite(self):
  self.r['heard_label']='happy';self.assertEqual(self.run_case(allow_calm_fallback=True)['reason'],'confirmed_performance_mismatch')
 def test_missing_actual_evidence(self):
  self.assertEqual(self.run_case([])['reason'],'missing_actual_output_review')
  self.r['target_hidden']=False;self.assertEqual(self.run_case()['reason'],'target_not_hidden')
 def test_unconfirmed(self):
  self.r['review_state']='hold';self.assertEqual(self.run_case()['reason'],'uncertain_actual_performance')
 def test_hash_wrong(self):
  self.r['source_sha256']='b'*64;self.assertEqual(self.run_case()['reason'],'output_binding_mismatch')
 def test_two_different_labels(self):
  other=dict(self.r,reviewer='reviewer_b',review_record_id='02',heard_label='neutral')
  self.assertEqual(self.run_case([self.r,other])['reason'],'independent_label_disagreement')
 def test_duplicate(self):
  self.assertEqual(self.run_case([self.r,self.r])['reason'],'duplicate_review')
 def test_intensity_separate(self):
  self.assertEqual(self.run_case(target_intensity=5,intensity_tolerance=1)['reason'],'heard_intensity_outside_target')
  self.assertEqual(self.run_case(target_intensity=2,intensity_tolerance=1)['disposition'],'target_match')
 def test_frontend_not_pass(self):
  x=frontend_disagreement('すみません、少し声が出なくて。','すみません少し声が出なくて',phone_alignment_matches=False)
  self.assertEqual(x['disposition'],'possible_frontend_boundary_disagreement');self.assertFalse(x['approved_for_release'])
 def test_no_long_vowel_or_omission_mask(self):
  for a,b in [('しよ','しよう'),('うん、あとで','うん、あで'),('明日','朝')]:
   self.assertEqual(frontend_disagreement(a,b,phone_alignment_matches=False)['disposition'],'actual_written_difference')
