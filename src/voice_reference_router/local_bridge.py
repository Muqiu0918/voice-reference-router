"""Offline transport check for the desktop host's final speak result, never a render attestation."""
import base64
import binascii
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory

from .guard import _hold, _require, veto_reason
from .core import scan_pcm, MAX_SECONDS


def inspect_result(result, *, final, expected_sha256):
    """A separately observed digest prevents mixing a different render into a replay."""
    try:
        _require(final is True, "no_segment_playback")
        if isinstance(result, dict):
            _require(set(result)=={"src","reading"} and isinstance(result["reading"],str),"unexpected_reply")
            src, header=result["src"],result["reading"]
        else:
            src, header=result,None
        prefix="data:audio/wav;base64,"
        _require(isinstance(src,str) and src.startswith(prefix) and len(src)<MAX_SECONDS*512000+65536,
                 "expected_inline_pcm_wav")
        payload=base64.b64decode(src[len(prefix):],validate=True)
        _require(sha256(payload).hexdigest()==expected_sha256,"file_binding")
        with TemporaryDirectory() as root:
            p=Path(root)/"final.wav"
            p.write_bytes(payload)
            reason=veto_reason(p)
            if reason:return _hold(reason)
            info=scan_pcm(p)
            return dict(_hold("app_receipts_missing"),pcm_sha256=info["pcm_sha256"],technical=info["state"],
                        source_sha256=expected_sha256,reported_reading=header)
    except (ValueError, TypeError, OSError, binascii.Error, EOFError):
        return _hold("invalid_or_partial_host_reply")
