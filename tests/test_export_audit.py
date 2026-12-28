import math
from pathlib import Path
import struct
import tempfile
import unittest
import wave

from voice_reference_router.core import scan_pcm
from voice_reference_router.export_audit import compare_export


class ExportAuditTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.samples = [int(8000 * math.sin(i * 2 * math.pi * 240 / 16000)) for i in range(9600)]
        self.raw = self.write("raw.wav", self.samples)
        self.receipt = scan_pcm(self.raw)["pcm_sha256"]

    def write(self, name, samples):
        p = self.dir / name
        with wave.open(str(p), "wb") as f:
            f.setparams((1, 2, 16000, 0, "NONE", ""))
            f.writeframes(struct.pack(f"<{len(samples)}h", *samples))
        return p

    def test_same_pcm(self):
        same = self.write("same.wav", self.samples)
        r = compare_export(self.raw, same)
        self.assertTrue(r["pcm_identical"])
        self.assertEqual(r["result"], "same_pcm_no_export_change")

    def test_packaging_clips_reuse_raw_never_regenerate(self):
        clipped = self.write("clipped.wav", self.samples[:6400] + [32767] * 3200)
        before = [x.read_bytes() for x in (self.raw, clipped)]
        r = compare_export(self.raw, clipped, expected_raw_pcm=self.receipt)
        self.assertEqual(r["result"], "reexport_verified_raw_candidate")
        self.assertFalse(r["synthesis_performed"])
        self.assertEqual(r["export"]["issues"][0]["code"], "sustained_full_scale")
        self.assertEqual(before, [x.read_bytes() for x in (self.raw, clipped)])

    def test_no_receipt_and_wrong_receipt(self):
        bad = self.write("bad.wav", [32767] * 9600)
        self.assertEqual(compare_export(self.raw, bad)["result"], "hold_export_has_flags")
        self.assertEqual(compare_export(self.raw, bad, expected_raw_pcm="a"*64)["result"], "hold_raw_receipt_mismatch")

    def test_changed_pcm_no_flags_no_attribution(self):
        quiet = self.write("quiet.wav", [v // 2 for v in self.samples])
        self.assertEqual(compare_export(self.raw, quiet, expected_raw_pcm=self.receipt)["result"],
                         "hold_changed_pcm_no_attribution")

    def test_bad_raw_not_reusable_even_if_export_identical(self):
        bad = self.write("bad.wav", [0] * 9600)
        self.assertEqual(compare_export(bad, bad)["result"], "hold_raw_has_flags")
