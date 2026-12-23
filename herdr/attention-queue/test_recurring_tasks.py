"""Synthetic standing review lifecycle (including public parser contract)."""
import argparse
from datetime import date, timedelta
import unittest

import queue_cli as q
import stream_editors
import task_workers as w
from test_task_workers import WorkerFixture


class RecurringTests(WorkerFixture):
    def setUp(self):
        super().setUp()
        self.brief=self.home/"wt/BRIEF.md"
        self.brief.write_text("Fictional standing review; no external action")
        stream_editors.init(self.db)
        with self.db: self.register(self.db,"original",self.who)
        self.change(owner="Owner Name", checked="2025-01-01T00:00:00+00:00")

    def rec(self,op,*args,actor="original"):
        p=argparse.ArgumentParser(); w.parsers(p.add_subparsers(dest="cmd"))
        return w.run(self.db,p.parse_args(["recurring",op,"orange","--as",actor,*args]),q,self.home)

    def setup_brief(self,*args):
        return self.rec("set","--source","wt/BRIEF.md","--days","7","--start","2026-01-01",*args)

    def finish(self,rid,actor):
        return self.command("finish","orange","--as",actor,"--reservation",str(rid),"--note","Synthetic result")

    def test_scoped_reviewer_never_edits_or_owns_row(self):
        self.setup_brief()
        self.file.write_text("superseded report; never use this")
        self.assertNotEqual(q.fresh(self.r,q.datetime.now().astimezone(),self.home),"current")
        slot=self.view()
        self.assertEqual((slot["kind"],slot["state"],slot["available"]),("reviewer","assigned",True))
        rid=self.start()
        self.claim(rid)
        self.assertIsNone(w.claimed_owner(self.db,self.r))
        self.assertFalse(w.is_holder(self.db,"orange",self.candidate))
        self.assertFalse(stream_editors.is_editor(self.db,self.r,self.candidate))
        payload=self.command("brief","orange","--as",self.candidate)
        self.assertEqual(payload["kind"],"reviewer")
        self.assertEqual(payload["assignment"]["sha256"],q.digest("wt/BRIEF.md",self.home))
        for private in [self.r[k] for k in ("title","why","next","source")]:
            self.assertNotIn(private,str(payload))
        with self.assertRaisesRegex(ValueError,"reviewer"):
            self.finish(rid,"different-actor")
        done=self.finish(rid,self.candidate)
        due=(date.today()+timedelta(days=7)).isoformat()
        self.assertEqual((done["nextDue"],self.view()["recurring"]["nextDue"]),(due,due))
        self.assertEqual((self.view()["recurring"]["lastCompletedAt"],self.view()["recurring"]["lastReservation"]),
                         (done["at"],rid))
        self.assertEqual(self.view()["state"],"assigned")
        self.assertTrue(self.view()["available"])  # early reviews are explicit, not a scheduler
        self.assertEqual(self.rec("results")["results"][0]["note"],"Synthetic result")
        self.assertNotIn("Synthetic result",str(self.command("history","orange")))
        self.assertNotIn("Synthetic result",str(self.view()))
        with self.assertRaisesRegex(ValueError,"editor"):
            self.rec("results",actor=self.candidate)
        with self.assertRaises(ValueError):
            self.finish(rid,self.candidate)
        self.assertEqual(q.get(self.db,"orange"),self.r)
        self.assertEqual(self.launch.call_count,1)

    def test_editor_cas_tombstone_and_no_status_report_as_brief(self):
        with self.assertRaisesRegex(ValueError,"editor"):
            self.rec("set","--source","wt/BRIEF.md","--days","7",actor="Owner Name")
        with self.assertRaisesRegex(ValueError,"status report"):
            self.rec("set","--source",self.r["source"],"--days","7")
        v=self.setup_brief()["revision"]
        with self.assertRaisesRegex(ValueError,"revision"):
            self.setup_brief()
        self.setup_brief("--revision",str(v))
        with self.assertRaisesRegex(ValueError,"revision"):
            self.rec("clear","--revision",str(v))
        self.rec("clear","--revision",str(self.view()["revision"]))
        self.assertIsNone(self.view()["recurring"])
        with self.assertRaisesRegex(ValueError,"revision"):
            self.setup_brief()  # clear/re-add must not recycle a stale first-create
        self.setup_brief("--revision",str(self.view()["revision"]))
        self.assertGreater(self.view()["recurring"]["revision"],1)
        self.launch.assert_not_called()

    def test_plan_state_and_changed_brief_never_bypass_normal_worker_evidence(self):
        self.setup_brief()
        for state in ("complete","scheduled","parked"):
            self.change(state=state); self.assertFalse(self.view()["available"])
        self.change(state="moving")
        with self.db: self.db.execute("INSERT INTO plans VALUES('orange','{}')")
        self.assertFalse(self.view()["available"])
        with self.assertRaises(ValueError): self.start()
        with self.db: self.db.execute("DELETE FROM plans")
        self.brief.write_text("unreviewed instructions")
        self.assertFalse(self.view()["recurring"]["valid"])
        with self.assertRaises(ValueError): self.start()
        self.brief.unlink(); self.assertFalse(self.view()["available"])
        self.brief.write_text("new explicitly reviewed standing scope")
        self.setup_brief("--revision",str(self.view()["revision"]))
        self.change(owner="Unassigned")
        self.assertEqual(self.view()["kind"],"owner")
        self.assertFalse(self.view()["available"])
        with self.assertRaisesRegex(ValueError,"fresh"): self.start()
        self.launch.assert_not_called()

    def test_claim_finish_aba_and_noncompletion(self):
        self.setup_brief()
        rid=self.start()
        with self.assertRaisesRegex(ValueError,"attempt"):
            self.rec("clear","--revision",str(self.view()["revision"]))
        with self.db: self.db.execute("INSERT INTO plans VALUES('orange','{}')")
        with self.db: self.db.execute("DELETE FROM plans")
        with self.assertRaisesRegex(ValueError,"changed"):
            self.claim(rid)
        self.command("cancel","orange","--reservation",str(rid),"--confirm")
        rid=self.start(); self.claim(rid)
        self.brief.write_text("unreviewed change")
        with self.assertRaisesRegex(ValueError,"changed"):
            self.command("brief","orange","--as",self.candidate)
        with self.assertRaisesRegex(ValueError,"changed"): self.finish(rid,self.candidate)
        self.command("leave","orange","--as",self.candidate,"--reservation",str(rid))
        self.assertEqual(self.rec("results")["results"],[])
        self.assertEqual(self.view()["recurring"]["nextDue"],"2026-01-01")

    def test_verified_existing_pickup_repeatable_without_launch_or_edit_authority(self):
        self.setup_brief()
        self.who="tb"; self.birth=4321
        with self.db: self.register(self.db,"reader",self.who)
        def pick(actor):
            return self.rec("pickup","--eligible","--revision",str(self.view()["revision"]),actor=actor)
        with self.assertRaisesRegex(ValueError,"own|prove"):
            pick("original")
        rid=pick("reader")["reservation"]
        self.assertEqual(self.view()["holder"],"reader")
        self.assertIsNone(self.view()["launchName"])
        self.assertFalse(w.is_holder(self.db,"orange","reader"))
        with self.assertRaises(ValueError): pick("reader")
        self.command("release","orange","--reservation",str(rid),"--confirm")
        next_rid=pick("reader")["reservation"]
        self.assertGreater(next_rid,rid)
        with self.assertRaises(ValueError): self.finish(rid,"reader")
        self.finish(next_rid,"reader")
        self.assertEqual([row["action"] for row in self.command("history","orange")["attempts"]],
                         ["picked-up","released","picked-up","finished"])
        self.launch.assert_not_called()


if __name__=="__main__":
    unittest.main()
