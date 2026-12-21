"""Encrypted daily off-site SQLite snapshots, disabled until explicitly configured."""
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import file_digest
import json
import logging
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time

from .operations import create_backup

BUCKET=re.compile(r"[a-z0-9][a-z0-9-]{4,48}[a-z0-9]")
R2_ACCOUNT=re.compile(r"[a-f0-9]{32}")
RECIPIENT=re.compile(r"age1[023456789acdefghjklmnpqrstuvwxyz]{58}")
MAX_BYTES=250_000_000
INTERVAL=7200

@dataclass(frozen=True)
class BackupConfig:
    bucket:str
    recipient:str
    key_id:str
    app_key:str
    provider:str="b2"
    client_id:str=""
    client_secret:str=""
    account_id:str=""

    @classmethod
    def from_env(cls):
        provider=os.getenv("SMARTGRID_BACKUP_PROVIDER","b2")
        if provider=="drive":
            recipient=os.getenv("SMARTGRID_BACKUP_RECIPIENT","")
            token=os.getenv("SMARTGRID_BACKUP_DRIVE_TOKEN","")
            try:
                value=json.loads(token)
                valid=isinstance(value,dict) and all(isinstance(value.get(k),str) and value[k]
                                                    for k in ("access_token","refresh_token","expiry"))
            except (TypeError,ValueError):
                valid=False
            if not valid or not RECIPIENT.fullmatch(recipient):
                raise ValueError("Drive backup requires approved OAuth and a public recovery recipient.")
            client_id=os.getenv("SMARTGRID_BACKUP_DRIVE_CLIENT_ID","")
            client_secret=os.getenv("SMARTGRID_BACKUP_DRIVE_CLIENT_SECRET","")
            if not client_id.endswith(".apps.googleusercontent.com") or not client_secret:
                raise ValueError("Drive backups require a dedicated OAuth client.")
            return cls("smartgrid-drive-appdata",recipient,"",token,provider,client_id,client_secret)
        if provider=="r2":
            bucket,recipient,key_id,app_key,account_id=(os.getenv("SMARTGRID_BACKUP_"+name,"")
                for name in ("BUCKET","RECIPIENT","KEY_ID","APP_KEY","R2_ACCOUNT_ID"))
            if not (BUCKET.fullmatch(bucket) and RECIPIENT.fullmatch(recipient)
                    and R2_ACCOUNT.fullmatch(account_id) and key_id and app_key):
                raise ValueError("R2 backup requires a dedicated bucket, public recipient and scoped credentials.")
            return cls(bucket,recipient,key_id,app_key,provider,account_id=account_id)
        if provider!="b2":
            raise ValueError("Unknown off-site backup provider.")
        values=[os.getenv("SMARTGRID_BACKUP_"+name,"") for name in ("BUCKET","RECIPIENT","KEY_ID","APP_KEY")]
        if not any(values):
            return None
        if not all(values) or not BUCKET.fullmatch(values[0]) or not RECIPIENT.fullmatch(values[1]):
            raise ValueError("Off-site backup configuration is incomplete or invalid.")
        return cls(*values)

def _call(cmd, env=None):
    # Provider errors may include details; retain only the exit code, never credentials.
    result=subprocess.run(cmd,env=env,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,
                          stderr=subprocess.DEVNULL,timeout=240,check=False)
    if result.returncode:
        raise RuntimeError(f"Backup utility failed (exit {result.returncode}).")

def age_seal(src,dest,recipient):
    if not RECIPIENT.fullmatch(recipient):
        raise ValueError("Invalid age public recipient.")
    _call(["age","--encrypt","--recipient",recipient,"--output",str(dest),str(src)])

def _remote(configuration):
    # Do not pass secrets in command-line arguments and do not inherit other service secrets.
    env={"PATH":os.environ.get("PATH","/usr/bin:/bin")}
    command=["rclone","--config","/dev/null","--retries","2","--low-level-retries","2",
             "--contimeout","15s","--timeout","50s","--transfers","1","--checkers","1"]
    if configuration.provider=="drive":
        env.update(RCLONE_CONFIG_SG_OFFSITE_TYPE="drive",
                   RCLONE_CONFIG_SG_OFFSITE_SCOPE="drive.appfolder",
                   RCLONE_CONFIG_SG_OFFSITE_TOKEN=configuration.app_key,
                   RCLONE_CONFIG_SG_OFFSITE_CLIENT_ID=configuration.client_id,
                   RCLONE_CONFIG_SG_OFFSITE_CLIENT_SECRET=configuration.client_secret)
    elif configuration.provider=="r2":
        if not R2_ACCOUNT.fullmatch(configuration.account_id):
            raise ValueError("Invalid R2 account identifier.")
        env.update(RCLONE_CONFIG_SG_OFFSITE_TYPE="s3",
                   RCLONE_CONFIG_SG_OFFSITE_PROVIDER="Cloudflare",
                   RCLONE_CONFIG_SG_OFFSITE_ENV_AUTH="false",
                   RCLONE_CONFIG_SG_OFFSITE_REGION="auto",
                   RCLONE_CONFIG_SG_OFFSITE_ENDPOINT=f"https://{configuration.account_id}.r2.cloudflarestorage.com",
                   RCLONE_CONFIG_SG_OFFSITE_ACCESS_KEY_ID=configuration.key_id,
                   RCLONE_CONFIG_SG_OFFSITE_SECRET_ACCESS_KEY=configuration.app_key,
                   RCLONE_CONFIG_SG_OFFSITE_NO_CHECK_BUCKET="true",
                   RCLONE_CONFIG_SG_OFFSITE_UPLOAD_CONCURRENCY="1")
    else:
        env.update(RCLONE_CONFIG_SG_OFFSITE_TYPE="b2",
                   RCLONE_CONFIG_SG_OFFSITE_ACCOUNT=configuration.key_id,
                   RCLONE_CONFIG_SG_OFFSITE_KEY=configuration.app_key)
        command+=["--b2-upload-concurrency","1"]
    return command,env

def push_verified(ciphertext,configuration,object_name,scratch):
    prefix="" if configuration.provider=="drive" else f"{configuration.bucket}/"
    remote=f"sg_offsite:{prefix}smartgrid/daily/{object_name}"
    command,env=_remote(configuration)
    _call(command+["copyto","--immutable",str(ciphertext),remote],env)
    returned=Path(scratch)/"roundtrip.age"
    _call(command+["copyto",remote,str(returned)],env)
    with ciphertext.open("rb") as original, returned.open("rb") as copy:
        if file_digest(original,"sha256").digest()!=file_digest(copy,"sha256").digest():
            raise RuntimeError("Off-site backup verification failed.")

def run_once(store,configuration,now=None,upload=push_verified,temp_root=None):
    now=now or datetime.now(timezone.utc)
    day=now.astimezone(timezone.utc).strftime("%Y-%m-%d")
    marker=store.db.parent/"offsite-backup-status.json"
    try:
        state=json.loads(marker.read_text())
    except FileNotFoundError:
        state={}
    if state.get("utc_day")==day and state.get("bucket")==configuration.bucket and (
        state.get("provider","b2")==configuration.provider and
        state.get("account_id","")==configuration.account_id
    ):
        return False

    with tempfile.TemporaryDirectory(prefix="smartgrid-offsite-",dir=temp_root) as temp:
        scratch=Path(temp)
        db=scratch/"snapshot.sqlite"
        cipher=scratch/"snapshot.sqlite.age"
        create_backup(store,db)
        if db.stat().st_size>MAX_BYTES:
            raise RuntimeError("Snapshot exceeds the off-site backup size limit.")
        age_seal(db,cipher,configuration.recipient)
        db.unlink()
        with cipher.open("rb") as h:
            checksum=file_digest(h,"sha256").hexdigest()
        # A repeat uses an independent name; no existing off-site object is ever overwritten.
        name=f"smartgrid-{day}-{checksum[:16]}.sqlite.age"
        upload(cipher,configuration,name,scratch)
        status={"utc_day":day,"bucket":configuration.bucket,"provider":configuration.provider,
                "account_id":configuration.account_id,"object":name,
                "bytes":cipher.stat().st_size,"sha256":checksum}
    with tempfile.NamedTemporaryFile(prefix=".offsite-status-",dir=marker.parent,mode="w",delete=False) as f:
        marker_tmp=Path(f.name)
        json.dump(status,f);f.flush();os.fsync(f.fileno())
    try:
        marker_tmp.replace(marker)
    finally:
        marker_tmp.unlink(missing_ok=True)
    return True

def scheduled(store,configuration,stop):
    while not stop.is_set():
        try:
            if run_once(store,configuration):
                logging.warning("SmartGrid off-site backup uploaded and read-back verification passed.")
        except (OSError,ValueError,RuntimeError,subprocess.SubprocessError):
            logging.error("SmartGrid off-site backup failed. Check storage, key permissions, and capacity.")
        stop.wait(INTERVAL)
