import hashlib
import argparse
import json
from pathlib import Path
import tempfile
import unittest
from types import SimpleNamespace
from datetime import datetime, timedelta
from unittest.mock import patch

import queue_cli as q


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        p = self.home / "wt/evidence.md"
        p.parent.mkdir()
        p.write_text("Synthetic report; local test only.")
        self.source = p
        self.seed = self.home / "seed.json"
        self.record = dict(id="speech", title="Speech comparison", lane="primary", state="blocked",
                           why="No permission for audio run.", owner="Tester", next="Decide whether to run", checked=q.stamp(),
                           by="Test", source="wt/evidence.md", sha256=q.digest("wt/evidence.md",self.home),
                           asks=[dict(id="clearance",text="Measure audio?",without="No calls will be made.",origin="tester")])
        self.seed.write_text(json.dumps(dict(version=1,streams=[self.record])))
        self.store = self.home / "db"
        self.db = q.connect(self.store,self.seed,self.home)
        self.addCleanup(self.db.close)
    def row(self, now=None):
        return q.view(self.db,self.home,now)["streams"][0]

    def test_editor_retires_moot_question_without_answering_or_discarding_mail(self):
        parser=argparse.ArgumentParser();q.stream_editors.parsers(parser.add_subparsers(dest="cmd"))
        def run(*argv):
            return q.stream_editors.run(self.db,parser.parse_args(["editor",*argv]),q,self.home)
        def retire(actor="next",aid="clearance",src="wt/evidence.md"):
            return run("retire-ask","speech",aid,"The proposed run is no longer a decision.","--as",actor,"--source",src)
        with self.db:
            r=q.get(self.db,"speech");r["origin"]="tester";q.put(self.db,r)
            for i,slug in enumerate(("tester","next")):
                t=q.routing._Target("t"+str(i+1),100+i,10+i,20+i,30+i,"birth","codex")
                self.db.execute("INSERT INTO aq_recipient_routes VALUES(?,?,?,?,?,?,?,?,?,?)",(slug,*t,"pty",""))
        mail=self.respond(text="Please explain the old question")["id"]
        self.source.write_text("A reviewed external decision supersedes this question.")
        with patch.object(q.routing,"can_receive",side_effect=lambda db,slug:slug=="next"), \
             patch.object(q.routing,"notify_route",side_effect=AssertionError("retirement must not wake")):
            with self.assertRaisesRegex(ValueError,"current editor"): retire()
            run("reassign","speech","--from","tester","--to","next","--as","next","--reason","Took over this shift")
            with self.assertRaisesRegex(ValueError,"Unknown ask"): retire(aid="wrong")
            with self.assertRaises(OSError): retire(src="wt/missing.md")
            before=[tuple(x) for x in self.db.execute("SELECT * FROM events ORDER BY id")]
            receipt=retire(); self.assertEqual(retire()["id"],receipt["id"])
            after=[tuple(x) for x in self.db.execute("SELECT * FROM events ORDER BY id")]
            self.assertEqual(after[:-1],before);self.assertEqual(q.get(self.db,"speech"),r)
            e=self.db.execute("SELECT * FROM events WHERE id=?",(receipt["id"],)).fetchone()
            self.assertEqual((e["kind"],e["origin"],e["ask"]),("withdraw","next","clearance"))
            self.assertIn(q.digest("wt/evidence.md",self.home),e["text"])
            self.assertEqual(self.row()["asks"][0]["status"],"withdrawn")
            self.assertEqual([m["id"] for m in q.monitor.pending(self.db)["items"]],[mail])
            self.assertFalse(self.db.execute("SELECT 1 FROM events WHERE kind='decision_answer'").fetchone())

    def test_editor_cannot_replace_an_answer_with_retirement(self):
        with self.db:
            r=q.get(self.db,"speech");r["origin"]="tester";q.put(self.db,r)
            t=q.routing._Target("t1",100,10,20,30,"birth","codex")
            self.db.execute("INSERT INTO aq_recipient_routes VALUES(?,?,?,?,?,?,?,?,?,?)",("tester",*t,"pty",""))
            q.event(self.db,"speech","decision_answer","Recorded decision","clearance","monitor")
        a=SimpleNamespace(stream="speech",ask="clearance",actor="tester",source="wt/evidence.md",reason="Moot")
        with patch.object(q.routing,"can_receive",return_value=True), self.assertRaisesRegex(ValueError,"already answered"):
            q.stream_editors.retire_ask(self.db,a,q,self.home)
        self.assertEqual(self.row()["asks"][0]["status"],"answered")
    def events(self):
        return [tuple(x) for x in self.db.execute("SELECT * FROM events ORDER BY id")]

    def test_withdraw_never_replaces_an_answer_and_repeats_are_no_ops(self):
        with self.db:
            r=q.get(self.db,"speech");r["origin"]="tester";q.put(self.db,r)
        with patch.object(q.routing,"can_receive",return_value=True):
            first=q.withdraw(self.db,"speech","clearance","No longer needed")
            before=self.events()
            again=q.withdraw(self.db,"speech","clearance","Again")
            self.assertEqual((again["id"],again["status"],self.events()),(first["id"],"withdrawn",before))
        self.assertEqual(self.row()["asks"][0]["status"],"withdrawn")

    def test_withdraw_and_supersede_refuse_an_answered_ask(self):
        with self.db:
            q.event(self.db,"speech","decision_answer","Recorded decision","clearance","monitor")
        before=self.events()
        with patch.object(q.routing,"can_receive",return_value=True), patch.object(q,"HOME",self.home):
            with self.assertRaisesRegex(ValueError,"already answered"):
                q.withdraw(self.db,"speech","clearance","Too late")
            # The seed stream is imported (origin unassigned) and "tester" has no route: supersede's own gate passes.
            with self.assertRaisesRegex(ValueError,"already answered"):
                q.supersede(self.db,"speech","clearance","Replaced","fixer","wt/evidence.md")
        self.assertEqual(self.events(),before)
        self.assertEqual(self.row()["asks"][0]["status"],"answered")

    def test_supersede_still_works_on_an_open_imported_ask(self):
        with patch.object(q.routing,"can_receive",return_value=True), patch.object(q,"HOME",self.home):
            rec=q.supersede(self.db,"speech","clearance","Replaced by the new plan","fixer","wt/evidence.md")
            self.assertEqual(q.supersede(self.db,"speech","clearance","Twice","fixer","wt/evidence.md")["id"],rec["id"])
        self.assertEqual(self.row()["asks"][0]["status"],"withdrawn")

    def respond(self,kind="reply",aid="clearance",text="Not this week"):
        return q.send(self.db,kind,"speech",aid,text,self.home)
    def start_monitor(self):
        # Fenced synthetic role; never bind or wake a real terminal.
        with self.db:
            self.db.execute("UPDATE aq_monitor_role SET slug='monitor',generation=1,heartbeat=strftime('%s','now')")
        for attr,val in (("route_health","live"),("route_bound",True),("can_receive",True),
                         ("notify_route",("notified","synthetic wake"))):
            mock=patch.object(q.routing,attr,return_value=val)
            mock.start(); self.addCleanup(mock.stop)
    def dispose(self,eid,act,**opts):
        params=dict(id=eid,actor="monitor",generation=1,action=act,reason="Synthetic reason",to=None,
                    excerpt=None,more=False,eligible_target=False,resolve="keep")
        params.update(opts)
        return q.monitor.handle(self.db,q,SimpleNamespace(**params),self.home)
    def test_read_is_not_verification(self):
        checked = self.row()["checked"]
        self.assertEqual(self.row()["fresh"],"current")
        self.assertEqual(self.row(datetime.now().astimezone()+timedelta(hours=25))["fresh"],"stale")
        self.source.write_text("Result supersedes the old ask")
        self.assertEqual(self.row()["fresh"],"changed")
        self.assertEqual(self.respond()["delivery"],"monitor_pending")
        self.assertEqual(self.row()["events"][-1]["kind"],"feedback_note")
        self.source.unlink()
        self.assertEqual(self.row()["fresh"],"missing")
        self.assertEqual(self.row()["checked"],checked)
    def test_quiet_calendar_overdue_persistent_no_dispatch(self):
        q.reschedule(self.db,"speech",when="2027-01-10")
        self.assertFalse(self.row(datetime.fromisoformat("2027-01-09T23:59:59-08:00"))["due"])
        for dt in ("2027-01-10T00:00:00-08:00","2027-01-12T15:00:00-08:00"):
            row=self.row(datetime.fromisoformat(dt))
            self.assertTrue(row["due"]); self.assertEqual(row["state"],"scheduled")
        reopened=q.connect(self.store,self.seed,self.home)
        try: self.assertEqual(q.view(reopened,self.home)["streams"][0]["revisit"],"2027-01-10")
        finally: reopened.close()
        q.reschedule(self.db,"speech",reason="Wait for lab capacity")
        self.assertFalse(self.row()["due"]); self.assertEqual(self.row()["state"],"parked")
        self.assertEqual(self.row()["checked"],self.record["checked"])

    def test_urgency_is_scoped_durable_and_entirely_passive(self):
        with patch.object(q.routing,"notify_route",side_effect=AssertionError("urgency cannot notify")), \
             patch.object(q.monitor.monitor_launch,"launch",side_effect=AssertionError("urgency cannot spawn")), \
             patch.object(q.monitor.monitor_launch,"launch_worker",side_effect=AssertionError("urgency cannot spawn")):
            self.assertFalse(self.row()["urgent"])
            q.urgency(self.db,"speech","clearance","on","Only the test window closes today")
            q.urgency(self.db,"speech","clearance","on","Same state")
            self.assertTrue(self.row()["asks"][0]["urgent"])
            self.assertEqual(self.row()["asks"][0]["status"],"open")
            self.assertFalse(self.row()["urgent"])
            self.assertEqual(len([e for e in self.row()["events"] if e["kind"]=="urgency-on"]),1)
            q.urgency(self.db,"speech","-","on")
            q.urgency(self.db,"speech","clearance","off")
            with self.assertRaisesRegex(ValueError,"Unknown decision"): q.urgency(self.db,"speech","wrong","on")
            reopened=q.connect(self.store,self.seed,self.home)
            try:
                row=q.view(reopened,self.home)["streams"][0]
                self.assertTrue(row["urgent"]); self.assertFalse(row["asks"][0]["urgent"])
                self.assertEqual(row["checked"],self.record["checked"])
                self.assertEqual(q.monitor.pending(reopened)["items"],[])
            finally: reopened.close()

    def test_monitor_note_flag_and_unowned_review_are_fenced(self):
        self.start_monitor()
        cmd=SimpleNamespace(cmd="monitor",op="note",actor="monitor",generation=1,stream="speech",text="Synthetic context only.")
        with patch.object(q.routing,"notify_route",side_effect=AssertionError("not a relay")):
            self.assertEqual(q.monitor.run(self.db,cmd,q)["id"],q.monitor.run(self.db,cmd,q)["id"])
        self.assertEqual(self.row()["asks"][0]["status"],"open")
        cmd.generation=0
        with self.assertRaisesRegex(ValueError,"generation"): q.monitor.run(self.db,cmd,q)
        with self.assertRaisesRegex(ValueError,"generation"): q.urgency(self.db,"speech","-","on",actor="monitor",generation=0)
        q.urgency(self.db,"speech","-","on",actor="monitor",generation=1)
        def rev(owner):
            return q.review(self.db,"speech","monitor","wt/evidence.md","Updated from checked source","Read results",
                            "moving",owner,self.home,monitor_generation=1)
        with self.assertRaisesRegex(ValueError,"assigned owner"): rev("Tester")
        with self.db: q.put(self.db,dict(q.get(self.db,"speech"),owner="Unassigned",origin="original-filer"))
        with self.assertRaisesRegex(ValueError,"preserve"): rev("New owner")
        rev("Unassigned")
        self.assertEqual(self.row()["origin"],"original-filer")
        self.assertEqual(self.row()["asks"][0]["origin"],"tester")
        self.assertEqual(self.row()["by"],"monitor")

    def test_monitor_question_names_actual_no_answer_consequence(self):
        self.start_monitor()
        eid=self.respond(text="Clarify the plan")["id"]
        self.dispose(eid,"question",reason="Which sample?",without="The demo stays paused.")
        self.assertEqual(self.row()["asks"][-1]["without"],"The demo stays paused.")

    def test_claimed_worker_projects_owner_and_can_review_only_its_task(self):
        w=q.task_workers
        with self.db:
            q.put(self.db,dict(q.get(self.db,"speech"),owner="Unassigned",origin=q.UNBOUND))
        with patch.object(q.monitor.monitor_launch,"list_tiers",return_value=[dict(id="demo",available=True,configRevision="a"*64)]), \
             patch.object(q.monitor.monitor_launch,"launch_worker",return_value=dict(status="launched",terminal="ta",created_ms=55)) as launch:
            r=w.spawn(self.db,"speech","demo",self.row()["worker"]["revision"],self.home,q,"a"*64)
            candidate=launch.call_args.args[3]
        def register(db,slug,terminal):
            target=q.routing._Target("ta",55,1,2,3,"start","demo")
            db.execute("INSERT INTO aq_recipient_routes VALUES(?,?,?,?,?,?,?,?,?,?)",(slug,*target,"pty",""))
        with patch.object(q.routing,"register_route",side_effect=register),patch.object(q.routing,"can_receive",return_value=True):
            w.claim(self.db,candidate,r["reservation"],"ta",True,self.home,q)
            self.assertEqual(self.row()["owner"],candidate)
            self.assertEqual(self.row()["reportedOwner"],"Unassigned")
            self.respond()
            self.assertEqual(q.monitor.pending(self.db)["items"][0]["currentReport"]["claimedWorker"],candidate)
            with self.assertRaisesRegex(ValueError,"another agent"):
                q.review(self.db,"speech","stranger","wt/evidence.md","bad","none","moving","stranger",self.home)
            q.review(self.db,"speech",candidate,"wt/evidence.md","Reviewed the report","Tests","moving",candidate,self.home)
            self.assertEqual(self.row()["by"],candidate)
            self.assertEqual(self.row()["origin"],q.UNBOUND)
            self.assertEqual(self.row()["asks"][0]["origin"],"tester")
    def test_no_route_no_send_no_false_close(self):
        with patch.object(q.routing,"notify_route",side_effect=AssertionError("must not send")):
            eid=self.respond()["id"]
            self.assertEqual(self.respond()["id"],eid)
        self.assertEqual(self.row()["asks"][0]["status"],"awaiting_monitor")
        self.assertEqual(self.row()["events"][-1]["delivery"],"monitor_pending")
        self.assertEqual(q.receive(self.db)["messages"],[])
    def test_independent_review_supersedes_unchanged_worker_status(self):
        import os
        review = self.source.with_name("REVIEW.md")
        review.write_text("Hold the proposed change for fixes.")
        after=q.timestamp(self.record["checked"]).timestamp()+1
        os.utime(review,(after,after))
        self.assertEqual(self.row()["fresh"],"changed")
        self.assertIn("REVIEW.md",self.row()["changeHint"])
        self.assertIn("Saved as a note",self.respond()["message"])
        self.assertIn("Already saved as a note",self.respond()["message"])
        self.assertEqual(self.row()["events"][-1]["kind"],"feedback_note")
        self.assertEqual(self.row()["asks"][0]["status"],"open")
    def test_handling_roundtrip_ack_and_scope(self):
        self.start_monitor()
        first=self.respond("clarify",text="What is measured?")["id"]
        self.assertEqual(self.row()["asks"][0]["status"],"awaiting_monitor")
        self.assertEqual(q.receive(self.db)["messages"],[])
        res=self.dispose(first,"forward",to="tester",eligible_target=True,resolve="clarify")
        receipt=res["actions"][0]
        self.assertEqual(self.row()["asks"][0]["status"],"clarifying")
        with patch.object(q.routing,"can_receive",return_value=False):
            self.assertEqual(q.receive(self.db)["messages"],[])
        delivery=receipt["deliveryId"]
        self.assertNotEqual(delivery,first)
        self.assertEqual(q.receive(self.db)["messages"][0]["id"],delivery)
        q.receive(self.db,delivery,"Only scripted text. No customer audio.")
        self.assertEqual(q.receive(self.db)["messages"],[])
        self.assertEqual(self.row()["asks"][0]["status"],"open")
        self.assertEqual(q.monitor.actions(self.db,first)[0]["delivery"],"acknowledged")
        second=self.respond()["id"]
        self.dispose(second,"file",resolve="answer")
        self.assertEqual(self.row()["asks"][0]["status"],"answered")
        self.assertEqual(self.row()["state"],"blocked")
        self.respond(text="Thanks!")
        self.assertEqual(self.row()["events"][-1]["kind"],"feedback_note")
    def test_wake_failure_does_not_lose_queued_response(self):
        self.start_monitor()
        with patch.object(q.routing,"notify_route",side_effect=RuntimeError()) as wake:
            self.assertEqual(self.respond()["delivery"],"monitor_pending")
            self.assertEqual(wake.call_args.args[1],"monitor")
            self.assertEqual(wake.call_args.kwargs["notice"],q.routing.MONITOR_NOTICE)
        self.assertEqual(self.row()["events"][-1]["text"],"Not this week")

    def monitor_check(self,after=0,op="check"):
        return q.monitor.run(self.db,SimpleNamespace(cmd="monitor",op=op,generation=None,actor=None,after=after),q)

    def test_arrival_nudges_idle_then_coalesces_busy_mail_from_last_actual_read(self):
        self.start_monitor()
        with patch.object(q.monitor.time,"time",return_value=5000) as clock, patch.object(q.routing,"notify_route",return_value=("notified","")) as spy:
            self.assertEqual(self.monitor_check()["items"],[])
            first=self.respond(text="one")["id"]; self.respond(text="two")
            self.assertEqual(spy.call_count,1)
            clock.return_value=15000  # quiet for hours is not a lost role
            self.monitor_check(op="inbox")
            self.assertEqual(self.monitor_check(after=9999)["items"],[])
            self.assertEqual(q.monitor.panel(self.db)["lastInboxResult"],"nonempty")
            clock.return_value+=899; self.respond(text="before"); self.assertEqual(spy.call_count,1)
            self.row(); q.monitor_role.heartbeat(self.db,"monitor",1)
            clock.return_value+=1; self.respond(text="at threshold"); self.respond(text="another")
            self.assertEqual(spy.call_count,2)
            for item in q.monitor.pending(self.db)["items"]: self.dispose(item["id"],"file")
            self.assertEqual(self.monitor_check()["items"],[])
            self.respond(text="after empty")
            self.assertEqual(spy.call_count,3)  # re-armed immediately
            self.assertFalse(q.monitor.notice_current(self.db,dict(slug="monitor",generation=1),first))

    def test_transfer_keeps_mail_but_separates_preview_checks_and_delayed_wakes(self):
        self.start_monitor()
        first=self.respond()
        self.monitor_check()
        with self.db:
            for i,name in enumerate(("monitor","next"),20):
                target=q.routing._Target("t"+str(i),i,i,i+1,i+1,"birth","claude-code")
                self.db.execute("INSERT INTO aq_recipient_routes VALUES(?,?,?,?,?,?,?,?,?,?)",(name,*target,"pty",""))
            self.db.execute("UPDATE aq_monitor_role SET successor='next' WHERE id=1")
        with patch.object(q.routing,"notify_route",return_value=("notified","")) as spy:
            q.monitor_role.preview(self.db,"next",1,q.monitor.pending)
            self.respond(text="after preview"); self.assertFalse(spy.called)
            q.monitor_role.accept(self.db,"next",1)
            self.assertIsNone(q.monitor.panel(self.db)["lastInboxResult"])
            self.assertFalse(q.monitor.notice_current(self.db,dict(slug="monitor",generation=1),first["id"]))
            self.assertEqual(len(self.monitor_check()["items"]),2)
            self.respond(text="successor busy"); self.assertFalse(spy.called)

    def test_attributed_agent_round_trip_is_not_an_ask_or_an_interrupt_to_worker(self):
        self.start_monitor()
        with patch.object(q.routing,"can_receive",return_value=False),self.assertRaisesRegex(ValueError,"own registered"):
            q.send(self.db,"agent","speech","-","Not mine",self.home,sender="fake")
        with self.assertRaisesRegex(ValueError,"same workstream"):
            q.send(self.db,"agent","speech","clearance","reply",self.home,sender="tester",parent=9999)
        mail=q.send(self.db,"agent","speech","clearance","End of shift; review only",self.home,sender="tester")
        self.assertEqual(self.monitor_check()["items"][0]["sender"],"tester")
        r=self.row(); self.assertEqual(r["asks"][0]["status"],"open")
        self.assertEqual(r["events"][-1]["sender"],"tester")
        with self.assertRaises(ValueError): self.dispose(mail["id"],"file",resolve="answer")
        with patch.object(q.routing,"notify_route",side_effect=AssertionError("silent reply")):
            self.dispose(mail["id"],"respond",eligible_target=True,reason="Thanks; leave the report parked.")
            delivery=q.receive(self.db)["messages"][0]
            self.assertEqual((delivery["parent"],delivery["origin"],delivery["text"]),(mail["id"],"tester","Thanks; leave the report parked."))
            q.receive(self.db,delivery["id"])
        self.assertEqual(self.row()["asks"][0]["status"],"open")
    def test_original_ask_is_immutable(self):
        r=dict(self.record,id="new",origin="tester")
        with patch.object(q.routing,"can_receive",return_value=True),patch.object(q.routing,"route_bound",return_value=True):
            q.upsert(self.db,r,"tester",self.home)
            with self.assertRaisesRegex(ValueError,"immutable"):
                q.upsert(self.db,dict(r,asks=[dict(r["asks"][0],text="A different authorization")]),"tester",self.home)
            with self.assertRaisesRegex(ValueError,"another initiator"):
                q.upsert(self.db,dict(r,origin="imposter"),"imposter",self.home)

    def test_continuing_editor_updates_report_but_not_filer_or_old_mail(self):
        r=dict(self.record,id="owned",origin="tester",owner="Second")
        with self.db:
            for i,slug in enumerate(("tester","second")):
                t=q.routing._Target("t"+str(i+1),100+i,10+i,20+i,30+i,"birth","codex")
                self.db.execute("INSERT INTO aq_recipient_routes VALUES(?,?,?,?,?,?,?,?,?,?)",(slug,*t,"pty",""))
        who=["tester"]
        with patch.object(q.routing,"can_receive",side_effect=lambda db,slug: slug==who[0]):
            with self.assertRaisesRegex(ValueError,"register"):
                q.upsert(self.db,r,"tester",self.home,initial_editor="not-registered")
            self.assertFalse(self.db.execute("SELECT 1 FROM streams WHERE id='owned'").fetchone())
            receipt=q.upsert(self.db,r,"tester",self.home,initial_editor="second")
            rev=lambda actor:q.review(self.db,"owned",actor,"wt/evidence.md","New checked evidence","Review logs","moving","Second",self.home)
            who[0]="second"
            with self.assertRaisesRegex(ValueError,"continuing editor"): rev("second")
            q.stream_editors.resolve(self.db,"owned","second",receipt["offer"]["id"],"accept",q)
            rev("second")
            payload=q.get(self.db,"owned")
            payload.update(why="Maintained by the assignee.",checked=q.stamp(),by="tester")
            payload["asks"]=[]
            q.upsert(self.db,payload,"second",self.home)
            installed=q.get(self.db,"owned")
            self.assertEqual((installed["by"],installed["origin"],installed["asks"][0]["origin"]),("second","tester","tester"))
            with self.assertRaisesRegex(ValueError,"immutable"):
                q.upsert(self.db,dict(installed,origin="second"),"second",self.home)
            who[0]="tester"
            with self.assertRaisesRegex(ValueError,"continuing editor"): rev("tester")
            with self.assertRaisesRegex(ValueError,"continuing editor"): q.upsert(self.db,installed,"tester",self.home)
    def test_retired_ask_is_not_an_answer_and_old_desk_mention_cannot_revive_it(self):
        with self.db:
            q.event(self.db,"speech","withdraw","Posted; no further review requested.","clearance","tester")
        self.source.with_name("WAITING.md").write_text("Old handoff: #12 is waiting on a decision.")
        with patch.object(q.routing,"can_receive",return_value=True):
            q.review(self.db,"speech","worker","wt/evidence.md","Completion recorded","No work pending","complete","Lab",self.home)
        self.assertEqual(self.row()["asks"][0]["status"],"withdrawn")
        self.assertEqual(self.row()["state"],"complete")
        self.respond()
        self.assertEqual(self.row()["events"][-1]["kind"],"feedback_note")
        self.assertEqual(self.row()["asks"][0]["status"],"withdrawn")

    def test_mixed_comment_scope_and_idempotency(self):
        self.start_monitor()
        eid=self.respond(text="Use the notes. Do not run calls.")["id"]
        with self.assertRaisesRegex(ValueError,"eligibility"):
            self.dispose(eid,"forward",to="tester")
        with self.assertRaisesRegex(ValueError,"exact"):
            self.dispose(eid,"forward",to="tester",eligible_target=True,excerpt="run live calls")
        part=dict(to="tester",eligible_target=True,excerpt="Use the notes.",more=True)
        self.dispose(eid,"forward",**part)
        for args in (part,dict(to="tester",eligible_target=True)):
            with self.assertRaisesRegex(ValueError,"replay"):
                self.dispose(eid,"forward",**args)
        self.assertEqual(q.receive(self.db)["messages"][0]["text"],"Use the notes.")
        self.assertEqual(q.monitor.pending(self.db)["items"][0]["text"],"Use the notes. Do not run calls.")
        self.dispose(eid,"file")
        self.assertEqual(len(q.monitor.actions(self.db,eid)),2)
        self.assertEqual(self.row()["asks"][0]["status"],"open")
        with self.assertRaisesRegex(ValueError,"Already disposed"): self.dispose(eid,"file")

    def test_guard_retirement_and_uncertain_receipt(self):
        self.start_monitor()
        eid=self.respond()["id"]
        with patch.object(q.routing,"can_receive",return_value=False):
            with self.assertRaisesRegex(ValueError,"on-duty"): self.dispose(eid,"file")
        with self.assertRaisesRegex(ValueError,"generation"): self.dispose(eid,"file",generation=0)
        with patch.object(q.monitor,"retired",return_value=True):
            with self.assertRaisesRegex(ValueError,"retired"): self.dispose(eid,"forward",to="tester",eligible_target=True)
        with patch.object(q.routing,"route_health",return_value="unknown"):
            with self.assertRaisesRegex(ValueError,"verified"): self.dispose(eid,"forward",to="tester",eligible_target=True)
        with patch.object(q.routing,"notify_route",side_effect=RuntimeError()):
            self.dispose(eid,"overseer",to="test-overseer",eligible_target=True)
        self.assertEqual(q.monitor.actions(self.db,eid)[0]["delivery"],"uncertain")
        self.assertEqual(len(q.receive(self.db)["messages"]),1) # stored despite wake failure
        self.assertEqual(q.monitor.pending(self.db)["awaitingRecipient"][0]["item"],eid)
        args=SimpleNamespace(id=eid,actor="monitor",generation=1,reason="Checked uncertain wake; prior owner retired.")
        q.monitor.reopen(self.db,q,args)
        self.assertEqual(q.receive(self.db)["messages"],[])
        self.assertEqual(q.monitor.pending(self.db)["items"][0]["id"],eid)
        with self.assertRaisesRegex(ValueError,"replay"):
            self.dispose(eid,"forward",to="test-overseer",eligible_target=True)
        self.dispose(eid,"forward",to="new-owner",eligible_target=True)
        self.assertEqual([r["origin"] for r in q.receive(self.db)["messages"]],["new-owner"])

    def test_monitor_question_on_complete_is_not_a_reopen(self):
        self.start_monitor()
        with self.db: q.put(self.db,dict(q.get(self.db,"speech"),state="complete"))
        eid=self.respond(aid="-",text="But what about last week?")["id"]
        self.dispose(eid,"question",reason="Which date do you mean?")
        question=self.row()["asks"][-1]
        self.assertTrue(question["monitorQuestion"])
        self.assertEqual(question["text"],"Which date do you mean?")
        eid2=self.respond(aid=question["id"],text="December 10")["id"]
        self.dispose(eid2,"file",resolve="answer")
        self.assertEqual(self.row()["asks"][-1]["status"],"answered")
        self.assertEqual(self.row()["state"],"complete")

    def test_changed_evidence_or_new_withdrawal_prevents_late_answer(self):
        self.start_monitor()
        eid=self.respond()["id"]
        self.source.write_text("New report")
        with self.assertRaisesRegex(ValueError,"recheck"): self.dispose(eid,"file",resolve="answer")
        with self.db: q.event(self.db,"speech","withdraw","Superseded","clearance","tester")
        self.dispose(eid,"file")
        self.assertEqual(self.row()["asks"][0]["status"],"withdrawn")

    def test_pre_monitor_notes_are_never_replayed(self):
        with self.db:
            old=q.event(self.db,"speech","reply","Old, saved locally","clearance","tester","unrouted")
            legacy=q.event(self.db,"speech","clarify","Old direct delivery","clearance","tester","notified")
        reopened=q.connect(self.store,self.seed,self.home)
        try:
            self.assertFalse(q.monitor.pending(reopened)["items"])
            with patch.object(q.routing,"can_receive",return_value=True):
                self.assertEqual([m["id"] for m in q.receive(reopened)["messages"]],[legacy])
                q.receive(reopened,legacy,"Original clarification returned")
            self.assertEqual(q.view(reopened,self.home)["streams"][0]["asks"][0]["status"],"open")
            e=reopened.execute("SELECT delivery FROM events WHERE id=?",(old,)).fetchone()
            self.assertEqual(e[0],"unrouted")
        finally: reopened.close()
    def test_missing_seed_not_zero_and_invalid_date(self):
        with self.assertRaises(OSError): q.connect(self.home/"missingdb",self.home/"no-seed",self.home)
        with self.assertRaises(ValueError): q.reschedule(self.db,"speech",when="2027-02-30")
        with self.assertRaises(ValueError): q.sourcepath("wt/../secrets.md",self.home)
    def test_review_refreshes_only_with_deliberate_recitation(self):
        self.source.write_text("A revised scoped report.")
        self.assertEqual(self.row()["fresh"],"changed")
        with patch.object(q.routing,"can_receive",return_value=True):
            q.review(self.db,"speech","reviewer","wt/evidence.md","Waiting for test access","Dry run","blocked","Lab",self.home)
        self.assertEqual(self.row()["fresh"],"current")
        self.assertEqual(self.row()["by"],"reviewer")
        self.assertEqual(self.row()["asks"][0]["origin"],"tester")
        self.assertEqual(self.row()["origin"],q.UNBOUND)
    def test_no_replay_of_starter_file_over_user_state(self):
        q.reschedule(self.db,"speech",reason="Cannot staff this")
        self.seed.write_text("{broken")
        reopened=q.connect(self.store,self.seed,self.home)
        try: self.assertEqual(q.view(reopened,self.home)["streams"][0]["state"],"parked")
        finally: reopened.close()
    def test_human_plan_survives_worker_review_until_explicit_unplan(self):
        q.reschedule(self.db,"speech",when="2027-01-10")
        with patch.object(q.routing,"can_receive",return_value=True):
            q.review(self.db,"speech","worker","wt/evidence.md","New fake report","Local check","moving","Team",self.home)
        self.assertEqual(self.row()["state"],"scheduled")
        self.assertEqual(self.row()["reportedState"],"moving")
        self.assertEqual(self.row()["revisit"],"2027-01-10")
        q.unplan(self.db,"speech")
        self.assertEqual(self.row()["state"],"moving")
        self.assertFalse(self.row()["plan"])


if __name__ == "__main__":
    unittest.main()
