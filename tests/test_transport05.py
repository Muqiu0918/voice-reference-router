from copy import deepcopy
from contextlib import redirect_stdout
from hashlib import sha256
import io
import json
import unittest
from base64 import b64encode
import test_guard05
from voice_reference_router import guard,guard_cli,local_bridge

class TransportTests(unittest.TestCase):
    setUp=test_guard05.Guard.setUp

    def test_desktop_only_inspection(self):
        raw=self.p.read_bytes()
        h=sha256(raw).hexdigest()
        src="data:audio/wav;base64,"+b64encode(raw).decode()
        for data in (src,dict(src=src,reading="match")):
            row=local_bridge.inspect_result(data,final=True,expected_sha256=h)
            self.assertEqual(row["status"],"HOLD")
            self.assertEqual(row['pcm_sha256'],self.bound["pcm_sha256"])
            self.assertNotIn("pcm_sha256",local_bridge.inspect_result(data,final=False,expected_sha256=h))
            self.assertNotIn("pcm_sha256",local_bridge.inspect_result(data,final=True,expected_sha256="0"*64))

    def test_positive_and_veto_cli(self):
        q=self.d/"ticket.json"
        r=self.d/"evidence.json"
        q.write_text(json.dumps(dict(ticket=self.ticket,target=self.t)))
        for veto,code in [(False,0),(True,3)]:
            e=dict(self.ok,human_rejected=veto)
            r.write_text(json.dumps(e))
            with redirect_stdout(io.StringIO()):
                self.assertEqual(guard_cli.main(["verify",str(self.p),str(q),str(r)]),code)
        r.write_text('{"human_rejected":true,"human_rejected":false}')
        with redirect_stdout(io.StringIO()):
            self.assertEqual(guard_cli.main(["verify",str(self.p),str(q),str(r)]),3)

    def test_explicit_retry_and_confirmation(self):
        for flag in ("burst","mechanical"):
            for defect in ("reuse","domain","conflict","expired"):
                bad=test_guard05.proof(self.bound,self.t,flag)
                if defect=="reuse":bad["confirmation"]["review_record_sha256"]=bad["blind"][0]["review_record_sha256"]
                if defect=="domain":bad['confirmation']["domain"]="reference"
                if defect=="conflict":bad["blind"][1]["fault"]=dict(kind="reading",start=.15,end=.19)
                if defect=="expired":bad["confirmation"]["presented_utc"]="2000-01-01T00:00:00Z"
                self.assertFalse(guard.evaluate(self.p,ticket=self.ticket,target=self.t,envelope=bad)["retryable"])
