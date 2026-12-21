"""Retrospective external validation using LBNL field-measured rooftop units."""
from argparse import ArgumentParser
from pathlib import Path
from hashlib import file_digest
from zipfile import ZipFile
import json
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import average_precision_score, roc_auc_score

SOURCE = "https://fdddata.lbl.gov/data/Simulated_LBNL_FDD_Data_Sets_RTU/LBNL_FDD_Data_Sets_RTU_all_3.zip"
SITES = {
    "Site 1": ("Site1_Unfaulted.csv", "Site1_Staging_Fault.csv", "Compressor staging"),
    "Site 2": ("Site2_Unfaulted.csv", "Site2_Undercharged40.csv", "Refrigerant undercharge"),
}
INPUT = ["Datetime","RTU_TOT_WATT","RTU_OA_TEMP"]
TARGET_ALERT_RATE = .02

def hourly(z, name):
    with z.open("Field RTU/" + name) as f:
        x = pd.read_csv(f,usecols=INPUT)
    x["Datetime"] = pd.to_datetime(x["Datetime"],format="%Y-%m-%d %H:%M:%S",errors="raise")
    if x.Datetime.duplicated().any():
        # Duplicates are observations of the same minute, not additional coverage.
        x = x.groupby("Datetime",as_index=False)[INPUT[1:]].mean()
    if not x.Datetime.eq(x.Datetime.dt.floor("min")).all():
        raise ValueError("Expected data at exact minute boundaries.")
    valid = (x.RTU_TOT_WATT.ge(0) & np.isfinite(x.RTU_TOT_WATT)
             & x.RTU_OA_TEMP.between(-30,55) & np.isfinite(x.RTU_OA_TEMP))
    h = (x.loc[valid].set_index("Datetime").sort_index().resample("h")
         .agg(kw=("RTU_TOT_WATT","mean"), outside_c=("RTU_OA_TEMP","mean"),
              minutes=("RTU_TOT_WATT","count")))
    # Mean sampled power, not integrated kWh. No missing intervals interpolated.
    h = h[h.minutes.ge(55)].copy()
    h["kw"] /= 1000
    return h

def split_healthy(normal):
    dates = normal.index.normalize().unique().sort_values()
    if len(dates) < 25:
        raise ValueError("Too few healthy days for a chronological three-way split.")
    cal_start, test_start = dates[int(len(dates)*.60)], dates[int(len(dates)*.80)]
    return (normal.loc[normal.index < cal_start].copy(),
            normal.loc[(normal.index >= cal_start) & (normal.index < test_start)].copy(),
            normal.loc[normal.index >= test_start].copy())

def features(f):
    h, w = f.index.hour, f.index.dayofweek
    return np.column_stack([h,w,w>=5,np.sin(2*np.pi*h/24),np.cos(2*np.pi*h/24),f.outside_c])

def window(x):
    return {"from":x.index.min().isoformat(), "through":x.index.max().isoformat(),
            "hours":len(x), "days":int(x.index.normalize().nunique())}

def select_metrics(y, score, alarm, mask):
    y, score, alarm = y[mask], score[mask], alarm[mask]
    normal, fault = ~y, y
    base = float(y.mean()) if len(y) else None
    return {"n":len(y), "normal_hours":int(normal.sum()),"fault_case_hours":int(fault.sum()),
            "fault_prevalence":base,
            "average_precision":float(average_precision_score(y,score)) if normal.any() and fault.any() else None,
            "roc_auc":float(roc_auc_score(y,score)) if normal.any() and fault.any() else None,
            "healthy_alert_rate":float(alarm[normal].mean()) if normal.any() else None,
            "fault_case_hour_alert_rate":float(alarm[fault].mean()) if fault.any() else None}

def evaluate(normal, fault, name, fault_name):
    train, cal, hold = split_healthy(normal)
    if train.index.intersection(fault.index).size or hold.index.intersection(fault.index).size or cal.index.intersection(fault.index).size:
        raise ValueError("Field archive mixes labels for the same hour.")
    scale = max(float(train.kw.quantile(.75)), .05)
    model = HistGradientBoostingRegressor(loss="quantile",quantile=.50,learning_rate=.08,
              max_iter=140,max_leaf_nodes=24,min_samples_leaf=16,l2_regularization=1,random_state=37)
    model.fit(features(train),train.kw/scale)
    def contextual(f):
        predicted = np.clip(model.predict(features(f)),0,None)*scale
        return f.kw.to_numpy(),predicted
    raw_cal, pred_cal = contextual(cal)
    test = pd.concat([hold.assign(fault=False),fault.assign(fault=True)]).sort_index()
    raw, predicted = contextual(test)
    labels = test.fault.to_numpy(dtype=bool)
    lo, hi = max(train.outside_c.min(),cal.outside_c.min()), min(train.outside_c.max(),cal.outside_c.max())
    support = test.outside_c.between(lo,hi).to_numpy()
    rows=[]
    for method, c, v in [("Fixed high-power",raw_cal,raw),
      ("Contextual high residual",raw_cal-pred_cal,raw-predicted),
      ("Contextual absolute residual",abs(raw_cal-pred_cal),abs(raw-predicted))]:
        cutoff = float(np.quantile(c,1-TARGET_ALERT_RATE,method="higher"))
        alarm = v>cutoff
        for scope,keep in [("all valid hours",np.ones(len(test),dtype=bool)),("overlapping temperature",support)]:
            rows.append({"site":name,"fault":fault_name,"method":method,"scope":scope,"cutoff_kw":cutoff,
                "calibration_alert_rate":float((c>cutoff).mean()),**select_metrics(labels,v,alarm,keep)})
    return rows,{"site":name,"fault":fault_name,"train_healthy":window(train),"calibration_healthy":window(cal),
       "test_healthy":window(hold),"test_fault":window(fault),"common_train_cal_temp_range_c":[float(lo),float(hi)],
       "healthy_test_in_range":float(support[~labels].mean()),"fault_test_in_range":float(support[labels].mean()),
       "fault_period_predates_training":bool(fault.index.max()<train.index.min())}

def main():
    p=ArgumentParser(description=__doc__);p.add_argument("--archive",required=True,type=Path)
    p.add_argument("--out",default=Path("results/field-validation"),type=Path);a=p.parse_args()
    results=[]; counts=[]
    with ZipFile(a.archive) as z:
        for name,(normal,failed,fault_type) in SITES.items():
            rows,info=evaluate(hourly(z,normal),hourly(z,failed),name,fault_type)
            results.extend(rows);counts.append(info)
    a.out.mkdir(parents=True,exist_ok=True)
    frame=pd.DataFrame(results);frame.to_csv(a.out/"metrics.csv",index=False)
    with a.archive.open("rb") as f:
        fingerprint=file_digest(f,"sha256").hexdigest()
    manifest={"source":SOURCE,"dataset_doi":"10.25984/1881324","archive_sha256":fingerprint,"sites":counts,
        "limits":["Retrospective baseline; fault records predate the healthy training period.",
          "File-level labels mark a condition period, not whether a component fault was active each hour.",
          "Dates, weather and operating changes can confound the separation.",
          "No plant fault guarantee or estimated energy savings."]}
    (a.out/"manifest.json").write_text(json.dumps(manifest,indent=2))
    print(frame.loc[frame.scope.eq("all valid hours"),[
       "site","method","normal_hours","fault_case_hours","roc_auc","healthy_alert_rate","fault_case_hour_alert_rate"]].round(3).to_string(index=False))

if __name__ == "__main__":
    main()

