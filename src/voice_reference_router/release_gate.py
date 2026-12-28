"""Offline release audit for a rendered spoken line and its exported media excerpt.

Review receipts remain assertions made by trusted callers. This module binds
them to input bytes and rejects missing evidence; it does not listen, trust
an ASR result for performance, or infer that a receipt is authentic.
"""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path
import subprocess
import tempfile

from .core import scan_pcm
from .guard import veto_reason
from .release_packet import unpack, check_packet
from .evidence import unresolved, adverse_findings

AXES = ("reading", "articulation", "rhythm", "performance", "artifact")
STATES = {"pass", "fail", "uncertain", "not_run"}


def file_digest(path):
    h = sha256()
    with Path(path).open("rb") as f:
        for batch in iter(lambda: f.read(2**20), b""):
            h.update(batch)
    return h.hexdigest()


def _matches_decoded_export(media, exported, decode):
    try:
        start, end, track = decode["start_ms"], decode["end_ms"], decode["audio_track"]
        if not all(type(v) is int for v in (start, end, track)) or not (
                0 <= start < end <= 86_400_000 and end - start <= 90_000 and 0 <= track <= 31):
            return False
        def sec(ms):
            return f"{ms // 1000}.{ms % 1000:03d}"
        with tempfile.TemporaryDirectory(prefix="voice-release-decode-") as tmp:
            p = Path(tmp) / "exact.wav"
            subprocess.run([
                "ffmpeg", "-nostdin", "-v", "error", "-protocol_whitelist", "file,pipe",
                "-i", str(Path(media).resolve(strict=True)), "-map", f"0:a:{track}",
                "-af", f"atrim=start={sec(start)}:end={sec(end)},asetpts=PTS-STARTPTS",
                "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(p)],
                timeout=120, check=True, capture_output=True)
            h = scan_pcm(p).get("pcm_sha256")
            return bool(h and h == exported.get("pcm_sha256"))
    except (KeyError, OSError, TypeError, ValueError, subprocess.SubprocessError):
        return False


def gate_release(source, media, export, review, *, verify_decode=True):
    """No network and no media changes. Required when releasing a finished clip."""
    if not isinstance(review, dict):
        raise ValueError("expected review object")
    packet = review
    review, slot, audits = unpack(packet)
    identities = {"source_wav_sha256": file_digest(source),
                  "final_media_sha256": file_digest(media),
                  "export_wav_sha256": file_digest(export)}
    metrics = {"source": scan_pcm(source), "export": scan_pcm(export)}
    holds, failures = [], []
    if unresolved(review) or adverse_findings(review):
        holds.append("unresolved_or_rejected_review")
    expected = review.get("binding")
    if not isinstance(expected, dict) or any(expected.get(k) != v for k, v in identities.items()):
        return {"result": "HOLD", "reasons": ["asset_identity_mismatch"], "checks": {}, "binding": identities}
    if verify_decode and not _matches_decoded_export(media, metrics["export"], expected.get("decode")):
        return {"result": "HOLD", "reasons": ["export_decode_unverified"], "checks": {}, "binding": identities}
    if not verify_decode:
        holds.append("export_decode_unverified")
    issues, prompts = check_packet(packet, review, slot, audits, metrics, identities)
    holds.extend(issues)
    for phase, path in (("source", source), ("export", export)):
        reason = veto_reason(path)
        if reason:
            holds.append(phase + ":protected:" + reason)
    checks_out = {}
    record_ids = set()
    for phase, key in (("source", "source_wav_sha256"), ("export", "export_wav_sha256")):
        measured = metrics[phase]
        if measured["state"] == "reject":
            failures.append(phase + ":technical_reject")
        elif measured["state"] != "pass_basic":
            holds.append(phase + ":technical_review")
        row = review.get(phase)
        valid = (isinstance(row, dict) and row.get("wav_sha256") == identities[key]
                 and row.get("phase") == phase and row.get("method") in ("native_audio_blind", "human_audio")
                 and isinstance(row.get("evidence_id"), str) and bool(row["evidence_id"].strip())
                 and (phase == "source" or row.get("final_media_sha256") == identities["final_media_sha256"]))
        if not valid:
            holds.append(phase + ":direct_listening_missing_or_unbound")
            continue
        if row["evidence_id"].strip() in record_ids:
            holds.append(phase + ":duplicate_evidence")
        record_ids.add(row["evidence_id"].strip())
        if unresolved(row) or adverse_findings(row,measured.get("seconds")):
            holds.append(phase + ":unresolved_or_rejected_review")
        fields = row.get("checks")
        fields = fields if isinstance(fields, dict) else {}
        checks_out[phase] = {k: fields.get(k, "not_run") for k in AXES}
        for axis, state in checks_out[phase].items():
            if state == "fail":
                failures.append(phase + ":" + axis)
            elif state != "pass":
                holds.append(f"{phase}:{axis}:{state if isinstance(state,str) and state in STATES else 'invalid'}")
        decision=row.get("decision")
        if decision == "re_record":
            failures.append(phase + ":direct_rerecord")
        elif decision != "pass":
            holds.append(phase + ":direct_decision_unresolved")
    readback = review.get("readback")
    if (not isinstance(readback, dict) or readback.get("wav_sha256") != identities["source_wav_sha256"]
            or not isinstance(readback.get("evidence_id"), str) or not readback["evidence_id"].strip()
            or readback["evidence_id"].strip() in record_ids):
        holds.append("reading:independent_check_unbound")
    elif readback.get("status") == "fail":
        failures.append("reading:independent_check_failed")
    elif readback.get("status") != "pass" or unresolved(readback) or adverse_findings(readback,metrics["source"].get("seconds")):
        holds.append("reading:independent_check_uncertain")
    return {"word_targets": prompts, "result": "RE_RECORD" if failures else "HOLD" if holds else "PASS",
            "reasons": failures + holds, "checks": checks_out, "binding": identities,
            "warning": "Receipts bind to bytes, not provenance authentication or automatic listening."}
