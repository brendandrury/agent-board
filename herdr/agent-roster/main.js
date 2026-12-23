// Agent roster: every live terminal on one dense line, needs-you first, and a detail
// view for the selected one.
//   name | model | role | task | status | for | address
// The name, model, role and task labels (`hc label <t> role=reviewer`) win; an unset
// one falls back to what Herdr already knows. Selecting a row shows what that session
// is doing: the agent board's filing for it, else its recap on screen, else its status
// message, else its title. The detail sits beside the list when the view is wide and
// under the selected row when it is not. "Expand all" puts a short form under every
// row. Rows keep their height throughout. "Hide Done" takes the done rows off the list,
// except any marked as waiting on you.
//
// "Show ended" adds the finished terminals Herdr still remembers, below the live ones.
// "History" switches to every Claude Code and Codex session on disk, including ones Herdr
// has forgotten (history.js), in pages, with the line that resumes each one.
//
// It reads and shows. It reaches no network, types into no terminal and sets no label
// itself. It runs two things, both read-only: `hc ls --all` and `hc get` while ended
// terminals are shown, and a python3 helper when History is opened or refreshed. Outside
// its folder it reads the claimed-names file, the agent board's sessions file, the
// selected terminal's screen and, through the helper, the session folders. Its buttons run
// Herdr commands (pane.focus, terminal.peek, terminal.pin) and one writes the clipboard.
// It does not publish an agent order: the Agents panel keeps that. The one thing it keeps
// is whether "Expand all" is on, whether done rows are hidden and whether ended ones are
// shown, in Herdr's shared state.
// Titles can be sensitive: History shows them as the client wrote them, and one can quote
// the conversation.
// Opens as a popup (`mod.open`) or as a pane (`pane.split {mod}`, `tab.new {mod}`).

import { View, div } from "gpui-kit";
import { v_flex, h_flex, InputState, Input, ScrollHandle } from "gpui-base";
import * as fs from "fs/promises";
import { agents, terminals, panes, spaces, focused, run, theme, settings, props, shared, setShared, closeOverlay, nextCommand, readTextFile, terminalRows, home, checking, hc, exec } from "herdr";
import { SCAN_PY, parseScan, PAGE } from "./history.js";

// With no task label, the task column shows the terminal's own title, dimmer.
const TITLE_AS_TASK = true;
// Optional: a Markdown table of nicknames by model, under the home folder: "| Ada | Opus 4.5 | ... |".
// Missing is fine; the name column then falls back to the terminal name or address.
const NAMES_FILE = "agent-names/claimed-names.md";
// The agent board's record of every session, under the home folder, and how often to reread it.
const BOARD_FILE = ".local/share/agent-board/sessions.json";
const BOARD_EVERY = 5 * 60000;
// At least this wide (px at zoom 1) the detail sits beside the list; narrower, under the row.
const WIDE = 1000;
const ROW = 20;
// Whether every row is open, as a shared value: every copy of the roster follows it,
// it outlasts a restart, and `herdr-app check` keeps shared values in memory only.
const EXPANDED = "agent-roster.expanded";
// Whether "Hide Done" is on, shared the same way.
const HIDE_DONE = "agent-roster.hideDone";
// Whether "Show ended" is on, shared the same way.
const SHOW_ENDED = "agent-roster.showEnded";
// How old a history listing may be before opening History reads the folders again.
const HISTORY_STALE = 2 * 60000;

// Sort order, most urgent first; a terminal that reports no status comes last.
const RANK = { blocked: 0, working: 1, done: 2, idle: 3 };
// "ended" is a finished terminal. "done" is a live agent waiting to be looked at.
const WORD = { blocked: "needs you", working: "working", done: "done", idle: "idle", ended: "ended" };

const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1).toLowerCase();
const text = (v) => (typeof v === "string" ? v.trim() : "");

// "us.anthropic.claude-fable-5-2" -> "Fable 5.2", "gpt-6.3-astra" -> "Astra 6.3",
// "claude-opus-4-5-20251101-v1:0" -> "Opus 4.5"; anything else as written.
function modelLabel(id) {
  const s = String(id).trim();
  let m = /claude-([a-z]+)-(\d+)(?:-(\d{1,2}))?(?!\d)/i.exec(s);
  if (m) return `${cap(m[1])} ${m[2]}${m[3] ? `.${m[3]}` : ""}`;
  m = /claude-(\d+)(?:-(\d{1,2}))?-([a-z]+)/i.exec(s);
  if (m) return `${cap(m[3])} ${m[1]}${m[2] ? `.${m[2]}` : ""}`;
  m = /gpt-(\d+(?:\.\d+)?)-([a-z]+)/i.exec(s);
  if (m) return `${cap(m[2])} ${m[1]}`;
  return s.split("/").pop();
}

// Whether a command line starts Codex: "codex", or "node .../codex.js".
const isCodex = (args) => Array.isArray(args) && args.slice(0, 2).some((a) => /(?:^|[\/\\])codex(?:\.js|\.exe)?$/.test(String(a)));

// The value of --model in a command line, or null. Codex also takes -m, which means
// something else to other programs ("python -m pytest"), so it counts only for Codex.
function modelFlag(args, codex = isCodex(args)) {
  if (!Array.isArray(args)) return null;
  for (let i = 0; i < args.length; i++) {
    const a = args[i];
    if (typeof a !== "string") continue;
    if (a.startsWith("--model=")) return a.slice(8);
    // The next word is the model, unless there is none or it is another flag.
    const next = args[i + 1];
    if ((a === "--model" || (codex && a === "-m")) && typeof next === "string" && !next.startsWith("-")) return next;
  }
  return null;
}

function parseJson(s) {
  try { return JSON.parse(s); } catch { return null; }
}

// The names table as { "opus 4.5": "Ada" }.
function parseNames(md) {
  const names = {};
  for (const line of String(md).split("\n")) {
    const m = /^\|\s*([^|]+?)\s*\|\s*([^|]+?)\s*\|/.exec(line);
    if (m && !/^-+$/.test(m[1]) && m[1] !== "Name") names[m[2].toLowerCase()] = m[1];
  }
  return names;
}

// The last part of a path, lowercased: "/Users/kim/Api/" -> "api".
const leaf = (path) => String(path ?? "").replace(/[\/\\]+$/, "").split(/[\/\\]/).pop().toLowerCase();
const tilde = (path, homeDir) => (path === homeDir ? "~" : homeDir && path.startsWith(`${homeDir}/`) ? `~${path.slice(homeDir.length)}` : path);

// A terminal title that says what the work is, or "": drops the status glyph agents
// put in front, and titles that are only a folder, user@host or the program's name.
function telling(title, t, homeDir) {
  let s = String(title ?? "").replace(/^(?:\[ [!.] \] |[^\p{L}\p{N}\p{Ps}\p{Pi}"'~\/])+/u, "").trim();
  // Codex ends its title with " | <folder>"; at home that folder is the user's name.
  const cut = /^(.*\S)\s+\|\s+([^|]+)$/.exec(s);
  if (cut && [t.cwd, t.foreground?.cwd, homeDir].some((p) => p && leaf(p) === cut[2].trim().toLowerCase())) s = cut[1];
  if (!s || s === t.address || s === t.name) return "";
  if (/^[~\/]|^[A-Za-z]:\\|^[\w.-]+@[\w.-]+/.test(s)) return "";
  const low = s.toLowerCase();
  if ([t.program?.name, t.program?.key, t.foreground?.name].some((p) => p && String(p).toLowerCase() === low)) return "";
  return s;
}

function ago(ms) {
  const m = Math.floor(ms / 60000);
  if (m < 1) return "<1m";
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  return h < 24 ? `${h}h` : `${Math.floor(h / 24)}d`;
}

// "12/17", or "today 10:02" for a time on this day.
function when(ms, now) {
  const d = new Date(ms);
  const n = new Date(now);
  const today = d.getFullYear() === n.getFullYear() && d.getMonth() === n.getMonth() && d.getDate() === n.getDate();
  return today ? `today ${d.getHours()}:${String(d.getMinutes()).padStart(2, "0")}` : `${d.getMonth() + 1}/${d.getDate()}`;
}

// Addresses count past nine in letters (t19, t1a, t1b): the shorter one is older,
// then digit by digit. This machine's come before "vps/t3".
function byAddress(x, y) {
  const split = (a) => { const i = a.lastIndexOf("/") + 1; return [a.slice(0, i), a.slice(i)]; };
  const cmp = (p, q) => (p < q ? -1 : p > q ? 1 : 0);
  const [mx, ix] = split(x);
  const [my, iy] = split(y);
  return cmp(mx, my) || ix.length - iy.length || cmp(ix, iy);
}

const quote = (s) => (/^[\w@%+=:,.\/-]+$/.test(s) ? s : `'${String(s).replace(/'/g, "'\\''")}'`);

// The line that resumes a Claude Code session by hand, or "". Only for a session whose
// id and folder the revive hook put in labels. It's the plain `claude --resume` that
// agent-board's own Resume uses. Claude looks a session up by its folder, so with no
// folder there is no line rather than one that fails wherever you happen to run it.
function resumeCommand(L) {
  const id = L["revive.session"] ?? "";
  const dir = L["revive.cwd"];
  if (L["revive.agent"] !== "claude" || !/^[0-9a-f-]{36}$/i.test(id) || !dir) return "";
  return `cd ${quote(dir)} && claude --resume ${id}`;
}

// Why a session found on disk gets no resume line although its folder was recorded, or "".
// The line has to cd into an absolute folder, and the profile has to be one folder name
// directly under home.
function historyBlocked(s) {
  if (!s.resume_cwd) return "";
  if (!s.resume_cwd.startsWith("/")) return "its recorded folder isn't an absolute path";
  if (!/^\.(claude|codex)[^\/\x00-\x1f\x7f]*$/.test(s.profile ?? "")) return "its profile folder can't be named safely";
  return "";
}

// The line that resumes a session found on disk, or "". It always names the profile the
// session was recorded under, so an exported CLAUDE_CONFIG_DIR or CODEX_HOME can't send it
// to another one: the default folder unsets the variable, any other folder sets it.
function historyResume(s) {
  if (!s.resume_cwd || historyBlocked(s)) return "";
  const codex = s.agent === "codex";
  const name = codex ? "CODEX_HOME" : "CLAUDE_CONFIG_DIR";
  const env = s.profile === (codex ? ".codex" : ".claude") ? `env -u ${name} ` : `${name}=${quote(`${home()}/${s.profile}`)} `;
  return `cd ${quote(s.resume_cwd)} && ${env}${codex ? "codex resume" : "claude --resume"} ${s.id}`;
}

const SESSION_ID = /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/i;

// The session ids open in a live terminal, as id -> address. The revive hook's label says
// what a terminal has now; "resume <id>" on its command line only what it was started with,
// so that counts when there is no label.
function openSessions(list) {
  const open = new Map();
  for (const t of list) {
    if (t.state !== "live") continue;
    const argv = Array.isArray(t.foreground?.argv) ? t.foreground.argv : [];
    const at = argv.findIndex((a) => a === "resume" || a === "--resume");
    const id = [t.labels?.["revive.session"], at >= 0 ? argv[at + 1] : null].find((v) => SESSION_ID.test(v ?? ""));
    if (id) open.set(id, t.address);
  }
  return open;
}

// What an ended row needs from `hc get`. The record also holds the command line (which can
// hold a prompt), the screen and the status message; none of that is kept.
function endedRecord(t) {
  const L = t.labels ?? {};
  const model = L.model || modelFlag(parseJson(L["revive.flags"]), L["revive.agent"] === "codex") || modelFlag(t.argv);
  const labels = Object.fromEntries(["name", "role", "task", "where", "revive.agent", "revive.session", "revive.cwd"].filter((k) => typeof L[k] === "string").map((k) => [k, L[k]]));
  const { address, state, name, title, cwd, parent, reason, exit_code, signal, created_ms, finished_ms } = t;
  return { address, state, name, title, cwd, parent, reason, exit_code, signal, created_ms, finished_ms, labels: model ? { ...labels, model } : labels };
}

// The board's sessions file as session id -> what the detail shows. A session the
// board has not filed still has a folder, a branch and PRs.
function boardIndex(doc) {
  const index = new Map();
  const sessions = doc && typeof doc.sessions === "object" && doc.sessions ? doc.sessions : {};
  for (const id of Object.keys(sessions)) {
    const s = sessions[id] ?? {};
    const f = s.filing && typeof s.filing === "object" ? s.filing : {};
    const prs = [...Object.keys(s.prs && typeof s.prs === "object" ? s.prs : {}), ...(Array.isArray(f.pr_numbers) ? f.pr_numbers.map(String) : [])];
    index.set(id, {
      summary: text(f.summary),
      next: text(f.next_step),
      workstream: text(f.workstream),
      status: text(f.status),
      awaiting: f.awaiting_user === true,
      filed: Date.parse(f.filed_at) || 0,
      prs: [...new Set(prs)].sort((a, b) => a - b),
      branch: text(s.branch),
      cwd: text(s.cwd),
    });
  }
  return index;
}

// A terminal's rows as lines of text, a soft-wrapped row joined to the next.
function screenLines(rows) {
  const lines = [];
  let open = false;
  for (const row of rows ?? []) {
    const s = (row.cells ?? []).map((c) => c.text || " ").join("");
    if (open) lines[lines.length - 1] += s;
    else lines.push(s);
    open = Boolean(row.wrapped);
  }
  return lines.map((l) => l.replace(/\s+$/, ""));
}

// The last "※ recap:" paragraph Claude Code printed, or null. `stale` when the
// session has taken another turn since: output, or a prompt other than the input box.
function recapFrom(lines) {
  let at = lines.length - 1;
  while (at >= 0 && !/^\s*\u203b recap:/.test(lines[at])) at--;
  if (at < 0) return null;
  const parts = [lines[at].replace(/^\s*\u203b recap:\s*/, "")];
  let end = at + 1;
  while (end < lines.length && /^\s+\S/.test(lines[end])) parts.push(lines[end++].trim());
  const said = parts.join(" ").replace(/\s*\((?:turn off|disable) recaps in \/config\)\s*$/, "").trim();
  const stale = lines.slice(end).some((l, i, rest) => /^\s*\u23fa/.test(l) || (/^\s*\u276f\s+\S/.test(l) && !/^\s*[\u2500\u2501]{8,}/.test(rest[i - 1] ?? "")));
  return said ? { text: said, stale } : null;
}

// What the session is doing, from the first source that has something, and which
// source that is. A recap from before the latest turn ranks below a live status message.
function about(r, recap, now) {
  const b = r.board;
  if (b?.summary) return { text: b.summary, source: `board, filed ${b.filed ? when(b.filed, now) : "at an unknown time"}${b.filed && r.since > b.filed ? ", before its latest activity" : ""}` };
  if (recap && !recap.stale) return { text: recap.text, source: "recap from the screen" };
  if (r.msg) return { text: r.msg, source: "status message" };
  if (recap) return { text: recap.text, source: "recap from the screen, from before its latest turn" };
  if (r.title) return { text: r.title, source: "title only" };
  return { text: "", source: "no board record, recap, status message or title" };
}

// The labelled lines under the paragraph, each only when there is something to say.
function fieldsOf(r, homeDir) {
  const b = r.board;
  const out = [];
  if (b?.next) out.push(["Next", b.next]);
  if (b?.workstream) out.push(["Workstream", b.workstream]);
  // The board's file can be days old, so what it says carries its date.
  if (b?.status || b?.awaiting) out.push(["Board status", [b.status, b.awaiting ? "waiting on you" : "", b.filed ? `filed ${when(b.filed, Date.now())}` : ""].filter(Boolean).join(", ")]);
  if (r.folder) out.push(["Folder", `${tilde(r.folder, homeDir)}${r.branch ? `, on ${r.branch}` : ""}`]);
  else if (r.branch) out.push(["Branch", r.branch]);
  if (r.prs.length) out.push(["PRs", r.prs.map((n) => `#${n}`).join("  ")]);
  if (r.ended) {
    const e = r.ended;
    out.push(["Ended", [r.since ? when(r.since, Date.now()) : "", e.reason, e.signal ? `signal ${e.signal}` : e.code ? `exit ${e.code}` : ""].filter(Boolean).join(", ")]);
    if (e.started && r.since) out.push(["Ran for", ago(r.since - e.started)]);
    if (r.parent) out.push(["Started by", r.parent]);
  }
  if (r.resume) out.push(["Resume", r.resume]);
  return out;
}

// One row's facts. `t` is a terminals() entry; `agent` and `pane` are its agents()
// and panes() entries when it has them.
function describe(t, { agent: a, pane, names, homeDir, board }) {
  const L = t.labels ?? {};
  const rawModel = L.model || modelFlag(t.foreground?.argv) || modelFlag(parseJson(L["revive.flags"]), L["revive.agent"] === "codex") || modelFlag(t.argv);
  const model = rawModel ? modelLabel(rawModel) : "";
  const persona = names[model.toLowerCase()] ?? "";
  // The label, else Herdr's terminal name, else the name the model's profile claimed, else the address.
  const name = String(L.name || t.name || persona || t.address);
  // agents() has the app's word (done turns idle once looked at); a terminal without
  // a pane has only the program's own. An error needs a person as much as a question.
  const said = a?.status ?? (typeof t.status === "string" ? t.status : t.status?.state) ?? t.report?.state;
  const status = said === "error" ? "blocked" : RANK[said] === undefined ? null : said;
  const title = telling(a?.title ?? t.title, t, homeDir);
  // The board files a session under the id Claude Code gave it, which the revive hook labels.
  const filed = board.get(L["revive.session"]) ?? null;
  const r = {
    address: t.address,
    pane: a?.pane ?? pane?.pane ?? null,
    parent: t.parent ?? null,
    name,
    named: name !== t.address,
    model: model || t.program?.name || t.foreground?.name || "",
    modelKnown: Boolean(model),
    persona: persona.toLowerCase() === name.toLowerCase() ? "" : persona,
    role: String(L.role ?? ""),
    task: String(L.task || (TITLE_AS_TASK ? title : "")),
    taskSet: Boolean(L.task),
    title,
    status,
    // agents() has the time; a terminal with no pane is not in it, so it has none.
    since: a?.since ?? t.status_ms ?? null,
    msg: text(t.report?.msg ?? t.status?.msg),
    board: filed,
    // Blocked now, or the board's last filing says it waits on the person.
    waiting: status === "blocked" ? "now" : filed?.awaiting ? "board" : "",
    folder: text(t.foreground?.cwd) || text(pane?.cwd) || text(t.cwd) || filed?.cwd || "",
    branch: text(pane?.branch) || (filed?.branch && filed.branch !== "HEAD" ? filed.branch : ""),
    prs: filed?.prs ?? [],
    pinned: Boolean(a?.pinned || L["herdr.pinned"]),
    resume: resumeCommand(L),
    // Only Claude Code prints a recap. With nothing to tell the program by, assume it might.
    claude: /claude/i.test(String(a?.app ?? t.report?.app ?? L["revive.agent"] ?? t.program?.key ?? t.foreground?.name ?? "claude")),
  };
  // For the hover: where it sits (space / tab) and what it last said it was doing.
  r.note = [L.where, r.msg, r.waiting === "board" ? `the board has it waiting on you${filed.filed ? ` (filed ${when(filed.filed, Date.now())})` : ""}` : ""].filter(Boolean).join(" \u00b7 ");
  r.hay = [r.name, r.model, persona, r.role, r.task, WORD[status] ?? "no status", status, r.address, L.where, r.waiting ? "waiting you" : ""].filter(Boolean).join(" ").toLowerCase();
  return r;
}

// `herdr-app check` has no live terminals, no board file and no screens, so it would
// only prove the empty view. These make it build every kind of row and detail: a
// session the board filed, one with a recap on screen, one with only a title, a shell.
// A live window never shows them.
const sample = (now) => ({
  ended: [
    { address: "t6", state: "finished", name: "old-worker", cwd: "/home/kim/api", title: "Port the parser", created_ms: now - 7200000, finished_ms: now - 3600000, reason: "killed", exit_code: 0, parent: "t1", labels: { role: "builder", "revive.agent": "claude", "revive.session": "00000000-0000-4000-8000-000000000006", "revive.cwd": "/home/kim/api", "revive.flags": "[\"--model\",\"us.anthropic.claude-opus-5-5\"]" } },
    { address: "t7", state: "finished", cwd: "/home/kim", finished_ms: now - 60000, reason: "exited", exit_code: 1, labels: {} },
  ],
  history: {
    leftOut: 1, unreadable: 1, links: 1,
    sessions: [
      { agent: "claude", profile: ".claude-work", id: "00000000-0000-4000-8000-000000000001", title: "Review the port", cwd: "/home/kim/api", resume_cwd: "/home/kim/api", model: "claude-opus-5-5", branch: "port-loader", auto: false, started: now - 7200000, ended: now - 60000, size: 52000 },
      { agent: "codex", profile: ".codex", id: "00000000-0000-4000-8000-000000000008", title: "", cwd: "", resume_cwd: "", model: "gpt-6.3-astra", branch: "", auto: false, started: now - 90000000, ended: now - 86400000, size: 2400000 },
      { agent: "claude", profile: ".claude", id: "00000000-0000-4000-8000-000000000009", title: "Classify", cwd: "/home/kim", resume_cwd: "/home/kim", model: "claude-haiku-5-5", branch: "", auto: true, started: now - 9000000, ended: now - 8999000, size: 900 },
    ],
  },
  terminals: [
    { address: "t1", state: "live", title: "\u2733 Review the port", foreground: { cwd: "/home/kim/api" }, labels: { name: "Ada", model: "us.anthropic.claude-fable-5-2", role: "reviewer", task: "review the loader port", where: "api / review", "herdr.pinned": "1", "revive.agent": "claude", "revive.session": "00000000-0000-4000-8000-000000000001", "revive.cwd": "/home/kim/my api" }, status: "blocked", report: { msg: "Allow Bash?" } },
    { address: "t2", state: "live", name: "helper", parent: "t1", title: "Fix the failing test | api", cwd: "/home/kim/api", labels: { "revive.flags": "[\"--model\",\"gpt-6.3-astra\"]", where: "~ / 1" }, status: "working" },
    { address: "t3", state: "live", title: "Port the loader", labels: { "revive.flags": "[\"--model\",\"us.anthropic.claude-opus-4-8\"]", "revive.agent": "claude", "revive.session": "00000000-0000-4000-8000-000000000003" }, status: "idle", status_ms: now - 240000 },
    { address: "t4", state: "live", title: "~", labels: {}, argv: ["/bin/zsh", "-l"], program: { key: "shell", name: "zsh" } },
    { address: "t5", state: "finished", labels: {} },
  ],
  agents: [{ address: "t1", pane: "p1", status: "blocked", since: now - 3900000, title: "\u2733 Review the port", pinned: true }],
  panes: [{ pane: "p1", terminal: "t1", cwd: "/home/kim/api", branch: "port-loader" }, { pane: "p4", terminal: "t4" }],
  board: {
    version: 1,
    sessions: {
      "00000000-0000-4000-8000-000000000001": {
        cwd: "/home/kim/api", branch: "port-loader", prs: { 12: "https://example.com/pull/12" },
        filing: { summary: "Ported the loader to the new runtime and opened a pull request. Two tests fail on Windows paths, and the fix needs a decision about the path helper.", next_step: "Decide whether the path helper may change its signature.", workstream: "loader port", status: "waiting", awaiting_user: true, filed_at: "2026-12-17T16:00:00+00:00", pr_numbers: [12, 14] },
      },
      "00000000-0000-4000-8000-000000000003": { cwd: "/home/kim/api", branch: "HEAD", prs: {}, filing: null },
    },
  },
  screens: {
    t3: ["\u23fa Done.", "", "\u203b recap: Ported the loader and ran its tests; two still fail on Windows paths. Next: decide whether to", "  skip them. (turn off recaps in /config)", "", "\u2500".repeat(40), "\u276f ", "\u2500".repeat(40)],
  },
});

export default class Roster extends View {
  init(_props, cx) {
    this.query = "";
    // The selected terminal's address, or null. Wide, the first row stands in for none.
    this.sel = null;
    this.names = {};
    this.board = new Map();
    // Recaps read off screens, by address: { key: the status it was read at, at, value }.
    this.recaps = new Map();
    this.copied = null;
    // "live" or "history". Not kept: the roster opens on what is running now.
    this.mode = "live";
    // Ended terminals as `hc get` gives them; null until asked for.
    this.ended = null;
    this.endedError = null;
    this.endedSeen = new Map();
    this.endedMissed = 0;
    this.loadingEnded = false;
    // What the history helper found, and when.
    this.sessions = null;
    this.history = { leftOut: 0, unreadable: 0, links: 0 };
    this.historyError = null;
    this.reading = false;
    this.readAt = 0;
    this.auto = false;
    this.page = 0;
    this.pageOf = "";
    this.visible = [];
    this.cur = null;
    this.beside = false;
    this.expanded = false;
    this.handle = cx.focus_handle();
    this.scroll = ScrollHandle.new();
    this.input = InputState.new({ placeholder: "Filter: name, model, role, task, status, t7" });
    this.input.on("change", (_e, cx) => {
      // Esc empties the box itself: only typing counts.
      const value = this.input.value();
      if (value === this.query) return;
      this.query = value;
      cx.notify();
    });
    this.input.on("submit", (_e, cx) => this.go(this.target(), cx));
    // The "for" column counts minutes, and a recap shows up on a screen without any
    // word from Herdr; everything else re-renders on Herdr's own changes.
    cx.timer.every(30000, (cx) => {
      cx.notify();
      if (shared(SHOW_ENDED) === true && this.mode === "live") cx.spawn((cx) => this.loadEnded(cx));
    });
    if (shared(SHOW_ENDED) === true) cx.spawn((cx) => this.loadEnded(cx));
    cx.spawn(async (cx) => {
      try {
        const md = await readTextFile(`${home()}/${NAMES_FILE}`);
        if (md) { this.names = parseNames(md); cx.notify(); }
      } catch {}
    });
    cx.spawn((cx) => this.loadBoard(cx));
    cx.timer.every(BOARD_EVERY, (cx) => cx.spawn((cx) => this.loadBoard(cx)));
    if (props()?.overlay) {
      // As a popup it is a switcher: type, arrows, Enter.
      this.input.focus();
      cx.timer.after(600, () => this.input.focus());
    }
    if (checking()) return;
    // pane.go landing on the roster sends "focus"; a key bound to "<mod>.filter" does the same.
    cx.spawn(async (cx) => {
      for (;;) {
        const c = String(await nextCommand());
        const command = c.slice(c.lastIndexOf(".") + 1);
        if (command === "focus" || command === "filter") this.input.focus();
        cx.notify();
      }
    });
  }

  async loadBoard(cx) {
    const path = `${home()}/${BOARD_FILE}`;
    let doc = null;
    try { doc = parseJson(await readTextFile(path)); } catch {}
    // readTextFile stops at 1 MiB, and the file is close to that.
    if (!doc) { try { doc = parseJson(await fs.readFile(path, "utf8")); } catch {} }
    if (!doc) return;
    this.board = boardIndex(doc);
    cx.notify();
  }

  // terminals() has live terminals only (seen in the running app, 2026-12-22), so ended
  // ones are asked of hc. One that has been fetched is not fetched again.
  async loadEnded(cx) {
    if (this.loadingEnded) return;
    this.loadingEnded = true;
    try {
      const listed = await hc(["ls", "--all", "--json"]);
      if (listed.code !== 0) throw new Error(listed.stderr.trim() || "hc ls failed");
      const gone = JSON.parse(listed.stdout).terminals.filter((t) => t.state !== "live");
      const seen = new Map();
      let missed = 0;
      await Promise.all(gone.map(async (row) => {
        const key = JSON.stringify(row);
        let kept = this.endedSeen.get(key);
        if (!kept) {
          try {
            const got = await hc(["get", row.address, "--json"]);
            if (got.code !== 0) throw new Error(got.stderr);
            const full = JSON.parse(got.stdout);
            kept = endedRecord(full.terminal ?? full);
          } catch {
            missed++;
            return;
          }
        }
        seen.set(key, kept);
      }));
      // Hidden while this was being read: keep nothing.
      if (shared(SHOW_ENDED) !== true) return this.dropEnded();
      this.endedSeen = seen;
      this.ended = [...seen.values()];
      this.endedMissed = missed;
      this.endedError = null;
    } catch (e) {
      this.ended = null;
      this.endedError = String(e?.message ?? e);
    } finally {
      this.loadingEnded = false;
      cx.notify();
    }
  }

  dropEnded() {
    this.ended = null;
    this.endedSeen = new Map();
    this.endedMissed = 0;
    this.endedError = null;
  }

  async loadHistory(cx) {
    if (this.reading) return;
    this.reading = true;
    this.historyError = null;
    cx.notify();
    try {
      const got = parseScan(await exec("python3", ["-I", "-c", SCAN_PY], { timeout: 60000 }));
      this.sessions = got.sessions;
      this.history = { leftOut: got.leftOut, unreadable: got.unreadable, links: got.links };
      this.readAt = Date.now();
    } catch (e) {
      this.historyError = String(e?.message ?? e);
    } finally {
      this.reading = false;
      cx.notify();
    }
  }

  setMode(mode, cx) {
    if (mode === this.mode) return;
    this.mode = mode;
    this.sel = null;
    this.page = 0;
    this.scroll.scroll_to_item(0);
    if (mode === "history" && (!this.sessions || Date.now() - this.readAt > HISTORY_STALE)) cx.spawn((cx) => this.loadHistory(cx));
    cx.notify();
  }

  // Ended terminals as rows, the latest to end first.
  endedRows(demo) {
    const live = new Set(terminals().filter((t) => t.state === "live").map((t) => t.address));
    const list = demo ? sample(Date.now()).ended : (this.ended ?? []).filter((t) => !live.has(t.address));
    const homeDir = home();
    return list.map((t) => {
      const r = describe(t, { names: this.names, homeDir, board: this.board });
      r.status = "ended";
      r.since = t.finished_ms ?? null;
      r.waiting = "";
      r.claude = false;
      r.pinned = false;
      r.ended = { reason: String(t.reason ?? ""), code: t.exit_code ?? 0, signal: t.signal ?? null, started: t.created_ms ?? null };
      r.note = [t.labels?.where, "ended"].filter(Boolean).join(" \u00b7 ");
      r.hay = [r.name, r.model, r.role, r.task, r.address, t.labels?.where, "ended finished"].filter(Boolean).join(" ").toLowerCase();
      return r;
    }).sort((x, y) => (y.since ?? 0) - (x.since ?? 0) || byAddress(x.address, y.address));
  }

  // The history page on screen: rows that match, newest first, and the counts around them.
  historyRows(demo) {
    const src = demo ? sample(Date.now()).history.sessions : this.sessions ?? [];
    const open = openSessions(terminals());
    const homeDir = home();
    const now = Date.now();
    const of = `${this.query}|${this.auto}`;
    if (of !== this.pageOf) {
      this.pageOf = of;
      this.page = 0;
    }
    const terms = this.query.toLowerCase().split(/\s+/).filter(Boolean);
    const found = [];
    let hidden = 0;
    let total = 0;
    for (const s of src) {
      const model = s.model ? modelLabel(s.model) : "";
      const profile = s.profile.replace(/^\./, "").replace(/^claude-/, "");
      const folder = tilde(s.cwd, homeDir);
      const hay = `${s.title} ${model} ${folder} ${s.branch} ${profile} ${s.agent} ${s.id}`.toLowerCase();
      const matches = terms.every((q) => hay.includes(q));
      if (s.auto && !this.auto) {
        if (matches) hidden++;
        continue;
      }
      total++;
      if (matches) found.push({ s, model, profile, folder });
    }
    const pages = Math.max(1, Math.ceil(found.length / PAGE));
    this.page = Math.max(0, Math.min(this.page, pages - 1));
    const rows = found.slice(this.page * PAGE, (this.page + 1) * PAGE).map(({ s, model, profile, folder }) => {
      const live = open.get(s.id) ?? null;
      return {
        address: `${s.agent}:${s.profile}:${s.id}`,
        past: true,
        id: s.id,
        name: s.title || "(no title)",
        named: Boolean(s.title),
        agent: s.agent,
        model,
        profile,
        folder,
        branch: s.branch,
        auto: s.auto,
        since: s.ended || null,
        started: s.started || null,
        size: s.size,
        live,
        gone: Boolean(s.gone),
        filed: Boolean(s.resume_cwd),
        // Resuming a session that is open elsewhere would have two agents writing one record.
        resume: live ? "" : historyResume(s),
        resumeWhy: live ? "" : historyBlocked(s),
        // The file's own time, which moves even when the newest record was not sampled.
        recent: !live && now - (s.written ?? s.ended) < 10 * 60000,
      };
    });
    return { rows, hidden, total, matched: found.length, pages };
  }

  rows() {
    let src = { terminals: terminals(), agents: agents(), panes: panes() };
    let board = this.board;
    if (checking() && !src.terminals.length) {
      src = sample(Date.now());
      board = boardIndex(src.board);
    }
    const agentOf = new Map(src.agents.map((a) => [a.address, a]));
    const paneOf = new Map(src.panes.filter((p) => p.terminal).map((p) => [p.terminal, p]));
    const homeDir = home();
    return src.terminals
      .filter((t) => t.state === "live")
      .map((t) => describe(t, { agent: agentOf.get(t.address), pane: paneOf.get(t.address), names: this.names, homeDir, board }))
      .sort((x, y) => (RANK[x.status] ?? 4) - (RANK[y.status] ?? 4) || byAddress(x.address, y.address));
  }

  // The recap on a terminal's screen, from its last 128 rows. A terminal is read when
  // its detail is first drawn and again when its status changes. Two cases are read
  // again every half minute: the selected row, and, for ten minutes, a Claude Code
  // session that has gone quiet and shows no recap yet, because the recap arrives a
  // while after the status does. A program that is not Claude Code is never read.
  recapFor(r, now, selected) {
    if (!r.claude) return null;
    const key = `${r.status}|${r.since}`;
    const had = this.recaps.get(r.address);
    const due = had && now - had.at >= 30000;
    const quiet = (r.status === "idle" || r.status === "done") && now - (r.since ?? 0) < 600000;
    if (had && had.key === key && !(due && (selected || (quiet && !(had.value && !had.value.stale))))) return had.value;
    let lines = null;
    try {
      const top = terminalRows(r.address, 0, 1);
      const got = top ? terminalRows(r.address, Math.max(0, top.total - 128), 128) : null;
      if (got) lines = screenLines(got.rows);
    } catch {}
    if (!lines && checking()) lines = sample(0).screens[r.address] ?? null;
    const value = lines ? recapFrom(lines) : null;
    this.recaps.set(r.address, { key, at: now, value });
    return value;
  }

  // Scrolls a row into view, and then its detail when that opens under it: the detail
  // is the list's next child, and showing it leaves the row just above. Expanded,
  // every row has a child after it.
  reveal(index) {
    // The "Ended" heading is one more child ahead of the ended rows.
    const extra = this.liveShown !== undefined && index >= this.liveShown && this.mode === "live" ? 1 : 0;
    const at = (this.expanded && this.mode === "live" ? index * 2 : index) + extra;
    this.scroll.scroll_to_item(at);
    if (!this.beside) this.scroll.scroll_to_item(at + 1);
  }

  // The row Enter goes to: the selected one, else the first, which is the most urgent.
  target() {
    return this.visible.find((r) => r.address === this.cur) ?? this.visible[0];
  }

  // Shows the agent the way the Agents panel does: its pane, or a peek when it has none.
  // A session from History goes to the terminal that has it open, else copies its Resume
  // line. An ended terminal has nothing to go to.
  go(r, cx) {
    if (!r || r.ended) return;
    if (r.past) {
      if (r.live) this.go(this.rows().find((x) => x.address === r.live) ?? { address: r.live });
      else if (r.resume && cx) this.copy(r, cx);
      return;
    }
    const overlay = props()?.overlay;
    if (overlay) closeOverlay(overlay);
    if (r.pane) run("pane.focus", { pane: r.pane });
    else {
      // A peek can be kept as a tab, in the shown space: show Agents first, so it
      // doesn't land in the space that holds the roster's own tab. It has to be the
      // Agents space on the terminal's machine ("vps/t3" is on vps); with none there,
      // the view stays and Herdr picks where Keep goes.
      const slash = r.address.lastIndexOf("/");
      const machine = slash < 0 ? null : r.address.slice(0, slash);
      const there = spaces().filter((s) => s.name === "Agents" && (s.machine ?? null) === machine);
      const home = there.find((s) => s.active) ?? there[0];
      if (home) run("space.select", { id: home.id });
      run("terminal.peek", { terminal: r.address });
    }
  }

  peek(r) {
    const overlay = props()?.overlay;
    if (overlay) closeOverlay(overlay);
    run("terminal.peek", { terminal: r.address });
  }

  copy(r, cx) {
    cx.write_to_clipboard(r.resume);
    this.copied = r.address;
    cx.notify();
    cx.timer.after(1500, (cx) => {
      this.copied = null;
      cx.notify();
    });
  }

  key(e, cx) {
    const k = e.key;
    const n = this.visible.length;
    const overlay = props()?.overlay;
    if (k === "down" || k === "up") {
      if (n) {
        const i = this.visible.findIndex((r) => r.address === this.cur);
        // History is in pages: stepping off one goes on to the next.
        const turn = this.mode === "history" && i >= 0 && (k === "down" ? i === n - 1 && this.page < this.pages - 1 : i === 0 && this.page > 0);
        if (turn) {
          this.page += k === "down" ? 1 : -1;
          this.visible = this.historyRows().rows;
        }
        const count = this.visible.length;
        const next = turn ? (k === "down" ? 0 : count - 1) : i < 0 ? (k === "down" ? 0 : n - 1) : (i + (k === "down" ? 1 : n - 1)) % n;
        this.sel = this.visible[next].address;
        this.reveal(next);
      }
    } else if (k === "escape") {
      if (overlay) return closeOverlay(overlay);
      if (this.sel) this.sel = null;
      else if (this.query) {
        this.input.set_value("");
        this.query = "";
      } else return;
    } else if (k === "enter" && this.handle.is_focused()) this.go(this.target(), cx);
    else if (k === "/" && this.handle.is_focused()) this.input.focus();
    else return;
    cx.stop_propagation();
    cx.notify();
  }

  render(cx) {
    const t = theme();
    const overlay = props()?.overlay;
    // Sizes are px at zoom 1; props { scale: 0.9 } makes one copy smaller still.
    const z = Number(props()?.scale) || 1;
    const px = (n) => Math.round(n * z * 10) / 10;
    const now = Date.now();
    // Under the checker every sample row gets both the whole detail and the short
    // one under it, and the side panel is drawn too, so one check builds them all.
    const probing = checking();
    const homeDir = home();
    const all = this.rows();
    const terms = this.query.toLowerCase().split(/\s+/).filter(Boolean);
    const matched = all.filter((r) => terms.every((q) => r.hay.includes(q)));
    // Under the checker, with no terminals at all, sample ended rows and history are drawn too.
    const demo = probing && !terminals().length;
    const showEnded = shared(SHOW_ENDED) === true;
    // Hidden, here or in another copy: what was read goes too.
    if (!showEnded && this.ended !== null) this.dropEnded();
    const ended = showEnded || demo ? this.endedRows(demo) : [];
    const endedShown = ended.filter((r) => terms.every((q) => r.hay.includes(q)));
    // A done row that waits on the person stays. The filter does not bring hidden rows back.
    const hideDone = shared(HIDE_DONE) === true;
    const hides = (r) => hideDone && r.status === "done" && !r.waiting;
    const liveShown = matched.filter((r) => !hides(r));
    const hidden = matched.length - liveShown.length;
    const shown = [...liveShown, ...endedShown];
    // A hidden row cannot stay selected: Esc and a second click would act on nothing seen.
    if (this.mode === "live" && (all.some((r) => r.address === this.sel && hides(r)) || (!showEnded && ended.some((r) => r.address === this.sel)))) this.sel = null;
    const W = (this.width ?? 900) / z;
    const expanded = shared(EXPANDED) === true;
    // Beside the list only when there is room and not every row is open.
    const beside = W >= WIDE && !expanded;
    const side = beside || probing ? Math.max(340, Math.min(520, Math.round(W * 0.42))) : 0;
    const listW = beside ? W - side : W;
    const cur = shown.find((r) => r.address === this.sel) ?? (beside || probing ? shown[0] : null) ?? null;
    this.beside = beside;
    this.expanded = expanded;
    if (this.mode === "live") {
      this.visible = shown;
      this.liveShown = liveShown.length;
      this.cur = cur?.address ?? null;
    }
    const here = focused()?.terminal;
    const clear = "#00000000";

    // What fits. A column nobody fills is left out, so an unlabelled roster has no empty one.
    const anyRole = all.some((r) => r.role);
    const col = { name: 130, model: 140, role: anyRole ? 90 : 0, task: true, status: 62, age: 30, addr: 38 };
    if (listW < 760) Object.assign(col, { name: 110, model: 104, role: anyRole ? 70 : 0 });
    if (listW < 560) Object.assign(col, { role: 0, age: 0 });
    if (listW < 440) Object.assign(col, { task: false, status: 0 });
    if (listW < 300) col.model = 0;

    const fixed = (width, el) => el.w(px(width)).flex_none();
    const grow = (el) => el.flex_1().min_w(0);
    const cell = (s, color) => {
      const el = div().truncate();
      return s ? el.text_color(color ?? t.dim).child(String(s)) : el;
    };
    // One line, header or row: `part` builds each cell, unsized.
    const line = (base, part) => base
      .child(fixed(8, part.dot()))
      .child(col.task ? fixed(col.name, part.name()) : grow(part.name()))
      .when(col.model > 0, (el) => el.child(fixed(col.model, part.model())))
      .when(col.role > 0, (el) => el.child(fixed(col.role, part.role())))
      .when(col.task, (el) => el.child(grow(part.task())))
      .when(col.status > 0, (el) => el.child(fixed(col.status, part.status())))
      .when(col.age > 0, (el) => el.child(fixed(col.age, part.age())))
      .child(fixed(col.addr, part.addr()));

    const head = line(h_flex().h(px(16)).flex_none().px(px(8)).gap(px(8)).items_center().border_l(2).border_color(clear).text_size(px(9.5)), {
      dot: () => div(),
      name: () => cell("name"),
      model: () => cell("model"),
      role: () => cell("role"),
      task: () => cell("task"),
      status: () => cell("status"),
      age: () => cell("for").text_right(),
      addr: () => cell("addr").text_right(),
    });

    const dot = (r) => {
      // Ended: a square, so it is not read as any live state.
      if (r.status === "ended") return div().size(px(6)).border(1).border_color(t.dim);
      const mark = div().size(px(7)).rounded(px(4));
      // Idle: a ring. No status reported: a faint dot.
      if (r.status === "idle") return mark.border(1.5).border_color(t.idle ?? t.dim);
      return mark.bg(r.status ? t[r.status] ?? t.dim : `${t.dim}55`);
    };
    // "you": filled when it is blocked now, outlined when only the board's filing says so.
    const you = (r) => div().flex_none().px(px(4)).rounded(px(3)).text_size(px(9)).font_semibold().text_color(t.blocked)
      .when(r.waiting === "now", (el) => el.bg(`${t.blocked}26`))
      .when(r.waiting === "board", (el) => el.border(1).border_color(`${t.blocked}80`))
      .child("you");
    const row = (r) => line(
      h_flex()
        .id(`ro-${r.address}`)
        .h(px(ROW))
        .flex_none()
        .px(px(8))
        .gap(px(8))
        .items_center()
        .rounded(px(4))
        // A bar on the left marks the terminal the keyboard was in; the fill, the selected row.
        .border_l(2)
        .border_color(r.address === here ? t.accent : clear)
        .when(r.address === cur?.address, (el) => el.bg(t.selected))
        .cursor_pointer()
        .hover((s) => s.bg(t.hover))
        .when(Boolean(r.note), (el) => el.tooltip(r.note))
        // A click selects (again closes the detail under the row); a double click goes.
        .on_click((e, cx) => {
          if (e?.click_count >= 2) return this.go(r);
          this.sel = !this.beside && this.sel === r.address ? null : r.address;
          if (this.sel) this.reveal(shown.indexOf(r));
          cx.notify();
        }),
      {
        dot: () => h_flex().items_center().justify_center().child(dot(r)),
        // A helper says whose it is.
        name: () => h_flex().gap(px(5)).items_center().overflow_hidden()
          .child(div().min_w(0).truncate().font_medium().text_color(r.named && !r.ended ? t.foreground : t.muted).child(r.name))
          .when(Boolean(r.parent), (el) => el.child(div().flex_none().text_color(t.dim).child(`of ${r.parent}`)))
          .when(Boolean(r.waiting), (el) => el.child(you(r))),
        // The model, then the name its profile claimed unless the name column already
        // says it; a plain program name is dimmer.
        model: () => h_flex().gap(px(5)).items_center().overflow_hidden()
          .when(Boolean(r.model), (el) => el.child(div().min_w(0).truncate().text_color(r.modelKnown ? t.muted : t.dim).child(r.model)))
          .when(Boolean(r.persona), (el) => el.child(div().flex_none().text_color(t.foreground).child(r.persona))),
        role: () => cell(r.role, t.foreground),
        task: () => cell(r.task, r.taskSet && !r.ended ? t.foreground : t.dim),
        status: () => r.status === "blocked" ? cell(WORD.blocked, t.blocked).font_semibold() : cell(WORD[r.status] ?? "\u2013", t[r.status] ?? t.dim),
        age: () => cell(r.since ? ago(now - r.since) : "", t.dim).text_right(),
        addr: () => cell(r.address, t.dim).text_right(),
      },
    );

    const facts = (r) => ({ said: about(r, this.recapFor(r, now, r.address === cur?.address), now), fields: fieldsOf(r, homeDir) });
    // The popup has to be given its height, so a detail under a row is guessed at, and
    // guessed low (5 px a character): a wrong guess then costs a scroll of the list and
    // never a gap. Nothing else uses these; under a row a detail takes its own height.
    const per = Math.max(24, Math.floor((listW - 66) / 5));
    const linesOf = (s, less = 0) => Math.max(1, Math.ceil(String(s).length / Math.max(12, per - less)));
    const guessFull = (f) => 18 + 18 + (f.said.text ? 5 + linesOf(f.said.text) * 15 : 0) + 5 + 15 + f.fields.reduce((sum, [, v]) => sum + 5 + linesOf(v, 16) * 15, 0) + 4;
    const guessShort = (r, f) => 4 + (f.said.text ? Math.min(4, linesOf(f.said.text)) * 15 + 3 : 0) + (r.board?.next ? 18 : 0) + 18 + 3;

    const buttons = (r, place, short) => {
      const button = (id, label, tip, act) => h_flex()
        .id(`${place}-${id}-${r.address}`)
        .h(px(18))
        .px(px(7))
        .flex_none()
        .items_center()
        .rounded(px(4))
        .border(1)
        .border_color(t.input)
        .text_size(px(10))
        .text_color(t.foreground)
        .cursor_pointer()
        .hover((s) => s.bg(t.hover))
        .tooltip(tip)
        .on_click((_e, cx) => {
          cx.stop_propagation();
          act(cx);
        })
        .child(label);
      const all = [
        button("go", "Go to", r.pane ? "Show this terminal (Enter, or a double click on its row)" : "It has no pane: opens a peek", () => this.go(r)),
        button("peek", "Peek", "Open it over the current tab", () => this.peek(r)),
        button("pin", r.pinned ? "Unpin" : "Pin", r.pinned ? "Take it off the top of the Agents panel" : "Keep it at the top of the Agents panel", () => run("terminal.pin", { terminal: r.address, pinned: !r.pinned })),
      ];
      // An ended terminal has no window to go to, peek at or pin.
      if (r.ended) all.length = 0;
      if (r.resume) all.push(button("copy", this.copied === r.address ? "Copied" : short ? "Copy resume" : "Copy resume command", short ? r.resume : "Copies the Resume line below", (cx) => this.copy(r, cx)));
      return all;
    };
    const lineHeight = `${px(15)}px`; // a bare number would be a multiple of the text size
    // The whole detail: in the panel on the right ("side") or under its row ("in"),
    // where it takes the height of what it holds and the row above already names it.
    const full = (r, place, f) => {
      const box = v_flex().id(`${place}-${r.address}`).gap(px(5)).text_size(px(11)).line_height(lineHeight);
      const framed = place === "side"
        ? box.w(px(side)).flex_none().min_h(0).px(px(12)).py(px(10)).border_l(1).border_color(t.border).overflow_y_scrollbar()
        : box.flex_none().ml(px(26)).mr(px(8)).mb(px(4)).px(px(10)).py(px(8)).rounded(px(6)).border(1).border_color(t.border).bg(t.surface);
      return framed
        .when(place === "side", (el) => el.child(h_flex().gap(px(8)).items_center().flex_none()
          .child(div().flex_none().font_semibold().text_color(t.foreground).child(r.name))
          .when(Boolean(r.model), (el) => el.child(div().min_w(0).truncate().text_color(t.muted).child(r.persona ? `${r.model} ${r.persona}` : r.model)))
          .when(r.named, (el) => el.child(div().flex_none().text_color(t.dim).child(r.address)))
          .child(div().flex_none().text_color(t[r.status] ?? t.dim).child(r.ended ? `ended${r.since ? ` ${ago(now - r.since)} ago` : ""}` : r.status ? `${WORD[r.status]}${r.since ? ` for ${ago(now - r.since)}` : ""}` : "no status"))
          .when(r.pinned, (el) => el.child(div().flex_none().text_color(t.dim).child("pinned")))
          .when(Boolean(r.waiting), (el) => el.child(you(r)))))
        .child(h_flex().gap(px(6)).items_center().flex_wrap().flex_none().children(buttons(r, place, false)))
        .when(Boolean(f.said.text), (el) => el.child(div().w_full().flex_none().whitespace_normal().text_color(t.foreground).child(f.said.text.length > 1500 ? `${f.said.text.slice(0, 1500)}\u2026` : f.said.text)))
        .child(div().flex_none().text_size(px(10)).text_color(t.dim).child(f.said.source))
        .children(f.fields.map(([label, value]) => h_flex().items_start().gap(px(8)).flex_none()
          .child(div().w(px(76)).flex_none().text_color(t.dim).child(label))
          .child(div().flex_1().min_w(0).whitespace_normal().text_color(label === "Resume" ? t.muted : t.foreground).child(value))));
    };
    // The short form "Expand all" puts under a row: the paragraph held to four lines,
    // the board's next step, then one line with the source and the buttons.
    const short = (r, f) => {
      const room = Math.floor(3.7 * Math.max(24, Math.floor((listW - 66) / 5.6)));
      const said = f.said.text.length > room ? `${f.said.text.slice(0, room).replace(/\s+\S*$/, "")}\u2026` : f.said.text;
      return v_flex().id(`sum-${r.address}`).flex_none().ml(px(26)).mr(px(8)).mb(px(3)).pl(px(10)).py(px(2)).gap(px(3)).border_l(1).border_color(t.border).text_size(px(11)).line_height(lineHeight)
        .when(Boolean(said), (el) => el.child(div().w_full().flex_none().max_h(px(60)).overflow_hidden().whitespace_normal().text_color(t.muted).child(said)))
        .when(Boolean(r.board?.next), (el) => el.child(h_flex().gap(px(8)).items_center().flex_none()
          .child(div().flex_none().text_color(t.dim).child("Next"))
          .child(div().flex_1().min_w(0).truncate().text_color(t.foreground).child(r.board.next))))
        .child(h_flex().gap(px(6)).items_center().flex_none()
          .child(div().flex_1().min_w(0).truncate().text_size(px(10)).text_color(t.dim).child(f.said.source))
          .children(buttons(r, "sum", true)));
    };

    const blocked = all.filter((r) => r.status === "blocked").length;
    const working = all.filter((r) => r.status === "working").length;
    // The buttons at the right end of the filter bar; `on` outlines one that is not at its default.
    const toggle = (id, on, label, tip, act) => h_flex().id(id).h(px(18)).px(px(7)).flex_none().items_center().rounded(px(4)).border(1).border_color(on ? t.accent : t.input)
      .text_size(px(10)).text_color(on ? t.foreground : t.muted).cursor_pointer()
      .hover((s) => s.bg(t.hover))
      .tooltip(tip)
      .on_click((_e, cx) => {
        cx.stop_propagation();
        act(cx);
        cx.notify();
      })
      .child(label);
    const modes = () => h_flex().flex_none().gap(px(3))
      .child(toggle("ro-mode-live", this.mode === "live", "Live", "Terminals Herdr has now", (cx) => this.setMode("live", cx)))
      .child(toggle("ro-mode-history", this.mode === "history", "History", "Every Claude Code and Codex session on disk", (cx) => this.setMode("history", cx)));
    const filterBar = () => h_flex()
      .h(px(26))
      .flex_none()
      .px(px(8))
      .gap(px(10))
      .items_center()
      .child(modes())
      .child(h_flex().flex_1().min_w(0).h(px(20)).px(px(6)).items_center().rounded(px(5)).border(1).border_color(this.query ? t.accent : t.input).bg(t.surface)
        .child(Input.new(this.input).flex_1().h_full().text_size(px(11)).text_color(t.foreground)));
    // In a narrow pane the counts give way, so the filter box keeps some width.
    const roomy = W >= 760;
    const bar = () => filterBar()
      .when(blocked > 0 && W >= 560, (el) => el.child(div().flex_none().font_semibold().text_color(t.blocked).child(`${blocked} need${blocked === 1 ? "s" : ""} you`)))
      .when(working > 0 && roomy, (el) => el.child(div().flex_none().text_color(t.working).child(`${working} working`)))
      .when(roomy, (el) => el.child(div().flex_none().text_color(t.dim).child(terms.length ? `${shown.length} of ${all.length + ended.length}` : `${all.length} live${showEnded ? `, ${ended.length} ended` : ""}`)))
      .child(toggle("ro-done", hideDone, hideDone ? "Show Done" : "Hide Done",
        hideDone ? "Bring the done rows back" : "Take the done rows off the list, except any waiting on you",
        () => setShared(HIDE_DONE, !hideDone)))
      .child(toggle("ro-ended", showEnded, showEnded ? "Hide ended" : "Show ended",
        showEnded ? "Take the finished terminals off the list" : "Also list the finished terminals Herdr still remembers",
        (cx) => {
          setShared(SHOW_ENDED, !showEnded);
          if (showEnded) {
            // A hidden row cannot stay selected.
            if ((this.ended ?? []).some((t) => t.address === this.sel)) this.sel = null;
            this.dropEnded();
          } else cx.spawn((cx) => this.loadEnded(cx));
        }))
      .child(toggle("ro-expand", expanded, expanded ? "Collapse all" : "Expand all",
        expanded ? "Close the details under the rows" : "Show what every agent is doing, under its row",
        () => setShared(EXPANDED, !expanded)));

    // The list's children are the rows, each followed by its detail when it has one
    // under it: the whole one for the selected row, the short one when all are open.
    let extra = endedShown.length ? px(ROW) : 0;
    const drawn = (r) => {
      const whole = probing || (!beside && r.address === cur?.address);
      const brief = probing || (expanded && !whole);
      if (!whole && !brief) return [row(r)];
      const f = facts(r);
      extra += (whole ? px(guessFull(f)) : 0) + (brief ? px(guessShort(r, f)) : 0);
      return [row(r), ...(whole ? [full(r, "in", f)] : []), ...(brief ? [short(r, f)] : [])];
    };
    const heading = () => div().id("ro-ended-head").h(px(ROW)).flex_none().px(px(8)).pt(px(4)).border_t(1).border_color(t.border).text_size(px(10)).text_color(t.dim).truncate()
      .child(`Ended (${endedShown.length}): finished terminals Herdr still remembers`);
    const children = [...liveShown.flatMap(drawn), ...(endedShown.length ? [heading(), ...endedShown.flatMap(drawn)] : [])];
    const list = v_flex().id("ro-list").min_h(0).overflow_y_scrollbar().track_scroll(this.scroll).children(children);
    // A popup is as tall as its rows and the details under them, up to 28 rows' worth;
    // past that the list scrolls. A pane fills what it is given.
    const tall = Math.min(shown.length * px(ROW) + extra, 28 * px(ROW));
    // The line under the list: why it is empty, or how many rows "Hide Done" has taken off it.
    const gone = `${hidden} ${terms.length ? "matching " : ""}done row${hidden === 1 ? "" : "s"} hidden`;
    const missed = this.endedMissed;
    const trouble = !showEnded ? ""
      : this.endedError ? `Could not list ended terminals: ${this.endedError}`
      : this.ended === null && !demo ? "Listing ended terminals\u2026"
      : missed ? `${missed} ended terminal${missed === 1 ? "" : "s"} could not be read.` : "";
    const note = !all.length && !shown.length ? "No live terminals."
      : hidden ? (liveShown.length ? `${gone}.` : `Nothing to show: ${gone}.`)
      : !shown.length ? "Nothing matches." : "";
    // Shown until something carries a role or a task: how one gets there.
    const hint = all.length > 0 && !all.some((r) => r.role || r.taskSet);
    const listed = (el) => el
      .child(head)
      .child(overlay ? list.h(tall) : list.flex_1())
      .when(Boolean(trouble), (el) => el.child(div().id("ro-trouble").flex_none().px(px(8)).py(px(4)).text_color(this.endedError || missed ? t.blocked : t.dim).child(trouble)))
      .when(Boolean(note), (el) => el.child(div().id("ro-note").flex_none().px(px(8)).py(px(6)).text_color(t.dim).child(note)))
      .when(hint, (el) => el.child(div().flex_none().px(px(8)).py(px(4)).truncate().text_size(px(10)).text_color(t.dim)
        .child('No role or task labels yet. A session sets its own: hc label "$HC_TERMINAL_ID" role=reviewer task="what it is doing"')));

    const root = () => v_flex()
      .id("roster")
      .track_focus(this.handle)
      .on_key_down((e, cx) => this.key(e, cx))
      .on_size_change((size, cx) => {
        const width = size.width / (Number(settings()?.zoom) || 1);
        if (Math.abs(width - (this.width ?? 0)) < 1) return;
        this.width = width;
        cx.notify();
      })
      .when(Boolean(overlay), (el) => el.w_full().min_h(0).p(px(6)).bg(t.popover))
      .when(!overlay, (el) => el.size_full().min_h(0).bg(t.background))
      .text_size(px(11))
      .text_color(t.foreground);
    const past = () => this.historyScreen({ t, px, now, W, demo, probing, overlay, cell, toggle, filterBar, root });
    if (this.mode === "history") return past();
    const top = root().child(bar());
    const screen = !side ? listed(top)
      // Room beside the list: the selected row's detail on the right.
      : top.child(div().flex().flex_1().min_h(0)
        .child(listed(v_flex().flex_1().min_w(0).min_h(0)))
        .child(cur ? full(cur, "side", facts(cur)) : div().w(px(side)).flex_none().px(px(12)).py(px(10)).border_l(1).border_color(t.border).text_color(t.dim).child("Nothing to show.")));
    return demo ? screen.child(past()) : screen;
  }

  // History mode: the same bar, rows and side panel, over sessions found on disk.
  historyScreen({ t, px, now, W, demo, probing, overlay, cell, toggle, filterBar, root }) {
    const view = this.historyRows(demo);
    const shown = view.rows;
    const beside = W >= WIDE;
    const side = beside || probing ? Math.max(340, Math.min(520, Math.round(W * 0.42))) : 0;
    const listW = beside ? W - side : W;
    const cur = shown.find((r) => r.address === this.sel) ?? (beside || probing ? shown[0] : null) ?? null;
    if (this.mode === "history") {
      this.visible = shown;
      this.pages = view.pages;
      this.beside = beside;
      this.cur = cur?.address ?? null;
    }
    const clear = "#00000000";
    const col = { model: 120, folder: 150, profile: 80, age: 34 };
    if (listW < 760) Object.assign(col, { model: 100, folder: 110 });
    if (listW < 600) col.profile = 0;
    if (listW < 480) col.folder = 0;
    if (listW < 340) col.model = 0;
    const fixed = (width, el) => el.w(px(width)).flex_none();
    const line = (base, part) => base
      .child(fixed(8, part.dot()))
      .child(part.title().flex_1().min_w(0))
      .when(col.model > 0, (el) => el.child(fixed(col.model, part.model())))
      .when(col.folder > 0, (el) => el.child(fixed(col.folder, part.folder())))
      .when(col.profile > 0, (el) => el.child(fixed(col.profile, part.profile())))
      .child(fixed(col.age, part.age()));
    const head = line(h_flex().h(px(16)).flex_none().px(px(8)).gap(px(8)).items_center().border_l(2).border_color(clear).text_size(px(9.5)), {
      dot: () => div(),
      title: () => cell("title"),
      model: () => cell("model"),
      folder: () => cell("folder"),
      profile: () => cell("profile"),
      age: () => cell("last").text_right(),
    });
    // Open in a terminal now: a filled dot. Otherwise the ended square.
    const dot = (r) => (r.live ? div().size(px(7)).rounded(px(4)).bg(t.working) : div().size(px(6)).border(1).border_color(t.dim));
    const row = (r) => line(
      h_flex().id(`hi-${r.address}`).h(px(ROW)).flex_none().px(px(8)).gap(px(8)).items_center().rounded(px(4))
        .border_l(2).border_color(clear)
        .when(r.address === cur?.address, (el) => el.bg(t.selected))
        .cursor_pointer()
        .hover((s) => s.bg(t.hover))
        .on_click((e, cx) => {
          if (e?.click_count >= 2) return this.go(r, cx);
          this.sel = !this.beside && this.sel === r.address ? null : r.address;
          if (this.sel) this.reveal(shown.indexOf(r));
          cx.notify();
        }),
      {
        dot: () => h_flex().items_center().justify_center().child(dot(r)),
        title: () => h_flex().gap(px(5)).items_center().overflow_hidden()
          .child(div().min_w(0).truncate().text_color(r.named ? t.foreground : t.dim).child(r.name))
          .when(Boolean(r.live), (el) => el.child(div().flex_none().text_color(t.working).child(`in ${r.live}`)))
          .when(r.auto, (el) => el.child(div().flex_none().text_color(t.dim).child("automated"))),
        model: () => cell(r.model, t.muted),
        folder: () => cell(r.folder, t.dim),
        profile: () => cell(r.profile, t.dim),
        age: () => cell(r.since ? ago(now - r.since) : "", t.dim).text_right(),
      },
    );
    const fields = (r) => [
      ["Folder", r.folder ? `${r.folder}${r.branch ? `, on ${r.branch}` : ""}` : "not recorded"],
      ["Profile", `${r.profile} (${r.agent === "codex" ? "Codex" : "Claude Code"})`],
      ["Started", r.started ? when(r.started, now) : ""],
      ["Last active", r.since ? when(r.since, now) : ""],
      ["Size", r.size >= 1048576 ? `${(r.size / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(r.size / 1024))} KB`],
      ["Session", r.id],
      ["Resume", r.resume || (r.live ? "" : `No resume line: ${r.gone ? "its folder no longer exists" : r.resumeWhy || "the folder it was filed under is not recorded"}`)],
    ].filter(([, value]) => value);
    const detail = (r, place) => {
      const box = v_flex().id(`${place}-${r.address}`).gap(px(5)).text_size(px(11)).line_height(`${px(15)}px`);
      const framed = place === "side"
        ? box.w(px(side)).flex_none().min_h(0).px(px(12)).py(px(10)).border_l(1).border_color(t.border).overflow_y_scrollbar()
        : box.flex_none().ml(px(26)).mr(px(8)).mb(px(4)).px(px(10)).py(px(8)).rounded(px(6)).border(1).border_color(t.border).bg(t.surface);
      const button = (id, label, tip, act) => toggle(`${place}-${id}-${r.address}`, false, label, tip, act);
      return framed
        .child(div().w_full().flex_none().whitespace_normal().font_semibold().text_color(t.foreground).child(r.name))
        .child(div().flex_none().text_color(r.live ? t.working : t.muted).child([r.model, r.live ? `running in ${r.live}` : "no terminal is known to have it open"].filter(Boolean).join(", ")))
        .when(r.recent, (el) => el.child(div().w_full().flex_none().whitespace_normal().text_color(t.blocked).child("Written to in the last ten minutes: it may still be running somewhere.")))
        .child(h_flex().gap(px(6)).items_center().flex_wrap().flex_none().children([
          ...(r.live ? [button("go", "Go to", "Show the terminal that has it open", () => this.go(r))] : []),
          ...(r.resume ? [button("copy", this.copied === r.address ? "Copied" : "Copy resume command", "Copies the Resume line below (Enter, or a double click on its row)", (cx) => this.copy(r, cx))] : []),
        ]))
        .children(fields(r).map(([label, value]) => h_flex().items_start().gap(px(8)).flex_none()
          .child(div().w(px(76)).flex_none().text_color(t.dim).child(label))
          .child(div().flex_1().min_w(0).whitespace_normal().text_color(label === "Resume" ? t.muted : t.foreground).child(value))));
    };
    const children = shown.flatMap((r) => (probing || (!beside && r.address === cur?.address) ? [row(r), detail(r, "in")] : [row(r)]));
    const list = v_flex().id("ro-history").min_h(0).overflow_y_scrollbar().track_scroll(this.scroll).children(children);
    const under = !beside && cur ? 14 * 18 : 0;
    const tall = Math.min(shown.length * px(ROW) + px(under), 28 * px(ROW));
    const first = this.page * PAGE;
    const range = view.matched ? `${first + 1}\u2013${first + shown.length} of ${view.matched}` : "";
    const note = this.historyError ? `Could not read the session folders: ${this.historyError}`
      : !this.sessions && !demo ? "Reading the session folders\u2026"
      : !view.total && !view.hidden ? "No sessions found."
      : !view.matched ? (view.hidden ? "Nothing matches outside the automated runs." : "Nothing matches.") : "";
    const { leftOut, unreadable, links } = demo ? sample(now).history : this.history;
    const asides = [
      view.hidden ? `${view.hidden} automated run${view.hidden === 1 ? "" : "s"} hidden` : "",
      leftOut ? `${leftOut} older left out` : "",
      unreadable ? `${unreadable} file${unreadable === 1 ? "" : "s"} unreadable` : "",
      links ? `${links} link${links === 1 ? "" : "s"} skipped` : "",
    ].filter(Boolean).join(" \u00b7 ");
    const step = (by) => () => {
      this.page += by;
      this.sel = null;
      this.scroll.scroll_to_item(0);
    };
    const foot = h_flex().h(px(22)).flex_none().px(px(8)).gap(px(8)).items_center().text_size(px(10)).text_color(t.dim)
      .child(div().flex_1().min_w(0).truncate().child([range, asides].filter(Boolean).join(" \u00b7 ")))
      .when(this.page > 0, (el) => el.child(toggle("ro-newer", false, "\u2039 Newer", "The page before", step(-1))))
      .when(this.page < view.pages - 1, (el) => el.child(toggle("ro-older", false, "Older \u203a", "The next page", step(1))));
    const listed = (el) => el
      .child(head)
      .child(overlay ? list.h(tall) : list.flex_1())
      .when(Boolean(note), (el) => el.child(div().id("ro-note").flex_none().px(px(8)).py(px(6)).text_color(this.historyError ? t.blocked : t.dim).child(note)))
      .child(foot);
    const bar = filterBar()
      .when(W >= 560, (el) => el.child(div().flex_none().text_color(t.dim).child(`${view.total} sessions`)))
      .child(toggle("ro-auto", this.auto, "Automated", this.auto ? "Hide headless and subagent runs" : "Also list headless and subagent runs", () => { this.auto = !this.auto; }))
      .child(toggle("ro-refresh", false, this.reading ? "Reading\u2026" : "Refresh", "Read the session folders again", (cx) => cx.spawn((cx) => this.loadHistory(cx))));
    const top = root().child(bar);
    if (!side) return listed(top);
    return top.child(div().flex().flex_1().min_h(0)
      .child(listed(v_flex().flex_1().min_w(0).min_h(0)))
      .child(cur ? detail(cur, "side") : div().w(px(side)).flex_none().px(px(12)).py(px(10)).border_l(1).border_color(t.border).text_color(t.dim).child("Nothing to show.")));
  }
}
