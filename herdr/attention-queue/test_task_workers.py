"""Synthetic worker lifecycle. All adapters mocked; no real Herdr actions."""
import argparse
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import queue_cli as q
import routing
import task_workers as w


class WorkerFixture(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home=Path(tmp.name)
        self.file=self.home/"wt/synthetic.md"
        self.file.parent.mkdir()
        self.file.write_text("synthetic evidence only")
        self.r=dict(id="orange",state="moving",owner="Unassigned",origin="original",asks=[],
                    source="wt/synthetic.md",sha256=q.digest("wt/synthetic.md",self.home),
                    title="Private title",why="Private reason",next="Private next step",checked=q.stamp())
        dbpath=self.home/"synthetic.sqlite3"
        self.db,self.other=(sqlite3.connect(str(dbpath),timeout=0) for _ in range(2))
        for db in (self.db,self.other):
            self.addCleanup(db.close); db.row_factory=sqlite3.Row
        self.db.executescript("CREATE TABLE streams(id TEXT PRIMARY KEY,data TEXT);"
                              "CREATE TABLE plans(stream TEXT PRIMARY KEY,data TEXT);")
        routing.init_routes(self.db); w.init(self.db)
        with self.db:
            q.put(self.db,self.r)
        self.revision_token="a"*64
        self.tiers=self.mock(w.monitor_launch,"list_tiers",return_value=[dict(id="t",available=True,configRevision=self.revision_token)])
        self.launch=self.mock(w.monitor_launch,"launch_worker",
                              return_value=dict(status="launched",terminal="ta",created_ms=1234))
        self.who="ta";self.birth=1234;self.mode="pty"
        self.mock(routing,"register_route",side_effect=self.register)
        self.mock(routing,"can_receive",side_effect=self.can_read)
        self.mock(routing,"_capture",side_effect=AssertionError("no real probes"))

    def mock(self,obj,name,**kwargs):
        p=patch.object(obj,name,**kwargs)
        self.addCleanup(p.stop)
        return p.start()

    def register(self,db,candidate,terminal):
        if self.who!=terminal: raise ValueError("not my terminal")
        t=routing._Target(self.who,self.birth,1,2,3,"birth","codex")
        db.execute("INSERT INTO aq_recipient_routes VALUES(?,?,?,?,?,?,?,?,?,?)",(candidate,*t,self.mode,""))

    def can_read(self,db,candidate):
        row=routing._read(db,candidate)
        return bool(row and row[0].terminal==self.who and row[0].created_ms==self.birth and
                    not routing.route_retired(db,candidate))

    def view(self,db=None):
        return w.worker(db or self.db,self.r,self.home,q)

    def command(self,*argv):
        p=argparse.ArgumentParser(); w.parsers(p.add_subparsers(dest="cmd"))
        return w.run(self.db,p.parse_args(["worker",*argv]),q,self.home)

    def start(self):
        resp=self.command("spawn","orange","t","--revision",str(self.view()["revision"]),"--config-revision",self.revision_token)
        self.candidate=self.launch.call_args.args[3]
        return resp["reservation"]

    def claim(self,rid):
        return self.command("claim",self.candidate,"--reservation",str(rid),"--terminal","ta","--eligible")

    def change(self,**fields):
        with self.db:
            self.r.update(fields); q.put(self.db,self.r)

class WorkerTests(WorkerFixture):
    def test_conservative_discovery_no_background_launch(self):
        for owner in ("Rowan", "Unassigned until Rowan returns", "Unknown","Team / none","?"):
            self.change(owner=owner,origin="unassigned")
            p=self.view(); self.assertFalse(p["unassigned"]); self.assertFalse(p["available"])
        for owner in ("No owner","unowned","NONE","  Unassigned "):
            self.change(owner=owner,origin="original")
            self.assertTrue(self.view()["available"])
        for state in ("complete","parked","scheduled","stale"):
            self.change(state=state)
            self.assertFalse(self.view()["available"])
        self.change(state="blocked")
        self.file.write_text("new, not reviewed")
        self.assertFalse(self.view()["available"])
        self.launch.assert_not_called()

    def test_revision_prevents_report_and_plan_aba_and_rechecks_freshness(self):
        for op in ("report","plan"):
            old=self.view()["revision"]
            if op=="report":
                self.change(owner="Someone"); self.change(owner="Unassigned")
            else:
                with self.other:
                    self.other.execute("INSERT INTO plans VALUES('orange','{}')")
                    self.other.execute("DELETE FROM plans")
            self.assertGreater(self.view()["revision"],old)
            with self.assertRaisesRegex(ValueError,"changed"):
                w.spawn(self.db,"orange","t",old,self.home,q,self.revision_token)
        self.file.write_text("unreviewed evidence")
        with self.assertRaisesRegex(ValueError,"fresh"):
            self.start()
        self.launch.assert_not_called()

    def test_committed_reservation_blocks_second_launch_and_late_results_cannot_revive_cancel(self):
        def in_flight(tier,rid,sid,name,token):
            p=self.view(self.other)
            self.assertEqual(p["state"],"launching")
            self.assertEqual(p["reservation"],rid)
            self.assertFalse(p["available"])
            self.assertRegex(name,r"^worker-[0-9a-f]{16}$")
            with self.assertRaisesRegex(ValueError,"already"):
                w.spawn(self.other,sid,tier,p["revision"],self.home,q,token)
            w.end(self.other,sid,rid,"cancel",confirm=True)
            return dict(status="launched",terminal="ta",created_ms=1234)
        self.launch.side_effect=in_flight
        self.start()
        self.assertTrue(self.view()["available"])
        self.launch.assert_called_once()
        h=self.command("history","orange")["attempts"]
        self.assertEqual([x["action"] for x in h],["reserved","cancelled","late-started"])
        self.assertEqual(h[-1]["terminal"],"ta")

    def test_uncertain_and_definite_prelaunch_failures_are_distinct(self):
        self.launch.return_value={"status":"launched","terminal":"other/ta","created_ms":0}
        rid=self.start()
        self.assertEqual(self.view()["state"],"unknown")
        with self.assertRaises(ValueError):
            self.start()
        with self.assertRaises(ValueError):
            w.end(self.db,"orange",rid,"cancel",confirm=False)
        self.command("cancel","orange","--reservation",str(rid),"--confirm")
        self.launch.return_value={"status":"failed"}
        later=self.start()
        self.assertGreater(later,rid)
        self.assertTrue(self.view()["available"])
        with self.assertRaises(ValueError):
            w.end(self.db,"orange",rid,"cancel",confirm=True)
        self.tiers.return_value=[]
        with self.assertRaisesRegex(ValueError,"Unknown tier"):
            self.start()
        self.assertEqual(self.launch.call_count,2)

    def test_changed_config_does_not_reserve_same_named_worker(self):
        self.tiers.return_value[0]["configRevision"]="b"*64
        with self.assertRaisesRegex(ValueError,"choose the tier again"): self.start()
        self.assertIsNone(self.view()["reservation"]); self.launch.assert_not_called()

    def test_only_launched_pty_can_claim_updated_report_refuses_without_binding(self):
        rid=self.start()
        p=self.view(); self.assertEqual(p["state"],"started"); self.assertIsNone(p["holder"])
        self.assertFalse(p["available"])
        with self.assertRaises(ValueError): w.claim(self.db,self.candidate,rid,"ta",False,self.home,q)
        with self.assertRaises(ValueError): w.claim(self.db,self.candidate,rid,"tb",True,self.home,q)
        for birth,mode in [(1234,"daemon"),(999,"pty")]:
            self.birth,self.mode=birth,mode
            with self.assertRaisesRegex(ValueError,"prove"):
                self.claim(rid)
            self.assertFalse(routing.route_bound(self.db,self.candidate))
        self.birth,self.mode=1234,"pty"
        with self.assertRaises(ValueError):
            self.command("brief","orange","--as",self.candidate)
        self.change(owner="Another"); self.change(owner="Unassigned")
        with self.assertRaisesRegex(ValueError,"changed"):
            self.claim(rid)
        self.assertFalse(routing.route_bound(self.db,self.candidate))
        self.assertTrue(self.view()["contextChanged"])

    def test_brief_verified_claim_only_human_owner_provenance_unchanged(self):
        rid=self.start(); self.claim(rid)
        self.assertEqual(self.view()["holder"],self.candidate)
        self.assertTrue(w.is_holder(self.db,"orange",self.candidate))
        self.assertEqual(q.get(self.db,"orange")["origin"],"original")
        brief=self.command("brief","orange","--as",self.candidate)
        self.assertEqual(brief["task"]["title"],"Private title")
        self.assertNotIn("events",brief["task"]); self.assertNotIn("asks",brief["task"])
        self.who="tb"
        self.assertFalse(w.is_holder(self.db,"orange",self.candidate))
        with self.assertRaises(ValueError): self.command("brief","orange","--as",self.candidate)
        with self.assertRaises(ValueError): w.end(self.db,"orange",rid,"leave",actor=self.candidate)
        self.who="ta"; self.change(owner=self.candidate)
        self.assertEqual(self.command("brief","orange","--as",self.candidate)["holder"],self.candidate)
        self.file.write_text("new evidence")
        with self.assertRaisesRegex(ValueError,"stale"): self.command("brief","orange","--as",self.candidate)
        self.assertTrue(w.is_holder(self.db,"orange",self.candidate))  # can re-review
        self.change(owner="New person")
        self.assertFalse(w.is_holder(self.db,"orange",self.candidate))
        self.command("leave","orange","--reservation",str(rid),"--as",self.candidate)
        self.assertFalse(self.view()["available"])  # named owner never implicitly cleared
        self.assertEqual(self.view()["state"],"assigned")
        self.launch.assert_called_once()

    def test_reconciled_departure_without_kill_or_auto_spawn(self):
        rid=self.start(); self.claim(rid)
        self.who="tb"
        with self.assertRaises(ValueError): w.end(self.db,"orange",rid,"cancel",confirm=True)
        with self.assertRaises(ValueError): w.end(self.db,"orange",rid,"release",confirm=False)
        self.command("release","orange","--reservation",str(rid),"--confirm")
        self.assertTrue(self.view()["available"])
        with self.assertRaises(ValueError): self.claim(rid)
        self.launch.assert_called_once()


if __name__ == "__main__":
    unittest.main()
