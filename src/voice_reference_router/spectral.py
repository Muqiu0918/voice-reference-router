"""Optional narrowband diagnostic. It finds near-stationary, concentrated energy,
not "electric voice" as a perceptual class. Uses PCM already decoded by WAV scanner."""
def stable_high_tone(pcm, hz, channels):
    import numpy as np
    data=np.asarray(pcm,dtype=np.float32).reshape(-1,channels)/32768
    step=round(hz*.04);win=2*step
    bins=np.fft.rfftfreq(win,1/hz)
    band=np.where((bins>=3350)&(bins<=min(10600,hz*.438)))[0]
    if not band.size:return []
    hann=np.hanning(win)
    hits=[]
    for lane in range(channels):
        run=[]
        def save():
            if len(run)>=8:
                hits.append(dict(code="stable_narrow_high_band_candidate",severity="review",
                                 start=round(run[0][0]/hz,3),end=round((run[-1][0]+win)/hz,3),
                                 hz=round(float(np.median([x[1] for x in run])),1),channel=lane+1))
        for start in range(0,len(data)-win+1,step):
            x=data[start:start+win,lane]
            if float(np.mean(x*x))<1e-5:
                save();run=[];continue
            p=np.abs(np.fft.rfft(x*hann))**2
            m=band[int(np.argmax(p[band]))]
            nearby=float(p[max(1,m-1):m+2].sum())
            total=float(p[1:].sum()); high=float(p[band].sum())
            if total>0 and nearby/total>=.075 and nearby/max(high,1e-8)>=.66:
                f=bins[m]
                if run and abs(f-run[0][1])>25:save();run=[]
                run.append((start,f))
            else:save();run=[]
        save()
    return hits
