"""Listening prompts and evidence validation, never an acoustic classifier."""
from __future__ import annotations

import re
import unicodedata
import math


def span_ok(start, end, duration):
    return (all(type(x) in (int, float) and 0 <= x <= 86_400 and math.isfinite(x)
                for x in (start, end, duration)) and start < end <= duration)


def _unclear(entry):
    return (entry.get("human_rejected", False) is not False
            or entry.get("decision", "pass") != "pass" or entry.get("state", "pass") != "pass"
            or entry.get("certainty", "confirmed") != "confirmed"
            or entry.get("uncertainty", "") not in ("", None, "无明显疑点")
            or entry.get("findings", []) != [])

# Work on original character indices. Normalize half-width katakana per character
# without collapsing text offsets. Separators must not hide an occurrence.
_JA = (
    ("ouen", r"(?:応\s*援|[おオ]\s*[うウおオー]\s*[えエ]\s*[んン])",
     ("long_vowel", "vowel_join", "nasal")),
    ("shiteru", r"[しシ]\s*[てテ]\s*[るル](?=[\s。、，,！!？?…「」『』.〜～ー]*$)",
     ("final_mora", "natural_release")),
)


def targets(text, language):
    if not isinstance(text, str) or not text.strip():
        return []
    normalized = ''.join(unicodedata.normalize("NFKC", c)
                         if len(unicodedata.normalize("NFKC", c)) == 1 else c for c in text)
    out = []
    if language in ("zh", "en") and not re.search("[ぁ-ゖァ-ヺ]", normalized):
        return []
    for key, pattern, axes in _JA:
        for m in re.finditer(pattern, normalized):
            out.append({"id": f"{key}@{m.start()}", "text": text[m.start():m.end()],
                        "start_char": m.start(), "end_char": m.end(), "axes": list(axes)})
    return sorted(out, key=lambda item: item["start_char"])


def listening_blocks(text, language, receipt, duration):
    """The enclosing receipt already binds the reviewer and PCM to the stage."""
    wanted = targets(text, language)
    samples = receipt.get("word_listening", [])
    if not isinstance(samples, list):
        return ["invalid_word_listening"]
    indexed = {}
    for item in samples:
        if not isinstance(item, dict) or not isinstance(item.get("id"), str) or item["id"] in indexed:
            return ["duplicate_or_invalid_word_listening"]
        indexed[item["id"]] = item
    reasons = []
    digest = receipt.get("wav_sha256", receipt.get("source_sha256", receipt.get("sha256")))
    last_start = last_end = -1
    for prompt in wanted:
        key = prompt["id"]
        entry = indexed.pop(key, None)
        if not entry:
            reasons.append("word_missing:" + key)
            continue
        if (not isinstance(digest, str) or not re.fullmatch("[a-f0-9]{64}", digest)
                or any(receipt.get(field, digest) != digest for field in ("wav_sha256", "source_sha256", "sha256"))
                or entry.get("wav_sha256") != digest
                or entry.get("text") != prompt["text"] or not span_ok(entry.get("start"), entry.get("end"), duration)
                or not isinstance(entry.get("heard"), str) or not entry["heard"].strip()
                or not isinstance(entry.get("reason"), str) or not entry["reason"].strip()
                or not isinstance(entry.get("checks"), dict)
                or _unclear(entry) or any(v != "pass" for v in entry["checks"].values())
                or entry.get("status","pass") != "pass"):
            reasons.append("word_unresolved:" + key)
        if span_ok(entry.get("start"), entry.get("end"), duration):
            if entry["start"] <= last_start or entry["end"] <= last_end:
                reasons.append("word_timing_order:" + key)
            last_start, last_end = entry["start"], entry["end"]
        for axis in prompt["axes"]:
            if not isinstance(entry.get("checks"), dict) or entry["checks"].get(axis) != "pass":
                reasons.append(f"word_check:{key}:{axis}")
    if indexed:
        reasons.append("unbound_word_listening")
    return reasons
