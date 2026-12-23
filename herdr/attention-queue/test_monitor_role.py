"""Synthetic protocol tests only. No real process probes, wakes, or launches."""
import json
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import monitor_role as m
import routing as r


class RoleTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = str(Path(tmp.name) / "synthetic.sqlite")
        self.db, self.other = (sqlite3.connect(path, timeout=0) for _ in range(2))
        for db in (self.db, self.other):
            self.addCleanup(db.close)
            db.row_factory = sqlite3.Row
        r.init_routes(self.db)
        m.init_role(self.db)
        self.db.execute("CREATE TABLE backlog(id INTEGER PRIMARY KEY, text TEXT)")
        self.db.execute("INSERT INTO backlog VALUES(1,'test comment')")
        self.db.commit()
        self.who, self.mode, self.birth = "ta", "pty", 100
        self.spy("register_route", self.register)
        self.spy("can_receive", self.can_receive)
        self.health = self.spy("route_health", lambda db, slug: "live")
        self.spy("notify_route", AssertionError("Role lifecycle must never wake or launch"))

    def spy(self, name, effect):
        p = patch.object(r, name, side_effect=effect)
        self.addCleanup(p.stop)
        return p.start()

    def register(self, db, slug, terminal=None):
        if terminal is not None and terminal != self.who:
            raise ValueError("not self")
        prefix = ord(self.who[-1]) * 10
        t = r._Target(self.who, self.birth, prefix, prefix+1, prefix+2, "birth", "codex")
        db.execute("INSERT OR IGNORE INTO aq_recipient_routes VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (slug, *t, self.mode, ""))
        if r._read(db,slug) != (t,self.mode,""):
            raise ValueError("immutable route")

    def can_receive(self, db, slug):
        row = r._read(db, slug)
        return row and row[0].terminal == self.who and row[0].created_ms == self.birth

    def backlog(self, db):
        return [e[0] for e in db.execute("SELECT text FROM backlog")]

    def active(self):
        return m.acquire(self.db,"a",0)

    def prepare_successor(self):
        self.who = "tb"
        with self.db:
            self.register(self.db, "b")
        self.who = "ta"

    def test_competing_acquisition_and_deferred_caller_guard(self):
        self.assertEqual(m.status(self.db)["health"], "vacant")
        s = self.active()
        self.assertEqual((s["generation"],s["slug"]), (1,"a"))
        self.who = "tb"
        for gen in (0,1):
            with self.assertRaises(ValueError):
                m.acquire(self.other,"b",gen)
        with self.assertRaises(ValueError):
            m.heartbeat(self.other,"a",1)
        self.who = "ta"
        with self.assertRaisesRegex(ValueError, "transaction"):
            m.guard(self.db,"a",1)
        with self.db:
            self.db.execute("BEGIN")
            m.guard(self.db,"a",1)
            with self.assertRaises(sqlite3.OperationalError):
                m.leave(self.other,"a",1)
        self.assertEqual(m.heartbeat(self.other,"a",1)["generation"],1)

    def test_retired_mailbox_cannot_acquire_or_be_nominated(self):
        self.prepare_successor()
        # Simulate an operator committing retirement on its own connection
        # after the CLI's optional preflight, before the role writer's fence.
        with self.other:
            self.other.execute("INSERT INTO aq_retired_routes VALUES('b','test','now')")
        self.who = "tb"
        for terminal in (None,"tb"):
            with self.assertRaisesRegex(ValueError,"retired"):
                m.acquire(self.db,"b",0,terminal=terminal)
        self.who = "ta"
        self.active()
        with self.assertRaisesRegex(ValueError,"retired"):
            m.nominate(self.db,"a",1,"b")
        self.assertIsNone(m.status(self.other,probe=False)["successor"])
        self.assertTrue(r.route_bound(self.db,"b"))

    def test_handoff_requires_incumbent_and_verified_preview_plus_accept(self):
        self.active()
        with self.assertRaisesRegex(ValueError, "register"):
            m.nominate(self.db,"a",1,"public-name")
        with self.db:
            self.register(self.db,"alias-for-a")
        with self.assertRaisesRegex(ValueError, "distinct"):
            m.nominate(self.db,"a",1,"alias-for-a")
        self.prepare_successor()
        self.who = "tb"
        with self.assertRaises(ValueError):
            m.nominate(self.db,"a",1,"b")
        self.who = "ta"
        m.nominate(self.db,"a",1,"b")
        with self.assertRaisesRegex(ValueError, "another agent"):
            m.preview(self.db,"b",1,self.backlog)
        self.who = "tb"
        with self.assertRaisesRegex(ValueError, "preview"):
            m.accept(self.db,"b",1)
        def broken(db):
            raise ValueError("cannot open backlog")
        with self.assertRaisesRegex(ValueError, "cannot open"):
            m.preview(self.db,"b",1,broken)
        self.assertFalse(m.status(self.other)["previewed"])
        self.assertTrue(r.route_bound(self.other,"b"))
        p = m.preview(self.other,"b",1,self.backlog)
        self.assertEqual((p["slug"],p["generation"],p["backlog"]), ("a",1,["test comment"]))
        self.who = "ta"
        m.heartbeat(self.db,"a",1)
        with self.assertRaises(ValueError):
            m.accept(self.db,"b",1)
        self.who = "tb"
        self.assertEqual(m.accept(self.other,"b",1)["generation"],2)
        self.who = "ta"
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            for gen in (1,2):
                with self.assertRaises(ValueError):
                    m.guard(self.db,"a",gen)
        self.assertEqual(self.backlog(self.db), ["test comment"])

    def test_leave_and_recovery_fence_preserve_mail(self):
        self.active()
        self.prepare_successor()
        m.nominate(self.db,"a",1,"b")
        self.assertEqual(m.leave(self.db,"a",1)["generation"],2)
        self.assertEqual(m.status(self.other)["health"],"vacant")
        self.who = "tb"
        with self.assertRaises(ValueError):
            m.preview(self.db,"b",1,self.backlog)
        m.acquire(self.db,"b",2)
        self.health.side_effect = lambda db, slug: "unknown"
        with self.assertRaises(ValueError):
            m.recover(self.db,3,confirm_stale=True)  # fresh, not proven gone
        with self.db:
            self.db.execute("UPDATE aq_monitor_role SET heartbeat=heartbeat-?",(m.STALE_AFTER+1,))
        self.assertTrue(m.status(self.db)["stale"])
        with self.assertRaises(ValueError):
            m.recover(self.db,3)
        self.assertEqual(m.recover(self.db,3,confirm_stale=True)["generation"],4)
        self.who = "ta"
        m.acquire(self.db,"a",4)
        self.health.side_effect = lambda db, slug: "gone"
        with self.assertRaises(ValueError):
            m.recover(self.db,3,True)
        self.assertEqual(m.recover(self.db,5)["generation"],6)
        self.assertEqual(self.backlog(self.db), ["test comment"])

    def test_launch_is_fenced_by_generation_serial_terminal_and_creation(self):
        q = m.reserve_launch(self.db,0,"fresh")
        serial = q["reservation"]
        with self.assertRaises(ValueError):
            m.acquire(self.other,"hijack",0)
        with self.assertRaises(ValueError):
            m.reserve_launch(self.other,0,"duplicate")
        with self.assertRaises(ValueError):
            m.preview(self.other,"fresh",0,self.backlog)
        for args in [(1,serial,"tb",100),(0,serial+1,"tb",100),(0,serial,"remote/tb",100),
                     (0,serial,"tb",0)]:
            with self.assertRaises(ValueError):
                m.bind_launch(self.db,*args)
        m.bind_launch(self.db,0,serial,"tb",100)
        with self.assertRaisesRegex(ValueError, "already bound"):
            m.bind_launch(self.db,0,serial,"ta",100)
        for address, birth, mode in [("ta",100,"pty"),("tb",101,"pty"),("tb",100,"daemon")]:
            self.who,self.birth,self.mode = address,birth,mode
            with self.assertRaises(ValueError):
                m.preview(self.db,"fresh",0,self.backlog)
            self.assertFalse(r.route_bound(self.other,"fresh"))
        self.who,self.birth,self.mode = "tb",100,"pty"
        self.assertTrue(m.preview(self.db,"fresh",0,self.backlog)["previewed"])
        self.assertEqual(m.accept(self.other,"fresh",0)["slug"],"fresh")
        with self.assertRaises(ValueError):
            m.cancel_launch(self.db,0,serial)

    def test_failed_handoff_launch_does_not_remove_incumbent_or_reuse_serial(self):
        self.active()
        with self.assertRaises(ValueError):
            m.reserve_launch(self.db,1,"replacement")
        s = m.reserve_launch(self.db,1,"replacement","a")
        self.assertEqual(s["slug"],"a")
        self.who = "tb"
        with self.assertRaises(ValueError):
            m.acquire(self.db,"replacement",1)
        m.cancel_launch(self.db,1,s["reservation"])
        self.who = "ta"
        later = m.reserve_launch(self.db,1,"replacement","a")
        self.assertGreater(later["reservation"],s["reservation"])
        with self.assertRaises(ValueError):
            m.cancel_launch(self.db,1,s["reservation"])
        self.assertEqual(m.heartbeat(self.db,"a",1)["slug"],"a")


class HealthTests(unittest.TestCase):
    def test_proof_of_exit_and_inconclusive_are_different(self):
        t = r._Target("ta",100,10,20,22,"birth","claude-code")
        with patch.object(r,"route_retired",return_value=False), \
             patch.object(r,"_read",return_value=(t,"pty","")), patch.object(r,"_hc",return_value="hc"), \
             patch.object(r,"_capture") as get, patch.object(r,"_inspect") as inspect, \
             patch.object(r.os,"kill") as exists, patch.object(r,"_process") as process:
            def result(**kwargs):
                return subprocess.CompletedProcess([],0,json.dumps(dict(address="ta",**kwargs)).encode())
            get.return_value = result(state="live",created_ms=100)
            inspect.return_value = t,"done"  # not grounds for recovery
            self.assertEqual(r.route_health(None,"a"),"live")
            inspect.side_effect = r._Unavailable("cannot enumerate")
            exists.side_effect = PermissionError()
            self.assertEqual(r.route_health(None,"a"),"unknown")
            exists.side_effect = ProcessLookupError()
            self.assertEqual(r.route_health(None,"a"),"gone")
            exists.side_effect = None
            process.return_value = r._Process(22,20,20,20,"new birth","claude")
            self.assertEqual(r.route_health(None,"a"),"gone")
            exists.side_effect = PermissionError()
            for state,created in [("finished",100),("live",123)]:
                get.return_value = result(state=state,created_ms=created)
                self.assertEqual(r.route_health(None,"a"),"gone")

    def test_wake_text_is_allowlisted(self):
        with self.assertRaisesRegex(ValueError, "fixed"):
            r.notify_route(None,"a",1, notice="user comment")
        self.assertRegex(r.MONITOR_NOTICE, r"^: [a-zA-Z0-9_~./ -]+$")


if __name__ == "__main__":
    unittest.main()
