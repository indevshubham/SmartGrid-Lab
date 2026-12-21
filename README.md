# SmartGrid Lab

A reproducible research project for detecting excess electricity consumption that is unusual for the building and time, rather than relying on a single peak-usage cutoff. This is an offline decision-support tool: no connection to building equipment or live grid control.

## Live company workspace

[Open the SmartGrid dashboard](https://smartgrid-web-production.up.railway.app/#dashboard)

The dashboard and backend run together on Railway. A provisioned workspace account is required to sign in and view uploads or analyses. This is a pilot: use synthetic data only.

## Run the company workspace locally

Run `./.venv/bin/python dashboard.py` from the project folder. Then open `http://127.0.0.1:8765/` on that same computer. The localhost address only works while the local server is running; it is not the hosted demo.

## Run the private research dashboard

Python 3.11–3.13. In a terminal opened at this folder:

~~~sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m smartgrid.data --meters 8
OMP_NUM_THREADS=2 python -m unittest discover -s tests -v
OMP_NUM_THREADS=2 python -m smartgrid.evaluate
python research_dashboard.py --port 8772
~~~

Open http://127.0.0.1:8772. When precomputed results are present, the dashboard alone uses Python's standard library and starts without installing dependencies. Select the project interpreter .venv/bin/python in Antigravity for running the ML code. The public upstream electricity CSV is downloaded once into data/cache, or pass --source with a local copy. To avoid consuming disk on a low-space Mac, train on another machine and copy back the small results folder. The default CLI does not overwrite raw data.

## Study design

- Real recordings: Building Data Genome Project 2 (BDG2), cleaned hourly electricity; Miller et al., [Scientific Data 7, 368 (2020)](https://doi.org/10.1038/s41597-020-00712-x). [Upstream source](https://github.com/buds-lab/building-data-genome-project-2), pinned by commit in smartgrid/data.py. Use downstream data under upstream terms; the raw dataset is not redistributed here.
- Reserve 2016 for fitting, Jan–Jun 2017 to calibrate a target 2% hourly alert budget per meter and method, and Jul–Dec 2017 for holdout evaluation. The default 8-meter cohort is chosen deterministically from the first 40 sorted source candidates using only 2016 coverage and variation. This case study is not population representative.
- Compare a fixed per-meter kWh threshold, a robust hour-of-week median residual, and a per-meter gradient-boosted median expected-load model. The latter uses hour, day of week, nighttime/weekend indicators, and cyclical hour/year features. There is still a calibrated *residual* cutoff; unlike the fixed baseline it is not one kWh limit across times. There is no lagged-meter feature to absorb a sustained fault into the target prediction.
- Real readings and injected labels are separate. Inject constant overnight overhead and gradual two-day excess independently into chronological holdout readings, using training median for magnitude and a reproducible seed. Report macro-averaged average precision, hourly precision and recall, any-hit event recall, and alert rates on original observations. A recorded but unlabeled anomaly can look like a false positive in this controlled injection benchmark; this is not a measured real-world false-positive rate.
- Inspection results use original measured data, not the injected copy. Reports include continuous alerts (minimum three hours) and above-expected energy for flagged hours as a screening measure, **not** proven waste or savings.

## Outputs

- results/metrics.csv: per-meter metrics for every method.
- results/alerts.csv: per-method episodes from unmodified readings.
- results/observations.csv.gz: real observations and model predictions/alerts.
- results/run.json: model-run data path, split dates, seed, alert budget, and dependency versions.

## Before publishing claims

Treat this as baseline research, not a published or validated fault-diagnosis paper. Pre-register multiple sites/seeds and add held-out-building, seasonal and uncertainty analyses. Add weather and occupancy when reliably timestamped and run ablations. Original meter readings have no verified waste or fault labels. An independently labelled HVAC dataset (for example, the [Berkeley Lab collection](https://faultdetection.lbl.gov/data/)) can support a separate validation once sensor channels and fault definitions fit the problem. A fault label is not automatically a building-wide energy-waste label.

