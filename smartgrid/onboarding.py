"""Gated named-account SaaS onboarding. No public signup by default."""
import re
import secrets
import time
import uuid
from hashlib import sha256
from .identity import OPAQUE, SESSION_MAX, digest, token
from .operations import write
from .storage import LABEL, UUID

PENDING_TTL=600
INVITE_TTL=86400
MAX_COMPANIES=100
MAX_TEAM=25
MEMBER_ROLES={"viewer","analyst"}
EMAIL=re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9.-]{1,189}\.[A-Za-z]{2,63}")

def verified_email(value):
    if not isinstance(value,str) or len(value)>254 or not EMAIL.fullmatch(value):
        return None
    return value.lower()

def email_digest(value):
    return sha256(value.encode("ascii")).digest()

class Onboarding:
    def __init__(self,store,issuer):
        self.store,self.issuer=store,issuer
        with store.connect() as c:
            c.executescript("""
              CREATE TABLE IF NOT EXISTS onboarding_session(
                sid BLOB PRIMARY KEY, issuer TEXT NOT NULL, subject TEXT NOT NULL,
                email_hash BLOB NOT NULL, email_cipher BLOB NOT NULL,
                proof_id TEXT NOT NULL, expires INTEGER NOT NULL
              );
              CREATE TABLE IF NOT EXISTS tenant_invite(
                id TEXT PRIMARY KEY, tenant TEXT NOT NULL REFERENCES companies(id),
                code_hash BLOB UNIQUE NOT NULL, email_hash BLOB NOT NULL,
                email_cipher BLOB NOT NULL, role TEXT NOT NULL,
                expires INTEGER NOT NULL, created_by TEXT NOT NULL,
                UNIQUE(tenant,email_hash)
              );
              CREATE TABLE IF NOT EXISTS member_profile(
                uid TEXT PRIMARY KEY REFERENCES named_user(id), email_cipher BLOB NOT NULL
              );
            """)

    @staticmethod
    def clean(c,now):
        c.execute("DELETE FROM onboarding_session WHERE expires<=?",(now,))
        c.execute("DELETE FROM tenant_invite WHERE expires<=?",(now,))

    def pending(self,c,raw,now):
        if not isinstance(raw,str) or not OPAQUE.fullmatch(raw):
            return None
        return c.execute("""SELECT issuer,subject,email_hash,email_cipher,proof_id FROM onboarding_session
            WHERE sid=? AND expires>? AND issuer=?""",(digest(raw),now,self.issuer)).fetchone()

    def begin(self,c,raw,subject,claims,now):
        # This executes only after the trusted OIDC callback has validated nonce, MFA,
        # audience, issuer and authentication time; never trust a form-supplied email.
        email=verified_email(claims.get("email"))
        if claims.get("email_verified") is not True or not email:
            return False
        if c.execute("SELECT 1 FROM named_user WHERE issuer=? AND subject=?",(self.issuer,subject)).fetchone():
            return False
        self.clean(c,now)
        c.execute("DELETE FROM onboarding_session WHERE issuer=? AND subject=?",(self.issuer,subject))
        if c.execute("SELECT COUNT(*) FROM onboarding_session").fetchone()[0]>=256:
            return False
        pid=uuid.uuid4().hex
        encrypted=self.store.seal(email.encode(),"onboard",pid,"email")
        c.execute("INSERT INTO onboarding_session VALUES(?,?,?,?,?,?,?)",
            (digest(raw),self.issuer,subject,email_digest(email),encrypted,pid,now+PENDING_TTL))
        return True

    def rate_key(self,raw):
        # Use the verified issuer/subject, not the shared gateway or mobile IP.
        # The identity remains the same if a pending session is renewed.
        with self.store.connect() as c:
            row=self.pending(c,raw,int(time.time()))
        return (row[0],row[1]) if row else None

    def status(self,raw):
        with self.store.connect() as c:
            row=self.pending(c,raw,int(time.time()))
        return bool(row)

    def logout(self,raw):
        if isinstance(raw,str) and OPAQUE.fullmatch(raw):
            with self.store.connect() as c:
                c.execute("DELETE FROM onboarding_session WHERE sid=?",(digest(raw),))

    def complete(self,raw,*,label=None,code=None,now=None):
        now=int(time.time()) if now is None else now
        if (label is None)==(code is None):
            raise ValueError("Choose either create workspace or join with an invitation.")
        if label is not None and (not isinstance(label,str) or not LABEL.fullmatch(label)):
            raise ValueError("Enter a company name of 1–80 supported characters.")
        if code is not None and (not isinstance(code,str) or not OPAQUE.fullmatch(code)):
            raise ValueError("Invalid or expired invitation.")
        uid,session=uuid.uuid4().hex,token()
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            self.clean(c,now)
            row=self.pending(c,raw,now)
            if not row:
                raise PermissionError("Sign in again with verified MFA and email.")
            issuer,subject,eh,ec,pid=row
            if c.execute("SELECT 1 FROM named_user WHERE issuer=? AND subject=?",(issuer,subject)).fetchone():
                raise PermissionError("This identity is already enrolled.")
            email=self.store.open(ec,"onboard",pid,"email")
            if label is not None:
                if c.execute("SELECT COUNT(*) FROM companies").fetchone()[0]>=MAX_COMPANIES:
                    raise ValueError("Workspace capacity reached; contact the administrator.")
                tenant,role=uuid.uuid4().hex,"owner"
                c.execute("INSERT INTO companies(id,label,token_hash,key_expires) VALUES(?,?,?,0)",
                          (tenant,label,secrets.token_bytes(32)))
                write(c,tenant,uid,"workspace.created",tenant,now)
            else:
                inv=c.execute("""SELECT i.id,i.tenant,i.role,i.email_hash FROM tenant_invite i
                    JOIN companies t ON t.id=i.tenant WHERE i.code_hash=? AND i.expires>? AND t.active=1""",
                    (digest(code),now)).fetchone()
                if not inv or not secrets.compare_digest(inv[3],eh) or inv[2] not in MEMBER_ROLES:
                    raise ValueError("Invalid or expired invitation.")
                iid,tenant,role,_=inv
                if c.execute("SELECT COUNT(*) FROM named_user WHERE tenant=? AND active=1",(tenant,)).fetchone()[0]>=MAX_TEAM:
                    raise ValueError("Workspace team capacity reached.")
                c.execute("DELETE FROM tenant_invite WHERE id=?",(iid,))
                write(c,tenant,uid,"invite.accepted",iid,now)
            c.execute("INSERT INTO named_user(id,tenant,issuer,subject,role) VALUES(?,?,?,?,?)",(uid,tenant,issuer,subject,role))
            c.execute("INSERT INTO member_profile VALUES(?,?)",(uid,self.store.seal(email,tenant,uid,"email")))
            c.execute("DELETE FROM onboarding_session WHERE sid=?",(digest(raw),))
            c.execute("INSERT INTO user_session VALUES(?,?,?,?)",(digest(session),uid,now+SESSION_MAX,now))
            write(c,tenant,uid,"account.add",uid,now)
            write(c,tenant,uid,"session.start",now=now)
        return session

    def owner(self,c,a):
        if not a or a.get("role")!="owner" or a.get("actor")=="demo" or not a.get("session_proof"):
            raise PermissionError("A named company owner is required.")
        tenant,actor=a["id"],a["actor"]
        if not c.execute("SELECT 1 FROM companies WHERE id=? AND active=1",(tenant,)).fetchone():
            raise PermissionError("Workspace inactive.")
        self.store.authorize_mutation(c,tenant,actor,a["session_proof"],{"owner"})
        return tenant,actor

    def team(self,a):
        now=int(time.time())
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            tenant,actor=self.owner(c,a)
            self.clean(c,now)
            users=c.execute("""SELECT u.id,u.role,p.email_cipher FROM named_user u
                LEFT JOIN member_profile p ON p.uid=u.id WHERE u.tenant=? AND u.active=1 ORDER BY u.role,u.id""",(tenant,)).fetchall()
            invites=c.execute("SELECT id,role,email_cipher,expires FROM tenant_invite WHERE tenant=? AND expires>? ORDER BY expires",(tenant,now)).fetchall()
            return {"members":[{"id":uid,"role":role,"email":self.store.open(ec,tenant,uid,"email").decode() if ec else None,"self":uid==actor} for uid,role,ec in users],
                   "invites":[{"id":iid,"role":role,"email":self.store.open(ec,tenant,iid,"invite_email").decode(),"expires":exp} for iid,role,ec,exp in invites]}

    def invite(self,a,email,role):
        email=verified_email(email)
        if not email or role not in MEMBER_ROLES:
            raise ValueError("Enter a valid email and analyst or viewer role.")
        now=int(time.time());iid,code=uuid.uuid4().hex,token();eh=email_digest(email)
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            tenant,actor=self.owner(c,a);self.clean(c,now)
            if c.execute("SELECT 1 FROM tenant_invite WHERE tenant=? AND email_hash=?",(tenant,eh)).fetchone():
                raise ValueError("An active invitation already exists for this address.")
            total=c.execute("SELECT COUNT(*) FROM named_user WHERE tenant=? AND active=1",(tenant,)).fetchone()[0]
            total+=c.execute("SELECT COUNT(*) FROM tenant_invite WHERE tenant=?",(tenant,)).fetchone()[0]
            if total>=MAX_TEAM:
                raise ValueError("Workspace team capacity reached.")
            ciphertext=self.store.seal(email.encode(),tenant,iid,"invite_email")
            c.execute("INSERT INTO tenant_invite VALUES(?,?,?,?,?,?,?,?)",(iid,tenant,digest(code),eh,ciphertext,role,now+INVITE_TTL,actor))
            write(c,tenant,actor,"invite.created",iid,now)
        return {"code":code,"expires":now+INVITE_TTL}

    def change(self,a,action,target,role=None):
        if not isinstance(target,str) or not UUID.fullmatch(target):
            raise ValueError("Invalid member or invitation.")
        with self.store.connect() as c:
            c.execute("BEGIN IMMEDIATE")
            tenant,actor=self.owner(c,a)
            if action=="revoke-invite":
                if c.execute("DELETE FROM tenant_invite WHERE tenant=? AND id=?",(tenant,target)).rowcount!=1:
                    raise ValueError("Invitation not found.")
                write(c,tenant,actor,"invite.revoked",target)
                return
            row=c.execute("SELECT role FROM named_user WHERE id=? AND tenant=? AND active=1",(target,tenant)).fetchone()
            if not row or row[0]=="owner" or target==actor:
                raise ValueError("Choose a non-owner member of your workspace.")
            if action=="revoke-member":
                c.execute("UPDATE named_user SET active=0 WHERE id=? AND tenant=?",(target,tenant))
                c.execute("DELETE FROM member_profile WHERE uid=?",(target,))
                event="account.revoke"
            elif action=="role" and role in MEMBER_ROLES:
                c.execute("UPDATE named_user SET role=? WHERE id=? AND tenant=?",(role,target,tenant))
                event="account.role"
            else:
                raise ValueError("Invalid team change.")
            c.execute("DELETE FROM user_session WHERE user_id=?",(target,))
            write(c,tenant,actor,event,target)
