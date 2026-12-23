"""Explicit per-task worker reservations. A terminal receipt is not an assignment.

The original report/owner/mailbox are never rewritten. A claim is a separate
local record, not permission to perform external work. No polling, launch retry,
timeout takeover, automatic spending, or implicit termination of any process.
"""
from contextlib import contextmanager
from datetime import datetime
import json
import re
import uuid

import monitor_launch
import recurring_tasks as recurring
import routing


_ACTIVE = ("launching", "unknown", "started", "claimed")
_ACTIVE_SQL = "('launching','unknown','started','claimed')"
_UNASSIGNED = {"unassigned", "unowned", "none", "no owner"}


def _check(ok, msg):
    if not ok:
        raise ValueError(msg)


@contextmanager
def _write(db):
    _check(not db.in_transaction, "Worker operation needs its own transaction")
    with db:
        db.execute("BEGIN IMMEDIATE")
        yield


def init(db):
    # Revision > mere comparison of today's JSON: a shelf/unshelf or owner
    # change-and-revert between the UI click and CLI must also fence the click.
    db.execute("""CREATE TABLE IF NOT EXISTS aq_worker_versions(
        stream TEXT PRIMARY KEY, revision INTEGER NOT NULL, context_revision INTEGER NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS aq_worker_attempts(
        id INTEGER PRIMARY KEY AUTOINCREMENT, stream TEXT NOT NULL, tier TEXT NOT NULL,
        candidate TEXT UNIQUE NOT NULL, context_revision INTEGER NOT NULL, state TEXT NOT NULL,
        terminal TEXT, created_ms INTEGER)""")
    # Additive migration: historic/pending owner attempts keep their semantics.
    columns = {r[1] for r in db.execute("PRAGMA table_info(aq_worker_attempts)")}
    for key, typ in (("kind","TEXT NOT NULL DEFAULT 'owner'"),("brief_revision","INTEGER"),("pickup_actor","TEXT")):
        if key not in columns:
            db.execute(f"ALTER TABLE aq_worker_attempts ADD COLUMN {key} {typ}")
    recurring.init(db)
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS aq_one_worker ON aq_worker_attempts(stream) "
               "WHERE state IN " + _ACTIVE_SQL)
    db.execute("""CREATE TABLE IF NOT EXISTS aq_worker_history(
        seq INTEGER PRIMARY KEY, reservation INTEGER NOT NULL REFERENCES aq_worker_attempts(id),
        action TEXT NOT NULL, at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        terminal TEXT, created_ms INTEGER)""")
    for table, key, context in (("streams","id",1), ("plans","stream",1), ("aq_worker_attempts","stream",0)):
        for op in ("INSERT","UPDATE","DELETE"):
            ref = "OLD" if op == "DELETE" else "NEW"
            changed = " WHEN OLD.data IS NOT NEW.data" if context and op == "UPDATE" else ""
            db.execute(f"""CREATE TRIGGER IF NOT EXISTS aq_worker_revision_{table}_{op}
                AFTER {op} ON {table}{changed} BEGIN
                INSERT INTO aq_worker_versions(stream,revision,context_revision)
                VALUES({ref}.{key},1,{context}) ON CONFLICT(stream) DO UPDATE SET
                revision=revision+1,context_revision=context_revision+{context};
                END""")


def _active(db, sid):
    return db.execute("SELECT * FROM aq_worker_attempts WHERE stream=? AND state IN "+_ACTIVE_SQL,
                      (sid,)).fetchone()


def _versions(db, sid):
    row = db.execute("SELECT revision,context_revision FROM aq_worker_versions WHERE stream=?",(sid,)).fetchone()
    return tuple(row) if row else (0,0)


def _plain_owner(r):
    return isinstance(r["owner"], str) and r["owner"].strip().casefold() in _UNASSIGNED


def _candidate():
    return "worker-" + uuid.uuid4().hex[:16]


def _holder(j):
    return j["pickup_actor"] or j["candidate"]


def _workable(db, r, holder=None):
    return ((_plain_owner(r) or (holder is not None and r["owner"]==holder))
            and r["state"] in ("moving","blocked") and
            not db.execute("SELECT 1 FROM plans WHERE stream=?", (r["id"],)).fetchone())


def _reviewable(db,r):
    return (not _plain_owner(r) and r["state"] in ("moving","blocked") and
            not db.execute("SELECT 1 FROM plans WHERE stream=?", (r["id"],)).fetchone())


def _eligible(db, r, home, q):
    return _workable(db,r) and q.fresh(r, datetime.now().astimezone(), home) == "current"


def claimed_owner(db,r):
    """A recorded, in-scope worker is a routing lead, not proof it is still live."""
    j=_active(db,r["id"])
    return j["candidate"] if j and j["kind"]=="owner" and j["state"]=="claimed" and _workable(db,r,j["candidate"]) else None


def is_holder(db, sid, slug):
    """Session-bound authority to review its own active task; call in writer's
    transaction for a mutation. Stale evidence may be re-reviewed, but a
    subsequent reassignment, shelf or completed report fences that authority.
    """
    j = _active(db,sid)
    if not (j and j["kind"]=="owner" and j["state"]=="claimed" and j["candidate"]==slug):
        return False
    row = db.execute("SELECT data FROM streams WHERE id=?", (sid,)).fetchone()
    return bool(row and _workable(db,json.loads(row[0]),slug) and routing.can_receive(db,slug))


def worker(db, r, home, q):
    """Projection only. 'claimed' is a durable slot, not proof of liveness."""
    sid = r["id"]
    raw = q.get(db,sid)  # don't infer unassigned from a missing origin or a UI overlay
    rev, context = _versions(db,sid)
    active = _active(db,sid)
    plain = _plain_owner(raw)
    phase = active["state"] if active else ("unassigned" if plain else "assigned")
    standing=recurring.slot(db,sid,home,q)
    kind=active["kind"] if active else ("reviewer" if not plain and standing else "owner")
    available=not active and (bool(standing and standing["valid"] and _reviewable(db,raw))
                         if kind=="reviewer" else _eligible(db,raw,home,q))
    return dict(unassigned=plain and phase != "claimed", state=phase,kind=kind,recurring=standing,
                available=available, revision=rev,
                reservation=active["id"] if active else None, terminal=active["terminal"] if active else None,
                tier=active["tier"] if active else None,
                holder=_holder(active) if phase=="claimed" else None,
                launchName=monitor_launch.worker_name(active["id"],active["candidate"])
                           if active and not active["pickup_actor"] else None,
                contextChanged=bool(active and (active["context_revision"] != context or
                    (kind=="reviewer" and (not standing or not standing["valid"]
                         or standing["revision"]!=active["brief_revision"])))))


def _log(db, rid, action, terminal=None, created_ms=None):
    db.execute("INSERT INTO aq_worker_history(reservation,action,terminal,created_ms) VALUES(?,?,?,?)",
               (rid,action,terminal,created_ms))


def selected_tier(tier,config_revision):
    entry=next((t for t in monitor_launch.list_tiers() if t["id"]==tier),None)
    _check(entry is not None,"Unknown tier; refresh before launching")
    _check(entry["available"],entry.get("reason") or "Tier unavailable; no launch attempted")
    _check(isinstance(config_revision,str) and re.fullmatch(r"[0-9a-f]{64}",config_revision)
           and entry.get("configRevision")==config_revision,
           "Launch configuration changed or selection is unpinned; refresh and choose the tier again")


def _reserve(db, sid, tier, rev, home, q, config_revision):
    q.word(tier,"tier")
    selected_tier(tier,config_revision)
    with _write(db):
        r = q.get(db,sid)
        version,context = _versions(db,sid)
        _check(type(rev) is int and version==rev, "Task changed; refresh before spawning")
        _check(not _active(db,sid), "Task already has a worker or launch reservation")
        view=worker(db,r,home,q)
        _check(view["available"], "Needs a fresh unassigned task or a valid owned standing review, moving or blocked without a plan")
        candidate = _candidate()
        _check(not routing.route_bound(db,candidate), "Candidate mailbox collision; no launch attempted")
        rid = db.execute("""INSERT INTO aq_worker_attempts(stream,tier,candidate,context_revision,state,kind,brief_revision)
                         VALUES(?,?,?,?,'launching',?,?)""",(sid,tier,candidate,context,view["kind"],
                         view["recurring"]["revision"] if view["kind"]=="reviewer" else None)).lastrowid
        _log(db,rid,"reserved")
        return rid,candidate


def spawn(db, sid, tier, revision, home, q, config_revision):
    rid,candidate = _reserve(db,sid,tier,revision,home,q,config_revision)
    # Durable reservation precedes the ONLY external call. A crash/timeout
    # cannot implicitly free it and allow a second child to be purchased.
    try:
        result = monitor_launch.launch_worker(tier,rid,sid,candidate,config_revision)
    except Exception:
        result = {}
    result = result if isinstance(result,dict) else {}
    term,created = result.get("terminal"), result.get("created_ms")
    state = "unknown"
    if (result.get("status")=="launched" and isinstance(term,str) and routing._TERM.fullmatch(term)
            and type(created) is int and 0 < created < 2**63):
        state = "started"
    elif result.get("status")=="failed":
        state = "failed"  # adapter contract: definite prelaunch failure only
    if state != "started":
        term,created = None,None
    with _write(db):
        # An operator could have cancelled after reconciliation while the
        # adapter was returning. Keep its receipt, but never revive that slot.
        cur = db.execute("""UPDATE aq_worker_attempts SET state=?,terminal=?,created_ms=?
                         WHERE id=? AND state='launching'""",(state,term,created,rid))
        _log(db,rid,state if cur.rowcount else "late-"+state,term,created)
        effective = state if cur.rowcount else "cancelled"
    return dict(reservation=rid,state=effective,terminal=term,
                message={"started":"Terminal started; worker has not claimed this task.",
                         "unknown":"Outcome unknown; reconcile the terminal before cancelling. Do not retry.",
                         "failed":"Launch did not start. Refresh and reselect the tier; check its configuration.",
                         "cancelled":"Late launch result recorded; the cancelled reservation stays closed."}[effective])


def _same_attempt(db, sid, rid, states):
    job = _active(db,sid)
    _check(job and type(rid) is int and job["id"]==rid and job["state"] in states,
           "Reservation or assignment changed; refresh and reconcile before acting")
    return job


def end(db, sid, rid, op, actor=None, confirm=False):
    with _write(db):
        j = _same_attempt(db,sid,rid,("claimed",) if op in ("leave","release") else _ACTIVE[:-1])
        if op=="leave":
            _check(actor==_holder(j) and routing.can_receive(db,actor),
                   "Only this verified worker session can leave its assignment")
        else:
            _check(op in ("cancel","release") and confirm is True, "Explicit operator confirmation required")
        state = {"leave":"left","release":"released","cancel":"cancelled"}[op]
        db.execute("UPDATE aq_worker_attempts SET state=? WHERE id=?",(state,rid))
        _log(db,rid,state)
    return dict(reservation=rid,state=state,message="Slot closed. No process was killed or launched.")


def claim(db, candidate, rid, terminal, eligible, home, q):
    _check(eligible is True,"Verify the actual session and its eligibility for this content first")
    with _write(db):
        j = db.execute("SELECT * FROM aq_worker_attempts WHERE id=? AND candidate=?",(rid,candidate)).fetchone()
        _check(j and j["state"]=="started" and j["terminal"]==terminal,
               "No confirmed launch receipt for this candidate and terminal")
        routing.register_route(db,candidate,terminal)
        who = routing._read(db,candidate)
        _check(who and who[1]=="pty" and (who[0].terminal,who[0].created_ms)==(terminal,j["created_ms"]),
               "This candidate must prove the launched terminal creation and its own foreground-agent ancestry")
        # All previous writes (including mailbox binding) roll back on refusal.
        r = q.get(db,j["stream"])
        if j["kind"]=="reviewer":
            recurring.verified(db,r,j,home,q)
        else:
            _check(_versions(db,j["stream"])[1]==j["context_revision"] and _eligible(db,r,home,q),
                   "Task context changed or is no longer eligible; reconcile before assigning")
        db.execute("UPDATE aq_worker_attempts SET state='claimed' WHERE id=?",(rid,))
        _log(db,rid,"claimed",terminal,j["created_ms"])
        return dict(stream=j["stream"],kind=j["kind"],holder=candidate,reservation=rid,state="claimed",
                    message="Assignment verified. Open the scoped worker brief for this task.")


def brief(db, sid, actor, home, q):
    with _write(db):
        j = _active(db,sid)
        _check(j and j["state"]=="claimed" and _holder(j)==actor and routing.can_receive(db,actor),
               "Only this task's verified worker can read its brief")
        r = q.get(db,sid)
        if j["kind"]=="reviewer":
            return recurring.brief(db,r,j,home,q)
        _check(_workable(db,r,actor) and q.fresh(r,datetime.now().astimezone(),home)=="current",
               "Report stale, assigned elsewhere, complete, or planned; stop and reconcile")
        return dict(task={k:r[k] for k in ("id","title","owner","state","why","next","source","sha256","checked")},
                    reservation=j["id"],holder=actor,
                    message="Current scoped report only. The claim does not grant additional permissions.")


def parsers(sub):
    recurring.parsers(sub)
    ops = sub.add_parser("worker").add_subparsers(dest="worker_op",required=True)
    p = ops.add_parser("spawn"); p.add_argument("stream"); p.add_argument("tier"); p.add_argument("--revision",type=int,required=True)
    p.add_argument("--config-revision",required=True,help="configRevision of the tier you selected")
    p = ops.add_parser("claim"); p.add_argument("candidate"); p.add_argument("--reservation",type=int,required=True)
    p.add_argument("--terminal",required=True); p.add_argument("--eligible",action="store_true",required=True)
    for op in ("cancel","leave","release","brief","history","finish"):
        p = ops.add_parser(op); p.add_argument("stream")
        if op in ("leave","brief","finish"): p.add_argument("--as",dest="actor",required=True)
        if op in ("cancel","leave","release","finish"): p.add_argument("--reservation",type=int,required=True)
        if op in ("cancel","release"): p.add_argument("--confirm",action="store_true",required=True)
        if op=="finish": p.add_argument("--note",required=True)


def run(db,args,q,home=None):
    home = home if home is not None else q.HOME
    if hasattr(args,"recurring_op"): return recurring.run(db,args,home,q)
    op = args.worker_op
    if op=="finish": return recurring.finish(db,args,home,q)
    if op=="spawn": return spawn(db,args.stream,args.tier,args.revision,home,q,args.config_revision)
    if op=="claim": return claim(db,args.candidate,args.reservation,args.terminal,args.eligible,home,q)
    if op=="brief": return brief(db,args.stream,args.actor,home,q)
    if op=="history":
        rows = db.execute("""SELECT a.id AS reservation,a.candidate,a.tier,a.kind,a.pickup_actor,h.action,h.at,h.terminal
                          FROM aq_worker_history h JOIN aq_worker_attempts a ON h.reservation=a.id
                          WHERE a.stream=? ORDER BY h.seq""",(args.stream,))
        attempts=[]
        for row in rows:
            x=dict(row)
            candidate=x.pop("candidate")
            x["launchName"]=None if x.pop("pickup_actor") else monitor_launch.worker_name(x["reservation"],candidate)
            attempts.append(x)
        return dict(attempts=attempts)
    return end(db,args.stream,args.reservation,op,getattr(args,"actor",None),getattr(args,"confirm",False))
