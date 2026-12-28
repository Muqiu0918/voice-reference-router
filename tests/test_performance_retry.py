import unittest
import test_universal
class PerformanceRetry(unittest.TestCase):
    setUp=test_universal.UniversalTests.setUp
    render=test_universal.UniversalTests.render
    read=test_universal.UniversalTests.read
    listen=test_universal.UniversalTests.listen
    run_case=test_universal.UniversalTests.run_case
    def listener(self,certainty='confirmed',expected='sad'):
        def f(req,m):
            r=self.listen(req,m)
            if req.attempt==1:
                r[0]['checks']['performance']='fail'
                r[0].update(decision='reject',findings=[dict(kind='performance_mismatch',expected_label=expected,heard_label='happy',certainty=certainty,start=.1,end=.3,evidence='synthetic confirmed mismatch')])
            return r
        return f
    def test_verified_emotion_retry(self):
        x=self.run_case(self.ref,listener=self.listener(),tone='hesitant',expected_emotion='sad')
        self.assertEqual(x['status'],'passed');self.assertEqual(len(self.calls),2);self.assertNotEqual(self.calls[0].reference_pcm_sha256,self.calls[1].reference_pcm_sha256)
    def test_uncertain_not_retried(self):
        x=self.run_case(self.ref,listener=self.listener('uncertain'),tone='hesitant',expected_emotion='sad')
        self.assertEqual(x['reason'],'no_confirmed_retry_trigger');self.assertEqual(len(self.calls),1)
    def test_wrong_target_not_retried(self):
        x=self.run_case(self.ref,listener=self.listener(expected='angry'),tone='hesitant',expected_emotion='sad')
        self.assertEqual(x['reason'],'no_confirmed_retry_trigger');self.assertEqual(len(self.calls),1)
    def test_unapproved_remote_retry_still_disabled(self):
        x=self.run_case(self.voice,listener=self.listener(),direction='sadly',expected_emotion='sad')
        self.assertEqual(x['status'],'hold');self.assertEqual(len(self.calls),1)
