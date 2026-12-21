from argparse import ArgumentParser
from pathlib import Path
import json
from importlib.metadata import version
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import average_precision_score, precision_score, recall_score

TRAIN_END = pd.Timestamp("2017-01-01")
TEST_START = pd.Timestamp("2017-07-01")
END = pd.Timestamp("2018-01-01")

def read_meter_file(path):
    x = pd.read_csv(path, usecols=["timestamp","meter","kwh"], dtype={"meter":"string"})
    x["timestamp"] = pd.to_datetime(x.timestamp, errors="raise")
    x["kwh"] = pd.to_numeric(x.kwh, errors="raise")
    if x.meter.isna().any() or x.timestamp.isna().any() or not np.isfinite(x.kwh).all() or x.kwh.lt(0).any():
        raise ValueError("Meter IDs/timestamps cannot be missing, and kWh must be finite and nonnegative.")
    if x.duplicated(["meter","timestamp"]).any():
        raise ValueError("Duplicate meter timestamps.")
    if not x.timestamp.eq(x.timestamp.dt.floor("h")).all():
        raise ValueError("Hourly readings are required.")
    return x.sort_values(["meter","timestamp"])

def features(t):
    h = t.dt.hour.to_numpy()
    w = t.dt.dayofweek.to_numpy()
    yr = (t.dt.dayofyear.to_numpy() - 1) / (365 + t.dt.is_leap_year.to_numpy())
    return np.column_stack([h, w, w >= 5, h >= 20, h <= 5,
        np.sin(2*np.pi*yr), np.cos(2*np.pi*yr),
        np.sin(2*np.pi*h/24), np.cos(2*np.pi*h/24)])

def inject(test, scale, seed):
    rng = np.random.default_rng(seed)
    observed = test.kwh.to_numpy(dtype=float, copy=True)
    labels = np.zeros(len(test), dtype=bool)
    times = test.timestamp.reset_index(drop=True)
    windows = []
    for scenario, hours in [("overnight overhead", 8), ("persistent excess", 48)]:
        starts = np.flatnonzero((times.dt.hour == (22 if hours == 8 else 0)).to_numpy())
        for i in rng.permutation(starts):
            j = i + hours
            if j > len(test) or labels[max(0,i-24):j+24].any():
                continue
            if (times.iloc[j-1] - times.iloc[i]) != pd.Timedelta(hours=hours-1):
                continue
            shift = scale * rng.uniform(.10, .25)
            observed[i:j] += shift if hours == 8 else np.linspace(shift*.35, shift, hours)
            labels[i:j] = True
            windows.append((scenario, i, j))
            if sum(w[0] == scenario for w in windows) == 8:
                break
    if not labels.any():
        raise ValueError("Need contiguous hourly test data to run the injection benchmark.")
    return observed, labels, windows

def episodes(frame, alert, meter, method):
    selected = frame.loc[np.asarray(alert)].copy()
    if selected.empty:
        return []
    selected["episode"] = selected.timestamp.diff().ne(pd.Timedelta(hours=1)).cumsum()
    result = []
    for _, g in selected.groupby("episode", sort=False):
        if len(g) >= 3:
            result.append({"meter":meter, "method":method, "start":g.timestamp.iloc[0].isoformat(),
                "end":g.timestamp.iloc[-1].isoformat(), "hours":len(g),
                "above_model_kwh":round(float(g.excess_kwh.sum()),2)})
    return result

def evaluate_meter(meter, m, alert_rate, seed):
    train = m.loc[m.timestamp < TRAIN_END].copy()
    cal = m.loc[m.timestamp.ge(TRAIN_END) & m.timestamp.lt(TEST_START)].copy()
    test = m.loc[m.timestamp.ge(TEST_START) & m.timestamp.lt(END)].copy().reset_index(drop=True)
    if min(len(train), len(cal), len(test)) < 500:
        raise ValueError(f"{meter}: requires at least 500 observations per partition.")
    size = max(float(train.kwh.median()), 1e-6)
    model = HistGradientBoostingRegressor(loss="quantile", quantile=.50, max_iter=140,
        learning_rate=.08, max_leaf_nodes=24, min_samples_leaf=45, l2_regularization=1, random_state=seed)
    model.fit(features(train.timestamp), train.kwh / size)
    def predicted(t):
        return np.maximum(0, model.predict(features(t.timestamp)) * size)
    def slot(t):
        return t.timestamp.dt.dayofweek * 24 + t.timestamp.dt.hour
    slot_training = train.kwh.groupby(slot(train)).median()
    def expected_slots(t):
        return slot(t).map(slot_training).fillna(size).to_numpy()
    pred = predicted(test)
    slot_pred = expected_slots(test)
    cal_ml = (cal.kwh.to_numpy() - predicted(cal)) / size
    cal_slot = (cal.kwh.to_numpy() - expected_slots(cal)) / size
    y = test.kwh.to_numpy()
    injected, labels, windows = inject(test, size, seed)
    frame = test.assign(expected_kwh=pred, excess_kwh=np.maximum(y - pred, 0))
    metrics, findings = [], []
    for method, cal_score, clean_score, score in [
        ("Fixed threshold",cal.kwh.to_numpy()/size,y/size,injected/size),
        ("Hour-of-week median",cal_slot,(y-slot_pred)/size,(injected-slot_pred)/size),
        ("ML expected load",cal_ml,(y-pred)/size,(injected-pred)/size),
    ]:
        cutoff = np.quantile(cal_score, 1-alert_rate, method="higher")
        flags, real_flags = score > cutoff, clean_score > cutoff
        event = [bool(flags[i:j].any()) for _,i,j in windows]
        metrics.append({"meter":meter,"method":method,"average_precision":float(average_precision_score(labels,score)),
            "precision":float(precision_score(labels,flags,zero_division=0)),
            "recall":float(recall_score(labels,flags,zero_division=0)),
            "event_recall":float(np.mean(event)), "real_alert_rate":float(real_flags.mean()),
            "calibration_alert_rate":float((cal_score>cutoff).mean()),"injected_windows":len(windows),
            "test_hours":len(test), "forecast_mae_kwh":float(np.mean(abs(y-pred))) if method == "ML expected load" else
                (float(np.mean(abs(y-slot_pred))) if method == "Hour-of-week median" else None)})
        findings.extend(episodes(frame,real_flags,meter,method))
        frame[{"Fixed threshold":"fixed_alert","Hour-of-week median":"calendar_alert","ML expected load":"ml_alert"}[method]]=real_flags
    return metrics, findings, frame

def main():
    p = ArgumentParser(description="Evaluate calendar-aware meter anomaly detection.")
    p.add_argument("--data",type=Path,default=Path("data/bdg2_subset.csv.gz"))
    p.add_argument("--out",type=Path,default=Path("results"))
    p.add_argument("--alert-rate",type=float,default=.02)
    p.add_argument("--seed",type=int,default=37)
    a = p.parse_args()
    if not 0 < a.alert_rate < .5:
        p.error("--alert-rate must be between 0 and .5")
    a.out.mkdir(parents=True,exist_ok=True)
    metrics, events, traces = [], [], []
    for n,(meter,m) in enumerate(read_meter_file(a.data).groupby("meter",sort=True)):
        scores, findings, frame = evaluate_meter(meter,m,a.alert_rate,a.seed+n)
        metrics.extend(scores); events.extend(findings); traces.append(frame)
    if not traces:
        raise ValueError("No input readings found.")
    pd.DataFrame(metrics).to_csv(a.out/"metrics.csv",index=False)
    pd.DataFrame(events,columns=["meter","method","start","end","hours","above_model_kwh"]).to_csv(a.out/"alerts.csv",index=False)
    pd.concat(traces,ignore_index=True).to_csv(a.out/"observations.csv.gz",index=False)
    (a.out/"run.json").write_text(json.dumps({"seed":a.seed,"alert_rate":a.alert_rate,"source":str(a.data),
        "test_start":str(TEST_START),"training_end_exclusive":str(TRAIN_END),"test_end_exclusive":str(END),
        "dependencies":{x:version(x) for x in ("numpy","pandas","scikit-learn")}},indent=2))
    print(pd.DataFrame(metrics).groupby("method")[["average_precision","precision","recall","event_recall","real_alert_rate"]].mean().round(3).to_string())

if __name__ == "__main__":
    main()

