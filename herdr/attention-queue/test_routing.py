"""Offline routing contract. No test sends to Herdr or reads any terminal."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import routing as r


class HcPathTests(unittest.TestCase):
    """Discovery only: neither our stand-ins nor an installed CLI is executed."""
    def setUp(self):
        tmp=tempfile.TemporaryDirectory(); self.addCleanup(tmp.cleanup)
        base=Path(tmp.name)
        self.home=base/"home"; self.home.mkdir()
        self.parent=base/"parent path"; self.child=base/"child path"
        for path in (self.parent/"hc",self.child/"hc"):
            self.executable(path)
        self.bundled=self.home/".local/bin/hc"
        self.pin=self.home/".config/herdr-attention-queue/hc-path"
        self.pin.parent.mkdir(parents=True)
        env=patch.dict(os.environ,{"HOME":str(self.home),"PATH":str(self.parent)},clear=True)
        env.start();self.addCleanup(env.stop)

    def executable(self,path):
        path.parent.mkdir(parents=True,exist_ok=True)
        path.write_text("fixture; not to be executed")
        path.chmod(0o700)
        return path

    def configure(self,raw,mode=0o600):
        self.pin.write_bytes(raw)
        self.pin.chmod(mode)

    def test_discovery_uses_path_but_path_alone_never_enables_launch(self):
        for path in (self.parent,self.child):
            with patch.dict(os.environ,{"PATH":str(path)}):
                self.assertEqual(r._hc(),str(path/"hc"))
                with self.assertRaisesRegex(ValueError,"absolute executable path.*hc-path"):
                    r._hc(stable=True)

    def test_stable_parent_and_child_resolve_same_literal_installed_path(self):
        self.executable(self.bundled)
        chosen=self.executable(self.home/"with spaces"/"hc")
        for path in (self.parent,self.child):
            with patch.dict(os.environ,{"PATH":str(path)}):
                self.assertEqual(r._hc(stable=True),str(self.bundled))
                self.assertEqual(r._hc(),str(self.bundled))
                self.configure((str(chosen)+"\n").encode())
                self.assertEqual(r._hc(stable=True),str(chosen))
                self.assertEqual(r._hc(),str(chosen))
                self.pin.unlink()

    def test_independent_helper_with_empty_path_resolves_pane_installation(self):
        chosen=self.executable(self.home/"installation directory"/"hc")
        self.configure(str(chosen).encode())
        self.assertEqual(r._hc(stable=True),str(chosen))  # pane, conflicting hc on PATH
        child=subprocess.run([sys.executable,"-I","-B","-c",
                              "import sys;sys.path.insert(0,sys.argv[1]);import routing;print(routing._hc())",
                              str(Path(r.__file__).parent)],env={"HOME":str(self.home),"PATH":""},
                             cwd=str(self.home),capture_output=True,text=True,check=True,timeout=4)
        self.assertEqual(child.stdout.strip(),str(chosen))

    def test_invalid_explicit_pin_never_falls_back(self):
        self.executable(self.bundled)
        ok=str(self.bundled).encode()
        bad=self.home/"not-executable";bad.write_text("")
        for raw,mode in [(b"hc",0o600),(b"~/bin/hc",0o600),(b"$HOME/bin/hc",0o600),
                         (ok+b"\n\n",0o600),(ok+b"\n"+ok,0o600),(b"\xff",0o600),
                         (ok+b"\x00",0o600),(b"/"+b"x"*4096,0o600),(ok,0o644),
                         (str(bad).encode(),0o600),(str(bad.parent).encode(),0o600),
                         (str(self.home/"missing").encode(),0o600)]:
            self.configure(raw,mode)
            for stable in (False,True):
                with self.assertRaisesRegex(ValueError,"Invalid hc pin"):
                    r._hc(stable=stable)
        self.configure(ok)
        with patch.object(r.os,"getuid",return_value=os.getuid()+1):
            with self.assertRaisesRegex(ValueError,"operator-owned"):
                r._hc()

    def test_symlink_fifo_or_directory_config_is_not_an_absent_pin(self):
        self.executable(self.bundled)
        self.pin.symlink_to(self.home/"missing")
        with self.assertRaisesRegex(ValueError,"Invalid hc pin"):
            r._hc(stable=True)
        self.pin.unlink()
        os.mkfifo(self.pin,0o600)
        with self.assertRaisesRegex(ValueError,"Invalid hc pin"):
            r._hc()
        self.pin.unlink(); self.pin.mkdir()
        with self.assertRaisesRegex(ValueError,"Invalid hc pin"):
            r._hc()

    def test_nonexecutable_bundle_does_not_qualify_as_stable(self):
        self.executable(self.bundled).chmod(0o600)
        with self.assertRaisesRegex(ValueError,"hc-path"):
            r._hc(stable=True)
        self.assertEqual(r._hc(),str(self.parent/"hc"))


class RoutingTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.row_factory = sqlite3.Row
        r.init_routes(self.db)
        self.target = r._Target("ta", 12345, 10, 20, 22, "birth", "claude-code")
        self.hc = self.mock("_hc", return_value="/local/hc")
        self.env = patch.dict(os.environ, {"HC_TERMINAL_ID": "ta"}, clear=True)
        self.env.start()
        self.addCleanup(self.env.stop)
        # Fail closed if the test forgets to stub any actual system interaction.
        self.run = self.mock("subprocess.run", side_effect=AssertionError("no real commands"))
        self.inspect = self.mock("_inspect", return_value=(self.target, "idle"))
        self.lineage = [self.proc(99), self.proc(22), self.proc(20), self.proc(10)]
        self.chain = self.mock("_ancestors", side_effect=lambda *a: iter(self.lineage))

    def mock(self, name, **kwargs):
        obj = patch("routing." + name, **kwargs)
        self.addCleanup(obj.stop)
        return obj.start()

    @staticmethod
    def proc(pid, parent=1, group=20, tty_group=20, comm="sh", start="birth"):
        return r._Process(pid, parent, group, tty_group, start, comm)

    def enroll(self):
        return r.register_route(self.db, "recipient")

    def retire(self):
        self.db.execute("INSERT INTO aq_retired_routes VALUES('recipient','test','now')")

    def test_retired_route_preserves_provenance_but_revokes_self_and_wakes(self):
        self.enroll()
        self.retire()
        self.inspect.reset_mock()
        self.assertTrue(r.route_bound(self.db,"recipient"))
        self.assertFalse(r.can_receive(self.db,"recipient"))
        self.assertEqual(r.route_health(self.db,"recipient"), "gone")
        self.assertEqual(r.notify_route(self.db,"recipient",1)[0], "held")
        with self.assertRaisesRegex(ValueError,"retired"):
            self.enroll()
        self.inspect.assert_not_called()
        self.run.assert_not_called()

    def test_retirement_during_inspection_revokes_pending_checks(self):
        self.enroll()
        def retire_during_inspect(*args, **kwargs):
            self.retire()
            return self.target,"idle"
        self.inspect.side_effect = retire_during_inspect
        for op, result in [
                (lambda:r.can_receive(self.db,"recipient"), False),
                (lambda:r.notify_route(self.db,"recipient",1)[0],"held")]:
            self.db.execute("DELETE FROM aq_retired_routes")
            self.assertEqual(op(),result)
        self.db.execute("DELETE FROM aq_retired_routes")
        with self.assertRaisesRegex(ValueError,"retired"):
            self.enroll()
        self.run.assert_not_called()

    def test_enroll_is_recipient_bound_and_does_not_commit(self):
        self.assertFalse(r.route_bound(self.db, "recipient"))
        self.assertEqual(self.enroll(), {"slug":"recipient", "terminal":"ta", "app":"claude-code"})
        self.assertTrue(r.can_receive(self.db, "recipient"))
        self.assertEqual(self.enroll()["terminal"], "ta")
        self.db.rollback()
        self.assertFalse(r.route_bound(self.db, "recipient"))

    def test_wrapper_ancestor_alone_does_not_prove_caller(self):
        self.enroll()
        self.lineage = [self.proc(77), self.proc(20), self.proc(10)]
        self.assertFalse(r.can_receive(self.db, "recipient"))
        with self.assertRaises(ValueError):
            r.register_route(self.db, "other")

    def test_relaunched_agent_cannot_take_over(self):
        self.enroll()
        self.inspect.return_value = self.target._replace(agent_start="later birth"), "idle"
        self.lineage[1] = self.lineage[1]._replace(start="later birth")
        self.assertFalse(r.can_receive(self.db, "recipient"))
        with self.assertRaisesRegex(ValueError, "already bound"):
            self.enroll()
        self.assertEqual(r.notify_route(self.db, "recipient", 1)[0], "held")
        self.assertTrue(r.route_bound(self.db, "recipient"))
        self.run.assert_not_called()

    def test_changed_terminal_or_process_cannot_get_wake(self):
        self.enroll()
        for field in ("created_ms", "root_pid", "fg_pid", "agent_pid"):
            with self.subTest(field=field):
                self.inspect.return_value = self.target._replace(**{field: 501}), "working"
                self.assertEqual(r.notify_route(self.db, "recipient", 2)[0], "held")
                self.assertFalse(r.can_receive(self.db, "recipient"))
        self.run.assert_not_called()

    def test_unregistered_blocked_error_unavailable_never_send(self):
        self.assertEqual(r.notify_route(self.db, "recipient", 1)[0], "held")
        self.enroll()
        for state in ("blocked", "error"):
            self.inspect.return_value = self.target, state
            self.assertEqual(r.notify_route(self.db, "recipient", 1)[0], "held")
        self.inspect.side_effect = r._Unavailable("not verified")
        self.assertEqual(r.notify_route(self.db, "recipient", 1)[0], "held")
        self.assertFalse(r.can_receive(self.db, "recipient"))
        self.run.assert_not_called()

    def test_send_is_static_inert_and_guarded_where_supported(self):
        self.enroll()
        self.run.side_effect = None
        self.run.return_value = subprocess.CompletedProcess([], 0, b'{"started":true,"turn": 1}', b'')
        for state in ("done", "idle", "working"):
            self.inspect.return_value = self.target, state
            self.run.reset_mock()
            status, msg = r.notify_route(self.db, "recipient", "SECRET")
            self.assertEqual(status, "notified")
            self.assertIn("not acknowledged", msg)
            args, kwargs = self.run.call_args
            args = args[0]
            self.assertEqual(args, ["/local/hc", "send", "--json"] +
                             ([] if state == "done" else ["--if", state]) + ["ta", r.NOTICE])
            self.assertRegex(r.NOTICE, r"^: [a-zA-Z0-9_~./ -]+$")
            self.assertNotIn("SECRET", repr(args))
            self.assertGreater(kwargs["timeout"], 0)
            self.run.assert_called_once()

    def test_send_failure_or_timeout_is_uncertain_with_no_retry(self):
        self.enroll()
        for result in (subprocess.TimeoutExpired([], 0.1),
                       subprocess.CompletedProcess([], 1, b'sensitive', b'sensitive'),
                       subprocess.CompletedProcess([], 0, b'{"started": false, "turn": 9}', b''),
                       subprocess.CompletedProcess([], 0, b'{}', b'')):
            self.run.reset_mock()
            self.run.side_effect = [result]
            status, msg = r.notify_route(self.db, "recipient", 1)
            self.assertEqual(status, "uncertain")
            self.assertNotIn("sensitive", msg)
            self.run.assert_called_once()

    def test_trusted_codex_daemon_requires_explicit_terminal_and_same_thread(self):
        target = self.target._replace(app="codex")
        self.inspect.return_value = target, "working"
        del os.environ["HC_TERMINAL_ID"]
        thread = "11111111-2222-4333-8444-555555555555"
        os.environ["CODEX_THREAD_ID"] = thread
        self.lineage = [self.proc(100, comm="/profile/packages/app-server-daemon/releases/x/bin/codex")]
        with self.assertRaises(ValueError):
            self.enroll()
        r.register_route(self.db, "recipient", "ta")
        self.assertTrue(r.can_receive(self.db, "recipient"))
        self.assertNotIn(thread, repr(tuple(self.db.execute("SELECT * FROM aq_recipient_routes").fetchone())))
        self.lineage = [self.proc(100, comm="/somewhere/bin/codex")]
        self.assertFalse(r.can_receive(self.db, "recipient"))
        self.lineage = [self.proc(100, comm="/profile/packages/app-server-daemon/releases/x/bin/codex")]
        os.environ["HC_TERMINAL_ID"] = "tb"
        self.assertFalse(r.can_receive(self.db, "recipient"))
        del os.environ["HC_TERMINAL_ID"]
        os.environ["CODEX_THREAD_ID"] = thread.replace("1", "2")
        self.assertFalse(r.can_receive(self.db, "recipient"))
        with self.assertRaisesRegex(ValueError, "already bound"):
            r.register_route(self.db, "recipient", "ta")


class InspectionTests(unittest.TestCase):
    def setUp(self):
        self.meta = dict(address="ta", state="live", status={"app":"claude-code","state":"working"},
                         pid=10, foreground={"pid":20}, created_ms=100)
        for key, result in [("_hc", "/local/hc"), ("_capture", None), ("_process", None), ("_children", None)]:
            m = patch.object(r, key, return_value=result)
            setattr(self, key, m.start())
            self.addCleanup(m.stop)
        self.ps = {10:RoutingTests.proc(10), 20:RoutingTests.proc(20,parent=10,comm="/bin/zsh"),
                   22:RoutingTests.proc(22,parent=20,comm="claude")}
        self._process.side_effect = lambda pid, d: self.ps[pid]
        self._children.return_value = [self.ps[22]]

    def inspect(self):
        self._capture.return_value = subprocess.CompletedProcess([], 0, json.dumps(self.meta).encode(), b'')
        return r._inspect("ta", 100)

    def test_same_agent_next_turn_keeps_its_identity(self):
        self.meta["turn"] = 4
        first, _ = self.inspect()
        self.meta["turn"] = 5
        self.meta["status"]["state"] = "done"
        second, state = self.inspect()
        self.assertEqual(first, second)
        self.assertEqual(state, "done")

    def test_resolves_foreground_claude_wrapper_and_direct_codex(self):
        self.assertEqual(self.inspect()[0].agent_pid, 22)
        self.meta["status"]["app"] = "codex"
        self.ps[20] = self.ps[20]._replace(comm="/absolute/bin/codex")
        self.assertEqual(self.inspect()[0].agent_pid, 20)

    def test_refuses_sibling_or_background_jobs_and_ambiguous_wrappers(self):
        for children in ([], [self.ps[22]._replace(parent=77)], [self.ps[22]._replace(group=3)],
                         [self.ps[22]._replace(tty_group=3)], [self.ps[22], self.ps[22]._replace(pid=88)]):
            self._children.return_value = children
            with self.assertRaises(ValueError):
                self.inspect()

    def setup_caller(self):
        self.ps[90] = RoutingTests.proc(90, parent=22, group=90, tty_group=-1, comm="sh")
        self.ps[99] = RoutingTests.proc(99, parent=90, group=90, tty_group=-1, comm="python3")
        self._children.side_effect = r._ChildLookupUnavailable("pgrep restricted")
        self._capture.return_value = subprocess.CompletedProcess([], 0, json.dumps(self.meta).encode(), b'')
        getpid = patch.object(r.os, "getpid", return_value=99)
        getpid.start()
        self.addCleanup(getpid.stop)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        r.init_routes(db)
        return db

    def test_pty_self_check_survives_restricted_child_lookup(self):
        db = self.setup_caller()
        with patch.dict(os.environ, {}, clear=True):
            r.register_route(db, "agent", "ta")  # explicit locator, NOT proof
            self.assertTrue(r.can_receive(db, "agent"))
            self.assertEqual(r._read(db, "agent")[0].agent_pid, 22)
            # The sender check remains independent even from our own process.
            status, _ = r.notify_route(db, "agent", 1)
            self.assertEqual(status, "held")
            with patch.dict(os.environ, {"HC_TERMINAL_ID":"tb"}):
                self.assertFalse(r.can_receive(db, "agent"))
                with self.assertRaises(ValueError):
                    r.register_route(db, "other", "ta")
            self.ps[22] = self.ps[22]._replace(start="new birth")
            self.assertFalse(r.can_receive(db, "agent"))
            with self.assertRaisesRegex(ValueError, "already bound"):
                r.register_route(db, "agent", "ta")

    def test_self_check_rejects_sibling_shell_and_foreign_ancestors(self):
        self.setup_caller()
        changes = (
            (90, {"parent":20}),  # sibling of the foreground agent
            (22, {"parent":10}),  # under root but not the foreground wrapper
            (22, {"group":88}), (22, {"tty_group":88}),
            (20, {"group":88}), (20, {"tty_group":88}), (20, {"comm":"other-wrapper"}),
            (22, {"comm":"/bin/sh"}),  # no matching agent in chain
            (99, {"parent":1}),  # unrelated process with the same env label
        )
        for pid, fields in changes:
            with self.subTest(pid=pid, fields=fields):
                old = self.ps[pid]
                self.ps[pid] = old._replace(**fields)
                try:
                    with self.assertRaises(ValueError):
                        r._inspect("ta", 100, for_caller=True)
                finally:
                    self.ps[pid] = old

    def test_known_ambiguous_children_not_waived_for_self(self):
        self.setup_caller()
        self._children.side_effect = None
        self._children.return_value = [self.ps[22], self.ps[22]._replace(pid=23)]
        with self.assertRaises(ValueError):
            r._inspect("ta", 100, for_caller=True)

    def test_no_shell_stale_remote_or_malformed_herdr_records(self):
        for key, val in (("status", None), ("state","finished"), ("address","other/ta"),
                         ("foreground", {}), ("created_ms", False)):
            prev, self.meta[key] = self.meta[key], val
            with self.assertRaises(ValueError):
                self.inspect()
            self.meta[key] = prev
        for invalid in ("--help", "other/ta", None, "friendly name", "ta\n"):
            with self.assertRaisesRegex(ValueError, "canonical local"):
                r._inspect(invalid, 100)


if __name__ == "__main__":
    unittest.main()
