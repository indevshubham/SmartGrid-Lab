"""Synthetic OIDC and HTTP tests; no production credentials or workspace data."""
from http.client import HTTPConnection
from pathlib import Path
from threading import Thread
from urllib.parse import parse_qs,urlsplit
from unittest.mock import patch
import base64,json,secrets,tempfile,time,unittest

from company_dashboard import LimitedServer,handler_for,beta_sample
from smartgrid.identity import NamedAuth,OIDCConfig,digest
from smartgrid.operations import initialize,create_backup,restore_new
from smartgrid.storage import Store

CONFIG=OIDCConfig("https://issuer.example","https://issuer.example/authorize","https://issuer.example/token",
    "https://issuer.example/jwks","smartgrid-test","test-only","https://pilot.example/auth/callback")
class SaaSTests(unittest.TestCase):
    def setUp(self):
        t=tempfile.TemporaryDirectory();self.addCleanup(t.cleanup);self.root=Path(t.name)
        self.key=base64.b64encode(secrets.token_bytes(32)).decode()
        self.store=Store(self.root/"db",external_key=self.key);initialize(self.store)
        self.auth=NamedAuth(self.store,CONFIG,allow_onboarding=True)
        self.saas=self.auth.onboarding

    def login(self,sub,email,auth=None,**extra):
        auth=auth or self.auth;now=int(time.time());state,url=auth.begin(now=now)
        nonce=parse_qs(urlsplit(url).query)["nonce"][0]
        claims={"sub":sub,"aud":CONFIG.client_id,"nonce":nonce,"auth_time":now,
                "amr":["pwd","mfa"],"email":email,"email_verified":True,**extra}
        with patch.object(auth,"_exchange",return_value=claims):
            result=auth.finish(state,"test-code",state,now=now)
        return result

    def create(self,sub,email,label):
        pending=self.login(sub,email);self.assertTrue(self.saas.status(pending));self.assertIsNone(self.auth.session(pending))
        sid=self.saas.complete(pending,label=label)
        self.assertFalse(self.saas.status(pending))
        return sid,self.account(sid)

    def account(self,sid):
        a=self.auth.session(sid)
        self.assertIsNotNone(a);a["session_proof"]=digest(sid)
        return a

    def test_unverified_mfa_revoked_and_gate_fail_closed(self):
        self.assertIsNone(self.login("noemail","a@example.org",email_verified=False))
        self.assertIsNone(self.login("noemail-string","a@example.org",email_verified="true"))
        self.assertIsNone(self.login("nomfa","a@example.org",amr=["pwd"]))
        old=NamedAuth(self.store,CONFIG);self.assertIsNone(old.onboarding)
        self.assertIsNone(self.login("gated","a@example.org",auth=old))
        tenant,_=self.store.new_company("Existing")
        uid=old.grant(tenant,"old-user","viewer")
        self.assertTrue(old.session(self.login("old-user","bad",auth=old)))
        old.revoke(uid);self.assertIsNone(self.login("old-user","a@example.org"))

    def test_create_tenant_one_identity_one_workspace(self):
        p=self.login("owner-a","a@example.org")
        with self.assertRaises(ValueError):self.saas.complete(p,label="")
        sid=self.saas.complete(p,label="Company A");owner=self.account(sid)
        self.assertEqual(owner["role"],"owner")
        self.assertEqual(owner["label"],"Company A")
        with self.assertRaises(PermissionError):self.saas.complete(p,label="Duplicate")
        named=self.login("owner-a","a@example.org");self.assertFalse(self.saas.status(named))
        self.assertEqual(self.account(named)["id"],owner["id"])
        with self.store.connect() as c:
            self.assertEqual(c.execute("SELECT key_expires FROM companies WHERE id=?",(owner["id"],)).fetchone(),(0,))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM companies").fetchone(),(1,))

    def test_invitation_email_single_use_and_role(self):
        _,a=self.create("a","a@example.org","Company A")
        invite=self.saas.invite(a,"person@example.org","viewer")
        with self.assertRaises(ValueError):self.saas.invite(a,"person@example.org","analyst")
        wrong=self.login("wrong","other@example.org")
        with self.assertRaises(ValueError):self.saas.complete(wrong,code=invite["code"])
        member=self.login("person","person@example.org")
        sid=self.saas.complete(member,code=invite["code"]);b=self.account(sid)
        self.assertEqual(b["id"],a["id"]);self.assertEqual(b["role"],"viewer")
        replay=self.login("someoneelse","person@example.org")
        with self.assertRaises(ValueError):self.saas.complete(replay,code=invite["code"])
        with self.assertRaises(PermissionError):self.saas.invite(b,"x@example.org","viewer")
        with self.assertRaises(PermissionError):self.store.save(b["id"],b"sample",{"rows":1},actor=b["actor"],session_proof=b["session_proof"])
        with self.assertRaises(ValueError):self.saas.change(a,"revoke-member",a["actor"])
        self.saas.change(a,"role",b["actor"],"analyst")
        self.assertIsNone(self.auth.session(sid))
        new=self.login("person","person@example.org");self.assertEqual(self.account(new)["role"],"analyst")
        self.saas.change(a,"revoke-member",b["actor"])
        self.assertIsNone(self.auth.session(new))
        self.assertIsNone(self.login("person","person@example.org"))

    def test_invite_expired_cancelled_and_pending_signout(self):
        _,a=self.create("a","a@example.org","Company A")
        p=self.login("b","b@example.org");invite=self.saas.invite(a,"b@example.org","analyst")
        iid=self.saas.team(a)["invites"][0]["id"]
        self.saas.change(a,"revoke-invite",iid)
        with self.assertRaises(ValueError):self.saas.complete(p,code=invite["code"])
        again=self.saas.invite(a,"b@example.org","viewer")
        with self.store.connect() as c:c.execute("UPDATE tenant_invite SET expires=0")
        with self.assertRaises(ValueError):self.saas.complete(p,code=again["code"])
        self.auth.logout(p);self.assertFalse(self.saas.status(p))
        with self.assertRaises(PermissionError):self.saas.complete(p,label="Other")
        p=self.login("new","new@example.org")
        with self.store.connect() as c:c.execute("UPDATE onboarding_session SET expires=0")
        with self.assertRaises(PermissionError):self.saas.complete(p,label="Other")

    def test_tenant_isolation_upload_and_team(self):
        _,a=self.create("a","a@example.org","Company A")
        _,b=self.create("b","b@example.org","Company B")
        rid=self.store.save(a["id"],b"synthetic",{"rows":1},actor=a["actor"],session_proof=a["session_proof"])["id"]
        self.assertIsNone(self.store.load(b["id"],rid))
        self.assertFalse(self.store.delete(b["id"],rid,actor=b["actor"],session_proof=b["session_proof"]))
        self.saas.invite(a,"c@example.org","viewer")
        self.assertEqual(self.saas.team(b)["invites"],[])
        iid=self.saas.team(a)["invites"][0]["id"]
        with self.assertRaises(ValueError):self.saas.change(b,"revoke-invite",iid)
        self.assertEqual(len(self.saas.team(a)["invites"]),1)

    def test_backup_excludes_pending_tokens(self):
        _,a=self.create("a","a@example.org","Company A")
        p=self.login("b","b@example.org");code=self.saas.invite(a,"b@example.org","viewer")["code"]
        self.assertNotIn(code.encode(),self.store.db.read_bytes())
        self.assertNotIn(b"b@example.org",self.store.db.read_bytes())
        snap=create_backup(self.store,self.root/"snapshot.sqlite")
        restored=restore_new(snap,self.root/"restored",self.key)
        with restored.connect() as c:
            for table in ("onboarding_session","tenant_invite","user_session"):
                self.assertEqual(c.execute("SELECT COUNT(*) FROM "+table).fetchone(),(0,))
            self.assertEqual(c.execute("SELECT COUNT(*) FROM named_user").fetchone(),(1,))
        self.assertFalse(NamedAuth(restored,CONFIG,True).onboarding.status(p))

    def test_concurrent_signup_and_invitations_are_single_use(self):
        from concurrent.futures import ThreadPoolExecutor
        pending=self.login("first","first@example.org")
        def create():
            try:return self.saas.complete(pending,label="Race workspace")
            except PermissionError:return None
        with ThreadPoolExecutor(max_workers=2) as pool: outcomes=list(pool.map(lambda _:create(),range(2)))
        self.assertEqual(sum(bool(x) for x in outcomes),1)
        a=self.account(next(x for x in outcomes if x))
        invite=self.saas.invite(a,"shared@example.org","viewer")["code"]
        tokens=[self.login("invitee-one","shared@example.org"),self.login("invitee-two","shared@example.org")]
        def redeem(raw):
            try:return self.saas.complete(raw,code=invite)
            except ValueError:return None
        with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(redeem,tokens))
        self.assertEqual(sum(bool(x) for x in results),1)
        with self.store.connect() as c:self.assertEqual(c.execute("SELECT COUNT(*) FROM named_user").fetchone()[0],2)

    def test_http_default_disabled(self):
        old=NamedAuth(self.store,CONFIG)
        srv=LimitedServer(("127.0.0.1",0),handler_for(0,self.store,"pilot.example",old))
        th=Thread(target=srv.serve_forever,daemon=True);th.start()
        self.addCleanup(srv.server_close);self.addCleanup(srv.shutdown)
        for method,path in [("GET","/api/onboarding"),("GET","/api/team"),("POST","/api/onboarding/create")]:
            c=HTTPConnection(*srv.server_address,timeout=4)
            try:
                c.request(method,path,body=b"{}" if method=="POST" else None,headers={"Host":"pilot.example","Origin":"https://pilot.example","X-SmartGrid-Upload":"1","Content-Type":"application/json"})
                r=c.getresponse();self.assertEqual(r.status,404);r.read()
            finally:c.close()
        c=HTTPConnection(*srv.server_address,timeout=4)
        try:
            c.request("GET","/",headers={"Host":"pilot.example"});r=c.getresponse();self.assertIn(b'data-saas="off"',r.read())
        finally:c.close()

    def test_http_onboarding_mutations_and_data_gate(self):
        p=self.login("a","a@example.org")
        srv=LimitedServer(("127.0.0.1",0),handler_for(0,self.store,"pilot.example",self.auth))
        th=Thread(target=srv.serve_forever,daemon=True);th.start()
        self.addCleanup(srv.server_close);self.addCleanup(srv.shutdown)
        def req(method,path,sid,body=None,origin="https://pilot.example"):
            c=HTTPConnection(*srv.server_address,timeout=4)
            h={"Host":"pilot.example","Cookie":"__Host-sgrid_session="+sid}
            if method=="POST":h.update({"Content-Type":"application/json","Origin":origin,"X-SmartGrid-Upload":"1"})
            try:
                c.request(method,path,body=json.dumps(body).encode() if body is not None else None,headers=h)
                r=c.getresponse();return r.status,dict(r.getheaders()),r.read()
            finally:c.close()
        self.assertEqual(req("GET","/api/uploads",p)[0],401)
        self.assertEqual(req("GET","/api/onboarding",p)[0],200)
        self.assertEqual(req("POST","/api/onboarding/create",p,{"label":"Tenant A"},origin="https://other.example")[0],403)
        status,headers,_=req("POST","/api/onboarding/create",p,{"label":"Tenant A"})
        self.assertEqual(status,200);cookie=headers["Set-Cookie"]
        self.assertIn("Secure; HttpOnly; SameSite=Lax",cookie)
        sid=cookie.split("=",1)[1].split(";",1)[0]
        self.assertEqual(req("GET","/api/uploads",sid)[0],200)
        self.assertEqual(req("GET","/api/team",sid)[0],200)
        self.assertEqual(req("GET","/api/uploads",p)[0],401)
        self.assertEqual(req("POST","/api/team/invite",sid,{"email":"x@example.org","role":"owner"})[0],400)
        self.assertEqual(req("POST","/api/team/invite",sid,{"email":"x@example.org","role":"viewer"})[0],200)
        self.assertEqual(req("POST","/api/onboarding/create",sid,{"label":"Should not work"})[0],403)
        body=req("GET","/",sid)[2]
        self.assertIn(b'data-saas="on"',body)
        self.assertIn(b'Create company workspace',body)

    def test_signup_rate_limit_isolated_by_verified_identity_and_name(self):
        a=self.login("rate-a","a@example.org")
        b=self.login("rate-b","b@example.org")
        srv=LimitedServer(("127.0.0.1",0),handler_for(0,self.store,"pilot.example",self.auth,beta_mode=True))
        th=Thread(target=srv.serve_forever,daemon=True);th.start()
        self.addCleanup(srv.server_close);self.addCleanup(srv.shutdown)
        def create(sid,label):
            c=HTTPConnection(*srv.server_address,timeout=4)
            h={"Host":"pilot.example","Origin":"https://pilot.example","X-SmartGrid-Upload":"1","Content-Type":"application/json","Cookie":"__Host-sgrid_session="+sid}
            try:
                c.request("POST","/api/onboarding/create",body=json.dumps({"label":label}).encode(),headers=h)
                r=c.getresponse();return r.status,dict(r.getheaders()),r.read()
            finally:c.close()
        for _ in range(6):
            self.assertEqual(create(a,"<invalid>")[0],400)
        self.assertEqual(create(a,"Company A")[0],429)
        a2=self.login("rate-a","a@example.org")
        self.assertEqual(create(a2,"Company A")[0],429)
        status,headers,body=create(b,"Gandhi's limited")
        self.assertEqual(status,200,body)
        sid=headers["Set-Cookie"].split("=",1)[1].split(";",1)[0]
        self.assertEqual(self.account(sid)["label"],"Gandhi's limited")
        self.assertEqual(create(b,"Duplicate")[0],403)

    def test_public_beta_accepts_only_server_sample(self):
        owner,a=self.create('owner-beta','a@example.org','Beta A')
        other,b=self.create('owner-other','b@example.org','Beta B')
        invite=self.saas.invite(a,'viewer@example.org','viewer')['code']
        viewer=self.saas.complete(self.login('view-beta','viewer@example.org'),code=invite)
        srv=LimitedServer(('127.0.0.1',0),handler_for(0,self.store,'pilot.example',self.auth,beta_mode=True))
        th=Thread(target=srv.serve_forever,daemon=True);th.start()
        self.addCleanup(srv.server_close);self.addCleanup(srv.shutdown)
        def req(method,path,sid='',body=None,origin='https://pilot.example'):
            c=HTTPConnection(*srv.server_address,timeout=15)
            h={'Host':'pilot.example','Origin':origin,'X-SmartGrid-Upload':'1','Content-Type':'text/csv'}
            if sid:h['Cookie']='__Host-sgrid_session='+sid
            try:
                c.request(method,path,body=body,headers=h);r=c.getresponse();return r.status,r.read()
            finally:c.close()
        self.assertIn(b'data-beta="on"',req('GET','/')[1])
        self.assertEqual(req('POST','/api/analyze',owner,b'private input')[0],403)
        self.assertEqual(req('POST','/api/analyze-sample',owner,b'private input')[0],400)
        self.assertEqual(req('POST','/api/analyze-sample','',b'')[0],401)
        self.assertEqual(req('POST','/api/analyze-sample',viewer,b'')[0],403)
        self.assertEqual(req('POST','/api/analyze-sample',owner,b'',origin='https://other.example')[0],403)
        status,raw=req('POST','/api/analyze-sample',owner,b'');self.assertEqual(status,200,raw[:100]);result=json.loads(raw)
        self.assertEqual(result['rows'],1008);self.assertTrue(result['evaluated'][0]['episodes'])
        rid=result['saved']['id'];self.assertEqual(len(self.store.history(a['id'])),1)
        self.assertEqual(req('GET','/api/uploads/'+rid,other)[0],404)
        self.assertEqual(req('GET','/api/uploads/'+rid,viewer)[0],200)
        self.assertEqual(len(self.store.history(b['id'])),0)
        self.assertNotIn(b'private input',self.store.db.read_bytes())
        self.assertEqual(req('DELETE','/api/uploads/'+rid,viewer)[0],403)
        self.assertEqual(req('DELETE','/api/uploads/'+rid,other)[0],404)
        self.assertEqual(req('DELETE','/api/uploads/'+rid,owner)[0],200)
        self.assertEqual(req('GET','/api/uploads/'+rid,owner)[0],404)
        self.assertEqual(len(self.store.history(a['id'])),0)
        self.assertEqual(req('GET','/api/uploads/'+rid,viewer)[0],404)

    def test_public_trial_custom_csv_security_and_sample(self):
        owner,a=self.create('trial-owner','a@example.org','Trial A')
        other,b=self.create('trial-other','b@example.org','Trial B')
        viewer=self.saas.complete(self.login('trial-view','v@example.org'),code=self.saas.invite(a,'v@example.org','viewer')['code'])
        analyst=self.saas.complete(self.login('trial-analyst','ana@example.org'),code=self.saas.invite(a,'ana@example.org','analyst')['code'])
        srv=LimitedServer(('127.0.0.1',0),handler_for(0,self.store,'pilot.example',self.auth,beta_mode=True,beta_uploads=True))
        th=Thread(target=srv.serve_forever,daemon=True);th.start()
        self.addCleanup(srv.server_close);self.addCleanup(srv.shutdown)
        def req(method,path,sid='',body=None,origin='https://pilot.example',consent=True):
            c=HTTPConnection(*srv.server_address,timeout=15)
            h={'Host':'pilot.example','Origin':origin,'X-SmartGrid-Upload':'1','Content-Type':'text/csv'}
            if consent:h['X-SmartGrid-Test-Data']='1'
            if sid:h['Cookie']='__Host-sgrid_session='+sid
            try:
                c.request(method,path,body=body,headers=h);r=c.getresponse();return r.status,r.read()
            finally:c.close()
        page=req('GET','/')[1]
        self.assertIn(b'data-beta-upload="on"',page)
        self.assertIn(b'Public trial.',page)
        self.assertNotIn(b'synthetic sample only',page)
        self.assertNotIn(b'Real CSV uploads are disabled',page)
        raw=beta_sample().replace(b'Sample meter',b'User test meter')
        self.assertEqual(req('POST','/api/analyze',owner,raw,consent=False)[0],403)
        self.assertEqual(req('POST','/api/analyze','',raw)[0],401)
        self.assertEqual(req('POST','/api/analyze',viewer,raw)[0],403)
        self.assertEqual(req('POST','/api/analyze',owner,raw,origin='https://other.example')[0],403)
        self.assertEqual(req('POST','/api/analyze',owner,b'bad csv')[0],422)
        status,data=req('POST','/api/analyze',analyst,raw)
        self.assertEqual(status,200,data[:100]);result=json.loads(data)
        self.assertEqual(result['rows'],1008)
        rid=result['saved']['id']
        self.assertEqual(req('GET','/api/uploads/'+rid,other)[0],404)
        self.assertEqual(req('GET','/api/uploads/'+rid,owner)[0],200)
        self.assertEqual(req('POST','/api/analyze-sample',owner,b'')[0],200)
        self.assertEqual(len(self.store.history(a['id'])),2)
        self.assertEqual(len(self.store.history(b['id'])),0)
        self.assertNotIn(b'User test meter',self.store.db.read_bytes())

if __name__=="__main__": unittest.main()
