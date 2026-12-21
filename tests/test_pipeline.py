import tempfile
import unittest
from pathlib import Path
import numpy as np
import pandas as pd
from smartgrid.evaluate import read_meter_file, inject, episodes, evaluate_meter

class SmartGridTests(unittest.TestCase):
    def test_rejects_duplicate_meter_times(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"input.csv"
            p.write_text("timestamp,meter,kwh\n2016-01-01,A,20\n2016-01-01,A,10\n")
            with self.assertRaisesRegex(ValueError,"Duplicate"):
                read_meter_file(p)

    def test_injection_deterministic_and_nonnegative(self):
        t = pd.date_range("2017-07-01", periods=1440, freq="h")
        frame = pd.DataFrame({"timestamp":t,"kwh":25.0})
        x,y,windows = inject(frame,25,37)
        other = inject(frame,25,37)
        self.assertTrue(np.array_equal(x,other[0]))
        self.assertTrue(np.array_equal(x>25,y))
        self.assertEqual(sum(j-i for _,i,j in windows), int(y.sum()))
        self.assertEqual(frame.kwh.mean(),25)

    def test_missing_hours_split_alert_episodes(self):
        frame=pd.DataFrame({"timestamp":pd.to_datetime(["2017-07-01 00:00","2017-07-01 01:00","2017-07-01 02:00","2017-07-01 05:00"]), "excess_kwh":[1,2,3,10]})
        found=episodes(frame,[True]*len(frame),"A","ML expected load")
        self.assertEqual(len(found),1)
        self.assertEqual(found[0]["above_model_kwh"],6)

    def test_real_observations_are_not_replaced_by_injections(self):
        timestamps = pd.date_range("2016-01-01", "2017-12-31 23:00",freq="h")
        y=25+6*(timestamps.hour>7)*(timestamps.hour<18)+3*(timestamps.dayofweek<5).astype(int)
        f=pd.DataFrame({"timestamp":timestamps,"meter":"A","kwh":y})
        scores, _, frame = evaluate_meter("A",f,.02,37)
        self.assertEqual(len(scores),3)
        np.testing.assert_array_equal(frame.kwh.to_numpy(),f.loc[f.timestamp.ge("2017-07-01"),"kwh"].to_numpy())
        self.assertTrue(frame.timestamp.ge("2017-07-01").all())
        self.assertTrue(frame.excess_kwh.ge(0).all())

if __name__ == "__main__":
    unittest.main()

