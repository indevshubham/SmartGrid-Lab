"""Run the research dashboard locally: python dashboard.py."""
from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit
import csv
import gzip
import json
from collections import defaultdict

ROOT = Path(__file__).resolve().parent
PAGE = """<!doctype html><html lang=en><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1">
<title>SmartGrid Lab</title><style>
:root{color-scheme:light;--paper:#f8f7f3;--ink:#262822;--muted:#51564e;--rule:#c8c9be;--fine:#deded5;--olive:#344c38;--mid:#264e67;--rust:#9c4426}
*{box-sizing:border-box}
body{margin:0;background:var(--paper);color:var(--ink);font:15px/1.55 system-ui,sans-serif}
main{max-width:1120px;margin:auto;padding:30px clamp(17px,4vw,48px) 22px}
header{padding:3px 0 23px;border-top:3px solid var(--ink);border-bottom:1px solid var(--rule)}
.eyebrow{font-size:12px;font-weight:650;color:var(--muted);margin-top:14px}
h1,h2{font-family:Georgia,'Times New Roman',serif;font-weight:normal}
h1{font-size:clamp(2.55rem,6vw,4rem);line-height:1.06;margin:14px 0 10px;letter-spacing:-.035em}
h2{margin:0 0 7px;font-size:1.75rem;letter-spacing:-.018em}
p,small{color:var(--muted)} header p{margin:0}
.cards{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));padding:17px 0;border-bottom:1px solid var(--rule)}
article{padding:0 20px;border-left:1px solid var(--fine);line-height:1.3}
article:first-child{padding-left:0;border-left:0}
strong{display:block;font:1.6rem/1.15 Georgia,serif;margin-top:5px;font-variant-numeric:tabular-nums}
small{font-size:.83rem}
.panel{padding:23px 0;border-bottom:1px solid var(--rule)}
.panel p{margin:0 0 13px;max-width:72ch}
label{display:inline-flex;align-items:center;gap:.55rem;margin:3px 20px 7px 0;font-weight:600}
select,input{font:inherit;font-weight:400;background:#fff;color:var(--ink);border:1px solid #90948a;border-radius:0;padding:6px 9px}
:focus-visible{outline:2px solid var(--mid);outline-offset:3px}
svg{display:block;width:100%;height:auto;background:#fcfcf9;border:1px solid var(--fine)}
table{border-collapse:collapse;width:100%;min-width:550px;font-variant-numeric:tabular-nums}
th,td{text-align:left;border-bottom:1px solid var(--fine);padding:9px 10px 9px 0}
th{font-size:.83rem;color:var(--muted);font-weight:650;border-bottom-color:var(--rule)}
tr:last-child td{border-bottom:0}
.scroll{overflow:auto}
a{color:var(--mid);text-decoration-thickness:1px;text-underline-offset:3px}
.legend{display:flex;gap:15px;color:var(--muted);padding:5px 0 9px;font-size:13px;flex-wrap:wrap}
#span{margin:9px 0 0;font-size:13px}
#status[role=alert]{border-left:3px solid var(--rust);padding:8px 11px;margin:15px 0}
footer{padding:20px 0 5px;color:var(--muted);font-size:13px}
.panel>a{display:inline-block;margin-top:10px}
@media(max-width:520px){article{padding:0 9px}.cards{padding:14px 0}strong{font-size:1.36rem}h2{font-size:1.48rem}.panel{padding:18px 0}main{padding-top:17px}}


@keyframes arrive{from{opacity:0;transform:translateY(6px)}to{opacity:1;transform:translateY(0)}}
@keyframes trace-in{from{opacity:.2}to{opacity:1}}
@media(prefers-reduced-motion:no-preference){
  header{animation:arrive .32s ease-out both}
  #body{animation:arrive .38s .06s ease-out both}
  .trace-ink{animation:trace-in .30s ease-out both}
  select,input{transition:border-color .15s ease,background-color .15s ease}
}
select:hover,input:hover{border-color:var(--olive);background-color:#fefefa}
#readout{min-height:2.25rem;margin:0;padding:7px 0;color:var(--muted);font-size:.85rem;font-variant-numeric:tabular-nums}
#readout.actual{color:var(--ink)}
#plot{touch-action:pan-y;cursor:crosshair}


.grid-cover{position:relative;isolation:isolate;overflow:hidden;background:#202a2c;color:#faf8ef;min-height:clamp(390px,69vh,690px);display:grid;align-items:end}
.grid-photo,.grid-cover::after{position:absolute;inset:0;pointer-events:none}
.grid-photo{z-index:-2;background:#202a2c url('/assets/grid-hero.jpg') 54% 50%/cover no-repeat}
.grid-cover::after{content:'';z-index:-1;background:linear-gradient(90deg,rgba(13,20,22,.94) 0%,rgba(15,23,25,.80) 28%,rgba(13,22,23,.23) 68%,rgba(14,21,23,.06) 100%),linear-gradient(0deg,rgba(12,19,20,.55),transparent 65%)}
.grid-cover-inner{margin:0 auto;width:min(100%,1120px);padding:44px clamp(17px,4vw,48px) clamp(42px,8vh,78px)}
.cover-kicker{font-size:.73rem;font-weight:675;letter-spacing:.11em;color:#d8dcce;margin:0 0 12px}
.cover-kicker span{padding:0 .45rem;color:#ebc693}
.grid-cover h1{max-width:12ch;margin:0;line-height:1.04;font-size:clamp(2.8rem,6.75vw,6rem);text-wrap:balance}
.grid-cover p{max-width:32em;color:#f0eee6;margin:15px 0 23px;font-size:clamp(.95rem,1.6vw,1.12rem)}
.cover-link{display:inline-flex;align-items:center;gap:16px;color:#fbf3e1;border-bottom:1px solid #ebc693;padding:3px 0 7px;text-decoration:none;font-weight:650}
.cover-link span{font-size:1.15em;color:#ebc693}
.cover-link:hover{color:#ebc693}
.cover-link:focus-visible{outline-color:#ebc693}
#dashboard{scroll-margin-top:18px}
.study-title{font-size:clamp(2rem,5vw,3.15rem)}
@keyframes city-camera{from{transform:scale(1.085) translateX(-.7%)}to{transform:scale(1.015) translateX(0)}}
@media(prefers-reduced-motion:no-preference){
  html{scroll-behavior:smooth}
  .grid-photo{animation:city-camera 4s cubic-bezier(.15,.65,.3,1) both;transform-origin:65% 55%}
  .grid-cover-inner{animation:arrive .65s .08s ease-out both}
  .cover-link span{transition:transform .2s ease}
  .cover-link:hover span{transform:translateY(3px)}
}
@media(max-width:620px){
 .grid-cover{min-height:465px}
 .grid-photo{background-position:61% center}
 .grid-cover::after{background:linear-gradient(0deg,rgba(12,19,21,.97),rgba(12,19,21,.56) 52%,rgba(12,19,21,.13) 100%)}
 .grid-cover h1{font-size:clamp(2.6rem,10.5vw,3.8rem)} .wide-break{display:none}
}



#validation details{padding:12px 0;border-top:1px solid var(--fine)}
#validation details summary{font-weight:650;cursor:pointer;margin-bottom:6px;color:var(--olive)}
#validation details summary:hover{color:var(--mid)}
#validation .verdict{display:inline;font:inherit;font-weight:680;color:var(--olive);margin:0}
#validation .scroll+.scroll{margin-top:10px}


</style><section class=grid-cover aria-labelledby=cover-title>
  <div class=grid-photo aria-hidden=true></div>
  <div class=grid-cover-inner>
    <div class=cover-kicker>SMARTGRID LAB <span aria-hidden=true>/</span> BUILDING ENERGY STUDY</div>
    <h1 id=cover-title>Where does the<br class=wide-break> extra energy go?</h1>
    <p>See when a building uses more electricity than its usual pattern would suggest.</p>
    <a class=cover-link href="#dashboard">Explore the data <span aria-hidden=true>↓</span></a>
  </div>
</section>
<main id=dashboard tabindex=-1><header><div class=eyebrow>Building energy study · July–December 2017</div><h2 class=study-title>SmartGrid Lab</h2><p>Hourly electricity readings compared with what each building normally uses.</p></header>
<div id=status aria-live=polite>Loading evaluated meter data…</div><div id=body hidden><div id=cards class=cards></div>
<section class=panel><h2>Electricity use by meter</h2>
<label>Meter <select id=meter></select></label><label>Window start <input type=date id=day></label>
<div class=legend><span style=color:#344c38>━ Measured</span><span style=color:#264e67>┄ Expected</span><span style=color:#9c4426>● Flagged hour</span></div>
<p id=readout role=status aria-live=off>Hover, tap or use the arrow keys to inspect an hour.</p><svg id=plot viewBox="0 0 900 270" tabindex=0 role=group aria-label="Hourly electricity use in kilowatt-hours" aria-describedby=readout></svg><p id=span></p></section>
<section class=panel><h2>How the detectors compare</h2><p>Scores are averaged across meters. Extra demand was added for this test; these are not confirmed equipment faults. The alert rate uses the original readings.</p>
<div class=scroll><table><thead><tr><th>Method</th><th>Avg precision</th><th>Point recall</th><th>Event recall</th><th>Real alert rate</th></tr></thead><tbody id=metrics></tbody></table></div></section>
<section class=panel><h2>Periods of higher-than-expected use</h2><p>Only runs of three or more flagged hours are listed. Excess kWh is measured against expected use; it is not verified savings.</p>
<div class=scroll><table><thead><tr><th>Start</th><th>End</th><th>Hours</th><th>Above model (kWh)</th></tr></thead><tbody id=episodes></tbody></table></div>
<a href="/alerts.csv" download>Download all method alerts (CSV)</a></section>
<section id=validation class=panel hidden><h2>Validation beyond building meters</h2>
<p><strong class=verdict>Useful for review, not for automatic fault decisions.</strong> This section uses separate rooftop-unit data from <a href="https://faultdetection.lbl.gov/dataset/rtu/">Berkeley Lab</a>. It is not the injected-load benchmark above.</p>
<details open><summary>Field readings · two rooftop units</summary>
<p>Equipment power alone did not consistently distinguish labeled fault periods. A period label does not prove the fault was active in every hour.</p>
<div class=scroll><table><thead><tr><th>Fault</th><th>Rule</th><th>ROC AUC</th><th>Fault-period hours flagged</th><th>Healthy hours flagged</th></tr></thead><tbody id=fieldRows></tbody></table></div></details>
<details open><summary>Physical lab · 48 fault runs</summary>
<p>The sensor-aware detector considers power, airflow and temperatures. A run is flagged after two consecutive alert intervals.</p>
<div class=scroll><table><thead><tr><th>Rule</th><th>Fault runs detected</th><th>Healthy days alerted</th><th>Healthy intervals flagged</th></tr></thead><tbody id=labRows></tbody></table></div></details>
<details><summary>False-alert experiments</summary>
<p>These are exploratory checks on the same lab runs. A stricter rule reduced alert frequency but did not reliably reduce alert days without losing fault detections. The seasonal runs are a separate calibration experiment.</p>
<div class=scroll><table><thead><tr><th>Rule</th><th>Fault runs detected</th><th>Healthy days alerted</th><th>Healthy intervals flagged</th></tr></thead><tbody id=alertRows></tbody></table></div>
<div class=scroll><table><thead><tr><th>Seasonal rule</th><th>Fault runs detected</th><th>Healthy days alerted</th><th>Healthy intervals flagged</th></tr></thead><tbody id=seasonRows></tbody></table></div></details>
</section>
</div>
<footer>Source: <a href=https://doi.org/10.1038/s41597-020-00712-x>Building Data Genome Project 2</a>. Review anomalies with site operators before acting.</footer></main>
<script>
const $=x=>document.getElementById(x), val=x=>Number(x), pct=x=>(100*x).toFixed(1)+'%';
const NS='http://www.w3.org/2000/svg';let data;
function el(tag,attrs,parent,text){const x=tag.startsWith('svg:')?document.createElementNS(NS,tag.slice(4)):document.createElement(tag);Object.entries(attrs||{}).forEach(([k,v])=>x.setAttribute(k,v));if(text!==undefined)x.textContent=text;parent.append(x);return x}
function table(node,rows){node.replaceChildren();rows.forEach(r=>{let tr=el('tr',{},node);r.forEach(v=>el('td',{},tr,v))})}
function display(){let rows=data.meters[$('meter').value], date=$('day').value;if(!date)return;
 const start=Date.parse(date+'T00:00:00Z'), show=rows.filter(r=>{let t=Date.parse(r[0]+'Z');return t>=start&&t<start+7*864e5});
 $('span').textContent=show.length?show.length+' hourly readings in this seven-day window. Missing hours are not interpolated.':'No readings in this date window.';
 let p=$('plot'), readout=$('readout');
 const hint='Hover, tap or use the arrow keys to inspect an hour.';
 p.replaceChildren(); readout.textContent=hint;readout.classList.remove('actual');readout.setAttribute('aria-live','off');
 for(let event of ['onpointermove','onpointerdown','onpointerleave','onkeydown','onblur'])p[event]=null;
 if(!show.length){readout.textContent='No hourly data in this window.';return;}
 let top=Math.max(1,...show.flatMap(r=>[r[1],r[2]]))*1.06;
 const x=r=>58+(Date.parse(r[0]+'Z')-start)/(7*864e5)*817,y=v=>230-v/top*199;
 for(let i=0;i<=4;i++){let j=230-i*49.75;el('svg:line',{x1:58,x2:875,y1:j,y2:j,stroke:'#dbddd4'},p);el('svg:text',{x:4,y:j+4,fill:'#51564e','font-size':12},p,(top*i/4).toFixed(0));}
 for(let i=0;i<7;i++){let d=new Date(start+i*864e5);el('svg:text',{x:58+i*817/7,y:252,fill:'#51564e','font-size':12},p,d.toISOString().slice(5,10));}
 let traces=el("svg:g",{"class":"trace-ink"},p);
 for(let j of [1,2]){let path='',prev=null;for(let r of show){let time=Date.parse(r[0]+'Z');path+=(prev!==null&&time-prev===36e5?' L':' M')+x(r)+','+y(r[j]);prev=time}el('svg:path',{d:path,fill:'none',stroke:j===1?'#344c38':'#264e67','stroke-width':j===1?2:1.7,'stroke-dasharray':j===2?'5 4':'none'},traces)}
 for(let r of show.filter(r=>r[3])){let c=el('svg:circle',{cx:x(r),cy:y(r[1]),r:3,fill:'#9c4426'},p);el('svg:title',{},c,r[0]+' · '+r[1]+' kWh')}

 const marker=el('svg:g',{'visibility':'hidden','aria-hidden':'true','pointer-events':'none'},p);
 const guide=el('svg:line',{y1:30,y2:230,stroke:'#788174','stroke-width':1,'stroke-dasharray':'3 3'},marker);
 const dots=['#344c38','#264e67'].map(fill=>el('svg:circle',{r:4,fill,stroke:'#fff','stroke-width':1.4},marker));
 let active=-1;
 function showHour(i, announce=false){
   const r=show[i], cx=x(r); if(!r)return;
   if(active!==i){
     active=i; guide.setAttribute('x1',cx); guide.setAttribute('x2',cx);
     dots.forEach((d,j)=>{d.setAttribute('cx',cx);d.setAttribute('cy',y(r[j+1]));});
     readout.setAttribute('aria-live',announce?'polite':'off');
     readout.textContent=r[0].slice(0,16).replace('T',' ')+'  ·  Measured '+r[1].toFixed(1)+' kWh  ·  Expected '+r[2].toFixed(1)+' kWh'+(r[3]?'  ·  Flagged':'');
   }
   marker.setAttribute('visibility','visible');readout.classList.add('actual');
 }
 function moveHour(e){
   const matrix=p.getScreenCTM();if(!matrix)return;
   const cursor=new DOMPoint(e.clientX,e.clientY).matrixTransform(matrix.inverse());
   if(cursor.x<55||cursor.x>879||cursor.y<20||cursor.y>235){hideHour();return}
   let best=0;for(let i=1;i<show.length;i++)if(Math.abs(x(show[i])-cursor.x)<Math.abs(x(show[best])-cursor.x))best=i;
   showHour(best);
 }
 function hideHour(){
   active=-1;marker.setAttribute('visibility','hidden');readout.setAttribute('aria-live','off');
   readout.textContent=hint;readout.classList.remove('actual');
 }
 p.onpointermove=moveHour;p.onpointerdown=moveHour;p.onpointerleave=hideHour;p.onblur=hideHour;
 p.onkeydown=e=>{
   if(!['ArrowLeft','ArrowRight','Home','End'].includes(e.key))return;
   e.preventDefault();
   showHour(e.key==='Home'?0:e.key==='End'?show.length-1:Math.max(0,Math.min(show.length-1,active+(e.key==='ArrowRight'?1:-1))),true);
 };
 let events=data.events.filter(e=>e.meter===$('meter').value).sort((a,b)=>val(b.above_model_kwh)-val(a.above_model_kwh)).slice(0,12);
 table($('episodes'),events.length?events.map(e=>[e.start.replace('T',' '),e.end.replace('T',' '),e.hours,val(e.above_model_kwh).toFixed(1)]):[['No sustained alerts','','','']]);
}

function validation(d){
 let v=d.validation;if(!v||!v.field.length||!v.lab.length)return;
 $('validation').hidden=false;
 table($('fieldRows'),v.field.filter(r=>r.scope==='all valid hours').map(r=>[r.fault,r.method,r.roc_auc?val(r.roc_auc).toFixed(3):'—',pct(r.fault_case_hour_alert_rate),pct(r.healthy_alert_rate)]));
 table($('labRows'),v.lab.map(r=>[r.method,r.case_hits+'/'+r.cases,r.healthy_days_with_two_consecutive_alerts+'/'+r.healthy_days,pct(r.healthy_interval_alert_rate)]));
 function alertRows(list){return list.map(r=>[r.rule,r.fault_runs_alerted+'/'+r.fault_runs,r.healthy_days_alerted+'/'+r.healthy_days,pct(r.healthy_interval_alert_rate)])}
 table($('alertRows'),alertRows(v.alert));table($('seasonRows'),alertRows(v.season));
}


fetch('/api/results').then(async r=>{let j=await r.json();if(!r.ok)throw Error(j.error);return j;}).then(d=>{data=d;validation(d);let m=$('meter');Object.keys(d.meters).forEach(k=>el('option',{value:k},m,k));
 let sample=d.meters[m.value];$('day').min=sample[0][0].slice(0,10);$('day').max=sample.at(-1)[0].slice(0,10);$('day').value=$('day').min;
 [['Meters',Object.keys(d.meters).length],['Held-out readings',Object.values(d.meters).reduce((n,r)=>n+r.length,0).toLocaleString()],['Sustained alerts',d.events.length]].forEach(([k,v])=>{let c=el('article',{},$('cards'));el('small',{},c,k);el('strong',{},c,v)});
 table($('metrics'),d.metrics.map(r=>[r.method,val(r.average_precision).toFixed(3),pct(r.recall),pct(r.event_recall),pct(r.real_alert_rate)]));
 m.onchange=()=>{let r=d.meters[m.value];$('day').min=r[0][0].slice(0,10);$('day').max=r.at(-1)[0].slice(0,10);$('day').value=$('day').min;display()};$('day').onchange=display;
 $('status').hidden=true;$('body').hidden=false;display();
}).catch(e=>{$('status').setAttribute('role','alert');$('status').textContent=e.message;});
</script></html>"""

def results(base):
    with (base/"metrics.csv").open() as file:
        scores = list(csv.DictReader(file))
    with (base/"alerts.csv").open() as file:
        events = [row for row in csv.DictReader(file) if row["method"]=="ML expected load"]
    metrics = []
    for method in dict.fromkeys(r["method"] for r in scores):
        group = [r for r in scores if r["method"] == method]
        metrics.append({"method":method, **{k:sum(float(r[k]) for r in group)/len(group)
            for k in ("average_precision","recall","event_recall","real_alert_rate")}})
    readings = defaultdict(list)
    with gzip.open(base/"observations.csv.gz","rt") as file:
        for row in csv.DictReader(file):
            readings[row["meter"]].append([row["timestamp"].replace(" ","T"),
                round(float(row["kwh"]),3),round(float(row["expected_kwh"]),3),row["ml_alert"]=="True"])
    def optional_csv(relative):
        path=base/relative
        if not path.is_file():
            return []
        with path.open() as stream:
            return list(csv.DictReader(stream))
    validation={
        "field":optional_csv("field-validation/metrics.csv"),
        "lab":optional_csv("lab-validation/summary.csv"),
        "alert":optional_csv("alert-validation/summary.csv"),
        "season":optional_csv("seasonal-calibration/summary.csv"),
    }
    return {"meters":readings,"events":events,"metrics":metrics,"validation":validation}

def main():
    parser = ArgumentParser()
    parser.add_argument("--port", type=int, default=8772)
    parser.add_argument("--results", type=Path, default=ROOT/"results")
    opts = parser.parse_args()
    try:
        payload = json.dumps(results(opts.results), allow_nan=False).encode()
        alerts = (opts.results/"alerts.csv").read_bytes()
        failure = None
    except FileNotFoundError:
        failure = json.dumps({"error":"No evaluation outputs yet. Follow the README commands to run evaluation, then restart the dashboard."}).encode()
    photo = ROOT / "assets" / "grid-hero.jpg"
    hero_asset = photo.read_bytes() if photo.is_file() else None
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            path = urlsplit(self.path).path
            if path == "/":
                code, typ, data = 200,"text/html; charset=utf-8",PAGE.encode()
            elif path == "/assets/grid-hero.jpg" and hero_asset:
                code, typ, data = 200,"image/jpeg",hero_asset
            elif path == "/api/results":
                code, typ, data = (503,"application/json",failure) if failure else (200,"application/json",payload)
            elif path == "/alerts.csv" and not failure:
                code, typ, data = 200,"text/csv; charset=utf-8",alerts
            else:
                code, typ, data = 404,"text/plain",b"Not found"
            self.send_response(code)
            self.send_header("Content-Type",typ)
            self.send_header("Content-Length",str(len(data)))
            self.send_header("X-Content-Type-Options","nosniff")
            self.end_headers()
            self.wfile.write(data)
    print(f"SmartGrid Lab: http://127.0.0.1:{opts.port}", flush=True)
    with ThreadingHTTPServer(("127.0.0.1",opts.port),Handler) as server:
        server.serve_forever()

if __name__ == "__main__":
    main()

