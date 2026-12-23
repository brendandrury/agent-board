"""Synthetic tests for the overseer role and its mail. No real hc or ps calls."""
import argparse
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import overseer_role as o
import routing as r


class Fake:
    """A pretend Herdr: terminals map address -> (created_ms, agent_pid, state)."""

    def __init__(self):
        self.terminals = {}
        self.me = None          # the terminal the calling process belongs to
        self.sent = []          # (terminal, text) handed to hc send
        self.send_result = "started"
        self.before_send = None

    def target(self, terminal):
        created, pid, _ = self.terminals[terminal]
        return r._Target(terminal, created, pid, pid + 1, pid + 2, "birth", "claude-code")

    def register(self, db, slug, terminal=None):
        t = self.target(terminal or self.me)
        db.execute("INSERT OR IGNORE INTO aq_recipient_routes VALUES(?,?,?,?,?,?,?,?,?,?)",
                   (slug, *t, "pty", ""))
        if r._read(db, slug) != (t, "pty", ""):
            raise ValueError("recipient is already bound; no rebinding or forwarding")
        return {"slug": slug, "terminal": t.terminal}

    def can_receive(self, db, slug):
        row = r._read(db, slug)
        if not row or r.route_retired(db, slug) or self.me not in self.terminals:
            return False
        return row[0] == self.target(self.me) and row[0].terminal == self.me

    def inspect(self, terminal, deadline, for_caller=False):
        if self.before_send and not for_caller:
            hook, self.before_send = self.before_send, None
            hook()
        if terminal not in self.terminals:
            raise r._Unavailable("no supported live local agent at the registered terminal")
        return self.target(terminal), self.terminals[terminal][2]

    def health(self, db, slug):
        if r.route_retired(db, slug):
            return "gone"
        row = r._read(db, slug)
        if not row:
            return "unknown"
        t = row[0]
        if t.terminal not in self.terminals or self.target(t.terminal) != t:
            return "gone"
        return "live"

    def run(self, argv, **kw):
        assert argv[:3] == ["/fake/hc", "send", "--json"], argv
        self.sent.append((argv[-2], argv[-1]))
        out = b'{"started": true, "turn": 3}' if self.send_result == "started" else b"oops"
        return subprocess.CompletedProcess(argv, 0, out, b"")


class OverseerTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = str(Path(tmp.name) / "synthetic.sqlite")
        self.db, self.other = (sqlite3.connect(path, timeout=0) for _ in range(2))
        for db in (self.db, self.other):
            self.addCleanup(db.close)
        r.init_routes(self.db)
        o.init(self.db)
        self.db.commit()
        self.f = Fake()
        self.f.terminals = {"t70": (100, 7400, "idle"), "t80": (200, 8000, "working"),
                            "t90": (300, 9000, "idle")}
        for name, fn in (("register_route", self.f.register), ("can_receive", self.f.can_receive),
                         ("route_health", self.f.health), ("_inspect", self.f.inspect),
                         ("_hc", lambda **kw: "/fake/hc")):
            p = patch.object(r, name, side_effect=fn)
            self.addCleanup(p.stop)
            p.start()
        p = patch.object(r.subprocess, "run", side_effect=self.f.run)
        self.addCleanup(p.stop)
        p.start()

    def as_(self, terminal):
        self.f.me = terminal

    def rowan(self):
        self.as_("t70")
        return o.claim(self.db, "rowan", 0, eligible=True)["generation"]

    def successor(self, slug="nova", terminal="t80"):
        self.as_(terminal)
        with self.db:
            r.register_route(self.db, slug)

    def handed_over(self):
        g = self.rowan()
        self.successor()
        self.as_("t70")
        o.nominate(self.db, "rowan", g, "nova")
        self.as_("t80")
        return g, o.accept(self.db, "nova", g, eligible=True)

    def pending_texts(self, slug, g):
        return [m["text"] for m in o.inbox(self.db, slug, g)["mail"]]

    # Anyone can ask, and "nobody" is an answer.
    def test_status_reports_nobody_when_vacant(self):
        s = o.status(self.db)
        self.assertEqual((s["holder"], s["generation"], s["health"]), (None, 0, "vacant"))
        self.rowan()
        s = o.status(self.db)
        self.assertEqual((s["holder"], s["terminal"], s["generation"], s["health"]),
                         ("rowan", "t70", 1, "live"))

    def test_holder_checking_its_own_status_reads_live(self):
        self.rowan()
        with patch.object(r, "route_health", return_value="unknown"):
            self.as_("t70")
            mine = o.status(self.db)
            self.as_("t90")
            theirs = o.status(self.db)
        self.assertEqual((mine["health"], mine["you"]), ("live", True))
        self.assertEqual((theirs["health"], theirs["you"]), ("unknown", None))

    # Two agents registering at once.
    def test_two_claims_only_one_wins(self):
        self.as_("t70")
        o.claim(self.db, "rowan", 0, eligible=True)
        self.as_("t80")
        with self.assertRaisesRegex(ValueError, "generation changed"):
            o.claim(self.other, "nova", 0, eligible=True)
        with self.assertRaisesRegex(ValueError, "occupied"):
            o.claim(self.other, "nova", 1, eligible=True)
        self.assertEqual(o.status(self.db)["holder"], "rowan")

    def test_concurrent_claim_blocks_on_the_writer_lock(self):
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.as_("t80")
            with self.assertRaises(sqlite3.OperationalError):
                o.claim(self.other, "nova", 0, eligible=True)
        self.assertIsNone(o.status(self.db)["holder"])

    def test_cannot_claim_someone_elses_mailbox(self):
        self.successor("nova", "t80")
        self.as_("t70")
        with self.assertRaisesRegex(ValueError, "already bound|belongs to another"):
            o.claim(self.db, "nova", 0, eligible=True)

    def test_eligibility_is_required(self):
        self.as_("t70")
        for call in (lambda: o.claim(self.db, "rowan", 0),
                     lambda: o.takeover(self.db, "rowan", 0),
                     lambda: o.accept(self.db, "rowan", 0)):
            with self.assertRaisesRegex(ValueError, "eligible"):
                call()
        self.assertIsNone(o.status(self.db)["holder"])

    # A handover is checked on both sides.
    def test_handover_needs_incumbent_and_successor(self):
        g = self.rowan()
        self.successor()
        with self.assertRaisesRegex(ValueError, "on-duty overseer"):
            o.nominate(self.db, "rowan", g, "nova")
        with self.assertRaisesRegex(ValueError, "Not the nominated successor"):
            o.accept(self.db, "nova", g, eligible=True)
        self.as_("t70")
        with self.assertRaisesRegex(ValueError, "register"):
            o.nominate(self.db, "rowan", g, "ghost")
        with self.assertRaisesRegex(ValueError, "distinct"):
            o.nominate(self.db, "rowan", g, "rowan")
        o.nominate(self.db, "rowan", g, "nova")
        with self.assertRaisesRegex(ValueError, "nominee's own session"):
            o.accept(self.db, "nova", g, eligible=True)
        self.as_("t80")
        s = o.accept(self.db, "nova", g, eligible=True)
        self.assertEqual((s["holder"], s["generation"], s["previous"]), ("nova", g + 1, "rowan"))
        self.assertIn(f"--generation {g + 1}", s["next"])

    def test_withdrawn_nomination_cannot_be_accepted(self):
        g = self.rowan()
        self.successor()
        self.as_("t70")
        o.nominate(self.db, "rowan", g, "nova")
        o.withdraw(self.db, "rowan", g)
        self.as_("t80")
        with self.assertRaisesRegex(ValueError, "Not the nominated successor"):
            o.accept(self.db, "nova", g, eligible=True)
        self.assertEqual(o.status(self.db)["holder"], "rowan")

    # The previous overseer trying to act after a handover.
    def test_previous_overseer_cannot_act_after_handover(self):
        g, _ = self.handed_over()
        self.as_("t70")
        for call in (lambda: o.inbox(self.db, "rowan", g),
                     lambda: o.inbox(self.db, "rowan", g + 1),
                     lambda: o.ack(self.db, "rowan", g, [1]),
                     lambda: o.stand_down(self.db, "rowan", g),
                     lambda: o.nominate(self.db, "rowan", g + 1, "nova"),
                     lambda: o.claim(self.db, "rowan", g + 1, eligible=True)):
            with self.assertRaises(ValueError):
                call()
        with self.assertRaisesRegex(ValueError, "on-duty overseer"):
            o.inbox(self.db, "nova", g + 1)
        with self.assertRaisesRegex(ValueError, "nova.*t80"):
            o.inbox(self.db, "rowan", g)
        self.assertEqual(o.status(self.db)["holder"], "nova")

    def test_stale_generation_fails_even_for_the_same_slug(self):
        g = self.rowan()
        o.stand_down(self.db, "rowan", g)
        again = o.claim(self.db, "rowan", g + 1, eligible=True)["generation"]
        self.assertEqual(again, g + 2)
        with self.assertRaisesRegex(ValueError, "not the overseer for this generation"):
            o.inbox(self.db, "rowan", g)
        o.inbox(self.db, "rowan", again)

    def test_revived_old_session_cannot_act(self):
        g = self.rowan()
        self.f.terminals["t70"] = (100, 7500, "idle")  # same terminal, new process
        self.as_("t70")
        with self.assertRaisesRegex(ValueError, "on-duty overseer"):
            o.inbox(self.db, "rowan", g)

    # Mail stays pending until acknowledged, across handovers and crashes.
    def test_unacknowledged_mail_follows_the_role(self):
        g = self.rowan()
        self.as_("t90")
        before = o.send(self.db, "sent before nomination")["id"]
        self.as_("t70")
        self.assertEqual(self.pending_texts("rowan", g), ["sent before nomination"])
        self.successor()
        self.as_("t70")
        o.nominate(self.db, "rowan", g, "nova")
        self.as_("t90")
        rec = o.send(self.db, "sent mid-handover")
        self.assertEqual(rec["holder"], "rowan")
        self.as_("t70")
        self.assertEqual(self.pending_texts("rowan", g), ["sent before nomination", "sent mid-handover"])
        o.ack(self.db, "rowan", g, [before])
        self.as_("t80")
        s = o.accept(self.db, "nova", g, eligible=True)
        self.assertEqual(s["pending"], 1)
        self.assertEqual(self.pending_texts("nova", g + 1), ["sent mid-handover"])

    def test_fetching_twice_is_safe_and_only_ack_clears(self):
        g = self.rowan()
        self.as_("t90")
        a, b = (o.send(self.db, t)["id"] for t in ("a", "b"))
        self.as_("t70")
        self.assertEqual(self.pending_texts("rowan", g), ["a", "b"])
        self.assertEqual(self.pending_texts("rowan", g), ["a", "b"])   # a lost response loses nothing
        res = o.ack(self.db, "rowan", g, [a, a, 999])
        self.assertEqual((res["acknowledged"], res["skipped"], res["pending"]), ([a], [999], 1))
        self.assertEqual(self.pending_texts("rowan", g), ["b"])
        o.ack(self.db, "rowan", g, [b])
        self.assertEqual(self.pending_texts("rowan", g), [])
        self.assertEqual([m["text"] for m in o.inbox(self.db, "rowan", g, everything=True)["mail"]], ["a", "b"])
        self.assertEqual(o.message(self.db, "rowan", g, a)["acked_generation"], g)

    def test_inbox_pages(self):
        g = self.rowan()
        self.as_("t90")
        with patch.object(o, "PAGE", 2):
            ids = [o.send(self.db, f"m{i}")["id"] for i in range(3)]
            self.as_("t70")
            ids += [o.send(self.db, f"m{i}")["id"] for i in range(3, 5)]
            self.as_("t70")
            first = o.inbox(self.db, "rowan", g)
            self.assertEqual(([m["id"] for m in first["mail"]], first["cursor"]), (ids[:2], ids[1]))
            self.assertIn(f"--after {ids[1]}", first["next"])
            second = o.inbox(self.db, "rowan", g, after=first["cursor"])
            self.assertEqual(([m["id"] for m in second["mail"]], second["cursor"]), (ids[2:4], ids[3]))
            last = o.inbox(self.db, "rowan", g, after=second["cursor"])
            self.assertEqual(([m["id"] for m in last["mail"]], last["cursor"]), (ids[4:], None))
            past = o.inbox(self.db, "rowan", g, after=ids[4])
            self.assertEqual((past["mail"], past["pending"]), ([], 5))
            self.assertIn("Drop --after", past["next"])

    def test_crashed_inbox_response_leaves_mail_pending_for_a_successor(self):
        g = self.rowan()
        self.as_("t90")
        o.send(self.db, "only report")
        self.as_("t70")
        o.inbox(self.db, "rowan", g)               # the response is lost; nothing acked
        del self.f.terminals["t70"]
        self.successor()
        s = o.takeover(self.db, "nova", g, eligible=True)
        self.assertEqual(s["pending"], 1)
        self.assertEqual(self.pending_texts("nova", g + 1), ["only report"])

    # A handover landing between save and nudge.
    def test_handover_before_the_final_check_suppresses_the_old_wake(self):
        g = self.rowan()
        self.successor()
        self.as_("t70")
        o.nominate(self.db, "rowan", g, "nova")

        def accept_now():
            self.as_("t80")
            o.accept(self.other, "nova", g, eligible=True)
            self.as_("t90")
        self.f.before_send = accept_now
        self.as_("t90")
        rec = o.send(self.db, "worker-y: done")
        self.assertEqual(rec["outcome"], "held")
        self.assertIn("changed", rec["message"])
        self.assertEqual(self.f.sent, [])
        self.as_("t80")
        self.assertEqual(self.pending_texts("nova", g + 1), ["worker-y: done"])

    # A message to nobody.
    def test_mail_to_nobody_is_saved_for_the_next_overseer(self):
        self.as_("t90")
        rec = o.send(self.db, "finished while nobody was on duty")
        self.assertEqual((rec["outcome"], rec["holder"]), ("saved", None))
        self.assertIn("nobody", rec["message"].lower())
        self.assertEqual(self.f.sent, [])
        self.as_("t70")
        s = o.claim(self.db, "rowan", 0, eligible=True)
        self.assertEqual(s["pending"], 1)
        self.assertNotIn("mail", s)  # the claim receipt shows a count, never content
        m = o.inbox(self.db, "rowan", s["generation"])["mail"]
        self.assertEqual([(x["id"], x["outcome"], x["holder"]) for x in m], [(rec["id"], "saved", None)])

    def test_mail_after_stand_down_is_saved(self):
        g = self.rowan()
        s = o.stand_down(self.db, "rowan", g)
        self.assertIsNone(s["holder"])
        self.assertIn("Revive is unchanged", s["next"])
        self.as_("t90")
        self.assertEqual(o.send(self.db, "late report")["outcome"], "saved")
        self.assertEqual(self.f.sent, [])

    # An address that now belongs to another session.
    def test_reused_address_is_never_sent_to(self):
        g = self.rowan()
        self.f.terminals["t70"] = (999, 4242, "idle")  # t70 handed to an unrelated session
        self.as_("t90")
        rec = o.send(self.db, "worker: done")
        self.assertEqual(rec["outcome"], "held")
        self.assertIn("changed", rec["message"])
        self.assertEqual(self.f.sent, [])
        self.successor()
        s = o.takeover(self.db, "nova", g, eligible=True)
        self.assertEqual((s["holder"], s["pending"]), ("nova", 1))

    def test_takeover_refused_while_holder_is_live(self):
        g = self.rowan()
        self.successor()
        with self.assertRaisesRegex(ValueError, "gone"):
            o.takeover(self.db, "nova", g, eligible=True)
        self.assertEqual(o.status(self.db)["holder"], "rowan")

    def test_takeover_needs_a_different_session_even_if_retired_behind_the_guard(self):
        g = self.rowan()
        with self.db:  # retired directly in the store, bypassing retire-route's guard
            self.db.execute("INSERT INTO aq_retired_routes VALUES('rowan','test','now')")
            r.register_route(self.db, "rowan-alias")   # the same live session, new name
        with self.assertRaisesRegex(ValueError, "distinct agent session"):
            o.takeover(self.db, "rowan-alias", g, eligible=True)
        self.assertEqual(o.status(self.db)["holder"], "rowan")

    def test_takeover_after_holder_exits(self):
        g = self.rowan()
        del self.f.terminals["t70"]
        self.successor()
        s = o.takeover(self.db, "nova", g, eligible=True)
        self.assertEqual((s["holder"], s["generation"]), ("nova", g + 1))

    # The sender can tell which outcome happened; the terminal never gets the words.
    def test_receipt_and_fixed_notice(self):
        self.rowan()
        self.successor("worker", "t90")
        rec = o.send(self.db, "overseer-role: done", sender="worker")
        self.assertEqual((rec["outcome"], rec["holder"], rec["terminal"]), ("notified", "rowan", "t70"))
        self.assertIn("not a read", rec["message"])
        self.assertEqual(self.f.sent, [("t70", r.OVERSEER_NOTICE)])
        self.as_("t70")
        m = o.inbox(self.db, "rowan", 1)["mail"][0]
        self.assertEqual((m["sender"], m["verified"], m["text"]), ("worker", True, "overseer-role: done"))

    def test_unverified_sender_is_labelled_and_borrowed_slug_refused(self):
        self.rowan()
        self.as_("t90")
        with patch.dict("os.environ", {"HC_TERMINAL_ID": "t90"}):
            o.send(self.db, "hello")
        with self.assertRaisesRegex(ValueError, "verify"):
            o.send(self.db, "pretending", sender="rowan")
        self.as_("t70")
        m = o.inbox(self.db, "rowan", 1)["mail"]
        self.assertEqual([(x["sender"], x["verified"]) for x in m], [("unverified t90", False)])

    def test_bad_text_is_refused(self):
        self.as_("t90")
        for bad in ("", "  ", "bad\x1b[2J", "x" * (o.MAX_TEXT + 1)):
            with self.assertRaises(ValueError):
                o.send(self.db, bad)
        self.assertEqual(o.send(self.db, "line one\nline two")["outcome"], "saved")

    # Nudges coalesce like the monitor's, and only real attempts count.
    def test_nudges_coalesce(self):
        g = self.rowan()
        self.as_("t90")
        self.assertEqual(o.send(self.db, "a")["outcome"], "notified")   # before any read: nudge
        self.assertEqual(o.send(self.db, "b")["outcome"], "quiet")      # one notice per burst
        self.as_("t70")
        self.assertEqual(len(o.inbox(self.db, "rowan", g)["mail"]), 2)   # read, still pending: quiet
        self.as_("t90")
        self.assertEqual(o.send(self.db, "c")["outcome"], "quiet")
        with self.db:
            self.db.execute("UPDATE aq_overseer_reads SET checked=checked-?", (60 * o.QUIET_MINUTES + 1,))
        self.assertEqual(o.send(self.db, "d")["outcome"], "notified")   # interval passed
        self.as_("t70")
        o.ack(self.db, "rowan", g, [1, 2, 3, 4])                          # all handled: re-armed
        self.as_("t90")
        self.assertEqual(o.send(self.db, "e")["outcome"], "notified")
        self.assertEqual(len(self.f.sent), 3)

    def test_held_attempt_does_not_silence_the_next_one(self):
        self.rowan()
        self.f.terminals["t70"] = (100, 7400, "blocked")
        self.as_("t90")
        held = o.send(self.db, "a")
        self.assertEqual(held["outcome"], "held")
        self.assertNotIn("notice for", held["message"])
        self.f.terminals["t70"] = (100, 7400, "idle")
        self.assertEqual(o.send(self.db, "b")["outcome"], "notified")

    def test_crash_before_the_attempt_only_silences_briefly(self):
        g = self.rowan()
        self.as_("t90")
        with self.db:  # what a sender leaves behind if it dies after saving
            self.db.execute("BEGIN IMMEDIATE")
            cur = self.db.execute("""INSERT INTO aq_overseer_mail(at,sender,verified,text,generation,holder,
                outcome,reason) VALUES(0,'x',0,'lost',?, 'rowan','queued','Saved')""", (g,))
            o._reserve_notice(self.db, g, cur.lastrowid)
        self.assertEqual(o.send(self.db, "next")["outcome"], "quiet")
        with self.db:
            self.db.execute("UPDATE aq_overseer_reads SET notice_at=notice_at-?", (o.IN_FLIGHT_SECONDS + 1,))
        self.assertEqual(o.send(self.db, "after")["outcome"], "notified")

    def test_uncertain_wake_says_dont_resend(self):
        self.rowan()
        self.f.send_result = "uncertain"
        self.as_("t90")
        rec = o.send(self.db, "b")
        self.assertEqual(rec["outcome"], "uncertain")
        self.assertIn("Don't resend", rec["message"])

    def test_role_does_not_touch_the_monitor(self):
        import monitor_role
        monitor_role.init_role(self.db)
        self.db.commit()
        before = self.db.execute("SELECT * FROM aq_monitor_role").fetchall()
        g, _ = self.handed_over()
        o.stand_down(self.db, "nova", g + 1)
        self.assertEqual(self.db.execute("SELECT * FROM aq_monitor_role").fetchall(), before)

    def test_retire_route_protects_live_and_nominated_overseers(self):
        import monitor_commands, monitor_role
        monitor_role.init_role(self.db)
        self.db.commit()
        q = SimpleNamespace(line=lambda text, *_: text, stamp=lambda: "now")
        retire = lambda slug: monitor_commands.run(self.db, SimpleNamespace(
            cmd="retire-route", slug=slug, reason="test", confirm=True), q)
        g = self.rowan()
        self.successor()
        self.as_("t70")
        o.nominate(self.db, "rowan", g, "nova")
        for slug in ("rowan", "nova"):
            with self.assertRaisesRegex(ValueError, "overseer role or nomination"):
                retire(slug)
        self.assertFalse(r.route_retired(self.db, "rowan"))
        o.withdraw(self.db, "rowan", g)
        retire("nova")
        self.assertTrue(r.route_retired(self.db, "nova"))

    def test_every_cli_command_parses_and_dispatches(self):
        parser = argparse.ArgumentParser()
        o.parsers(parser.add_subparsers(dest="cmd"))
        run = lambda *argv: o.run(self.db, parser.parse_args(["overseer", *argv]))
        self.as_("t70")
        self.assertIsNone(run("status")["holder"])
        with self.assertRaises(SystemExit):
            parser.parse_args(["overseer", "claim", "rowan", "--generation", "0"])  # --eligible required
        run("claim", "rowan", "--generation", "0", "--eligible")
        self.successor()
        self.as_("t70")
        run("handoff", "nova", "--as", "rowan", "--generation", "1")
        run("withdraw", "--as", "rowan", "--generation", "1")
        run("handoff", "nova", "--as", "rowan", "--generation", "1")
        self.as_("t90")
        mid = run("send", "cli text")["id"]
        self.as_("t80")
        self.assertEqual(run("accept", "nova", "--generation", "1", "--eligible")["holder"], "nova")
        self.assertEqual(run("inbox", "--as", "nova", "--generation", "2")["mail"][0]["text"], "cli text")
        self.assertEqual(run("inbox", "--as", "nova", "--generation", "2", "--all", "--after", "0")["mail"][0]["id"], mid)
        self.assertEqual(run("show", str(mid), "--as", "nova", "--generation", "2")["text"], "cli text")
        self.assertEqual(run("ack", str(mid), "--as", "nova", "--generation", "2")["acknowledged"], [mid])
        del self.f.terminals["t80"]
        self.as_("t90")
        with self.db:
            r.register_route(self.db, "kai")
        self.assertEqual(run("takeover", "kai", "--generation", "2", "--eligible")["holder"], "kai")
        self.assertIsNone(run("stand-down", "--as", "kai", "--generation", "3")["holder"])


if __name__ == "__main__":
    unittest.main()
