// History mode's reader: the sessions Claude Code and Codex keep on disk, including ones
// Herdr has forgotten. One python3 run, isolated (-I), only when History is opened or
// refreshed. It reads the first and last 64 KB of each session file (and Codex's first
// line and its name index), writes nothing, reaches no network, and sends back ids, names,
// models, folders, branches, times and sizes; no conversation text.
// Where it looks: ~/.claude*/projects/<folder>/<id>.jsonl (subagents sit deeper and are not
// read) and ~/.codex*/sessions and archived_sessions. A linked profile counts once.

export const SCAN_PY = String.raw`
import glob, json, os, re, sys
from datetime import datetime
from itertools import chain

HOME = os.path.expanduser("~")
CHUNK = 65536
MOST = 8000
UUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\Z")

def records(blob):
    # A line cut by either edge of a chunk does not parse, and is dropped.
    for line in blob.split(b"\n"):
        if line[:1] != b"{":
            continue
        try:
            value = json.loads(line)
        except Exception:
            continue
        if isinstance(value, dict):
            yield value

def ends(path, size, start=0):
    with open(path, "rb") as handle:
        handle.seek(start)
        if size - start <= 2 * CHUNK:
            return handle.read(), b""
        head = handle.read(CHUNK)
        handle.seek(size - CHUNK)
        return head, handle.read()

def word(value, limit=200):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""

def folder_path(value):
    return value if isinstance(value, str) and value.isprintable() else ""

def stamp(value):
    if not isinstance(value, str):
        return 0
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return 0

def claude_session(path, size, mtime):
    sid = os.path.basename(path)[:-6]
    if not UUID.match(sid):
        return None
    folder = os.path.basename(os.path.dirname(path))
    titles = {}
    cwd = resume_cwd = model = branch = entry = ""
    started = ended = 0
    turns = side = False
    head, tail = ends(path, size)
    for rec in chain(records(head), records(tail)):
        kind = rec.get("type")
        # A name the person or the launcher gave wins over the generated one.
        for rank, (name, field) in enumerate((("custom-title", "customTitle"), ("agent-name", "agentName"), ("ai-title", "aiTitle"), ("summary", "summary"))):
            if kind == name and word(rec.get(field)):
                titles[rank] = word(rec.get(field))
        here = folder_path(rec.get("cwd"))
        if here:
            cwd = cwd or here
            # Claude files a session under its folder's name, and resumes it only from there.
            if not resume_cwd and re.sub(r"[^A-Za-z0-9]", "-", here) == folder:
                resume_cwd = here
        at = stamp(rec.get("timestamp"))
        if at:
            started = started or at
            ended = max(ended, at)
        if kind in ("user", "assistant"):
            turns = True
            entry = entry or word(rec.get("entrypoint"))
            side = side or rec.get("isSidechain") is True
            on = word(rec.get("gitBranch"))
            if on and on != "HEAD":
                branch = on
            message = rec.get("message")
            if kind == "assistant" and isinstance(message, dict):
                used = word(message.get("model"))
                if used and not used.startswith("<"):
                    model = used
    if not turns and size <= 2 * CHUNK:
        return None
    return {"agent": "claude", "id": sid, "title": titles[min(titles)] if titles else "", "cwd": resume_cwd or cwd,
            "resume_cwd": resume_cwd, "model": model, "branch": branch, "auto": side or entry.startswith("sdk"),
            "started": started, "ended": ended or mtime}

def codex_session(path, size, mtime, names):
    with open(path, "rb") as handle:
        first = handle.readline(1 << 20)
    meta = next(records(first), {})
    if meta.get("type") == "session_meta" and isinstance(meta.get("payload"), dict):
        info = meta["payload"]
    elif "id" in meta and "timestamp" in meta:  # the older layout
        info = meta
    else:
        return None
    sid = info.get("id")
    if not isinstance(sid, str) or not UUID.match(sid):
        return None
    source = info.get("source")
    auto = isinstance(source, dict) or source == "exec" or info.get("originator") == "codex_exec" or info.get("thread_source") == "subagent"
    cwd = folder_path(info.get("cwd"))
    git = info.get("git") if isinstance(info.get("git"), dict) else {}
    started = stamp(info.get("timestamp") or meta.get("timestamp"))
    model = ""
    ended = 0
    # The first line can be far longer than a chunk, so the head chunk starts after it.
    head, tail = ends(path, size, len(first))
    for rec in chain(records(head), records(tail)):
        body = rec.get("payload")
        if rec.get("type") in ("turn_context", "token_usage_record") and isinstance(body, dict):
            model = word(body.get("model")) or model
        ended = max(ended, stamp(rec.get("timestamp")))
    return {"agent": "codex", "id": sid, "title": names.get(sid, ""), "cwd": cwd, "resume_cwd": cwd, "model": model,
            "branch": word(git.get("branch")), "auto": auto, "started": started, "ended": ended or max(mtime, started)}

def folders(pattern, sub):
    # Real profiles first, so a linked one adds nothing.
    seen = set()
    found = glob.glob(os.path.join(glob.escape(HOME), pattern))
    for home in sorted(found, key=lambda p: (os.path.islink(p), p)):
        folder = os.path.join(home, sub)
        real = os.path.realpath(folder)
        if os.path.isdir(folder) and real not in seen:
            seen.add(real)
            yield os.path.basename(home), folder

def thread_names(home):
    names = {}
    try:
        with open(os.path.join(home, "session_index.jsonl"), "rb") as handle:
            for rec in records(handle.read()):
                if isinstance(rec.get("id"), str) and word(rec.get("thread_name")):
                    names[rec["id"]] = word(rec["thread_name"])
    except OSError:
        pass
    return names

def main():
    found = {}
    unreadable = 0

    def add(path, profile, reader):
        nonlocal unreadable
        try:
            info = os.stat(path)
            row = reader(path, info.st_size, int(info.st_mtime * 1000))
        except Exception:
            unreadable += 1
            return
        if row:
            row.update(profile=profile, size=info.st_size)
            key = (row["agent"], row["id"])
            if key not in found or row["ended"] > found[key]["ended"]:
                found[key] = row

    for profile, folder in folders(".claude*", "projects"):
        for path in glob.iglob(os.path.join(glob.escape(folder), "*", "*.jsonl")):
            add(path, profile, claude_session)
    for sub, pattern in (("sessions", os.path.join("*", "*", "*", "rollout-*.jsonl")), ("archived_sessions", "rollout-*.jsonl")):
        for profile, folder in folders(".codex*", sub):
            names = thread_names(os.path.dirname(folder))
            for path in glob.iglob(os.path.join(glob.escape(folder), pattern)):
                add(path, profile, lambda p, size, mtime: codex_session(p, size, mtime, names))
    rows = sorted(found.values(), key=lambda r: r["ended"], reverse=True)[:MOST]
    # A removed worktree is common; a resume line into it would fail at the cd.
    there = {}
    for row in rows:
        folder = row["resume_cwd"]
        if folder and folder not in there:
            there[folder] = os.path.isdir(folder)
        row["gone"] = bool(folder) and not there[folder]
        if row["gone"]:
            row["resume_cwd"] = ""
    json.dump({"sessions": rows, "left_out": max(0, len(found) - MOST), "unreadable": unreadable}, sys.stdout, separators=(",", ":"))

main()
`;

// Rows drawn at once.
export const PAGE = 100;

// What exec gave back, or a throw saying why the helper did not run.
export function parseScan(result) {
  if (result.code !== 0) throw new Error(String(result.stderr).trim().split("\n").pop() || `python3 ended with ${result.code}`);
  const doc = JSON.parse(result.stdout);
  return { sessions: doc.sessions ?? [], leftOut: doc.left_out ?? 0, unreadable: doc.unreadable ?? 0 };
}
