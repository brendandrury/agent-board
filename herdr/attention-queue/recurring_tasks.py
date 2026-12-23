"""Standing assignments, separate from mutable status reports and their TTL.

Never schedules a job. A due date is a reminder; a person can explicitly
request an earlier review. All mutations share the worker's SQLite writer
transaction. Receipt metadata is public; only an editor can read the notes.
"""
from datetime import date, timedelta


def _check(ok, reason):
    if not ok:
        raise ValueError(reason)


def init(db):
    db.execute("""CREATE TABLE IF NOT EXISTS aq_recurring (
        stream TEXT PRIMARY KEY, revision INTEGER NOT NULL, enabled INTEGER NOT NULL,
        source TEXT NOT NULL, digest TEXT NOT NULL, verified_at TEXT NOT NULL,
        days INTEGER NOT NULL, next_due TEXT NOT NULL)""")
    db.execute("""CREATE TABLE IF NOT EXISTS aq_review_results (
        reservation INTEGER PRIMARY KEY REFERENCES aq_worker_attempts(id),
        stream TEXT NOT NULL, revision INTEGER NOT NULL, source TEXT NOT NULL,
        digest TEXT NOT NULL, at TEXT NOT NULL, reviewer TEXT NOT NULL,
        note TEXT NOT NULL, next_due TEXT NOT NULL)""")
    for op in ("INSERT","UPDATE","DELETE"):
        ref = "OLD" if op=="DELETE" else "NEW"
        db.execute(f"""CREATE TRIGGER IF NOT EXISTS aq_recurring_fence_{op}
            AFTER {op} ON aq_recurring BEGIN
            INSERT INTO aq_worker_versions(stream,revision,context_revision) VALUES({ref}.stream,1,0)
            ON CONFLICT(stream) DO UPDATE SET revision=revision+1; END""")


def _cfg(db, sid):
    return db.execute("SELECT * FROM aq_recurring WHERE stream=?", (sid,)).fetchone()


def _editor(db,r,actor):
    # Shared per-stream authority: never infer editing rights from an owner
    # string, a monitor, a review assignment or a matching mailbox name alone.
    import stream_editors
    _check(stream_editors.is_editor(db,r,actor), "Only a verified editor of this stream can do that")


def slot(db,sid,home,q):
    c = _cfg(db,sid)
    if not c or not c["enabled"]:
        return None
    try:
        path = q.sourcepath(c["source"],home)
        if not path.is_file():
            reason = "Standing brief is missing or unreadable."
        elif q.digest(c["source"],home)!=c["digest"]:
            reason = "Standing brief changed; an editor must review and pin it again."
        else:
            reason = ""
    except (OSError,ValueError,RuntimeError):
        reason = "Cannot verify the standing brief."
    last=db.execute("SELECT reservation,at FROM aq_review_results WHERE stream=? AND revision=? "
                    "ORDER BY reservation DESC LIMIT 1",(sid,c["revision"])).fetchone()
    return dict(revision=c["revision"],source=c["source"],days=c["days"],
                nextDue=c["next_due"],due=c["next_due"]<=date.today().isoformat(),
                lastReservation=last[0] if last else None,lastCompletedAt=last[1] if last else None,
                verifiedAt=c["verified_at"],valid=not reason,reason=reason)


def configure(db,a,home,q):
    import task_workers as workers
    sid=a.stream
    with workers._write(db):
        r=q.get(db,sid)
        _editor(db,r,a.actor)
        saved=_cfg(db,sid)
        rev=workers._versions(db,sid)[0]
        _check((a.revision is None and saved is None and a.recurring_op=="set")
               or (type(a.revision) is int and a.revision==rev),
               "Worker revision required or changed; refresh before editing the standing brief")
        _check(not workers._active(db,sid), "Cannot change the standing brief during a worker attempt")
        if a.recurring_op=="clear":
            _check(saved and saved["enabled"],"No standing brief to clear")
            db.execute("UPDATE aq_recurring SET enabled=0,revision=revision+1 WHERE stream=?",(sid,))
        else:
            _check(workers._reviewable(db,r),"Standing review needs an owned moving or blocked stream without a plan")
            _check(type(a.days) is int and 1<=a.days<=366,"Cadence must be 1 to 366 days")
            start=q.day(a.start) if a.start else date.today()
            p=q.sourcepath(a.source,home)
            _check(p.is_file(),"Standing brief must exist")
            # Explicitly separate standing instructions from the status report.
            status_path=q.sourcepath(r["source"],home)
            _check(p!=status_path and not (status_path.is_file() and p.samefile(status_path)),
                   "Point to the standing assignment, not the status report")
            digest=q.digest(a.source,home)
            db.execute("""INSERT INTO aq_recurring(stream,revision,enabled,source,digest,verified_at,days,next_due)
                       VALUES(?,1,1,?,?,?,?,?) ON CONFLICT(stream) DO UPDATE SET
                       revision=revision+1,enabled=1,source=excluded.source,digest=excluded.digest,
                       verified_at=excluded.verified_at,days=excluded.days,next_due=excluded.next_due""",
                       (sid,a.source,digest,q.stamp(),a.days,start.isoformat()))
        return dict(stream=sid,revision=workers._versions(db,sid)[0],recurring=slot(db,sid,home,q))


def verified(db,r,job,home,q):
    import task_workers as workers
    c=slot(db,r["id"],home,q)
    _check(job["kind"]=="reviewer" and c and c["valid"] and c["revision"]==job["brief_revision"]
           and workers._versions(db,r["id"])[1]==job["context_revision"] and workers._reviewable(db,r),
           "Review context or standing brief changed; stop and reconcile")
    return c


def brief(db,r,j,home,q):
    import task_workers as workers
    c=verified(db,r,j,home,q)
    # The sole content pointer is the reviewed standing file. No stale
    # title/why/next/report, inbox, events or unrelated stream metadata.
    return dict(kind="reviewer",stream=r["id"],reservation=j["id"],holder=workers._holder(j),
                assignment=dict(source=c["source"],sha256=_cfg(db,r["id"])["digest"],
                                reviewedAt=c["verifiedAt"],revision=c["revision"],
                                days=c["days"],nextDue=c["nextDue"]),
                message="Read only the reviewed standing assignment. This review grants no stream editing rights.")


def pickup(db,a,home,q):
    import task_workers as w
    import routing
    _check(a.eligible is True,"Confirm eligibility for this content first")
    with w._write(db):
        r=q.get(db,a.stream)
        rev,context=w._versions(db,a.stream)
        _check(rev==a.revision and not w._active(db,a.stream),"Review slot changed or is occupied")
        c=slot(db,a.stream,home,q)
        _check(c and c["valid"] and w._reviewable(db,r),"No eligible standing review")
        who=routing._read(db,a.actor)
        _check(who and routing.can_receive(db,a.actor),"Existing reviewer must prove its live registered session")
        # Keep an opaque per-attempt id even for repeat reviews by one mailbox.
        rid=db.execute("""INSERT INTO aq_worker_attempts(stream,tier,candidate,context_revision,state,
                       terminal,created_ms,kind,brief_revision,pickup_actor)
                       VALUES(?,?,?,?,'claimed',?,?,'reviewer',?,?)""",
                       (a.stream,"existing-session",w._candidate(),context,who[0].terminal,
                        who[0].created_ms,c["revision"],a.actor)).lastrowid
        w._log(db,rid,"picked-up",who[0].terminal,who[0].created_ms)
        return dict(kind="reviewer",stream=a.stream,reservation=rid,holder=a.actor,state="claimed")


def finish(db,a,home,q):
    import task_workers as w
    import routing
    with w._write(db):
        j=w._same_attempt(db,a.stream,a.reservation,("claimed",))
        _check(j["kind"]=="reviewer" and w._holder(j)==a.actor and routing.can_receive(db,a.actor),
               "Only the verified reviewer can finish this review")
        c=verified(db,q.get(db,a.stream),j,home,q)
        note=q.line(a.note,"completion note",2000)
        at=q.stamp()
        due=(date.today()+timedelta(days=c["days"])).isoformat()
        db.execute("""INSERT INTO aq_review_results(reservation,stream,revision,source,digest,at,
                   reviewer,note,next_due) VALUES(?,?,?,?,?,?,?,?,?)""",(j["id"],a.stream,c["revision"],
                   c["source"],_cfg(db,a.stream)["digest"],at,a.actor,note,due))
        db.execute("UPDATE aq_worker_attempts SET state='finished' WHERE id=?",(j["id"],))
        db.execute("UPDATE aq_recurring SET next_due=? WHERE stream=?",(due,a.stream))
        w._log(db,j["id"],"finished")
        return dict(state="finished",reservation=j["id"],at=at,nextDue=due,
                    message="Review result recorded locally. No successor was launched.")


def run(db,a,home,q):
    import task_workers as w
    if a.recurring_op in ("set","clear"):
        return configure(db,a,home,q)
    if a.recurring_op=="pickup":
        return pickup(db,a,home,q)
    with w._write(db):
        _editor(db,q.get(db,a.stream),a.actor)
        return dict(results=[dict(row) for row in db.execute(
            "SELECT * FROM aq_review_results WHERE stream=? ORDER BY reservation DESC LIMIT 100",(a.stream,))])


def parsers(sub):
    ops=sub.add_parser("recurring").add_subparsers(dest="recurring_op",required=True)
    for op in ("set","clear","pickup","results"):
        p=ops.add_parser(op)
        p.add_argument("stream"); p.add_argument("--as",dest="actor",required=True)
        if op!="results": p.add_argument("--revision",type=int,required=op in ("clear","pickup"))
        if op=="set":
            p.add_argument("--source",required=True); p.add_argument("--days",required=True,type=int)
            p.add_argument("--start")
        if op=="pickup": p.add_argument("--eligible",action="store_true",required=True)
