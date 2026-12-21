"""Evaluate alert persistence and healthy-reference coverage; exploratory, not a locked test."""
from argparse import ArgumentParser
from zipfile import ZipFile
from pathlib import Path
import json
import numpy as np
import pandas as pd
from .validate_lab import SEASONS, GROUPS, SensorModel, context, read_run, split_days

POLICIES = (
    ("Original / two intervals",2,False),
    ("Three consecutive intervals",3,False),
    ("Four consecutive intervals",4,False),
    ("Three + reference coverage",3,True),
)

def persistence(index, flags, count):
    values=np.asarray(flags,dtype=bool)
    if len(index)!=len(values) or count<1: raise ValueError("Invalid persistence inputs")
    boundaries=np.asarray(index.to_series().diff().ne(pd.Timedelta(minutes=15)))
    prefix=0
    on=np.zeros(len(values),dtype=bool)
    for i,(flag, restart) in enumerate(zip(values,boundaries)):
        if restart: prefix=0
        prefix=prefix+1 if flag else 0
        on[i]=prefix>=count
    return on

def cases_from(z):
    for season in SEASONS:
        for name in sorted(z.namelist()):
            if not name.startswith("ORNL_RTU/") or not name.endswith(f"_{season}.csv") or Path(name).name.startswith("ERTU_"):
                continue
            label=next((text for p,text in GROUPS.items() if Path(name).stem.startswith(p)),None)
            if label is None: raise ValueError(f"Unrecognized case: {name}")
            yield Path(name).stem, season, label, read_run(z,name)

def main():
    p=ArgumentParser(description=__doc__)
    p.add_argument("--archive",required=True,type=Path)
    p.add_argument("--out",default=Path("results/alert-validation"),type=Path)
    a=p.parse_args()
    with ZipFile(a.archive) as z:
        healthy={s:read_run(z,f"ORNL_RTU/ERTU_{s}.csv") for s in SEASONS}
        faults=list(cases_from(z))
    blocks,split=split_days(healthy)
    train,cal,test=(blocks[s] for s in ("train","calibration","test"))
    fdates={pd.Timestamp(day).normalize() for _,_,_,f in faults for day in f.index}
    if any(set(df.index.normalize()) & fdates for df in blocks.values()):
        raise ValueError("Healthy and fault dates overlap")
    if len(faults)!=48: raise ValueError("Expected all 48 fault runs.")
    model=SensorModel(train)
    def decorate(frame):
        result=frame.copy()
        result["score"]=model.score(frame)["Sensor-aware residual"]
        result["context_distance"]=model.knn.kneighbors(context(frame),return_distance=True)[0][:,-1]
        return result
    cal,test=decorate(cal),decorate(test)
    decorated=[(file,s,g,decorate(f)) for file,s,g,f in faults]
    cutoff=float(np.quantile(cal.score,.90,method="higher"))
    coverage_cutoff=float(np.quantile(cal.context_distance,.99,method="higher"))
    detail=[]; summary=[]
    for label,count,guard in POLICIES:
        ahead=[]
        for (season,date),f in test.groupby(["season",test.index.normalize()],sort=True):
            ahead.append(("healthy",str(date.date()),season,"Healthy",f))
        ahead.extend(("fault",name,s,g,df) for name,s,g,df in decorated)
        for kind,name,season,group,f in ahead:
            covered=f.context_distance.le(coverage_cutoff).to_numpy() if guard else np.ones(len(f),dtype=bool)
            flags=persistence(f.index,f.score.gt(cutoff).to_numpy() & covered,count)
            detail.append({"rule":label,"kind":kind,"case":name,"season":season,"fault_family":group,
                "alerted":bool(flags.any()),"intervals":len(f),"alert_intervals":int(flags.sum()),
                "abstained_intervals":int((~covered).sum())})
        own=[r for r in detail if r["rule"]==label]
        fault=[r for r in own if r["kind"]=="fault"]; normals=[r for r in own if r["kind"]=="healthy"]
        summary.append({"rule":label,"fault_runs_alerted":sum(r["alerted"] for r in fault),"fault_runs":len(fault),
            "healthy_days_alerted":sum(r["alerted"] for r in normals),"healthy_days":len(normals),
            "healthy_interval_alert_rate":sum(r["alert_intervals"] for r in normals)/sum(r["intervals"] for r in normals),
            "healthy_abstention_rate":sum(r["abstained_intervals"] for r in normals)/sum(r["intervals"] for r in normals),
            "fault_abstention_rate":sum(r["abstained_intervals"] for r in fault)/sum(r["intervals"] for r in fault)})
    d=pd.DataFrame(detail);s=pd.DataFrame(summary)
    a.out.mkdir(parents=True,exist_ok=True);d.to_csv(a.out/"cases.csv",index=False);s.to_csv(a.out/"summary.csv",index=False)
    (a.out/"protocol.json").write_text(json.dumps({"mode":"exploratory on the already inspected ORNL holdout",
        "model":"unchanged sensor model","calibration_sensor_cutoff":cutoff,"coverage_cutoff":coverage_cutoff,
        "healthy_days":split,"abstention":"Out of supported conditions is unknown, not healthy."},indent=2))
    print(s.round(3).to_string(index=False))
    print(d.loc[d.kind.eq("healthy"),["rule","case","season","alerted","alert_intervals","abstained_intervals"]].to_string(index=False))

if __name__=="__main__":
    main()

