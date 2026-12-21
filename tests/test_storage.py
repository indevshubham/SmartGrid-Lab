import tempfile
import unittest
from pathlib import Path
from cryptography.exceptions import InvalidTag
from smartgrid.storage import Store

class StorageTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name)
        self.store=Store(self.root,retention_days=1)
        self.a,self.ka=self.store.new_company("Test Company A")
        self.b,self.kb=self.store.new_company("Test Company B")
        self.data=b"private synthetic raw energy record"
        self.result={"rows":1,"description":"private synthetic result"}
        self.run=self.store.save(self.a,self.data,self.result,now=100)["id"]

    def test_company_isolation_and_persistence(self):
        other=Store(self.root,retention_days=1)
        self.assertEqual(other.authenticate(self.ka)["id"],self.a)
        self.assertIsNone(other.authenticate("invalid"))
        self.assertEqual(other.history(self.b,now=120),[])
        self.assertIsNone(other.load(self.b,self.run,now=120))
        self.assertIsNone(other.load(self.b,self.run,now=120,source=True))
        self.assertFalse(other.delete(self.b,self.run))
        self.assertEqual(other.load(self.a,self.run,now=120),self.result)
        self.assertEqual(other.load(self.a,self.run,now=120,source=True),self.data)

    def test_tokens_and_payloads_do_not_appear_plaintext(self):
        db=self.store.db.read_bytes()
        self.assertNotIn(self.ka.encode(),db)
        self.assertNotIn(self.data,db)
        self.assertNotIn(b"private synthetic result",db)

    def test_retention_and_revocation(self):
        limit=100+86400
        self.assertIsNotNone(self.store.load(self.a,self.run,now=limit-1))
        self.assertIsNone(self.store.load(self.a,self.run,now=limit))
        self.assertEqual(self.store.history(self.a,now=limit),[])
        self.assertEqual(self.store.purged(now=limit),1)
        self.assertTrue(self.store.revoke(self.a))
        self.assertIsNone(self.store.authenticate(self.ka))
        with self.assertRaises(PermissionError):
            self.store.save(self.a,self.data,self.result,now=120)

    def test_data_is_bound_to_company_run_and_field(self):
        payload=self.store.seal(self.data,self.a,self.run,"csv")
        with self.assertRaises(InvalidTag):
            self.store.open(payload,self.b,self.run,"csv")
        with self.assertRaises(InvalidTag):
            self.store.open(payload,self.a,self.run,"result")

