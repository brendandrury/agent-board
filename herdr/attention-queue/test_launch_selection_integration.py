"""Race after CLI preflight + durable reservation but before adapter lookup."""
import argparse
from datetime import date, timedelta
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import monitor_commands
import monitor_launch as launch
import queue_cli as q
import task_workers as workers


class LaunchSelectionIntegration(unittest.TestCase):
    def test_monitor_and_worker_refuse_a_reconfigured_tier_before_herdr(self):
        with tempfile.TemporaryDirectory() as tmp:
            home=Path(tmp); evidence=home/"wt/REPORT.md";evidence.parent.mkdir();evidence.write_text("fixture")
            report=dict(id="sample",title="Sample",origin="unassigned",owner="Unassigned",by="fixture",
                        state="moving",lane="other",source="wt/REPORT.md",sha256=q.digest("wt/REPORT.md",home),
                        checked=q.stamp(),why="synthetic test",next="test adapter")
            seed=home/"seed.json"; seed.write_text(json.dumps(dict(version=1,streams=[report])))
            db=q.connect(home/"state",seed,home); self.addCleanup(db.close)
            config=home/"tiers.json"
            def write_config(model):
                config.write_text(json.dumps(dict(version=1,cwd=str(home),tiers=[dict(id="same",label=model,
                    normal_until=(date.today()+timedelta(days=2)).isoformat(),argv=["/bin/echo",model])])))
                config.chmod(0o600)
            parser=argparse.ArgumentParser();sub=parser.add_subparsers(dest="cmd",required=True)
            monitor_commands.parsers(sub);workers.parsers(sub)
            with patch.object(launch,"config_path",return_value=config),patch.object(launch,"_hc",return_value="/bin/echo"), \
                 patch.object(launch,"_run_json",side_effect=AssertionError("no external launcher")) as external:
                for role in ("monitor","worker"):
                    with self.subTest(role=role):
                        write_config("Alpha"); token=launch.list_tiers()[0]["configRevision"]
                        fn="launch" if role=="monitor" else "launch_worker"; original=getattr(launch,fn)
                        def after_reservation(*args):
                            self.assertFalse(db.in_transaction)
                            write_config("Beta")
                            return original(*args)
                        argv=(["monitor","spawn","same","--generation","0"] if role=="monitor" else
                              ["worker","spawn","sample","same","--revision",str(workers.worker(db,report,home,q)["revision"])])
                        a=parser.parse_args([*argv,"--config-revision",token])
                        with patch.object(launch,fn,side_effect=after_reservation) as adapter:
                            result=(monitor_commands.run(db,a,q) if role=="monitor" else workers.run(db,a,q,home))
                        adapter.assert_called_once()
                        self.assertEqual(result.get("status",result.get("state")),"failed")
                        self.assertIsNone(monitor_commands.panel(db)["reservation"])
                        self.assertIsNone(workers.worker(db,report,home,q)["reservation"])
                        external.assert_not_called()
