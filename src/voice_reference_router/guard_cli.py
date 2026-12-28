"""Read only. No rendering, playback, network or mutation of the production router."""
import argparse
import json
import sys
from pathlib import Path

from .coverage import coverage
from .guard import binding, evaluate, length_hint, transcript_hint, veto_reason, _hold
from .core import scan_pcm


def _unique(pairs):
    row={}
    for k,v in pairs:
        if k in row:
            raise ValueError("duplicate_field")
        row[k]=v
    return row


def _bad_number(_):
    raise ValueError("invalid_number")


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"),object_pairs_hook=_unique,parse_constant=_bad_number)


def probe(wav, *, engine=None, language=None, semantic_steps=None, expected_kana=None, text=None, heard=None):
    """A receipt-free existing WAV is always held, even if measurements look good."""
    why=veto_reason(wav)
    out=_hold(why or "complete_receipts_required")
    if not why:
        q=scan_pcm(wav)
        out.update(technical=q["state"], seconds=q["seconds"],pcm_sha256=q["pcm_sha256"],
                   semantic_hint=length_hint(engine,language,semantic_steps,expected_kana),
                   transcript_hint=transcript_hint(text,heard))
    return out


def main(argv=None):
    parser=argparse.ArgumentParser(prog="voice-guard")
    cmds=parser.add_subparsers(dest="cmd",required=True)
    p=cmds.add_parser("inspect");p.add_argument("wav")
    p.add_argument("--observations",help="optional UTF-8 JSON of auxiliary observations")
    p=cmds.add_parser("verify");p.add_argument("wav");p.add_argument("request",help="trusted archived ticket and target")
    p.add_argument("envelope",help="observations, independently collected")
    p=cmds.add_parser("coverage");p.add_argument("policy");p.add_argument("--root",required=True)
    a=parser.parse_args(argv)
    try:
        if a.cmd=="inspect":
            report=probe(a.wav,**(load(a.observations) if a.observations else {}))
        elif a.cmd=="coverage":
            report=coverage(root=Path(a.root),**load(a.policy))
        else:
            r=load(a.request)
            report=evaluate(a.wav,ticket=r["ticket"],target=r["target"],envelope=load(a.envelope))
        print(json.dumps(report,ensure_ascii=False,allow_nan=False))
        return 0 if report["status"] in ("REVIEW_CANDIDATE","CANDIDATE") else 3
    except Exception:
        print(json.dumps(_hold("invalid_input_or_missing_file")))
        return 3


if __name__=="__main__":
    sys.exit(main())
