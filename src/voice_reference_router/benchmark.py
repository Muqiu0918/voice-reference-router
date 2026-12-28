
"""Score reviewer calls against frozen timing-pilot truth; never trims audio."""
from __future__ import annotations
from math import isfinite
from statistics import median

ARTIFACTS={"metallic_or_buzz","clipping","dropout","masking_or_muffle","other_artifact"}
NON_ARTIFACTS={"normal_pause","natural_breath","other"}

def _span(x, duration):
    a,b=x["start"],x["end"]
    if not all(type(v) in (int,float) and isfinite(v) for v in (a,b)) or not 0<=a<b<=duration:
        raise ValueError("invalid time span")
    return a,b

def _events(x,duration):
    ret=[]
    for y in x:
        k=y["kind"]
        if k not in ARTIFACTS|NON_ARTIFACTS: raise ValueError("unknown event kind")
        a,b=_span(y,duration)
        ret.append((k,a,b))
    return ret

def _iou(a,b):
    return max(0,min(a[2],b[2])-max(a[1],b[1]))/(max(a[2],b[2])-min(a[1],b[1]))

def _ms(x):return round(1000*x,1)

def score_bench(truth, predictions):
    if truth.get("schema_version")!=1: raise ValueError("unsupported timing truth schema")
    rows=truth["clips"]; ids=[row["id"] for row in rows]
    if not ids or len(ids)!=len(set(ids)): raise ValueError("truth ids must be unique")
    by={row["id"]:row for row in rows}
    actual={x["id"]:x for x in predictions}
    if len(actual)!=len(predictions) or set(actual)-set(ids): raise ValueError("unknown or duplicate prediction id")
    spans={}
    for r in rows:
        dur=r["duration"]
        if type(dur) not in (int,float) or not isfinite(dur) or dur<=0: raise ValueError("invalid duration")
        spans[r["id"]]=_events(r["events"],dur)
    timing_pairs=[]
    for row in rows:
        if "timingOf" not in row: continue
        source=by.get(row["timingOf"]); shift=row.get("pad_seconds")
        if source is None or "timingOf" in source or type(shift) not in (int,float) or not isfinite(shift) or shift<=0:
            raise ValueError("timing copy must point to an independent fixture and a positive offset")
        a=spans[source["id"]];b=spans[row["id"]]
        if len(a)!=1 or len(b)!=1 or a[0][0] not in ARTIFACTS or a[0][0]!=b[0][0]:
            raise ValueError("timing pair must contain the same single artifact")
        if abs(a[0][1]+shift-b[0][1])>1e-5 or abs(a[0][2]+shift-b[0][2])>1e-5 or abs(source["duration"]+shift-row["duration"])>1e-5:
            raise ValueError("declared timing shift disagrees with annotated audio")
        timing_pairs.append((source["id"],row["id"],shift))
    counts={k:0 for k in ("tp","tn","fp","fn","abstain_positive","abstain_negative")}
    matches={}; audits=[]; error=[]
    for row in rows:
        id=row["id"]; target=[x for x in spans[id] if x[0] in ARTIFACTS]
        returned=actual.get(id)
        called="abstain" if returned is None else returned["verdict"]
        if called not in ("artifact","clean","abstain"): raise ValueError("invalid verdict")
        body=_events(returned.get("findings",[]) if returned else [],row["duration"])
        findings=[x for x in body if x[0] in ARTIFACTS]
        if called=="clean" and findings: raise ValueError("clean verdict contradicts artifact findings")
        if "timingOf" not in row:
            counts[("abstain_positive" if target else "abstain_negative") if called=="abstain" else
                   (("tp" if target else "fp") if called=="artifact" else ("fn" if target else "tn"))]+=1
        stat=[]; remain=set(range(len(findings)))
        for t in target:
            options=[j for j in remain if findings[j][0]==t[0]]
            if not options or called!="artifact": continue
            j=max(options,key=lambda x:(_iou(t,findings[x]),-abs(t[1]-findings[x][1]),-x))
            remain.remove(j); f=findings[j]
            stat.append(dict(kind=t[0],truth=[t[1],t[2]],reported=[f[1],f[2]],
                             onset_error_ms=_ms(f[1]-t[1]),end_error_ms=_ms(f[2]-t[2]),iou=round(_iou(t,f),3)))
            if "timingOf" not in row:error.extend((abs(_ms(f[1]-t[1])),abs(_ms(f[2]-t[2]))))
            if len(target)==1 and len(options)==1: matches[id]=f
        audits.append({"id":id,"verdict":called,"timing_only":"timingOf" in row,"matched_artifacts":stat,
                       "unlocalized_expected":len(target)-len(stat),"extra_findings":len(remain)})
    diffs=[]
    for a,b,shift in timing_pairs:
        x=matches.get(a);y=matches.get(b)
        stat={"source":a,"padded":b,"known_shift_ms":_ms(shift),"status":"matched" if x and y else "unresolved"}
        if x and y:
            stat.update(observed_shift_ms=[_ms(y[1]-x[1]),_ms(y[2]-x[2])],
                        shift_error_ms=[_ms(y[1]-x[1]-shift),_ms(y[2]-x[2]-shift)])
        diffs.append(stat)
    return {"schema_version":1,"independent_clips":len(rows)-len(timing_pairs),"counts":counts,
            "median_abs_endpoint_error_ms":median(error) if error else None,"audits":audits,"timing_pairs":diffs,
            "note":"These figures describe only the supplied fixtures. Model spans are review windows, not trim points."}
