"""Opt-in, exact-only reference coverage. No rendering or release approval.

The caller supplies the reviewed source inventory, never a held-out test set.
A reference review is not a review of speech generated with that reference.
"""
from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timezone
from hashlib import sha256

from . import core
from .evidence import chronology, receipt_id, window
from .guard import veto_reason
from .priority import priority_reference_preview, validate_priority_target


def _hold(reason, semantic=None):
    return dict(status="HOLD", reason=reason, semantic=semantic, counts={},
                held={reason: 1}, candidates=[], approved_for_release=False)


def _identity(row):
    return row["role"], row["language"]


def _flagged(record):
    return (record.get("status", "pass") not in ("pass", "confirmed", "audition", "pass_basic")
            or record.get("human_rejected", False) is not False
            or record.get("onset_human_rejected", False) is not False
            or bool(record.get("recheck26_flags")))


def _asset_reason(asset, row, stance, root):
    quality = asset["quality"]
    if (_flagged(asset) or _flagged(quality) or _flagged(quality.get("external_review", {}))
            or quality.get("issues") != [] or quality.get("state") != "pass_basic"):
        return "unresolved_technical_or_human_review"
    # The digest is supplied by the context listener, not inferred from today's dictionary.
    text = asset["transcript"]
    digest = sha256(text.encode("utf-8")).hexdigest()
    if (stance.get("reference_text_sha256") != digest
            or row.get("reference_text_sha256", digest) != digest
            or any(r.get("reference_text", text) != text for r in (row, stance))):
        return "missing_or_changed_reference_transcript"
    path = core.safe_path(root, asset["path"])
    veto = veto_reason(path)
    if veto is not None:
        if veto in {"unavailable", "unsupported_pcm", "truncated_pcm", "unreadable_pcm"}:
            return "source_veto_check_unavailable"
        return "protected_source_veto"
    fresh = core.scan_pcm(path)
    if (fresh.get("state") != "pass_basic" or fresh.get("issues") != []
            or fresh.get("pcm_sha256") != row["pcm_sha256"]):
        return "source_rescan_failed"
    return None


def _extra_reason(row, contextual, target, assets, reused, root):
    """Extra exclusions for the strict lane, before the router applies its display cap."""
    if row.get("label") != target["emotion"]:
        return "exact_emotion_required"
    if _flagged(row):
        return "unresolved_source_flags"
    if row.get("target_hidden") is not True or row.get("transcript_hidden") is not True:
        return "missing_blind_confirmation"
    if row.get("heard_intent") != target["intent"]:
        return "missing_or_incompatible_heard_intent"
    if len(contextual) != 1:
        return "missing_or_conflicting_contextual_review"
    stance = contextual[0]
    if _flagged(stance) or any(_flagged(c) for c in stance.get("checks", {}).values()
                               if isinstance(c, dict)):
        return "unresolved_context_flags"
    if chronology([row], [stance]) != "ordered":
        return "missing_or_invalid_timeline"
    if window(stance)[1] > datetime.now(timezone.utc):
        return "future_review_time"
    if (stance.get("target_hidden", False) is not False
            or stance.get("transcript_hidden", False) is not False
            or any(r.get("whole_utterance", True) is not True for r in (row, stance))):
        return "context_not_shown"
    for r in (row, stance):
        if any(r.get(k, target[k]) != target[k] for k in ("text", "context", "context_sha256",
                                                          "intent", "emotion", "intensity_tolerance")):
            return "context_mismatch"
        if any(r.get("target_" + k, target[k]) != target[k] for k in
               ("role", "language", "text", "context_sha256", "intent", "emotion", "intensity")):
            return "target_mismatch"
        if r.get("heard_intent", target["intent"]) != target["intent"]:
            return "incompatible_heard_intent"
    if "heard_intensity" in row and (type(row["heard_intensity"]) not in (int, float)
                                     or row["heard_intensity"] != row.get("intensity")):
        return "contradictory_heard_intensity"
    if row["pcm_sha256"] in reused:
        return "receipt_reused_across_pcm"
    # A veto applies to every alias of the PCM, before ranking or truncation.
    for asset in assets:
        try:
            reason = _asset_reason(asset, row, stance, root)
            if reason:
                return reason
        except (OSError, ValueError, RuntimeError):
            return "source_verification_unavailable"
    return None


def _provenance(row):
    return {k: row[k] for k in ("method", "reviewer", "review_record_sha256",
                                 "review_record_id", "presented_utc", "recorded_utc")}


def coverage(dictionary, *, root, target, direct_reviews, stance_reviews, **kwargs):
    """Report one make_priority_target cell. Optional arguments are delivery and top.

    Blind receipts require target_hidden=True, transcript_hidden=True and heard_intent.
    Context receipts require reference_text_sha256 over verbatim UTF-8 source text.
    held counts assets. priority_review_exclusions counts review groups.
    strict_exclusions explains extra restrictions by direct receipt. These overlap.
    Missing evidence stays unknown. Receipt authorship must be checked by the caller.
    """
    try:
        target = validate_priority_target(target, target["role"], target["language"], target["text"])
    except (KeyError, TypeError, ValueError, OverflowError):
        return _hold("invalid_or_changed_target")
    if (target["text"] not in target["context"]
            or not any(s.strip() != target["text"].strip() for s in target["context"])):
        return _hold("whole_line_and_context_required", target)
    if target["intensity"] is None:
        return _hold("explicit_intensity_and_tolerance_required", target)
    if target["allow_calm_fallback"]:
        return _hold("exact_target_required", target)
    if set(kwargs) - {"delivery", "top"}:
        return _hold("unsupported_option", target)
    if not isinstance(direct_reviews, list) or not isinstance(stance_reviews, list):
        return _hold("review_lists_required", target)
    try:
        identity = _identity(target)
        by_pcm = defaultdict(list)
        for asset in dictionary["index"]["assets"]:
            if _identity(asset) == identity:
                by_pcm[asset["quality"].get("pcm_sha256")].append(asset)
        if not by_pcm:
            return _hold("no_same_role_language_assets", target)

        owners = defaultdict(set)
        for row in [*direct_reviews, *stance_reviews]:
            if row.get("review_record_id") and row.get("review_record_sha256"):
                owners[receipt_id(row)].add(row["pcm_sha256"])
        reused = {h for group in owners.values() if len(group) > 1 for h in group}
        stages = defaultdict(list)
        for row in stance_reviews:
            if _identity(row) == identity:
                stages[row["pcm_sha256"]].append(row)

        # Preserve all rows, including foreign identities and dissenting duplicates.
        # Exclude by copying a review to HOLD, never by dropping adverse evidence.
        blocked = Counter()
        reviewed = []
        direct = {}
        for row in direct_reviews:
            if _identity(row) == identity:
                h = row["pcm_sha256"]
                direct[h] = row
                reason = _extra_reason(row, stages.get(h, []), target, by_pcm.get(h, []), reused, root)
                if reason:
                    blocked[reason] += 1
                    row = dict(row, review_state="hold")
            reviewed.append(row)

        preview = priority_reference_preview(
            dictionary, *identity, target["text"], root=root, target=target,
            direct_reviews=reviewed, stance_reviews=stance_reviews, **kwargs)
        candidates = []
        for candidate in preview["candidates"]:
            h = candidate["pcm_sha256"]
            blind, contextual = direct[h], stages[h][0]
            if candidate["review_timeline"] != "ordered" or candidate["emotion_tier"] != 0:
                return _hold("unexpected_preview_only_candidate", target)
            listening = dict(
                blind=dict(_provenance(blind), label=blind["label"], intensity=blind["intensity"],
                           intensity_scale=blind["intensity_scale"], evidence=blind["reason"],
                           target_hidden=blind["target_hidden"], transcript_hidden=blind["transcript_hidden"],
                           heard_intent=blind["heard_intent"]),
                contextual=dict(_provenance(contextual), context_sha256=contextual["context_sha256"],
                                reference_text_sha256=contextual["reference_text_sha256"],
                                evidence=contextual["evidence"], checks=contextual["checks"]))
            candidates.append(dict(candidate, source_sha256=blind["source_sha256"], listening=listening))

        counts = dict(same_role_language_assets=sum(map(len, by_pcm.values())),
                      distinct_pcm=len(set(by_pcm) - {None}),
                      direct_pcm=len(by_pcm.keys() & direct.keys()),
                      contextual_pcm=len(by_pcm.keys() & stages.keys()),
                      eligible=preview["eligible_before_display_limit"], returned=len(candidates))
        report = dict(status="CANDIDATE" if candidates else "HOLD",
                      reason="exact_source_only" if candidates else "no_verified_exact_reference",
                      semantic=target, counts=counts, held=preview["held"],
                      priority_review_exclusions=preview["priority_review_exclusions"],
                      strict_exclusions=dict(blocked), candidates=candidates,
                      delivery_constraints=preview["delivery_constraints"],
                      approved_for_release=False)
        return json.loads(json.dumps(report, ensure_ascii=False, allow_nan=False))
    except (KeyError, TypeError, ValueError, AttributeError, OverflowError, OSError, RuntimeError):
        return _hold("invalid_inventory_or_evidence", target)
