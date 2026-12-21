# SmartGrid Lab — evaluated on Mac
139,644 real hourly readings from eight BDG2 electricity meters; 34,984 held-out observations from July–December 2017. Training and threshold calibration precede the holdout. Four automated tests passed. Exact installed packages are in requirements.lock.txt.

| Method | Average precision | Point precision | Point recall | Event recall | Original-data alert rate |
|---|---:|---:|---:|---:|---:|
| Fixed kWh threshold | .149 | .146 | .059 | .180 | .026 |
| Hour-of-week median | .288 | .228 | .170 | .406 | .046 |
| Gradient-boosted expected load | .300 | .306 | .189 | .461 | .044 |

Macro averages. Event recall measures detecting at least one hour in an injected event. An alert is a candidate for investigation, not confirmed energy waste. The model beat the fixed threshold in this case study but missed over half of injected windows and beat the seasonal median only modestly. Differences in actual test-period alert rates are reported despite matching target rates during calibration. No statistical significance, production readiness, or verified savings are claimed.

The observations retain original BDG2 readings, with new predictions/alerts. Cite Miller et al., Scientific Data 7, 368 (2020), https://doi.org/10.1038/s41597-020-00712-x and observe the upstream data terms at https://github.com/buds-lab/building-data-genome-project-2 before publicly redistributing the included readings.
