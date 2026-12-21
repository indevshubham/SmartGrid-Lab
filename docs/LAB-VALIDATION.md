# Follow-up: sensor-aware physical lab benchmark

The field data showed that power alone was not a reliable general rooftop HVAC fault signal. Rather than tuning against those labeled cases, this follow-up builds normal profiles from a separate physical experiment (ORNL rooftop unit, from [the same Berkeley Lab collection](https://faultdetection.lbl.gov/dataset/rtu/), [DOI 10.25984/1881324](https://doi.org/10.25984/1881324)). The original whole-building analysis and the field validation remain unchanged. The sensor-aware model is a **new equipment-level version**, not a retroactive fix of the original detector.

## Test

48 fault runs: 16 economizer setpoint, 16 outdoor-air damper, and 16 supply-air temperature sensor bias cases, across four seasons. Models use occupied quarter-hour observations with 12 or more good readings. The detector compares total and fan electricity, airflow, and air-temperature differences against nearby healthy hours with similar outdoor temperature and time of day. Fault files do not enter the healthy profiles or threshold calibration. The thresholds target the same 10% alert interval budget on two separate healthy Fall calibration days. A run counts as detected if at least two consecutive quarter-hours flag. The experiment keeps five healthy days separate for testing.

| Method | Fault runs detected | Healthy test intervals flagged | Healthy test days with a sustained alert | Interval ROC AUC |
|---|---:|---:|---:|---:|
| Fixed high power | 31/48 | 21.0% | 4/5 | .467 |
| Contextual high-power residual | 36/48 | 37.0% | 3/5 | .500 |
| Contextual absolute-power residual | 36/48 | 24.3% | 4/5 | .492 |
| Sensor-aware residual | 38/48 | 12.7% | 3/5 | .589 |

The sensor-aware detector found 12/16 economizer, 13/16 outdoor-air damper, and 13/16 supply-air sensor-bias runs. It did not win every category versus both contextual alternatives. In the tested lab data, adding sensors improved the overall tradeoff against the fixed threshold, but the detector still missed 10 cases and triggered sustained alerts on three of five healthy days.

## What this supports and what it does not

It supports testing equipment sensors alongside power. It does not establish production readiness, fault diagnosis, generalization to other equipment, statistical significance, or verified energy savings. All 48 fault runs come from one experimental facility, not 48 independent buildings. Only five healthy days and two Fall calibration days are available; seasonal drift and the highly imbalanced fault/normal intervals limit generalization. The experiment splits whole healthy days, not random rows; it is a retrospective controlled test, not a prospective deployment trial.

Before publication, preregister a false-alarm objective and validate on more healthy days and another site not used for model design. Report uncertainty by day and case rather than treating adjacent intervals as independent.

## Reproduce

Use the [official all-RTU ZIP](https://fdddata.lbl.gov/data/Simulated_LBNL_FDD_Data_Sets_RTU/LBNL_FDD_Data_Sets_RTU_all_3.zip). The archive is read directly; no need to export its large raw files.

~~~sh
OMP_NUM_THREADS=2 .venv/bin/python -m smartgrid.validate_lab --archive /path/to/LBNL_FDD_Data_Sets_RTU_all_3.zip
OMP_NUM_THREADS=2 .venv/bin/python -m unittest discover -s tests -v
~~~

See results/lab-validation for the exact case table, summary and split protocol. There are no raw building records in the result package.

