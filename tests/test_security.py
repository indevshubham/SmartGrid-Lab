import json
import tempfile
from http.client import HTTPConnection
from threading import Thread
from unittest import TestCase
from unittest.mock import patch
from company_dashboard import LimitedServer, RateLimit, handler_for
from smartgrid.storage import StorageFull, Store

class RateLimits(TestCase):
    def test_refill_and_bound(self):
        clock=[0]
        bucket=RateLimit(2,10,max_keys=1,clock=lambda:clock[0])
        self.assertTrue(bucket.take("a"))
        self.assertTrue(bucket.take("a"))
        self.assertFalse(bucket.take("a"))
        self.assertFalse(bucket.take("b"))
        clock[0]=5
        self.assertTrue(bucket.take("a"))
        clock[0]=16
        self.assertTrue(bucket.take("b"))

class SecurityChecks(TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.store=Store(temp.name)
        self.cid,self.key=self.store.new_company("Test Workspace")
        self.server=LimitedServer(("127.0.0.1",0),handler_for(0,self.store,"pilot.example.com"))
        self.thread=Thread(target=self.server.serve_forever,daemon=True)
        self.thread.start()
        self.addCleanup(self._close)

    def _close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join()

    def req(self,method,path,*,token=None,headers=None,body=None):
        headers={"Host":"pilot.example.com",**(headers or {})}
        if token: headers["Authorization"]="Bearer "+token
        c=HTTPConnection(*self.server.server_address,timeout=5)
        try:
            c.request(method,path,body,headers)
            r=c.getresponse()
            return r.status,dict(r.getheaders()),r.read()
        finally:
            c.close()

    def test_document_has_security_headers(self):
        status,head,_=self.req("GET","/")
        self.assertEqual(status,200)
        self.assertEqual(head["Strict-Transport-Security"],"max-age=31536000")
        self.assertEqual(head["X-Frame-Options"],"DENY")
        self.assertIn("default-src 'none'",head["Content-Security-Policy"])
        self.assertIn("no-store",head["Cache-Control"])
        self.assertEqual(head["Cross-Origin-Resource-Policy"],"same-origin")

    def test_access_control_and_failed_attempt_limit(self):
        for _ in range(8):
            self.assertEqual(self.req("GET","/api/uploads")[0],401)
        status,head,_=self.req("GET","/api/uploads")
        self.assertEqual(status,429)
        self.assertEqual(head["Retry-After"],"60")
        status,_,body=self.req("GET","/api/uploads",token=self.key)
        self.assertEqual(status,200)
        self.assertEqual(json.loads(body)["uploads"],[])

    def test_upload_policy(self):
        header={"Origin":"https://pilot.example.com","X-SmartGrid-Upload":"1","Content-Type":"text/csv"}
        self.assertEqual(self.req("POST","/api/analyze",token=self.key,headers={**header,"Origin":"https://other.example"},body=b"bad")[0],403)
        self.assertEqual(self.req("POST","/api/analyze",token=self.key,headers={**header,"Content-Type":"text/plain"},body=b"bad")[0],415)
        self.assertEqual(self.req("POST","/api/analyze",token=self.key,headers={**header,"Content-Length":"6000001"})[0],413)
        for _ in range(4):
            self.assertEqual(self.req("POST","/api/analyze",token=self.key,headers=header,body=b"bad")[0],422)
        self.assertEqual(self.req("POST","/api/analyze",token=self.key,headers=header,body=b"bad")[0],429)

    def test_key_rotation_expiration_and_storage_budget(self):
        cid,key=self.store.new_company("Expiring Test",days=1,now=100)
        self.assertIsNotNone(self.store.authenticate(key,now=101))
        self.assertIsNone(self.store.authenticate(key,now=86500))
        new=self.store.rotate(cid,days=1,now=90000)
        self.assertIsNone(self.store.authenticate(key,now=90001))
        self.assertEqual(self.store.authenticate(new,now=90001)["id"],cid)
        with patch("smartgrid.storage.MAX_SERVICE_BYTES",1):
            with self.assertRaises(StorageFull):
                self.store.save(self.cid,b"sample",{"rows":1})
