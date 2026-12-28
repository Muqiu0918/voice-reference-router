import importlib.util, math, tempfile, unittest, wave
from array import array
from pathlib import Path
from voice_reference_router.core import scan_pcm

@unittest.skipUnless(importlib.util.find_spec("numpy"),"optional numpy not installed")
class Spectral(unittest.TestCase):
    def test_synthetic_tone_review_not_reject(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"sample.wav"
            result=[]
            for ring in (False,True):
                a=array("h",(round(3500*math.sin(2*math.pi*x*241/16000)+
                                  (1800*math.sin(2*math.pi*x*4087/16000) if ring and 5600<=x<16800 else 0))
                             for x in range(32000)))
                with wave.open(str(p),"wb") as f:
                    f.setparams((1,2,16000,32000,"NONE","not compressed"));f.writeframes(a.tobytes())
                result.append(scan_pcm(p,spectral=True))
            self.assertEqual(result[0]["state"],"pass_basic")
            self.assertEqual(result[1]["state"],"review")
            self.assertAlmostEqual(result[1]["issues"][0]["hz"],4087,delta=15)
