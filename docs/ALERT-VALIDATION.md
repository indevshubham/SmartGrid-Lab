# False-alert experiments

These are exploratory comparisons on the already inspected ORNL lab holdout. Nothing here has been independently confirmed on an untouched site.

## 1. Isolated changes to alert persistence

Same model, same calibration cutoff. Counts below are confirmed alerts, not raw sensor flags.

| Rule | Fault runs detected | Healthy days with alert | Healthy intervals with alert |
|---|---:|---:|---:|
| Original: two consecutive 15-min intervals | 38/48 | 3/5 | 9.7% |
| Three consecutive intervals | 32/48 | 3/5 | 8.0% |
| Four consecutive intervals | 31/48 | 3/5 | 7.0% |
| Three plus healthy-reference coverage | 32/48 | 3/5 | 7.0% |

The last rule abstained on 8.7% of healthy and 7.8% of fault intervals. “Insufficient reference” means unknown, not healthy. It did not reduce the number of healthy days with an alert. The 9.7% starting number here differs from the 12.7% raw interval flag rate in the lab report because this table counts intervals only once the persistence rule is met.

## 2. Separate seasonal calibration experiment

This experiment reserves all non-Fall normal days for calibration or test and fits the sensor profiles on healthy Fall data, so it does not isolate the effect of the threshold versus the original model above. Compare seasonal calibration with the pooled rule *within* this table.

| Calibration rule | Fault runs detected | Healthy days with alert | Healthy intervals with alert |
|---|---:|---:|---:|
| Pooled Fall reference | 22/48 | 2/5 | 10.3% |
| Separate seasonal, 95th percentile | 25/48 | 2/5 | 12.3% |
| Separate seasonal, maximum observed healthy score | 19/48 | 2/5 | 8.0% |

Separate calibration did not reduce the number of alerted healthy days relative to its own pooled control. The least sensitive variant reduced interval alerting, but sacrificed fault detection.

## Recommendation

Do not silently replace the current prototype with a stricter rule. None reliably improved both objectives on the observed tests. Use the detector to prioritize review, not to trigger automatic operational actions. Gather independent healthy days in each season and a new set of documented faults. Predeclare acceptable false-alerts per healthy day, evaluate detection of fault cases at that operating point, and report uncertainty across days and across facilities. Avoid picking the operating point on the resulting test data.

## Reproduce

Use the [Berkeley Lab official RTU archive](https://fdddata.lbl.gov/data/Simulated_LBNL_FDD_Data_Sets_RTU/LBNL_FDD_Data_Sets_RTU_all_3.zip), DOI [10.25984/1881324](https://doi.org/10.25984/1881324).

~~~sh
OMP_NUM_THREADS=2 .venv/bin/python -m smartgrid.validate_alerts --archive /path/to/LBNL_FDD_Data_Sets_RTU_all_3.zip
OMP_NUM_THREADS=2 .venv/bin/python -m smartgrid.validate_season --archive /path/to/LBNL_FDD_Data_Sets_RTU_all_3.zip
~~~

