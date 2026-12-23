// History mode's reader: the sessions Claude Code and Codex keep on disk, including ones
// Herdr has forgotten. One python3 run, isolated (-I), only when History is opened or
// refreshed. It writes nothing and reaches no network.
//
// Titles can be sensitive. A session's name, the title its client generated (Claude Code's
// AI title, Codex's thread name), and its folder and branch reach the pane as they were
// written, and any of them can quote the conversation. Nothing else of the conversation
// does: no messages, prompts or summaries.
//
// What it reads: the first and last 64 KB of ~/.claude*/projects/<folder>/<id>.jsonl
// (subagents sit deeper and are not read) and of the files under ~/.codex*/sessions and
// archived_sessions, plus each Codex file's first line and the name index. Regular files
// only. A profile folder may itself be a link (it counts once); a link below it is not
// followed. What it sends back stays under half of exec's 8 MiB, interactive sessions first.

export const SCAN_PY = String.raw`
import glob, json, os, re, stat, sys
from datetime import datetime
from itertools import chain

HOME = os.path.expanduser("~")
CHUNK = 65536
LINE = 1 << 20
MOST = 8000
BUDGET = 4 * 1024 * 1024
UUID = re.compile(r"[0-9a-fA-F]{8}(-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\Z")
# Files that could not be read or made sense of, and links that were left alone.
skipped = {"unreadable": 0, "links": 0}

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

def opened(path):
    # A regular file only, never through a link. A pipe with no writer does not block.
    number = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    info = os.fstat(number)
    if not stat.S_ISREG(info.st_mode):
        os.close(number)
        raise OSError("not a regular file")
    return os.fdopen(number, "rb"), info

def ends(handle, size, start=0):
    handle.seek(start)
    if size - start <= 2 * CHUNK:
        return handle.read(2 * CHUNK), b""
    head = handle.read(CHUNK)
    handle.seek(size - CHUNK)
    return head, handle.read(CHUNK)

def complete(blob):
    # Whether the last line sampled is a whole record. If not, the newest one was not read.
    return any(True for _ in records(blob.rstrip(b"\r\n").rsplit(b"\n", 1)[-1]))

def word(value, limit=200):
    return " ".join(value.split())[:limit] if isinstance(value, str) else ""

def folder_path(value):
    return value if isinstance(value, str) and len(value) <= 1024 and value.isprintable() else ""

def stamp(value):
    if not isinstance(value, str):
        return 0
    try:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp() * 1000)
    except ValueError:
        return 0

def claude_session(handle, info, path):
    sid = os.path.basename(path)[:-6]
    if not UUID.match(sid) or not info.st_size:
        return None
    folder = os.path.basename(os.path.dirname(path))
    titles = {}
    cwd = resume_cwd = model = branch = entry = ""
    started = ended = 0
    parsed = turns = side = False
    head, tail = ends(handle, info.st_size)
    for rec in chain(records(head), records(tail)):
        parsed = True
        kind = rec.get("type")
        # A name the person or the launcher gave wins over the generated one. A "summary"
        # record is what was said, not a title, and is not read.
        for rank, (name, field) in enumerate((("custom-title", "customTitle"), ("agent-name", "agentName"), ("ai-title", "aiTitle"))):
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
    if not parsed:
        raise ValueError("no record could be read")
    if not turns and info.st_size <= 2 * CHUNK:
        return None
    written = int(info.st_mtime * 1000)
    if not ended or not complete(tail or head):
        ended = max(ended, written)
    return {"agent": "claude", "id": sid, "title": titles[min(titles)] if titles else "", "cwd": resume_cwd or cwd,
            "resume_cwd": resume_cwd, "model": model, "branch": branch, "auto": side or entry.startswith("sdk"),
            "started": started, "ended": ended, "written": written}

def codex_session(handle, info, names):
    if not info.st_size:
        return None
    first = handle.readline(LINE)
    meta = next(records(first), {})
    if meta.get("type") == "session_meta" and isinstance(meta.get("payload"), dict):
        head_of = meta["payload"]
    elif "id" in meta and "timestamp" in meta:  # the older layout
        head_of = meta
    else:
        raise ValueError("the first line is not a session header")
    sid = head_of.get("id")
    if not isinstance(sid, str) or not UUID.match(sid):
        raise ValueError("no session id")
    source = head_of.get("source")
    auto = isinstance(source, dict) or source == "exec" or head_of.get("originator") == "codex_exec" or head_of.get("thread_source") == "subagent"
    cwd = folder_path(head_of.get("cwd"))
    git = head_of.get("git") if isinstance(head_of.get("git"), dict) else {}
    started = stamp(head_of.get("timestamp") or meta.get("timestamp"))
    model = ""
    ended = 0
    # The first line can be far longer than a chunk, so the head chunk starts after it.
    head, tail = ends(handle, info.st_size, len(first))
    for rec in chain(records(head), records(tail)):
        body = rec.get("payload")
        if rec.get("type") in ("turn_context", "token_usage_record") and isinstance(body, dict):
            model = word(body.get("model")) or model
        ended = max(ended, stamp(rec.get("timestamp")))
    written = int(info.st_mtime * 1000)
    if not ended or not complete(tail or head):
        ended = max(ended, written, started)
    return {"agent": "codex", "id": sid, "title": names.get(sid, ""), "cwd": cwd, "resume_cwd": cwd, "model": model,
            "branch": word(git.get("branch")), "auto": auto, "started": started, "ended": ended, "written": written}

def profiles(pattern):
    # A profile folder may be a link: it is resolved here, once. Nothing below it may be.
    seen = set()
    found = glob.glob(os.path.join(glob.escape(HOME), pattern))
    for home in sorted(found, key=lambda p: (os.path.islink(p), p)):
        real = os.path.realpath(home)
        if os.path.isdir(real) and real not in seen:
            seen.add(real)
            yield os.path.basename(home), real

def root(home, name):
    path = os.path.join(home, name)
    if os.path.islink(path):
        skipped["links"] += 1
        return []
    return [path] if os.path.isdir(path) else []

def inside(folder, files=False):
    # The folders, or the session files, directly in a folder. A link to one is counted and left.
    try:
        with os.scandir(folder) as found:
            entries = list(found)
    except OSError:
        skipped["unreadable"] += 1
        return
    for entry in entries:
        try:
            link = entry.is_symlink()
            if files:
                # Anything else by that name is refused on opening, and counted there.
                wanted = entry.name.endswith(".jsonl") and not entry.is_dir(follow_symlinks=False)
            else:
                wanted = entry.is_dir()  # true of a link to a folder too
        except OSError:
            skipped["unreadable"] += 1
            continue
        if wanted and link:
            skipped["links"] += 1
        elif wanted:
            yield entry.path

def thread_names(home):
    names = {}
    path = os.path.join(home, "session_index.jsonl")
    if os.path.islink(path):
        skipped["links"] += 1
    elif os.path.lexists(path):
        try:
            handle, _ = opened(path)
            with handle:
                # One bounded line at a time; the rest of an over-long one is passed over.
                middle = False
                for line in iter(lambda: handle.readline(LINE), b""):
                    for rec in [] if middle else records(line):
                        if isinstance(rec.get("id"), str) and UUID.match(rec["id"]) and word(rec.get("thread_name")):
                            names[rec["id"]] = word(rec["thread_name"])
                    middle = not line.endswith(b"\n")
        except OSError:
            skipped["unreadable"] += 1
    return names

def main():
    found = {}

    def add(path, profile, reader):
        try:
            handle, info = opened(path)
            with handle:
                row = reader(handle, info, path)
        except Exception:
            skipped["unreadable"] += 1
            return
        if row:
            row.update(profile=profile, size=info.st_size)
            key = (row["agent"], row["id"])
            if key not in found or row["ended"] > found[key]["ended"]:
                found[key] = row

    for profile, home in profiles(".claude*"):
        for top in root(home, "projects"):
            for project in inside(top):
                for path in inside(project, files=True):
                    add(path, profile, claude_session)
    for profile, home in profiles(".codex*"):
        dated = root(home, "sessions")
        archived = root(home, "archived_sessions")
        if not dated and not archived:
            continue
        names = thread_names(home)
        reader = lambda handle, info, path: codex_session(handle, info, names)
        for top in dated:
            for year in inside(top):
                for month in inside(year):
                    for day in inside(month):
                        for path in inside(day, files=True):
                            add(path, profile, reader)
        for top in archived:
            for path in inside(top, files=True):
                add(path, profile, reader)

    newest = sorted(found.values(), key=lambda r: r["ended"], reverse=True)
    # Interactive sessions are taken first, so automated runs never push them out.
    order = [r for r in newest if not r["auto"]] + [r for r in newest if r["auto"]]
    there = {}
    picked = []
    used = 0
    for row in order[:MOST]:
        # A removed worktree is common; a resume line into it would fail at the cd.
        folder = row["resume_cwd"]
        if folder and folder not in there:
            there[folder] = os.path.isdir(folder)
        row["gone"] = bool(folder) and not there[folder]
        if row["gone"]:
            row["resume_cwd"] = ""
        text = json.dumps(row, separators=(",", ":"))  # ASCII, so its length is its bytes
        if used + len(text) + 1 > BUDGET:
            break
        used += len(text) + 1
        picked.append((row["ended"], text))
    picked.sort(key=lambda p: p[0], reverse=True)
    counts = json.dumps({"left_out": len(found) - len(picked), "unreadable": skipped["unreadable"], "links": skipped["links"]})
    sys.stdout.write('{"sessions":[' + ",".join(text for _, text in picked) + "]," + counts[1:])

main()
`;

// Rows drawn at once.
export const PAGE = 100;

// What exec gave back, or a throw saying why the helper did not run.
export function parseScan(result) {
  if (result.code !== 0) throw new Error(String(result.stderr).trim().split("\n").pop() || `python3 ended with ${result.code}`);
  const doc = JSON.parse(result.stdout);
  return { sessions: doc.sessions ?? [], leftOut: doc.left_out ?? 0, unreadable: doc.unreadable ?? 0, links: doc.links ?? 0 };
}
