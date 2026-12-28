"""Validate the two original output audits before considering a release."""
from .evidence import unresolved, adverse_findings, reviewer_id
from .output_audit import audit_output
from .pronunciation import listening_blocks, targets
from .retry import reading_key


def _nonempty(x):
    return isinstance(x, str) and bool(x.strip())


def unpack(packet):
    if not isinstance(packet, dict):
        raise ValueError("expected release packet")
    review = packet.get("review", packet)
    if not isinstance(review, dict):
        raise ValueError("expected review object")
    slot = packet.get("slot")
    if not isinstance(slot, dict):
        slot = {}
    audits = packet.get("audits")
    if not isinstance(audits, dict):
        audits = {}
    return review, slot, audits


def check_packet(packet, review, slot, audits, metrics, identities):
    """The old proof-only wrapper dropped strict readback and local objections."""
    reasons = []
    text = slot.get("jp", slot.get("text"))
    language = "ja" if "jp" in slot else slot.get("language")
    if not _nonempty(text) or language not in ("ja","zh","en"):
        reasons.append("target_missing")
        text = ""
    if (slot.get("hash") != identities["source_wav_sha256"]
            or slot.get("text",text) != text or slot.get("language",language) != language):
        reasons.append("target_unbound")
    if unresolved(packet) or adverse_findings(packet) or unresolved(slot) or adverse_findings(slot):
        reasons.append("packet_unresolved")
    roles, people = set(), set()
    for phase in ("source","export"):
        prefix = phase + ":"
        row = review.get(phase)
        if not isinstance(row,dict):
            reasons.append(prefix+"receipt_missing")
            continue
        reasons.extend(prefix+r for r in listening_blocks(text,language,row,metrics[phase].get("seconds")))
        if (not _nonempty(row.get("role")) or row.get("language") != language
                or row.get("role") != slot.get("role", row.get("role"))
                or row.get("text", text) != text or row.get("target_text", text) != text
                or row.get("pcm_sha256") != metrics[phase].get("pcm_sha256")
                or row.get("source_sha256",row.get("wav_sha256")) != row.get("wav_sha256")
                or not _nonempty(row.get("reviewer")) or not _nonempty(row.get("heard"))
                or not _nonempty(row.get("reason")) or row.get("whole_utterance",True) is not True):
            reasons.append(prefix+"listener_or_pcm_unbound")
        else:
            roles.add(row["role"])
            people.add(reviewer_id(row))
        evidence = audits.get(phase)
        if not isinstance(evidence, dict):
            reasons.append(prefix+"strict_audit_missing")
            continue
        report = evidence.get("audit")
        if not isinstance(report, dict):
            reasons.append(prefix+"strict_audit_missing")
            continue
        if "context" in evidence:
            context = evidence["context"]
            if (not isinstance(context, dict) or context.get("decision") != "pass"
                    or context.get("sha256") != row.get("wav_sha256")
                    or unresolved(context) or adverse_findings(context, metrics[phase].get("seconds"))):
                reasons.append(prefix+"context_unresolved")
        if evidence.get("receipt") != row:
            reasons.append(prefix+"audit_receipt_mismatch")
        if (unresolved(evidence) or adverse_findings(evidence) or unresolved(report) or adverse_findings(report)
                or evidence.get("direct_decision") != "pass"):
            reasons.append(prefix+"direct_review_unresolved")
        if (report.get("gate") != "pass_configured_checks" or report.get("blocks") != []
                or report.get("perceptual") != "pass"):
            reasons.append(prefix+"strict_audit_unresolved")
        comparison = evidence.get("strict_text_comparison")
        raw = evidence.get("raw_asr")
        if (comparison != "normalized_exact" or not _nonempty(raw) or not reading_key(text)
                or reading_key(raw) != reading_key(text)):
            reasons.append(prefix+"strict_readback_unresolved")
        if language == "ja" and evidence.get("phone_equal") is not True:
            reasons.append(prefix+"phone_check_unresolved")
        if row.get("decision") == "pass" and _nonempty(row.get("role")) and language in ("ja","zh","en"):
            try:
                measured = audit_output(metrics[phase],comparison,[row],role=row["role"],
                                        language=language,require_readback=True,require_listener=True)
            except (ValueError, TypeError):
                reasons.append(prefix+"audit_invalid")
            else:
                if measured["gate"] != "pass_configured_checks":
                    reasons.extend(prefix+r for r in measured["blocks"])
                if (report.get("checks_performed") != measured["checks_performed"]
                        or report.get("listener") != measured["listener"]):
                    reasons.append(prefix+"audit_listener_mismatch")
    if len(roles)!=1:
        reasons.append("speaker_identity_unresolved")
    if len(people)!=2:
        reasons.append("independent_listeners_unresolved")
    return reasons, targets(text,language)
