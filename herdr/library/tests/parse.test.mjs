// node tests/parse.test.mjs : plain asserts, no framework. Every sample line is shaped like a
// real report or memory header, cut down to its first line; the names are made up.
import assert from "node:assert/strict";
import { tagOf, DEFAULT_TAG, TAGS, authorOf, parseNames, folderModel, titleOf, stateOf, forReader, placeOf, parseList, parseHeads, findModel } from "../parse.js";

const personas = parseNames("| Name | Profile or persona | Since |\n| --- | --- | --- |\n| Dana | Opus 4.8 | 2026-01-05 |\n| Ada | Fable 5.2 | 2026-01-05 |\n| Iris | Astra 6.3 | 2026-01-05 |\n| Hale | Opus 5 | 2026-01-05 |\n| Juno | Terra 6 (gpt-6-terra profile) | 2026-01-05 |\n| Cal | Sol 6.1 | 2026-01-05 |\n");
assert.equal(personas.get("Juno"), "Terra 6");
assert.equal(personas.size, 6);

const who = (...lines) => authorOf(lines, personas);
const label = (a) => (a ? `${a.persona}|${a.model}` : null);

// Yes: it says who wrote it.
assert.equal(label(who("# Brief", "From Sonnet 5.6 (Herdr terminal t9), the builder")), "|Sonnet 5.6");
assert.equal(label(who("# T", "Written 2026-01-07 by Opus 5.5 at Sam's ask.")), "|Opus 5.5");
assert.equal(label(who("# T", "Checked 2026-01-08 by Fable 5.2 unless marked.")), "|Fable 5.2");
assert.equal(label(who("# T", "Last updated 2026-01-09 by Sol. The parser is")), "|Sol");
assert.equal(label(who("# T", "Merged by Ada (t7), 2026-01-10")), "Ada|Fable 5.2");
assert.equal(label(who("# T", "Written by Ada (Fable 5.2, Herdr terminal t7)")), "Ada|Fable 5.2");
assert.equal(label(who("# T", "Opus 5 (Bea), 2026-01-11, for the reviewer")), "|Opus 5");
assert.equal(label(who("# T", "Sonnet 4.6, 2026-01-12, responding to the brief.")), "|Sonnet 4.6");
assert.equal(label(who("# T", "Claude Sonnet 4.6, 2026-01-12, for Sam")), "|Sonnet 4.6");
assert.equal(label(who("# T", "**Cal — GPT-6.1 Sol (`gpt-6.1-sol`), 2026-01-13.** Read-only")), "Cal|Sol 6.1");
assert.equal(label(who("# T", "Dana (Opus 4.8, t12), 2026-01-14.")), "Dana|Opus 4.8");
assert.equal(label(who("# T", "Iris · Jan 15 · Second read of the parser")), "Iris|Astra 6.3");
assert.equal(label(who("# T", "2026-01-15 · Astra 6.3 (Iris) · Loader")), "|Astra 6.3");
assert.equal(label(who("---", "name: x", "description: By Fable 5", "---", "author: Haiku 5.5, 2026-01-16")), "|Haiku 5.5");

// No: a model is the subject, or someone ordered the work.
assert.equal(who("# T", "Fable 5.2 asked (1/10) for a dry run first"), null);
assert.equal(who("# T", "Opus 4.5 (and Sonnet 4.5) were dropped from the picker on 2026-01-02"), null);
assert.equal(who("# T", "Haiku 4.5's notes list two bugs Sam found."), null);
assert.equal(who("# T", "1. **Opus 4.6 has never opened the settings page."), null);
assert.equal(who("# T", "Merged 2026-01-03 from four Sonnet 5 feedback notes."), null);
assert.equal(who("# Review of Opus 5.6's plan", "Some text"), null);
assert.equal(who("# T", "Lens: UX. Requested by Dana (t12) for the roster."), null);
assert.equal(who("Hi Opus. Sonnet 4.5 again (read-only profile), running you headless"), null);
assert.equal(who(), null);

assert.deepEqual(findModel("gpt-6-luna"), { label: "Luna 6", index: 0 });
assert.equal(findModel("by Sol", { bare: true })?.label, "Sol");
assert.equal(findModel("by Sol"), null);

assert.equal(folderModel("/Users/b/.claude-opus45/memory/x.md"), "Opus 4.5");
assert.equal(folderModel("/Users/b/.claude-sonnet46/memory/a/b.md"), "Sonnet 4.6");
assert.equal(folderModel("/Users/b/.claude-haiku4/memory/x.md"), "Haiku 4");
assert.equal(folderModel("/Users/b/.claudesonnet/memory/x.md"), "Sonnet");
assert.equal(folderModel("/Users/b/.claude/memory/x.md"), "default profile");
assert.equal(folderModel("/Users/b/wt/x/memory/x.md"), "");

assert.equal(titleOf(["---", "name: foo", "description: A thing", "---", "# Real `title` **here**"], "/a/b.md"), "Real title here");
assert.equal(titleOf(["---", "name: foo", "description: A thing", "---", "text"], "/a/b.md"), "A thing");
assert.equal(titleOf(["no heading"], "/a/notes-1221.md"), "notes-1221");
// A front-matter description is often quoted in the file; the quotes are not part of the title.
assert.equal(titleOf(["---", "name: foo", 'description: "Standing space for notes, preferences..."', "---"], "/a/b.md"), "Standing space for notes, preferences...");
assert.equal(titleOf(["---", "description: 'Reference: where it is'", "---"], "/a/b.md"), "Reference: where it is");

assert.equal(stateOf({}, "/a", 5000), "unread");
assert.equal(stateOf({ "/a": 5 }, "/a", 5000), "read");
assert.equal(stateOf({ "/a": 5 }, "/a", 5999), "read");
assert.equal(stateOf({ "/a": 5 }, "/a", 6000), "changed");

assert.equal(forReader("a ![alt](http://x/y.png) b"), "a [image: alt] b");
assert.equal(forReader("a ![alt][r] b"), "a [image: alt] b");
assert.equal(forReader("---\nname: x\n---\nbody"), "```yaml\nname: x\n```\nbody");
assert.match(forReader("x".repeat(20), 10), /cut here: 10 more/);
assert.equal(forReader("a\r\nb"), "a\nb");

assert.equal(placeOf("/Users/b/wt/review-0101.out/ws/x.md", "/Users/b"), "review-0101.out/ws");
assert.equal(placeOf("/Users/b/.claude-opus45/memory/x.md", "/Users/b"), "~/.claude-opus45/memory");

assert.deepEqual(parseList("100\t42\treports\t/Users/b/a.md\nbad\n7\tx\tnotes\t/p\n"), [{ mtime: 100000, size: 42, kind: "reports", path: "/Users/b/a.md" }]);
const heads = parseHeads("\x1e/a.md\n# One\nl2\n\x1e/b.md\n# Two\n");
assert.deepEqual(heads.get("/a.md"), ["# One", "l2", ""]);
assert.deepEqual(heads.get("/b.md"), ["# Two", ""]);
// Tags: one line near the top.
assert.deepEqual(TAGS, ["attention", "review", "internal"]);
assert.equal(tagOf(["# T", "library: attention", "text"]), "attention");
assert.equal(tagOf(["library: review"]), "review");
assert.equal(tagOf(["Library: Internal"]), "internal");
assert.equal(tagOf(["<!-- library: review -->", "# T"]), "review");
assert.equal(tagOf(["---", "name: x", "library: internal", "---"]), "internal");
assert.equal(tagOf(["# T", "  library:   attention  "]), "attention");
assert.equal(tagOf(["# T", "text", "the library: attention tag goes first"]), null);
assert.equal(tagOf(["# T", "```", "library: attention", "```"]), null);
assert.equal(tagOf(["# T", "library: urgent"]), null);
assert.equal(tagOf(["# T", "library:attention"]), "attention");
assert.equal(tagOf([...Array(12).fill("x"), "library: attention"]), null);
assert.equal(tagOf([]), null);
assert.equal(tagOf(["library: review", "library: attention"]), "review");
assert.equal(DEFAULT_TAG.memory, "internal");
assert.equal(DEFAULT_TAG.reports, "review");
for (const k of ["reports", "notes", "memory"]) assert.ok(TAGS.includes(DEFAULT_TAG[k]), k);
// The tag line is not shown in the reader; a similar line in prose is kept.
assert.equal(forReader("# T\nlibrary: attention\nbody"), "# T\nbody");
assert.equal(forReader("library: review\n# T"), "# T");
assert.equal(forReader("# T\ntext\nthe library: attention tag"), "# T\ntext\nthe library: attention tag");
console.log("parse.test.mjs: all assertions passed");
