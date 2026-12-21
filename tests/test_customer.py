import unittest
from smartgrid.customer import analyze, UploadError, parse_upload
import pandas as pd

def sample(with_spike=False):
    t=pd.date_range("2026-01-01",periods=42*24,freq="h")
    rows=["timestamp,meter,kwh"]
    for i,d in enumerate(t):
        v=16 if 8<=d.hour<18 else 3
        if with_spike and 40*24+1<=i<40*24+5:v+=9
        rows.append(f"{d.isoformat()}Z,Office A,{v}")
    return ("\n".join(rows)+"\n").encode()

class CustomerTests(unittest.TestCase):
    def test_upload_uses_own_meter_and_flags_sustained_spike(self):
        r=analyze(sample(True))
        m=r["evaluated"][0]
        self.assertEqual(m["meter"],"Office A")
        self.assertEqual(m["analysis_hours"],168)
        self.assertTrue(any(e["hours"]>=4 for e in m["episodes"]))

    def test_incomplete_history_is_rejected(self):
        with self.assertRaisesRegex(UploadError,"Not enough history"):
            analyze(b"timestamp,meter,kwh\n2026-01-01T00:00:00Z,A,1\n")

    def test_invalid_or_duplicate_readings_rejected(self):
        for bad in [b"timestamp,meter,kwh\n2026-01-01T00:00:00Z,A,-1\n",
                  b"timestamp,meter,kwh\n2026-01-01T00:00:00Z,A,2\n2026-01-01T00:00:00+00:00,A,4\n"]:
            with self.assertRaises(UploadError): parse_upload(bad)

