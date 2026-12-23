// MODS=<folder holding agent-roster/> node --test roster.test.mjs
import test from "node:test";
import assert from "node:assert/strict";
import { load, context, textOf } from "./stubs.mjs";

const { default: Roster } = await load("agent-roster/main.js");
const ID = "00000000-0000-4000-8000-000000000001";

function rowsFor(terminal) {
  fake.terminals = [{ address: "t1", state: "live", labels: {}, ...terminal }];
  fake.shared = {};
  const view = new Roster();
  view.init({}, context("init"));
  return { view, row: view.rows()[0] };
}
const claude = (extra) => ({ labels: { model: "us.anthropic.claude-fable-5-2", "revive.agent": "claude", "revive.session": ID, ...extra } });

test("resume: a session with no recorded folder is not offered", () => {
  const { view, row } = rowsFor(claude({}));
  assert.equal(row.resume, "");
  assert.doesNotMatch(textOf(view.render(context("r"))), /Copy resume|--resume/);
});

test("resume: a session with a folder resumes there", () => {
  const { view, row } = rowsFor(claude({ "revive.cwd": "/h/my api" }));
  assert.equal(row.resume, `cd '/h/my api' && claude --resume ${ID}`);
  assert.match(textOf(view.render(context("r"))), /Copy resume/);
});

const codex = (...flags) => ({ foreground: { name: "codex", argv: ["/opt/x/vendor/bin/codex", ...flags] } });
const model = (t) => { const { row } = rowsFor(t); return row.modelKnown ? row.model : null; };

test("model: codex -m and --model show the same model", () => {
  assert.equal(model(codex("--model", "gpt-6.3-astra")), "Astra 6.3");
  assert.equal(model(codex("-m", "gpt-6.3-astra")), "Astra 6.3");
  assert.equal(model({ argv: ["node", "/opt/x/bin/codex.js", "-m", "gpt-6.3-astra"] }), "Astra 6.3");
  assert.equal(model({ labels: { "revive.agent": "codex", "revive.flags": JSON.stringify(["-m", "gpt-6.3-astra"]) } }), "Astra 6.3");
});

test("model: a missing argument is not a model", () => {
  assert.equal(model(codex("-m")), null);
  assert.equal(model(codex("-m", "--full-auto")), null);
  assert.equal(model(codex("--model")), null);
  assert.equal(model(codex("--model", "--full-auto")), null);
});

test("model: -m on another program is not a model", () => {
  assert.equal(model({ foreground: { name: "python3", argv: ["/usr/bin/python3", "-m", "pytest"] } }), null);
  assert.equal(model({ foreground: { name: "git", argv: ["git", "commit", "-m", "fix codex"] } }), null);
  assert.equal(model({ argv: ["/bin/zsh", "-m", "codex"] }), null);
});

test("resume: any Claude model gets the plain claude --resume line", () => {
  const { row } = rowsFor(claude({ model: "claude-haiku-4-5", "revive.cwd": "/h/api" }));
  assert.equal(row.resume, `cd /h/api && claude --resume ${ID}`);
});
