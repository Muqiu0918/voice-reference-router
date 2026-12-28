"""Check for defects added during export, without running synthesis."""
from __future__ import annotations

import re

from .core import scan_pcm


def compare_export(raw_wav, exported_wav, *, expected_raw_pcm=None, spectral=False):
    """Compare two files believed to come from the same rendering attempt.

    The caller supplies a pre-export PCM receipt before any recommendation to
    re-export. Even matching receipts do not establish perceptual quality.
    """
    if expected_raw_pcm is not None and not re.fullmatch(r"[0-9a-f]{64}", expected_raw_pcm):
        raise ValueError("raw receipt must be the lowercase SHA-256 PCM fingerprint")
    raw = scan_pcm(raw_wav, spectral=spectral)
    export = scan_pcm(exported_wav, spectral=spectral)
    x, y = raw.get("pcm_sha256"), export.get("pcm_sha256")
    bound = bool(expected_raw_pcm and x == expected_raw_pcm)
    exact = bool(x and x == y)
    if expected_raw_pcm and not bound:
        result = "hold_raw_receipt_mismatch"
    elif raw["state"] != "pass_basic":
        result = "hold_raw_has_flags"
    elif exact:
        result = "same_pcm_no_export_change"
    elif export["state"] == "reject" and bound:
        result = "reexport_verified_raw_candidate"
    elif export["state"] != "pass_basic":
        result = "hold_export_has_flags"
    else:
        result = "hold_changed_pcm_no_attribution"
    return {
        "result": result, "raw_receipt_matches": bound, "pcm_identical": exact,
        "raw": raw, "export": export, "synthesis_performed": False,
        "timing_note": "Intervals remain in their respective WAV clocks; never line up differing PCM by timestamp alone.",
    }
