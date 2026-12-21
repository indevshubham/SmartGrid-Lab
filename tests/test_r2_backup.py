import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from smartgrid.offsite import BackupConfig, _remote, push_verified


class R2BackupTest(unittest.TestCase):
    env={"SMARTGRID_BACKUP_PROVIDER":"r2",
         "SMARTGRID_BACKUP_BUCKET":"synthetic-smartgrid",
         "SMARTGRID_BACKUP_RECIPIENT":"age1"+"q"*58,
         "SMARTGRID_BACKUP_KEY_ID":"synthetic-id",
         "SMARTGRID_BACKUP_APP_KEY":"synthetic-key",
         "SMARTGRID_BACKUP_R2_ACCOUNT_ID":"b"*32}

    def test_requires_cloudflare_account_identifier(self):
        with patch.dict(os.environ,{**self.env,"SMARTGRID_BACKUP_R2_ACCOUNT_ID":"https://example.com"},clear=True):
            with self.assertRaisesRegex(ValueError,"dedicated bucket"):
                BackupConfig.from_env()

    def test_immutable_upload_and_digest_readback(self):
        with patch.dict(os.environ,self.env,clear=True):
            config=BackupConfig.from_env()
        cmd, env=_remote(config)
        self.assertEqual(env["RCLONE_CONFIG_SG_OFFSITE_ENDPOINT"],"https://"+"b"*32+".r2.cloudflarestorage.com")
        self.assertEqual(env["RCLONE_CONFIG_SG_OFFSITE_PROVIDER"],"Cloudflare")
        self.assertEqual(env["RCLONE_CONFIG_SG_OFFSITE_NO_CHECK_BUCKET"],"true")
        self.assertNotIn("synthetic-key",cmd)
        with tempfile.TemporaryDirectory() as tmp:
            source=Path(tmp)/"fixture.age"
            source.write_bytes(b"synthetic-cipher")
            remote="sg_offsite:synthetic-smartgrid/smartgrid/daily/fixture.age"
            def mocked(argv,child):
                self.assertEqual(child["RCLONE_CONFIG_SG_OFFSITE_ACCESS_KEY_ID"],"synthetic-id")
                if argv[-1]==remote:
                    self.assertIn("--immutable",argv)
                else:
                    self.assertEqual(argv[-2],remote)
                    Path(argv[-1]).write_bytes(b"wrong-cipher")
            with patch("smartgrid.offsite._call",side_effect=mocked):
                with self.assertRaisesRegex(RuntimeError,"verification failed"):
                    push_verified(source,config,"fixture.age",tmp)
