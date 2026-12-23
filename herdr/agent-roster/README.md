# Agent roster

A small Herdr mod: every live terminal on one line, so you can tell at a glance
what each agent is, and a detail view for the selected one that says what it is
doing. It opens beside the Agents panel and changes nothing about it.

The list and the detail under a row have rendered in the live app. The side
panel, "Expand all" and "Hide Done" have passed `herdr-app check` and the Node
tests but haven't been seen rendered yet: see "Not tested".

## The list

One row per live terminal, 20 px high with 11 px text (before your zoom), with
no header row per space. The panel in the sidebar now (`drover-agents`) spends a
28 px header and a 30 px row, at 12 and 13 px text, on each agent that has a
space to itself.

| Column | Shows | When the label is unset |
| --- | --- | --- |
| dot | status colour; a ring for idle, a faint dot for no status | |
| name | the `name` label | the terminal's name (`hc run --name`), else the nickname for its model from the optional names file, else its address, dimmer |
| model | the `model` label | `--model` from the foreground command line, else from the `revive.flags` label, else from the command the terminal started with; failing all three, the program's name, dimmer |
| role | the `role` label | blank. The column is left out while no terminal has a role |
| task | the `task` label | the terminal's own title, dimmer |
| status | needs you, working, done, idle, or a dash when the program reports none | |
| for | how long it has been in that status | |
| addr | `t7` | |

- A model id is shortened: `us.anthropic.claude-fable-5-2` reads `Fable 5.2`,
  `gpt-6.3-astra` reads `Astra 6.3`.
- Nicknames are optional. If `~/agent-names/claimed-names.md` exists, each
  Markdown table row `| Ada | Opus 4.5 |` names that model. A terminal with no
  `name` label and no terminal name shows the nickname in the name column, and
  the model column then shows the model alone. A terminal that has a name of
  its own keeps it, and the nickname follows the model (`build-helper`,
  `Opus 4.5 Ada`). Every session of one model shows the same nickname.
- A title used as the task loses the ` | <folder>` that Codex puts on the end.
  At home that folder is your user name. Any other ` | ` in a title stays.
- A small `you` after the name marks a row that waits on you: filled when the
  session is blocked now, outlined when only the agent board's last filing says
  so.
- A helper started by another agent says whose it is: `helper of t7`.
- Order: needs you, then working, then done, idle, and no status. Inside each
  group rows stay in the order the terminals were made (`t19` before `t1b`), so
  a row moves only when its status does.
- A bar at the left edge marks the terminal the keyboard was in. The filled row
  is the selected one.
- The top line has the filter box and the counts (`1 needs you`, `3 working`,
  `13 live`). Until some terminal carries a role or a task, the bottom line says
  how to set one.
- Hovering a row shows its space and tab, and what the agent last said it was
  doing.
- A narrow list drops columns in this order: role and "for" below 560 px, task
  and the status word below 440 px, model below 300 px.
- **"for" is blank on a terminal that has no pane**, such as one whose tab was
  closed while it kept running. Herdr gives a mod that time only for agents
  with a pane. The core has it (`hc get` prints `status_ms`), but the mod does
  not run `hc`.

## The detail

Selecting a row shows its detail. Rows keep their 20 px either way.

- **Narrow** (the 860 px popup, a split pane, a tab under 1000 px): a box under
  the selected row. It is as tall as what it holds and the list scrolls; it has
  no header line, because the row above already says who it is.
- **Wide** (the view is at least 1000 px across): a panel on the right, 340 to
  520 px, which scrolls if it has to. The first row is shown there until you
  pick another. At zoom 1.2 with the sidebar open, a tab in a 1280 pt window is
  about 780 px, so this needs a wider window or the sidebar folded.

It holds:

1. In the side panel only: name, model, address (unless the name is the
   address), status and how long, with "pinned" and the `you` mark when they
   apply.
2. Buttons (below).
3. A paragraph on what the session is doing, from the first of these that has
   something, with the source named under it in dim text:
   - **the agent board's filing for this session** ("board, filed 12/17", or
     "today 10:02"; "before its latest activity" is added when the session has
     changed status since). The board files a session under the id the agent
     gave it, which the terminal carries as its `revive.session` label (see
     "Revive labels" below).
   - **the session's recap on its screen** ("recap from the screen"): the last
     `※ recap:` paragraph in the terminal's last 128 rows.
   - **the status message** the session reports ("status message").
   - **the title** ("title only").

   A recap from before the session's latest turn ranks below a live status
   message and is labelled as such.
4. From the board, when it has them: the next step, the workstream, the board's
   status, and whether it waits on you.
5. Folder and branch. PR numbers, from the board.
6. The resume command, when one can be built.

### Buttons

| Button | Does |
| --- | --- |
| Go to | `pane.focus` on the agent's pane, as the shipped panel does; `terminal.peek` when it has no pane. Same as Enter or a double click |
| Peek | `terminal.peek`: the terminal over the current tab |
| Pin / Unpin | `terminal.pin`: keeps it at the top of the Agents panel. The roster's own order does not change |
| Copy resume command | puts the Resume line on the clipboard |

The resume command is `cd <folder> && claude --resume <session id>`, the same
line agent-board's Resume uses. It is built only for a Claude Code session whose
id and folder are both in its `revive.*` labels, because Claude finds a session
by its folder. If that folder was a worktree you've since removed, recreate it
(`mkdir -p`) first, as agent-board does. A session started under a non-default
`CLAUDE_CONFIG_DIR` needs that variable set when you run it.

Not built, and why:

- **A Resume button.** The mod cannot check the launcher it would run, and
  running it on a session that is still open elsewhere would put two programs
  on one session. It shows the line and copies it, and you run it.
- **A resume command for Codex terminals.** The board's filing does show for a
  Codex terminal that has a `revive.session` label, but the line is only built
  for Claude Code. Without the label, matching on title or folder would be a
  guess, so neither is shown.
- **PR links.** The numbers are text. Opening a URL is not a Herdr command.

### Revive labels

The board filing, the resume line and some model names come from `revive.*`
labels on each terminal: `revive.session`, `revive.agent`, `revive.cwd` and
`revive.flags`. Roster doesn't write them. Revive, a separate MIT-licensed Herdr
mod, does, from Claude Code's and Codex's SessionStart hooks, and it can adopt
sessions that were already running. Without Revive, Roster still lists every
terminal with its status, title, recap and the model from `--model`, but it
shows no board filing and no resume line.

## Hide Done / Show Done

The button just left of "Expand all". It reads "Hide Done" while done rows are
listed, which is how it starts, and "Show Done" once they are hidden.

- It hides rows whose status is `done`. Idle rows stay. Herdr turns a done
  agent to idle once you have looked at it, so a hidden one you visit some other
  way comes back as idle.
- A done row with the `you` mark stays.
- A line under the list says how many are hidden (`7 done rows hidden.`, or
  "Nothing to show: ..." when that is all of them). The `live` count at the top
  still counts them.
- Selection, the arrows, Enter, "Expand all" and the side panel deal only with
  listed rows. A selected row that becomes hidden is deselected.
- The filter searches what is listed. Typing `done` while done rows are hidden
  does not bring them back: the line says how many matching rows are hidden.
- Like "Expand all", it is one shared value, `agent-roster.hideDone`, so it
  stays when the roster is reopened and every open copy follows it.

## Expand all

The button at the right end of the filter bar. When it is on:

- Every row has a short detail under it: the paragraph held to four lines, the
  board's next step when there is one, then one line with the source in dim
  text and the buttons. No folder, branch, PRs or resume line.
- The selected row shows its whole detail in place of the short one.
- Details go under the rows in every layout, and the side panel is off.
- It stays on when the roster is closed and reopened, and every open copy of
  the roster follows it. It is one value, `agent-roster.expanded`, in Herdr's
  shared state.

**How tall.** Under each 20 px row the short detail adds 25 px when there is
nothing to say, 43 px for one line of text and up to 88 px for four (18 px more
with a next step). By that count, 13 live terminals came
to between 825 and 860 px at 780 px wide, which is 990 to 1030 pt on screen at
zoom 1.2, against 260 px collapsed. That is a count from text lengths, not a
measurement.

**What it costs.** A recap is read off a terminal's screen with two calls, one
row and then at most 128 rows. Turning "Expand all" on reads each Claude Code
terminal once: 18 to 20 calls for the 10 or 11 that were live, since one
without a view answers the first call with nothing. After that a terminal is
read again only when its status changes, with two exceptions that are read
every half minute: the selected row, and for ten minutes a Claude Code session
that has gone quiet and shows no recap yet, because the recap arrives some
minutes after the status does. Codex terminals and shells are never read.
A read has not been timed in the live app.

## Show ended and History

**Show ended.** Adds the finished terminals Herdr still remembers below the live
ones, marked with a square and "ended" (not "done", which is a live agent you
haven't looked at). Off by default and remembered. They're read with
`hc ls --all` and `hc get`, because a mod's `terminals()` lists live ones only.
What Herdr keeps varies: many have no title, model or way to resume.

**History.** Switches the Roster to the Claude Code and Codex sessions on disk,
including ones Herdr has forgotten: title, model, folder, profile and last
activity, 100 to a page, searchable. Headless and subagent runs are hidden until
you press Automated. The detail gives the command that resumes a session, when
its folder is known and still exists: `claude --resume <id>` or
`codex resume <id>`, with `CLAUDE_CONFIG_DIR` or `CODEX_HOME` set first when the
session belongs to a profile folder other than `~/.claude` or `~/.codex`. A
session open in a live terminal offers Go to instead. Needs `python3` on Herdr's PATH.

What History reads and shows: the first and last 64 KB of each session file
under `~/.claude*/projects`, `~/.codex*/sessions` and `~/.codex*/archived_sessions`,
up to 1 MiB of a Codex file's first line, and Codex's `session_index.jsonl`. It
writes nothing. The pane gets metadata, meaning ids, models, folders, branches,
times, sizes and a title, but not your prompts or the replies. The title can
be one you set, the title Claude Code generates for a session, or Codex's thread
name. The last two are generated from the conversation, so a title can say what
the session was about. A whole profile folder may itself be a link (such as
`~/.claude-work` pointing elsewhere); History reads it once, under one name.
Links inside a profile, to session files, project folders or Codex's name index,
aren't followed, and the footer counts them.

## Using it

- Click a row to select it and see its detail. When the detail is under the
  row, a second click closes it.
- Double-click a row, press Enter, or use Go to, to go to that agent.
- Up and Down move the selection. With nothing selected, Down picks the first
  row and Enter goes to the first row, which is the most urgent.
- Type in the box to filter. Words are matched against everything on the row
  plus its space and tab, and every word has to match: `opus done`, `needs`,
  `t12`, `waiting`. Rows that "Hide Done" has hidden are not brought back.
- Esc closes the popup. In a pane it closes the detail first, then clears the
  filter.

## What it reads and changes

It reaches no network, types into no terminal and sets no label of its own. It
runs two things, both read-only: `hc ls --all` and `hc get` while ended terminals
are shown, and a `python3` helper when History is opened or refreshed. It does not publish an agent order, so `⌘]` and `⌘[` keep
following the Agents panel. The two things it keeps are whether "Expand all" is
on and whether done rows are hidden.

Outside its own folder it reads three things:

- `~/agent-names/claimed-names.md`, once, when the view opens, if it exists.
- `~/.local/share/agent-board/sessions.json`, when the view opens and every
  five minutes. A long-used board's file passes 1 MiB, where Herdr's
  `readTextFile` stops, so past that size the mod reads it with `fs/promises`.
- The last 128 rows of a terminal whose detail is on screen: the selected one,
  or every Claude Code terminal while "Expand all" is on. "Expand all" above
  says when each is read again. With it off, only the selected terminal is
  read.

What it changes is what the buttons do: which terminal is shown, a peek, a pin
(Herdr keeps that as the terminal's `herdr.pinned` label), and the clipboard.

## Try it

The folder name has to be `agent-roster`, because the command-palette entries
use that name. Installing or updating is copying three files:

```sh
mkdir -p ~/.config/herdr-app/mods/agent-roster
cp herdr/agent-roster/main.js herdr/agent-roster/history.js herdr/agent-roster/mod.json ~/.config/herdr-app/mods/agent-roster/
herdr-app check ~/.config/herdr-app/mods/agent-roster
```

Its `mod.json` says `"place": "none"`, so installing it puts nothing on screen.
Then open it one of three ways:

```sh
herdr-app do mod.open --name agent-roster                       # a popup; the same command or Esc closes it
herdr-app do pane.split --direction right --mod agent-roster    # a pane beside the focused one
herdr-app do tab.new --mod agent-roster --name Roster           # a tab of its own
```

The same three are in the command palette (`⌘⇧P`) as "Agent roster", "Agent
roster beside this pane" and "Agent roster in its own tab". If something is
wrong, `herdr-app status` prints the mod's error.

Smaller still, for one copy:

```sh
herdr-app do pane.split '{"direction":"right","mod":"agent-roster","props":{"scale":0.85}}'
```

A key is optional and is an edit to your `keys.json`. Pick one that's unbound,
for example under `"global"`:

```json
"cmd-shift-a": "mod.open:agent-roster"
```

## Remove it

1. Close any roster pane or tab that is open.
2. `rm -rf ~/.config/herdr-app/mods/agent-roster`
3. Take the key line out of `keys.json` if you added one, and any layout of
   yours that names the mod.

The mod writes no files of its own. Two things outlast it: a pin made with its
button stays on the terminal until you unpin it, and `agent-roster.expanded`
and `agent-roster.hideDone` stay in Herdr's `shared.json`, where nothing else
reads them. It hasn't been checked
what Herdr keeps about a removed mod in its own bookkeeping (`seen.json`).

## Settings in the code

At the top of `main.js`:

- `TITLE_AS_TASK`: `false` leaves the task column blank when there is no `task`
  label.
- `EXPANDED`, `HIDE_DONE`: the shared-state keys for "Expand all" and "Hide
  Done".
- `WIDE`: the width, in px at zoom 1, from which the detail sits beside the
  list.
- `NAMES_FILE`, `BOARD_FILE`, `BOARD_EVERY`: where the nicknames and the
  board's sessions are read from, and how often the board is reread.

`props.scale` multiplies every size in one copy.

## Tested

- **Live**, on one Mac in December 2026: the list rendered as a popup with 15
  terminals, with models resolved for Claude and Codex rows, and the detail
  under a row rendered. `herdr-app status` reported no mod errors.
- `herdr-app check` passes. The checker has no live terminals, board file or
  screens, so under it the mod draws four sample rows with the whole detail,
  the short one and the side panel: a session the board filed, one with a recap
  on its screen, one with only a title, and a shell. The check was also run on
  scratch copies forced into each layout.
- The logic ran under Node with stand-ins for Herdr's modules, against real
  terminals and a real board file of several hundred sessions. It covered row
  order, the board index, recap parsing, the `fs/promises` fallback, what
  "Expand all" reads and when, and the clicks, keys and buttons in each layout.
  That harness read live terminals, so it isn't shipped. `herdr/tests/` has the
  synthetic tests for the peek behavior.

## Not tested

- **"Hide Done" has not been seen live**: how the two buttons fit in the filter
  bar, especially in a narrow pane, and where the line about hidden rows sits.
- **The side panel and "Expand all" have never rendered.** The checker does not
  lay a mod out, so these are unseen: the short detail's four-line limit and
  its one line of source and buttons, whether the toggle fits in the filter
  bar, and the side panel's width and scrolling.
- **The fixed detail under a row has not been seen since the fix.** Text
  wrapping in the paragraph and fields, and the button row, are still unseen
  at the right line height.
- The popup's height is given from a low guess at the detail's height, so the
  list may scroll a little with a detail open.
- `terminalRows` in the live app: whether it returns rows for a terminal in
  another tab or space, and what a read costs. The recap parser was fed
  screens read with `hc read`.
- Whether the shared value survives a restart of Herdr.
- The clipboard write, `terminal.pin` and `terminal.peek` from this mod, and
  whether a click on a row gives the roster the keyboard so the arrows work
  without the filter box focused.
- Still unseen in any form: a light theme, and scrolling with more rows than
  fit.
- `mod.json`. The checker passed a copy with a nonsense overlay kind, so it
  says nothing about the popup, palette or `focusable` entries. The popup
  entry worked live.
- `pane.go` landing on the roster pane, and whether a label change redraws the
  view at once.
- Whether a Herdr update keeps a personal mod folder.
- The model is the one the session started with. A `/model` switch inside the
  session does not show.

## Files

- `main.js`, `history.js`, `mod.json`: the mod. `history.js` is the History scan.
- `jsconfig.json`: editor settings. `herdr-app check` writes `gpui-kit.d.ts`
  next to it, which is ignored here.
