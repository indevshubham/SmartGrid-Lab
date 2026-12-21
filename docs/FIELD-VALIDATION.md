# External field validation: what changed

The previous SmartGrid experiment added excess load to real whole-building readings. This second, independent experiment instead uses documented rooftop HVAC fault conditions from [Berkeley Lab’s RTU field data](https://faultdetection.lbl.gov/dataset/rtu/), archived under [DOI 10.25984/1881324](https://doi.org/10.25984/1881324). The original whole-building model, results, and dashboard were left unchanged.

**Verified finding:** The calendar-and-weather load model did not consistently beat a fixed high-power threshold. It is not yet a dependable general fault detector.

| Fault site | Rule | ROC AUC | Fault-period hours flagged | Healthy holdout hours flagged |
|---|---|---:|---:|---:|
| Compressor staging | Fixed high-power | .776 | 30.3% | 0.8% |
| Compressor staging | Contextual high residual | .550 | 20.9% | 0.0% |
| Compressor staging | Contextual absolute residual | .619 | 2.3% | 0.0% |
| Refrigerant undercharge | Fixed high-power | .504 | 0.1% | 0.9% |
| Refrigerant undercharge | Contextual high residual | .344 | 0.9% | 4.6% |
| Refrigerant undercharge | Contextual absolute residual | .561 | 9.2% | 5.8% |

Site 1 held out 1,421 fault-period hours and 258 healthy hours; Site 2 held out 684 fault-period hours and 872 healthy hours. ROC AUC assesses ranking, not accuracy at a threshold; .50 is approximately random ordering. Requiring weather to fall within the common training/calibration temperature bounds did not change the basic conclusion. See CSV for the sensitivity check.

## Reproduce

1. Download the [three-RTU archive](https://fdddata.lbl.gov/data/Simulated_LBNL_FDD_Data_Sets_RTU/LBNL_FDD_Data_Sets_RTU_all_3.zip) from Berkeley Lab.
2. In SmartGrid-Lab, activate the project Python virtual environment, then run:

~~~sh
OMP_NUM_THREADS=2 .venv/bin/python -m smartgrid.validate_field --archive /path/to/LBNL_FDD_Data_Sets_RTU_all_3.zip
OMP_NUM_THREADS=2 .venv/bin/python -m unittest discover -s tests -v
~~~

The program reads the four Field RTU CSVs inside the archive directly. It computes hourly mean power (kW, not accumulated energy) when at least 55 valid minute readings are available, and uses outdoor temperature and calendar features. For each site it learns from the first 60% of healthy days and calibrates on the next 20% at a target 2% alert budget, then scores the remaining healthy days and all labeled fault-period readings. The labels are used to select healthy fitting/calibration blocks and to evaluate held-out readings, not as model inputs or to tune thresholds on fault data.

## What cannot be claimed

This is a retrospective test; the fault periods predate the healthy training blocks at both sites, so it is not prospective deployment evidence. Conditions and schedules can differ across months and years; the weather-range check does not eliminate confounding. A fault-period label does not prove the fault was actively affecting equipment in every hour. A component fault can change thermal performance without clearly increasing measured power. This test validates neither fault diagnosis nor energy savings.

For the next research iteration, freeze this report, add equipment-aware signals (for example temperature difference across the unit and the recorded compressor operating state where suitable), compare against weather-matched controls, and evaluate only on a new untouched set before claiming an improvement.

