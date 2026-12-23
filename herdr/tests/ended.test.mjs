// MODS=<folder holding agent-roster/> node --test ended.test.mjs
// The "Show ended" toggle. All data is made up.
import test from "node:test";
import assert from "node:assert/strict";
import { load, context, textOf, find } from "./stubs.mjs";

const { default: Roster } = await load("agent-roster/main.js");
// A task that listens for key commands never ends, so none is waited on past a moment.
const run = (task) => new Promise((done, fail) => { const t = setTimeout(done, 100); Promise.resolve(task(context("task"))).then(() => (clearTimeout(t), done()), fail); });
const ID = "00000000-0000-4000-8000-00000000000a";
const live = { address: "t1", state: "live", name: "alpha", status: "done", labels: {} };
const gone = {
  t2: { address: "t2", state: "finished", name: "worker-two", cwd: "/h/api", finished_ms: Date.now() - 3600000, reason: "killed", exit_code: 0, title: "Port the loader",
    labels: { role: "builder", "revive.agent": "claude", "revive.session": ID, "revive.cwd": "/h/api", "revive.flags": "[\"--model\",\"claude-opus-5-5\"]" } },
  t3: { address: "t3", state: "finished", cwd: "/h/web", finished_ms: Date.now() - 60000, reason: "exited", exit_code: 1, labels: {} },
};

function roster({ shared = {}, hcFails = false } = {}) {
  const calls = [];
  fake.checking = false;
  fake.shared = { ...shared };
  fake.terminals = [live];
  fake.hc = (args) => {
    calls.push(args.join(" "));
    if (hcFails) return { code: 1, stdout: "", stderr: "hc: no core" };
    if (args[0] === "ls") return { code: 0, stdout: JSON.stringify({ terminals: [{ address: "t1", state: "live" }, ...Object.values(gone).map((t) => ({ address: t.address, state: t.state, cwd: t.cwd }))] }) };
    return { code: 0, stdout: JSON.stringify(gone[args[1]]) };
  };
  const view = new Roster();
  const init = context("init");
  view.init({}, init);
  const draw = () => view.render(context("render"));
  // Runs what the view started (the event's context, or init's).
  const settle = async (cx) => { for (const task of cx.tasks.splice(0)) await run(task); };
  const press = async (id) => {
    const el = find(draw(), id);
    assert.ok(el, `no button ${id}`);
    const cx = context("click");
    el.meta.click({}, cx);
    await settle(cx);
  };
  return { view, init, draw, settle, press, calls, text: () => textOf(draw()) };
}

test("ended: off by default, and hc is not asked", async () => {
  const r = roster();
  await r.settle(r.init);
  assert.match(r.text(), /Show ended/);
  assert.doesNotMatch(r.text(), /worker-two/);
  assert.deepEqual(r.calls, []);
});

test("ended: the toggle lists them, marked ended and apart from done, and is remembered", async () => {
  const r = roster();
  await r.press("ro-ended");
  const t = r.text();
  assert.match(t, /worker-two/);
  assert.match(t, /Ended \(2\)/);
  assert.match(t, /\bended\b/);
  assert.match(t, /\bdone\b/, "the live row still says done");
  assert.ok(t.indexOf("alpha") < t.indexOf("Ended (2)"), "live rows come first");
  assert.equal(fake.shared["agent-roster.showEnded"], true);
  await r.press("ro-ended");
  assert.doesNotMatch(r.text(), /worker-two/);
  assert.equal(fake.shared["agent-roster.showEnded"], false);
});

test("ended: a remembered choice loads them on open, and Hide Done leaves them", async () => {
  const r = roster({ shared: { "agent-roster.showEnded": true, "agent-roster.hideDone": true } });
  await r.settle(r.init);
  assert.match(r.text(), /worker-two/);
  assert.doesNotMatch(r.text(), /alpha/);
});

test("ended: detail resumes a recorded session, with no Go to or Pin", async () => {
  const r = roster({ shared: { "agent-roster.showEnded": true } });
  await r.settle(r.init);
  r.view.sel = "t2";
  r.view.width = 1400;
  const d = r.draw();
  assert.match(textOf(d), new RegExp(`cd /h/api && claude --resume ${ID}`));
  assert.ok(find(d, "side-copy-t2"), "copy resume button");
  for (const id of ["side-go-t2", "side-pin-t2", "side-peek-t2"]) assert.equal(find(d, id), null, id);
});

test("ended: newest first, and the filter finds them by 'ended'", async () => {
  const r = roster({ shared: { "agent-roster.showEnded": true } });
  await r.settle(r.init);
  r.view.query = "ended";
  r.draw();
  assert.deepEqual(r.view.visible.map((x) => x.address), ["t3", "t2"]);
});

test("ended: a failing hc is said, not shown as none", async () => {
  const r = roster({ shared: { "agent-roster.showEnded": true }, hcFails: true });
  await r.settle(r.init);
  assert.match(r.text(), /Could not list ended terminals/);
});

// ---- Ended terminals: what is kept, and a failed lookup.
const PROMPT = "PROMPT-CANARY", REPORT = "REPORT-CANARY";

test("ended: the command line, screen and status message are not kept, and hiding drops the rest", async () => {
  const r = roster();
  const answer = fake.hc;
  fake.hc = (args) => {
    const got = answer(args);
    if (args[0] !== "get") return got;
    const full = JSON.parse(got.stdout);
    return { code: 0, stdout: JSON.stringify({ ...full, argv: ["/bin/zsh", "-lic", PROMPT, "codex", "--model", "gpt-6.3-astra"], screen: PROMPT, report: { msg: REPORT }, status: { msg: REPORT }, labels: { ...full.labels, "revive.needs": PROMPT } }) };
  };
  await r.press("ro-ended");
  r.view.sel = "t3";
  r.view.width = 1400;
  const kept = () => JSON.stringify([r.view.ended, [...r.view.endedSeen.values()]]);
  assert.doesNotMatch(kept(), /PROMPT-CANARY|REPORT-CANARY/);
  assert.doesNotMatch(r.text(), /PROMPT-CANARY|REPORT-CANARY/);
  assert.match(r.text(), /Astra 6\.3/, "the model is still read from the command line");
  await r.press("ro-ended");
  assert.equal(r.view.sel, null, "a hidden row does not stay selected");
  assert.equal(r.view.ended, null);
  assert.equal(r.view.endedSeen.size, 0);
});

test("ended: lookups that fail are said, all or some", async () => {
  for (const [bad, said] of [[["t2", "t3"], /2 ended terminals could not be read/], [["t3"], /1 ended terminal could not be read/]]) {
    const r = roster();
    const answer = fake.hc;
    fake.hc = (args) => (args[0] === "get" && bad.includes(args[1]) ? { code: 1, stdout: "", stderr: "no" } : answer(args));
    await r.press("ro-ended");
    assert.match(r.text(), said);
    if (bad.length === 1) assert.match(r.text(), /worker-two/);
  }
});
