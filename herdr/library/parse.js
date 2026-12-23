// Pure helpers for the Library mod. No herdr imports, so node can test them
// (tests/parse.test.mjs). main.js does the drawing and the running of programs.

const FAMILY = "Fable|Opus|Sonnet|Haiku|Astra|Sol|Terra|Luna|Gemma|Codex";
const cap = (s) => s.charAt(0).toUpperCase() + s.slice(1).toLowerCase();
const escapeRe = (s) => s.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");

// The first model named in a string: "GPT-6.1 Sol" -> "Sol 6.1", "opus 5.5" -> "Opus 5.5".
// A bare family ("by Sol") only counts with `bare`, which callers allow right after a cue word.
export function findModel(s, { bare = false } = {}) {
  let m = /\bGPT[- ]?(\d+(?:\.\d+)?)[- ](Sol|Astra|Terra|Luna)\b/i.exec(s);
  if (m) return { label: `${cap(m[2])} ${m[1]}`, index: m.index };
  m = new RegExp(`\\b(${FAMILY})(?:[ -]?(\\d+(?:\\.\\d+)?))${bare ? "?" : ""}\\b`, "i").exec(s);
  if (m) return { label: m[2] ? `${cap(m[1])} ${m[2]}` : cap(m[1]), index: m.index };
  return null;
}

// The optional names table (| Name | Profile | Since |) as Map name -> model label.
export function parseNames(md) {
  const out = new Map();
  for (const line of String(md ?? "").split("\n")) {
    const m = /^\|\s*([A-Z][A-Za-z]+)\s*\|\s*([^|]+?)\s*\|/.exec(line);
    if (!m || m[1] === "Name") continue;
    out.set(m[1], findModel(m[2])?.label ?? "");
  }
  return out;
}

// Who a document says wrote it, read from its first lines, or null. A heading is skipped:
// it names the subject, not the writer. What it finds is a guess from the text, so the
// matched line comes back too and the reader can see it. Two shapes count:
//   "by X" or a line that opens "From X" / "author: X", X being a model or a known name, a few
//     words in: "From Sonnet 5.6 (Herdr t9)", "Written 2026-01-07 by Opus 5.5", "Merged by Ada (t7)"
//   a line that opens with who, followed by punctuation and not a verb:
//     "Opus 5 (Bea), 2026-01-11", "Cal — GPT-6.1 Sol", "Dana (Opus 4.8, t12)", "Iris · Jan 15"
// "Fable 5.2 asked for a dry run" and "merged from four Sonnet 5 notes" name a subject: no match.
export function authorOf(head, personas = new Map()) {
  const names = [...personas.keys()].sort((a, b) => b.length - a.length);
  const nameRe = names.length ? new RegExp(`\\b(${names.map(escapeRe).join("|")})\\b`) : null;
  let from = 0;
  if (head[0]?.trim() === "---") {
    const end = head.findIndex((l, i) => i > 0 && l.trim() === "---");
    from = end < 0 ? head.length : end + 1;
  }
  for (const raw of head.slice(from, from + 8)) {
    if (/^\s*#/.test(raw)) continue;
    const line = raw.replace(/^[\s>*_`|-]+/, "");
    if (!line) continue;
    const found = (model, persona) => ({
      model: model ?? (persona ? personas.get(persona) || "" : ""),
      persona: persona ?? "",
      line: line.length > 140 ? `${line.slice(0, 140)}…` : line,
    });
    const cues = [...line.matchAll(/(?:\bby|^from|^author:)\s+/gi)];
    for (const cue of cues) {
      // "requested by Dana", "asked by Sam": the one who ordered it, not the writer.
      if (/\b(?:requested|asked|commissioned|invited|approved|reviewed)\s+$/i.test(line.slice(0, cue.index))) continue;
      const after = line.slice(cue.index + cue[0].length, cue.index + cue[0].length + 40);
      const model = findModel(after, { bare: true });
      const name = nameRe?.exec(after);
      const m = model && model.index <= 24 ? model : null;
      const n = name && name.index <= 24 ? name : null;
      if (m || n) return found(m?.label, n?.[1]);
    }
    const lead = line.replace(/^\d{4}-\d{2}-\d{2}\s*[·—–-]?\s*/, "").replace(/^claude\s+/i, "");
    const tail = /^\s*(?:\([^)]*\)\s*)?(?:[,—–·.:]|-\s|$)/;
    const model = findModel(lead.slice(0, 44));
    if (model && model.index === 0) {
      const rest = lead.slice(model.index).replace(/^[A-Za-z]+[ -]?\d+(?:\.\d+)?/, "");
      if (tail.test(rest)) return found(model.label);
    }
    const name = nameRe?.exec(lead.slice(0, 30));
    if (name && name.index === 0 && tail.test(lead.slice(name[0].length))) {
      const withModel = findModel(lead.slice(0, 60));
      return found(withModel?.label, name[1]);
    }
  }
  return null;
}

// A profile folder as the model it belongs to: ".claude-opus45" -> "Opus 4.5". Memory kept in
// a profile is mostly its own model's, but a note may be written for it by another.
export function folderModel(path) {
  const m = /\/\.claude(-?)([a-z]*?)(\d{0,2})\/memory\//.exec(path);
  if (!m) return "";
  const [, , family, digits] = m;
  if (!family) return digits ? "" : "default profile";
  const version = digits.length === 2 ? `${digits[0]}.${digits[1]}` : digits;
  return `${cap(family)}${version ? ` ${version}` : ""}`;
}

const tidy = (s) => s.replace(/[`*_]+/g, "").replace(/\s+#+\s*$/, "").replace(/\s+/g, " ").trim().replace(/^(["'])(.*)\1$/, "$2").replace(/^["']|["']$/g, "");
const clip = (s, n) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

// The title: the first heading in the head, else the front matter's description or name, else the file name.
export function titleOf(head, path) {
  const h = head.find((l) => /^#{1,3}\s+\S/.test(l));
  if (h) return clip(tidy(h.replace(/^#+\s+/, "")), 140);
  if (head[0]?.trim() === "---") {
    const field = (k) => {
      const l = head.find((x) => new RegExp(`^${k}:\\s*\\S`).test(x));
      return l ? tidy(l.replace(new RegExp(`^${k}:\\s*`), "")) : "";
    };
    const t = field("description") || field("name");
    if (t) return clip(t, 140);
  }
  return String(path).split("/").pop().replace(/\.md$/i, "");
}

const dirname = (p) => p.slice(0, Math.max(0, p.lastIndexOf("/")));
const basename = (p) => p.slice(p.lastIndexOf("/") + 1);
export { dirname, basename };

// "~/wt/review-0101.out/ws" shown as "review-0101.out/ws"; elsewhere "~/…" with the home prefix.
export function placeOf(path, homeDir) {
  const dir = dirname(path);
  const rel = dir === homeDir ? "~" : dir.startsWith(`${homeDir}/`) ? dir.slice(homeDir.length + 1) : dir;
  return rel.startsWith("wt/") ? rel.slice(3) : rel === "wt" ? "wt" : `~/${rel}`;
}

// The find/stat listing: one "mtime<TAB>size<TAB>kind<TAB>path" per file.
export function parseList(stdout) {
  const out = [];
  for (const line of String(stdout).split("\n")) {
    const parts = line.split("\t");
    if (parts.length < 4) continue;
    const mtime = Number(parts[0]), size = Number(parts[1]);
    if (!Number.isFinite(mtime) || !Number.isFinite(size) || !parts[3].startsWith("/")) continue;
    out.push({ mtime: mtime * 1000, size, kind: parts[2], path: parts.slice(3).join("\t") });
  }
  return out;
}

// The awk dump: "\x1e<path>\n" then that file's first lines, repeated. Map path -> lines.
export function parseHeads(stdout) {
  const out = new Map();
  for (const chunk of String(stdout).split("\x1e").slice(1)) {
    const lines = chunk.split("\n");
    out.set(lines[0], lines.slice(1));
  }
  return out;
}

// unread: never marked. changed: marked, but the file was written after. read: marked and unchanged.
export function stateOf(read, path, mtimeMs) {
  const at = read?.[path];
  if (typeof at !== "number") return "unread";
  return at >= Math.floor(mtimeMs / 1000) ? "read" : "changed";
}

// The text TextView gets. Images are dropped (a remote one could be fetched, and a document
// may hold customer data; nothing here should leave the Mac), and front matter shows as code.
export function forReader(text, limit = 150000) {
  let md = String(text).replace(/\r\n?/g, "\n");
  // The tag is shown as a label above, so the line it was read from is left out of the text.
  const lines = md.split("\n");
  const at = tagLine(lines);
  if (at >= 0) { lines.splice(at, 1); md = lines.join("\n"); }
  if (md.startsWith("---\n")) {
    const end = md.indexOf("\n---\n", 3);
    if (end > 0) md = `\`\`\`yaml\n${md.slice(4, end)}\n\`\`\`\n${md.slice(end + 5)}`;
  }
  md = md.replace(/!\[([^\]]*)\]\([^)]*\)/g, "[image: $1]").replace(/!\[([^\]]*)\]\[[^\]]*\]/g, "[image: $1]");
  if (md.length > limit) md = `${md.slice(0, limit)}\n\n… (cut here: ${md.length - limit} more characters; open the file to read the rest)`;
  return md;
}

// The tag an agent puts near the top of a file: one line, `library: attention`, `library: review`
// or `library: internal` (any case; `<!-- library: review -->` works too, and in YAML front matter).
// Only the first 12 lines are read, so a mention further down does not count.
//   attention  needs your attention
//   review     would like your review, not urgent or mandatory
//   internal   for agents only
export const TAGS = ["attention", "review", "internal"];
const TAG_LINE = /^\s*(?:<!--\s*)?library\s*:\s*(attention|review|internal)\b/i;
// Which line is the tag: in the first 12, outside a code fence; -1 for none.
function tagLine(lines) {
  let fence = false;
  for (let i = 0; i < Math.min(lines.length, 12); i++) {
    if (/^\s*(```|~~~)/.test(lines[i])) fence = !fence;
    else if (!fence && TAG_LINE.test(lines[i])) return i;
  }
  return -1;
}
export function tagOf(head) {
  const at = tagLine(head);
  return at < 0 ? null : TAG_LINE.exec(head[at])[1].toLowerCase();
}

// What an untagged file counts as. Memory and notes written for agents are internal; what agents
// write for you (reports, briefs, reviews under ~/wt) is review: visible, not urgent.
export const DEFAULT_TAG = { reports: "review", notes: "review", memory: "internal" };

export function ago(ms) {
  const m = Math.floor(ms / 60000);
  if (m < 1) return "now";
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  return h < 24 ? `${h}h` : `${Math.floor(h / 24)}d`;
}

export function when(ms, now) {
  const d = new Date(ms), n = new Date(now);
  const hm = `${d.getHours()}:${String(d.getMinutes()).padStart(2, "0")}`;
  return d.toDateString() === n.toDateString() ? `today ${hm}` : `${d.getMonth() + 1}/${d.getDate()} ${hm}`;
}

export function bytes(n) {
  return n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(n < 10240 ? 1 : 0)} KB` : `${(n / 1048576).toFixed(1)} MB`;
}
