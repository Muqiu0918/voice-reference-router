"""Apply packet-level conflict checks to the shared take-review rules."""
from .voice_word_review import targets, listening_blocks as _blocks
from .evidence import unresolved


def listening_blocks(text, language, receipt, duration):
    issues = _blocks(text, language, receipt, duration)
    if not issues and any(unresolved(row) for row in receipt.get("word_listening", [])):
        issues.append("word_conflict")
    return issues
