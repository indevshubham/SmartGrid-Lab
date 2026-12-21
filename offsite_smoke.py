"""Synthetic-only, opt-in check of the real container encryption and recovery tools."""
from base64 import b64encode
from hashlib import file_digest
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile

from smartgrid.offsite import BackupConfig, run_once
from smartgrid.operations import restore_new
from smartgrid.storage import Store

def run():
    try:
        with tempfile.TemporaryDirectory(prefix="smartgrid-offsite-drill-") as t:
            path=Path(t)
            identity=path/"recovery.identity"
            subprocess.run(["age-keygen","-o",str(identity)],check=True,capture_output=True,timeout=15)
            recipient=subprocess.check_output(["age-keygen","-y",str(identity)],timeout=15,text=True).strip()
            data_key=b64encode(secrets.token_bytes(32)).decode()
            source=Store(path/"source",external_key=data_key)
            tenant,_=source.new_company("Synthetic Backup Drill")
            test=b"synthetic off-site recovery proof"
            rid=source.save(tenant,test,{"rows":1})["id"]
            sample=path/"encrypted.age"
            def sink(cipher,config,name,scratch):
                assert name.endswith(".sqlite.age")
                shutil.copyfile(cipher,sample)
                assert test not in sample.read_bytes()
                with cipher.open("rb") as original,sample.open("rb") as received:
                    assert file_digest(original,"sha256").digest()==file_digest(received,"sha256").digest()
            config=BackupConfig("synthetic-test",recipient,"test-not-used","test-not-used")
            assert run_once(source,config,upload=sink)
            assert not run_once(source,config,upload=sink)
            plain=path/"decrypted.sqlite"
            subprocess.run(["age","--decrypt","--identity",str(identity),"--output",str(plain),str(sample)],
                           check=True,capture_output=True,timeout=20)
            recovered=restore_new(plain,path/"restore",data_key)
            assert recovered.load(tenant,rid,source=True)==test
            assert "rclone" in subprocess.check_output(["rclone","version"],timeout=15,text=True).lower()
        print("SmartGrid backup drill PASSED: whole-file encryption, read-back digest, separate restore, daily deduplication.",flush=True)
    except Exception as e:
        print("SmartGrid backup drill FAILED: "+type(e).__name__,flush=True)
