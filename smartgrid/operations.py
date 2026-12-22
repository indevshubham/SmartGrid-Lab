"""Tenant-scoped security events and private SQLite backup/restore operations."""
from argparse import ArgumentParser
import os
from pathlib import Path
import sqlite3
import time

EVENTS=frozenset({
    "session.start","session.end","session.denied","account.add","account.revoke",
    "upload.created","upload.opened","upload.deleted","audit.viewed",
    "workspace.created","invite.created","invite.revoked","invite.accepted","account.role",
})
AUDIT_DAYS=90

def initialize(store):
    with store.connect() as c:
        c.executescript("""
          CREATE TABLE IF NOT EXISTS audit_event (
             seq INTEGER PRIMARY KEY, at INTEGER NOT NULL, tenant TEXT NOT NULL,
             actor TEXT NOT NULL, action TEXT NOT NULL, object_id TEXT
          );
          CREATE INDEX IF NOT EXISTS audit_tenant ON audit_event(tenant,seq);
          CREATE INDEX IF NOT EXISTS audit_time ON audit_event(at);
        """)

def write(conn, tenant, actor, event, target=None, now=None):
    if event not in EVENTS:
        raise ValueError("Unknown audit event")
    if not tenant or not actor or len(tenant)>64 or len(actor)>64 or (target and len(target)>128):
        raise ValueError("Invalid audit identifiers")
    conn.execute("INSERT INTO audit_event(at,tenant,actor,action,object_id) VALUES(?,?,?,?,?)",
                 (int(time.time()) if now is None else int(now),tenant,actor,event,target))

def record(store,tenant,actor,event,target=None):
    with store.connect() as c:
        write(c,tenant,actor,event,target)

def recent(store,tenant,limit=100):
    if not 1<=limit<=200:
        raise ValueError("Limit must be 1–200")
    with store.connect() as c:
        rows=c.execute("SELECT at,actor,action,object_id FROM audit_event WHERE tenant=? ORDER BY seq DESC LIMIT ?",(tenant,limit)).fetchall()
    return [dict(zip(("time","actor","action","object_id"),row)) for row in rows]

def purge(store,now=None):
    cutoff=(int(time.time()) if now is None else int(now))-AUDIT_DAYS*86400
    with store.connect() as c:
        return c.execute("DELETE FROM audit_event WHERE at<?",(cutoff,)).rowcount

def _snapshot(source,dest,strip_sessions=False):
    source,dest=Path(source),Path(dest)
    if not source.is_file() or source.is_symlink() or source.resolve()==dest.resolve():
        raise ValueError("A real source and a separate destination are required.")
    parent=dest.parent
    if parent.is_symlink() or parent.stat().st_uid!=os.getuid() or parent.stat().st_mode&0o077:
        raise ValueError("Backup destination must be a private directory (0700).")
    fd=os.open(dest,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600)
    os.close(fd)
    try:
        with sqlite3.connect(source.absolute().as_uri()+"?mode=ro",uri=True) as live:
            with sqlite3.connect(dest) as out:
                out.execute("PRAGMA secure_delete=ON")
                live.backup(out)
                if strip_sessions:
                    tables={r[0] for r in out.execute("SELECT name FROM sqlite_master WHERE type='table'")}
                    for table in ("user_session","oidc_pending","onboarding_session","tenant_invite"):
                        if table in tables:
                            out.execute("DELETE FROM "+table)
                if out.execute("PRAGMA integrity_check").fetchone()!=("ok",):
                    raise RuntimeError("Backup integrity check failed")
    except BaseException:
        dest.unlink(missing_ok=True)
        raise
    return dest

def create_backup(store,dest):
    return _snapshot(store.db,dest,strip_sessions=True)

def restore_new(source,root,external_key):
    from .storage import Store, prepare_private
    if not external_key:
        raise ValueError("Restore requires the original external encryption key.")
    root=Path(root)
    prepare_private(root)
    if any(root.iterdir()):
        raise FileExistsError("Restore requires an empty directory.")
    db=_snapshot(source,root/"uploads.sqlite3",strip_sessions=True)
    try:
        return Store(root,external_key=external_key)
    except BaseException:
        db.unlink(missing_ok=True)
        raise

def main():
    from .storage import Store
    parser=ArgumentParser(description="Create a private backup or verify a restore in an empty directory.")
    op=parser.add_subparsers(dest="op",required=True)
    backup=op.add_parser("backup");backup.add_argument("state_dir");backup.add_argument("destination")
    restore=op.add_parser("restore");restore.add_argument("backup");restore.add_argument("empty_dir")
    p=parser.parse_args()
    key=os.getenv("SMARTGRID_MASTER_KEY")
    if not key:
        parser.error("SMARTGRID_MASTER_KEY is required; never include it in the backup.")
    if p.op=="backup":
        create_backup(Store(p.state_dir,external_key=key),p.destination)
        print("Private backup written; active sessions were excluded.")
    else:
        restore_new(p.backup,p.empty_dir,key)
        print("Restore verified in the separate directory. The live database was not changed.")

if __name__=="__main__":
    main()
