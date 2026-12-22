"""Private SQLite storage for the local SmartGrid company preview."""
from argparse import ArgumentParser
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path
import base64
import json
import os
import re
import secrets
import sqlite3
import time
import uuid
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

STATE = Path.home() / "Library/Application Support/SmartGridLab"
TOKEN = re.compile(r"sg_[A-Za-z0-9_-]{43}")
UUID = re.compile(r"[a-f0-9]{32}")
LABEL = re.compile(r"[A-Za-z0-9][A-Za-z0-9().,_ &’'-]{0,79}")
MAX_UPLOADS = 50
MAX_TOTAL = 100_000_000
MAX_SERVICE_BYTES = 180_000_000
MAX_KEY_DAYS = 90

class StorageFull(RuntimeError):
    pass

def prepare_private(path):
    path.mkdir(mode=0o700,parents=True,exist_ok=True)
    if path.is_symlink() or path.stat().st_uid != os.getuid() or path.stat().st_mode & 0o077:
        raise RuntimeError("SmartGrid state folder must be private to the current user, without symlinks.")

def private_file(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_uid!=os.getuid() or path.stat().st_mode&0o077:
        raise RuntimeError("Unexpected permissions on a SmartGrid state file.")

class Store:
    def __init__(self,root=STATE,retention_days=30,external_key=None):
        if not 1<=retention_days<=90:
            raise ValueError("Retention must be between 1 and 90 days.")
        root=Path(root)
        prepare_private(root)
        self.db=root/"uploads.sqlite3"
        self.keypath=root/"encryption.key"
        self.retention=retention_days*86400
        if external_key is not None:
            try:
                key=base64.b64decode(external_key,validate=True)
                if len(key)!=32:
                    raise ValueError
            except (ValueError,TypeError) as e:
                raise ValueError("The external database key must encode exactly 32 bytes.") from e
        else:
            if not self.keypath.exists():
                if self.db.exists():
                    raise RuntimeError("Existing encrypted database requires its original key.")
                fd=os.open(self.keypath,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
                with os.fdopen(fd,"wb") as f:
                    f.write(AESGCM.generate_key(bit_length=256))
                    f.flush();os.fsync(f.fileno())
            private_file(self.keypath)
            key=self.keypath.read_bytes()
        self.cipher=AESGCM(key)
        if not self.db.exists():
            fd=os.open(self.db,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
            os.close(fd)
        private_file(self.db)
        with self.connect() as conn:
            conn.executescript("""
              CREATE TABLE IF NOT EXISTS companies(
                id TEXT PRIMARY KEY, label TEXT NOT NULL, token_hash BLOB UNIQUE NOT NULL,
                active INTEGER NOT NULL DEFAULT 1 CHECK(active IN (0, 1))
              );
              CREATE TABLE IF NOT EXISTS uploads(
                id TEXT PRIMARY KEY, company TEXT NOT NULL REFERENCES companies(id),
                created INTEGER NOT NULL, expiry INTEGER NOT NULL, rows INTEGER NOT NULL,
                raw_cipher BLOB NOT NULL, result_cipher BLOB NOT NULL
              );
              CREATE INDEX IF NOT EXISTS company_recent ON uploads(company, created DESC);
              CREATE INDEX IF NOT EXISTS expires ON uploads(expiry);
            """)

        with self.connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            columns={r[1] for r in conn.execute("PRAGMA table_info(companies)")}
            if "key_expires" not in columns:
                conn.execute("ALTER TABLE companies ADD COLUMN key_expires INTEGER")
                conn.execute("UPDATE companies SET key_expires=?", (int(time.time())+30*86400,))

            conn.execute("CREATE TABLE IF NOT EXISTS key_guard(id INTEGER PRIMARY KEY CHECK(id=1), proof BLOB NOT NULL)")
            existing=conn.execute("SELECT proof FROM key_guard WHERE id=1").fetchone()
            if existing:
                try:
                    if self.open(existing[0],"system","key","guard")!=b"SmartGrid storage key":
                        raise ValueError("Wrong database key")
                except Exception as e:
                    raise RuntimeError("Database cannot open with configured key.") from e
            else:
                if external_key is not None and conn.execute("SELECT 1 FROM uploads LIMIT 1").fetchone():
                    raise RuntimeError("Existing encrypted uploads require a controlled key migration.")
                conn.execute("INSERT INTO key_guard VALUES(1,?)",(self.seal(b"SmartGrid storage key","system","key","guard"),))

    @contextmanager
    def connect(self):
        f=sqlite3.connect(self.db,timeout=5)
        try:
            f.execute("PRAGMA foreign_keys=ON")
            f.execute("PRAGMA secure_delete=ON")
            with f: yield f
        finally:
            f.close()

    @staticmethod
    def key_expiry(days, now=None):
        if not isinstance(days,int) or not 1<=days<=MAX_KEY_DAYS:
            raise ValueError("Key lifetime must be 1–90 days.")
        return (int(time.time()) if now is None else int(now))+days*86400

    def new_company(self,label,days=30,now=None):
        if not LABEL.fullmatch(label):
            raise ValueError("Use 1–80 letters, numbers or common punctuation in the workspace name.")
        token="sg_"+secrets.token_urlsafe(32)
        cid=uuid.uuid4().hex
        with self.connect() as c:
            c.execute("INSERT INTO companies(id,label,token_hash,key_expires) VALUES (?,?,?,?)",
                (cid,label,sha256(token.encode()).digest(),self.key_expiry(days,now)))
        return cid,token

    def rotate(self,cid,days=30,now=None):
        if not UUID.fullmatch(cid):
            return None
        token="sg_"+secrets.token_urlsafe(32)
        with self.connect() as c:
            changed=c.execute("UPDATE companies SET token_hash=?,key_expires=? WHERE id=? AND active=1",
                       (sha256(token.encode()).digest(),self.key_expiry(days,now),cid)).rowcount
        return token if changed else None

    def authenticate(self,token,now=None):
        if not TOKEN.fullmatch(token):
            return None
        now=int(time.time()) if now is None else int(now)
        with self.connect() as c:
            result=c.execute("SELECT id,label FROM companies WHERE token_hash=? AND active=1 AND key_expires>?",
                      (sha256(token.encode()).digest(),now)).fetchone()
        return {"id":result[0],"label":result[1]} if result else None

    def revoke(self,cid):
        if not UUID.fullmatch(cid):
            raise ValueError("Invalid company ID.")
        with self.connect() as c:
            return c.execute("UPDATE companies SET active=0 WHERE id=? AND active=1",(cid,)).rowcount==1

    def purged(self,now=None):
        now=int(time.time()) if now is None else int(now)
        with self.connect() as c:
            return c.execute("DELETE FROM uploads WHERE expiry<=?",(now,)).rowcount

    @staticmethod
    def aad(company,run,field):
        return f"smartgrid:1:{company}:{run}:{field}".encode()

    def seal(self,plaintext,company,run,field):
        nonce=os.urandom(12)
        return nonce+self.cipher.encrypt(nonce,plaintext,self.aad(company,run,field))

    def open(self,ciphertext,company,run,field):
        return self.cipher.decrypt(ciphertext[:12],ciphertext[12:],self.aad(company,run,field))

    def authorize_mutation(self,conn,tenant,actor,session_proof,roles):
        if actor is None or actor=="demo":
            return
        if not isinstance(session_proof,bytes) or len(session_proof)!=32:
            raise PermissionError("A current named session is required.")
        row=conn.execute("""SELECT u.role FROM named_user u JOIN user_session s ON s.user_id=u.id
            WHERE u.id=? AND u.tenant=? AND u.active=1 AND s.sid=? AND s.expires>? AND s.last_seen>?""",
            (actor,tenant,session_proof,int(time.time()),int(time.time())-900)).fetchone()
        if not row or row[0] not in roles:
            raise PermissionError("Your role or session is no longer authorized.")

    def save(self,company,raw,result,now=None,actor=None,session_proof=None):
        now=int(time.time()) if now is None else int(now)
        until=now+self.retention
        rid=uuid.uuid4().hex
        event=json.dumps(result,allow_nan=False,separators=(",",":")).encode()
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            if not c.execute("SELECT 1 FROM companies WHERE id=? AND active=1",(company,)).fetchone():
                raise PermissionError("Workspace is no longer active.")
            self.authorize_mutation(c,company,actor,session_proof,{"owner","analyst"})
            c.execute("DELETE FROM uploads WHERE company=? AND expiry<=?",(company,now))
            count,total=c.execute("SELECT COUNT(*),COALESCE(SUM(length(raw_cipher)+length(result_cipher)),0) FROM uploads WHERE company=?",(company,)).fetchone()
            if count>=MAX_UPLOADS or total+len(raw)+len(event)+56>MAX_TOTAL:
                raise StorageFull("Workspace storage limit reached. Remove an older analysis before uploading.")
            used=c.execute("SELECT COALESCE(SUM(length(raw_cipher)+length(result_cipher)),0) FROM uploads").fetchone()[0]
            if used+len(raw)+len(event)+56>MAX_SERVICE_BYTES:
                raise StorageFull("Shared storage limit reached. Ask your administrator for help.")
            c.execute("INSERT INTO uploads VALUES (?,?,?,?,?,?,?)",
                (rid,company,now,until,int(result["rows"]),self.seal(raw,company,rid,"csv"),self.seal(event,company,rid,"result")))
            if actor:
                from .operations import write
                write(c,company,actor,"upload.created",rid)
        return {"id":rid,"created":now,"expires":until,"rows":int(result["rows"])}

    def history(self,company,now=None):
        now=int(time.time()) if now is None else int(now)
        with self.connect() as c:
            rows=c.execute("SELECT id,created,expiry,rows FROM uploads WHERE company=? AND expiry>? ORDER BY created DESC,id DESC LIMIT ?",
                 (company,now,MAX_UPLOADS)).fetchall()
        return [dict(zip(("id","created","expires","rows"),v)) for v in rows]

    def load(self,company,rid,now=None,source=False):
        now=int(time.time()) if now is None else int(now)
        if not UUID.fullmatch(rid):
            return None
        column="raw_cipher" if source else "result_cipher"
        with self.connect() as c:
            found=c.execute(f"SELECT {column} FROM uploads WHERE company=? AND id=? AND expiry>?",
                 (company,rid,now)).fetchone()
        if not found:
            return None
        plain=self.open(found[0],company,rid,"csv" if source else "result")
        return plain if source else json.loads(plain)

    def delete(self,company,rid,actor=None,session_proof=None):
        if not UUID.fullmatch(rid):
            return False
        with self.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            self.authorize_mutation(c,company,actor,session_proof,{"owner"})
            okay=c.execute("DELETE FROM uploads WHERE company=? AND id=? AND EXISTS (SELECT 1 FROM companies WHERE id=? AND active=1)",(company,rid,company)).rowcount==1
            if okay and actor:
                from .operations import write
                write(c,company,actor,"upload.deleted",rid)
            return okay

def main():
    p=ArgumentParser(description="Configure the local SmartGrid workspace database.")
    p.add_argument("--state-dir",type=Path,default=STATE)
    sub=p.add_subparsers(dest="operation",required=True)
    put=sub.add_parser("create-company");put.add_argument("label");put.add_argument("--days",type=int,default=30)
    rotate=sub.add_parser("rotate-company-key");rotate.add_argument("company_id");rotate.add_argument("--days",type=int,default=30)
    drop=sub.add_parser("revoke-company");drop.add_argument("company_id")
    sub.add_parser("purge-expired")
    a=p.parse_args()
    store=Store(a.state_dir,external_key=os.getenv("SMARTGRID_MASTER_KEY"))
    try:
        if a.operation=="create-company":
            cid,token=store.new_company(a.label,a.days)
            print(f"Company ID: {cid}\nAccess key (shown once; keep private): {token}")
        elif a.operation=="rotate-company-key":
            token=store.rotate(a.company_id,a.days)
            print(f"New access key (shown once; keep private): {token}" if token else "No active workspace with that ID.")
        elif a.operation=="revoke-company":
            print("Access revoked." if store.revoke(a.company_id) else "No active workspace with that ID.")
        else:
            print(f"Purged {store.purged()} expired analyses.")
    except ValueError as e:
        p.error(str(e))

if __name__=="__main__":
    main()

