"""Synthetic editor handoff. Never launches, wakes or queries a real agent."""
import argparse
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import monitor_role
import queue_cli as q
import routing
import stream_editors as e


class EditorTests(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        path=Path(tmp.name)/"synthetic.sqlite"
        self.db,self.second=(sqlite3.connect(str(path),timeout=0) for _ in range(2))
        for db in (self.db,self.second):
            self.addCleanup(db.close); db.row_factory=sqlite3.Row
        self.r=dict(id="red",origin="a",owner="Human owner",asks=[dict(text="Original?",origin="old-ask")])
        self.db.execute("CREATE TABLE streams(id TEXT PRIMARY KEY,data TEXT NOT NULL)")
        self.db.execute("INSERT INTO streams VALUES(?,?)",("red",json.dumps(self.r)))
        self.db.execute("INSERT INTO streams VALUES(?,?)",("blue",json.dumps(dict(self.r,id="blue",origin="c"))))
        routing.init_routes(self.db); monitor_role.init_role(self.db); e.init(self.db)
        for i,slug in enumerate(("a","b","c","monitor","next-monitor"),10):
            self.enroll(slug,i)
        self.db.commit()
        self.who="a"; self.health="live"
        for attr,effect in [
            ("can_receive",lambda db,s:s==self.who and not routing.route_retired(db,s)),
            ("route_health",lambda db,s:self.health),
            ("notify_route",AssertionError("editor offers must not send")),
            ("_capture",AssertionError("no real Herdr probes in unit tests"))]:
            p=patch.object(routing,attr,side_effect=effect);p.start();self.addCleanup(p.stop)
        self.parser=argparse.ArgumentParser()
        e.parsers(self.parser.add_subparsers(dest="cmd"))

    def enroll(self,slug,i):
        target=routing._Target("t"+str(i),i,10*i,10*i+1,10*i+1,"birth","claude-code")
        self.db.execute("INSERT INTO aq_recipient_routes VALUES(?,?,?,?,?,?,?,?,?,?)",(slug,*target,"pty",""))

    def cmd(self,*args,db=None):
        return e.run(db or self.db,self.parser.parse_args(["editor",*args]),q)

    def offer(self,rev=0,who="a",to="b"):
        return self.cmd("offer","red",to,"--as",who,"--revision",str(rev))

    def finish(self,id,action="accept",who="b",sid="red"):
        return self.cmd(action,sid,"--offer",str(id),"--as",who)

    def monitor(self):
        self.who="monitor"
        return monitor_role.acquire(self.db,"monitor",0)["generation"]

    def recover(self,rev=0,gen=1,actor="monitor",to="b",replace=None):
        opts=("--replace-offer",str(replace)) if replace else ()
        return self.cmd("recover","red",to,"--as",actor,"--generation",str(gen),"--revision",str(rev),
                        "--reason","Synthetic departure","--evidence","Synthetic check result",*opts)

    def test_default_verified_filer_and_two_phase_handoff_only_on_one_stream(self):
        self.assertEqual(e.current(self.db,self.r),"a")
        self.assertTrue(e.is_editor(self.db,self.r,"a"))
        self.who="b"
        self.assertFalse(e.is_editor(self.db,dict(self.r,origin="b"),"b"))  # forged incoming row
        with self.assertRaises(ValueError): self.offer(who="a")
        self.who="a"
        s=self.offer()
        self.assertEqual((s["editor"],s["offer"]["to"],s["revision"]),("a","b",1))
        self.assertTrue(e.is_editor(self.db,self.r,"a"))
        self.assertNotIn("reason",s["offer"])
        oid=s["offer"]["id"]
        with self.assertRaises(ValueError): self.finish(oid)
        self.who="b"
        with self.assertRaises(ValueError): self.finish(oid,sid="blue")
        self.assertFalse(e.is_editor(self.db,self.r,"b"))
        s=self.finish(oid)
        self.assertEqual((s["editor"],s["offer"],s["revision"]),("b",None,2))
        self.assertTrue(e.is_editor(self.second,self.r,"b"))
        self.assertEqual(e.current(self.db,{"id":"blue"}),"c")
        self.who="a"; self.assertFalse(e.is_editor(self.db,self.r,"a"))
        self.assertEqual(q.get(self.db,"red"),self.r)  # no report/origin/ask changes
        self.assertEqual(self.cmd("show","red")["history"][0]["state"],"accepted")

    def test_critical_writer_guard_and_offer_aba(self):
        first=self.offer()["offer"]["id"]
        self.who="b"
        self.finish(first,"decline")
        self.who="a"
        with self.assertRaisesRegex(ValueError,"revision"): self.offer(1)
        second=self.offer(2)["offer"]["id"]
        self.assertGreater(second,first)
        with self.assertRaises(ValueError): self.finish(first,"cancel",who="a")
        self.who="b"
        with self.assertRaises(ValueError): self.finish(first)
        self.who="a"
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.assertTrue(e.is_editor(self.db,self.r,"a"))
            self.who="b"
            with self.assertRaises(sqlite3.OperationalError):
                self.cmd("accept","red","--offer",str(second),"--as","b",db=self.second)
        self.who="a"
        self.finish(second,"cancel",who="a")
        self.assertEqual(self.cmd("show","red")["history"][0]["state"],"cancelled")

    def test_initial_offer_shares_filing_rollback_and_does_not_grant(self):
        r=dict(self.r,id="new")
        with self.assertRaisesRegex(ValueError,"transaction"):
            e.initial(self.db,r,"a","b",q)
        with self.assertRaisesRegex(ValueError,"register"):
            with self.db:
                self.db.execute("BEGIN IMMEDIATE")
                q.put(self.db,r)
                e.initial(self.db,r,"a","not-registered",q)
        self.assertFalse(self.second.execute("SELECT 1 FROM streams WHERE id='new'").fetchone())
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            q.put(self.db,r)
            s=e.initial(self.db,r,"a","b",q)
            self.assertEqual(s["editor"],"a")
            self.assertEqual(s["offer"]["kind"],"handoff")
        self.who="b"
        self.assertFalse(e.is_editor(self.db,r,"b"))
        self.finish(s["offer"]["id"],sid="new")
        self.assertTrue(e.is_editor(self.db,r,"b"))

    def test_recipient_prebound_non_retired_and_not_alias(self):
        for to in ("not-enrolled","a","unassigned"):
            with self.assertRaises(ValueError): self.offer(to=to)
        with self.db:
            self.enroll("alias-a",10)
            self.db.execute("INSERT INTO aq_retired_routes VALUES('c','test','now')")
        for to in ("alias-a","c"):
            with self.assertRaises(ValueError): self.offer(to=to)
        oid=self.offer()["offer"]["id"]
        with self.db: self.db.execute("INSERT INTO aq_retired_routes VALUES('b','test','now')")
        self.who="b"
        with self.assertRaises(ValueError): self.finish(oid)
        self.who="a"; self.finish(oid,"cancel",who="a")

    def test_only_on_duty_monitor_can_nominate_after_positive_loss(self):
        self.monitor()
        for h in ("unknown","live","done"):  # no stale/idle recovery shortcut
            self.health=h
            with self.assertRaisesRegex(ValueError,"not proven"): self.recover()
        self.health="gone"
        self.who="c"
        with self.assertRaises(ValueError): self.recover()
        self.who="monitor"
        with self.assertRaises(ValueError): self.recover(gen=0)
        with self.assertRaises(ValueError): self.recover(to="monitor")
        oid=self.recover()["offer"]["id"]
        self.assertEqual(e.current(self.db,self.r),"a")  # monitor did not take rights
        self.who="b"; self.health="unknown"
        with self.assertRaisesRegex(ValueError,"unavailable"): self.finish(oid)
        self.health="gone"; self.finish(oid)
        self.assertEqual(e.current(self.db,self.r),"b")

    def test_stale_monitor_recovery_must_be_renominated_exactly(self):
        self.monitor()
        with self.db: self.db.execute("INSERT INTO aq_retired_routes VALUES('a','test','now')")
        old=self.recover()["offer"]["id"]
        monitor_role.leave(self.db,"monitor",1)
        self.who="b"
        with self.assertRaisesRegex(ValueError,"monitor changed"): self.finish(old)
        self.who="next-monitor"; monitor_role.acquire(self.db,"next-monitor",2)
        with self.assertRaisesRegex(ValueError,"Pending"): self.recover(1,3,"next-monitor")
        new=self.recover(1,3,"next-monitor",replace=old)["offer"]["id"]
        self.who="b"
        with self.assertRaises(ValueError): self.finish(old)
        self.finish(new)
        history=self.cmd("show","red")["history"]
        self.assertEqual([x["state"] for x in history],["accepted","superseded"])
        self.assertEqual(history[0]["monitorGeneration"],3)

    def test_missing_unbound_editor_is_not_dead_evidence(self):
        self.monitor()
        with self.db:
            self.db.execute("UPDATE streams SET data=? WHERE id='red'",(json.dumps(dict(self.r,origin="unassigned")),))
        self.health="gone"  # even a faulty probe can't convert an absent binding into proof
        with self.assertRaisesRegex(ValueError,"not proven"): self.recover()
        self.assertIsNone(e.status(self.db,self.r)["offer"])

    def move(self,*ids,old="a",new="b",actor="c",preview=False):
        return self.cmd("reassign",*ids,"--from",old,"--to",new,"--as",actor,"--reason","Known shift handoff",
                        *(["--preview"] if preview else []))

    def test_normal_agent_can_reassign_to_peer_without_monitor_or_accept(self):
        original=q.get(self.db,"red")
        pending=self.offer()["offer"]["id"]
        self.who="c"
        with patch.object(routing,"route_health",side_effect=AssertionError("not a death-proof gate")):
            self.assertTrue(self.move("red",preview=True)["preview"])
            self.assertEqual(self.cmd("show","red")["reassignments"],[])
            self.assertEqual(self.cmd("show","red")["offer"]["id"],pending)
            self.move("red")
        self.who="b"; self.assertTrue(e.is_editor(self.second,self.r,"b"))
        self.assertEqual(q.get(self.db,"red"),original)  # includes owner label and original ask mailbox
        info=self.cmd("show","red")
        self.assertEqual(info["history"][0]["state"],"superseded")
        self.assertEqual(info["lastReassignment"],info["reassignments"][0])
        h=info["lastReassignment"]
        self.assertEqual((h["from"],h["to"],h["by"],h["reason"],h["supersededOffer"]),("a","b","c","Known shift handoff",pending))
        with self.assertRaises(ValueError): self.finish(pending)

    def test_batch_takeover_from_retired_editor_and_atomic_stale_failure(self):
        with self.db:
            self.db.execute("INSERT INTO aq_retired_routes VALUES('a','old shift','now')")
            q.put(self.db,dict(self.r,id="green"))
        self.who="c"
        with self.assertRaisesRegex(ValueError,"no longer has editor"):
            self.move("red","blue",new="c")
        self.assertEqual(self.cmd("show","red")["revision"],0)
        with self.assertRaisesRegex(ValueError,"own registered session"):
            self.move("red",new="c",actor="b")
        with self.assertRaisesRegex(ValueError,"distinct"): self.move("red","red")
        with self.assertRaisesRegex(ValueError,"registered, nonretired"): self.move("red",new="unknown")
        self.move("red","green",new="c")
        self.assertTrue(all(self.cmd("show",s)["editor"]=="c" for s in ("red","green")))
        with self.assertRaisesRegex(ValueError,"nonretired"): self.move("red",old="c",new="a")


if __name__=="__main__": unittest.main()
