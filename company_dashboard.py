"""SmartGrid customer workspace. No test data or research paths are served."""
from argparse import ArgumentParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import BoundedSemaphore, Event, Lock, Semaphore, Thread
from urllib.parse import parse_qs, urlsplit
from http.cookies import SimpleCookie, CookieError
from collections import OrderedDict
from time import monotonic
import ipaddress
import logging
import json
import os
import re
from smartgrid.customer import analyze, UploadError, MAX_BYTES
from smartgrid.storage import STATE, Store, StorageFull, UUID
from smartgrid.operations import initialize, purge, recent, record

ROOT=Path(__file__).resolve().parent
NORMAL_SESSIONS=Semaphore(1)
ASSETS={"/":("index.html","text/html; charset=utf-8"),
         "/app.js":("app.js","text/javascript; charset=utf-8"),
         "/styles.css":("styles.css","text/css; charset=utf-8")}

class RateLimit:
    """Bounded, thread-safe rolling token bucket for one service replica."""
    def __init__(self, capacity, period, max_keys=4096, clock=monotonic):
        self.capacity, self.period = capacity, period
        self.max_keys, self.clock = max_keys, clock
        self.entries, self.guard = OrderedDict(), Lock()

    def take(self, key):
        with self.guard:
            now=self.clock()
            cutoff=now-self.period
            while self.entries and next(iter(self.entries.values()))[1]<=cutoff:
                self.entries.popitem(last=False)
            if key not in self.entries and len(self.entries)>=self.max_keys:
                return False
            old, at=self.entries.pop(key,(self.capacity,now))
            available=min(self.capacity,old+(now-at)*self.capacity/self.period)
            allowed=available>=1
            self.entries[key]=(available-int(allowed),now)
            return allowed

def handler_for(port, store, public_host=None, identity=None, identity_preview=False):
    initialize(store)
    hosts={public_host} if public_host else {f"127.0.0.1:{port}",f"localhost:{port}"}
    origins={("https://" if public_host else "http://")+h for h in hosts}

    sign_in_limit=RateLimit(8,60)
    api_limit=RateLimit(120,60)
    failed_limit=RateLimit(8,60)
    write_limit=RateLimit(10,60)
    upload_limit=RateLimit(4,60)
    upload_global=RateLimit(16,60)

    class Handler(BaseHTTPRequestHandler):
        server_version="SmartGrid"
        sys_version=""
        timeout=15
        def log_message(self, *_):
            pass
        def reply(self,code,media,content,extra=()):
            try:
                self.send_response(code)
                self.send_header("Content-Type",media)
                self.send_header("Content-Length",str(len(content)))
                self.send_header("Cache-Control","no-store, max-age=0")
                self.send_header("Permissions-Policy","camera=(), microphone=(), geolocation=(), payment=(), usb=()")
                self.send_header("X-Frame-Options","DENY")
                self.send_header("Cross-Origin-Resource-Policy","same-origin")
                self.send_header("Cross-Origin-Opener-Policy","same-origin")
                if public_host:
                    self.send_header("Strict-Transport-Security","max-age=31536000")
                if code==429:
                    self.send_header("Retry-After","60")
                self.send_header("X-Content-Type-Options","nosniff")
                self.send_header("Referrer-Policy","no-referrer")
                self.send_header("Content-Security-Policy","default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; connect-src 'self'; font-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'; object-src 'none'")
                for key,value in extra:
                    self.send_header(key,value)
                self.end_headers()
                self.wfile.write(content)
            except (BrokenPipeError,ConnectionResetError):
                return
        def json_reply(self,code,data):
            self.reply(code,"application/json",json.dumps(data,allow_nan=False).encode("utf-8"))
        def single(self,field):
            values=self.headers.get_all(field,[])
            return values[0] if len(values)==1 else None
        def allowed_host(self):
            return self.single("Host") in hosts
        def client(self):
            # Railway provides X-Real-IP for public requests. Never use a user-provided
            # forwarding chain; per-workspace and global upload budgets also apply.
            address=self.single("X-Real-IP") if public_host else None
            try:
                ip=ipaddress.ip_address(address or self.client_address[0])
                return str(ipaddress.ip_network((ip,64),strict=False)) if ip.version==6 else str(ip)
            except ValueError:
                return "unknown"
        def account(self):
            if not self.allowed_host() or self.single("Sec-Fetch-Site")=="cross-site":
                self.json_reply(403,{"error":"Open the SmartGrid workspace directly."});return None
            client=self.client()
            if not api_limit.take(client):
                self.json_reply(429,{"error":"Too many requests. Wait a minute and try again."});return None
            raw_session=self.cookie("__Host-sgrid_session") if identity else None
            value=identity.session(raw_session) if identity else None
            if value:
                from smartgrid.identity import digest
                value["session_proof"]=digest(raw_session)
            if not value and (not identity or identity_preview):
                auth=self.single("Authorization") or ""
                value=store.authenticate(auth[7:]) if auth.startswith("Bearer ") and len(auth)==53 else None
                if value:
                    value.update(role="owner",actor="demo")
            if not value:
                if not failed_limit.take(client):
                    self.json_reply(429,{"error":"Too many failed access attempts. Wait a minute and try again."})
                else:
                    self.json_reply(401,{"error":"Sign in with your company account." if identity and not identity_preview else "Enter a valid, unexpired company access key."})
            return value
        def cookie(self,name):
            jar=SimpleCookie()
            try:
                jar.load(self.single("Cookie") or "")
            except CookieError:
                return None
            return jar[name].value if name in jar else None
        def redirect(self,target,cookies=()):
            self.reply(303,"text/plain; charset=utf-8",b"",[("Location",target),*(("Set-Cookie",c) for c in cookies)])
        def set_cookie(self,name,value,age):
            return f"{name}={value}; Path=/; Secure; HttpOnly; SameSite=Lax; Max-Age={age}"
        def action(self,account,roles):
            if account["role"] in roles:
                return True
            self.json_reply(403,{"error":"Your workspace role does not allow this action."})
            return False
        def sign_in(self,p):
            pending="__Host-sgrid_pending"
            if p=="/auth/start":
                if not sign_in_limit.take(self.client()):
                    self.json_reply(429,{"error":"Too many sign-in attempts."});return
                try:
                    state,url=identity.begin()
                except OverflowError:
                    self.json_reply(429,{"error":"Sign-in is busy. Try again shortly."});return
                self.redirect(url,(self.set_cookie(pending,state,300),));return
            try:
                q=parse_qs(urlsplit(self.path).query,max_num_fields=12)
            except ValueError:
                q={}
            state=q.get("state",[]); code=q.get("code",[])
            fresh=identity.finish(state[0],code[0],self.cookie(pending)) if len(state)==len(code)==1 else None
            expired=self.set_cookie(pending,"",0)
            landing="/auth/preview" if identity_preview else "/"
            if not fresh:
                self.redirect(landing+"?signin=denied#dashboard",(expired,));return
            self.redirect(landing+"#dashboard",(expired,self.set_cookie("__Host-sgrid_session",fresh,28800)))
        def same_origin_write(self):
            return (self.allowed_host() and self.single("Origin") in origins
                and self.single("X-SmartGrid-Upload")=="1"
                and not self.headers.get_all("Transfer-Encoding")
                and not self.headers.get_all("Content-Encoding"))
        def do_GET(self):
            if self.path=="/healthz":
                self.json_reply(200,{"status":"ok"});return
            if not self.allowed_host():
                self.json_reply(403,{"error":"Open SmartGrid using its configured address."});return
            p=urlsplit(self.path).path
            if p in ("/auth/start","/auth/callback") and identity:
                self.sign_in(p);return
            if p in ASSETS or (p=="/auth/preview" and identity_preview and identity):
                name,media=ASSETS["/" if p=="/auth/preview" else p]
                body=(ROOT/"customer_web"/name).read_bytes()
                if public_host and name=="index.html":
                    body=body.replace(b"Local preview.",b"Hosted pilot.")
                    if identity and (not identity_preview or p=="/auth/preview"):
                        body=body.replace(b'data-identity="demo"',b'data-identity="oidc"')
                self.reply(200,media,body)
            elif p=="/assets/grid-hero.jpg":
                self.reply(200,"image/jpeg",(ROOT/"assets"/"grid-hero.jpg").read_bytes())
            elif p=="/api/uploads":
                a=self.account()
                if a:self.json_reply(200,{"workspace":a["label"],"role":a["role"],"uploads":store.history(a["id"])})
            elif p=="/api/audit" and identity:
                a=self.account()
                if not a or not self.action(a,{"owner"}):return
                record(store,a["id"],a["actor"],"audit.viewed")
                self.json_reply(200,{"events":recent(store,a["id"])})
            elif p.startswith("/api/uploads/"):
                a=self.account()
                if not a:return
                rid=p.removeprefix("/api/uploads/")
                try:
                    data=store.load(a["id"],rid) if UUID.fullmatch(rid) else None
                except Exception:
                    logging.error("Saved result could not be opened.")
                    self.json_reply(500,{"error":"Saved analysis could not be opened."});return
                if data is not None:
                    record(store,a["id"],a["actor"],"upload.opened",rid)
                self.json_reply(200 if data is not None else 404,data if data is not None else {"error":"Saved analysis not found."})
            else:
                self.json_reply(404,{"error":"Not found."})
        def do_POST(self):
            p=urlsplit(self.path).path
            if p=="/api/session/logout" and identity:
                if not self.same_origin_write():
                    self.json_reply(403,{"error":"Sign out from this workspace."});return
                identity.logout(self.cookie("__Host-sgrid_session"))
                self.reply(200,"application/json",b'{"ok":true}',(("Set-Cookie",self.set_cookie("__Host-sgrid_session","",0)),))
                return
            if p!="/api/analyze":
                self.json_reply(404,{"error":"Not found."});return
            if not self.same_origin_write():
                self.json_reply(403,{"error":"Upload only from the SmartGrid page."});return
            account=self.account()
            if not account or not self.action(account,{"owner","analyst"}):return
            ctype=self.single("Content-Type")
            if not ctype or ctype.split(";",1)[0].strip().lower()!="text/csv":
                self.json_reply(415,{"error":"Send a CSV file."});return
            length=self.single("Content-Length")
            if not length or not re.fullmatch(r"[0-9]{1,9}",length):
                self.json_reply(411,{"error":"Upload size is required."});return
            size=int(length)
            if not 0<size<=MAX_BYTES:
                self.json_reply(413,{"error":"Choose a nonempty CSV under 6 MB."});return
            if not NORMAL_SESSIONS.acquire(blocking=False):
                self.json_reply(429,{"error":"An analysis is already running. Try again shortly."});return
            try:
                if not upload_limit.take(account["id"]) or not upload_global.take("all"):
                    self.json_reply(429,{"error":"Upload rate limit reached. Wait a minute and try again."});return
                raw=self.rfile.read(size)
                if len(raw)!=size:
                    self.json_reply(400,{"error":"The upload was interrupted."});return
                result=analyze(raw)
                stored=store.save(account["id"],raw,result,actor=account["actor"],session_proof=account.get("session_proof"))
                self.json_reply(200,{**result,"saved":stored})
            except StorageFull as e:
                self.json_reply(409,{"error":str(e)})
            except PermissionError:
                self.json_reply(401,{"error":"This workspace is no longer active."})
            except UploadError as e:
                self.json_reply(422,{"error":str(e)})
            except TimeoutError:
                self.json_reply(408,{"error":"The upload timed out."})
            except Exception:
                logging.error("Analysis failed. No uploaded data was logged.")
                self.json_reply(500,{"error":"Analysis failed. Check the format and try again."})
            finally:
                NORMAL_SESSIONS.release()
        def do_DELETE(self):
            if not self.same_origin_write():
                self.json_reply(403,{"error":"Change saved data through the SmartGrid workspace."});return
            path=urlsplit(self.path).path
            rid=path.removeprefix("/api/uploads/")
            if not path.startswith("/api/uploads/") or not UUID.fullmatch(rid):
                self.json_reply(404,{"error":"Saved analysis not found."});return
            account=self.account()
            if not account or not self.action(account,{"owner"}):return
            if not write_limit.take(account["id"]):
                self.json_reply(429,{"error":"Too many changes. Wait a minute and try again."});return
            try:
                okay=store.delete(account["id"],rid,actor=account["actor"],session_proof=account.get("session_proof"))
            except PermissionError:
                self.json_reply(403,{"error":"Your access has changed. Sign in again."});return
            self.json_reply(200 if okay else 404,{"deleted":True} if okay else {"error":"Saved analysis not found."})
    return Handler

class LimitedServer(ThreadingHTTPServer):
    request_queue_size=32
    def __init__(self, *args):
        self.slots=BoundedSemaphore(12)
        super().__init__(*args)
    def process_request(self, request, address):
        if not self.slots.acquire(blocking=False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request,address)
        except BaseException:
            self.slots.release()
            raise
    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request,address)
        finally:
            self.slots.release()

def main():
    p=ArgumentParser(description=__doc__)
    p.add_argument("--port",type=int,default=8765)
    p.add_argument("--state-dir",type=Path,default=STATE)
    p.add_argument("--retention-days",type=int,default=30)
    p.add_argument("--hosted",action="store_true",help="Run behind an HTTPS hosting proxy.")
    a=p.parse_args()
    public_host=None
    bind="127.0.0.1"
    if a.hosted:
        public_host=os.environ.get("SMARTGRID_PUBLIC_HOST") or os.environ.get("RAILWAY_PUBLIC_DOMAIN","")
        if not re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z0-9]{2,63}",public_host):
            p.error("Set a valid SMARTGRID_PUBLIC_HOST (hostname only).")
        mount=os.environ.get("RAILWAY_VOLUME_MOUNT_PATH","")
        if not mount or not Path(mount).is_absolute() or not Path(mount).is_mount():
            p.error("Hosted mode requires an attached persistent volume.")
        try:
            a.port=int(os.environ["PORT"])
        except (KeyError, ValueError):
            p.error("Hosted mode needs the platform PORT.")
        a.state_dir=Path(mount)/"smartgrid"
        bind="0.0.0.0"
    key=os.getenv("SMARTGRID_MASTER_KEY") if a.hosted else None
    mode=os.getenv("SMARTGRID_AUTH_MODE","oidc") if a.hosted else "demo"
    if a.hosted and mode!="oidc" and os.getenv("SMARTGRID_ALLOW_HOSTED_DEMO")!="1":
        p.error("Hosted mode requires named sign-in; demos need an explicit opt-in.")
    if mode not in {"demo","oidc","oidc-preview"} or (mode in {"oidc","oidc-preview"} and not key):
        p.error("Named authentication requires a configured external storage key.")
    store=Store(a.state_dir,a.retention_days,external_key=key);store.purged()
    initialize(store)
    identity=None
    if mode in {"oidc","oidc-preview"}:
        from smartgrid.identity import NamedAuth,OIDCConfig
        identity=NamedAuth(store,OIDCConfig.from_env(public_host))
        first=os.getenv("SMARTGRID_FIRST_OWNER_SUBJECT")
        if first:
            identity.bootstrap_owner(first)
    stop=Event()
    if a.hosted:
        from smartgrid.offsite import BackupConfig,scheduled
        try:
            offsite=BackupConfig.from_env()
        except ValueError:
            logging.error("Off-site backup is not enabled: check configuration.")
            offsite=None
        if offsite:
            Thread(target=scheduled,args=(store,offsite,stop),daemon=True).start()
    def maintenance():
        while not stop.wait(3600):
            try: store.purged();purge(store)
            except Exception: logging.error("SmartGrid retention maintenance failed.")
    thread=Thread(target=maintenance,daemon=True)
    with LimitedServer((bind,a.port),handler_for(a.port,store,public_host,identity,identity_preview=mode=="oidc-preview")) as server:
        thread.start()
        if public_host and os.getenv("SMARTGRID_BACKUP_DRILL")=="1":
            from offsite_smoke import run as drill
            Thread(target=drill,daemon=True).start()
        if public_host and not identity and os.getenv("SMARTGRID_RELEASE_CHECK")=="1":
            from release_smoke import run
            Thread(target=run,args=(public_host,store),daemon=True).start()
        print("SmartGrid workspace ready: "+(f"https://{public_host}" if public_host else f"http://127.0.0.1:{a.port}"),flush=True)
        try:server.serve_forever()
        finally:stop.set()
if __name__=="__main__":
    main()

