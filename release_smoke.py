"""Opt-in HTTPS release check using only disposable synthetic workspaces."""
from datetime import datetime, timedelta
from http.client import HTTPSConnection
import json
import os
from pathlib import Path
import tempfile
import time
from smartgrid.storage import Store
from smartgrid import operations

def run(host, store):
    def ask(method,path,key=None,raw=None):
        headers={}
        if key is not None:
            headers["Authorization"]="Bearer "+key
        if method in ("POST","DELETE"):
            headers.update({"Origin":"https://"+host,"X-SmartGrid-Upload":"1"})
        if raw is not None:
            headers["Content-Type"]="text/csv"
        conn=HTTPSConnection(host,timeout=12)
        try:
            conn.request(method,path,body=raw,headers=headers)
            response=conn.getresponse()
            return response.status,json.loads(response.read())
        finally:
            conn.close()
    ids=[]
    try:
        for _ in range(36):
            try:
                if ask("GET","/healthz")[0]==200:
                    break
            except (OSError, ValueError):
                pass
            time.sleep(3)
        else:
            raise RuntimeError("HTTPS not ready")
        a,akey=store.new_company("Temporary release check"); ids.append(a)
        b,bkey=store.new_company("Temporary separation check"); ids.append(b)
        assert ask("GET","/api/uploads")[0]==401
        assert ask("GET","/api/uploads",akey)[1]["uploads"]==[]
        start=datetime(2026,1,1)
        rows=["timestamp,meter,kwh"]
        for h in range(42*24):
            dt=start+timedelta(hours=h)
            v=10 if dt.weekday()<5 and 8<=dt.hour<18 else 2
            rows.append(f"{dt.isoformat()}Z,Release Meter,{v+(9 if 961<=h<965 else 0)}")
        status,res=ask("POST","/api/analyze",akey,("\n".join(rows)+"\n").encode())
        assert status==200 and res["rows"]==1008 and len(res["evaluated"][0]["observations"])==168
        assert res["evaluated"][0]["episodes"]
        rid=res["saved"]["id"]
        assert ask("GET","/api/uploads",akey)[1]["uploads"][0]["id"]==rid
        assert ask("GET","/api/uploads/"+rid,akey)[1]["rows"]==1008
        assert ask("GET","/api/uploads/"+rid,bkey)[0]==404
        assert ask("DELETE","/api/uploads/"+rid,akey)[0]==200
        assert ask("GET","/api/uploads",akey)[1]["uploads"]==[]
        logs=operations.recent(store,a)
        assert {"upload.created","upload.opened","upload.deleted"} <= {row["action"] for row in logs}
        key=os.getenv("SMARTGRID_MASTER_KEY")
        if key:
            with tempfile.TemporaryDirectory() as tmp:
                root=Path(tmp)
                sample=Store(root/"source",external_key=key)
                assert not sample.keypath.exists()
                sc,_=sample.new_company("Synthetic recovery test")
                sample_run=sample.save(sc,b"synthetic-recovery",{"rows":1})["id"]
                backup=operations.create_backup(sample,root/"backup.sqlite")
                recovered=operations.restore_new(backup,root/"restore",key)
                assert recovered.load(sc,sample_run,source=True)==b"synthetic-recovery"
            print("SmartGrid external storage key and isolated backup restore PASSED.",flush=True)
    except Exception as exc:
        print("SmartGrid HTTPS release check FAILED: "+type(exc).__name__,flush=True)
        return
    finally:
        if ids:
            with store.connect() as conn:
                for cid in ids:
                    conn.execute("DELETE FROM uploads WHERE company=?", (cid,))
                    conn.execute("DELETE FROM audit_event WHERE tenant=?", (cid,))
                    conn.execute("DELETE FROM companies WHERE id=?", (cid,))
    print("SmartGrid HTTPS release check PASSED: 1008 synthetic readings, chart, alert, saved history, isolation, and cleanup.",flush=True)
