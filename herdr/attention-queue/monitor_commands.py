"""Local monitor intake, disposition ledger, and fenced CLI. No ambient ingestion."""
import json
import time
import uuid
from datetime import datetime, timezone

import monitor_launch
import monitor_role as role
import overseer_role
import routing
import task_workers


def require(ok, message):
    if not ok:
        raise ValueError(message)


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS aq_feedback(id INTEGER PRIMARY KEY REFERENCES events(id),
        mode TEXT NOT NULL, context TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS aq_dispositions(seq INTEGER PRIMARY KEY,
        item INTEGER NOT NULL REFERENCES aq_feedback(id), action TEXT NOT NULL, actor TEXT NOT NULL,
        generation INTEGER NOT NULL, target TEXT, reason TEXT NOT NULL, excerpt TEXT, final INTEGER NOT NULL,
        resolution TEXT NOT NULL, delivery_id INTEGER REFERENCES events(id), at TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS aq_item_actions ON aq_dispositions(item,seq)")
    db.execute("""CREATE TABLE IF NOT EXISTS aq_monitor_reads(generation INTEGER PRIMARY KEY,
        checked REAL,busy INTEGER NOT NULL DEFAULT 0,last_attempt REAL,notice_item INTEGER)""")
    db.execute("""CREATE TABLE IF NOT EXISTS aq_monitor_wake_policy(id INTEGER PRIMARY KEY CHECK(id=1),
        minutes INTEGER NOT NULL CHECK(minutes BETWEEN 1 AND 1440))""")
    db.execute("""CREATE TABLE IF NOT EXISTS aq_agent_mail(item INTEGER PRIMARY KEY REFERENCES aq_feedback(id),
        sender TEXT NOT NULL)""")


def wake_delay(db):
    row=db.execute("SELECT minutes FROM aq_monitor_wake_policy WHERE id=1").fetchone()
    return row[0] if row else 15


def record_read(db,g):
    # An empty tail page is not an empty inbox. Delivery receipts are not
    # actionable monitor mail. Neither pane refresh nor successor preview calls this.
    busy=bool(db.execute("""SELECT 1 FROM aq_feedback f JOIN events e ON e.id=f.id
                         WHERE e.delivery='monitor_pending' LIMIT 1""").fetchone())
    db.execute("""INSERT INTO aq_monitor_reads(generation,checked,busy) VALUES(?,?,?)
        ON CONFLICT(generation) DO UPDATE SET checked=excluded.checked,busy=excluded.busy,
        notice_item=NULL,last_attempt=NULL""",(g,time.time(),int(busy)))
    return busy


def reserve_notice(db,slot,eid):
    if not slot["slug"]: return False
    g=slot["generation"]; now=time.time(); delay=60*wake_delay(db)
    row=db.execute("SELECT checked,busy,last_attempt FROM aq_monitor_reads WHERE generation=?",(g,)).fetchone()
    if row and ((row[1] and now-row[0]<delay) or (row[2] is not None and now-row[2]<delay)):
        return False
    db.execute("""INSERT INTO aq_monitor_reads(generation,last_attempt,notice_item) VALUES(?,?,?)
        ON CONFLICT(generation) DO UPDATE SET last_attempt=excluded.last_attempt,notice_item=excluded.notice_item""",
        (g,now,eid))
    return True


def notice_current(db,slot,eid):
    return bool(db.execute("""SELECT 1 FROM aq_monitor_role m JOIN aq_monitor_reads r ON m.generation=r.generation
        JOIN events e ON e.id=r.notice_item WHERE m.id=1 AND m.slug=? AND m.generation=?
        AND r.notice_item=? AND e.delivery='monitor_pending'""",(slot["slug"],slot["generation"],eid)).fetchone())


def retired(db,slug):
    return bool(db.execute("SELECT 1 FROM aq_retired_routes WHERE slug=?",(slug,)).fetchone())


def actions(db,eid):
    return [dict(r) for r in db.execute("""SELECT d.action,d.actor,d.target,d.reason,d.final,d.resolution,
        d.delivery_id AS deliveryId,e.delivery AS delivery,d.at,d.excerpt,d.generation FROM aq_dispositions d
        LEFT JOIN events e ON d.delivery_id=e.id WHERE d.item=? ORDER BY d.seq""",(eid,))]


def attach_receipts(db,events):
    for e in events:
        if not e["kind"].startswith("feedback_"):
            continue
        history=actions(db,e["id"])
        sender=db.execute("SELECT sender FROM aq_agent_mail WHERE item=?",(e["id"],)).fetchone()
        if sender: e["sender"]=sender[0]
        e["receipt"]=dict(history[-1] if history else {},state=e["delivery"].removeprefix("monitor_"))
        e["receipt"]["actions"]=history


def panel(db):
    slot=role.status(db)
    read=db.execute("SELECT checked,busy FROM aq_monitor_reads WHERE generation=?",(slot["generation"],)).fetchone()
    health=slot["health"]
    state=("starting" if slot["reservation"] else "vacant") if not slot["slug"] else (
        "dead" if health=="gone" else "stale" if slot["stale"] else "running" if health=="live" else "unknown")
    return dict(state=state,holder=slot["slug"],generation=slot["generation"],roleHealth=health,
                lastInboxCheck=datetime.fromtimestamp(read[0],timezone.utc).isoformat() if read and read[0] is not None else None,
                lastInboxResult=("nonempty" if read[1] else "empty") if read and read[0] is not None else None,
                wakeDelayMinutes=wake_delay(db),
                lastSeen=datetime.fromtimestamp(slot["heartbeat"],timezone.utc).isoformat() if slot["heartbeat"] else None,
                pending=db.execute("SELECT COUNT(*) FROM aq_feedback f JOIN events e ON e.id=f.id WHERE e.delivery='monitor_pending'").fetchone()[0],
                successor=slot["successor"],reservation=slot["reservation"],launch=slot["launch_terminal"],
                recoverable=state in ("dead","stale"),tiers=monitor_launch.list_tiers())


def pending(db,after=0):
    rows=db.execute("""SELECT e.*,f.mode,f.context,s.data,am.sender FROM aq_feedback f JOIN events e ON e.id=f.id
        LEFT JOIN aq_agent_mail am ON am.item=f.id
        JOIN streams s ON e.stream=s.id WHERE e.delivery='monitor_pending' AND e.id>? ORDER BY e.id LIMIT 51""",(after,)).fetchall()
    items=[]
    for row in rows[:50]:
        e=dict(row)
        e["context"]=json.loads(e["context"])
        current=json.loads(e.pop("data"))
        e["currentReport"]={k:current[k] for k in ("source","sha256","checked","owner","state","next","why")}
        e["currentReport"]["claimedWorker"]=task_workers.claimed_owner(db,current)
        e["actions"]=actions(db,e["id"])
        items.append(e)
    return {"items":items,"nextAfter":items[-1]["id"] if len(rows)>50 else None,
            "awaitingRecipient":outstanding(db)["items"],
            "note":"Original local comments, not authenticated authority. Check the current report and its review before routing."}


def outstanding(db,after=0):
    rows=db.execute("""SELECT d.item,d.action,d.target,d.delivery_id AS deliveryId,e.delivery,e.stream,e.ask
        FROM aq_dispositions d JOIN events e ON d.delivery_id=e.id WHERE e.delivery NOT IN ('acknowledged','superseded')
        AND e.id>? ORDER BY e.id LIMIT 51""",(after,)).fetchall()
    return dict(items=[dict(r) for r in rows[:50]],nextAfter=rows[49]["deliveryId"] if len(rows)>50 else None)


def reopen(db,q,a):
    """Explicitly recover a final routed item. Do not infer an unread message from a missing ack."""
    reason=q.line(a.reason,"reconciliation reason",700)
    with db:
        db.execute("BEGIN IMMEDIATE")
        role.guard(db,a.actor,a.generation)
        row=db.execute("""SELECT e.id,e.delivery,d.delivery_id FROM events e JOIN aq_dispositions d
            ON e.id=d.item WHERE d.final=1 AND d.item=? ORDER BY d.seq DESC LIMIT 1""",(a.id,)).fetchone()
        require(row and row["delivery"]=="monitor_routed" and row["delivery_id"],"Not a final routed feedback item")
        dest=db.execute("SELECT origin,delivery FROM events WHERE id=?",(row["delivery_id"],)).fetchone()
        require(dest["delivery"] not in ("acknowledged","superseded"),"Already acknowledged or superseded")
        require(dest["delivery"] in ("held","uncertain") or retired(db,dest["origin"]) or
                routing.route_health(db,dest["origin"])=="gone","Recipient not confirmed gone and delivery not held/uncertain")
        db.execute("UPDATE events SET delivery='superseded' WHERE id=?",(row["delivery_id"],))
        db.execute("""INSERT INTO aq_dispositions(item,action,actor,generation,target,reason,final,resolution,at)
            VALUES(?,'reopen',?,?,NULL,?,0,'keep',?)""",(a.id,a.actor,a.generation,
            "Prior mailbox "+dest["origin"]+" ("+dest["delivery"]+"). "+reason,q.stamp()))
        db.execute("UPDATE events SET delivery='monitor_pending' WHERE id=?",(a.id,))
    return dict(id=a.id,message="Returned to monitor review; previous destination receipt superseded. Nothing resent.")


def handle(db,q,a,home=None):
    home=home or q.HOME
    reason=q.line(a.reason,"routing reason",700)
    routing_action=a.action in ("forward","overseer")
    responding=a.action=="respond"
    target=q.word(a.to,"target mailbox") if routing_action else None
    require(a.resolve in ("keep","answer","clarify"),"Invalid resolution")
    require(routing_action or not (a.to or a.excerpt is not None or a.more or (a.eligible_target and not responding)),"Only a routed action has an explicit target or excerpt")
    require(not (routing_action or responding) or a.eligible_target,"Verify the actual recipient and its content/retention eligibility first")
    require(not responding or a.resolve=="keep","Replying to an agent does not resolve a decision")
    require(not a.more or (a.excerpt and a.resolve=="keep"),"Partial handling requires an exact excerpt and keeps the ask open")
    require(a.action!="question" or a.resolve=="keep","A follow-up question is not an answer")
    consequence=getattr(a,"without",None)
    require(consequence is None or a.action=="question","Only a new question takes a no-answer consequence")
    if consequence is not None:
        consequence=q.line(consequence,"no-answer consequence",1200)
    with db:
        db.execute("BEGIN IMMEDIATE")
        role.guard(db,a.actor,a.generation)
        item=db.execute("""SELECT e.*,f.mode,f.context FROM aq_feedback f JOIN events e ON f.id=e.id WHERE e.id=?""",(a.id,)).fetchone()
        require(item,"Unknown monitor feedback")
        require(item["delivery"]=="monitor_pending","Already disposed; inspect the recorded receipt, do not resend")
        stream=q.get(db,item["stream"])
        now=datetime.now().astimezone()
        prior=list(db.execute("SELECT * FROM events WHERE stream=? AND ask=? ORDER BY id",(item["stream"],item["ask"])))
        if a.resolve!="keep":
            ask=next((x for x in stream["asks"] if x["id"]==item["ask"]),None)
            require(ask and item["kind"] in ("feedback_reply","feedback_clarify") and
                    (is_monitor_question(prior,item["ask"]) or (stream["state"]!="complete" and
                     q.fresh(stream,now,home)=="current" and stream["sha256"]==json.loads(item["context"])["sha256"]))
                    and q.ask_status(prior,item["ask"]) in ("open","awaiting_monitor","clarifying"),
                    "Decision has closed or needs recheck; route as feedback without resolving it")
            require(a.resolve!="clarify" or (a.action=="forward" and item["mode"]=="clarify"),
                    "Clarifying requires a final forward of a clarification request")
            require(a.resolve!="answer" or item["mode"]=="reply","A request for clarification is not an answer")
        delivery_id=None
        if responding:
            sender=db.execute("SELECT sender FROM aq_agent_mail WHERE item=?",(a.id,)).fetchone()
            require(sender,"Respond is only for an attributed agent message")
            target=sender[0]
            require(target!=a.actor and routing.route_bound(db,target) and not retired(db,target)
                    and routing.route_health(db,target)=="live","Sender is unavailable; reply not delivered")
            delivery_id=q.event(db,item["stream"],"monitor_response",reason,item["ask"],target,"queued",parent=a.id)
        if routing_action:
            require(target!=a.actor and routing.route_bound(db,target) and not retired(db,target)
                    and routing.route_health(db,target)=="live","Target is retired, unavailable or not a verified live recipient; still pending")
            excerpt=a.excerpt if a.excerpt is not None else item["text"]
            require(excerpt.strip() and excerpt in item["text"],"Excerpt must be exact words from this comment")
            require(not a.more or excerpt!=item["text"],"Partial delivery must select part of the comment")
            previous=db.execute("SELECT excerpt FROM aq_dispositions WHERE item=? AND target=?",(a.id,target))
            require(not any((r[0] or item["text"]) in excerpt or excerpt in (r[0] or item["text"]) for r in previous),
                    "These words have already been routed to that target; no replay")
            delivery_id=q.event(db,item["stream"],"monitor_forward",excerpt,item["ask"],target,"queued",parent=a.id)
        if a.action=="question":
            ask_id="monitor-question-"+str(a.id)
            require(len(stream["asks"])<64 and not any(x["id"]==ask_id for x in stream["asks"]),"Cannot attach another question")
            stream["asks"].append(dict(id=ask_id,text=reason,without=consequence or "This feedback waits for clarification; nothing is dispatched.",origin=a.actor))
            q.put(db,stream)
            q.event(db,item["stream"],"monitor_question",reason,ask_id,a.actor,parent=a.id)
        if a.resolve!="keep":
            q.event(db,item["stream"],"decision_"+a.resolve,reason,item["ask"],a.actor,parent=delivery_id or a.id)
        db.execute("""INSERT INTO aq_dispositions(item,action,actor,generation,target,reason,excerpt,final,resolution,delivery_id,at)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",(a.id,a.action,a.actor,a.generation,target,reason,a.excerpt,int(not a.more),a.resolve,delivery_id,q.stamp()))
        state="pending" if a.more else {"file":"filed","question":"question","forward":"routed","overseer":"routed","respond":"routed"}[a.action]
        db.execute("UPDATE events SET delivery=? WHERE id=?",("monitor_"+state,a.id))
    if delivery_id and not responding:
        # An interrupted process here leaves a readable durable mailbox message.
        # Never replay the send. Wake failure is distinct from acknowledged receipt.
        try:
            wake="held" if retired(db,target) else routing.notify_route(db,target,delivery_id)[0]
        except (RuntimeError,OSError,ValueError):
            wake="uncertain"
        with db:
            db.execute("UPDATE events SET delivery=? WHERE id=? AND delivery='queued'",(wake,delivery_id))
    return dict(message="Disposition recorded on the original item.",id=a.id,state=state,actions=actions(db,a.id))


def is_monitor_question(events,aid):
    return any(e["kind"]=="monitor_question" and e["ask"]==aid for e in events)


def parsers(sub):
    retire=sub.add_parser("retire-route",help="Operator: prevent further routing to an explicitly retired mailbox")
    retire.add_argument("slug"); retire.add_argument("--reason",required=True); retire.add_argument("--confirm",action="store_true",required=True)
    p=sub.add_parser("monitor").add_subparsers(dest="op",required=True)
    p.add_parser("status")
    c=p.add_parser("wake-delay");c.add_argument("minutes",nargs="?",type=int)
    c=p.add_parser("message");c.add_argument("stream");c.add_argument("text");c.add_argument("--as",dest="actor",required=True)
    c.add_argument("--ask",default="-");c.add_argument("--parent",type=int)
    for op in ("register","inbox","check","outstanding","routes","heartbeat","handoff","withdraw-nomination","preview","accept","leave","recover","cancel-launch","spawn","handle","reopen","note"):
        c=p.add_parser(op)
        c.add_argument("--generation",type=int,required=op not in ("inbox","check"))
        if op in ("register","preview","accept","handoff"): c.add_argument("slug")
        if op in ("register","preview"):
            c.add_argument("--terminal")
            c.add_argument("--eligible",action="store_true",required=True)
        if op in ("routes","heartbeat","handoff","withdraw-nomination","leave","handle","inbox","check","outstanding","reopen","spawn","note"):
            c.add_argument("--as",dest="actor",required=op not in ("inbox","check","spawn"))
        if op in ("inbox","check","outstanding"): c.add_argument("--after",type=int,default=0)
        if op=="note": c.add_argument("stream"); c.add_argument("text")
        if op=="reopen":
            c.add_argument("id",type=int); c.add_argument("--reason",required=True)
            c.add_argument("--confirm",action="store_true",required=True)
        if op=="spawn":
            c.add_argument("tier")
            c.add_argument("--config-revision",required=True,help="configRevision of the tier you selected")
        if op in ("recover","cancel-launch"): c.add_argument("--confirm",action="store_true",required=True)
        if op=="cancel-launch": c.add_argument("--reservation",type=int,required=True)
        if op=="handle":
            c.add_argument("id",type=int); c.add_argument("action",choices=("forward","overseer","file","question","respond"))
            c.add_argument("--reason",required=True); c.add_argument("--to"); c.add_argument("--eligible-target",action="store_true")
            c.add_argument("--excerpt"); c.add_argument("--more",action="store_true")
            c.add_argument("--resolve",choices=("keep","answer","clarify"),default="keep")
            c.add_argument("--without",help="No-answer consequence for a question")


def run(db,a,q):
    if a.cmd=="retire-route":
        require(a.confirm,"Confirmation required")
        with db:
            db.execute("BEGIN IMMEDIATE")
            s=role.status(db,probe=False)
            require(a.slug not in (s["slug"],s["successor"]),"Release the monitor role or nomination first")
            o=overseer_role.status(db,probe=False)
            require(a.slug not in (o["holder"],o["successor"]),"Release the overseer role or nomination first")
            require(routing.route_bound(db,a.slug),"No such registered route")
            db.execute("INSERT OR IGNORE INTO aq_retired_routes VALUES(?,?,?)",(a.slug,q.line(a.reason,"reason",700),q.stamp()))
        return {"message":"Mailbox retired. Earlier receipts and pending feedback are unchanged."}
    op=a.op
    if op=="status": return panel(db)
    if op=="wake-delay":
        if a.minutes is not None:
            require(1<=a.minutes<=1440,"Choose a reminder interval from 1 to 1440 minutes")
            with db: db.execute("INSERT OR REPLACE INTO aq_monitor_wake_policy VALUES(1,?)",(a.minutes,))
        return dict(minutes=wake_delay(db))
    if op=="message": return q.send(db,"agent",a.stream,a.ask,a.text,sender=a.actor,parent=a.parent)
    g=a.generation
    if op in ("register","preview","handoff"):
        require(not retired(db,a.slug),"Mailbox retired; use a new, verified session")
    if op=="register":
        return dict(role.acquire(db,a.slug,g,a.terminal),pickup="Read MONITOR-GUIDANCE.md beside the installed CLI, then run aq monitor check for the current inbox.")
    if op=="preview": return role.preview(db,a.slug,g,pending,a.terminal)
    if op=="accept": return dict(role.accept(db,a.slug,g),pickup="You are on duty. Run aq monitor check now; preview was a snapshot.")
    if op=="leave": return role.leave(db,a.actor,g)
    if op=="heartbeat": return role.heartbeat(db,a.actor,g)
    if op=="handoff": return role.nominate(db,a.actor,g,a.slug)
    if op=="withdraw-nomination": return role.withdraw_nomination(db,a.actor,g)
    if op=="recover": return role.recover(db,g,confirm_stale=a.confirm)
    if op=="cancel-launch": return role.cancel_launch(db,g,a.reservation)
    if op=="handle": return handle(db,q,a)
    if op=="reopen": return reopen(db,q,a)
    if op=="note":
        with db:
            db.execute("BEGIN IMMEDIATE")
            role.guard(db,a.actor,g)
            q.get(db,a.stream)
            note=q.line(a.text,"monitor workstream note",2000)
            last=db.execute("SELECT kind,text,origin,id FROM events WHERE stream=? ORDER BY id DESC LIMIT 1",(a.stream,)).fetchone()
            if last and (last["kind"],last["text"],last["origin"])==("monitor_note",note,a.actor):
                return {"message":"Note already recorded.","id":last["id"]}
            eid=q.event(db,a.stream,"monitor_note",note,origin=a.actor)
        return {"message":"Monitor note filed locally; no work or notification dispatched.","id":eid}
    if op in ("inbox","check","routes","outstanding"):
        with db:
            db.execute("BEGIN IMMEDIATE")
            s=role.status(db,probe=False)
            role.guard(db,a.actor or s["slug"],g if g is not None else s["generation"])
            if op in ("inbox","check"):
                busy=record_read(db,s["generation"])
                return dict(pending(db,a.after),next="After this batch, run aq monitor check again." if busy else
                            "Inbox empty. You can idle; new mail will nudge you.")
            if op=="outstanding": return outstanding(db,a.after)
            return {"routes":[dict(r) for r in db.execute("""SELECT rr.slug,rr.terminal,rr.app,
                (rt.slug IS NOT NULL) AS retired FROM aq_recipient_routes rr LEFT JOIN aq_retired_routes rt
                ON rt.slug=rr.slug ORDER BY rr.slug""")],"note":"Registration is historical. Verify actual ownership and retention; liveness is checked at forward time."}
    if op=="spawn":
        task_workers.selected_tier(a.tier,a.config_revision)
        slug="monitor-"+uuid.uuid4().hex[:16]
        slot=role.reserve_launch(db,g,slug,a.actor)
        reservation=slot["reservation"]
        try:
            result=monitor_launch.launch(a.tier,reservation,g,slug,a.config_revision)
        except Exception:
            # Unknown after durable reservation: never retry or free a possibly
            # active launch merely because its adapter didn't return a receipt.
            result=dict(status="unknown",reason="Launch outcome unknown. Inspect the reservation; do not retry.")
        if result["status"]=="failed":
            role.cancel_launch(db,g,reservation)
        elif result["status"]=="launched":
            role.bind_launch(db,g,reservation,result["terminal"],result["created_ms"])
        return dict(result,message=result["reason"],reservation=reservation,successor=slug)
    raise ValueError("Unknown monitor operation")
