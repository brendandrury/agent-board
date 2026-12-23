// Library: the markdown documents agents leave around this Mac, newest first, in one list.
// Reports and briefs under ~/wt/*.out, notes in worktrees, and Claude Code's and Codex's memory
// folders. Select one to read it formatted; "Mark read"
// records that you have. A document written after you marked it shows as "changed".
//
//   dot | title | folder | who wrote it | age
//
// Who wrote it is a guess from the document's first lines (or, for a profile's memory, from the
// profile's folder). The reader shows the line it went on, or says it found none.
//
// It reads and lists; it writes nothing to any document. It runs one shell script (find, stat,
// awk; scan.js), reaches no network, and sends no document anywhere. Images in a document are
// not rendered, raw HTML is shown as text, and links in the text are not followed. The one
// thing it keeps is which documents you marked and when they were last written, as a Herdr
// shared value ("library.read": path -> seconds); paths only, never contents.
// Opens as a popup (`mod.open`) or as a pane (`pane.split {mod}`, `tab.new {mod}`; props { open: path }
// starts on one document). Commands for key bindings: library.next, prev, mark, unmark, unread, top, end,
// filter. In the list, m marks, n goes to the next unread, Home and End go to the ends of the document.

import { View, div } from "gpui-kit";
import { v_flex, h_flex, InputState, Input, ScrollHandle, TextView } from "gpui-base";
import { exec, readTextFile, home, theme, settings, props, shared, setShared, closeOverlay, nextCommand, checking, window } from "herdr";
import { SCAN } from "./scan.js";
import { parseList, parseHeads, parseNames, authorOf, folderModel, titleOf, tagOf, TAGS, DEFAULT_TAG, placeOf, basename, stateOf, forReader, ago, when, bytes } from "./parse.js";

// Shared value: where the "read" marks live. Path -> the file's mtime in seconds when it was marked.
const READ = "library.read";
// Shared value: which tags are listed. Internal is off until asked for.
const SHOW = "library.show";
const SHOW_DEFAULT = { attention: true, review: true, internal: false };
const TAG_NAME = { attention: "Attention", review: "Review", internal: "Internal" };
const TAG_TIP = {
  attention: "library: attention. Needs your attention",
  review: "library: review. Would like your review; not urgent or mandatory",
  internal: "library: internal. For agents only (the default for memory and notes written for agents)",
};
// Optional, under the home folder: a Markdown table of nicknames by model (| Ada | Opus 4.5 |),
// the same file the roster reads. It helps guess who wrote a document.
const NAMES_FILE = "agent-names/claimed-names.md";
// How often the lists are read again while the window is up, and how many rows are drawn.
const EVERY = 30000;
const LIMIT = 400;
const ROW = 22;
// A popup is as wide and tall as mod.json says (a share of the window). The window is small in
// these units: at zoom 1.2 on a retina screen it was 1067 x 684, so the first versions, at 1180 px
// wide, ran past its right edge. Nothing here may assume a width.
// At least this wide (px at zoom 1) the document sits beside the list; narrower, it replaces it.
const WIDE = 880;

const KINDS = [
  ["all", "All"],
  ["reports", "Reports"],
  ["notes", "Worktree notes"],
  ["memory", "Model memory"],
];
const KIND_NAME = Object.fromEntries(KINDS);
const KIND_TIP = {
  all: "Every document found",
  reports: "~/wt/*.out: what agents wrote for you, briefs, reviews, logs",
  notes: "Markdown at the top of a worktree (not the repo's own README, AGENTS, CLAUDE)",
  memory: "Claude Code and Codex memory: ~/.claude*/memory, ~/.claude*/projects/*/memory, ~/.codex*/memories",
};

export default class Library extends View {
  init(_props, cx) {
    this.docs = [];
    this.personas = new Map();
    this.scanning = false;
    this.loaded = false;
    this.scannedAt = 0;
    this.error = null;
    this.query = "";
    this.kind = "all";
    this.unreadOnly = false;
    // The open document's path, and what the reader has of it: { path, mtime, text, error }.
    this.sel = null;
    this.doc = null;
    this.visible = [];
    this.beside = false;
    this.copied = false;
    // props { open: "/path/to.md" }: open that document once the first scan has found it, so
    // `herdr-app do tab.new --mod library --props '{"open":"..."}'` hands someone a document.
    this.pendingOpen = typeof props()?.open === "string" ? props().open : null;
    this.handle = cx.focus_handle();
    this.scroll = ScrollHandle.new();
    // The reader's body: a 1 px marker first and last, so `scroll_to_item` can reach the ends.
    this.bodyScroll = ScrollHandle.new();
    this.input = InputState.new({ placeholder: "Filter: title, who wrote it, folder" });
    this.input.on("change", (_e, cx) => {
      const value = this.input.value();
      if (value === this.query) return;
      this.query = value;
      cx.notify();
    });
    this.input.on("submit", (_e, cx) => this.open(this.target(), cx));
    cx.spawn((cx) => this.scan(cx));
    cx.timer.every(EVERY, (cx) => {
      if (window()?.visible === false) return;
      cx.spawn((cx) => this.scan(cx));
    });
    if (props()?.overlay) {
      this.input.focus();
      cx.timer.after(600, () => this.input.focus());
    }
    if (checking()) return;
    cx.spawn(async (cx) => {
      for (;;) {
        const c = String(await nextCommand());
        const command = c.slice(c.lastIndexOf(".") + 1);
        // Keys can be bound to these in keys.json ("alt-j": "library:next"), and `herdr-app do library.next` sends one.
        if (command === "focus" || command === "filter") this.input.focus();
        else if (command === "next" || command === "prev") this.step(command === "next" ? 1 : -1, cx);
        else if (command === "mark") this.toggle();
        else if (command === "unmark") this.mark(false);
        else if (TAGS.includes(command)) setShared(SHOW, { ...SHOW_DEFAULT, ...(shared(SHOW) ?? {}), [command]: !{ ...SHOW_DEFAULT, ...(shared(SHOW) ?? {}) }[command] });
        else if (command === "top") this.bodyScroll.scroll_to_item(0);
        else if (command === "end") this.bodyScroll.scroll_to_item(2);
        else if (command === "unread") this.goTo(this.nextUnread(), cx);
        cx.notify();
      }
    });
  }

  // One pass over the places: list, first lines, and the names table, in parallel.
  async scan(cx) {
    if (this.scanning) return;
    this.scanning = true;
    try {
      const run = (mode) => exec("sh", ["-c", SCAN, "library", mode], { timeout: 60000 });
      const [list, heads, names] = await Promise.all([run("list"), run("heads"), readTextFile(`${home()}/${NAMES_FILE}`).catch(() => null)]);
      if (names) this.personas = parseNames(names);
      if (list.code !== 0 && !list.stdout) throw new Error(list.stderr || "the scan failed");
      const first = parseHeads(heads.stdout);
      const homeDir = home();
      this.docs = parseList(list.stdout).map((d) => {
        const head = first.get(d.path) ?? [];
        const said = authorOf(head, this.personas);
        const folder = folderModel(d.path);
        const who = said ? { label: said.persona ? `${said.persona} · ${said.model || "?"}` : said.model, how: "header", line: said.line }
          : folder ? { label: folder, how: "folder", line: "" }
          : { label: "", how: "none", line: "" };
        const title = titleOf(head, d.path);
        const said_tag = tagOf(head);
        const tag = said_tag ?? DEFAULT_TAG[d.kind] ?? "review";
        const place = placeOf(d.path, homeDir);
        return { ...d, title, place, name: basename(d.path), who, tag, tagged: Boolean(said_tag), hay: `${title} ${who.label} ${place} ${basename(d.path)} ${KIND_NAME[d.kind] ?? ""} ${tag}`.toLowerCase() };
      }).sort((a, b) => b.mtime - a.mtime);
      this.scannedAt = Date.now();
      this.error = null;
      if (this.pendingOpen) {
        const want = this.docs.find((d) => d.path === this.pendingOpen);
        this.pendingOpen = null;
        if (want) this.open(want, cx);
      }
      // A document that changed under the reader is read again.
      const row = this.sel && this.docs.find((d) => d.path === this.sel);
      if (row && this.doc && this.doc.path === row.path && this.doc.mtime !== row.mtime) this.open(row, cx);
    } catch (e) {
      this.error = String(e?.message ?? e);
    } finally {
      this.scanning = false;
      this.loaded = true;
      cx.notify();
    }
  }

  // Shows a document: the reader fills in when the file has been read. A second request
  // while the first is out wins; a late answer to the first is dropped.
  open(row, cx) {
    if (!row) return;
    this.sel = row.path;
    this.copied = false;
    const doc = { path: row.path, mtime: row.mtime, text: null, error: null };
    this.doc = doc;
    this.bodyScroll.scroll_to_item(0);
    cx.notify();
    cx.spawn(async (cx) => {
      try {
        const text = await readTextFile(row.path);
        if (this.doc !== doc) return;
        if (text === null) doc.error = "This file is no longer there.";
        else if (text.includes("\0")) doc.error = "Binary file: no text to show.";
        else doc.text = forReader(text);
      } catch {
        if (this.doc === doc) doc.error = "Cannot read this file (too large, or unreadable).";
      } finally {
        if (this.doc === doc) cx.notify();
      }
    });
  }

  close(cx) {
    this.sel = null;
    this.doc = null;
    cx.notify();
  }

  // What the document being read says it is: marked at the time it was written, which the reader has.
  mark(on) {
    const d = this.doc;
    // An empty file reads as "": only null means it has not been read.
    if (typeof d?.text !== "string") return;
    const read = { ...(shared(READ) ?? {}) };
    if (on) read[d.path] = Math.floor(d.mtime / 1000);
    else delete read[d.path];
    setShared(READ, read);
  }

  // The row Enter goes to: the open one, else the first.
  target() {
    return this.visible.find((r) => r.path === this.sel) ?? this.visible[0];
  }

  // The next row down the list that is not read, wrapping round, or undefined.
  nextUnread() {
    const read = shared(READ) ?? {};
    const n = this.visible.length;
    const at = this.visible.findIndex((r) => r.path === this.sel);
    for (let i = 1; i <= n; i++) {
      const r = this.visible[(at + i + n) % n];
      if (r && r.path !== this.sel && stateOf(read, r.path, r.mtime) !== "read") return r;
    }
    return undefined;
  }

  goTo(row, cx) {
    if (!row) return;
    this.open(row, cx);
    const i = this.visible.indexOf(row);
    if (i >= 0) this.scroll.scroll_to_item(i);
  }

  // The row above or below the open one (the first or last with none open), wrapping round.
  step(dir, cx) {
    const n = this.visible.length;
    if (!n) return;
    const i = this.visible.findIndex((r) => r.path === this.sel);
    this.goTo(this.visible[i < 0 ? (dir > 0 ? 0 : n - 1) : (i + dir + n) % n], cx);
  }

  // Mark the open document read, or unread when it already is.
  toggle() {
    const d = this.doc;
    if (d) this.mark(stateOf(shared(READ) ?? {}, d.path, d.mtime) !== "read");
  }

  key(e, cx) {
    const k = e.key;
    const overlay = props()?.overlay;
    const typing = !this.handle.is_focused();
    if (k === "down" || k === "up") this.step(k === "down" ? 1 : -1, cx);
    else if (k === "escape") {
      if (this.sel && !this.beside) this.close(cx);
      else if (this.query) {
        this.input.set_value("");
        this.query = "";
      } else if (this.sel) this.close(cx);
      else if (overlay) return closeOverlay(overlay);
      else return;
    } else if (k === "enter" && !typing) this.open(this.target(), cx);
    else if (k === "/" && !typing) this.input.focus();
    else if (k === "m" && !typing) this.toggle();
    else if (k === "n" && !typing) this.goTo(this.nextUnread(), cx);
    else if (k === "home" && !typing) this.bodyScroll.scroll_to_item(0);
    else if (k === "end" && !typing) this.bodyScroll.scroll_to_item(2);
    else return;
    cx.stop_propagation();
    cx.notify();
  }

  render(cx) {
    const t = theme();
    const overlay = props()?.overlay;
    const z = Number(props()?.scale) || 1;
    const px = (n) => Math.round(n * z * 10) / 10;
    const now = Date.now();
    const read = shared(READ) ?? {};
    const clear = "#00000000";

    const terms = this.query.toLowerCase().split(/\s+/).filter(Boolean);
    const withState = this.docs.map((d) => ({ ...d, state: stateOf(read, d.path, d.mtime) }));
    const show = { ...SHOW_DEFAULT, ...(shared(SHOW) ?? {}) };
    const tagCount = Object.fromEntries(TAGS.map((g) => [g, withState.filter((d) => d.tag === g).length]));
    const listed = withState.filter((d) => show[d.tag]);
    const unread = listed.filter((d) => d.state !== "read").length;
    const counts = { all: listed.length };
    for (const d of listed) counts[d.kind] = (counts[d.kind] ?? 0) + 1;
    // Attention that is not read yet goes first; everything else is newest first.
    const first = (d) => (d.tag === "attention" && d.state !== "read" ? 0 : 1);
    const matched = listed.filter((d) => (this.kind === "all" || d.kind === this.kind) && (!this.unreadOnly || d.state !== "read") && terms.every((q) => d.hay.includes(q)))
      .sort((a, b) => first(a) - first(b));
    const shown = matched.slice(0, LIMIT);
    this.visible = shown;
    const row = this.sel ? withState.find((d) => d.path === this.sel) : null;

    const W = (this.width ?? 900) / z;
    const beside = W >= WIDE;
    this.beside = beside;
    const listW = beside ? Math.max(400, Math.min(620, Math.round(W * 0.5))) : W;
    const showList = beside || !row;
    const showReader = Boolean(row) && (beside || true);

    const col = { place: 170, who: 112, age: 34 };
    if (listW < 640) Object.assign(col, { place: 0 });
    if (listW < 400) Object.assign(col, { who: 0 });
    const fixed = (width, el) => el.w(px(width)).flex_none();
    const cell = (s, color) => (s ? div().truncate().text_color(color ?? t.dim).child(String(s)) : div());

    const dot = (state) => {
      const mark = div().size(px(7)).rounded(px(4));
      if (state === "unread") return mark.bg(t.accent);
      if (state === "changed") return mark.border(1.5).border_color(t.accent);
      return mark;
    };
    const line = (base, p) => base
      .child(fixed(10, p.dot()))
      .child(p.title().flex_1().min_w(0))
      .when(col.place > 0, (el) => el.child(fixed(col.place, p.place())))
      .when(col.who > 0, (el) => el.child(fixed(col.who, p.who())))
      .child(fixed(col.age, p.age()));

    const head = line(h_flex().h(px(16)).flex_none().px(px(8)).gap(px(8)).items_center().border_l(2).border_color(clear).text_size(px(9.5)), {
      dot: () => div(),
      title: () => cell("title"),
      place: () => cell("folder"),
      who: () => cell("written by"),
      age: () => cell("age").text_right(),
    });

    const rowEl = (d) => line(
      h_flex().id(`lib-${d.path}`).h(px(ROW)).flex_none().px(px(8)).gap(px(8)).items_center().rounded(px(4))
        .border_l(2).border_color(d.path === this.sel ? t.accent : clear)
        .when(d.path === this.sel, (el) => el.bg(t.selected))
        .cursor_pointer().hover((s) => s.bg(t.hover))
        .tooltip(`${d.place}/${d.name}\n${when(d.mtime, now)} · ${bytes(d.size)}${d.state === "changed" ? "\nwritten after you marked it read" : ""}`)
        .on_click((_e, cx) => this.goTo(d, cx)),
      {
        dot: () => h_flex().items_center().justify_center().child(dot(d.state)),
        title: () => h_flex().gap(px(6)).items_center().overflow_hidden()
          .when(d.tagged || d.tag === "attention", (el) => el.child(div().flex_none().px(px(4)).rounded(px(3)).text_size(px(9)).font_semibold()
            .text_color(d.tag === "attention" ? t.blocked : t.dim)
            .when(d.tag === "attention", (b) => b.bg(`${t.blocked}26`))
            .when(d.tag !== "attention", (b) => b.border(1).border_color(t.input))
            .child(d.tag === "attention" ? "attention" : d.tag)))
          .child(div().min_w(0).truncate().text_color(d.state === "read" ? t.muted : t.foreground).when(d.state !== "read", (el) => el.font_medium()).child(d.title)),
        place: () => cell(d.place),
        who: () => cell(d.who.label, d.who.how === "header" ? t.muted : t.dim),
        age: () => cell(ago(now - d.mtime)).text_right(),
      },
    );

    const button = (id, label, tip, act, on) => h_flex().id(id).h(px(18)).px(px(7)).flex_none().items_center().rounded(px(4)).border(1)
      .border_color(on ? t.accent : t.input).text_size(px(10)).text_color(on ? t.foreground : t.muted).cursor_pointer()
      .hover((s) => s.bg(t.hover)).tooltip(tip)
      .on_click((_e, cx) => { cx.stop_propagation(); act(cx); cx.notify(); })
      .child(label);

    const chip = ([id, label]) => button(`lib-kind-${id}`, `${label} ${counts[id] ?? 0}`, KIND_TIP[id], () => { this.kind = id; }, this.kind === id);

    const bar = h_flex().h(px(26)).flex_none().px(px(8)).gap(px(8)).items_center()
      .child(h_flex().flex_1().min_w(0).h(px(20)).px(px(6)).items_center().rounded(px(5)).border(1).border_color(this.query ? t.accent : t.input).bg(t.surface)
        .child(Input.new(this.input).flex_1().h_full().text_size(px(11)).text_color(t.foreground)))
      .children(TAGS.map((g) => button(`lib-tag-${g}`, `${TAG_NAME[g]} ${tagCount[g]}`, `${TAG_TIP[g]}. Click to ${show[g] ? "hide" : "show"} them.`, () => setShared(SHOW, { ...show, [g]: !show[g] }), show[g])))
      .child(button("lib-unread", "Unread only", "Hide documents you have marked read (changed ones stay)", () => { this.unreadOnly = !this.unreadOnly; }, this.unreadOnly))
      .child(button("lib-refresh", this.scanning ? "Reading…" : "Refresh", "Read the folders again (also every 30 s)", (cx) => cx.spawn((cx) => this.scan(cx)), false));
    const kinds = h_flex().flex_none().px(px(8)).pb(px(4)).gap(px(5)).flex_wrap().children(KINDS.map(chip));

    const note = this.error ? `Could not read the folders: ${this.error}`
      : !this.loaded ? "Reading the folders…"
      : !this.docs.length ? "No documents found."
      : !listed.length ? "All three tag buttons are off: nothing to list."
      : !shown.length ? "Nothing matches."
      : matched.length > LIMIT ? `The newest ${LIMIT} of ${matched.length} are listed: filter to find older ones.` : "";
    const list = v_flex().id("lib-list").min_h(0).overflow_y_scrollbar().track_scroll(this.scroll).children(shown.map(rowEl));
    const listPane = v_flex().h_full().min_w(0).min_h(0)
      .when(beside, (el) => el.w(px(listW)).flex_none())
      .when(!beside, (el) => el.flex_1())
      .child(head)
      .child(list.flex_1())
      .when(Boolean(note), (el) => el.child(div().id("lib-note").flex_none().px(px(8)).py(px(6)).text_color(this.error ? t.blocked : t.dim).child(note)))
      .child(div().flex_none().min_w(0).px(px(8)).py(px(4)).text_size(px(10)).text_color(t.dim).truncate()
        .child(`${shown.length} of ${matched.length} shown · ${unread} not read · ● unread ○ changed · m read · n next · / filter`));

    // The reader: header, buttons, the formatted document.
    const reader = (d) => {
      const doc = this.doc?.path === d.path ? this.doc : null;
      const state = d.state;
      const readNow = state === "read";
      const wrote = d.who.how === "header" ? `${d.who.label}, from its header: “${d.who.line}”`
        : d.who.how === "folder" ? `${d.who.label}, a guess from the profile folder it sits in`
        : "Nobody stated: no author in its first lines";
      return v_flex().id("lib-reader").h_full().flex_1().min_w(0).min_h(0).overflow_hidden().gap(px(5)).px(px(12)).py(px(8)).text_size(px(11))
        .when(beside, (el) => el.border_l(1).border_color(t.border))
        .child(h_flex().gap(px(8)).items_center().flex_none()
          .when(!beside, (el) => el.child(button("lib-back", "← List", "Back to the list (Esc)", (cx) => this.close(cx), false)))
          .child(div().flex_1().min_w(0).truncate().text_size(px(13)).font_semibold().text_color(t.foreground).child(d.title)))
        .child(div().w_full().min_w(0).flex_none().whitespace_normal().text_color(t.muted).child(wrote))
        .child(div().flex_none().truncate().text_color(t.dim).child(`${d.place}/${d.name} · ${KIND_NAME[d.kind] ?? d.kind} · written ${when(d.mtime, now)} · ${bytes(d.size)}`))
        .child(h_flex().gap(px(6)).items_center().flex_none()
          .child(div().flex_none().font_semibold().text_color(state === "read" ? t.muted : t.accent).child(state === "unread" ? "Not read" : state === "changed" ? "Changed since you read it" : "Read"))
          .child(div().flex_none().text_color(d.tag === "attention" ? t.blocked : t.dim).tooltip(d.tagged ? "The file's own library: line" : "The file has no library: line; this is the default for where it lives").child(`· ${d.tag}${d.tagged ? "" : " (default)"}`))
          .child(button("lib-mark", readNow ? "Mark unread" : "Mark read", readNow ? "Forget that you read it (m)" : "Record that you read it as it is now (m)", () => this.mark(!readNow), false))
          .child(button("lib-next", "Next unread ›", "Open the next document in the list that is not read (n)", (cx) => this.goTo(this.nextUnread(), cx), false))
          .child(button("lib-copy", this.copied ? "Copied" : "Copy path", "Put the file's path on the clipboard", (cx) => {
            cx.write_to_clipboard(d.path);
            this.copied = true;
            cx.timer.after(1500, (cx) => { this.copied = false; cx.notify(); });
          }, false)))
        .child(v_flex().id("lib-body").flex_1().min_h(0).overflow_y_scrollbar().track_scroll(this.bodyScroll).rounded(px(6)).border(1).border_color(t.border).bg(t.surface).px(px(12)).py(px(8))
          .child(div().h(px(1)).flex_none())
          .child(doc?.text?.trim() === "" ? div().text_color(t.dim).child("No text in this file.")
            : doc?.text ? TextView.markdown(`lib-md-${d.path}-${d.mtime}`, doc.text).raw_html(false).selectable(true).on_link_click(() => {})
            : div().text_color(doc?.error ? t.blocked : t.dim).child(doc?.error ?? "Reading…"))
          .child(div().h(px(1)).flex_none()));
    };

    const root = v_flex().id("library").track_focus(this.handle).on_key_down((e, cx) => this.key(e, cx))
      .on_size_change((size, cx) => {
        const width = size.width / (Number(settings()?.zoom) || 1);
        if (Math.abs(width - (this.width ?? 0)) < 1) return;
        this.width = width;
        cx.notify();
      })
      .when(Boolean(overlay), (el) => el.size_full().min_h(0).overflow_hidden().p(px(6)).bg(t.popover))
      .when(!overlay, (el) => el.size_full().min_h(0).bg(t.background))
      .text_size(px(11)).text_color(t.foreground)
      .child(bar).child(kinds);
    const checkRow = checking() && !row && shown[0] ? { ...shown[0] } : null; // the checker has no click: draw a reader once
    const open = row ?? checkRow;
    return root.child(h_flex().flex_1().min_h(0).min_w(0).overflow_hidden().items_stretch()
      .when(showList, (el) => el.child(listPane))
      .when(Boolean(open) && showReader && (beside || !showList || checking()), (el) => el.child(reader(open))));
  }
}
