import copy, hashlib, json, tempfile, unittest, wave
from pathlib import Path
from voice_reference_router import core, reconcile_onset_review
from voice_reference_router.direct_catalog import _verified_onset

class IndependentOnsetTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.root=Path(self.tmp.name);self.file=self.root/'sample.wav'
        with wave.open(str(self.file),'wb') as f:
            f.setnchannels(1);f.setsampwidth(2);f.setframerate(16000);f.writeframes(b'\x00\x01'*16000)
        self.sha=hashlib.sha256(self.file.read_bytes()).hexdigest();self.pcm=core.scan_pcm(self.file)['pcm_sha256']
        self.asset=dict(role='r',language='ja',path='sample.wav',source_sha256=self.sha,quality=dict(pcm_sha256=self.pcm),transcript='今は少し休もう。')
        self.prior=dict(role='r',language='ja',source_sha256=self.sha,pcm_sha256=self.pcm,label='sad',review_state='audition',onset_kind='lexical',heard_onset='今',onset_evidence='first ordinary word',onset_review_id='old',onset_review_sha256='0'*64,onset_review_method='native_audio_blind')
        self.row=dict(id='test',sha256=self.sha,bytes=self.file.stat().st_size,method='blind node_repl.emitAudio',onset_kind='none',heard_onset=None,first_word='今',syllable_count=0,onset_evidence='ordinary word flows directly into sentence',uncertainty='',approx_onset_s=0,approx_end_s=.1)
    def tearDown(self):self.tmp.cleanup()
    def run_review(self,**opts):
        b=(json.dumps(self.row)+'\n').encode()
        return reconcile_onset_review(self.asset,self.prior,root=self.root,review_jsonl=b,review_id='test',expected_sha256=hashlib.sha256(b).hexdigest(),**opts)
    def test_ordinary_word_correction(self):
        old=copy.deepcopy(self.prior);r=self.run_review()
        self.assertEqual(r['onset_kind'],'none');self.assertEqual(r['label'],'sad');self.assertEqual(self.prior,old)
        self.assertEqual(r['onset_previous']['heard_onset'],'今');self.assertIsNone(_verified_onset({'fillers':[]},r));self.assertTrue(r['not_release_approval'])
    def test_previously_heard_filler_not_erased(self):
        self.prior['heard_onset']='あっ';r=self.run_review();self.assertEqual(r['onset_kind'],'uncertain')
        self.assertEqual(_verified_onset({'fillers':[]},r),'heard_onset_uncertain')
    def test_explicit_text_filler_conflict(self):
        self.asset['transcript']='あっ、今は少し休もう。';self.assertEqual(self.run_review()['onset_kind'],'uncertain')
    def test_filler_confirmation(self):
        self.prior['heard_onset']='あっ';self.row.update(onset_kind='lexical',heard_onset='あっ',syllable_count=2)
        self.assertEqual(self.run_review()['onset_kind'],'lexical')
    def test_uncertainty_holds(self):
        self.row['uncertainty']='HOLD';self.assertEqual(self.run_review()['onset_kind'],'uncertain')
    def test_forbid_wrong_role(self):
        self.asset['role']='other';self.assertRaises(ValueError,self.run_review)
    def test_forbid_changed_source(self):
        self.row['sha256']='1'*64;self.assertRaises(ValueError,self.run_review)
    def test_forbid_bad_direct_method(self):
        self.row['method']='ASR';self.assertRaises(ValueError,self.run_review)
    def test_forbid_missing_first_word(self):
        self.row['first_word']=None;self.assertEqual(self.run_review()['onset_kind'],'uncertain')
    def test_forbid_duplicate_review(self):
        b=(json.dumps(self.row)+'\n') .encode()*2
        with self.assertRaises(ValueError):reconcile_onset_review(self.asset,self.prior,root=self.root,review_jsonl=b,review_id='test',expected_sha256=hashlib.sha256(b).hexdigest())
    def test_forbid_wrong_batch_hash(self):
        b=(json.dumps(self.row)+'\n').encode()
        with self.assertRaises(ValueError):reconcile_onset_review(self.asset,self.prior,root=self.root,review_jsonl=b,review_id='test',expected_sha256='f'*64)
