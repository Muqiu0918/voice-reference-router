"""Synthetic structural-ranking and safety controls; no claims on auditory quality."""
from __future__ import annotations
from array import array
from copy import deepcopy
import json
import math
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch
import wave

from voice_reference_router import core
from voice_reference_router.cli import main
from voice_reference_router.utterance_shape import shape, preview_select


WARM = "あ、うん。無理しないで、今日は一緒に歩いてみる？"
FAST = "今日は一緒に歩いてみる、うん、あ、無理しないで。"
FIRM = "あ、今すぐそこを離れて。落ち着いて、あとで話そう。"
FEW = "停止して！"
SAD = "あ、ごめん。今日は、もう帰るね。"

def wav(path,hz,parts):
    """Portable non-speech sine/pause fixtures: real scan_pcm, fake dialogue labels."""
    sr=8000
    a=array("h")
    for sec, voiced in parts:
        for i in range(round(sr*sec)):
            value=round((3500 if voiced else 5)*math.sin(2*math.pi*hz*i/sr))
            a.append(value)
    if sys.byteorder!="little":a.byteswap()
    with wave.open(str(path),"wb") as f:
        f.setparams((1,2,sr,len(a),"NONE",""))
        f.writeframes(a.tobytes())

CADENCE=[(.35,True),(.19,False),(.25,True),(.2,False),(1.18,True),(.2,False),(2.02,True)]
QUICK=[(.9,True)]

class ShapeTest(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root=Path(self.tmp.name)
        self.index=self.root/"index.json"
        self.review_stub="synthetic fixture, no real attestation"

    def fixture(self,rows):
        # rows: (role, language, name, coarse, transcript, cadence)
        roles={}
        for i,(role,lang,name,label,text,pace) in enumerate(rows):
            folder=self.root/role
            folder.mkdir(exist_ok=True)
            wav(folder/name,210+31*i,pace)
            group=roles.setdefault(role,dict(id=role,directory=role,language=lang,samples={}))
            group["samples"][name]=dict(text=text,tone=label)
        idx=core.build_index(self.root,list(roles.values()))
        reviews=[dict(role=r["role"],language=r["language"],pcm_sha256=r["quality"]["pcm_sha256"],
                      decision="pass",reviewer=self.review_stub) for r in idx["assets"]]
        return core.review_index(idx,reviews)

    def policy(self,idx,*,specs,target,near=(),neutral=False):
        found=[]
        for name,label,family,coarse,intensity,valence,stable in specs:
            e=next(x for x in idx["assets"] if x["path"]==name)
            found.append(dict(pcm_sha256=e["quality"]["pcm_sha256"],label=label,family=family,
                        coarse=coarse,intensity=intensity,valence=valence,stability=stable,
                        reviewer=self.review_stub,evidence="known synthetic assignment"))
        p=dict(schema="utterance-attitude-fallback-v1",role="speaker",language="ja",target=target,
               policy_provenance=self.review_stub,compatibility=list(near),receipts=found)
        if neutral:p["vetted_neutral"]=dict(distance=8,evidence="declared synthetic neutral fallback")
        return p

    def write(self,p,v):p.write_text(json.dumps(v,ensure_ascii=False), encoding="utf-8")

    def cli_select(self,idx,text,tone=None,extra=(),expect=0):
        out=self.root/"out.json"
        self.write(self.index,idx)
        cmd=["select","--root",str(self.root),"--index",str(self.index),"--role","speaker","--language","ja",
                 "--text",text,"--out",str(out),*extra]
        if tone:cmd+=["--tone",tone]
        # Real CLI logic must be fully offline, even if it accidentally tries a review.
        with patch("socket.socket.connect",side_effect=AssertionError("not allowed")), \
             patch("socket.getaddrinfo",side_effect=AssertionError("not allowed")), \
             patch("urllib.request.urlopen",side_effect=AssertionError("not allowed")):
            self.assertEqual(main(cmd),expect)
        return json.loads(out.read_text(encoding="utf-8")) if expect!=2 else None

    def test_exact_same_tone_structure_over_legacy_tie(self):
        idx=self.fixture([("speaker","ja","a-fast.wav","warm",FAST,QUICK),
                          ("speaker","ja","b-shaped.wav","warm",WARM,CADENCE),
                          ("other","ja","perfect.wav","warm",WARM,CADENCE)])
        old=self.cli_select(idx,WARM,"warm")
        new=self.cli_select(idx,WARM,"warm",("--utterance-shape","--preview-tempo","4","8"))
        self.assertEqual(old["candidates"][0]["path"],"speaker/a-fast.wav")
        self.assertEqual(old["candidates"][0]["score"],old["candidates"][1]["score"])
        self.assertEqual(new["suggested_structure_path"],"speaker/b-shaped.wav")
        self.assertGreater(new["structural_candidates"][0]["structure_score"],
                           new["structural_candidates"][1]["structure_score"])
        self.assertTrue(new["structural_candidates"][1]["filler_location_mismatch"])
        self.assertEqual(new["structural_candidates"][0]["target_filler_audio_timing"],"unknown_text_only")
        self.assertEqual(new["target_pitch"],"not_inferred_from_text")
        self.assertEqual(new["original_target_text"],WARM)
        self.assertFalse(new["approved_for_synthesis"])
        self.assertNotIn("other/",str(new))

    def test_equal_length_swapped_reassurance_invitation_are_not_same_key(self):
        target="大丈夫だよね。今一緒に行こ。あとで話そう。"
        swapped="今一緒に行こ。大丈夫だよね。あとで話そう。"
        self.assertEqual(shape(core,target,"ja")["lexical_cues"],shape(core,swapped,"ja")["lexical_cues"])
        self.assertEqual(shape(core,target,"ja")["units"],shape(core,swapped,"ja")["units"])
        idx=self.fixture([("speaker","ja","a-reversed.wav","warm",swapped,CADENCE),
                          ("speaker","ja","z-same-order.wav","warm",target,CADENCE)])
        old=self.cli_select(idx,target,"warm")
        new=self.cli_select(idx,target,"warm",("--utterance-shape",))
        self.assertEqual(old["candidates"][0]["path"],"speaker/a-reversed.wav")
        self.assertEqual(new["suggested_structure_path"],"speaker/z-same-order.wav")
        self.assertEqual(new["structural_candidates"][0]["explain"]["ordered_speech_act_wording"],1.)
        self.assertEqual(new["original_target_text"],target)
        self.assertEqual(shape(core,"また明日。","ja")["speech_act_evidence"],"unknown_no_covered_pattern")

    def test_repeat_cue_and_opening_are_distinct_without_audio_timestamps(self):
        a=shape(core,"あ、うん、ほらね。うん、待って。","ja")
        b=shape(core,"うん、ほらね。あ、待って。うん。","ja")
        c=shape(core,"うん、ほらね。待って。","ja")
        self.assertEqual(a["fillers"][0],("あ",0.))
        self.assertEqual([x[0] for x in a["fillers"]].count("うん"),2)
        self.assertGreater(next(y for k,y in b["fillers"] if k=="あ"),0)
        self.assertNotIn("あ",[x[0] for x in c["fillers"]])
        self.assertNotEqual(a["fillers"],b["fillers"])

    def test_partial_measurements_hold_legacy_unchanged(self):
        idx=self.fixture([("speaker","ja","a.wav","warm",WARM,CADENCE)])
        del idx["assets"][0]["quality"]["active_seconds"]
        self.assertEqual(self.cli_select(idx,WARM,"warm")["status"],"selected")
        new=self.cli_select(idx,WARM,"warm",("--utterance-shape",),3)
        self.assertEqual(new["shape_status"],"abstain_no_measured_nonfallback_reference")
        self.assertEqual(new["skipped"]["speaker/a.wav"],"absent_or_invalid_measured_active_time")
        self.assertEqual(self.cli_select(dict(schema_version=1,assets=[]),WARM,"warm",("--utterance-shape",),3)["shape_status"],
                         "abstain_no_safe_reference")

    def test_unknown_tone_holds_before_structure(self):
        idx=self.fixture([("speaker","ja","n.wav","neutral","さようなら。",CADENCE)])
        obj=self.cli_select(idx,"また明日。",extra=("--utterance-shape",),expect=3)
        self.assertEqual(obj["shape_status"],"abstain_unknown_or_conflicting_coarse_attitude")

    def test_policy_stability_and_tier(self):
        idx=self.fixture([("speaker","ja","unsteady.wav","firm",FIRM,CADENCE),
                          ("speaker","ja","wrong-structure.wav","firm",FEW,QUICK),
                          ("speaker","ja","compatible.wav","firm",FIRM,CADENCE),
                          ("speaker","ja","neutral.wav","neutral",FIRM,CADENCE)])
        g=dict(label="angry_high",family="anger",coarse="firm",intensity=3,valence="negative")
        near=[dict(label="angry_lower",family="anger",coarse="firm",valence="negative",distance=2,
                   evidence="synthetic reviewed compatibility")]
        specs=[("speaker/unsteady.wav","angry_high","anger","firm",3,"negative","unstable"),
               ("speaker/wrong-structure.wav","angry_high","anger","firm",3,"negative","reviewed_stable"),
               ("speaker/compatible.wav","angry_lower","anger","firm",2,"negative","reviewed_stable"),
               ("speaker/neutral.wav","neutral","neutral","neutral",0,"neutral","reviewed_stable")]
        p=self.policy(idx,specs=specs,target=g,near=near,neutral=True)
        f=self.root/"role-card.json";self.write(f,p)
        r=self.cli_select(idx,FIRM,extra=("--attitude-policy",str(f),"--preview-tempo","4","8"))
        self.assertEqual(r["path_for_optional_local_audition"],"speaker/compatible.wav")
        self.assertEqual(r["original_target_text"],FIRM)
        c=r["candidates"][0]
        self.assertEqual((c["attitude_distance"],c["reason"],c["degraded"]),(2,"declared_compatible_lower_intensity",True))
        self.assertNotEqual(c["attitude_distance"],c["prosody_structure_distance"])
        self.assertEqual({b["reason"] for b in r["blocked"]},
                         {"no_matching_stable_audition_receipt","structural_distance_above_guardrail"})
        self.assertFalse(r["approved_for_synthesis"])
        # Making an exact reviewed candidate safe now wins despite the neighbor.
        p["receipts"][0]["stability"]="reviewed_stable";self.write(f,p)
        r=self.cli_select(idx,FIRM,extra=("--attitude-policy",str(f),"--preview-tempo","4","8"))
        self.assertEqual(r["candidates"][0]["reason"],"exact_reviewed_attitude")
        self.assertEqual(r["path_for_optional_local_audition"],"speaker/unsteady.wav")

    def test_opposite_valence_never_even_with_perfect_cadence_and_same_coarse_label(self):
        idx=self.fixture([("speaker","ja","happy.wav","hesitant",SAD,CADENCE),
                          ("speaker","ja","own-neutral.wav","neutral",SAD,CADENCE),
                          ("other","ja","exact.wav","hesitant",SAD,CADENCE),
                          ("foreign","en","exact.wav","hesitant",SAD,CADENCE)])
        g=dict(label="sad",family="sadness",coarse="hesitant",intensity=2,valence="negative")
        specs=[("speaker/happy.wav","sad","sadness","hesitant",2,"positive","reviewed_stable"),
               ("speaker/own-neutral.wav","neutral","neutral","neutral",0,"neutral","reviewed_stable"),
               ("other/exact.wav","sad","sadness","hesitant",2,"negative","reviewed_stable"),
               ("foreign/exact.wav","sad","sadness","hesitant",2,"negative","reviewed_stable")]
        f=self.root/"sad-card.json"
        p=self.policy(idx,specs=specs,target=g,neutral=True)
        self.write(f,p)
        r=self.cli_select(idx,SAD,extra=("--attitude-policy",str(f)))
        self.assertEqual(r["path_for_optional_local_audition"],"speaker/own-neutral.wav")
        self.assertTrue(r["degraded"])
        self.assertEqual(r["candidates"][0]["attitude_distance"],8.)
        self.assertEqual(r["original_target_text"],SAD)
        self.assertNotIn("other/",str(r))
        self.assertNotIn("foreign/",str(r))
        self.assertEqual(r["blocked"][0]["path"],"speaker/happy.wav")
        p["receipts"][1]["stability"]="not_reviewed";self.write(f,p)
        r=self.cli_select(idx,SAD,extra=("--attitude-policy",str(f)),expect=3)
        self.assertIsNone(r["path_for_optional_local_audition"])
        self.assertEqual(r["ranking_status"],"hold_no_safe_distinct_candidate")

    def test_cross_role_duplicate_and_wav_content_drift_hold(self):
        idx=self.fixture([("speaker","ja","a.wav","warm",WARM,CADENCE)])
        other=deepcopy(idx["assets"][0]);other["role"]="other"
        dup={**idx,"assets":idx["assets"]+[other]}
        a=self.cli_select(dup,WARM,"warm",("--utterance-shape",),3)
        self.assertEqual(a["prior_filters"]["reference_owner_conflict"],1)
        wav(self.root/"speaker/a.wav",512,CADENCE)
        b=self.cli_select(idx,WARM,"warm",("--utterance-shape",),3)
        self.assertEqual(b["prior_filters"]["sample_changed"],1)

    def test_batch_opt_in_and_bad_input_isolation(self):
        idx=self.fixture([("speaker","ja","a.wav","warm",WARM,CADENCE)])
        req=self.root/"req.json"; out=self.root/"results.json";self.write(self.index,idx)
        base=dict(role="speaker",language="ja",text=WARM,tone="warm")
        rows=[{**base,"id":"good","preview_tempo":[4,8]},{**base,"id":"bad","preview_tempo":[7,1]},
              {**base,"id":"missing","role":"unregistered"}]
        self.write(req,rows)
        args=["batch-select","--root",str(self.root),"--index",str(self.index),"--out",str(out),"--requests",str(req)]
        self.assertEqual(main(args),0)
        baseline=json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(baseline[0]["status"],"selected")
        self.assertNotIn("original_target_text",baseline[0])
        self.assertEqual(main(args+["--utterance-shape"]),0)
        new=json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual([x["status"] for x in new],["preview_only","invalid_request","hold"])
        self.assertEqual(new[0]["original_target_text"],WARM)

    def test_long_ja_fillers_never_become_plain_a(self):
        for token in ("あー","あぁ","あ〜","あ～"):
            t=token+"、そうだったの。"
            ss=shape(core,t,"ja")["fillers"]
            self.assertEqual(len(ss),1)
            self.assertEqual(ss[0][1],0.)
            self.assertNotEqual(ss[0][0],"あ")
        self.assertFalse(shape(core,"あかるいよ。","ja")["fillers"])

    def test_invalid_measurements_are_excluded_from_strict_audition(self):
        idx=self.fixture([("speaker","ja","neutral.wav","neutral",SAD,CADENCE)])
        g=dict(label="sad",family="sadness",coarse="hesitant",intensity=2,valence="negative")
        p=self.policy(idx,specs=[("speaker/neutral.wav","neutral","neutral","neutral",0,"neutral","reviewed_stable")],
                      target=g,neutral=True)
        f=self.root/"policy.json"; self.write(f,p)
        bad=deepcopy(idx); q=bad["assets"][0]["quality"]
        q.update(pauses=[dict(start=.4,end=1.,position="medial"),dict(start=.9,end=1.5,position="medial")])
        r=self.cli_select(bad,SAD,extra=("--attitude-policy",str(f)),expect=3)
        self.assertEqual(r["blocked"][0]["reason"],"overlapping_or_unsorted_pause_table")
        q["pauses"]=[dict(start=.4,end=1.5,position="medial")]
        r=self.cli_select(bad,SAD,extra=("--attitude-policy",str(f)),expect=3)
        self.assertEqual(r["blocked"][0]["reason"],"active_time_plus_pauses_exceeds_clip_duration")

    def test_batch_malformed_text_or_context_does_not_abort_later_requests(self):
        idx=self.fixture([("speaker","ja","a.wav","warm",WARM,CADENCE)])
        req=self.root/"req.json";out=self.root/"batch-typo.json";self.write(self.index,idx)
        base=dict(role="speaker",language="ja",text=WARM,tone="warm")
        cases=[{**base,"text":[]},{**base,"text":{}},{**base,"context":["not an input string"]},
               {**base,"tone":[]},None,base]
        self.write(req,cases)
        cmd=["batch-select","--root",str(self.root),"--index",str(self.index),"--out",str(out),"--requests",str(req)]
        for flags,success in (([],"selected"),(["--utterance-shape"],"preview_only")):
            self.assertEqual(main(cmd+flags),0)
            values=json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual([x["status"] for x in values],["invalid_request"]*5+[success])

    def test_neutral_requires_external_review_even_with_receipt_json(self):
        idx=self.fixture([("speaker","ja","neutral.wav","neutral",SAD,CADENCE)])
        del idx["assets"][0]["quality"]["external_review"]
        g=dict(label="sad",family="sadness",coarse="hesitant",intensity=2,valence="negative")
        p=self.policy(idx,specs=[("speaker/neutral.wav","neutral","neutral","neutral",0,"neutral","reviewed_stable")],
                      target=g,neutral=True)
        r=preview_select(idx,"speaker","ja",SAD,root=self.root,attitude_policy=p)
        self.assertEqual(r["status"],"hold")
        self.assertEqual(r["candidates"],[])

    def test_approved_exact_not_starved_by_20_higher_prior_unapproved_rows(self):
        rows=[("speaker","ja",f"a-{i:02d}.wav","firm",FIRM,QUICK) for i in range(24)]
        rows += [("speaker","ja","z-approved.wav","firm",FIRM,CADENCE),
                 ("speaker","ja","neutral.wav","neutral",FIRM,CADENCE)]
        idx=self.fixture(rows)
        old=core.choose(idx,"speaker","ja",FIRM,"firm",root=self.root,top=20)
        self.assertFalse(any(x["path"]=="speaker/z-approved.wav" for x in old["candidates"]))
        g=dict(label="angry_high",family="anger",coarse="firm",intensity=3,valence="negative")
        p=self.policy(idx,specs=[("speaker/z-approved.wav","angry_high","anger","firm",3,"negative","reviewed_stable"),
                                  ("speaker/neutral.wav","neutral","neutral","neutral",0,"neutral","reviewed_stable")],
                      target=g,neutral=True)
        f=self.root/"crowd-card.json";self.write(f,p)
        out=self.cli_select(idx,FIRM,extra=("--attitude-policy",str(f)))
        self.assertEqual(out["path_for_optional_local_audition"],"speaker/z-approved.wav")
        self.assertEqual(out["candidates"][0]["tier"],0)
        self.assertEqual(sum(x["reason"]=="no_matching_stable_audition_receipt" for x in out["blocked"]),24)

    def test_positive_or_negative_neutral_receipt_never_qualifies(self):
        idx=self.fixture([("speaker","ja","neg-neutral.wav","neutral",SAD,CADENCE),
                          ("speaker","ja","pos-neutral.wav","neutral",SAD,CADENCE)])
        g=dict(label="sad",family="sadness",coarse="hesitant",intensity=2,valence="negative")
        p=self.policy(idx,specs=[("speaker/neg-neutral.wav","neutral","neutral","neutral",0,"negative","reviewed_stable"),
                                  ("speaker/pos-neutral.wav","neutral","neutral","neutral",0,"positive","reviewed_stable")],
                      target=g,neutral=True)
        f=self.root/"false-neutral-card.json";self.write(f,p)
        out=self.cli_select(idx,SAD,extra=("--attitude-policy",str(f)),expect=3)
        self.assertEqual(out["ranking_status"],"hold_no_safe_distinct_candidate")
        self.assertEqual(len(out["blocked"]),2)
        self.assertEqual({x["reason"] for x in out["blocked"]},{"neutral_receipt_has_incompatible_valence"})

if __name__=="__main__":unittest.main()
