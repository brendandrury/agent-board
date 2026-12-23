#!/usr/bin/python3
"""Local store and agent interface for Herdr's Tasks & Asks pane. Python 3.9+."""
import argparse
import hashlib
import json
import os
import re
import sqlite3
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import routing
import monitor_role
import overseer_role
import monitor_commands as monitor
import task_workers
import stream_editors

HERE = Path(__file__).resolve().parent
HOME = Path.home()
STATE = HOME / ".local/share/herdr-attention-queue"
LANES = {"primary", "interrupt", "other"}
STATES = {"moving", "blocked", "parked", "scheduled", "complete"}
UNBOUND = "unassigned"
COVERAGE = "Selected local workstreams, not a full backlog. Checked against local reports; not live Jira, GitHub or production."


def stamp():
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


def check(ok, message):
    if not ok:
        raise ValueError(message)


def word(v, name):
    check(isinstance(v, str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", v), "Invalid " + name)
    return v


def line(v, name, n=2000):
    check(isinstance(v, str) and 0 < len(v.strip()) <= n and "\0" not in v,
          "Missing or excessive " + name)
    return v.strip()


def timestamp(s):
    when = datetime.fromisoformat(str(s).replace("Z", "+00:00"))
    check(when.tzinfo is not None, "Check time must include a timezone")
    return when


def day(s):
    check(isinstance(s, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", s), "Use YYYY-MM-DD for a revisit date")
    return date.fromisoformat(s)


def sourcepath(src, home):
    line(src, "source", 700)
    parts = Path(src).parts
    check(len(parts) > 1 and parts[0] == "wt" and ".." not in parts and Path(src).suffix.lower() == ".md",
          "Evidence must be a Markdown file under ~/wt")
    root = (home / "wt").resolve()
    p = (home / src).resolve()
    check(root in p.parents, "Evidence resolved outside ~/wt")
    return p


def digest(src, home):
    with sourcepath(src, home).open("rb") as f:
        body = f.read(512 * 1024 + 1)
    check(len(body) <= 512 * 1024, "Evidence exceeds 512 KiB")
    return hashlib.sha256(body).hexdigest()


def validate(row, home):
    check(isinstance(row, dict), "Expected a workstream object")
    out = {k: line(row.get(k), k, n) for k, n in
           (("title", 180), ("owner", 160), ("why", 2000), ("next", 1200), ("checked", 60), ("by", 160), ("source", 700))}
    out["id"] = word(row.get("id"), "workstream id")
    out["origin"] = word(row.get("origin", UNBOUND), "origin")
    for k, options in (("lane", LANES), ("state", STATES)):
        check(row.get(k) in options, "Invalid " + k)
        out[k] = row[k]
    sourcepath(out["source"], home)
    ts = timestamp(out["checked"])
    check(ts <= datetime.now(timezone.utc) + timedelta(minutes=2), "Check time is in the future")
    sha = row.get("sha256")
    check(isinstance(sha, str) and re.fullmatch("[0-9a-f]{64}", sha), "Expected SHA-256 of the reviewed local evidence")
    out["sha256"] = sha
    out["revisit"] = row.get("revisit") or None
    if out["revisit"]:
        day(out["revisit"])
    check(out["state"] != "scheduled" or out["revisit"], "Scheduled work must have a revisit date")
    asks = row.get("asks", [])
    check(isinstance(asks, list) and len(asks) <= 64, "Invalid ask list")
    out["asks"] = []
    for a in asks:
        check(isinstance(a, dict), "Invalid ask")
        out["asks"].append(dict(id=word(a.get("id"), "ask id"), text=line(a.get("text"), "question", 700),
                                without=line(a.get("without"), "without a response", 1200),
                                origin=word(a.get("origin", out["origin"]), "ask origin")))
    check(len({a["id"] for a in out["asks"]}) == len(asks), "Duplicate ask id")
    return out


def freshness(row, now, home):
    try:
        if digest(row["source"], home) != row["sha256"]:
            return "changed", "Reviewed source contents changed."
        src = sourcepath(row["source"], home)
        checked = timestamp(row["checked"]).timestamp()
        # A worker's STATUS need not change when an independent REVIEW lands.
        # Only look at named report files in this item's own directory; a later
        # artifact is a recheck signal, NOT a new state or a verification.
        for name in ("REVIEW.md","SECOND-READ.md","STATUS.md","REPORT.md","RESULT.md"):
            sibling = src.with_name(name)
            if sibling == src or sibling.is_symlink():
                continue
            try:
                mtime = sibling.stat().st_mtime
            except FileNotFoundError:
                continue
            if mtime > checked:
                return "changed", name + " was written after this review."
    except (OSError, ValueError, RuntimeError):
        return "missing", "Cannot check the local evidence."
    ttl = 1 if row["asks"] or row["state"] in ("moving", "blocked") else (30 if row["state"] == "complete" else 7)
    age = now - timestamp(row["checked"])
    if timedelta(minutes=-2) <= age < timedelta(days=ttl):
        return "current", ""
    return "stale", "The local review has expired or its clock is inconsistent."


def fresh(row, now, home):
    return freshness(row, now, home)[0]


def event(db, sid, kind, text, ask="-", origin=UNBOUND, delivery="", parent=None, at=None):
    cur = db.execute("INSERT INTO events(stream,ask,kind,text,origin,delivery,parent,at) VALUES(?,?,?,?,?,?,?,?)",
                     (sid, ask, kind, text, origin, delivery, parent, at or stamp()))
    return cur.lastrowid


def connect(store=STATE, seed=HERE / "seed.json", home=HOME):
    store.mkdir(mode=0o700, parents=True, exist_ok=True)
    db = sqlite3.connect(str(store / "queue.sqlite3"), timeout=4)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA foreign_keys=ON")
    db.executescript("""
      CREATE TABLE IF NOT EXISTS streams(id TEXT PRIMARY KEY, data TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS plans(stream TEXT PRIMARY KEY REFERENCES streams(id), data TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS meta(key TEXT PRIMARY KEY, value TEXT NOT NULL);
      CREATE TABLE IF NOT EXISTS events(id INTEGER PRIMARY KEY AUTOINCREMENT, stream TEXT NOT NULL REFERENCES streams(id),
        ask TEXT NOT NULL, kind TEXT NOT NULL, text TEXT NOT NULL, origin TEXT NOT NULL, delivery TEXT NOT NULL,
        parent INTEGER, at TEXT NOT NULL);
      CREATE INDEX IF NOT EXISTS thread_events ON events(stream,id);
      CREATE INDEX IF NOT EXISTS mailbox ON events(origin,delivery,id);
      CREATE TABLE IF NOT EXISTS aq_urgency(stream TEXT NOT NULL REFERENCES streams(id),ask TEXT NOT NULL,
        PRIMARY KEY(stream,ask));
    """)
    routing.init_routes(db)
    monitor_role.init_role(db)
    overseer_role.init(db)
    monitor.init(db)
    stream_editors.init(db)
    task_workers.init(db)
    db.commit()
    if not db.execute("SELECT 1 FROM meta WHERE key='seed'").fetchone():
        with db:
            db.execute("BEGIN IMMEDIATE")
            if not db.execute("SELECT 1 FROM meta WHERE key='seed'").fetchone():
                doc = json.loads(seed.read_text())
                check(doc.get("version") == 1 and isinstance(doc.get("streams"), list), "Invalid starter data")
                for row in doc["streams"]:
                    r = validate(row, home)
                    db.execute("INSERT INTO streams VALUES(?,?)", (r["id"], json.dumps(r)))
                    event(db, r["id"], "filed", r["why"], at=r["checked"])
                db.execute("INSERT INTO meta VALUES('seed','1')")
    return db


def get(db, sid):
    row = db.execute("SELECT data FROM streams WHERE id=?", (sid,)).fetchone()
    check(row, "Unknown workstream")
    return json.loads(row[0])


def put(db, row):
    db.execute("INSERT INTO streams VALUES(?,?) ON CONFLICT(id) DO UPDATE SET data=excluded.data",
               (row["id"], json.dumps(row)))


def bound(db, origin):
    return origin != UNBOUND and routing.route_bound(db, origin)


def ask_status(events, aid):
    status = "open"
    pending_clarification = None
    awaiting = False
    for e in events:
        if e["ask"] != aid or e["delivery"] == "unrouted":
            continue
        if e["kind"] in ("feedback_reply", "feedback_clarify") and e["delivery"] == "monitor_pending":
            awaiting = True
        elif e["kind"] in ("reply","decision_answer"):
            status = "answered"
        elif e["kind"] == "withdraw":
            status = "withdrawn"
        elif e["kind"] in ("clarify","decision_clarify"):
            status = "clarifying"
            pending_clarification = e["parent"] if e["kind"] == "decision_clarify" else e["id"]
        elif (e["kind"] == "followup" and status == "clarifying"
              and e["parent"] == pending_clarification):
            status = "open"
    return "awaiting_monitor" if awaiting and status in ("open","clarifying") else status


def view(db, home=HOME, now=None):
    now = now or datetime.now().astimezone()
    streams = []
    for dbrow in db.execute("SELECT data FROM streams ORDER BY rowid"):
        r = json.loads(dbrow[0])
        ev = [dict(e) for e in db.execute("SELECT id,ask,kind,text,origin,delivery,parent,at FROM events WHERE stream=? ORDER BY id", (r["id"],))]
        monitor.attach_receipts(db, ev)
        plan_row = db.execute("SELECT data FROM plans WHERE stream=?", (r["id"],)).fetchone()
        plan = json.loads(plan_row[0]) if plan_row else None
        freshness_state,hint = freshness(r, now, home)
        flags={x[0] for x in db.execute("SELECT ask FROM aq_urgency WHERE stream=?",(r["id"],))}
        r["urgent"] = "-" in flags
        r["editor"] = stream_editors.status(db,r)
        r["worker"] = task_workers.worker(db,r,home,sys.modules[__name__])
        r["reportedOwner"] = r["owner"]
        r["owner"] = task_workers.claimed_owner(db,r) or r["owner"]
        r.update(fresh=freshness_state, changeHint=hint, originBound=bound(db, r["origin"]), plan=plan,
                 reportedState=r["state"], reportedWhy=r["why"], reportedRevisit=r["revisit"])
        if plan:
            r.update({k: plan[k] for k in ("state", "why", "revisit")})
        r["due"] = bool(r["state"] != "complete" and r["revisit"] and day(r["revisit"]) <= now.date())
        for a in r["asks"]:
            a.update(status=ask_status(ev, a["id"]), originBound=bound(db, a["origin"]),urgent=a["id"] in flags,
                     monitorQuestion=monitor.is_monitor_question(ev,a["id"]))
        r["events"] = ev
        streams.append(r)
    return dict(day=now.date().isoformat(), streams=streams, coverage=COVERAGE, monitor=monitor.panel(db))


def upsert(db, row, actor, home=HOME,initial_editor=None,create_only=False):
    r = validate(row, home)
    check(digest(r["source"], home) == r["sha256"], "Source changed before filing; review it first")
    with db:
        db.execute("BEGIN IMMEDIATE")
        check(routing.can_receive(db,actor),"File from a registered agent session")
        old = get(db, r["id"]) if db.execute("SELECT 1 FROM streams WHERE id=?", (r["id"],)).fetchone() else None
        check(not old or not (create_only or initial_editor is not None),"Stream already exists; use editor offer or review")
        if old:
            check(r["origin"]==old["origin"],"Cannot file for another initiator; original stream origin is immutable")
            check(stream_editors.is_editor(db,old,actor),"Only the verified continuing editor can replace the report")
            if actor!=old["origin"]:
                r["by"]=actor
        else:
            check(r["origin"]==actor,"Cannot file for another initiator")
        prior = {a["id"]: a for a in old["asks"]} if old else {}
        for a in r["asks"]:
            check((a["id"] in prior and prior[a["id"]] == a) or (a["id"] not in prior and a["origin"] == actor),
                  "Ask ids bind immutable wording and recipient; use a new id for a new decision")
        merged = dict(prior)
        merged.update({a["id"]: a for a in r["asks"]})
        check(len(merged)<=64,"Too many asks on this workstream")
        r["asks"] = list(merged.values())
        if old and r == old:
            return {"message": "Unchanged."}
        check(not old or timestamp(r["checked"]) >= timestamp(old["checked"]), "Older check cannot replace newer filing")
        put(db, r)
        event(db, r["id"], "updated" if old else "filed", r["why"], origin=actor)
        if initial_editor is not None:
            offer=stream_editors.initial(db,r,actor,word(initial_editor,"editor mailbox"),sys.modules[__name__])
            return dict(offer,message="Workstream filed. Editing rights transfer when the named recipient accepts.")
    return {"message": "Workstream filed."}


def review(db, sid, actor, source, why, next_step, state, owner, home=HOME,monitor_generation=None):
    """Renew an editorial claim, not the route of an old ask. Never automatic."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        check(routing.can_receive(db, actor), "Review from a registered agent session")
        r = get(db, sid)
        original = r["origin"]
        continuing=stream_editors.current(db,r)
        if monitor_generation is not None:
            monitor_role.guard(db,actor,monitor_generation)
            w=task_workers.worker(db,r,home,sys.modules[__name__])
            check(w["unassigned"] and w["state"]=="unassigned","Coordinate with the assigned owner or pending worker; use a monitor note instead")
            check(continuing==original or stream_editors.is_editor(db,r,actor),"Coordinate with the assigned continuing editor; use a monitor note instead")
            check(owner==r["owner"],"Unowned review is not an assignment; preserve the reported owner")
        else:
            holder=task_workers.is_holder(db,sid,actor)
            legacy=continuing == UNBOUND and task_workers.worker(db,r,home,sys.modules[__name__])["reservation"] is None
            check(legacy or stream_editors.is_editor(db,r,actor) or holder, "Review another agent’s stream with its continuing editor or claimed task owner")
            if holder and continuing != actor:
                check(owner in (r["owner"],actor),"Worker review must retain owner or identify its verified holder")
        r.update(source=source, sha256=digest(source, home), why=why, next=next_step, checked=stamp(), by=actor,
                 state=state, owner=owner)
        if state in ("moving", "complete"):
            r["revisit"] = None
        r = validate(r, home)
        put(db, r)
        event(db, sid, "reviewed", why, origin=actor)
    return {"message": "Local claim reviewed. Delivery routes did not change."}


def send(db, kind, sid, aid, text, home=HOME, *, sender=None,parent=None):
    text = line(text, "response", 4000)
    check(kind in ("reply","clarify","agent") and (kind=="agent")==bool(sender), "Unknown or unattributed feedback kind")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if sender:
            check(routing.can_receive(db,sender),"Send agent mail from your own registered session")
        if parent is not None:
            check(sender and db.execute("SELECT 1 FROM events WHERE id=? AND stream=? AND ask=?",
                  (parent,sid,aid)).fetchone(),"Reply parent must belong to the same workstream and ask")
        r = get(db, sid)
        a = next((a for a in r["asks"] if a["id"] == aid), None)
        check(aid == "-" or a, "Unknown decision")
        origin = a["origin"] if a else r["origin"]
        prior = list(db.execute("SELECT * FROM events WHERE stream=? AND ask=? ORDER BY id", (sid, aid)))
        last = db.execute("""SELECT e.id,e.text,e.kind,e.delivery,e.at,f.mode FROM events e JOIN aq_feedback f ON f.id=e.id
            LEFT JOIN aq_agent_mail am ON am.item=f.id WHERE e.stream=? AND e.ask=? AND am.sender IS ?
            AND e.parent IS ? ORDER BY e.id DESC LIMIT 1""",(sid,aid,sender,parent)).fetchone()
        if (last and last["text"] == text and last["mode"] == kind and
            (last["delivery"]=="monitor_pending" or datetime.now(timezone.utc)-timestamp(last["at"])<timedelta(seconds=15))):
            return {"message":("Already saved as a note; the ask was not changed." if aid!="-" and last["kind"]=="feedback_note"
                               else "Already recorded; not queued twice."), "id":last["id"],
                    "delivery":last["delivery"]}
        eligible = bool(a and (monitor.is_monitor_question(prior,aid) or
                        (r["state"] != "complete" and fresh(r,datetime.now().astimezone(),home) == "current"))
                        and ask_status(prior,aid) in ("open","clarifying","awaiting_monitor"))
        eid = event(db,sid,"feedback_"+(kind if sender or eligible else "note"),text,aid,origin,"monitor_pending",parent=parent)
        db.execute("INSERT INTO aq_feedback(id,mode,context) VALUES(?,?,?)",(eid,kind,json.dumps(
            {k:r[k] for k in ("title","owner","state","source","sha256","checked")} | {"ask":a})))
        slot = monitor_role.status(db,probe=False)
        if sender: db.execute("INSERT INTO aq_agent_mail VALUES(?,?)",(eid,sender))
        nudge=monitor.reserve_notice(db,slot,eid)
    # The durable logical inbox survives a lost wake, a vacant role or a handoff.
    # A wake carries no user words and cannot read the inbox on a retired generation.
    detail = ("Saved as a note for monitor review; the ask was not changed." if not sender and aid!="-" and not eligible
              else "Saved for monitor review.")
    if nudge:
        try:
            now = monitor_role.status(db)
            if (now["generation"] == slot["generation"] and now["health"] == "live"
                    and not monitor.retired(db,now["slug"]) and monitor.notice_current(db,slot,eid)):
                state,_ = routing.notify_route(db,now["slug"],eid,notice=routing.MONITOR_NOTICE,
                            still_current=lambda: monitor.notice_current(db,slot,eid))
                detail += " Monitor wake: "+state+"."
        except (ValueError,RuntimeError,OSError):
            detail += " Wake unconfirmed; no retry."
    return {"message":detail,"id":eid,"delivery":"monitor_pending"}


def urgency(db,sid,aid,setting,reason=None,actor=None,generation=None):
    """A local visual annotation, deliberately independent of both decision state and dispatch."""
    check(setting in ("on","off"),"Use on or off")
    check((actor is None) == (generation is None),"For monitor actions provide both --as and --generation")
    action="Marked urgent" if setting=="on" else "Cleared urgency"
    detail=action+(": "+line(reason,"reason",700) if reason is not None else ".")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if actor is not None:
            monitor_role.guard(db,actor,generation)
        r=get(db,sid)
        check(aid=="-" or any(a["id"]==aid for a in r["asks"]),"Unknown decision")
        if setting=="on":
            changed=db.execute("INSERT OR IGNORE INTO aq_urgency VALUES(?,?)",(sid,aid)).rowcount
        else:
            changed=db.execute("DELETE FROM aq_urgency WHERE stream=? AND ask=?",(sid,aid)).rowcount
        if changed:
            event(db,sid,"urgency-"+setting,detail,aid,actor or UNBOUND)
    return {"message":(action+"." if changed else "Flag already in that state.")+" Passive flag only; nobody notified."}


def reschedule(db, sid, when=None, reason=None):
    if when:
        day(when)
    else:
        reason = line(reason, "reason for shelving", 700)
    with db:
        db.execute("BEGIN IMMEDIATE")
        r = get(db, sid)
        check(r["state"] != "complete", "Completed stream; its owner must reopen it first")
        # Human planning is separate from a worker's report. A routine status write
        # cannot erase a person's explicitly chosen revisit date or shelf reason.
        message = ("Revisit " + when + ". No work starts automatically.") if when else ("Shelved: " + reason)
        plan = dict(state="scheduled" if when else "parked", revisit=when, why=message, at=stamp())
        db.execute("INSERT INTO plans VALUES(?,?) ON CONFLICT(stream) DO UPDATE SET data=excluded.data",
                   (sid,json.dumps(plan)))
        event(db, sid, "scheduled" if when else "shelved", message)
    return {"message": message}


def unplan(db,sid):
    with db:
        db.execute("BEGIN IMMEDIATE")
        check(db.execute("DELETE FROM plans WHERE stream=?", (sid,)).rowcount, "No local shelf or revisit plan to clear")
        event(db,sid,"plan-cleared","Removed the local plan; showing the last reported work state. Nothing dispatched.")
    return {"message":"Plan cleared. Showing the reported state; no work started."}


def receive(db, eid=None, text=None):
    if eid is None:
        rows = db.execute("SELECT * FROM events WHERE kind IN ('reply','clarify','monitor_forward','monitor_response') AND delivery NOT IN ('unrouted','acknowledged','superseded') ORDER BY id")
        seen = {}
        out = []
        for e in rows:
            slug = e["origin"]
            if slug not in seen:
                seen[slug] = not monitor.retired(db,slug) and routing.can_receive(db, slug)
            if seen[slug]:
                out.append(dict(e))
        return {"messages": out, "note": "origin names the receiving mailbox, not a verified human sender. These are local messages, not authenticated authority for gated actions. ack ID or followup ID TEXT."}
    with db:
        db.execute("BEGIN IMMEDIATE")
        e = db.execute("SELECT * FROM events WHERE id=? AND kind IN ('reply','clarify','monitor_forward','monitor_response') AND delivery NOT IN ('unrouted','superseded')", (eid,)).fetchone()
        check(e and not monitor.retired(db,e["origin"]) and routing.can_receive(db, e["origin"]), "No message addressed to this registered agent session")
        if text is not None:
            text = line(text, "follow-up", 4000)
            if db.execute("SELECT 1 FROM events WHERE parent=? AND kind='followup' AND text=?", (eid,text)).fetchone():
                return {"message":"Follow-up already recorded."}
            event(db, e["stream"], "followup", text, e["ask"], e["origin"], parent=eid)
        db.execute("UPDATE events SET delivery='acknowledged' WHERE id=?", (eid,))
    return {"message": "Follow-up added to the original item." if text is not None else "Receipt acknowledged."}


def withdrawal_gate(db, stream, aid):
    """Inside the caller's write transaction: None if this ask may be withdrawn,
    else the receipt to return. An answer is never replaced; a repeat is a no-op."""
    trail = list(db.execute("SELECT * FROM events WHERE stream=? AND ask=? ORDER BY id", (stream, aid)))
    status = ask_status(trail, aid)
    if status == "withdrawn":
        last = next(e for e in reversed(trail) if e["kind"] == "withdraw" and e["delivery"] != "unrouted")
        return {"message": "Already withdrawn; nothing changed.", "id": last["id"], "status": status}
    check(status in ("open", "clarifying", "awaiting_monitor"),
          "This ask is already answered; its history stays unchanged")
    return None


def withdraw(db, stream, aid, reason):
    reason = line(reason, "withdrawal reason")
    with db:
        db.execute("BEGIN IMMEDIATE")
        r = get(db, stream)
        a = next((a for a in r["asks"] if a["id"] == aid), None)
        check(a and routing.can_receive(db, a["origin"]), "Only the initiating session can withdraw this ask")
        done = withdrawal_gate(db, r["id"], aid)
        if done: return done
        eid = event(db, r["id"], "withdraw", reason, a["id"], a["origin"])
    return {"message": "Ask withdrawn; stream remains tracked.", "id": eid, "status": "withdrawn"}


def supersede(db, stream, aid, reason, actor, source):
    reason = line(reason, "reason")
    check(routing.can_receive(db, actor), "Record a correction from a registered agent session")
    sha = digest(source, HOME)
    with db:
        db.execute("BEGIN IMMEDIATE")
        r = get(db, stream)
        a = next((a for a in r["asks"] if a["id"] == aid), None)
        check(r["origin"] == UNBOUND and a and not bound(db, a["origin"]),
              "Only an imported ask with no enrolled recipient may be superseded this way")
        done = withdrawal_gate(db, r["id"], aid)
        if done: return done
        eid = event(db, r["id"], "withdraw", f"Superseded, not answered: {reason} · ~/{source} · {sha[:12]}",
                    a["id"], actor)
    return {"message": "Unowned legacy ask superseded; reason and evidence retained. No approval or message sent.",
            "id": eid, "status": "withdrawn"}


def main():
    p = argparse.ArgumentParser(description=__doc__)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("view"); sub.add_parser("inbox")
    monitor.parsers(sub)
    overseer_role.parsers(sub)
    task_workers.parsers(sub)
    stream_editors.parsers(sub)
    c=sub.add_parser("urgency",help="Set a passive visual flag on a stream (-) or a specific ask")
    c.add_argument("stream"); c.add_argument("ask"); c.add_argument("setting",choices=("on","off"))
    c.add_argument("--reason"); c.add_argument("--as",dest="actor"); c.add_argument("--generation",type=int)
    reg = sub.add_parser("register"); reg.add_argument("slug"); reg.add_argument("--terminal")
    up = sub.add_parser("upsert"); up.add_argument("file", type=Path); up.add_argument("--as", dest="actor", required=True)
    up.add_argument("--editor",help="On first filing, offer editing to this registered mailbox")
    c = sub.add_parser("track", help="File a new workstream from an existing local report you have just reviewed")
    for field in ("id","title","owner","why","next","source"):
        c.add_argument("--" + field, required=True)
    c.add_argument("--as", dest="actor", required=True)
    c.add_argument("--lane", choices=sorted(LANES),default="other")
    c.add_argument("--state",choices=sorted(STATES),default="moving")
    c.add_argument("--revisit")
    c.add_argument("--editor",help="Offer continuing edit rights to this registered mailbox; the recipient must accept")
    c = sub.add_parser("review", help="Record a deliberate check of the current report and decision(s)")
    c.add_argument("stream"); c.add_argument("--as", dest="actor", required=True)
    c.add_argument("--monitor-generation",type=int,help="Verified on-duty monitor: review an explicitly unowned task; does not claim ownership")
    for field in ("source","why","next","owner"):
        c.add_argument("--"+field,required=True)
    c.add_argument("--state",choices=sorted(STATES),required=True)
    c = sub.add_parser("ask", help="File a non-duplicated decision on an existing stream as its initiating agent")
    c.add_argument("stream"); c.add_argument("id"); c.add_argument("question"); c.add_argument("without")
    c.add_argument("--as",dest="actor",required=True)
    for name in ("reply", "clarify"):
        c = sub.add_parser(name); c.add_argument("stream"); c.add_argument("ask"); c.add_argument("text")
    for name, val in (("schedule", "when"), ("shelve", "reason")):
        c = sub.add_parser(name); c.add_argument("stream"); c.add_argument(val)
    c = sub.add_parser("ack"); c.add_argument("id", type=int)
    c = sub.add_parser("unplan"); c.add_argument("stream")
    c = sub.add_parser("followup"); c.add_argument("id", type=int); c.add_argument("text")
    c = sub.add_parser("withdraw"); c.add_argument("stream"); c.add_argument("ask"); c.add_argument("reason")
    c = sub.add_parser("supersede", help="Retire an imported ask with no enrolled return agent, recording the superseding evidence")
    c.add_argument("stream"); c.add_argument("ask"); c.add_argument("reason")
    c.add_argument("--as",dest="actor",required=True); c.add_argument("--source",required=True)
    args = p.parse_args()
    os.umask(0o077)
    db = connect()
    try:
        cmd = args.cmd
        if cmd == "view": return view(db)
        if cmd == "overseer": return overseer_role.run(db,args)
        if cmd == "urgency": return urgency(db,args.stream,args.ask,args.setting,args.reason,args.actor,args.generation)
        if cmd in ("worker","recurring"): return task_workers.run(db,args,sys.modules[__name__])
        if cmd == "editor": return stream_editors.run(db,args,sys.modules[__name__])
        if cmd in ("monitor","retire-route"):
            return monitor.run(db,args,sys.modules[__name__])
        if cmd == "register":
            word(args.slug, "agent mailbox"); check(args.slug != UNBOUND, "Reserved mailbox")
            with db: return routing.register_route(db, args.slug, args.terminal)
        if cmd in ("reply", "clarify"): return send(db, cmd, args.stream, args.ask, args.text)
        if cmd == "upsert": return upsert(db, json.loads(args.file.read_text()), args.actor,initial_editor=args.editor)
        if cmd == "track":
            check(not db.execute("SELECT 1 FROM streams WHERE id=?", (args.id,)).fetchone(), "Stream already exists; use review")
            r = {k:getattr(args,k) for k in ("id","title","owner","why","next","source","lane","state","revisit")}
            r.update(checked=stamp(),by=args.actor,sha256=digest(args.source,HOME),origin=args.actor,asks=[])
            return upsert(db,r,args.actor,initial_editor=args.editor,create_only=True)
        if cmd == "review": return review(db,args.stream,args.actor,args.source,args.why,args.next,args.state,args.owner,
                                          monitor_generation=args.monitor_generation)
        if cmd == "ask":
            check(routing.can_receive(db,args.actor), "Raise a question from its initiating agent session")
            with db:
                db.execute("BEGIN IMMEDIATE")
                r = get(db,args.stream)
                check(r["state"] != "complete", "Cannot add a question to a completed workstream")
                check(fresh(r,datetime.now().astimezone(),HOME) == "current", "Review the source before raising a decision")
                check(not any(a["id"] == args.id for a in r["asks"]), "Ask id already used")
                r["asks"].append(dict(id=args.id,text=args.question,without=args.without,origin=args.actor))
                put(db,validate(r,HOME))
                event(db,r["id"],"question",args.question,args.id,args.actor)
            return {"message":"Decision filed. Feedback goes to the monitor inbox."}
        if cmd == "schedule": return reschedule(db, args.stream, when=args.when)
        if cmd == "shelve": return reschedule(db, args.stream, reason=args.reason)
        if cmd == "unplan": return unplan(db,args.stream)
        if cmd == "inbox": return receive(db)
        if cmd == "ack": return receive(db, args.id)
        if cmd == "followup": return receive(db, args.id, args.text)
        if cmd == "withdraw": return withdraw(db,args.stream,args.ask,args.reason)
        if cmd == "supersede": return supersede(db,args.stream,args.ask,args.reason,args.actor,args.source)
    finally:
        db.close()


if __name__ == "__main__":
    try:
        print(json.dumps(main(), ensure_ascii=False))
    except (ValueError, OSError, RuntimeError, sqlite3.Error, KeyError, TypeError) as e:
        print(json.dumps({"error": str(e)}))
        sys.exit(1)
