"""Fail closed on contradictory caller receipts. This is not reviewer authentication."""
from __future__ import annotations

import unicodedata
from datetime import datetime, timedelta
from copy import deepcopy
import math

QUALITY_AXES = ("reading", "articulation", "rhythm", "performance", "artifact")
OUTPUT_DOMAINS = ("output", "generated", "generated_output")
AXES = QUALITY_AXES + ("attitude", "prosody", "continuity", "naturalness")


def map_legacy_observation(row):
    """Explicitly preserve a legacy 'artifact=no' as an observation, never an approval.

    Unknown or adverse observations remain unresolved. Do not infer machine verdicts
    from comments or fill missing axes, dates, reviewer identity or blind status.
    """
    mapped=deepcopy(row)
    if mapped.get("artifact")=="no":
        if "legacy_observation" in mapped:
            raise ValueError("legacy observation already present")
        mapped["legacy_observation"]={"artifact":mapped.pop("artifact")}
    return mapped


def _utc(value):
    if not isinstance(value,str):
        raise ValueError("timestamp required")
    dt=datetime.fromisoformat(value[:-1]+"+00:00" if value.endswith("Z") else value)
    if dt.utcoffset()!=timedelta(0):
        raise ValueError("explicit UTC required")
    return dt


def window(row):
    """None for legacy undated rows, False for malformed or reversed times."""
    if "presented_utc" not in row and "recorded_utc" not in row:
        return None
    try:
        start,end=_utc(row.get("presented_utc")),_utc(row.get("recorded_utc"))
    except (TypeError,ValueError,OverflowError):
        return False
    return (start,end) if start<end else False


def chronology(blind, contextual):
    if any(not isinstance(r,dict) for r in [*blind,*contextual]):
        return "invalid"
    before,after=[window(r) for r in blind],[window(r) for r in contextual]
    all_times=before+after
    if not before or not after or any(t is False for t in all_times):
        return "invalid"
    if all(t is None for t in all_times):
        return "not_supplied"
    if not all(all_times) or max(t[1] for t in before)>min(t[0] for t in after):
        return "invalid"
    return "ordered"


def span_ok(start,end,duration=None):
    return (all(type(x) in (int,float) and math.isfinite(x) for x in (start,end))
            and 0<=start<end and (duration is None or end<=duration))


def vetoed(row):
    # A malformed explicit veto must not be treated as an affirmative clearance.
    return row.get("human_rejected", False) is not False


def _positive(value):
    if isinstance(value, dict):
        return (value.get("state") == "pass" and not unresolved(value)
                and not adverse_findings(value))
    return value == "pass"


def checks_conflict(row, *, omit=()):
    """Examine optional checks too, even when the top-level disposition is pass."""
    checks = row.get("checks", {})
    return (not isinstance(checks, dict)
            or any(not _positive(v) for k, v in checks.items() if k not in omit)
            or any(not _positive(row[k]) for k in AXES if k in row))


def unresolved(row, *, states=("confirmed", "pass"), omit=(), decision="pass"):
    return (vetoed(row) or window(row) is False or row.get("review_state", "confirmed") not in states
            or row.get("state","pass")!="pass"
            or ("label" in row and "heard_label" in row and row["label"]!=row["heard_label"])
            or row.get("decision", decision) != decision
            or row.get("certainty", "confirmed") != "confirmed"
            or row.get("uncertainty", "") not in ("", None, "无明显疑点")
            or checks_conflict(row, omit=omit))


def adverse_findings(row, duration=None):
    # An unknown or malformed finding needs adjudication, not an automatic retry.
    findings = row.get("findings", [])
    return not isinstance(findings, list) or any(
        not isinstance(f, dict) or f.get("kind") != "normal_pause" or unresolved(f)
        or "findings" in f or "checks" in f
        or not span_ok(f.get("start"),f.get("end"),duration)
        for f in findings
    )


def index_conflict(quality):
    # Optional external evidence remains optional. Contradictory evidence blocks.
    if "external_review" not in quality:
        return False
    row = quality["external_review"]
    return (not isinstance(row, dict) or row.get("decision") != "pass"
            or unresolved(row) or adverse_findings(row,quality.get("seconds")))


def receipt_id(row):
    return row["review_record_sha256"], row["review_record_id"].strip()


def reviewer_id(row):
    return unicodedata.normalize("NFKC", row["reviewer"]).strip().casefold()


def quality_conflict(row, *, strict, expected_emotion=None, duration=None):
    if (unresolved(row) or adverse_findings(row,duration)
            or row.get("domain", "output") not in OUTPUT_DOMAINS
            or (expected_emotion is not None and any(row.get(k, expected_emotion) != expected_emotion
                for k in ("heard_label", "label")))):
        return True
    checks = row.get("checks", {})
    if not strict:
        return False
    return (row.get("method") not in ("human_audio", "native_audio_blind")
            or not isinstance(row.get("reason"), str) or not row["reason"].strip()
            or not isinstance(row.get("reviewer"), str) or not row["reviewer"].strip()
            or any(checks.get(axis) != "pass" for axis in QUALITY_AXES))
