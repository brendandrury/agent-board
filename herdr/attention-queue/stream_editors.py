"""Session-bound continuing editors, independent of filing, asks and workers.

Offers do not send to a terminal or transfer authority. A successor must
accept from its own immutable registered mailbox. All changes are fenced in
an IMMEDIATE transaction. Neither a string alias nor a liveness probe is
reader/writer authentication. This module never changes the stream report.
"""
from contextlib import contextmanager
import json

import monitor_role
import routing


def _check(ok, msg):
    if not ok:
        raise ValueError(msg)


def init(db):
    """Schema only; shared connection setup owns the commit."""
    db.execute("""CREATE TABLE IF NOT EXISTS aq_stream_editors(
        stream TEXT PRIMARY KEY REFERENCES streams(id), editor TEXT NOT NULL,
        revision INTEGER NOT NULL CHECK(revision>=0))""")
    db.execute("""CREATE TABLE IF NOT EXISTS aq_editor_offers(
        id INTEGER PRIMARY KEY AUTOINCREMENT, stream TEXT NOT NULL REFERENCES streams(id),
        old_editor TEXT NOT NULL, successor TEXT NOT NULL, offered_by TEXT NOT NULL,
        monitor_generation INTEGER, reason TEXT NOT NULL, evidence TEXT NOT NULL,
        state TEXT NOT NULL CHECK(state IN ('open','accepted','declined','cancelled','superseded')),
        offered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, closed_at TEXT, closed_by TEXT)""")
    db.execute("CREATE UNIQUE INDEX IF NOT EXISTS aq_open_editor_offer ON aq_editor_offers(stream) WHERE state='open'")
    db.execute("""CREATE TABLE IF NOT EXISTS aq_editor_reassignments(
        stream TEXT NOT NULL REFERENCES streams(id), revision INTEGER NOT NULL, old_editor TEXT NOT NULL,
        successor TEXT NOT NULL, actor TEXT NOT NULL, reason TEXT NOT NULL, at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
        superseded_offer INTEGER REFERENCES aq_editor_offers(id), PRIMARY KEY(stream,revision))""")


@contextmanager
def _write(db):
    _check(not db.in_transaction, "Editor operation needs its own transaction")
    with db:
        db.execute("BEGIN IMMEDIATE")
        yield


def _read(db, r):
    # r is only a locator. Never authorize based on an incoming upsert's
    # proposed origin or a stale/UI-mutated row.
    row=db.execute("""SELECT e.editor,e.revision,s.data FROM streams s
                   LEFT JOIN aq_stream_editors e ON e.stream=s.id WHERE s.id=?""",(r["id"],)).fetchone()
    _check(row, "Unknown workstream")
    origin=json.loads(row[2])["origin"]
    return row[0] if row[0] is not None else origin, row[1] or 0, origin


def current(db, r):
    return _read(db,r)[0]


def _enrolled(db, slug):
    return bool(slug and slug!="unassigned" and routing.route_bound(db,slug)
                and not routing.route_retired(db,slug))


def is_editor(db, r, actor):
    """Use inside the report writer's own transaction to fence concurrent acceptance."""
    return bool(actor==current(db,r) and _enrolled(db,actor) and routing.can_receive(db,actor))


_COLS="id,old_editor,successor,offered_by,monitor_generation,state,offered_at,closed_at,closed_by,reason,evidence"
_KEYS=("id","from","to","by","monitorGeneration","state","offeredAt","closedAt","closedBy","reason","evidence")


def _describe(row):
    if row is None: return None
    s = dict(zip(_KEYS,row))
    s["kind"] = "handoff" if s["monitorGeneration"] is None else "recovery"
    return s


def _open(db,sid):
    return _describe(db.execute("SELECT "+_COLS+" FROM aq_editor_offers WHERE stream=? AND state='open'",(sid,)).fetchone())


def status(db,r):
    """Metadata only, no health checks. Reasons/evidence live in editor show."""
    actor,rev,origin=_read(db,r)
    o=_open(db,r["id"])
    if o:
        del o["reason"],o["evidence"]
    latest=_reassignments(db,r["id"],1)
    return dict(editor=actor,revision=rev,origin=origin,offer=o,lastReassignment=latest[0] if latest else None)


def _reassignments(db,sid,limit):
    return [dict(zip(("revision","from","to","by","reason","at","supersededOffer"),x)) for x in db.execute(
        """SELECT revision,old_editor,successor,actor,reason,at,superseded_offer FROM aq_editor_reassignments
           WHERE stream=? ORDER BY revision DESC LIMIT ?""",(sid,limit))]


def reassign(db,a,q):
    """Assignment is ordinary agent coordination. The caller owns the judgment;
    we record their verified identity and never modify reports or mail here."""
    ids=a.streams
    _check(len(ids)==len(set(ids)) and 0<len(ids)<=200,"Name 1 to 200 distinct streams explicitly")
    old=q.word(a.previous,"previous editor"); new=q.word(a.successor,"successor")
    _check(old!=new,"Already assigned to that editor")
    reason=q.line(a.reason,"reason",700)
    with _write(db):
        _check(_enrolled(db,a.actor) and routing.can_receive(db,a.actor),"Reassign from your own registered session")
        _check(_enrolled(db,new),"Name a registered, nonretired successor")
        result=[]
        for sid in ids:
            s=status(db,q.get(db,q.word(sid,"stream")))
            _check(s["editor"]==old, f"{sid} no longer has editor {old}; reread the rows")
            oid=s["offer"]["id"] if s["offer"] else None
            if not a.preview:
                if oid: _close(db,oid,"superseded",a.actor)
                _set(db,sid,new,s["revision"])
                db.execute("""INSERT INTO aq_editor_reassignments
                    (stream,revision,old_editor,successor,actor,reason,superseded_offer)
                    VALUES(?,?,?,?,?,?,?)""",(sid,s["revision"]+1,old,new,a.actor,reason,oid))
            result.append(dict(stream=sid,previous=old,successor=new,supersededOffer=oid))
        return dict(preview=a.preview,rows=result,message="Preview only" if a.preview else "Editorship reassigned; reports and mail unchanged")


def _successor(db, old, successor):
    _check(_enrolled(db,successor), "Successor must register its own nonretired mailbox first")
    _check(old!=successor,"Cannot hand off to the existing editor")
    a,b=routing._read(db,old),routing._read(db,successor)
    _check(a and b and a[0]!=b[0],"Handoff requires distinct registered agent processes")


def _unavailable(db,old):
    # Missing route, transient inspection failure, idleness/done, or a stale
    # check-in does not establish that a mailbox has been permanently lost.
    return bool(routing.route_bound(db,old) and
                (routing.route_retired(db,old) or routing.route_health(db,old)=="gone"))


def _set(db,sid,editor,rev):
    db.execute("""INSERT INTO aq_stream_editors(stream,editor,revision) VALUES(?,?,?)
               ON CONFLICT(stream) DO UPDATE SET editor=excluded.editor, revision=excluded.revision""",
               (sid,editor,rev+1))


def _close(db,offer_id,phase,actor):
    cur=db.execute("""UPDATE aq_editor_offers SET state=?,closed_by=?,closed_at=CURRENT_TIMESTAMP
                   WHERE id=? AND state='open'""",(phase,actor,offer_id))
    _check(cur.rowcount==1,"Offer closed; refresh before acting")


def offer(db,sid,actor,successor,revision,q,reason=None,*,generation=None,evidence=None,replace=None):
    """A verified editor offers directly. A verified monitor may only nominate
    recovery for a proven lost editor. Neither route transfers until accept.
    """
    with _write(db):
        return _offer_locked(db,sid,actor,successor,revision,q,reason,generation,evidence,replace)


def initial(db,r,actor,successor,q):
    """Create a normal (not preaccepted) offer inside the first filing's transaction."""
    _check(db.in_transaction,"Initial editor nomination belongs in the filing transaction")
    editor,rev,origin=_read(db,r)
    _check(actor==origin==editor and rev==0,"Only the verified original filer may nominate on initial filing")
    return _offer_locked(db,r["id"],actor,successor,0,q,None,None,None,None)


def _offer_locked(db,sid,actor,successor,revision,q,reason,generation,evidence,replace):
    q.word(successor,"successor mailbox")
    recovery=generation is not None
    reason=q.line(reason,"reason",700) if reason is not None else ""
    evidence=q.line(evidence,"evidence reference",700) if evidence is not None else ""
    if recovery: _check(reason and evidence,"Recovery needs a reason and a specific evidence reference")
    else: _check(not evidence and replace is None,"Only monitor recovery can supersede an outstanding offer")
    r=q.get(db,sid)
    old,rev,_=_read(db,r)
    _check(type(revision) is int and rev==revision,"Editor revision changed; refresh before acting")
    if recovery:
        monitor_role.guard(db,actor,generation)
        _check(_unavailable(db,old),"Prior editor not proven gone or explicitly retired")
        _successor(db,actor,successor)  # monitoring is not an editor self-appointment
    else:
        _check(is_editor(db,r,actor),"Only the verified current editor can offer a handoff")
    _successor(db,old,successor)
    previous=_open(db,sid)
    if previous is not None:
        _check(recovery and type(replace) is int and replace==previous["id"],
               "Pending offer exists; resolve it or explicitly fence the exact lost-editor recovery")
        _close(db,previous["id"],"superseded",actor)
    else:
        _check(replace is None,"Specified offer is no longer pending")
    db.execute("""INSERT INTO aq_editor_offers(stream,old_editor,successor,offered_by,
               monitor_generation,reason,evidence,state) VALUES(?,?,?,?,?,?,?,'open')""",
               (sid,old,successor,actor,generation,reason,evidence))
    _set(db,sid,old,rev)
    return status(db,r)


def resolve(db,sid,actor,offer_id,action,q):
    _check(action in ("accept","decline","cancel"),"Invalid offer action")
    with _write(db):
        r=q.get(db,sid)
        old,rev,_=_read(db,r); pending=_open(db,sid)
        _check(pending and type(offer_id) is int and pending["id"]==offer_id and pending["from"]==old,
               "No matching open offer for this stream and editor")
        if action=="cancel":
            if pending["kind"]=="recovery":
                _check(actor==pending["by"],"Only the offering on-duty monitor may cancel this recovery")
                monitor_role.guard(db,actor,pending["monitorGeneration"])
            else:
                _check(is_editor(db,r,actor),"Only the verified current editor can cancel this offer")
        else:
            _check(actor==pending["to"] and _enrolled(db,actor) and routing.can_receive(db,actor),
                   "Only the intended successor's verified session can accept or decline")
            if action=="accept" and pending["kind"]=="recovery":
                role=monitor_role.status(db,probe=False)
                _check(role["generation"]==pending["monitorGeneration"] and role["slug"]==pending["by"],
                       "Recovery monitor changed; ask its successor to renominate")
                _check(_unavailable(db,old),"Previous editor no longer proven unavailable")
        _close(db,offer_id,{"accept":"accepted","decline":"declined","cancel":"cancelled"}[action],actor)
        _set(db,sid,actor if action=="accept" else old,rev)
        return status(db,r)


def retire_ask(db,a,q,home):
    """Append a withdrawal attributed to the current editor, not the original filer."""
    reason=q.line(a.reason,"why this question is moot",1200)
    with _write(db):
        r=q.get(db,a.stream)
        _check(is_editor(db,r,a.actor),"Only this stream's verified current editor can retire its ask")
        _check(any(x["id"]==a.ask for x in r["asks"]),"Unknown ask on this workstream")
        trail=list(db.execute("SELECT * FROM events WHERE stream=? AND ask=? ORDER BY id",(a.stream,a.ask)))
        status=q.ask_status(trail,a.ask)
        if status=="withdrawn":
            last=next(e for e in reversed(trail) if e["kind"]=="withdraw" and e["delivery"]!="unrouted")
            return dict(message="Already withdrawn; nothing changed.",id=last["id"],status=status)
        _check(status in ("open","clarifying","awaiting_monitor"),"This ask is already answered; its history stays unchanged")
        sha=q.digest(a.source,home)
        eid=q.event(db,a.stream,"withdraw",f"Retired as moot, not answered: {reason} · ~/{a.source} · SHA-256 {sha}",
                    a.ask,a.actor)
        return dict(message="Ask withdrawn as moot; stream, mail and approvals unchanged.",id=eid,status="withdrawn")


def parsers(sub):
    ops=sub.add_parser("editor").add_subparsers(dest="editor_op",required=True)
    p=ops.add_parser("retire-ask",help="Withdraw one moot question, leaving the original ask and mail in history")
    p.add_argument("stream");p.add_argument("ask");p.add_argument("reason")
    p.add_argument("--as",dest="actor",required=True);p.add_argument("--source",required=True)
    p=ops.add_parser("reassign",help="Move editorial responsibility (not mail) between registered agents")
    p.add_argument("streams",nargs="+"); p.add_argument("--from",dest="previous",required=True)
    p.add_argument("--to",dest="successor",required=True); p.add_argument("--as",dest="actor",required=True)
    p.add_argument("--reason",required=True); p.add_argument("--preview",action="store_true")
    for op in ("show","offer","recover","accept","decline","cancel"):
        p=ops.add_parser(op);p.add_argument("stream")
        if op!="show": p.add_argument("--as",dest="actor",required=True)
        if op in ("offer","recover"):
            p.add_argument("successor");p.add_argument("--revision",type=int,required=True)
            p.add_argument("--reason",required=op=="recover")
        if op=="recover":
            p.add_argument("--generation",type=int,required=True);p.add_argument("--evidence",required=True)
            p.add_argument("--replace-offer",dest="replace",type=int)
        if op in ("accept","decline","cancel"): p.add_argument("--offer",type=int,required=True)


def run(db,args,q,home=None):
    op=args.editor_op
    if op=="retire-ask": return retire_ask(db,args,q,home or q.HOME)
    if op=="reassign": return reassign(db,args,q)
    sid=args.stream
    if op=="show":
        s=status(db,q.get(db,sid))
        s["history"]=[_describe(x) for x in db.execute("SELECT "+_COLS+" FROM aq_editor_offers "
                                                       "WHERE stream=? ORDER BY id DESC LIMIT 50",(sid,))]
        s["reassignments"]=_reassignments(db,sid,50)
        return s
    if op in ("offer","recover"):
        return offer(db,sid,args.actor,args.successor,args.revision,q,args.reason,
                     generation=getattr(args,"generation",None),evidence=getattr(args,"evidence",None),
                     replace=getattr(args,"replace",None))
    return resolve(db,sid,args.actor,args.offer,op,q)
