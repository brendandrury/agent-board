"""The overseer as a registered role, with a mailbox that follows the role.

A separate singleton beside the monitor role: its own generation, mail and
nudge state, sharing only routing.py's identity checks. The verified incumbent
nominates an already-registered successor and the successor accepts from its
own session; the generation change fences the old holder. Takeover without a
handover needs positive evidence that the holder is gone.

Mail is committed before any nudge and stays pending until the on-duty holder
acknowledges it by ID, across handovers. The holder's terminal only ever gets
the fixed OVERSEER_NOTICE, as a best-effort nudge: Herdr addresses a terminal,
not a role generation, so a late handover or a recycled address can still
receive one content-free notice. Nothing here changes Revive; a revived old
overseer fails the session check. Same single-OS-user trust boundary as
routing.py: this prevents misrouting, not a hostile local process.
"""

from contextlib import contextmanager
from datetime import datetime, timezone
import os
import re
import time

import routing


QUIET_MINUTES = 15
IN_FLIGHT_SECONDS = 30
PAGE = 50
MAX_TEXT = 4000
_ROLE = ("generation", "slug", "heartbeat", "since", "successor")
_MAIL = ("id", "at", "sender", "verified", "text", "generation", "holder", "outcome",
         "reason", "acked_generation", "acked_at")


def _require(ok, msg):
    if not ok:
        raise ValueError(msg)


def _slug(value):
    _require(isinstance(value, str) and value != "unassigned" and
             re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", value), "Invalid overseer mailbox")


def _iso(ts):
    return None if ts is None else datetime.fromtimestamp(ts, timezone.utc).isoformat()


def init(db):
    """Schema setup; the caller commits alongside the rest of the queue schema."""
    db.execute("""CREATE TABLE IF NOT EXISTS aq_overseer_role(id INTEGER PRIMARY KEY CHECK(id=1),
        generation INTEGER NOT NULL, slug TEXT, heartbeat REAL, since REAL, successor TEXT)""")
    db.execute("INSERT OR IGNORE INTO aq_overseer_role(id,generation) VALUES(1,0)")
    db.execute("""CREATE TABLE IF NOT EXISTS aq_overseer_mail(id INTEGER PRIMARY KEY AUTOINCREMENT,
        at REAL NOT NULL, sender TEXT NOT NULL, verified INTEGER NOT NULL, text TEXT NOT NULL,
        generation INTEGER NOT NULL, holder TEXT, outcome TEXT NOT NULL, reason TEXT NOT NULL,
        acked_generation INTEGER, acked_at REAL)""")
    db.execute("CREATE INDEX IF NOT EXISTS aq_overseer_pending ON aq_overseer_mail(acked_at,id)")
    db.execute("""CREATE TABLE IF NOT EXISTS aq_overseer_reads(generation INTEGER PRIMARY KEY,
        checked REAL, busy INTEGER NOT NULL DEFAULT 0, notice_item INTEGER, notice_at REAL)""")


@contextmanager
def _write(db):
    _require(not db.in_transaction, "Overseer operation needs its own transaction")
    with db:
        db.execute("BEGIN IMMEDIATE")
        yield


def _state(db):
    row = db.execute("SELECT " + ",".join(_ROLE) + " FROM aq_overseer_role WHERE id=1").fetchone()
    _require(row, "Overseer role not initialized")
    return dict(zip(_ROLE, row))


def _pending(db):
    return db.execute("SELECT COUNT(*) FROM aq_overseer_mail WHERE acked_at IS NULL").fetchone()[0]


def status(db, probe=True):
    """Metadata only: who holds the role, never mail content. No check-in."""
    s = _state(db)
    route = routing._read(db, s["slug"]) if s["slug"] else None
    health = "vacant" if not s["slug"] else routing.route_health(db, s["slug"]) if probe else "unknown"
    # macOS pgrep hides the caller's own ancestors, so a holder probing its own
    # terminal reads "unknown"; its own verified session check settles it.
    yours = bool(probe and s["slug"] and health == "unknown" and routing.can_receive(db, s["slug"]))
    return dict(holder=s["slug"], generation=s["generation"],
                terminal=route[0].terminal if route else None,
                health="live" if yours else health, you=yours or None,
                since=_iso(s["since"]), lastSeen=_iso(s["heartbeat"]),
                successor=s["successor"], pending=_pending(db),
                message="Nobody is on duty as overseer." if not s["slug"] else
                f"{s['slug']} is the overseer (generation {s['generation']}).")


def _who_now(s, db):
    if not s["slug"]:
        return "Nobody is on duty now."
    route = routing._read(db, s["slug"])
    where = f" in {route[0].terminal}" if route else ""
    return f"{s['slug']}{where} is on duty now (generation {s['generation']})."


def guard(db, slug, generation):
    """Same verified session and generation, inside the caller's transaction."""
    _require(db.in_transaction, "Overseer writes need a transaction")
    s = _state(db)
    _require(type(generation) is int and s["generation"] == generation and slug == s["slug"],
             "You are not the overseer for this generation. " + _who_now(s, db) +
             " Run aq overseer status.")
    _require(routing.can_receive(db, slug),
             "Only the verified on-duty overseer session may act; this session isn't it. " +
             _who_now(s, db))
    db.execute("UPDATE aq_overseer_role SET heartbeat=? WHERE id=1", (time.time(),))
    return s


def _advance(db, slug):
    now = time.time() if slug else None
    db.execute("""UPDATE aq_overseer_role SET generation=generation+1, slug=?, heartbeat=?,
        since=?, successor=NULL WHERE id=1""", (slug, now, now))


def _enroll(db, slug, terminal):
    _slug(slug)
    _require(not routing.route_retired(db, slug), "Mailbox retired; use a new, verified session")
    if routing.route_bound(db, slug):
        _require(routing.can_receive(db, slug), "This mailbox belongs to another agent session")
    else:
        routing.register_route(db, slug, terminal)


def _eligible(eligible):
    _require(eligible is True,
             "Confirm that your actual model route may read the whole overseer mailbox "
             "(retention and access for this workload), then pass --eligible")


def _on_duty(db, extra):
    pending = _pending(db)
    g = extra["generation"]
    return dict(extra, pending=pending,
                next=f"You are on duty as generation {g}. {pending} pending message(s). "
                f"Run aq overseer inbox --as {extra['holder']} --generation {g} now.")


def _fenced(s, generation):
    _require(type(generation) is int and s["generation"] == generation,
             "Overseer generation changed; read aq overseer status again")


def claim(db, slug, generation, terminal=None, eligible=False):
    """Take a vacant role. `generation` is the vacant generation from status."""
    _eligible(eligible)
    with _write(db):
        s = _state(db)
        _fenced(s, generation)
        _require(not s["slug"], "Role is occupied. " + _who_now(s, db) +
                 " Ask it to hand over, or use takeover if status shows it gone.")
        _enroll(db, slug, terminal)
        _advance(db, slug)
        return _on_duty(db, status(db, probe=False))


def nominate(db, incumbent, generation, successor):
    _slug(successor)
    with _write(db):
        guard(db, incumbent, generation)
        s = _state(db)
        _require(incumbent != successor, "Nominate a distinct successor")
        _require(not s["successor"], f"{s['successor']} is already nominated; withdraw first")
        new = routing._read(db, successor)
        _require(new, "The successor must first register its own mailbox: aq register SLUG --terminal TID")
        _require(not routing.route_retired(db, successor), "Cannot nominate a retired mailbox")
        _require(new[0] != routing._read(db, incumbent)[0], "Handover needs a distinct agent session")
        db.execute("UPDATE aq_overseer_role SET successor=? WHERE id=1", (successor,))
        out = status(db, probe=False)
    return dict(out, next=f"Tell {successor} to run: aq overseer accept {successor} "
                f"--generation {generation} --eligible. You stay on duty until it does.")


def withdraw(db, incumbent, generation):
    with _write(db):
        guard(db, incumbent, generation)
        _require(_state(db)["successor"], "No nomination to withdraw")
        db.execute("UPDATE aq_overseer_role SET successor=NULL WHERE id=1")
        return status(db, probe=False)


def accept(db, successor, generation, eligible=False):
    _eligible(eligible)
    with _write(db):
        s = _state(db)
        _fenced(s, generation)
        _require(s["successor"] and s["successor"] == successor, "Not the nominated successor")
        _require(routing.can_receive(db, successor),
                 "Accept from the nominee's own session (aq register it there first)")
        old = routing._read(db, s["slug"])[0] if s["slug"] else None
        _require(old != routing._read(db, successor)[0], "Handover needs a distinct agent session")
        _advance(db, successor)
        return dict(_on_duty(db, status(db, probe=False)), previous=s["slug"])


def takeover(db, slug, generation, terminal=None, eligible=False):
    """No handover possible: the holder's session is positively gone (not quiet)."""
    _eligible(eligible)
    with _write(db):
        s = _state(db)
        _fenced(s, generation)
        _require(s["slug"], "Role is vacant; use claim")
        _require(s["slug"] != slug, "You already hold this mailbox; nothing to take over")
        health = routing.route_health(db, s["slug"])
        _require(health == "gone",
                 f"{s['slug']} is not proven gone (health: {health}). Ask it to hand over; "
                 "if it is stuck, the person running the machine can close its terminal first.")
        old = routing._read(db, s["slug"])[0]
        _enroll(db, slug, terminal)
        _require(routing._read(db, slug)[0] != old, "Takeover needs a distinct agent session")
        _advance(db, slug)
        return dict(_on_duty(db, status(db, probe=False)), previous=s["slug"])


def stand_down(db, slug, generation):
    with _write(db):
        guard(db, slug, generation)
        _advance(db, None)
        out = status(db, probe=False)
    return dict(out, next="The role is vacant; new mail is saved for the next overseer. "
                "Revive is unchanged, if you use it: to stop this terminal resuming after a restart, "
                "use the Revive dialog or its auto-resume command for this terminal.")


# ── mail ─────────────────────────────────────────────────────────────────────

def _rows(db, where, args=()):
    rows = db.execute("SELECT " + ",".join(_MAIL) + " FROM aq_overseer_mail " + where, args).fetchall()
    out = []
    for row in rows:
        m = dict(zip(_MAIL, row))
        m.update(at=_iso(m["at"]), acked_at=_iso(m["acked_at"]), verified=bool(m["verified"]))
        out.append(m)
    return out


def _text(text):
    _require(isinstance(text, str) and text.strip(), "Message text is empty")
    _require(len(text) <= MAX_TEXT, f"Message is over {MAX_TEXT} characters; send a path to a report")
    _require(not any(ord(c) < 32 and c not in "\n\t" or ord(c) == 127 for c in text),
             "Message contains control characters")
    return text


def _reserve_notice(db, generation, mid):
    """Monitor-style coalescing on this role's own state. Quiet after a read
    that left mail pending, or after a recent attempt that reached Herdr
    (notified/uncertain) or is still in flight. A held attempt or one that
    crashed before trying doesn't count."""
    now, quiet = time.time(), 60 * QUIET_MINUTES
    row = db.execute("""SELECT r.checked, r.busy, r.notice_at, m.outcome FROM aq_overseer_reads r
        LEFT JOIN aq_overseer_mail m ON m.id=r.notice_item WHERE r.generation=?""", (generation,)).fetchone()
    if row:
        checked, busy, at, outcome = row
        if busy and checked is not None and now - checked < quiet:
            return False
        if at is not None and (outcome in ("notified", "uncertain") and now - at < quiet or
                               outcome == "queued" and now - at < IN_FLIGHT_SECONDS):
            return False
    db.execute("""INSERT INTO aq_overseer_reads(generation,notice_item,notice_at) VALUES(?,?,?)
        ON CONFLICT(generation) DO UPDATE SET notice_item=excluded.notice_item,
        notice_at=excluded.notice_at""", (generation, mid, now))
    return True


def send(db, text, sender=None):
    """Save to the role's mailbox, then nudge whoever is on duty with a fixed notice."""
    text = _text(text)
    if sender is not None:
        _require(routing.can_receive(db, sender),
                 f"Could not verify this session as {sender}; omit --as or register first")
        label, verified = sender, 1
    else:
        hint = os.environ.get("HC_TERMINAL_ID", "")
        label, verified = ("unverified " + hint if routing._TERM.fullmatch(hint or "-") else "unverified"), 0
    with _write(db):
        s = _state(db)
        holder, g = s["slug"], s["generation"]
        cur = db.execute("""INSERT INTO aq_overseer_mail(at,sender,verified,text,generation,holder,outcome,reason)
            VALUES(?,?,?,?,?,?,?,?)""", (time.time(), label, verified, text, g, holder,
                                         "queued" if holder else "saved",
                                         "Saved" if holder else "Nobody on duty"))
        mid = cur.lastrowid
        nudge = bool(holder) and _reserve_notice(db, g, mid)
    if not holder:
        return dict(id=mid, outcome="saved", holder=None, terminal=None,
                    message="Saved. Nobody is on duty as overseer; the next one will see it.")
    route = routing._read(db, holder)
    terminal = route[0].terminal if route else None
    if not nudge:
        outcome, reason = "quiet", (f"Saved for {holder}; no additional notice was sent (a recent "
                                    "one exists or is in flight, or pending mail was read recently).")
    else:
        def still_current():
            now = _state(db)
            return now["slug"] == holder and now["generation"] == g
        outcome, reason = routing.notify_route(db, holder, mid, routing.OVERSEER_NOTICE,
                                               still_current=still_current)
        if outcome == "held" and not still_current():
            reason = "The overseer changed before the nudge; saved for whoever is on duty now."
    with db:
        db.execute("UPDATE aq_overseer_mail SET outcome=?, reason=? WHERE id=? AND outcome='queued'",
                   (outcome, reason, mid))
    words = {"notified": f"Saved. Herdr accepted a best-effort notice for {holder}; that is not a read.",
             "quiet": reason,
             "held": f"Saved, not nudged: {reason}",
             "uncertain": f"Saved; the notice to {holder} may or may not have arrived. Don't resend."}
    return dict(id=mid, outcome=outcome, holder=holder, terminal=terminal, message=words[outcome])


def inbox(db, slug, generation, everything=False, after=None):
    """Pending mail, oldest first, until acknowledged. Repeat reads are safe."""
    with _write(db):
        guard(db, slug, generation)
        if everything:
            return dict(mail=_rows(db, "WHERE id>? ORDER BY id LIMIT ?", (after or 0, PAGE)))
        mail = _rows(db, "WHERE acked_at IS NULL AND id>? ORDER BY id LIMIT ?", (after or 0, PAGE))
        pending = _pending(db)
        db.execute("""INSERT INTO aq_overseer_reads(generation,checked,busy) VALUES(?,?,?)
            ON CONFLICT(generation) DO UPDATE SET checked=excluded.checked, busy=excluded.busy,
            notice_item=NULL, notice_at=NULL""", (generation, time.time(), int(bool(pending))))
    cursor = mail[-1]["id"] if mail else None
    more = bool(mail) and db.execute("SELECT 1 FROM aq_overseer_mail WHERE acked_at IS NULL AND id>?",
                                     (cursor,)).fetchone() is not None
    if mail:
        hint = ("Act on these, then aq overseer ack ID ... for each one you have handled. "
                "Unacknowledged mail stays pending, for your successor too." +
                (f" More pending: use --after {cursor}." if more else ""))
    elif pending:
        hint = f"Nothing pending after ID {after}; {pending} pending in total. Drop --after to see them."
    else:
        hint = ("Nothing pending. New mail will nudge you (best effort); "
                "check again at your next stopping point anyway.")
    return dict(mail=mail, pending=pending, cursor=cursor if more else None, next=hint)


def ack(db, slug, generation, ids):
    _require(ids and all(type(i) is int for i in ids), "Give one or more message IDs")
    with _write(db):
        guard(db, slug, generation)
        now = time.time()
        done = [i for i in ids if db.execute(
            "UPDATE aq_overseer_mail SET acked_generation=?, acked_at=? WHERE id=? AND acked_at IS NULL",
            (generation, now, i)).rowcount]
        pending = _pending(db)
        if not pending:  # everything handled: the next arrival may nudge again
            db.execute("""INSERT INTO aq_overseer_reads(generation,checked,busy) VALUES(?,?,0)
                ON CONFLICT(generation) DO UPDATE SET busy=0, notice_item=NULL, notice_at=NULL""",
                       (generation, now))
    return dict(acknowledged=done, skipped=[i for i in ids if i not in done], pending=pending)


def message(db, slug, generation, mid):
    with _write(db):
        guard(db, slug, generation)
        rows = _rows(db, "WHERE id=?", (mid,))
    _require(rows, "No such overseer message")
    return rows[0]


# ── CLI ──────────────────────────────────────────────────────────────────────

def parsers(sub):
    p = sub.add_parser("overseer", help="The overseer role and its mailbox").add_subparsers(dest="op", required=True)
    p.add_parser("status")
    for name in ("claim", "takeover", "accept"):
        c = p.add_parser(name); c.add_argument("slug"); c.add_argument("--generation", type=int, required=True)
        c.add_argument("--eligible", action="store_true", required=True)
        if name != "accept":
            c.add_argument("--terminal")
    p.add_parser("handoff").add_argument("successor")
    p.add_parser("ack").add_argument("ids", type=int, nargs="+")
    p.add_parser("show").add_argument("id", type=int)
    for name in ("withdraw", "stand-down", "inbox"):
        p.add_parser(name)
    for name in ("handoff", "withdraw", "stand-down", "inbox", "ack", "show"):
        p.choices[name].add_argument("--as", dest="actor", required=True)
        p.choices[name].add_argument("--generation", type=int, required=True)
    p.choices["inbox"].add_argument("--all", dest="everything", action="store_true")
    p.choices["inbox"].add_argument("--after", type=int)
    c = p.add_parser("send"); c.add_argument("text"); c.add_argument("--as", dest="actor")


def run(db, a):
    op = a.op
    if op == "status": return status(db)
    if op == "claim": return claim(db, a.slug, a.generation, a.terminal, a.eligible)
    if op == "takeover": return takeover(db, a.slug, a.generation, a.terminal, a.eligible)
    if op == "accept": return accept(db, a.slug, a.generation, a.eligible)
    if op == "handoff": return nominate(db, a.actor, a.generation, a.successor)
    if op == "withdraw": return withdraw(db, a.actor, a.generation)
    if op == "stand-down": return stand_down(db, a.actor, a.generation)
    if op == "inbox": return inbox(db, a.actor, a.generation, a.everything, a.after)
    if op == "ack": return ack(db, a.actor, a.generation, a.ids)
    if op == "show": return message(db, a.actor, a.generation, a.id)
    if op == "send": return send(db, a.text, a.actor)
    raise ValueError("Unknown overseer operation")
