"""Optional loopback-only adapter for a user-managed GPT-SoVITS api_v2 server."""
from __future__ import annotations
import http.client
import json
from urllib.parse import urlsplit
from .core import LANGS

def gpt_sovits_loopback(endpoint, *, engine_role, language, timeout=90):
    """Return a render callback. Does not start a server or load/change weights.

    The caller is responsible for confirming the running server's fixed weights
    correspond to engine_role; the upstream /tts endpoint does not attest them.
    """
    u=urlsplit(endpoint)
    if (u.scheme!="http" or u.hostname not in ("127.0.0.1","::1") or u.port is None
            or not 1 <= u.port <= 65535 or u.path!="/tts" or u.query or u.fragment
            or u.username is not None or u.password is not None):
        raise ValueError("use http://127.0.0.1:PORT/tts or http://[::1]:PORT/tts only")
    if not engine_role or language not in LANGS or not 1<=timeout<=300:
        raise ValueError("declared engine role, supported language and finite timeout required")
    def render(req):
        if req.role!=engine_role or req.language!=language:
            raise ValueError("request does not match the fixed server's declared role/language")
        if (getattr(req, "mode", "reference")!="reference" or getattr(req,"direction",None) is not None
                or req.reference_path is None or not req.reference_path.is_file()
                or not isinstance(req.reference_text,str) or not req.reference_text.strip()):
            raise ValueError("GPT-SoVITS needs reference audio and transcript, without instructions")
        body=json.dumps({"text":req.text,"text_lang":language,
                         "ref_audio_path":str(req.reference_path),"prompt_lang":language,
                         "prompt_text":req.reference_text,"text_split_method":"cut0",
                         "media_type":"wav","streaming_mode":False},ensure_ascii=False).encode("utf-8")
        conn=http.client.HTTPConnection(u.hostname,u.port,timeout=timeout)
        try:
            conn.request("POST","/tts",body=body,headers={"Content-Type":"application/json","Accept":"audio/wav"})
            res=conn.getresponse()
            if res.status!=200 or res.getheader("Content-Type","").split(";",1)[0].strip().lower() not in ("audio/wav","audio/x-wav"):
                raise RuntimeError("loopback TTS did not return WAV")
            cap=36_000_000
            data=res.read(cap+1)
            if len(data)>cap:
                raise RuntimeError("loopback TTS WAV exceeded size limit")
            # No type sniffing or editing here; the independent gate validates PCM.
            with req.output_path.open("xb") as f:
                f.write(data)
        finally:
            conn.close()
    return render
