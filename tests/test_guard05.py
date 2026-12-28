"""Synthetic PCM and synthetic evidence only. These fixtures do not establish audible accuracy."""
import contextlib
import io
import json
import os
import shutil
import time
import unittest
import wave
from copy import deepcopy
from datetime import timedelta
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch
import test_universal
from voice_reference_router import EngineSpec,make_priority_target,core
from voice_reference_router import guard as g,guard_cli


def stamp(dt):
    return dt.isoformat()


def proof(bound,t,broken=None):
    """Mock two independent listeners per stage and a separate confirming observer."""
    link=g.receipt_link(bound)
    start=g._time(bound["request"]["issued_utc"])
    # Wait for a positive clock interval. Synthetic timestamps stay within this call.
    time.sleep(.001)
    span=(g._utc()-start)/10
    def tick(n):return stamp(start+n*span)
    out=dict(binding=bound,whole_utterance=True,human_rejected=False,blind=[],context=[])
    for n in range(4):
        who=f"fixture{n}"
        q=dict(**link,reviewer=who,review_record_id=who,review_record_sha256=sha256(who.encode()).hexdigest(),
               target_hidden=n<2,transcript_hidden=n<2,method="native_audio_blind",review_state="confirmed",heard_label=t["emotion"],
               heard_intent=t["intent"],heard=t["text"],evidence="synthetic contract",audible=dict.fromkeys(g.AUDIBLE,"pass"),
               presented_utc=tick(2*n),recorded_utc=tick(2*n+1))
        if n<2:
            q.update(heard_intensity=t["intensity"],intensity_scale=5)
        else:
            q.update(context_sha256=t["context_sha256"],checks={k:dict(state="pass",evidence="fixture")for k in
                     ("attitude","prosody","continuity","naturalness")})
        if broken:
            q["audible"][broken]="fail"
            if n>=2:q["fault"]=dict(kind=broken,start=.1,end=.2)
        out["blind" if n<2 else "context"].append(q)
    if broken:
        out["confirmation"]=dict(**link,kind=broken,start=.12,end=.19,method="native_audio_blind",
                         review_state="confirmed",reviewer="fixture5",review_record_sha256="b"*64,review_record_id="fixture5",presented_utc=tick(8),evidence="fixture",recorded_utc=tick(9))
    out["readback"]=dict(**link,presented_utc=tick(7),recorded_utc=tick(8),source="test",status="transcribed",text=t["text"],evidence="fixture")
    out["voice"]=dict(**link,presented_utc=tick(7),recorded_utc=tick(8),source="test",status="no_cue",evidence="fixture")
    return out


class Guard(unittest.TestCase):
    def setUp(self):
        test_universal.UniversalTests.setUp(self)
        self.t=make_priority_target(role="role_a",language="ja",text=self.line,emotion="sad",intent="comfort",
             intensity=2,intensity_tolerance=1,reason="fixture",context=["standalone fixture",self.line])
        self.s=EngineSpec("mock","voice_only","role_a","ja","id",allow_retry=True)
        # Directory order varies by filesystem and may put clipped.wav first.
        self.p = self.root / "role_a" / "initial.wav"
        self.ticket=g.request(self.s,self.t,model="mock-v1",seed=1)
        self.bound=g.binding(self.p,self.ticket)
        self.ok=proof(self.bound,self.t)

    def evaluate(self,e):
        return g.evaluate(self.p,ticket=self.ticket,target=self.t,envelope=e)

    def blocked(self,e):
        result=self.evaluate(e)
        self.assertEqual(result["status"],"HOLD")
        self.assertFalse(result["retryable"] or result["approved_for_release"])

    def test_mock(self):
        v=self.evaluate(self.ok)
        self.assertEqual(v["status"],"REVIEW_CANDIDATE",v)
        self.assertFalse(v["approved_for_release"])
        self.assertEqual(len(v["gates"]),6)

    def test_context_requires_bound_words_without_priming_blind_receipts(self):
        from voice_reference_router.pronunciation import targets
        t = make_priority_target(role="role_a", language="ja", text="応援してる！",
            emotion="sad", intent="comfort", intensity=2, intensity_tolerance=1, reason="fixture",
            context=["standalone fixture", "応援してる！"])
        ticket = g.request(self.s, t, model="mock-v1", seed=1)
        bound = g.binding(self.p, ticket)
        e = proof(bound, t)
        def status():
            return g.evaluate(self.p, ticket=ticket, target=t, envelope=e)["status"]
        self.assertEqual(status(), "HOLD")
        for row in e["context"]:
            row["word_listening"] = [dict(id=target["id"], text=target["text"],
                 start=i*.1, end=i*.1+.08, wav_sha256=bound["source_sha256"],
                 heard=target["text"], reason="fixture", checks=dict.fromkeys(target["axes"], "pass"))
                 for i,target in enumerate(targets(t["text"], "ja"))]
        self.assertEqual(status(), "REVIEW_CANDIDATE")
        e["context"][1]["word_listening"][0]["checks"]["long_vowel"] = "uncertain"
        self.assertEqual(status(), "HOLD")

    def test_evidence(self):
        for path,value in [
            (("human_rejected",),True),(("context",1,"heard"),"異なる"),(("blind",0,"transcript_hidden"),False),
            (("context",0,"whole_utterance"),False),(("context",0,"text"),"違う"),
            (("context",0,"checks","attitude","status"),"hold"),(("context",0,"target_text"),"違う"),
            (("context",0,"intent"),"tease"),(("context",1,"heard_intent"),"tease"),
            (("voice","presented_utc"),"2001-01-01T00:00:00Z"),(("whole_utterance",),False),(("voice","status"),"unknown"),
            (("context",0,"audible","reading"),"fail"),(("context",1,"audible","natural"),"unknown"),
            (("blind",0,"audible","mechanical"),"fail"),(("context",0,"audible","burst"),"fail"),
            (("blind",1,"audible","voice"),"unsure"),(("blind",0,"heard"),"違う"),
            (("blind",0,"heard_intensity"),5),(("blind",0,"heard_label"),"happy"),
            (("blind",0,"heard_intent"),"tease"),(("context",0,"human_rejected"),True),
            (("context",1,"context_sha256"),"a"*64),(("blind",0,"reviewer"),"fixture3"),
            (("readback","role"),"role_b"),(("voice","language"),"zh"),(("readback","status"),"not_run"),
            (("blind",0,"binding_sha256"),"0"*64),(("blind",0,"pcm_sha256"),"a"*64),
            (("voice","recorded_utc"),"2001-01-01T00:00:00Z"),(("context",0,"recorded_utc"),"2050-01-01T00:00:00Z"),
            (("readback","source_sha256"),"2"*64),(("binding","request","seed"),123),
            (("binding","request","text"),"短"),(("binding","request","role"),"other"),
            (("binding","request","language"),"en"),(("context",0,"checks","attitude","state"),"unsure")]:
            with self.subTest(path=path):
                e=deepcopy(self.ok);z=e
                for k in path[:-1]:z=z[k]
                z[path[-1]]=value;self.blocked(e)
        for name in ["context","voice","readback","blind","binding","human_rejected"]:
            e=deepcopy(self.ok);del e[name];self.blocked(e)

    def test_normal_breath(self):
        r=self.ok["context"][0]
        r["observations"]=[dict(start=.2,end=.3,kind="natural_breath",evidence="fixture")]
        self.assertEqual(self.evaluate(self.ok)["status"],"REVIEW_CANDIDATE")
        r["observations"][0]["kind"]="buzz";self.blocked(self.ok)
        r["observations"][0]["end"]=30;self.blocked(self.ok)

    def test_changed_audio(self):
        with self.p.open("ab") as f:f.write(b"junk")
        self.blocked(self.ok)

    def test_wrong_time(self):
        self.ok["context"][0]["presented_utc"]=self.ok["blind"][0]["presented_utc"]
        self.blocked(self.ok)

    def test_foreign_trigger(self):
        e=proof(self.bound,self.t,"mechanical")
        self.assertTrue(self.evaluate(e)["retryable"])
        for name in ("role","language","binding_sha256"):
            q=deepcopy(e);q["confirmation"][name]="wrong";self.blocked(q)
        e["context"][0]["fault"]["end"]=.11;self.blocked(e)
        e["context"][0]["fault"]["end"]=.2;e["context"][1]["audible"]["mechanical"]="unsure";self.blocked(e)
        e["context"][1]["audible"]["mechanical"]="fail";e["blind"][0]["human_rejected"]=True;self.blocked(e)

    def test_limits_and_regression(self):
        for i,scenario in enumerate(("repeat","always_bad","regression","resolved","disabled","veto","unknown","budget")):
            history=[]
            def render(ticket,out,ref):
                history.append(ticket["seed"])
                self.assertIsNone(ref)
                with wave.open(str(self.p))as r,wave.open(str(out),"wb")as w:
                    w.setparams(r.getparams())
                    x=bytearray(r.readframes(r.getnframes()))
                    if scenario!="repeat":x[0]^=ticket["attempt"]
                    w.writeframes(x)
                return g.binding(out,ticket)
            def review(out,b,t):
                n=b["request"]["attempt"]
                e=proof(b,t,"burst" if not n or scenario=="always_bad" else None)
                if scenario=="regression"and n:e["context"][0]["checks"]["naturalness"]["state"]="fail"
                if scenario=="veto":e["human_rejected"]=True
                if scenario=="unknown":e["voice"]["status"]="unknown"
                return e
            r=g.run_guarded(self.s,self.t,model="mock",seed=12,render=render,review=review,directory=self.d/str(i),
                            retries=0 if scenario=="disabled"else 3 if scenario=="budget"else 2)
            self.assertEqual(len(history),dict(repeat=2,always_bad=3,regression=2,resolved=2,disabled=1,veto=1,unknown=1,budget=0)[scenario],(scenario,r))
            self.assertEqual(history,[12,149,286][:len(history)])
            self.assertEqual(r["status"]=="REVIEW_CANDIDATE",scenario=="resolved",r)
            self.assertFalse(r["approved_for_release"])

    def test_language_specific(self):
        self.assertEqual(g.length_hint("other","ja",2,"テスト"),"NOT_APPLICABLE")
        self.assertEqual(g.length_hint("gpt-sovits-40ms","en",2,"test"),"NOT_APPLICABLE")
        self.assertEqual(g.length_hint("gpt-sovits-40ms","ja",2,"テスト"),"HOLD_short")
        for s,k in [("明日（あす）","reading_annotation"),("ふふっ、顔","laughter"),("ん、図書室","interjection"),
                     ("吸気","breath"),("言ったよ","possible_reading_or_omission")]:
            self.assertEqual(g.transcript_hint("言ってたよ",s),k)

    def test_inspect(self):
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(guard_cli.main(["inspect",str(self.p)]),3)
            self.assertEqual(guard_cli.main(["inspect",str(self.p)+"-missing"]),3)

    def test_guard_conflicts(self):
        for name in ('mode','seed','reference','voice_id','engine','request_id'):
            ticket=dict(self.ticket);del ticket[name]
            with self.assertRaises((KeyError,ValueError)):g.binding(self.p,ticket)
        for kind in ['mechanical','burst','voice']:
            for place,key,val in [('confirmation','domain','reference'),('confirmation','review_record_sha256',self.ok["blind"][0]["review_record_sha256"]),('voice','status','unknown'),('readback','status','uncertain')]:
                e=proof(self.bound,self.t,kind);e[place][key]=val;self.blocked(e)
            e=proof(self.bound,self.t,kind)
            e["blind"][0]["fault"]=dict(kind="reading",start=.4,end=.5)
            self.blocked(e)
        for k,v in [('domain','reference'),('status','hold'),('human_rejected',True)]:
            e=deepcopy(self.ok);e['context'][0][k]=v;self.blocked(e)

    def test_reading_requires_attested_omission(self):
        def sample(text):
            e=proof(self.bound,self.t,"reading")
            for r in e["blind"]+e["context"]:r["heard"]=text
            e["readback"].update(status="confirmed_mismatch",text=text)
            e["confirmation"]["omission"]=dict(start_char=2,end_char=3,missing="て",lexical=True)
            return e
        self.line="言ってたよ。"
        self.t=make_priority_target(role="role_a",language="ja",text=self.line,emotion="sad",intent="comfort",
             intensity=2,intensity_tolerance=1,reason="test",context=["friend",self.line])
        self.ticket=g.request(self.s,self.t,model="mock-v1",seed=8)
        self.bound=g.binding(self.p,self.ticket)
        e=sample('言ったよ。')
        self.assertTrue(self.evaluate(e)["retryable"])
        e["blind"][0]["audible"]["reading"]="unsure";self.blocked(e)
        for prefix in ("えっと、","エッ、","（息）","あっ……","（笑）","うっ、","え……","あの、","（ルビ）"):
            self.blocked(sample(prefix+self.line))
