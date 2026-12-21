import unittest
import pandas as pd
from smartgrid.validate_alerts import persistence

class AlertPersistenceTests(unittest.TestCase):
    def test_missing_interval_cannot_join_an_alert_run(self):
        time=pd.to_datetime(["2021-09-01 13:00","2021-09-01 13:15","2021-09-01 13:45","2021-09-01 14:00"])
        self.assertEqual(persistence(time,[True]*4,3).tolist(),[False]*4)
        self.assertEqual(persistence(time,[True]*4,2).tolist(),[False,True,False,True])

    def test_no_confirmation_before_required_intervals(self):
        self.assertEqual(persistence(pd.date_range("2021-09-01",periods=5,freq="15min"),
                                     [True,True,True,False,True],3).tolist(),[False,False,True,False,False])

