"""Review a real source's initial filler separately from its first ordinary word.

The review is evidence supplied by a caller, not an automatic acoustic judgment
or cryptographic proof of the reviewer's identity. No network or TTS is invoked.
Conflicting or incomplete evidence cannot certify a new reference.
"""
from hashlib import sha256
import json
import math
from .evidence import adverse_findings, unresolved
import re
import unicodedata
from . import core
from .utterance_shape import shape

# Conservative Japanese independent discourse/response markers, also covering
# ambiguous tokens not in the ranker's deliberately punctuation-bound lexicon.
_EXTRA_JA = {"あ","あー","え","えー","ううん","うわ","おう","いや","いえ","ん",
             "まあ","あれ","ほら","ほーら","ねえ","じゃあ","そうだ","そういえば",
             "なんか","マジ","おっと","あれま","ほっ","そっ","かっ","もう","や"}
_FIELDS = ("onset_kind","heard_onset","onset_evidence","onset_review_sha256",
           "onset_review_id","onset_approx_start","onset_approx_end","onset_syllables")

def _norm(value):
    if not isinstance(value,str): return ""
    return re.sub(r'[\s、。，！？!?,.；：…「」『』（）()]','',
                  unicodedata.normalize("NFKC",value)).casefold()

def reconcile_onset_review(asset, prior, *, root, review_jsonl, review_id, expected_sha256):
    """Return a new receipt based on one independently reviewed source WAV.

    Bind the exact input batch, unique review ID, actual source byte hash,
    decoded PCM, role/language and byte count. A no-filler correction requires
    ordinary-first-word evidence, absence of explicit transcript filler, and
    no earlier independently heard filler. Preserve the complete prior onset
    fields; mark conflicting evidence uncertain, never promote delivery.
    """
    if not isinstance(review_id,str) or not review_id.strip():
        raise ValueError("explicit review ID required")
    if (prior.get("onset_kind")!="lexical" or unresolved(prior,states=("audition",))
            or adverse_findings(prior) or prior.get("domain","reference")!="reference"):
        raise ValueError("requires a previously heard lexical candidate")
    if prior.get("onset_disambiguation_sha256") or prior.get("onset_previous"):
        raise ValueError("already reconciled; preserve earlier version")
    if (prior.get("onset_review_method") not in ("native_audio_blind","human_audio")
        or not isinstance(prior.get("onset_evidence"),str) or not prior["onset_evidence"].strip()
        or not isinstance(prior.get("onset_review_sha256"),str)
        or not re.fullmatch(r"[0-9a-f]{64}",prior["onset_review_sha256"])):
        raise ValueError("unproven prior onset")
    if not isinstance(review_jsonl,bytes) or sha256(review_jsonl).hexdigest()!=expected_sha256 or expected_sha256==prior["onset_review_sha256"]:
        raise ValueError("independent review digest mismatch")
    rows=[json.loads(x) for x in review_jsonl.decode("utf-8").splitlines() if x.strip()]
    if not all(isinstance(x,dict) for x in rows):raise ValueError("invalid onset rows")
    matches=[x for x in rows if x.get("id")==review_id]
    if len(matches)!=1:raise ValueError("missing or duplicate review")
    r=matches[0]
    method=r.get("method")
    if (not isinstance(method,str) or not re.fullmatch(
        r"(?:blind full native WAV node_repl\.emitAudio SHA256 verified|blind[ _:/+-]+(?:node_repl\.)?emitAudio|(?:node_repl\.)?emitAudio[ _:/+-]+blind)",method.strip(),re.I)
        or r.get("target_hidden",True) is not True or not isinstance(r.get("onset_evidence"),str)
        or not r["onset_evidence"].strip() or r.get("onset_kind") not in
        {"lexical","nonlexical","none","uncertain"}):
        raise ValueError("not an independent direct-audio receipt")
    role,lang=asset.get("role"),asset.get("language")
    if (role,lang)!=(prior.get("role"),prior.get("language")) or lang not in core.LANGS:
        raise ValueError("reference identity mismatch")
    source=core.safe_path(root,asset["path"])
    digest=sha256(source.read_bytes()).hexdigest()
    metrics=core.scan_pcm(source)
    pcm=metrics["pcm_sha256"]
    if (not pcm or r.get("role",role)!=role or r.get("language",lang)!=lang
        or r.get("domain","reference")!="reference" or r.get("pcm_sha256",pcm)!=pcm
        or digest!=asset.get("source_sha256") or digest!=prior.get("source_sha256")
        or digest!=r.get("sha256") or pcm!=asset.get("quality",{}).get("pcm_sha256")
        or pcm!=prior.get("pcm_sha256") or r.get("bytes")!=source.stat().st_size):
        raise ValueError("source byte or PCM mismatch")
    prior_token=_norm(prior.get("heard_onset"));new_token=_norm(r.get("heard_onset"))
    possible=set(map(_norm,core.WORDS.get(lang,())))
    if lang=="ja":possible|=set(map(_norm,_EXTRA_JA))
    text_fill=[token for token,at in shape(core,asset["transcript"],lang)["fillers"] if at<=.08]
    kind=r["onset_kind"]
    a,b=r.get("approx_onset_s"),r.get("approx_end_s")
    timing_ok=(all(type(v) in (float,int) and math.isfinite(v) for v in (a,b))
               and 0<=a<b<=metrics["seconds"])
    if kind=="none" and "approx_onset_s" in r and "approx_end_s" in r and a is None and b is None:
        timing_ok=True
    count=r.get("syllable_count")
    first=_norm(r.get("first_word"))
    if (kind=="uncertain" or unresolved(r) or adverse_findings(r)
            or not timing_ok or type(count) is not int or count<0):
        out,reason="uncertain","independent onset uncertainty"
    elif (kind=="none" and not text_fill and prior_token and prior_token not in possible
          and not new_token and first==prior_token and _norm(asset["transcript"]).startswith(first)
          and count==0):
        out,reason="none","ordinary first word confirmed on independent audio"
    elif (kind=="lexical" and count>0 and new_token and new_token==prior_token
          and (not text_fill or new_token==_norm(text_fill[0]))):
        out,reason="lexical","independent filler confirmed"
    elif kind=="nonlexical" and not text_fill:
        out,reason="nonlexical","independent nonlexical onset; not eligible for ordinary onset"
    else:
        out,reason="uncertain","conflicting evidence; no automatic permission"
    result=dict(prior)
    result.update(onset_previous={f:prior.get(f) for f in _FIELDS},
                  onset_disambiguation_method="native_audio_blind",
                  onset_disambiguation_sha256=expected_sha256,onset_disambiguation_id=review_id,
                  onset_disambiguation_first_word=r.get("first_word"),
                  onset_disambiguation_uncertainty=r.get("uncertainty"),
                  onset_disambiguation_reason=reason,onset_review_sha256=expected_sha256,
                  onset_review_id=review_id,onset_review_method="native_audio_blind",
                  onset_kind=out,heard_onset=r.get("heard_onset"),onset_evidence=r["onset_evidence"],
                  onset_approx_start=r.get("approx_onset_s"),onset_approx_end=r.get("approx_end_s"),
                  onset_syllables=r.get("syllable_count"),not_release_approval=True)
    return result
