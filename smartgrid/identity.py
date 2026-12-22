"""Named tenant accounts using a trusted OIDC provider and server-side sessions."""
import base64
from dataclasses import dataclass
from hashlib import sha256
import json
import os
import re
import secrets
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
import uuid

import jwt
from .operations import write
from .storage import LABEL, UUID

ROLES={"viewer","analyst","owner"}
SESSION_IDLE=900
SESSION_MAX=8*3600
OPAQUE=re.compile(r"[A-Za-z0-9_-]{43}")

def digest(s):
    return sha256(s.encode("ascii")).digest()

def token():
    return secrets.token_urlsafe(32)

def check_url(u):
    x=urlsplit(u)
    if x.scheme!="https" or not x.hostname or x.username or x.password or x.query or x.fragment:
        raise ValueError("OIDC endpoints must be exact HTTPS URLs.")
    return u

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self,*args,**kwargs):
        return None

@dataclass(frozen=True)
class OIDCConfig:
    issuer:str
    authorization:str
    token_endpoint:str
    jwks:str
    client_id:str
    client_secret:str
    redirect:str
    mfa_acr:str=""
    token_auth_method:str="client_secret_post"

    @classmethod
    def from_env(cls,host):
        method=os.getenv("SMARTGRID_OIDC_TOKEN_AUTH","client_secret_post")
        if method not in {"client_secret_post","none"}:
            raise ValueError("Unsupported identity provider client authentication method.")
        secret=os.getenv("SMARTGRID_OIDC_CLIENT_SECRET","")
        if (method=="client_secret_post" and not secret) or (method=="none" and secret):
            raise ValueError("Identity provider client secret configuration does not match its auth method.")
        return cls(*(check_url(os.environ["SMARTGRID_OIDC_"+k]) for k in ("ISSUER","AUTHORIZATION","TOKEN","JWKS")),
            os.environ["SMARTGRID_OIDC_CLIENT_ID"],secret,f"https://{host}/auth/callback",
            os.getenv("SMARTGRID_OIDC_MFA_ACR",""),method)

class NamedAuth:
    def __init__(self,store,config,allow_onboarding=False):
        self.store=store
        self.config=config
        with store.connect() as conn:
            conn.executescript("""
              CREATE TABLE IF NOT EXISTS named_user(
                id TEXT PRIMARY KEY, tenant TEXT NOT NULL REFERENCES companies(id),
                issuer TEXT NOT NULL, subject TEXT NOT NULL, role TEXT NOT NULL,
                active INTEGER NOT NULL DEFAULT 1, UNIQUE(issuer,subject)
              );
              CREATE TABLE IF NOT EXISTS oidc_pending(
                state BLOB PRIMARY KEY, verifier TEXT NOT NULL, nonce TEXT NOT NULL, expires INTEGER NOT NULL
              );
              CREATE TABLE IF NOT EXISTS user_session(
                sid BLOB PRIMARY KEY, user_id TEXT NOT NULL REFERENCES named_user(id),
                expires INTEGER NOT NULL, last_seen INTEGER NOT NULL
              );
              CREATE INDEX IF NOT EXISTS session_user ON user_session(user_id);
              CREATE TABLE IF NOT EXISTS identity_bootstrap(
                id INTEGER PRIMARY KEY CHECK(id=1), uid TEXT NOT NULL REFERENCES named_user(id)
              );
            """)

        self.onboarding=None
        if allow_onboarding:
            from .onboarding import Onboarding
            self.onboarding=Onboarding(store,config.issuer)

    def bootstrap_owner(self,subject,label="SmartGrid pilot workspace"):
        if not isinstance(subject,str) or not re.fullmatch(r"[A-Za-z0-9._:@|+-]{1,255}",subject) or not LABEL.fullmatch(label):
            raise ValueError("Supply the verified provider subject and a valid workspace label.")
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            existing=c.execute("SELECT uid FROM identity_bootstrap WHERE id=1").fetchone()
            if existing:
                match=c.execute("SELECT 1 FROM named_user WHERE id=? AND issuer=? AND subject=? AND active=1",
                                (existing[0],self.config.issuer,subject)).fetchone()
                if not match:
                    raise RuntimeError("First-owner enrollment has already been completed.")
                return existing[0]
            if c.execute("SELECT 1 FROM named_user LIMIT 1").fetchone():
                raise RuntimeError("Use ordinary access administration for an initialized service.")
            uid,tenant=uuid.uuid4().hex,uuid.uuid4().hex
            no_legacy_key=secrets.token_bytes(32)
            c.execute("INSERT INTO companies(id,label,token_hash,key_expires) VALUES(?,?,?,0)",(tenant,label,no_legacy_key))
            c.execute("INSERT INTO named_user(id,tenant,issuer,subject,role) VALUES(?,?,?,?,?)",
                      (uid,tenant,self.config.issuer,subject,"owner"))
            c.execute("INSERT INTO identity_bootstrap VALUES(1,?)",(uid,))
            write(c,tenant,"operator","account.add",uid)
            return uid

    def grant(self,tenant,subject,role):
        if not UUID.fullmatch(tenant) or not isinstance(subject,str) or not 1<=len(subject)<=255 or role not in ROLES:
            raise ValueError("Supply a workspace ID, the provider subject, and a valid role.")
        uid=uuid.uuid4().hex
        with self.store.connect() as c:
            c.execute("INSERT INTO named_user(id,tenant,issuer,subject,role) VALUES(?,?,?,?,?)",
                      (uid,tenant,self.config.issuer,subject,role))
            write(c,tenant,"operator","account.add",uid)
        return uid

    def revoke(self,uid):
        if not UUID.fullmatch(uid):
            return False
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("SELECT tenant FROM named_user WHERE id=? AND active=1",(uid,)).fetchone()
            if not row:
                return False
            c.execute("UPDATE named_user SET active=0 WHERE id=?",(uid,))
            c.execute("DELETE FROM user_session WHERE user_id=?",(uid,))
            write(c,row[0],"operator","account.revoke",uid)
        return True

    def begin(self,now=None):
        now=int(time.time()) if now is None else now
        state,verifier,nonce=token(),token(),token()
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("DELETE FROM oidc_pending WHERE expires<=?",(now,))
            if c.execute("SELECT COUNT(*) FROM oidc_pending").fetchone()[0]>=256:
                raise OverflowError("Too many sign-in attempts")
            c.execute("INSERT INTO oidc_pending VALUES(?,?,?,?)",(digest(state),verifier,nonce,now+300))
        challenge=base64.urlsafe_b64encode(digest(verifier)).decode().rstrip("=")
        values={"response_type":"code","scope":"openid email" if self.onboarding else "openid","client_id":self.config.client_id,
                "redirect_uri":self.config.redirect,"state":state,"nonce":nonce,"code_challenge":challenge,
                "code_challenge_method":"S256","max_age":str(SESSION_IDLE)}
        if self.config.mfa_acr:
            values["acr_values"]=self.config.mfa_acr
        return state,self.config.authorization+"?"+urlencode(values)

    def _exchange(self,code,verifier):
        form={"grant_type":"authorization_code","code":code,"redirect_uri":self.config.redirect,
              "client_id":self.config.client_id,"code_verifier":verifier}
        if self.config.token_auth_method=="client_secret_post":
            form["client_secret"]=self.config.client_secret
        body=urlencode(form).encode()
        req=Request(self.config.token_endpoint,data=body,headers={"Content-Type":"application/x-www-form-urlencoded","Accept":"application/json"})
        with build_opener(NoRedirect()).open(req,timeout=8) as response:
            result=json.loads(response.read(100_000))
        raw=result.get("id_token")
        if not isinstance(raw,str) or len(raw)>16000:
            raise ValueError("Missing identity assertion")
        header=jwt.get_unverified_header(raw)
        if header.get("alg")!="RS256" or not isinstance(header.get("kid"),str):
            raise ValueError("Unexpected identity signing algorithm")
        with build_opener(NoRedirect()).open(self.config.jwks,timeout=8) as response:
            jwks=jwt.PyJWKSet.from_dict(json.loads(response.read(100_000)))
        key=jwks[header["kid"]].key
        return jwt.decode(raw,key,algorithms=["RS256"],issuer=self.config.issuer,
                          audience=self.config.client_id,options={"require":["sub","iss","iat","exp","aud","nonce","auth_time"]},
                          leeway=30)

    def finish(self,state,code,cookie_state,now=None):
        now=int(time.time()) if now is None else now
        if not state or not OPAQUE.fullmatch(state) or not cookie_state or not secrets.compare_digest(cookie_state,state) or not code or len(code)>4096:
            return None
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            pending=c.execute("SELECT verifier,nonce FROM oidc_pending WHERE state=? AND expires>?",(digest(state),now)).fetchone()
            c.execute("DELETE FROM oidc_pending WHERE state=?",(digest(state),))
        if not pending:
            return None
        v,nonce=pending
        try:
            claims=self._exchange(code,v)
            if not isinstance(claims.get("nonce"),str) or not secrets.compare_digest(claims["nonce"],nonce):
                return None
            amr=claims.get("amr")
            has_mfa=(isinstance(amr,list) and "mfa" in amr)
            has_acr=bool(self.config.mfa_acr) and claims.get("acr")==self.config.mfa_acr
            if not (has_mfa or has_acr):
                return None
            auth_time=claims.get("auth_time")
            if type(auth_time) is not int or not now-SESSION_IDLE-30<=auth_time<=now+30:
                return None
            aud=claims.get("aud")
            if (isinstance(aud,list) and len(aud)>1 or "azp" in claims) and claims.get("azp")!=self.config.client_id:
                return None
            sub=claims["sub"]
            if not isinstance(sub,str) or not 1<=len(sub)<=255:
                return None
        except (OSError,HTTPError,ValueError,TypeError,KeyError,jwt.PyJWTError,StopIteration):
            return None
        raw=token()
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            user=c.execute("""SELECT u.id,u.tenant FROM named_user u JOIN companies t ON t.id=u.tenant
                WHERE u.issuer=? AND u.subject=? AND u.active=1 AND t.active=1""",(self.config.issuer,sub)).fetchone()
            if not user:
                if self.onboarding and self.onboarding.begin(c,raw,sub,claims,now):
                    return raw
                return None
            c.execute("DELETE FROM user_session WHERE expires<=? OR last_seen<=?",(now,now-SESSION_IDLE))
            c.execute("""DELETE FROM user_session WHERE sid IN
              (SELECT sid FROM user_session WHERE user_id=? ORDER BY last_seen DESC LIMIT -1 OFFSET 4)""",(user[0],))
            c.execute("INSERT INTO user_session VALUES(?,?,?,?)",(digest(raw),user[0],now+SESSION_MAX,now))
            write(c,user[1],user[0],"session.start",now=now)
        return raw

    def session(self,raw,now=None):
        if not raw or not OPAQUE.fullmatch(raw):
            return None
        now=int(time.time()) if now is None else now
        with self.store.connect() as c:
            row=c.execute("""SELECT u.tenant,t.label,u.id,u.role,s.last_seen
                FROM user_session s JOIN named_user u ON u.id=s.user_id JOIN companies t ON t.id=u.tenant
                WHERE s.sid=? AND s.expires>? AND s.last_seen>? AND u.active=1 AND t.active=1""",
                (digest(raw),now,now-SESSION_IDLE)).fetchone()
            if row and now-row[4]>=30:
                c.execute("UPDATE user_session SET last_seen=? WHERE sid=? AND last_seen<?",(now,digest(raw),now))
        return dict(zip(("id","label","actor","role"),row[:4])) if row else None

    def logout(self,raw):
        if self.onboarding:self.onboarding.logout(raw)
        if not raw or not OPAQUE.fullmatch(raw):
            return
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            row=c.execute("""SELECT u.tenant,u.id FROM user_session s JOIN named_user u ON u.id=s.user_id
                         WHERE s.sid=?""",(digest(raw),)).fetchone()
            if row:
                c.execute("DELETE FROM user_session WHERE sid=?",(digest(raw),))
                write(c,row[0],row[1],"session.end")

def main():
    from argparse import ArgumentParser
    from .operations import initialize
    from .storage import Store

    p=ArgumentParser(description="Administer approved user subjects for a configured identity provider.")
    p.add_argument("--state-dir",required=True)
    sub=p.add_subparsers(dest="op",required=True)
    grant=sub.add_parser("grant");grant.add_argument("company_id");grant.add_argument("subject");grant.add_argument("role",choices=sorted(ROLES))
    revoke=sub.add_parser("revoke");revoke.add_argument("user_id")
    args=p.parse_args()
    host=os.getenv("SMARTGRID_PUBLIC_HOST") or os.getenv("RAILWAY_PUBLIC_DOMAIN")
    key=os.getenv("SMARTGRID_MASTER_KEY")
    if not host or not key:
        p.error("Run with the service's external key and configured public host.")
    store=Store(args.state_dir,external_key=key)
    initialize(store)
    identity=NamedAuth(store,OIDCConfig.from_env(host))
    if args.op=="grant":
        print("Named user ID:",identity.grant(args.company_id,args.subject,args.role))
    else:
        print("Access revoked." if identity.revoke(args.user_id) else "No active matching user.")

if __name__=="__main__":
    main()
