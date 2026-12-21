import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from smartgrid.offsite import BackupConfig, _remote, push_verified


class DriveBackupTest(unittest.TestCase):
    def setUp(self):
        self.recipient = "age1" + "q" * 58
        self.token = json.dumps({"access_token":"synthetic", "refresh_token":"dummy",
                                 "expiry":"2099-01-01T00:00:00Z"})

    def test_disabled_without_explicit_configuration(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(BackupConfig.from_env())

    def test_missing_refresh_token_fails_closed(self):
        with patch.dict(os.environ, {"SMARTGRID_BACKUP_PROVIDER":"drive",
                                     "SMARTGRID_BACKUP_RECIPIENT":self.recipient,
                                     "SMARTGRID_BACKUP_DRIVE_TOKEN":'{"access_token":"short-lived"}'},clear=True):
            with self.assertRaisesRegex(ValueError,"approved OAuth"):
                BackupConfig.from_env()

    def test_appdata_scope_and_remote_round_trip(self):
        with patch.dict(os.environ, {"SMARTGRID_BACKUP_PROVIDER":"drive",
                                     "SMARTGRID_BACKUP_RECIPIENT":self.recipient,
                                     "SMARTGRID_BACKUP_DRIVE_TOKEN":self.token,
                                     "SMARTGRID_MASTER_KEY":"not passed to rclone",
                                     "SMARTGRID_BACKUP_DRIVE_CLIENT_ID":"test.apps.googleusercontent.com",
                                     "SMARTGRID_BACKUP_DRIVE_CLIENT_SECRET":"synthetic-client-secret"},clear=True):
            cfg=BackupConfig.from_env()
            cmd, env = _remote(cfg)
        self.assertEqual(env["RCLONE_CONFIG_SG_OFFSITE_SCOPE"], "drive.appfolder")
        self.assertNotIn(self.token, cmd)
        self.assertNotIn("synthetic-client-secret",cmd)
        self.assertEqual(env["RCLONE_CONFIG_SG_OFFSITE_CLIENT_ID"],"test.apps.googleusercontent.com")
        self.assertNotIn("SMARTGRID_MASTER_KEY",env)
        with tempfile.TemporaryDirectory() as t:
            src=Path(t)/"sample.age"
            src.write_bytes(b"test-ciphertext")
            dest="sg_offsite:smartgrid/daily/sample.age"
            def transfer(args, environment):
                self.assertEqual(environment["RCLONE_CONFIG_SG_OFFSITE_TOKEN"],self.token)
                if args[-1]==dest:
                    self.assertIn("--immutable",args)
                else:
                    self.assertEqual(args[-2],dest)
                    Path(args[-1]).write_bytes(b"test-ciphertext")
            with patch("smartgrid.offsite._call",side_effect=transfer) as call:
                push_verified(src,cfg,"sample.age",t)
                self.assertEqual(call.call_count,2)
