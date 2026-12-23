// MODS=<folder holding library/> node --test scan.test.mjs
// Runs the Library's real shell script against throwaway home folders.
import test from "node:test";
import assert from "node:assert/strict";
import { execFileSync } from "node:child_process";
import { mkdtempSync, mkdirSync, writeFileSync, symlinkSync, readFileSync, renameSync, utimesSync, rmSync, realpathSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { load } from "./stubs.mjs";

const { SCAN } = await load("library/scan.js");
const { parseList, parseHeads, authorOf, titleOf, tagOf } = await load("library/parse.js");

const made = [];
process.on("exit", () => made.forEach((d) => rmSync(d, { recursive: true, force: true })));

function put(home, path, body = `# ${path}\nFrom Opus 5.5\nlibrary: review\n\nbody`) {
  const full = join(home, path);
  mkdirSync(dirname(full), { recursive: true });
  writeFileSync(full, body);
  utimesSync(full, 1700000000, 1700000000);
}
const link = (home, path, target) => { mkdirSync(dirname(join(home, path)), { recursive: true }); symlinkSync(join(home, target), join(home, path)); };

// A home with a space in its name. `linkedWork` keeps the same work tree elsewhere, behind ~/wt.
function fixture(linkedWork) {
  const root = realpathSync(mkdtempSync(join(tmpdir(), "library scan ")));
  made.push(root);
  const home = join(root, "home");
  for (const p of ["wt/top.md", "wt/proj/NOTES.md", "wt/proj/README.md", "wt/x.out/REPORT.md", "wt/x.out/deep/more.md"]) put(home, p);
  put(home, "outside/nested/N.md");
  link(home, "wt/linked-worktree", "outside/nested");
  link(home, "wt/x.out/linked-folder", "outside/nested");
  link(home, "wt/linked-note.md", "outside/nested/N.md");
  // Profiles: two real, aliases that sort before and after their target, one kept outside
  // ~/.claude* behind two aliases, one whose memory folder itself is a link.
  put(home, ".claude/memory/a.md");
  put(home, ".claude-one/memory/b.md");
  put(home, ".claude-one/memory/sub/c.md");
  link(home, ".claude-a-alias", ".claude-one");
  link(home, ".claudeone", ".claude-one");
  put(home, "elsewhere/profile/memory/d.md");
  link(home, ".claude-ext", "elsewhere/profile");
  link(home, ".claude-ext2", "elsewhere/profile");
  link(home, ".claude-memlink/memory", ".claude-one/memory");
  link(home, ".claude-stray/memory", "outside/nested");
  link(home, ".claude-dead", "nowhere");
  put(home, ".team-notes/s.md");
  link(home, ".claude-one/memory/shared", ".team-notes");
  if (linkedWork) {
    renameSync(join(home, "wt"), join(root, "work"));
    symlinkSync(join(root, "work"), join(home, "wt"));
  }
  return home;
}

function scan(home) {
  const run = (mode) => execFileSync("sh", ["-c", SCAN, "library", mode], { env: { HOME: home, PATH: "/usr/bin:/bin" }, encoding: "utf8" });
  const heads = parseHeads(run("heads"));
  const rows = parseList(run("list")).map((d) => {
    const head = heads.get(d.path) ?? [];
    return { kind: d.kind, path: d.path.slice(home.length + 1), title: titleOf(head, d.path), tag: tagOf(head), by: authorOf(head)?.model ?? null, text: readFileSync(d.path, "utf8"), size: d.size };
  }).sort((a, b) => (a.kind + a.path).localeCompare(b.kind + b.path));
  return { rows, heads: [...heads.keys()].map((p) => p.slice(home.length + 1)).sort() };
}
const listing = (s) => s.rows.map((r) => `${r.kind} ${r.path}`);

test("scan: a linked ~/wt gives the same list, headers and text as a real one", () => {
  const real = scan(fixture(false)), linked = scan(fixture(true));
  for (const want of ["reports wt/top.md", "notes wt/proj/NOTES.md", "reports wt/x.out/REPORT.md", "reports wt/x.out/deep/more.md"]) {
    assert.ok(listing(real).includes(want), `real is missing ${want}`);
    assert.ok(listing(linked).includes(want), `linked is missing ${want}`);
  }
  assert.deepEqual(linked, real);
});

test("scan: each memory file is listed once, and a linked profile is skipped", () => {
  // The public scan reads no profile reached through a link, so .claude-ext (kept
  // outside ~/.claude*) and both aliases of .claude-one are left out.
  const got = scan(fixture(false));
  const memory = listing(got).filter((l) => l.startsWith("memory "));
  assert.deepEqual(memory, [
    "memory .claude-one/memory/b.md",
    "memory .claude-one/memory/sub/c.md",
    "memory .claude/memory/a.md",
  ]);
  assert.deepEqual(got.heads.filter((p) => p.startsWith(".claude")), memory.map((l) => l.slice(7)).sort());
});

test("scan: nested links stay out, and folders outside the scanned roots aren't listed", () => {
  const got = listing(scan(fixture(false)));
  assert.deepEqual(got.filter((l) => /N\.md|linked|stray|memlink/.test(l)), []);
  assert.deepEqual(got.filter((l) => l.endsWith("s.md") && !l.endsWith("NOTES.md")), []);
  assert.ok(!got.some((l) => l.endsWith("README.md")));
});
