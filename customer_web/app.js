'use strict';
const $=id=>document.getElementById(id), NS='http://www.w3.org/2000/svg';
let current=null,revision=0;
function svg(tag, attrs, parent, value){
  const node=document.createElementNS(NS,tag);
  for(const [k,v] of Object.entries(attrs))node.setAttribute(k,v);
  if(value!==undefined)node.textContent=value;parent.append(node);return node;
}
function cell(tag,parent,s){let n=document.createElement(tag);n.textContent=String(s);parent.append(n);return n;}
function active(){return current?.evaluated[Number($('meter').value||0)];}
function hour(){const v=active()?.observations[Number($('hour').value)];if(v)$('readout').textContent=v[0].slice(0,16).replace('T',' ')+' UTC · Measured '+v[1].toFixed(2)+' kWh · Expected '+v[2].toFixed(2)+' kWh'+(v[3]?' · Flagged':'');}
function render(){
 const d=active();if(!d)return;
 $('scope').textContent=d.from.slice(0,10)+' to '+d.until.slice(0,10)+' (end excluded) · '+d.analysis_hours+' hours observed. Missing hours are not filled in.';
 const p=$('plot'), rows=d.observations;p.replaceChildren();
 const start=Date.parse(d.from), end=Date.parse(d.until), top=Math.max(.01,...rows.flatMap(r=>[r[1],r[2]]))*1.08;
 const x=iso=>58+812*(Date.parse(iso)-start)/(end-start), y=v=>232-198*v/top;
 for(let i=0;i<=4;i++){let v=top*i/4;svg('line',{x1:58,x2:870,y1:y(v),y2:y(v),stroke:'#d7d9d0'},p);svg('text',{x:5,y:y(v)+3,fill:'#51564e','font-size':12},p,v.toPrecision(3));}
 for(let i=0;i<7;i++){let date=new Date(start+i*86400000).toISOString();svg('text',{x:x(date),y:253,fill:'#51564e','font-size':12},p,date.slice(5,10));}
 for(let j of [1,2]){let path='',last=null;for(let r of rows){const time=Date.parse(r[0]);path+=(last!==null&&time-last===3600000?' L':' M')+x(r[0])+','+y(r[j]);last=time;}svg('path',{d:path,fill:'none',stroke:j===1?'#344c38':'#264e67','stroke-width':2,'stroke-dasharray':j===2?'5 4':'none'},p);}
 for(let r of rows){if(r[3])svg('circle',{cx:x(r[0]),cy:y(r[1]),r:3.5,fill:'#9c4426'},p);}
 $('hour').max=rows.length-1;$('hour').value=0;hour();
 const e=$('episodes');e.replaceChildren();
 if(d.episodes.length){for(let v of d.episodes){const tr=cell('tr',e,'');for(let val of [v.start.replace('T',' '),v.end.replace('T',' '),v.hours,v.above_model_kwh])cell('td',tr,val);}}
 else{const c=cell('td',cell('tr',e,''),'No sustained alert in this period.');c.colSpan=4;}
}
let access="",authEpoch=0,idleTimer;
const sso=document.body.dataset.identity==="oidc";
let role="viewer";
const IDLE_MS=15*60*1000;
function keepAwake(){
 if(!access||$('signout').hidden)return;
 clearTimeout(idleTimer);
 idleTimer=setTimeout(()=>{signOut();$('workspace').textContent='Locked after 15 minutes of inactivity.';},IDLE_MS);
}
for(const name of ['keydown','pointerdown','input'])document.addEventListener(name,keepAwake,{passive:true});
window.addEventListener('pagehide',()=>{if(access)lock();});
function clear(reset=true){current=null;revision++;$('report').hidden=true;$('meter').replaceChildren();$('plot').replaceChildren();$('episodes').replaceChildren();$('readout').textContent='';$('scope').textContent='';for(const id of ['meters-count','row-count','review-count'])$(id).textContent='';$('clear').hidden=true;if(reset)$('upload').reset();}
async function request(path, extra={}){
 if(!access)throw Error('Unlock your company workspace first.');
 const t=access;const {headers={},...rest}=extra;
 const r=await fetch(path,{...rest,headers:{...(sso?{}:{Authorization:'Bearer '+t}),...headers},credentials:'same-origin',cache:'no-store',redirect:'error'});
 const d=await r.json();if(r.status===401&&access===t&&!$('signout').hidden){lock();$('workspace').textContent='Access expired or was revoked. Enter a valid key.';}
 if(!r.ok)throw Error(d.error||'The request failed.');return d;
}
function history(d){
 const sel=$('saved');sel.replaceChildren();
 for(const m of d.uploads){const rendered=new Date(m.created*1000).toLocaleString()+' · '+m.rows.toLocaleString()+' readings · expires '+new Date(m.expires*1000).toLocaleDateString();const o=cell('option',sel,rendered);o.value=m.id;}
 $('load').disabled=!d.uploads.length;$('remove').disabled=!d.uploads.length||role!=='owner';
 $('historyNotice').textContent=d.uploads.length?'Open a previous analysis or remove an old upload.':'No saved uploads in this workspace.';
}
function show(d){
 current=d;for(const [j,m] of d.evaluated.entries()){const o=cell('option',$('meter'),m.meter);o.value=j;}
 $('meters-count').textContent=d.evaluated.length;$('row-count').textContent=d.rows.toLocaleString();
 $('review-count').textContent=d.evaluated.length;$('report').hidden=false;$('clear').hidden=false;render();
 $('report').scrollIntoView({behavior:matchMedia("(prefers-reduced-motion: reduce)").matches?"auto":"smooth",block:"start"});
}
function lock(){
 clearTimeout(idleTimer);authEpoch++;access="";clear();$('key').value="";$('workspace').textContent='Locked. No data loaded.';
 $('login').hidden=sso;$('sso').hidden=!sso;$('savedPanel').hidden=true;$('uploadPanel').hidden=true;$('signout').hidden=true;
 $('saved').replaceChildren();$('historyNotice').textContent='';$('submit').disabled=false;
}
function signOut(){
 const active=access;
 lock();
 if(sso&&active){fetch('/api/session/logout',{method:'POST',headers:{'X-SmartGrid-Upload':'1'},credentials:'same-origin',cache:'no-store',keepalive:true}).catch(()=>{});}
}
$('signout').onclick=signOut;
function opened(d){
 role=d.role||'viewer';history(d);
 $('workspace').textContent='Unlocked: '+d.workspace;$('login').hidden=true;$('sso').hidden=true;
 $('savedPanel').hidden=false;$('uploadPanel').hidden=role==='viewer';$('remove').hidden=role!=='owner';
 $('signout').hidden=false;keepAwake();$('notice').textContent='Upload a CSV to create a private saved analysis.';
}
if(sso){
 $('demoHint').hidden=true;$('login').hidden=true;$('sso').hidden=false;
 const denied=new URLSearchParams(location.search).get('signin')==='denied';
 if(denied){
   window.history.replaceState(null,'',location.pathname+'#dashboard');
   $('workspace').textContent='Sign-in needs a granted company account and verified MFA.';
 }else{
   access='session';
   request('/api/uploads').then(opened).catch(()=>{lock();});
 }
}
$('login').onsubmit=async e=>{
 e.preventDefault();const n=++authEpoch;access=$('key').value.trim();$('key').value='';$('workspace').textContent='Checking access…';
 try{const d=await request('/api/uploads');if(n!==authEpoch)return;
 opened(d);}
 catch(e){if(n===authEpoch){access="";$('workspace').textContent=e.message;}}
};
$('meter').onchange=render;$('hour').oninput=hour;
$('clear').onclick=()=>{clear();$('submit').disabled=false;$('notice').textContent='Screen cleared. Saved analyses are still available in your workspace.';};
$('load').onclick=async()=>{
 const n=authEpoch,id=$('saved').value;if(!id)return;clear();
 try{const d=await request('/api/uploads/'+id);if(n===authEpoch){show(d);$('notice').textContent='Opened saved analysis.';}}
 catch(e){if(n===authEpoch)$('notice').textContent=e.message;}
};
$('remove').onclick=async()=>{
 const id=$('saved').value,n=authEpoch;if(!id||!window.confirm('Delete this saved original CSV and its analysis from this workspace?'))return;
 try{await request('/api/uploads/'+id,{method:'DELETE',headers:{'X-SmartGrid-Upload':'1'}});if(n!==authEpoch)return;clear();history(await request('/api/uploads'));$('notice').textContent='Saved analysis deleted.';}
 catch(e){if(n===authEpoch)$('notice').textContent=e.message;}
};
$('upload').addEventListener('submit',async e=>{
 e.preventDefault();let f=$('csv').files[0];if(!f||!access)return;
 clear(false);const n=revision,epoch=authEpoch;
 if(f.size>6000000){$('notice').textContent='Choose a CSV under 6 MB.';return;}
 $('submit').disabled=true;$('notice').textContent='Analyzing and saving meter readings…';
 try{
   const d=await request('/api/analyze',{method:'POST',headers:{'Content-Type':'text/csv','X-SmartGrid-Upload':'1'},body:f});
   if(n!==revision||epoch!==authEpoch)return;show(d);$('csv').value='';
   $('notice').textContent=d.skipped.length?'Analysis saved; '+d.skipped.length+' meter(s) lacked coverage.':'Analysis and original CSV saved to your company workspace.';
   const h=await request('/api/uploads');if(epoch===authEpoch)history(h);
 }catch(e){if(n===revision&&epoch===authEpoch)$('notice').textContent=e.message;}
 finally{if(n===revision&&epoch===authEpoch)$('submit').disabled=false;}
});

