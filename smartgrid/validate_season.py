"""Exploratory seasonal normal-day alert calibration; hold out the second normal day."""
from argparse import ArgumentParser
from pathlib import Path
from zipfile import ZipFile
import json
import numpy as np
import pandas as pd
from .validate_lab import SEASONS, SensorModel
from .validate_alerts import cases_from, persistence
from .validate_lab import read_run

def pairs(frame, values):
    good=np.asarray(frame.index.to_series().diff().eq(pd.Timedelta(minutes=15)))[1:]
    return np.minimum(values[:-1],values[1:])[good]

def main():
    p=ArgumentParser(description=__doc__)
    p.add_argument("--archive",required=True,type=Path)
    p.add_argument("--out",default=Path("results/seasonal-calibration"),type=Path)
    a=p.parse_args()
    with ZipFile(a.archive) as z:
        healthy={s:read_run(z,f"ORNL_RTU/ERTU_{s}.csv") for s in SEASONS}
        faults=list(cases_from(z))
    fall=healthy["Fall_2020"]
    days=fall.index.normalize().unique().sort_values()
    train=fall.loc[fall.index.normalize().isin(days[:4])]
    model=SensorModel(train)
    cal_by={};test_by={}
    for season,f in healthy.items():
        d=f.index.normalize().unique().sort_values()
        c, h=(d[4:6],d[6:]) if season=="Fall_2020" else (d[:1],d[1:])
        cal_by[season]=f.loc[f.index.normalize().isin(c)]
        test_by[season]=f.loc[f.index.normalize().isin(h)]
    def scores(f): return model.score(f)["Sensor-aware residual"]
    def fitted(f, q): return float(np.quantile(pairs(f,scores(f)),q,method="higher"))
    def checked(f):
        return not set(f.index.normalize()).intersection(fday)
    fday={pd.Timestamp(d).normalize() for _,_,_,f in faults for d in f.index}
    if not checked(train) or not all(checked(f) for f in (*cal_by.values(),*test_by.values())):
        raise ValueError("Fault cases overlap healthy dates.")
    if len(faults)!=48: raise ValueError("Missing documented fault cases.")
    all_cases=[("healthy",str(d.date()),s,"Healthy",f) for s,h in test_by.items() for d,f in h.groupby(h.index.normalize())]
    all_cases.extend(("fault",key,s,g,f) for key,s,g,f in faults)
    params = {
       "Pooled Fall reference":{s:fitted(cal_by["Fall_2020"],.95) for s in SEASONS},
       "Seasonal reference (95th pct)":{s:fitted(f,.95) for s,f in cal_by.items()},
       "Seasonal reference (max clean run)":{s:fitted(f,1.) for s,f in cal_by.items()},
    }
    table=[]; detail=[]
    for name,thresholds in params.items():
        for kind,key,s,group,f in all_cases:
            hit=persistence(f.index,scores(f)>thresholds[s],2)
            detail.append({"rule":name,"site":"ORNL","case":key,"season":s,"type":kind,
                "fault_family":group,"alerted":bool(hit.any()),"intervals":len(hit),"alert_intervals":int(hit.sum())})
        own=[r for r in detail if r["rule"]==name]
        norm=[r for r in own if r["type"]=="healthy"]
        faults_=[r for r in own if r["type"]=="fault"]
        table.append({"rule":name,"healthy_days_alerted":sum(r["alerted"] for r in norm),"healthy_days":len(norm),
          "fault_runs_alerted":sum(r["alerted"] for r in faults_),"fault_runs":len(faults_),
          "healthy_interval_alert_rate":sum(r["alert_intervals"] for r in norm)/sum(r["intervals"] for r in norm)})
    a.out.mkdir(parents=True,exist_ok=True)
    pd.DataFrame(table).to_csv(a.out/"summary.csv",index=False)
    pd.DataFrame(detail).to_csv(a.out/"cases.csv",index=False)
    (a.out/"protocol.json").write_text(json.dumps({"limits":"Exploratory on previously inspected ORNL test, one to two healthy calibration days per season; do not claim generalization.",
       "healthy_training_days":[str(t.date()) for t in train.index.normalize().unique()],
       "calibration_days":{s:[str(t.date()) for t in f.index.normalize().unique()] for s,f in cal_by.items()},
       "score_cutoffs":params},indent=2))
    print(pd.DataFrame(table).round(3).to_string(index=False))

if __name__=="__main__":
    main()

