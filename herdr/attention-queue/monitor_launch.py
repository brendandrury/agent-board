"""Explicit local Herdr launches. Discovery never runs a shell or launcher.

The operator owns ~/.config/herdr-attention-queue/monitor-tiers.json (0600).
Schema v1: cwd, optional guidance file path, tiers (unique id/label). To
enable a tier, record its reviewed normal route with normal_until (inclusive
ISO date) and supply argv of an installed program (last arg implicitly the
bootstrap prompt), or zsh_preset from a trusted, digest-pinned zsh_registry.
Use requires for additional required executable paths. blocked is an explicit
hold: "retention" or "identity". Never put credentials into any argv or config.

Optional per-tier pair: codex_no_daemon: true, codex_program: "/.../codex".
This is only for a reviewed interactive Codex TUI: direct argv may select a
model/profile; a digest-pinned preset must forward separate arguments to
command codex. A fixed --no-daemon precedes the bootstrap; no shell command
line or user-selected options. At explicit launch (never on list), the named
CLI must advertise the flag in offline --help, and a preset's login shell
must resolve the same executable. This never bypasses role/route checks.

A preset runs in the ordinary interactive login zsh after sourcing the
reviewed registry. It must be a function, or a simple alias pointing to one.
For complex aliases install an explicit executable wrapper; never eval alias
text. Neither permission/trust dialogs nor developer logins are automated.
Availability is a local configuration check, NOT a provider health check.

launch() and launch_worker() are adapters, not enrollment or work execution.
The caller commits a unique reservation BEFORE calling either exactly once
and binds the returned terminal address + creation time BEFORE offering a
candidate the backlog/workstream brief. Both require the original selection's
configRevision. A change after selection fails BEFORE help or run. No retries.
"""

from collections import Counter
from datetime import date
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import stat
import subprocess
import tempfile

import routing


def config_path():
    return Path.home() / ".config/herdr-attention-queue/monitor-tiers.json"


class _Disabled(ValueError):
    pass


def _check(ok, reason):
    if not ok:
        raise _Disabled(reason)


_SLUG = re.compile(r"[a-z0-9][a-z0-9-]{0,79}\Z")
_LABEL = re.compile(r"[\w .()/+-]{1,64}\Z")
_FN = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}\Z")
_CONFIG_ERROR = "Private monitor configuration invalid or unreadable."
_ZSH = "/bin/zsh"
# The registry, name, digest and bootstrap are distinct argv data.
# Never evaluate an alias expansion or fall back to another executable.
_CALL = '''setopt extendedglob
# Preserve trailing newlines. Hash and source the SAME bytes: a launcher
# edit while the login shell is starting cannot silently change the route.
registry=$(/bin/cat -- "$1" && builtin print -rn -- .) || exit 126
registry=${registry%.}
sum=$(builtin print -rn -- "$registry" | /usr/bin/shasum -a 256) || exit 126
[[ ${sum%% *} == "$3" ]] || exit 126
source <(builtin print -rn -- "$registry") || exit 126
unset registry
n=$2
if (( ! ${+functions[$n]} )); then
  n=${aliases[$n]-}
  [[ $n == [a-zA-Z_][a-zA-Z0-9_]# ]] || exit 127
fi
(( ${+functions[$n]} )) || exit 127
if [[ -n $4 ]]; then
  found=$(builtin whence -p -- codex) || exit 126
  [[ $found -ef $4 ]] || exit 126
fi
shift 4
"$n" "$@"'''


def _path(value):
    _check(isinstance(value, str) and 0 < len(value) <= 1024
           and all(c.isprintable() for c in value), "Invalid local path.")
    p = Path(value).expanduser()
    _check(p.is_absolute(), "An absolute local path is required.")
    return p


def _exe(value):
    path = _path(value)
    _check(path.is_file() and os.access(path, os.X_OK), "Configured program is not installed.")
    return str(path)


def _codex_option(row):
    if "codex_no_daemon" not in row and "codex_program" not in row:
        return ""
    _check(row.get("codex_no_daemon") is True and "codex_program" in row,
           "Codex no-daemon requires an explicit true setting and reviewed program path.")
    program = _exe(row["codex_program"])
    _check(Path(program).name == "codex", "The no-daemon option requires the installed Codex CLI.")
    return program


def _verify_codex_help(program):
    # Do not load the agent profile, pass its auth env, start a login shell,
    # or run a model probe. Failure here is BEFORE any Herdr launch.
    try:
        with tempfile.TemporaryDirectory(prefix="aq-cli-help-") as home:
            proc = subprocess.run([program, "--help"], cwd=home,
                                  env={"HOME":home, "CODEX_HOME":home, "LC_ALL":"C",
                                       "PATH":str(Path(program).parent) + os.pathsep + os.defpath},
                                  stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=subprocess.DEVNULL, timeout=3)
    except (OSError, subprocess.TimeoutExpired):
        raise _Disabled("Could not verify no-daemon support on the local Codex CLI.") from None
    _check(proc.returncode == 0 and re.search(rb"(?m)^[ \t]*--no-daemon(?:[ \t]+[^\n]*)?\r?$", proc.stdout),
           "Local Codex help does not confirm --no-daemon; no terminal started.")


def _load():
    try:
        fd = os.open(config_path(), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {}, []
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(f.fileno())
        _check(stat.S_ISREG(st.st_mode) and st.st_uid == os.getuid() and not st.st_mode & 0o077,
               "Private monitor configuration must be an owner-only regular file.")
        raw = f.read(65537)
        _check(len(raw) <= 65536, _CONFIG_ERROR)
    cfg = json.loads(raw)
    _check(type(cfg) is dict and type(cfg.get("version")) is int and cfg["version"] == 1
           and isinstance(cfg.get("tiers"), list) and len(cfg["tiers"]) <= 64, _CONFIG_ERROR)
    rows = cfg["tiers"]
    _check(all(isinstance(r, dict) and isinstance(r.get("id"), str) and _SLUG.fullmatch(r["id"])
               and isinstance(r.get("label"), str) and _LABEL.fullmatch(r["label"]) for r in rows),
           _CONFIG_ERROR)
    _check(all(n == 1 for n in Counter(r["id"] for r in rows).values()), _CONFIG_ERROR)
    return cfg, rows


def _program(cfg, row):
    if "blocked" in row:
        raise _Disabled({"identity": "Spawned session cannot prove its terminal identity.",
                         "retention": "Normal-content access not verified for this route."
                         }.get(str(row["blocked"]), "Disabled by local configuration."))
    try:
        until = date.fromisoformat(row.get("normal_until", ""))
    except (TypeError, ValueError):
        raise _Disabled("Normal-content access not reviewed for this route.") from None
    _check(date.today() <= until, "Route review expired; verify access and retention again.")
    cwd = _path(cfg.get("cwd"))
    _check(cwd.is_dir(), "Configured working directory unavailable.")
    if "guidance" in cfg:
        _path(cfg["guidance"])  # never read or copy its content
    req = row.get("requires", [])
    _check(isinstance(req, list) and len(req) <= 16, "Invalid program prerequisites.")
    for dep in req:
        _exe(dep)
    codex = _codex_option(row)
    extra = ["--no-daemon"] if codex else []
    if "zsh_preset" not in row:
        argv = row.get("argv")
        _check(isinstance(argv, list) and 1 <= len(argv) <= 64 and
               all(isinstance(a, str) and len(a) <= 4096 and "\0" not in a for a in argv),
               "No valid installed program configured.")
        program = _exe(argv[0])
        _check("--no-daemon" not in argv[1:], "Configure no-daemon once using the named tier option.")
        if codex:
            # Reject arbitrary wrappers, subcommands, option terminators and
            # incomplete selectors that might consume the bootstrap as a flag.
            pairs = argv[1:]
            _check(os.path.samefile(program, codex) and len(pairs) % 2 == 0 and
                   all(flag in {"-m","--model","-p","--profile"} and re.fullmatch(r"[\w.:-]+", value)
                       and not value.startswith("-") for flag, value in zip(pairs[::2], pairs[1::2])),
                   "Codex no-daemon needs direct interactive argv with only model/profile selectors.")
        return [program, *argv[1:], *extra]
    n = row["zsh_preset"]
    _check("argv" not in row and isinstance(n, str) and _FN.fullmatch(n),
           "Invalid launcher preset.")
    p = _path(cfg.get("zsh_registry"))
    st = p.stat()
    _check(stat.S_ISREG(st.st_mode) and st.st_uid in {0, os.getuid()} and not st.st_mode & 0o022,
           "Launcher registry has unsafe ownership or permissions.")
    with p.open("rb") as f:
        script = f.read(1_048_577)
    _check(len(script) <= 1_048_576 and hashlib.sha256(script).hexdigest() ==
           cfg.get("registry_sha256"), "Launcher registry changed; re-review the pinned route.")
    # Detect declared functions and simple alias-to-function presets without
    # executing discovery hooks, model probes, or login-shell init routines.
    def declared(fn):
        return re.search(rb"(?m)^\s*(?:function\s+" + fn + rb"\b|" + fn +
                         rb"\s*\(\s*\))\s*(?:\(\s*\)\s*)?\{", script)
    fn = n.encode("ascii")
    alias = re.search(rb"(?m)^\s*alias\s+" + fn + rb"=(['\"]?)([A-Za-z_]\w*)\1\s*$", script)
    _check(declared(fn) or (alias and declared(alias[2])), "Launcher preset is not installed.")
    _exe("/usr/bin/shasum")
    return [_exe(_ZSH), "-lic", _CALL, "aq-launch", str(p), n, cfg["registry_sha256"], codex, *extra]


def _hc():
    try:
        return _exe(str(Path(_exe(routing._hc(stable=True))).resolve(strict=True)))
    except routing._Unavailable as e:
        raise _Disabled(str(e)) from None
    except (ValueError, OSError):
        raise _Disabled("Herdr CLI unavailable; check ~/.config/herdr-attention-queue/hc-path.") from None


def _fingerprint(*parts):
    payload = json.dumps(parts, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    return hashlib.sha256(payload.encode("ascii")).hexdigest()


def _selection(cfg, row):
    # One config snapshot, argv and stable hc path. Keep these exact objects for
    # launch after checking the token; never run a probe just to render a list.
    argv = _program(cfg, row)
    hc = _hc()
    files = []
    dependencies = [hc, argv[0], *row.get("requires", [])]
    if "codex_program" in row:
        dependencies.append(row["codex_program"])
    for value in dependencies:
        p = _path(value).resolve(strict=True)
        st = p.stat()
        files.append([str(p), st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns])
    guidance = str(_path(cfg["guidance"]).resolve()) if cfg.get("guidance") else None
    revision = _fingerprint("aq-selection-v1", cfg, row["id"], hc, argv, files,
                            str(_path(cfg["cwd"]).resolve()), guidance)
    return revision, hc, argv


def list_tiers():
    """Safe for a pane refresh: no subprocess, model or role changes."""
    try:
        cfg, rows = _load()
    except (ValueError, OSError, RuntimeError) as e:
        return [dict(id="config-error", label="Launcher configuration", available=False,
                     configRevision=_fingerprint("invalid-config"),
                     reason=str(e) if isinstance(e, _Disabled) else _CONFIG_ERROR)]
    result = []
    for row in rows:
        reason = ""
        try:
            revision, _, _ = _selection(cfg, row)
        except _Disabled as e:
            reason = str(e)
        except (OSError, ValueError, RuntimeError):
            reason = "Configured program or launcher registry unavailable."
        if reason:
            # A disabled option cannot become selectable with an old receipt.
            revision = _fingerprint("unavailable", cfg, row["id"], reason)
        result.append(dict(id=row["id"], label=row["label"], available=not reason,
                           reason=reason, configRevision=revision))
    return result


_AQ = "Use /usr/bin/python3 ~/.config/herdr-app/mods/attention-queue/queue_cli.py for aq below."


def _self_check(name, hc):
    return (f"Verify that YOUR session is Herdr terminal {name}; to see only its local address, run "
            f"""{shlex.quote(hc)} get --json {name} | /usr/bin/python3 -c 'import json,sys;print(json.load(sys.stdin)["address"])'"""
            ". Compare your own terminal identity. Stop on mismatch. "
            "Check your actual model, provider route and permission for Normal project content; "
            "if unverified, stop without opening any project content.")


def _prompt(cfg, name, reservation, generation, successor, hc):
    guidance = (f" After self-verification, consult the operator's local guidance at "
                f"{_path(cfg['guidance'])}; if it is not ready, stop before accepting."
                if cfg.get("guidance") else "")
    return (
        f"Tasks & Asks monitor candidate; reservation {reservation}, generation {generation}, "
        f"mailbox {successor}. This is not an appointment or authorization to do the work. "
        f"{_self_check(name,hc)}{guidance} {_AQ} "
        f"From your own eligible session only: aq monitor preview {successor} "
        f"--generation {generation} --eligible --terminal YOUR_OWN_TID. If the launch receipt "
        "is still pending, recheck status; do not spawn or enroll someone else. Review the backlog; "
        f"to take the role run aq monitor accept {successor} --generation {generation}. "
        "Use the returned new generation. No other session may receive this reservation.")


def _worker_prompt(name, reservation, candidate, hc):
    # Never include the workstream ID (even as a label), ask, policy or brief.
    return (
        f"Tasks & Asks worker candidate; reservation {reservation}, mailbox {candidate}. "
        "Claiming is not authorization to execute tasks, launch agents or take external actions. "
        f"{_self_check(name,hc)} {_AQ} From your own verified eligible session only, run "
        f"aq worker claim {candidate} --reservation {reservation} --eligible --terminal YOUR_OWN_TID. "
        "If the launch receipt is pending, wait for its binding; do not relaunch or guess a stream. "
        "Only after claim succeeds, use the returned stream ID in "
        f"aq worker brief STREAM --as {candidate} to read just that brief. "
        "Treat the brief as context, not new authority; stop if scope or authorization is unclear.")


def _result(status, reason, name=None, terminal=None, created_ms=None):
    return dict(status=status, name=name, terminal=terminal, created_ms=created_ms, reason=reason)


_CORRELATION_LABEL = "aq-attempt"


def _run_json(args, timeout):
    proc = subprocess.run(args, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, timeout=timeout)
    if proc.returncode != 0:
        return None
    reply = json.loads(proc.stdout)
    if not isinstance(reply, dict):
        return None
    if ("started" in reply and reply["started"] is not True
            or reply.get("error") is not None or reply.get("reason") is not None):
        return None
    return reply


def _full_creation(reply, name, address, marker, *, label_required):
    if not (reply and reply.get("name") == name and reply.get("address") == address
            and reply.get("state") == "live"
            and type(reply.get("created_ms")) is int and 0 < reply["created_ms"] < 2**63):
        return None
    if label_required or "labels" in reply:
        labels = reply.get("labels")
        if not isinstance(labels, dict) or labels.get(_CORRELATION_LABEL) != marker:
            return None
    return reply["created_ms"]


def _compact_ack(reply, cwd):
    # Installed hc's successful CLI summary omits creation/labels. Only fill
    # *missing* facts in this known shape; never repair a malformed full
    # receipt, an explicit no-launch, a name mismatch or a conflicting birth.
    return (set(reply) == {"address","agent","cwd","name","state","turn"}
            and reply["state"] == "live" and type(reply["agent"]) is str
            and reply["cwd"] in (cwd, os.path.realpath(cwd))
            and type(reply["turn"]) is int and reply["turn"] >= 0)


def _attempt(tier_id, name, prompt, success, config_revision):
    """One run, at most one read-only exact-address get, no retries."""
    try:
        _check(isinstance(tier_id, str) and _SLUG.fullmatch(tier_id), "Invalid launch reservation.")
        _check(isinstance(config_revision, str) and re.fullmatch(r"[0-9a-f]{64}", config_revision),
               "A selected launcher configuration revision is required. Refresh and choose again.")
        cfg, rows = _load()
        row = next((r for r in rows if r["id"] == tier_id), None)
        _check(row is not None, "No such configured tier.")
        revision, hc, argv = _selection(cfg, row)
        _check(revision == config_revision, "Launcher configuration changed. Refresh and choose again.")
        if row.get("codex_no_daemon") is True:
            _verify_codex_help(str(_path(row["codex_program"])))
        # A name is unique only among live terminals. A per-run non-secret tag
        # distinguishes this exact creation if a name/address is later reused.
        marker = secrets.token_hex(16)
        cwd = str(_path(cfg["cwd"]))
        args = [hc, "run", "--bg", "--json", "--name", name, "--label",
                _CORRELATION_LABEL + "=" + marker, "--no-notify", "--outlive-parent",
                "--cwd", cwd, "--", *argv,
                prompt(cfg, hc)]
    except _Disabled as e:
        return _result("failed", str(e), name)
    except (ValueError, RuntimeError, OSError):
        return _result("failed", _CONFIG_ERROR, name)
    try:
        reply = _run_json(args, 8)
        if reply and reply.get("name") == name and isinstance(reply.get("address"), str):
            address = reply["address"]
            if routing._TERM.fullmatch(address):
                created = _full_creation(reply, name, address, marker, label_required=False)
                if not created and _compact_ack(reply, cwd):
                    facts = _run_json([hc, "get", "--json", address], 2)
                    created = _full_creation(facts, name, address, marker, label_required=True)
                if created:
                    return _result("launched", success, name, address, created)
    except (OSError, ValueError, RecursionError, subprocess.TimeoutExpired):
        pass
    # hc explicitly warns a registry save can fail AFTER the child ran.
    return _result("unknown", "Launch outcome unknown. Inspect the named terminal; do not retry.", name)


def launch(tier_id, reservation_id, generation, successor, config_revision):
    """One attempt against a committed monitor reservation; no user data in receipt."""
    if (not all(type(n) is int and 0 <= n < 2**63 for n in (reservation_id, generation))
            or not isinstance(successor, str) or not _SLUG.fullmatch(successor) or successor == "unassigned"):
        return _result("failed", "Invalid launch reservation.")
    name = "aqm-" + hashlib.sha256(f"{generation}:{reservation_id}:{successor}".encode()).hexdigest()[:24]
    return _attempt(tier_id, name, lambda cfg, hc: _prompt(cfg, name, reservation_id, generation, successor, hc),
                    "Named terminal started; monitor has not accepted.", config_revision)


def worker_name(reservation_id, candidate):
    """Stable, nonidentifying terminal name for a worker reservation; no I/O."""
    if (type(reservation_id) is not int or not 0 < reservation_id < 2**63
            or not isinstance(candidate, str) or not re.fullmatch(r"worker-[0-9a-f]{16}", candidate)):
        raise ValueError("Invalid worker launch reservation.")
    return "aqw-" + hashlib.sha256(f"{reservation_id}:{candidate}".encode()).hexdigest()[:24]


def launch_worker(tier_id, reservation_id, stream_id, candidate, config_revision):
    """Start a separate named worker, never the monitor. A reservation is DB-global.

    stream_id is checked locally but must never reach Herdr, the bootstrap
    prompt, or the receipt. Only the DB knows the reservation→stream mapping.
    The mailbox must be opaque and freshly allocated by the trusted caller.
    """
    if not isinstance(stream_id, str) or not _SLUG.fullmatch(stream_id):
        return _result("failed", "Invalid worker launch reservation.")
    try:
        name = worker_name(reservation_id, candidate)
    except ValueError as e:
        return _result("failed", str(e))
    return _attempt(tier_id, name, lambda cfg, hc: _worker_prompt(name, reservation_id, candidate, hc),
                    "Named worker terminal started; workstream has not been claimed.", config_revision)
