"""Evaluate a sensor-aware detector on held-out ORNL physical experiment days."""
from argparse import ArgumentParser
from hashlib import file_digest
from pathlib import Path
from zipfile import ZipFile
import json
import re
import numpy as np
import pandas as pd
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.neighbors import NearestNeighbors

SEASONS=("Fall_2020","Spring_2021","Summer_2021","Winter_2022")
GROUPS={"Inc_Eco_SP":"Economizer setpoint","OA_damper_stuck":"Outdoor-air damper","SA_temp_bias":"Supply-temperature bias"}
CHANNELS=("total_kw","fan_kw","airflow_cfm","return_supply_delta_f","mixed_return_delta_f")
MINUTES=("Datetime","OCCU_MOD","HVAC_TOT_WATT","RTU_SA_FAN_WATT","RTU_SA_FLOW",
         "RTU_SA_TEMP","RTU_RA_TEMP","RTU_MA_TEMP","RTU_OA_TEMP")
ALERT_RATE=.10

def read_run(z, name):
    with z.open(name) as f:
        m=pd.read_csv(f,usecols=MINUTES,na_values=["NAN"])
    m["Datetime"]=pd.to_datetime(m.Datetime,format="%Y-%m-%d %H:%M:%S",errors="raise")
    if m.Datetime.duplicated().any() or not m.Datetime.eq(m.Datetime.dt.floor("min")).all():
        raise ValueError(f"{name}: duplicate or non-minute timestamps")
    for key in MINUTES[1:]:
        m[key]=pd.to_numeric(m[key],errors="coerce")
    m=m.loc[m.OCCU_MOD.eq(1)].copy()
    m=m.loc[m[["RTU_SA_TEMP","RTU_RA_TEMP","RTU_MA_TEMP","RTU_OA_TEMP"]].apply(lambda x:x.between(-60,160)).all(axis=1)]
    m=m.loc[m[["HVAC_TOT_WATT","RTU_SA_FAN_WATT","RTU_SA_FLOW"]].ge(0).all(axis=1)]
    m=pd.DataFrame({"time":m.Datetime,"outside_f":m.RTU_OA_TEMP,"total_kw":m.HVAC_TOT_WATT/1000,
         "fan_kw":m.RTU_SA_FAN_WATT/1000,"airflow_cfm":m.RTU_SA_FLOW,
         "return_supply_delta_f":m.RTU_RA_TEMP-m.RTU_SA_TEMP,"mixed_return_delta_f":m.RTU_MA_TEMP-m.RTU_RA_TEMP})
    m=m.set_index("time").sort_index().replace([np.inf,-np.inf],np.nan).dropna()
    b=m.resample("15min").median()
    b["minutes"]=m.outside_f.resample("15min").count()
    return b.loc[b.minutes.ge(12)].copy()

def split_days(healthy):
    buckets={"train":[],"calibration":[],"test":[]}
    summary={}
    for season,f in healthy.items():
        days=f.index.normalize().unique().sort_values()
        if season=="Fall_2020":
            if len(days)<8: raise ValueError("Eight valid Fall healthy dates are required.")
            groups=(days[:4],days[4:6],days[6:])
        else:
            if len(days)<2: raise ValueError(f"{season} needs two healthy dates.")
            groups=(days[:1],[],days[1:])
        summary[season]={}
        for tag, d in zip(buckets,groups):
            block=f.loc[f.index.normalize().isin(d)].assign(season=season)
            buckets[tag].append(block)
            summary[season][tag]=[pd.Timestamp(i).date().isoformat() for i in d]
    return {tag:pd.concat(v) for tag,v in buckets.items()},summary

def context(f):
    hour=f.index.hour+f.index.minute/60
    # Distances roughly weight an outdoor temperature change of 8 F like one hour.
    return np.column_stack([f.outside_f/8,np.sin(hour*2*np.pi/24)*3.8,np.cos(hour*2*np.pi/24)*3.8])

class SensorModel:
    def __init__(self, normal, neighbors=9):
        if len(normal)<neighbors: raise ValueError("Not enough normal intervals.")
        v=normal.loc[:,CHANNELS]
        self.scale=np.maximum((v.quantile(.75)-v.quantile(.25)).to_numpy(),[.20,.06,80.,1.,.75])
        self.v=v.to_numpy()
        self.knn=NearestNeighbors(n_neighbors=neighbors).fit(context(normal))

    def score(self,f):
        refs=self.knn.kneighbors(context(f),return_distance=False)
        expected=np.median(self.v[refs],axis=1)
        signed=(f.loc[:,CHANNELS].to_numpy()-expected)/self.scale
        high=np.maximum(signed[:,0],0)
        absolute=abs(signed[:,0])
        multi=np.sort(abs(signed),axis=1)[:,-2:].mean(axis=1)
        return {"Fixed high power":f.total_kw.to_numpy(),"Contextual high power":high,
                "Contextual absolute power":absolute,"Sensor-aware residual":multi}

def evaluate(z):
    matched={}
    cases=[]
    for season in SEASONS:
        base=f"ORNL_RTU/ERTU_{season}.csv"
        matched[season]=read_run(z,base)
        names=sorted(n for n in z.namelist() if n.startswith("ORNL_RTU/") and n.endswith(f"_{season}.csv") and n!=base)
        for name in names:
            stem=Path(name).stem
            group=next((label for p,label in GROUPS.items() if stem.startswith(p)),None)
            if group is None: raise ValueError(f"Unknown fault family or filename: {name}")
            data=read_run(z,name)
            if len(data):
                cases.append((stem,season,group,data))
    if len(cases)!=48: raise ValueError(f"Expected 48 complete fault cases, found {len(cases)}")
    blocks, split=split_days(matched)
    fault_dates={pd.Timestamp(d).normalize() for _,_,_,data in cases for d in data.index}
    if any(set(block.index.normalize()).intersection(fault_dates) for block in blocks.values()):
        raise ValueError("Found overlap between healthy and fault case dates.")
    model=SensorModel(blocks["train"])
    normal=blocks["test"]
    nominal_scores=model.score(blocks["calibration"])
    test_normal=model.score(normal)
    case_scores=[model.score(data) for _,_,_,data in cases]
    thresholds={m:float(np.quantile(v,1-ALERT_RATE,method="higher")) for m,v in nominal_scores.items()}
    case_rows=[]; comparisons=[]
    for method,threshold in thresholds.items():
        nflag=test_normal[method]>threshold
        for (case,season,group,frame),score in zip(cases,case_scores):
            flagged=score[method]>threshold
            # Run-level hit requires two consecutive 15-minute alerts with no gap.
            contiguous=np.asarray(frame.index.to_series().diff().eq(pd.Timedelta(minutes=15)))
            hit=bool(np.any(flagged[1:] & flagged[:-1] & contiguous[1:]))
            case_rows.append({"method":method,"case":case,"season":season,"fault_family":group,
                "eligible_intervals":len(frame),"interval_alert_rate":float(flagged.mean()),"case_detected":hit})
        pos=np.concatenate([score[method] for score in case_scores])
        truth=np.r_[np.zeros(len(nflag),dtype=int),np.ones(len(pos),dtype=int)]
        scores=np.r_[test_normal[method],pos]
        own=[r for r in case_rows if r["method"]==method]
        normal_days=normal.assign(flag=nflag).groupby([normal.season,normal.index.normalize()]).flag.apply(
            lambda x: bool(np.any(x.to_numpy()[1:] & x.to_numpy()[:-1] &
                 np.asarray(x.index.to_series().diff().eq(pd.Timedelta(minutes=15)))[1:])))
        comparisons.append({"method":method,"threshold":threshold,"calibration_interval_alert_rate":float((nominal_scores[method]>threshold).mean()),
           "healthy_intervals":len(nflag),"fault_intervals":len(pos),"healthy_days":len(normal_days),
           "healthy_days_with_two_consecutive_alerts":int(normal_days.sum()),
           "healthy_interval_alert_rate":float(nflag.mean()),"case_hits":sum(r["case_detected"] for r in own),
           "cases":len(own),"roc_auc":float(roc_auc_score(truth,scores)),
           "average_precision":float(average_precision_score(truth,scores))})
    return pd.DataFrame(comparisons),pd.DataFrame(case_rows),split

def main():
    parser=ArgumentParser(description=__doc__)
    parser.add_argument("--archive",required=True,type=Path)
    parser.add_argument("--out",default=Path("results/lab-validation"),type=Path)
    opts=parser.parse_args()
    with ZipFile(opts.archive) as z:
        summary,cases,split=evaluate(z)
    opts.out.mkdir(parents=True,exist_ok=True)
    summary.to_csv(opts.out/"summary.csv",index=False);cases.to_csv(opts.out/"cases.csv",index=False)
    with opts.archive.open("rb") as f: sha=file_digest(f,"sha256").hexdigest()
    (opts.out/"protocol.json").write_text(json.dumps({"archive_sha256":sha,"dataset_doi":"10.25984/1881324",
       "calibration_target":ALERT_RATE,"input":list(MINUTES),"healthy_days":split,"test_cases":48,
       "measurement_scope":"ORNL physical lab; occupied quarter-hours, not grid-level deployment."},indent=2))
    print(summary.round(3).to_string(index=False))
    print(cases.groupby(["method","fault_family"]).case_detected.sum().unstack().to_string())
if __name__=="__main__":
    main()

