// node --test herdr/tests/mods.test.mjs   (MODS=<folder> to run against another copy, e.g. the installed mods)
import test from "node:test";
import assert from "node:assert/strict";
import { load, context, textOf } from "./stubs.mjs";

const { default: Library } = await load("library/main.js");
const { forReader, tagOf } = await load("library/parse.js");
const { default: Tickets } = await load("agent-tickets/main.js");
const { default: Roster } = await load("agent-roster/main.js");

const row = { path: "/h/a.md", mtime: 5000, size: 0, kind: "reports", title: "A", place: "wt", name: "a.md", tag: "review", tagged: false, hay: "a", who: { label: "", how: "none", line: "" } };

function library() {
  fake.inputs.length = 0;
  fake.shared = {};
  const view = new Library();
  const init = context("init");
  view.init({}, init);
  return { view, init, input: fake.inputs[0] };
}

test("library: Enter in the filter uses the submit event's context", () => {
  const { view, init, input } = library();
  view.visible = [row];
  init.notified = 0;
  init.tasks.length = 0;
  const event = context("submit");
  input.handlers.submit({}, event);
  assert.equal(init.notified + init.tasks.length, 0, "init's context was used again");
  assert.equal(event.tasks.length, 1);
});

test("library: a fenced example is not taken for the tag line", () => {
  const doc = "# T\n```\nlibrary: review\n```\nbody";
  assert.equal(tagOf(doc.split("\n")), null);
  assert.equal(forReader(doc), doc);
});

test("library: only the line read as the tag is left out", () => {
  assert.equal(forReader("```\nlibrary: review\n```\nlibrary: attention\nbody"), "```\nlibrary: review\n```\nbody");
});

test("library: an empty file finishes reading and can be marked read", async () => {
  const { view } = library();
  fake.files = { [row.path]: "" };
  view.docs = [row];
  view.loaded = true;
  const cx = context("open");
  view.open(row, cx);
  assert.match(textOf(view.render(context("r"))), /Reading…\n|Reading…$/);
  await cx.tasks[0](context("task"));
  const drawn = textOf(view.render(context("r")));
  assert.doesNotMatch(drawn, /^Reading…$/m);
  assert.match(drawn, /No text in this file/);
  view.toggle();
  assert.equal(fake.shared["library.read"]?.[row.path], 5);
});

test("library: a file still being read, or unreadable, cannot be marked", async () => {
  const { view } = library();
  fake.files = {};
  const cx = context("open");
  view.open(row, cx);
  view.mark(true);
  await cx.tasks[0](context("task"));
  view.mark(true);
  assert.equal(fake.shared["library.read"], undefined);
});

const SNAPSHOT = "/h/.local/share/agent-tickets/my-tickets.json";
// Loads a good snapshot, then reads again with `after` in its place (undefined: the file is gone).
async function reread(after) {
  fake.files = { [SNAPSHOT]: JSON.stringify({ tickets: [{ key: "AA-1", summary: "old summary", status: "Blocked", needsMe: true }] }) };
  const view = new Tickets();
  view.init({}, context("init"));
  await view.load(context("load"));
  assert.match(textOf(view.render(context("r"))), /old summary/);
  fake.files = after === undefined ? {} : { [SNAPSHOT]: after };
  await view.load(context("load"));
  return textOf(view.render(context("r")));
}

test("tickets: a vanished snapshot clears the rows and says it is missing", async () => {
  const drawn = await reread(undefined);
  assert.doesNotMatch(drawn, /old summary|need.? you|1 open/);
  assert.match(drawn, /No snapshot yet/);
});

test("tickets: an unreadable snapshot stops being shown as current", async () => {
  const drawn = await reread(new Error("EACCES"));
  assert.doesNotMatch(drawn, /old summary|need.? you|1 open/);
  assert.match(drawn, /Cannot read/);
});

const space = (id, name, machine, active = false) => ({ id, name, machine, active });
function land(address, spaces) {
  fake.spaces = spaces;
  fake.calls.length = 0;
  Roster.prototype.go.call({}, { address });
  assert.deepEqual(fake.calls.at(-1), ["terminal.peek", { terminal: address }]);
  return fake.calls.filter(([n]) => n === "space.select").map(([, a]) => a.id);
}

test("roster: a local peek shows this machine's Agents space", () => {
  assert.deepEqual(land("t3", [space("vps/s1", "Agents", "vps"), space("s2", "Agents", null)]), ["s2"]);
});

test("roster: a remote peek shows that machine's Agents space", () => {
  assert.deepEqual(land("vps/t3", [space("s2", "Agents", null), space("vps/s1", "Agents", "vps")]), ["vps/s1"]);
});

test("roster: with no Agents space on that machine, the view stays", () => {
  assert.deepEqual(land("vps/t3", [space("s2", "Agents", null), space("vps/s9", "api", "vps")]), []);
});

test("roster: of two Agents spaces, the shown one wins", () => {
  assert.deepEqual(land("t3", [space("s1", "Agents", null), space("s2", "Agents", null, true)]), ["s2"]);
});
