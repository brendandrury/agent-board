"""One local, fenced monitor role. This module never starts or wakes an agent.

Writers take BEGIN IMMEDIATE. A generation is never recycled, even when the
role is vacant. The singleton owns only role metadata, not the underlying
inbox; leaving, recovery and a failed handoff cannot erase pending work.
The process binding has the same single-OS-user trust boundary as routing.
"""

from contextlib import contextmanager
import re
import time

import routing


STALE_AFTER = 30 * 60
_FIELDS = ("generation", "slug", "heartbeat", "successor", "previewed",
           "serial", "reservation", "launch_terminal", "launch_created_ms")


def _require(ok, msg):
    if not ok:
        raise ValueError(msg)


def _slug(value):
    _require(isinstance(value, str) and value != "unassigned" and
             re.fullmatch(r"[a-z0-9][a-z0-9-]{0,79}", value), "Invalid monitor mailbox")


def init_role(db):
    """Schema setup; caller commits alongside the existing queue schema."""
    db.execute("""CREATE TABLE IF NOT EXISTS aq_monitor_role (
        id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER NOT NULL,
        slug TEXT, heartbeat INTEGER, successor TEXT, previewed INTEGER NOT NULL DEFAULT 0,
        serial INTEGER NOT NULL DEFAULT 0, reservation INTEGER, launch_terminal TEXT,
        launch_created_ms INTEGER)""")
    db.execute("INSERT OR IGNORE INTO aq_monitor_role(id,generation) VALUES(1,0)")


@contextmanager
def _write(db):
    _require(not db.in_transaction, "Role operation needs its own transaction")
    with db:
        db.execute("BEGIN IMMEDIATE")
        yield


def _state(db):
    row = db.execute("SELECT " + ",".join(_FIELDS) + " FROM aq_monitor_role WHERE id=1").fetchone()
    _require(row, "Monitor role not initialized")
    return dict(zip(_FIELDS, row))


def _fence(db, generation):
    s = _state(db)
    _require(type(generation) is int and s["generation"] == generation,
             "Monitor generation changed; refresh before acting")
    return s


def _stale(s):
    return bool(s["slug"] and s["heartbeat"] is not None and time.time() - s["heartbeat"] >= STALE_AFTER)


def status(db, probe=True):
    """Public metadata only. No heartbeat renewal, turnover or auto-launch."""
    s = _state(db)
    route = routing._read(db, s["slug"]) if s["slug"] else None
    s.update(terminal=route[0].terminal if route else None, stale=_stale(s),
             previewed=bool(s["previewed"]), health=("vacant" if not s["slug"] else
             routing.route_health(db, s["slug"]) if probe else "unknown"))
    del s["serial"]
    return s


def guard(db, slug, generation):
    """Verify same session + generation INSIDE the caller's mailbox transaction.

    The conditional write also takes the SQLite writer lock and acts as a
    check-in; if the caller rolls back, its check-in rolls back too.
    """
    _require(db.in_transaction, "Monitor writes need a transaction")
    s = _fence(db, generation)
    _require(slug and slug == s["slug"] and routing.can_receive(db, slug),
             "Only the verified on-duty monitor may act")
    cur = db.execute("UPDATE aq_monitor_role SET heartbeat=? WHERE id=1 AND slug=? AND generation=?",
                     (int(time.time()), slug, generation))
    _require(cur.rowcount == 1, "Monitor changed during this operation")


def _advance(db, slug):
    db.execute("""UPDATE aq_monitor_role SET generation=generation+1,slug=?,heartbeat=?,
               successor=NULL,previewed=0,reservation=NULL,launch_terminal=NULL,
               launch_created_ms=NULL WHERE id=1""",
               (slug, int(time.time()) if slug else None))
    return status(db, probe=False)


def _enroll(db, slug, terminal):
    _slug(slug)
    _require(not routing.route_retired(db, slug), "Mailbox retired; use a new, verified session")
    if terminal is None and routing.route_bound(db, slug):
        _require(routing.can_receive(db, slug), "This mailbox belongs to another agent session")
    else:
        routing.register_route(db, slug, terminal)


def acquire(db, slug, generation, terminal=None):
    with _write(db):
        s = _fence(db, generation)
        _require(not s["slug"] and not s["successor"], "Role is occupied or reserved")
        _enroll(db, slug, terminal)
        return _advance(db, slug)


def heartbeat(db, slug, generation):
    with _write(db):
        guard(db, slug, generation)
        return status(db, probe=False)


def leave(db, slug, generation):
    with _write(db):
        guard(db, slug, generation)
        return _advance(db, None)


def recover(db, generation, confirm_stale=False):
    """Explicit pane/operator action; never called merely because a timer fired."""
    with _write(db):
        s = _fence(db, generation)
        _require(s["slug"], "Role is already vacant")
        _require(routing.route_health(db, s["slug"]) == "gone" or
                 (confirm_stale is True and _stale(s)),
                 "Not proven gone; stale recovery requires an expired check-in and confirmation")
        return _advance(db, None)


def nominate(db, incumbent, generation, successor):
    _slug(successor)
    with _write(db):
        guard(db, incumbent, generation)
        s = _state(db)
        _require(incumbent != successor and not s["successor"],
                 "Already nominated or not a distinct successor")
        # A public string by itself doesn't identify the intended person/process.
        # In a manual handoff, nominate a recipient that already self-registered;
        # fresh launch slots instead require a terminal creation receipt.
        recipient = routing._read(db, successor)
        _require(recipient, "Manual successor must register its own mailbox before nomination")
        _require(not routing.route_retired(db, successor), "Cannot nominate a retired mailbox")
        _require(recipient[0] != routing._read(db, incumbent)[0],
                 "Handoff needs a distinct agent process")
        db.execute("UPDATE aq_monitor_role SET successor=?,previewed=0 WHERE id=1", (successor,))
        return status(db, probe=False)


def withdraw_nomination(db, incumbent, generation):
    """A failed/manual handoff doesn't force the incumbent to quit."""
    with _write(db):
        guard(db, incumbent, generation)
        s = _state(db)
        _require(s["successor"] and not s["reservation"], "No manual nomination to withdraw")
        db.execute("UPDATE aq_monitor_role SET successor=NULL,previewed=0 WHERE id=1")
        return status(db, probe=False)


def reserve_launch(db, generation, successor, incumbent=None):
    """Reserve before external launch. A slow/uncertain launch never times out
    into a second launch. A stopped launcher must be reconciled explicitly.
    """
    _slug(successor)
    with _write(db):
        s = _fence(db, generation)
        _require(not s["successor"], "Successor or launch already reserved")
        if s["slug"] is not None or incumbent is not None:
            guard(db, incumbent, generation)
        _require(not routing.route_bound(db, successor), "Launch needs a fresh mailbox")
        db.execute("""UPDATE aq_monitor_role SET successor=?,serial=serial+1,reservation=serial+1,
                   previewed=0 WHERE id=1""", (successor,))
        return status(db, probe=False)


def _reservation(db, generation, reservation):
    s = _fence(db, generation)
    _require(type(reservation) is int and reservation > 0 and s["reservation"] == reservation,
             "Launch reservation changed")
    return s


def bind_launch(db, generation, reservation, terminal, created_ms):
    """Publish the scoped hc run/get receipt; never adopt another terminal."""
    _require(isinstance(terminal, str) and routing._TERM.fullmatch(terminal) and
             type(created_ms) is int and created_ms > 0, "Invalid local terminal receipt")
    with _write(db):
        s = _reservation(db, generation, reservation)
        _require(not s["launch_terminal"] or
                 (s["launch_terminal"], s["launch_created_ms"]) == (terminal, created_ms),
                 "Launch receipt is already bound")
        db.execute("UPDATE aq_monitor_role SET launch_terminal=?,launch_created_ms=? WHERE id=1",
                   (terminal, created_ms))
        return status(db, probe=False)


def cancel_launch(db, generation, reservation):
    """Launcher reconciliation (or explicit operator cancellation), never kill."""
    with _write(db):
        _reservation(db, generation, reservation)
        db.execute("""UPDATE aq_monitor_role SET successor=NULL,previewed=0,reservation=NULL,
                   launch_terminal=NULL,launch_created_ms=NULL WHERE id=1""")
        return status(db, probe=False)


def _candidate(s, successor):
    _require(s["successor"] and successor == s["successor"], "Not the nominated successor")
    _require(not s["reservation"] or s["launch_terminal"], "Launch receipt not yet confirmed")


def _match(db, s, successor):
    who = routing._read(db, successor)
    _require(who, "Successor has no route")
    _require(not routing.route_retired(db, successor), "Successor mailbox has retired")
    if s["slug"]:
        old = routing._read(db, s["slug"])
        _require(old and old[0] != who[0], "Handoff needs a distinct agent process")
    if s["reservation"]:
        _require((who[0].terminal, who[0].created_ms) ==
                 (s["launch_terminal"], s["launch_created_ms"]),
                 "Caller is not bound to the launched terminal")
        _require(who[1] == "pty",
                 "Spawn claim needs provable terminal ancestry; daemon assertion alone is insufficient. "
                 "Operator may explicitly cancel this reservation and use a manual registration or handoff")


def preview(db, successor, generation, read_backlog, terminal=None):
    """Verified nominee gets a materialized backlog snapshot before accepting.

    read_backlog(db) must read only local SQLite and return JSON-ready data.
    A raised error rolls back enrollment and preview; no wake/dispatch occurs.
    """
    with _write(db):
        s = _fence(db, generation)
        _candidate(s, successor)
        _enroll(db, successor, terminal)
        _match(db, s, successor)
        backlog = read_backlog(db)
        db.execute("UPDATE aq_monitor_role SET previewed=1 WHERE id=1")
        return dict(status(db, probe=False), backlog=backlog)


def accept(db, successor, generation):
    with _write(db):
        s = _fence(db, generation)
        _candidate(s, successor)
        _require(s["previewed"] and routing.can_receive(db, successor),
                 "This verified successor must preview the backlog before acceptance")
        _match(db, s, successor)
        return _advance(db, successor)
