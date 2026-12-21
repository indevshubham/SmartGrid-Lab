import base64
from datetime import datetime, timezone
from http.client import HTTPConnection
import json
from pathlib import Path
import secrets
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs

import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from company_dashboard import LimitedServer, handler_for
from smartgrid import operations
from smartgrid.identity import NamedAuth, OIDCConfig, digest
from smartgrid.storage import Store

CONFIG=OIDCConfig("https://issuer.example","https://issuer.example/authorize","https://issuer.example/token",
    "https://issuer.example/keys","smartgrid-app","test-only","https://pilot.example/auth/callback")
class FixtureResponse:
    def __init__(self,value):self.value=value
    def __enter__(self): return self
    def __exit__(self,*_): pass
    def read(self,_): return json.dumps(self.value).encode()

class ProductionTests(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root=Path(temp.name)
        self.external=base64.b64encode(secrets.token_bytes(32)).decode()
        self.store=Store(self.root/"db",external_key=self.external)
        operations.initialize(self.store)
        self.tenant,self.legacy=self.store.new_company("Synthetic Workspace")
        self.other,_=self.store.new_company("Separate Workspace")
        self.auth=NamedAuth(self.store,CONFIG)
        self.uid=self.auth.grant(self.tenant,"fixture-subject","viewer")

    def fixture(self,fields=None):
        fields=fields or {}
        ts=int(time.time())
        state,url=self.auth.begin(now=ts)
        params=parse_qs(urlsplit(url).query)
        self.assertEqual(params["code_challenge_method"],["S256"])
        claims={"iss":CONFIG.issuer,"sub":"fixture-subject","aud":CONFIG.client_id,"iat":ts,"exp":ts+120,
                "auth_time":ts,"nonce":params["nonce"][0],"amr":["pwd","mfa"],**fields}
        key=rsa.generate_private_key(public_exponent=65537,key_size=2048)
        jwk=json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key()))
        jwk.update(kid="fixture-key",alg="RS256")
        signed=jwt.encode(claims,key,algorithm="RS256",headers={"kid":"fixture-key"})
        with patch("smartgrid.identity.build_opener") as mock:
            mock.return_value.open.side_effect=[FixtureResponse({"id_token":signed}),FixtureResponse({"keys":[jwk]})]
            opaque=self.auth.finish(state,"fixture-code",state,now=ts)
        return opaque,state,ts

    def test_enforced_mfa_and_expiring_server_session(self):
        sid,state,ts=self.fixture()
        self.assertTrue(sid)
        self.assertIsNone(self.auth.finish(state,"fixture-code",state,now=ts))
        self.assertEqual(self.auth.session(sid,now=ts)["role"],"viewer")
        self.assertIsNone(self.auth.session(sid,now=ts+901))
        self.assertTrue(self.auth.revoke(self.uid))
        self.assertIsNone(self.auth.session(sid,now=ts+1))

    def test_signin_requires_mfa_issuer_audience_and_nonce(self):
        for changes in ({"amr":["pwd"]},{"iss":"https://other.example"},{"aud":"different-app"},{"nonce":"random"}):
            with self.subTest(changes=changes):
                self.assertIsNone(self.fixture(changes)[0])

    def test_named_role_enforcement_disables_shared_keys(self):
        sid,_,_=self.fixture()
        srv=LimitedServer(("127.0.0.1",0),handler_for(0,self.store,"pilot.example",self.auth))
        th=Thread(target=srv.serve_forever,daemon=True);th.start()
        try:
            def req(method,path,headers,body=None):
                c=HTTPConnection(*srv.server_address,timeout=4)
                try:
                    c.request(method,path,body,{"Host":"pilot.example",**headers})
                    r=c.getresponse(); return r.status,dict(r.getheaders()),r.read()
                finally:c.close()
            h={"Cookie":"__Host-sgrid_session="+sid}
            self.assertEqual(req("GET","/api/uploads",{"Authorization":"Bearer "+self.legacy})[0],401)
            self.assertEqual(req("GET","/api/uploads",h)[0],200)
            self.assertEqual(req("GET","/api/audit",h)[0],403)
            h.update({"X-SmartGrid-Upload":"1","Origin":"https://pilot.example","Content-Type":"text/csv"})
            self.assertEqual(req("POST","/api/analyze",h,b"test file")[0],403)
            status,head,_=req("POST","/api/session/logout",h)
            self.assertEqual(status,200);self.assertIn("Max-Age=0",head["Set-Cookie"])
            self.assertEqual(req("GET","/api/uploads",h)[0],401)
        finally:
            srv.shutdown();srv.server_close();th.join()

    def test_revoked_or_read_only_actor_cannot_commit_a_write(self):
        sid,_,_=self.fixture()
        with self.assertRaises(PermissionError):
            self.store.save(self.tenant,b"test",{"rows":1},actor=self.uid,session_proof=digest(sid))
        with self.store.connect() as c:
            c.execute("UPDATE named_user SET role='analyst' WHERE id=?",(self.uid,))
        rid=self.store.save(self.tenant,b"test",{"rows":1},actor=self.uid,session_proof=digest(sid))["id"]
        with self.assertRaises(PermissionError):
            self.store.delete(self.tenant,rid,actor=self.uid,session_proof=digest(sid))
        self.auth.revoke(self.uid)
        with self.assertRaises(PermissionError):
            self.store.save(self.tenant,b"test",{"rows":1},actor=self.uid,session_proof=digest(sid))

    def test_bootstrap_is_one_time_and_has_no_demo_key(self):
        fresh=Store(self.root/"bootstrap",external_key=self.external)
        operations.initialize(fresh)
        identity=NamedAuth(fresh,CONFIG)
        uid=identity.bootstrap_owner("verified-owner")
        self.assertEqual(identity.bootstrap_owner("verified-owner"),uid)
        with self.assertRaises(RuntimeError):
            identity.bootstrap_owner("different-person")
        with fresh.connect() as c:
            self.assertEqual(c.execute("SELECT role FROM named_user WHERE id=?",(uid,)).fetchone(),("owner",))
            self.assertEqual(c.execute("SELECT key_expires FROM companies").fetchone(),(0,))
        self.assertTrue(identity.revoke(uid))
        with self.assertRaises(RuntimeError):
            identity.bootstrap_owner("verified-owner")

    def test_backup_restores_encrypted_payloads_and_audit_without_sessions(self):
        self.assertFalse(self.store.keypath.exists())
        sid,_,_=self.fixture()
        payload=b"synthetic test readings that must not be in a snapshot in plaintext"
        with self.store.connect() as c:
            c.execute("UPDATE named_user SET role='analyst' WHERE id=?",(self.uid,))
        rid=self.store.save(self.tenant,payload,{"rows":1},actor=self.uid,session_proof=digest(sid))["id"]
        snap=operations.create_backup(self.store,self.root/"snapshot.sqlite")
        self.assertNotIn(payload,snap.read_bytes())
        backup=operations.restore_new(snap,self.root/"recovery",self.external)
        self.assertEqual(backup.load(self.tenant,rid,source=True),payload)
        self.assertIsNone(backup.load(self.other,rid,source=True))
        self.assertIsNone(NamedAuth(backup,CONFIG).session(sid))
        self.assertEqual(operations.recent(backup,self.tenant,1)[0]["action"],"upload.created")
        self.assertEqual(operations.recent(backup,self.other),[])
        with self.assertRaises(FileExistsError):
            operations.restore_new(snap,self.root/"recovery",self.external)
        wrong=base64.b64encode(secrets.token_bytes(32)).decode()
        with self.assertRaises(RuntimeError):
            operations.restore_new(snap,self.root/"wrong-key",wrong)
        self.assertFalse((self.root/"wrong-key"/"uploads.sqlite3").exists())

if __name__=="__main__":
    unittest.main()
