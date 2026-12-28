"""Generate artificial PCM fixtures; they contain NO speech or character assets."""
import math, json, sys, wave
from array import array
from pathlib import Path

def wav(path, frequency=200, kind="regular"):
    hz=16000
    a=array("h")
    for n in range(32000):
        t=n/hz
        val=math.sin(2*math.pi*t*frequency)*6800*(.65+.35*math.sin(4*t)**2)
        if kind=="clip" and .6<t<.68: val=32767
        if kind=="gap" and 9600<=n<11520: val=0
        if kind=="pause" and .66<t<1.23: val=0
        if kind=="quiet": val=0
        a.append(round(val))
    if sys.byteorder!="little":a.byteswap()
    path.parent.mkdir(parents=True,exist_ok=True)
    with wave.open(str(path),"wb") as f:
        f.setparams((1,2,hz,len(a),"NONE","not compressed"));f.writeframes(a.tobytes())

def scene(d):
    d.mkdir(parents=True,exist_ok=True);root=d/"audio"
    rows={
      "role_a":("ja",[("initial.wav",223,"regular","うーん、どうしよう。",None),
                    ("medial.wav",231,"regular","そうだね、うーん、どうしよう。",None),
                    ("clipped.wav",246,"clip","うーん、どうしよう。",None),
                    ("natural-pause.wav",252,"pause","また明日。","neutral"),
                    ("hard-zero.wav",256,"gap","またね。","neutral")]),
      "role_b":("ja",[("hello.wav",263,"regular","席に座ってくれ。","neutral")]),
      "role_c":("ja",[("hello.wav",278,"regular","ここでゆっくりして。","neutral")]),
      "role_d":("ja",[("hello.wav",294,"regular","冗談だよ、ふふ。",None)]),
    }
    roles=[]
    for role,(lang, samples) in rows.items():
        config=dict(id=role,language=lang,directory=role,samples={})
        for name,hz,kind,txt,tone in samples:
            wav(root/role/name,hz,kind);m={"text":txt}
            if tone:m["tone"]=tone
            config["samples"][name]=m
        roles.append(config)
    (d/"roles.json").write_text(json.dumps({"roles":roles},ensure_ascii=False,indent=2), encoding="utf-8")
    req=[
      dict(id="initial",role="role_a",language="ja",text="うーん、どうしよう。"),
      dict(id="medial",role="role_a",language="ja",text="そうだね、うーん、どうしよう。"),
      dict(id="unknown-role_b",role="role_b",language="ja",text="こんにちは。"),
      dict(id="unknown-role_c",role="role_c",language="ja",text="こんにちは。"),
      dict(id="playful",role="role_d",language="ja",text="冗談だよ、ふふ。"),
      dict(id="blocked-cross-language",role="role_b",language="en",text="hello"),
    ]
    (d/"requests.json").write_text(json.dumps(req,ensure_ascii=False,indent=2), encoding="utf-8")
    return roles

if __name__=="__main__": scene(Path(sys.argv[1]))
