"""Analyze a company's hourly meter CSV without using example or benchmark data."""
from io import BytesIO
import csv
import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from threadpoolctl import threadpool_limits
from .evaluate import episodes

MAX_BYTES=6_000_000
MAX_ROWS=120_000
MAX_METERS=12
COLUMNS=["timestamp","meter","kwh"]

class UploadError(ValueError):
    pass

def parse_upload(raw):
    if not raw or len(raw)>MAX_BYTES:
        raise UploadError("Choose a nonempty CSV under 6 MB.")
    try:
        text=raw.decode("utf-8-sig")
        bins=csv.reader(text.splitlines()[:1],strict=True)
        header=next(bins)
        if not all(header.count(col)==1 for col in COLUMNS):
            raise UploadError("Use these column names exactly once: timestamp, meter, kwh.")
        frame=pd.read_csv(BytesIO(raw),encoding="utf-8-sig",dtype="string",usecols=COLUMNS,nrows=MAX_ROWS+1)
        if not 1<=len(frame)<=MAX_ROWS:
            raise UploadError("Include between 1 and 120,000 data rows.")
        frame["meter"]=frame.meter.str.strip()
        if frame.meter.isna().any() or frame.meter.eq("").any() or frame.meter.str.len().max()>80:
            raise UploadError("Every row needs a meter ID between 1 and 80 characters.")
        if frame.meter.nunique()>MAX_METERS:
            raise UploadError("Analyze no more than 12 meters per upload.")
        stamp=frame.timestamp.str.strip()
        if stamp.isna().any() or not stamp.str.fullmatch(r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?(?:Z|[+-]\d{2}:\d{2})?").all():
            raise UploadError("Use ISO timestamps like 2026-01-01T00:00:00Z.")
        frame["timestamp"]=pd.to_datetime(stamp,format="mixed",utc=True,errors="raise").dt.tz_convert(None)
        frame["kwh"]=pd.to_numeric(frame.kwh,errors="raise").astype(float)
    except UploadError:
        raise
    except (ValueError,UnicodeError,StopIteration,OverflowError,csv.Error,pd.errors.ParserError):
        raise UploadError("This file could not be read as a valid UTF-8 hourly meter CSV.") from None
    if not np.isfinite(frame.kwh).all() or frame.kwh.lt(0).any() or frame.kwh.gt(1e9).any():
        raise UploadError("kwh must contain finite, nonnegative hourly energy readings.")
    if not frame.timestamp.eq(frame.timestamp.dt.floor("h")).all():
        raise UploadError("Readings must start on the hour. Use hourly kWh, not cumulative meter totals.")
    if frame.duplicated(["meter","timestamp"]).any():
        raise UploadError("There are duplicate timestamps for a meter. Keep one reading per meter and hour.")
    return frame.sort_values(["meter","timestamp"])

def calendar(t):
    h=t.dt.hour.to_numpy(); w=t.dt.dayofweek.to_numpy()
    return np.column_stack([h,w,w>=5,h>=20,h<=5,np.sin(h*np.pi/12),np.cos(h*np.pi/12)])

def check_window(frame,start,end):
    hours=int((end-start)/pd.Timedelta(hours=1))
    return len(frame)>=.80*hours

def meter_report(meter, frame):
    end=frame.timestamp.max().normalize()+pd.Timedelta(days=1)
    recent=end-pd.Timedelta(days=7); cal_start=recent-pd.Timedelta(days=7)
    baseline=cal_start-pd.Timedelta(days=28)
    x=frame.loc[frame.timestamp.ge(baseline)&frame.timestamp.lt(cal_start)]
    c=frame.loc[frame.timestamp.ge(cal_start)&frame.timestamp.lt(recent)]
    t=frame.loc[frame.timestamp.ge(recent)&frame.timestamp.lt(end)].copy()
    if frame.timestamp.min()>baseline or not all(check_window(rows,a,b)
         for rows,a,b in [(x,baseline,cal_start),(c,cal_start,recent),(t,recent,end)]):
        return None
    scale=max(float(x.kwh.quantile(.75)),.01)
    model=HistGradientBoostingRegressor(loss="quantile",quantile=.5,max_iter=110,max_leaf_nodes=20,
             min_samples_leaf=24,learning_rate=.08,l2_regularization=1,random_state=37)
    def key(f):
        return f.timestamp.dt.hour + 24 * f.timestamp.dt.dayofweek.ge(5).astype(int)
    schedule=x.kwh.groupby(key(x)).median()
    hour_only=x.kwh.groupby(x.timestamp.dt.hour).median()
    def base(f):
        return key(f).map(schedule).fillna(f.timestamp.dt.hour.map(hour_only)).fillna(float(x.kwh.median())).to_numpy()
    model.fit(calendar(x.timestamp),(x.kwh.to_numpy()-base(x))/scale)
    def expected(f):
        return np.maximum(base(f)+model.predict(calendar(f.timestamp))*scale,0)
    cutoff=max(0,float(np.quantile(c.kwh.to_numpy()-expected(c),.98,method="higher")))
    fitted=expected(t)
    delta=t.kwh.to_numpy()-fitted
    flags=delta>cutoff
    t["excess_kwh"]=np.maximum(delta,0)
    e=episodes(t,flags,str(meter),"Contextual high load")
    return {"meter":str(meter),"from":recent.isoformat()+"Z","until":end.isoformat()+"Z",
        "baseline_from":baseline.isoformat()+"Z","baseline_until":cal_start.isoformat()+"Z",
        "calibrated_hours":len(c),"analysis_hours":len(t),"threshold_kwh":round(cutoff,4),
        "observations":[[d.isoformat()+"Z",round(float(y),4),round(float(p),4),bool(b)]
           for d,y,p,b in zip(t.timestamp,t.kwh,fitted,flags)],"episodes":e}

def analyze(raw):
    frame=parse_upload(raw)
    evaluated,skipped=[],[]
    with threadpool_limits(limits=2):
        for meter,m in frame.groupby("meter",sort=True):
            report=meter_report(meter,m)
            if report is None: skipped.append(str(meter))
            else: evaluated.append(report)
    if not evaluated:
        raise UploadError("Not enough history: include 42 calendar days per meter and at least 80% of hourly readings in each time block.")
    return {"evaluated":evaluated,"skipped":skipped,"rows":len(frame)}

