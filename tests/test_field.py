import unittest
import numpy as np
import pandas as pd
from smartgrid.validate_field import evaluate, select_metrics, split_healthy

class FieldValidationTests(unittest.TestCase):
    @staticmethod
    def sample(start, days, offset=0):
        t = pd.date_range(start, periods=24*days, freq="h")
        return pd.DataFrame({"kw":.6+.13*(t.hour>8)+.2*(t.hour>15)+offset,
                             "outside_c":16+3*np.sin(2*np.pi*t.hour/24)},index=t)
    def test_healthy_partitions_do_not_share_days(self):
        a,b,c=split_healthy(self.sample("2021-08-01",36))
        self.assertTrue(a.index.max().normalize()<b.index.min().normalize())
        self.assertTrue(b.index.max().normalize()<c.index.min().normalize())
    def test_fault_values_cannot_tune_thresholds(self):
        normal=self.sample("2021-08-01",36)
        f1=self.sample("2021-06-01",5,.2)
        f2=self.sample("2021-06-01",5,2)
        a,_=evaluate(normal,f1,"Test","Test")
        b,_=evaluate(normal,f2,"Test","Test")
        self.assertEqual([v["cutoff_kw"] for v in a],[v["cutoff_kw"] for v in b])
        self.assertTrue(all(v["fault_case_hours"]==120 for v in a))
    def test_auc_is_not_reported_for_single_class(self):
        y=np.array([True,True])
        out=select_metrics(y,np.array([.1,.3]),np.array([False,True]),np.array([True,True]))
        self.assertIsNone(out["roc_auc"])
        self.assertEqual(out["fault_case_hour_alert_rate"],.5)

