"""Local recipient binding and best-effort Herdr wakes (stdlib, macOS).

The committed inbox is the message transport; hc gets only the fixed notice.
Never treat an accepted wake as read. The caller persists the reply *before*
calling notify_route once, and handles explicit acknowledgment separately. No
retries: even a failed/timed-out client may have handed the send to the core.

PTY callers must descend from the actual foreground agent, not merely its
launching shell. Daemon-hosted Codex tools have no such ancestry: a trusted
agent explicitly asserts its local terminal at enrollment, and inbox access
also requires its original thread fingerprint. This is accidental-misrouting
protection, not a security boundary against another process of this OS user
(which can read/edit the DB or forge environment). Bindings don't migrate.

hc cannot atomically condition delivery on a process generation. It waits for
human drafts per the core's configured guard (finite, not a permanent lock).
We never send keys, force past dialogs, retry or paste reply text. An old
draft or a change after the check cannot be ruled out; no send is appropriate
if a guaranteed untouched composer is required. 'done' has no --if support.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import time
from typing import NamedTuple


NOTICE = (": Tasks and Asks has a saved reply for your registered inbox. Read with "
          "/usr/bin/python3 ~/.config/herdr-app/mods/attention-queue/queue_cli.py inbox")
MONITOR_NOTICE = ": Tasks and Asks mail. At your next stopping point run aq monitor check."
OVERSEER_NOTICE = (": Overseer mail is waiting. At your next stopping point run "
                   "/usr/bin/python3 ~/.config/herdr-app/mods/attention-queue/queue_cli.py overseer status, "
                   "then overseer inbox if you are on duty")
_TERM = re.compile(r"t[0-9a-z]{1,14}\Z")
_UUID = re.compile(r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\Z")
_SHELLS = {"sh", "bash", "zsh", "fish", "dash"}
_STATES = {"idle", "working", "done", "blocked", "error"}


class _Unavailable(ValueError):
    pass


class _ChildLookupUnavailable(_Unavailable):
    """The OS did not yield a child list (e.g. restricted caller visibility)."""


class _Process(NamedTuple):
    pid: int
    parent: int
    group: int
    tty_group: int
    start: str
    comm: str


class _Target(NamedTuple):
    terminal: str
    created_ms: int
    root_pid: int
    fg_pid: int
    agent_pid: int
    agent_start: str
    app: str


_FIELDS = ", ".join(_Target._fields)


def init_routes(conn):
    conn.execute("""CREATE TABLE IF NOT EXISTS aq_recipient_routes (
        slug TEXT PRIMARY KEY NOT NULL,
        terminal TEXT NOT NULL, created_ms INTEGER NOT NULL, root_pid INTEGER NOT NULL,
        fg_pid INTEGER NOT NULL, agent_pid INTEGER NOT NULL, agent_start TEXT NOT NULL,
        app TEXT NOT NULL, binding TEXT NOT NULL, thread_hash TEXT NOT NULL
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS aq_retired_routes(slug TEXT PRIMARY KEY
        REFERENCES aq_recipient_routes(slug), reason TEXT NOT NULL, at TEXT NOT NULL)""")


def _read(conn, slug):
    row = conn.execute(f"SELECT {_FIELDS}, binding, thread_hash FROM aq_recipient_routes "
                       "WHERE slug=?", (slug,)).fetchone()
    return None if row is None else (_Target(*tuple(row)[:-2]), row[-2], row[-1])


def route_bound(conn, slug):
    """Whether a permanent binding exists (not evidence of liveness)."""
    return _read(conn, slug) is not None


def route_retired(conn, slug):
    return conn.execute("SELECT 1 FROM aq_retired_routes WHERE slug=?", (slug,)).fetchone() is not None


_HC_PIN = ".config/herdr-attention-queue/hc-path"
_PIN_INVALID = ("Invalid hc pin: ~/" + _HC_PIN + " must be an operator-owned 0600 regular "
                "file with one absolute path to an installed executable")


def _pinned_hc(pin):
    # A pin is a literal installation path, not shell syntax, a command line,
    # or a checksum. Never echo the content or execute a program to discover it.
    try:
        fd = os.open(pin, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError:
        raise _Unavailable(_PIN_INVALID) from None
    try:
        st = os.fstat(fd)
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid()
                or stat.S_IMODE(st.st_mode) != 0o600):
            raise _Unavailable(_PIN_INVALID)
        with os.fdopen(fd, "rb", closefd=False) as f:
            raw = f.read(4097)
        line = raw[:-2] if raw.endswith(b"\r\n") else raw.removesuffix(b"\n")
        path = line.decode("utf-8")
        if (len(raw) > 4096 or not path.isprintable() or not os.path.isabs(path)
                or not os.path.isfile(path) or not os.access(path, os.X_OK)):
            raise _Unavailable(_PIN_INVALID)
        return path
    except (OSError, UnicodeError):
        raise _Unavailable(_PIN_INVALID) from None
    finally:
        os.close(fd)


def _hc(*, stable=False):
    """Resolve per invocation. Launchers and later independent helpers must
    see the same installation even when the child starts with a minimal PATH.
    """
    home = Path.home()
    pinned = _pinned_hc(home / _HC_PIN)
    if pinned is not None:
        return pinned
    bundled = home / ".local/bin/hc"  # where Herdr's installer puts it by default
    if bundled.is_file() and os.access(bundled, os.X_OK):
        return str(bundled)
    if stable:
        raise _Unavailable("Launch requires a stable Herdr CLI: put its absolute executable path "
                           "in ~/" + _HC_PIN + " (0600), or install hc in ~/.local/bin")
    exe = shutil.which("hc")
    if exe:
        return exe
    raise _Unavailable("Herdr CLI unavailable")


def _capture(argv, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise _Unavailable("local identity check timed out")
    try:
        return subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, timeout=remaining,
                              env={**os.environ, "LC_ALL": "C", "TZ": "UTC"})
    except (OSError, subprocess.TimeoutExpired):
        raise _Unavailable("local identity check unavailable") from None


def _process(pid, deadline):
    # Request only the one PID's executable and birth/ancestry, not arguments
    # or environment. BSD ps lstart is five whitespace-separated C-locale words.
    result = _capture(["/bin/ps", "-ww", "-p", str(pid), "-o",
                       "ppid=,pgid=,tpgid=,lstart=,comm="], deadline)
    parts = result.stdout.decode(errors="replace").strip().split(None, 8)
    try:
        if result.returncode or len(parts) != 9:
            raise ValueError()
        return _Process(pid, int(parts[0]), int(parts[1]), int(parts[2]),
                        " ".join(parts[3:8]), parts[8])
    except ValueError:
        raise _Unavailable("process identity unavailable") from None


def _children(pid, deadline):
    try:
        result = _capture(["/usr/bin/pgrep", "-P", str(pid)], deadline)
    except _Unavailable:
        raise _ChildLookupUnavailable("foreground child lookup unavailable") from None
    pids = result.stdout.split()
    if result.returncode != 0 and not pids:
        raise _ChildLookupUnavailable("cannot isolate a foreground agent behind the wrapper")
    if result.returncode or not pids or len(pids) > 12 or any(not n.isdigit() for n in pids):
        raise _Unavailable("cannot isolate a foreground agent behind the wrapper")
    return [_process(int(n), deadline) for n in pids]


def _is_agent(p, app):
    name = Path(p.comm).name
    if app == "codex":
        return name == "codex"
    if app in {"claude-code", "claude"}:
        return (name == "claude" or
                (Path(p.comm).parent == Path.home() / ".local/share/claude/versions"
                 and bool(re.fullmatch(r"\d+\.\d+\.\d+(?:[-+][\w.-]+)?", name))))
    return False


def _ancestors(pid, deadline):
    seen = set()
    while pid > 1 and pid not in seen and len(seen) < 64:
        seen.add(pid)
        p = _process(pid, deadline)
        yield p
        pid = p.parent


def _agent_in_caller_chain(root, fg, wrapper, app, deadline):
    """Resolve a self-check without enumerating the terminal's other children.

    The caller must be below a matching agent below the *observed* wrapper;
    a sibling shell descended only from that wrapper cannot claim its agent.
    The fg→agent path must consist solely of shells in the TTY foreground
    group, with the same depth bound as the independent destination check.
    """
    branch = []
    for p in _ancestors(os.getpid(), deadline):
        branch.append(p)
        if p.pid == root:
            break
    else:
        raise _Unavailable("caller does not descend from this terminal")
    through_fg = False
    through_wrapper = False
    depth = 0
    for p in reversed(branch):
        through_fg |= p.pid == fg
        if not through_fg:
            continue
        depth += 1
        if depth > 6 or p.group != fg or p.tty_group != fg:
            break
        if through_wrapper and _is_agent(p, app):
            return p
        if Path(p.comm).name not in _SHELLS:
            break
        through_wrapper |= p.pid == wrapper
    raise _Unavailable("caller lacks the terminal's foreground agent ancestry")


def _inspect(terminal, deadline, *, for_caller=False):
    if not isinstance(terminal, str) or not _TERM.fullmatch(terminal):
        raise _Unavailable("a canonical local terminal ID (e.g. t5z) is required")
    result = _capture([_hc(), "get", "--json", terminal], deadline)
    try:
        if result.returncode:
            raise ValueError()
        d = json.loads(result.stdout)
        state, app = d["status"]["state"], d["status"]["app"]
        root, fg, created = d["pid"], d["foreground"]["pid"], d["created_ms"]
        if (d["address"] != terminal or d["state"] != "live" or
                app not in {"codex", "claude-code", "claude"} or state not in _STATES or
                any(type(n) is not int or n <= 0 for n in (root, fg, created))):
            raise ValueError()
    except (KeyError, TypeError, ValueError, RecursionError):
        raise _Unavailable("no supported live local agent at the registered terminal") from None
    # hc's foreground is a process-group leader. A Claude session often has
    # root zsh -> foreground zsh wrapper -> native claude, all but root in
    # the foreground group. Do not accept sibling jobs, or a shell alone.
    if not any(p.pid == root for p in _ancestors(fg, deadline)):
        raise _Unavailable("foreground no longer belongs to this terminal")
    p = _process(fg, deadline)
    for _ in range(6):
        if p.group != fg or p.tty_group != fg:
            break
        if _is_agent(p, app):
            return _Target(terminal, created, root, fg, p.pid, p.start, app), state
        if Path(p.comm).name not in _SHELLS:
            break
        try:
            listing = _children(p.pid, deadline)
        except _ChildLookupUnavailable:
            if not for_caller:
                raise  # Never use sender ancestry to identify a wake destination.
            own = _agent_in_caller_chain(root, fg, p.pid, app, deadline)
            return _Target(terminal, created, root, fg, own.pid, own.start, app), state
        children = [c for c in listing if c.parent == p.pid and c.group == fg and c.tty_group == fg]
        if len(children) != 1:
            break
        p = children[0]
    raise _Unavailable("foreground agent process cannot be verified")


def _thread_hash():
    thread = os.environ.get("CODEX_THREAD_ID", "")
    if not _UUID.fullmatch(thread):
        return ""
    return hashlib.sha256(b"attention-queue:codex-thread:" + thread.lower().encode()).hexdigest()


def _binding(target, explicit, deadline):
    env_term = os.environ.get("HC_TERMINAL_ID")
    if env_term and env_term != target.terminal:
        raise _Unavailable("caller belongs to another terminal")
    thread = _thread_hash() if target.app == "codex" else ""
    for p in _ancestors(os.getpid(), deadline):
        if (p.pid == target.agent_pid and p.start == target.agent_start and
                p.group == target.fg_pid and p.tty_group == target.fg_pid):
            return "pty", thread
        # Shared app-server tools have no ancestry under the TUI. Explicit
        # enrollment also requires the actual daemon, not just a thread var.
        if (explicit and target.app == "codex" and thread and Path(p.comm).name == "codex"
                and "/packages/app-server-daemon/releases/" in p.comm):
            return "daemon", thread
    raise _Unavailable("caller cannot be tied to this agent; no binding granted")


def register_route(conn, slug, terminal=None):
    """Self-enroll only. Idempotent for identical binding. Caller commits."""
    if route_retired(conn, slug):
        raise _Unavailable("Mailbox retired; use a new, verified session")
    deadline = time.monotonic() + 2.5
    target, _ = _inspect(terminal if terminal is not None else os.getenv("HC_TERMINAL_ID"),
                         deadline, for_caller=True)
    mode, thread = _binding(target, terminal is not None, deadline)
    conn.execute(f"INSERT INTO aq_recipient_routes (slug, {_FIELDS}, binding, thread_hash) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(slug) DO NOTHING",
                 (slug, *target, mode, thread))
    # On a normal (non-autocommit) connection the INSERT above now holds
    # the writer lock; retirement may have happened during OS inspection.
    if route_retired(conn, slug):
        raise _Unavailable("Mailbox retired; use a new, verified session")
    if _read(conn, slug) != (target, mode, thread):
        raise _Unavailable("recipient is already bound; no rebinding or forwarding")
    return {"slug": slug, "terminal": target.terminal, "app": target.app}


def can_receive(conn, slug):
    """Check the reader/acknowledger, not just its claimed slug or environment."""
    if route_retired(conn, slug):
        return False
    row = _read(conn, slug)
    if row is None:
        return False
    target, mode, thread = row
    env_term = os.getenv("HC_TERMINAL_ID")
    if (env_term and env_term != target.terminal or
            thread and thread != _thread_hash()):
        return False
    deadline = time.monotonic() + 2.5
    try:
        # If the env label was scrubbed, prefilter on caller identity before
        # inspecting any terminal; a slug/address alone cannot grant access.
        return (_binding(target, mode == "daemon", deadline) == (mode, thread) and
                _inspect(target.terminal, deadline, for_caller=True)[0] == target and
                not route_retired(conn, slug))
    except _Unavailable:
        return False


def route_health(conn, slug):
    """live/gone/unknown. Failed inspection or an inactive turn is not death.

    A finished/replaced terminal or absent/reused bound agent PID is positive
    evidence; a foreground or permission mismatch alone is inconclusive.
    """
    if route_retired(conn, slug):
        return "gone"
    row = _read(conn, slug)
    health = _probe_health(row[0]) if row else "unknown"
    return "gone" if route_retired(conn, slug) else health


def _probe_health(target):
    deadline = time.monotonic() + 2.0
    try:
        proc = _capture([_hc(), "get", "--json", target.terminal], deadline)
        d = json.loads(proc.stdout)
        if (not proc.returncode and d["address"] == target.terminal and
                type(d["created_ms"]) is int and d["created_ms"] > 0):
            if d["created_ms"] != target.created_ms or d["state"] == "finished":
                return "gone"
    except (KeyError, TypeError, ValueError, RecursionError):
        pass
    try:
        if _inspect(target.terminal, deadline)[0] == target:
            return "live"
    except _Unavailable:
        pass
    try:
        os.kill(target.agent_pid, 0)  # existence check only; never send a signal
        if _process(target.agent_pid, deadline).start != target.agent_start:
            return "gone"
    except ProcessLookupError:
        return "gone"
    except (OSError, _Unavailable):
        pass
    return "unknown"


def notify_route(conn, slug, event_id, notice=NOTICE, *, still_current=None):
    """At most one hc call per invocation; caller should invoke once per event."""
    if notice not in (NOTICE, MONITOR_NOTICE, OVERSEER_NOTICE):
        raise ValueError("Only a fixed local inbox notice may be sent")
    if route_retired(conn, slug):
        return "held", "Recipient mailbox is retired; no wake sent."
    row = _read(conn, slug)
    if row is None:
        return "held", "No recipient route; reply saved for manual handoff."
    target = row[0]
    try:
        current, state = _inspect(target.terminal, time.monotonic() + 2.0)
        if target != current:
            return "held", "Recipient session changed; no wake sent."
        if state not in {"idle", "working", "done"}:
            return "held", "Agent is blocked or in error; no wake sent."
        args = [_hc(), "send", "--json"]
    except _Unavailable as exc:
        return "held", str(exc) + "; no wake sent."
    if state != "done":
        args += ["--if", state]
    # No raw reply, slug, event ID, untrusted interpolation, force, custom
    # paste/enter, or direct PTY writes. Initial ':' is a shell no-op.
    if route_retired(conn, slug):
        return "held", "Recipient mailbox retired during verification; no wake sent."
    if still_current is not None and not still_current():
        return "held", "Monitor already checked or changed; no wake sent."
    try:
        proc = subprocess.run(args + [target.terminal, notice], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=4.5)
        ack = json.loads(proc.stdout)
        if (proc.returncode == 0 and ack.get("started") is True
                and type(ack.get("turn")) is int and ack["turn"] >= 0):
            return "notified", "Herdr accepted the wake; recipient has not acknowledged."
    except (OSError, ValueError, AttributeError, RecursionError, subprocess.TimeoutExpired):
        pass
    return "uncertain", "Wake outcome uncertain; reply is saved. No automatic retry."
