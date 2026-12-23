"""Exercise the installed command grammar and dispatch isolation, not live Herdr."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
import queue_cli as q


class MonitorCLI(unittest.TestCase):
    def setUp(self):
        temp=tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        root=Path(temp.name); seed=root/"synthetic.json"; seed.write_text(json.dumps({"version":1,"streams":[]}))
        self.connect=lambda: self.original(root/"state",seed,root)
        self.original=q.connect
        self.patcher=patch.object(q,"connect",side_effect=self.connect)
        self.patcher.start(); self.addCleanup(self.patcher.stop)
    def cli(self,*words):
        with patch.object(sys,"argv",["aq","monitor",*words]):
            return q.main()
    def test_vacancy_is_read_only_and_no_impersonation(self):
        self.assertEqual(self.cli("status")["state"],"vacant")
        with self.assertRaisesRegex(ValueError,"on-duty"): self.cli("inbox")
        with self.assertRaisesRegex(ValueError,"verified on-duty"):
            self.cli("routes","--as","invented","--generation","0")
    def test_reserve_one_launch_and_cancel_uncertain_explicitly(self):
        tiers=[dict(id="fake",label="Synthetic",available=True)]
        with patch.object(q.monitor.monitor_launch,"list_tiers",return_value=tiers), patch.object(q.monitor.monitor_launch,"launch") as launch:
            launch.return_value=dict(status="unknown",reason="Ambiguous synthetic response")
            r=self.cli("spawn","fake","--generation","0")
            self.assertEqual(self.cli("status")["state"],"starting")
            with self.assertRaisesRegex(ValueError,"reserved"): self.cli("spawn","fake","--generation","0")
            self.assertEqual(launch.call_count,1)
            self.cli("cancel-launch","--reservation",str(r["reservation"]),"--generation","0","--confirm")
            self.assertEqual(self.cli("status")["state"],"vacant")
            launch.return_value=dict(status="launched",terminal="t99",created_ms=123,reason="Synthetic receipt")
            r2=self.cli("spawn","fake","--generation","0")
            self.assertGreater(r2["reservation"],r["reservation"])
            self.assertEqual(self.cli("status")["launch"],"t99")
            with self.assertRaisesRegex(ValueError,"changed"):
                self.cli("cancel-launch","--reservation",str(r["reservation"]),"--generation","0","--confirm")
            self.assertIsNone(self.cli("status")["holder"])
    def test_proven_prelaunch_failure_only_releases_its_own_reservation(self):
        tiers=[dict(id="fake",label="Synthetic",available=True)]
        with patch.object(q.monitor.monitor_launch,"list_tiers",return_value=tiers), patch.object(q.monitor.monitor_launch,"launch") as launch:
            launch.return_value=dict(status="failed",reason="No local executable")
            self.assertEqual(self.cli("spawn","fake","--generation","0")["status"],"failed")
            self.assertEqual(self.cli("status")["state"],"vacant")
            with self.assertRaisesRegex(ValueError,"Unknown"): self.cli("spawn","unconfigured","--generation","0")
            self.assertEqual(launch.call_count,1)
