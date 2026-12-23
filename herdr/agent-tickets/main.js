// My tickets: a one-page read of the Jira tickets assigned to you, prototype
// stage. It never talks to Jira itself: it reads a snapshot file that an agent
// session writes separately with a read-only Jira tool, the same way agent-roster
// reads the agent board's sessions file instead of polling every terminal live.
//   dot | key | needs-you | PR | summary | status | age
// "Needs you" is Jira's own "Blocked" status, nothing inferred. "PR" is a
// best-effort number pulled with a regex out of the ticket's latest comment
// text (which the snapshot truncates), not a structured Jira field: it is
// often missing even when a PR exists. Both limits are named in the footer.
//
// It reads and shows, and opens Jira/GitHub links in the system browser. It
// runs no other program, reaches no network itself, types into no terminal,
// and writes nothing back to Jira or to the snapshot file.
// Opens as a popup (`mod.open`) or as a pane (`pane.split {mod}`, `tab.new {mod}`).

import { View, div } from "gpui-kit";
import { v_flex, h_flex, InputState, Input, ScrollHandle } from "gpui-base";
import { theme, home, readTextFile, exec, props, closeOverlay } from "herdr";

// Under the home folder: written by a Claude/Codex session with a read-only Jira
// tool, not by this mod. See README.md beside this file for how to refresh it.
const SNAPSHOT_FILE = ".local/share/agent-tickets/my-tickets.json";
const RELOAD_EVERY = 5 * 60000;
const ROW = 22;

function parseJson(s) {
  try { return JSON.parse(s); } catch { return null; }
}

function ago(ms) {
  const m = Math.floor(ms / 60000);
  if (m < 1) return "<1m";
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  return h < 24 ? `${h}h` : `${Math.floor(h / 24)}d`;
}

// Sort: needs-you first, then in-flight (In Progress/In Review/Blocked), then
// not-started, then anything Jira already calls done; newest within each.
function rank(tk) {
  if (tk.needsMe) return 0;
  if (tk.statusCategory === "indeterminate") return 1;
  if (tk.statusCategory === "new") return 2;
  return 3;
}

function statusColor(tk, t) {
  if (tk.needsMe) return t.blocked;
  if (tk.statusCategory === "done") return t.done;
  if (tk.statusCategory === "indeterminate") return t.working;
  return t.dim;
}

export default class Tickets extends View {
  init(_props, cx) {
    this.doc = null;
    this.error = null;
    this.query = "";
    this.sel = null;
    this.handle = cx.focus_handle();
    this.scroll = ScrollHandle.new();
    this.input = InputState.new({ placeholder: "Filter: key, summary, status, label" });
    this.input.on("change", (_e, cx) => {
      const value = this.input.value();
      if (value === this.query) return;
      this.query = value;
      cx.notify();
    });
    if (props()?.overlay) this.input.focus();
    cx.spawn((cx) => this.load(cx));
    cx.timer.every(RELOAD_EVERY, (cx) => cx.spawn((cx) => this.load(cx)));
  }

  async load(cx) {
    const path = `${home()}/${SNAPSHOT_FILE}`;
    try {
      const text = await readTextFile(path);
      const doc = parseJson(text);
      this.doc = doc;
      // null text: the file is not there.
      this.error = doc ? null : text === null ? `No snapshot yet at ~/${SNAPSHOT_FILE}.` : `${path} isn't valid JSON.`;
    } catch {
      // Rows from an earlier read would pass for current, so they go.
      this.doc = null;
      this.error = `Cannot read ~/${SNAPSHOT_FILE}.`;
    }
    cx.notify();
  }

  openUrl(url) {
    if (!url) return;
    this.task = (async () => { try { await exec("open", [url]); } catch {} })();
  }

  key(e, cx) {
    const overlay = props()?.overlay;
    if (e.key === "escape" && overlay) {
      closeOverlay(overlay);
      cx.stop_propagation();
      cx.notify();
    }
  }

  render(cx) {
    const t = theme();
    const overlay = props()?.overlay;
    const z = Number(props()?.scale) || 1;
    const px = (n) => Math.round(n * z * 10) / 10;
    const now = Date.now();

    const tickets = this.doc?.tickets ?? [];
    const terms = this.query.toLowerCase().split(/\s+/).filter(Boolean);
    const hay = (tk) => [tk.key, tk.summary, tk.status, tk.issuetype, tk.priority, ...(tk.labels ?? [])]
      .filter(Boolean).join(" ").toLowerCase();
    const matched = tickets.filter((tk) => terms.every((q) => hay(tk).includes(q)));
    const shown = [...matched].sort((a, b) => rank(a) - rank(b) || (a.updated < b.updated ? 1 : -1));
    const needsCount = tickets.filter((tk) => tk.needsMe).length;

    const cell = (s, color) => {
      const el = div().truncate();
      return s ? el.text_color(color ?? t.dim).child(String(s)) : el;
    };
    const fixed = (width, el) => el.w(px(width)).flex_none();
    const grow = (el) => el.flex_1().min_w(0);

    const head = h_flex().h(px(16)).flex_none().px(px(8)).gap(px(8)).items_center().text_size(px(9.5))
      .child(fixed(8, div()))
      .child(fixed(104, cell("key")))
      .child(fixed(50, cell("pr")))
      .child(grow(cell("summary")))
      .child(fixed(90, cell("status")))
      .child(fixed(34, cell("for").text_right()));

    const you = () => div().flex_none().px(px(4)).rounded(px(3)).text_size(px(9)).font_semibold()
      .text_color(t.blocked).bg(`${t.blocked}26`).child("you");

    const row = (tk) => h_flex()
      .id(`tk-${tk.key}`)
      .h(px(ROW))
      .flex_none()
      .px(px(8))
      .gap(px(8))
      .items_center()
      .rounded(px(4))
      .cursor_pointer()
      .hover((s) => s.bg(t.hover))
      .tooltip(tk.summary)
      .on_click((_e, cx) => { this.openUrl(tk.url); cx.notify(); })
      .child(h_flex().w(px(8)).flex_none().items_center().justify_center()
        .child(div().size(px(7)).rounded(px(4)).bg(statusColor(tk, t))))
      .child(h_flex().w(px(104)).flex_none().gap(px(4)).items_center().overflow_hidden()
        .child(div().min_w(0).truncate().font_medium().text_color(t.foreground).child(tk.key))
        .when(Boolean(tk.needsMe), (el) => el.child(you())))
      .child(h_flex().w(px(50)).flex_none().items_center()
        .when(Boolean(tk.pr), (el) => el.child(
          div().id(`tk-pr-${tk.key}`).px(px(4)).rounded(px(3)).border(1).border_color(t.input)
            .text_size(px(9.5)).text_color(t.foreground).cursor_pointer().hover((s) => s.bg(t.hover))
            .tooltip("Open this PR (number read out of a Jira comment, may be stale or missing)")
            .on_click((_e, cx) => { cx.stop_propagation(); this.openUrl(tk.pr.url); cx.notify(); })
            .child(`#${tk.pr.number}`),
        )))
      .child(grow(cell(tk.summary, t.foreground)))
      .child(fixed(90, cell(tk.status, statusColor(tk, t))))
      .child(fixed(34, cell(tk.updated ? ago(now - Date.parse(tk.updated)) : "", t.dim).text_right()));

    const bar = h_flex().h(px(26)).flex_none().px(px(8)).gap(px(10)).items_center()
      .child(h_flex().flex_1().min_w(0).h(px(20)).px(px(6)).items_center().rounded(px(5))
        .border(1).border_color(this.query ? t.accent : t.input).bg(t.surface)
        .child(Input.new(this.input).flex_1().h_full().text_size(px(11)).text_color(t.foreground)))
      .when(needsCount > 0, (el) => el.child(div().flex_none().font_semibold().text_color(t.blocked)
        .child(`${needsCount} need${needsCount === 1 ? "s" : ""} you`)))
      .child(div().flex_none().text_color(t.dim)
        .child(terms.length ? `${shown.length} of ${tickets.length}` : `${tickets.length} open`));

    const footerText = this.error
      ? this.error
      : this.doc
        ? `Snapshot from ${this.doc.fetched_at ?? "an unknown time"} \u00b7 ${this.doc.identity?.displayName ?? "unknown user"} \u00b7 not live \u00b7 PR numbers are best-effort, read out of Jira comments`
        : "Loading…";
    const footer = div().flex_none().px(px(8)).py(px(5)).text_size(px(10)).text_color(t.dim).whitespace_normal().child(footerText);

    const list = v_flex().id("tk-list").min_h(0).overflow_y_scrollbar().track_scroll(this.scroll)
      .children(shown.map(row))
      .when(tickets.length === 0, (el) => el.child(div().px(px(8)).py(px(6)).text_color(t.dim).child(
        this.error ?? "No tickets in the snapshot.",
      )))
      .when(tickets.length > 0 && shown.length === 0, (el) => el.child(div().px(px(8)).py(px(6)).text_color(t.dim).child("Nothing matches.")));

    const tall = Math.min(Math.max(shown.length, 1) * px(ROW) + px(16), 24 * px(ROW));

    return v_flex()
      .id("tickets")
      .track_focus(this.handle)
      .on_key_down((e, cx) => this.key(e, cx))
      .when(Boolean(overlay), (el) => el.w_full().min_h(0).p(px(6)).bg(t.popover))
      .when(!overlay, (el) => el.size_full().min_h(0).bg(t.background))
      .text_size(px(11))
      .text_color(t.foreground)
      .child(bar)
      .child(head)
      .child(overlay ? list.h(tall) : list.flex_1())
      .child(footer);
  }
}
