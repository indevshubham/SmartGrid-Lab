import unittest
import numpy as np
import pandas as pd
from smartgrid.validate_lab import CHANNELS, SEASONS, SensorModel, split_days

class LabTests(unittest.TestCase):
    @staticmethod
    def fixture(start,days):
        ix=pd.date_range(start,periods=days*96,freq="15min")
        cols={name:np.linspace(1,2,len(ix)) for name in CHANNELS}
        return pd.DataFrame({**cols,"outside_f":65+3*np.sin(np.arange(len(ix))/8)},index=ix)
    def test_block_split_is_disjoint(self):
        source={s:self.fixture(f"{2020+i}-06-01",8 if i==0 else 2) for i,s in enumerate(SEASONS)}
        p,days=split_days(source)
        groups=[set(x.index.normalize()) for x in p.values()]
        for j,right in enumerate(groups):
            for left in groups[:j]:
                self.assertFalse(left & right)
        self.assertEqual(len(days["Fall_2020"]["calibration"]),2)
        self.assertEqual(len(days["Spring_2021"]["calibration"]),0)
    def test_sensor_bump_only_changes_multichannel_score(self):
        reference=self.fixture("2020-01-01",3)
        model=SensorModel(reference)
        examples=reference.iloc[:15].copy()
        before=model.score(examples)
        examples["airflow_cfm"]+=10000
        after=model.score(examples)
        np.testing.assert_allclose(after["Contextual absolute power"],before["Contextual absolute power"])
        self.assertTrue(np.all(after["Sensor-aware residual"]>before["Sensor-aware residual"]))

