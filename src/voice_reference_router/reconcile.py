"""Attach nearby technical evidence to a listener's time window without changing verdicts."""
from __future__ import annotations
from math import isfinite
KIND={
    "dropout":{"internal_hard_zero_candidate"},
    "metallic_or_buzz":{"stable_narrow_high_band_candidate"},
    "clipping":{"sustained_full_scale"},
}
def _span(row, duration):
    t=(row.get("start"),row.get("end"))
    return t if all(type(x) in (int,float) and isfinite(x) for x in t) and 0<=t[0]<t[1]<=duration else None
def link_timing(issues, findings, seconds):
    """Give both intervals, or decline to link. An interval is never a crop instruction."""
    if type(seconds) not in (float,int) or not isfinite(seconds) or seconds<=0:return []
    results=[]
    relevant=[]
    for j, f in enumerate(findings):
        if not isinstance(f,dict) or f.get("kind") not in KIND: continue
        t=_span(f,seconds)
        v={"finding_index":j,"kind":f["kind"],"link":"listener_only","listener_interval":list(t) if t else None,
           "local_interval":None,"usable_as_trim_point":False}
        results.append(v)
        if t is None:
            v["link"]="invalid_listener_interval";continue
        opts=[]
        for k,row in enumerate(issues):
            if not isinstance(row,dict) or row.get("code") not in KIND[f["kind"]] or row.get("resolved_by"):continue
            s=_span(row,seconds)
            if s is None:continue
            ds, de=abs(s[0]-t[0]),abs(s[1]-t[1])
            overlap=max(0,min(s[1],t[1])-max(s[0],t[0]))
            if max(ds,de)<=.35 and (overlap>0 or max(ds,de)<=.10):
                opts.append((ds+de,k,row,s))
        opts.sort(key=lambda row:(row[0],row[1]))
        if not opts:continue
        if len(opts)>1 and opts[1][0]-opts[0][0]<=.10:
            v["link"]="ambiguous";continue
        relevant.append((v,t,opts[0]))
    for v,t,(_,k,row,s) in relevant:
        if sum(x[2][1]==k for x in relevant)>1:
            v["link"]="ambiguous";continue
        v.update(link="local_signal_support",local_interval=list(s),local_code=row["code"],
                 listener_minus_local_ms=[round((t[0]-s[0])*1000,1),round((t[1]-s[1])*1000,1)])
    return results
