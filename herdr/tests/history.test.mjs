// MODS=<folder holding agent-roster/> node --test history.test.mjs
// History mode. The real helper script runs against a throwaway home; all data is made up.
import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, mkdirSync, writeFileSync, symlinkSync, rmSync, realpathSync, utimesSync, chmodSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, relative } from "node:path";
import { load, context, textOf, find } from "./stubs.mjs";

const { default: Roster } = await load("agent-roster/main.js");
// A task that listens for key commands never ends, so none is waited on past a moment.
const run = (task) => new Promise((done, fail) => { const t = setTimeout(done, 100); Promise.resolve(task(context("task"))).then(() => (clearTimeout(t), done()), fail); });
const made = [];
process.on("exit", () => made.forEach((d) => rmSync(d, { recursive: true, force: true })));

const id = (n) => `00000000-0000-4000-8000-${String(n).padStart(12, "0")}`;
const SECRET = "CONVERSATION-TEXT-MUST-NOT-LEAVE";
const at = (day, hour = 10) => `2026-01-${String(day).padStart(2, "0")}T${hour}:00:00.000Z`;
const slug = (p) => p.replace(/[^A-Za-z0-9]/g, "-");
const WORK = realpathSync(mkdtempSync(join(tmpdir(), "rh-work-")));
made.push(WORK);
for (const dir of ["api", "web", "elsewhere"]) mkdirSync(join(WORK, dir));
const API = `${WORK}/api`, WEB = `${WORK}/web`;

function put(home, path, records) {
  const full = join(home, path);
  mkdirSync(dirname(full), { recursive: true });
  writeFileSync(full, records.map((r) => (typeof r === "string" ? r : JSON.stringify(r))).join("\n") + "\n");
}
const user = (cwd, day, more = {}) => ({ type: "user", cwd, timestamp: at(day), entrypoint: "cli", isSidechain: false, message: { role: "user", content: SECRET }, ...more });
const said = (cwd, day, model) => ({ type: "assistant", cwd, timestamp: at(day, 11), message: { model, content: [{ type: "text", text: SECRET }] } });
const claude = (home, profile, n, { cwd = API, folder = cwd, day = 2, model = "claude-opus-5-5", title, entry = "cli", extra = [] } = {}) =>
  put(home, `${profile}/projects/${slug(folder)}/${id(n)}.jsonl`, [
    { type: "mode", mode: "x" }, user(cwd, day, { entrypoint: entry }), said(cwd, day, model), ...extra,
    ...(title ? [{ type: "ai-title", aiTitle: title }] : []), { type: "last-prompt", lastPrompt: SECRET },
  ]);
const rollout = (home, profile, n, { cwd = WEB, day = 3, model = "gpt-6.3-astra", source = "cli", old = false } = {}) =>
  put(home, `${profile}/sessions/2026/01/${String(day).padStart(2, "0")}/rollout-2026-01-${String(day).padStart(2, "0")}T10-00-00-${id(n)}.jsonl`,
    old ? [{ id: id(n), timestamp: at(day), instructions: SECRET }]
      : [{ type: "session_meta", timestamp: at(day), payload: { id: id(n), timestamp: at(day), cwd, source, originator: "codex-tui", base_instructions: SECRET.repeat(5000) } },
        { type: "turn_context", timestamp: at(day, 11), payload: { model, cwd } },
        { type: "response_item", timestamp: at(day, 11), payload: { type: "message", content: SECRET } }]);

function fixture() {
  const home = join(realpathSync(mkdtempSync(join(tmpdir(), "roster history "))), "home");
  made.push(dirname(home));
  claude(home, ".claude-work", 1, { title: "Port the loader", day: 20 });
  // Long: the title is only at the end, the folder only at the start.
  claude(home, ".claude-home", 2, { day: 19, model: "us.anthropic.claude-sonnet-5-6", extra: [...Array(400)].map(() => ({ type: "attachment", pad: "x".repeat(1000) })).concat({ type: "custom-title", customTitle: "Long one" }) });
  claude(home, ".claude", 3, { title: "Old profile", model: "us.anthropic.claude-opus-4-8", day: 15 });
  claude(home, ".claude", 4, { title: "Plain default", model: "claude-haiku-5-5", day: 14 });
  claude(home, ".claude-work", 5, { title: "Moved folder", folder: `${WORK}/elsewhere`, day: 13 });
  claude(home, ".claude-work", 6, { title: "Headless classify", entry: "sdk-cli", day: 21 });
  put(home, `.claude-work/projects/${slug(API)}/${id(1)}/subagents/agent-abc.jsonl`, [user(API, 20)]);
  put(home, `.claude-work/projects/${slug(API)}/${id(7)}.jsonl`, [{ type: "mode" }]); // nothing ran
  put(home, `.claude-work/projects/${slug(API)}/${id(8)}.jsonl`, ["{not json", "also not", user(API, 17)]);
  symlinkSync(join(home, ".claude-work"), join(home, ".claude-alias"));
  rollout(home, ".codex", 11, { day: 18 });
  rollout(home, ".codex-review", 12, { day: 16 });
  rollout(home, ".codex-batch", 13, { day: 11, source: { subagent: "review" } });
  rollout(home, ".codex-old", 14, { old: true, day: 12 });
  // The older layout stamps only its first line, so the file's own time is when it was last written.
  utimesSync(join(home, `.codex-old/sessions/2026/01/12/rollout-2026-01-12T10-00-00-${id(14)}.jsonl`), new Date(at(12)), new Date(at(12)));
  rollout(home, ".codex-spare", 15, { day: 10 });
  put(home, ".codex/session_index.jsonl", [{ id: id(11), thread_name: "Old name" }, { id: id(11), thread_name: "Fix the web build" }]);
  return home;
}

function roster(home, { terminals = [], fails = false } = {}) {
  fake.checking = false;
  fake.shared = {};
  fake.terminals = terminals;
  fake.hc = null;
  const ran = [];
  fake.exec = (cmd, args) => {
    ran.push([cmd, args[0], args[1]]);
    if (fails) return { code: 127, stdout: "", stderr: "python3: not found" };
    return { code: 0, stdout: execFileSync(cmd, args, { env: { HOME: home, PATH: "/usr/bin:/bin" }, encoding: "utf8", maxBuffer: 16e6, timeout: 8000 }) };
  };
  fake.clipboard = null;
  const view = new Roster();
  view.init({}, context("init"));
  view.width = 1400;
  const draw = () => view.render(context("render"));
  const press = async (key) => {
    const el = find(draw(), key);
    assert.ok(el, `no button ${key}`);
    const cx = context("click");
    cx.write_to_clipboard = (s) => { fake.clipboard = s; };
    el.meta.click({ click_count: 1 }, cx);
    for (const task of cx.tasks.splice(0)) await run(task);
  };
  const open = async () => { await press("ro-mode-history"); draw(); };
  return { view, open, draw, press, ran, text: () => textOf(draw()), titles: () => { draw(); return view.visible.map((r) => r.name); } };
}

test("history: nothing is read until History is opened, then by an isolated python", async () => {
  const r = roster(fixture());
  r.draw();
  assert.equal(r.ran.length, 0);
  await r.press("ro-mode-history");
  assert.deepEqual(r.ran, [["python3", "-I", "-c"]]);
});

test("history: sessions newest first; automated, empty and subagent files stay out", async () => {
  const r = roster(fixture());
  await r.press("ro-mode-history");
  assert.deepEqual(r.titles(), ["Port the loader", "Long one", "Fix the web build", "(no title)", "(no title)", "Old profile", "Plain default", "Moved folder", "(no title)", "(no title)"]);
  assert.match(r.text(), /2 automated runs hidden/);
  await r.press("ro-auto");
  assert.ok(r.titles().includes("Headless classify"));
  assert.equal(r.view.visible.length, 12);
});

test("history: no conversation text reaches the pane", async () => {
  const r = roster(fixture());
  await r.press("ro-mode-history");
  await r.press("ro-auto");
  r.draw();
  assert.doesNotMatch(JSON.stringify(r.view.sessions), new RegExp(SECRET));
});

test("history: each session resumes in its folder, naming a non-default profile's config folder", async () => {
  const r = roster(fixture());
  await r.press("ro-mode-history");
  r.draw();
  const by = new Map(r.view.visible.map((x) => [x.id, x.resume]));
  assert.equal(by.get(id(1)), `cd ${API} && CLAUDE_CONFIG_DIR=/h/.claude-work claude --resume ${id(1)}`);
  assert.equal(by.get(id(2)), `cd ${API} && CLAUDE_CONFIG_DIR=/h/.claude-home claude --resume ${id(2)}`);
  assert.equal(by.get(id(3)), `cd ${API} && env -u CLAUDE_CONFIG_DIR claude --resume ${id(3)}`);
  assert.equal(by.get(id(4)), `cd ${API} && env -u CLAUDE_CONFIG_DIR claude --resume ${id(4)}`);
  assert.equal(by.get(id(5)), "", "folder name and recorded folder disagree");
  assert.equal(by.get(id(11)), `cd ${WEB} && env -u CODEX_HOME codex resume ${id(11)}`);
  assert.equal(by.get(id(12)), `cd ${WEB} && CODEX_HOME=/h/.codex-review codex resume ${id(12)}`);
  assert.equal(by.get(id(14)), "", "no folder recorded");
  assert.equal(by.get(id(15)), `cd ${WEB} && CODEX_HOME=/h/.codex-spare codex resume ${id(15)}`);
});

test("history: odd profile names resume quoted, and a relative folder gets no line", async () => {
  const home = fixture();
  claude(home, ".claude-work space", 21, { title: "Spaced profile", day: 22 });
  rollout(home, ".codex-旅行", 22, { day: 22 });
  // A relative folder that happens to exist where the scan runs must not become a cd.
  rollout(home, ".codex", 23, { day: 22, cwd: relative(process.cwd(), WEB) || "." });
  const r = roster(home);
  await r.press("ro-mode-history");
  r.draw();
  const by = new Map(r.view.visible.map((x) => [x.id, x]));
  assert.equal(by.get(id(21)).resume, `cd ${API} && CLAUDE_CONFIG_DIR='/h/.claude-work space' claude --resume ${id(21)}`);
  assert.equal(by.get(id(22)).resume, `cd ${WEB} && CODEX_HOME='/h/.codex-旅行' codex resume ${id(22)}`);
  assert.equal(by.get(id(23)).resume, "");
  assert.equal(by.get(id(23)).resumeWhy, "its recorded folder isn't an absolute path");
});

test("history: search covers title, model, folder and id", async () => {
  const r = roster(fixture());
  await r.press("ro-mode-history");
  for (const [q, want] of [["loader", ["Port the loader"]], ["sonnet 5.6", ["Long one"]], ["web batch", []], [id(12), ["(no title)"]], ["web build", ["Fix the web build"]]]) {
    r.view.query = q;
    assert.deepEqual(r.titles(), want, q);
  }
});

test("history: a session open in a live terminal offers Go to, not Resume", async () => {
  const open = [{ address: "t9", state: "live", labels: { "revive.session": id(1) } }, { address: "t8", state: "live", labels: {}, foreground: { argv: ["codex", "resume", id(11)] } }];
  const r = roster(fixture(), { terminals: open });
  await r.press("ro-mode-history");
  r.draw();
  for (const [session, address] of [[id(1), "t9"], [id(11), "t8"]]) {
    const row = r.view.visible.find((x) => x.id === session);
    assert.equal(row.live, address);
    assert.equal(row.resume, "");
  }
  r.view.sel = r.view.visible[0].address;
  const d = r.draw();
  assert.match(textOf(d), /running in t9/);
  assert.ok(find(d, `side-go-${r.view.sel}`));
});

test("history: pages of 100, and typing goes back to the first", async () => {
  const home = fixture();
  for (let n = 100; n < 330; n++) claude(home, ".claude-work", n, { title: `bulk ${n}`, day: 1 });
  const r = roster(home);
  await r.press("ro-mode-history");
  assert.equal(r.titles().length, 100);
  assert.match(r.text(), /1\u2013100 of 240/);
  await r.press("ro-older");
  await r.press("ro-older");
  assert.equal(r.titles().length, 40);
  assert.match(r.text(), /201\u2013240 of 240/);
  r.view.query = "bulk";
  assert.equal(r.titles().length, 100);
  assert.match(r.text(), /1\u2013100 of 230/);
});

test("history: back to Live shows live rows, and a failed read is said", async () => {
  const r = roster(fixture(), { terminals: [{ address: "t1", state: "live", name: "alpha", labels: {} }], fails: true });
  await r.press("ro-mode-history");
  assert.match(r.text(), /Could not read the session folders: python3: not found/);
  await r.press("ro-mode-live");
  assert.deepEqual(r.titles(), ["alpha"]);
});

test("history: a folder that has been removed gets no resume line, and says why", async () => {
  const home = fixture();
  claude(home, ".claude-work", 30, { cwd: `${WORK}/removed`, title: "Removed worktree", day: 25 });
  const r = roster(home);
  await r.press("ro-mode-history");
  const d = r.draw();
  assert.equal(r.view.visible[0].resume, "");
  assert.match(textOf(d), /its folder no longer exists/);
  assert.equal(find(d, `side-copy-${r.view.visible[0].address}`), null);
});

// ---- Links, special files, scale and activity. Every file here is made up.
const project = (profile, cwd = API) => `${profile}/projects/${slug(cwd)}`;
const names = (r) => r.view.sessions.map((s) => s.title).sort();

test("titles: a conversation summary is never a title or searchable", async () => {
  const home = fixture();
  put(home, `${project(".claude-work")}/${id(40)}.jsonl`, [user(API, 25), { type: "summary", summary: "SUMMARY-CANARY what was discussed" }]);
  const r = roster(home);
  await r.open();
  assert.doesNotMatch(JSON.stringify(r.view.sessions) + r.text(), /SUMMARY-CANARY/);
  assert.equal(r.view.visible[0].name, "(no title)");
});

test("roots: linked session files, folders and name indexes are left alone and counted", async () => {
  const home = fixture();
  const titled = (path, n, title) => put(home, path, [user(API, 26), { type: "ai-title", aiTitle: title }]);
  titled(`outside/${id(41)}.jsonl`, 41, "OUTSIDE-FILE");
  symlinkSync(join(home, `outside/${id(41)}.jsonl`), join(home, `${project(".claude-work")}/${id(41)}.jsonl`));
  titled(`outside/folder/${id(42)}.jsonl`, 42, "OUTSIDE-FOLDER");
  symlinkSync(join(home, "outside/folder"), join(home, ".claude-work/projects/-linked"));
  put(home, "outside/index.jsonl", [{ id: id(12), thread_name: "OUTSIDE-INDEX" }]);
  symlinkSync(join(home, "outside/index.jsonl"), join(home, ".codex-review/session_index.jsonl"));
  // Memory folders are often links; the scan never reads them, so they are not counted.
  symlinkSync(join(home, "outside"), join(home, `${project(".claude-work")}/memory`));
  const r = roster(home);
  await r.open();
  assert.deepEqual(names(r).filter((t) => t.startsWith("OUTSIDE")), []);
  assert.match(r.text(), /3 links skipped/);
});

test("roots: a special file neither blocks the read nor is listed", async () => {
  const home = fixture();
  execFileSync("mkfifo", [join(home, `${project(".claude-work")}/${id(43)}.jsonl`), join(home, ".codex-review/session_index.jsonl")]);
  const r = roster(home);
  await r.open();
  assert.equal(r.view.historyError, null);
  assert.ok(names(r).includes("Port the loader"));
  assert.match(r.text(), /2 files unreadable/);
});

test("unverified: an oversized first line and an all-malformed file are counted, not listed", async () => {
  const home = fixture();
  put(home, `.codex/sessions/2026/01/22/rollout-2026-01-22T10-00-00-${id(44)}.jsonl`,
    [{ type: "session_meta", payload: { id: id(44), cwd: WEB, base_instructions: "x".repeat(1100000) } }]);
  put(home, `${project(".claude-work")}/${id(45)}.jsonl`, [..."y".repeat(300)].map(() => "{broken".repeat(100)));
  const r = roster(home);
  await r.open();
  r.view.auto = true;
  r.draw();
  assert.deepEqual(r.view.visible.filter((x) => x.id === id(44) || x.id === id(45)), []);
  assert.match(r.text(), /2 files unreadable/);
});

test("budget: a large folder stays under the output limit, and automated runs do not push out the rest", async () => {
  const home = join(realpathSync(mkdtempSync(join(tmpdir(), "rh-big-"))), "home");
  made.push(dirname(home));
  const wide = "\u8a66".repeat(200);
  claude(home, ".claude-work", 1, { title: "The only interactive one", day: 1 });
  for (let n = 100; n < 4100; n++) put(home, `${project(".claude-work")}/${id(n)}.jsonl`, [user(API, 20, { entrypoint: "sdk-cli" }), { type: "ai-title", aiTitle: wide }]);
  const r = roster(home);
  let bytes = 0;
  const run = fake.exec;
  fake.exec = (cmd, args) => { const got = run(cmd, args); bytes = Buffer.byteLength(got.stdout); return got; };
  await r.open();
  assert.equal(r.view.historyError, null);
  assert.ok(bytes <= 4 * 1024 * 1024, `${bytes} bytes`);
  assert.deepEqual(r.titles(), ["The only interactive one"]);
  assert.match(r.text(), /older left out/);
});

test("profiles: an unfamiliar profile still resumes, by its config folder", async () => {
  const home = fixture();
  claude(home, ".claude-unknown", 46, { day: 27 });
  rollout(home, ".codex-mystery", 47, { day: 26 });
  const r = roster(home);
  await r.open();
  assert.deepEqual(r.view.visible.slice(0, 2).map((x) => [x.id, x.resume]), [
    [id(46), `cd ${API} && CLAUDE_CONFIG_DIR=/h/.claude-unknown claude --resume ${id(46)}`],
    [id(47), `cd ${WEB} && CODEX_HOME=/h/.codex-mystery codex resume ${id(47)}`],
  ]);
});

test("activity: a final record too big to sample still shows the file as just written", async () => {
  const home = fixture();
  const old = user(API, 2, { timestamp: "2020-01-01T00:00:00.000Z" });
  put(home, `${project(".claude-work")}/${id(48)}.jsonl`, [old, { type: "assistant", cwd: API, timestamp: new Date().toISOString(), message: { model: "claude-opus-5-5", content: "z".repeat(175000) } }]);
  const r = roster(home);
  await r.open();
  const row = r.view.visible[0];
  assert.equal(row.id, id(48));
  assert.equal(row.recent, true);
  assert.ok(Date.now() - row.since < 60000, "age follows the file when its last record was not read");
});

test("activity: the file's own time warns even when the last record is old", async () => {
  const home = fixture();
  put(home, `${project(".claude-work")}/${id(49)}.jsonl`, [user(API, 2)]);
  const r = roster(home);
  await r.open();
  r.view.auto = true;
  r.draw();
  const row = r.view.visible.find((x) => x.id === id(49));
  assert.equal(row.recent, true);
  assert.equal(new Date(row.since).getUTCDate(), 2);
});

test("open ids: the terminal's current label wins over its old command line", async () => {
  const open = [{ address: "t9", state: "live", labels: { "revive.session": id(1) }, foreground: { argv: ["claude", "--resume", id(2)] } }];
  const r = roster(fixture(), { terminals: open });
  await r.open();
  const by = new Map(r.view.visible.map((x) => [x.id, x.live]));
  assert.equal(by.get(id(1)), "t9");
  assert.equal(by.get(id(2)), null);
  r.view.sel = r.view.visible[1].address;
  assert.match(r.text(), /no terminal is known to have it open/);
});

test("roots: a link into a folder that cannot be searched does not stop the read", async () => {
  const home = fixture();
  mkdirSync(join(home, "locked/inner"), { recursive: true });
  symlinkSync(join(home, "locked/inner"), join(home, ".claude-work/projects/-locked"));
  chmodSync(join(home, "locked"), 0);
  try {
    const r = roster(home);
    await r.open();
    assert.equal(r.view.historyError, null);
    assert.ok(names(r).includes("Port the loader"));
  } finally {
    chmodSync(join(home, "locked"), 0o755);
  }
});

test("resume: a relative folder gets no line, even when it exists where the scan runs", async () => {
  const home = fixture();
  // "." exists under any working directory, so the scan finds it "there".
  rollout(home, ".codex", 50, { cwd: ".", day: 28 });
  claude(home, ".claude-work", 51, { cwd: ".", day: 27 });
  const r = roster(home);
  await r.open();
  assert.deepEqual(r.view.visible.slice(0, 2).map((x) => [x.id, x.resume]), [[id(50), ""], [id(51), ""]]);
  const d = r.draw();
  assert.match(textOf(d), /its recorded folder isn't an absolute path/);
  assert.equal(find(d, `side-copy-${r.view.visible[0].address}`), null);
});
