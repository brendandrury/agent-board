# Herdr panes

Four Herdr mods that bring parts of agent-board into the Herdr app, next to the
terminals they describe. Each folder is one mod, and each one works on its own.
Roster reads agent-board's sessions file when there is one.

- **Roster** (`agent-roster/`): every live Herdr terminal on one line, with its
  name, model, role, task, status and address. It sorts sessions that need you
  first and shows a detail view for the selected one. The detail uses the
  board's filing for that session from `~/.local/share/agent-board/sessions.json`,
  so it's the Sessions page's live half inside Herdr. It can also list ended
  terminals, and its History mode lists sessions on disk with a resume line.
  Read-only.
- **Tickets** (`agent-tickets/`): the Jira tickets assigned to you, with key,
  best-effort PR, status and "needs you". It reads a snapshot file that a
  session writes with read-only Jira access, and it never calls Jira itself.
- **Library** (`library/`): the Markdown your agents leave behind (reports under
  `~/wt/*.out`, notes at the top of worktrees under `~/wt`, and Claude Code and
  Codex memory folders), newest first, with a reader and read marks. It filters
  on a `library: attention | review | internal` tag in a file's first 12 lines.
- **Tasks & Asks** (`attention-queue/`): workstreams, the decisions they're
  waiting on, and a durable inbox that a monitor agent routes. It's backed by a
  local SQLite store through `queue_cli.py`. **Spawn agent…** and the monitor's
  launch control offer the model tiers you configure, eight in the example.

## A work-in-progress trial

These panes are an experiment, and some of the UI choices are knowingly
mediocre. The clearest case is Tasks & Asks. It uses a Herdr Space and its pane
as a task dashboard and dispatcher, which Herdr wasn't built for. Its urgency
marker is text and color inside the pane, not a system alert, and its
task-launch button is a stopgap. The real home for those controls is a custom
task UI. The durable store and the verified-assignment logic are kept separate
so that UI can reuse them. Expect rough edges and changes.

## Install

Roster, Tickets and Library are copied as folders. The folder name has to stay
the same, because the command-palette entries use it:

```sh
mkdir -p ~/.config/herdr-app/mods
cp -R herdr/agent-roster ~/.config/herdr-app/mods/
herdr-app check ~/.config/herdr-app/mods/agent-roster
```

Open one from the command palette ("Agent roster", "My tickets", "Library") as a
popup, beside the current pane, or in its own tab. Herdr writes `gpui-kit.d.ts`
into a mod folder for editor types. It's generated, so this folder ignores it.
The snapshot recipe for Tickets is in `agent-tickets/README.md`.

Tasks & Asks has its own installer, which only touches its own mod folder. It
stops if the mods folder doesn't exist yet:

```sh
mkdir -p ~/.config/herdr-app/mods
/usr/bin/python3 herdr/attention-queue/install.py
```

It expects the Herdr app's CLI at `~/.local/bin/herdr-app`, and `hc` in
`~/.local/bin`, where Herdr's installer puts it. If your `hc` lives somewhere
else, write its absolute path, one line and nothing else, to
`~/.config/herdr-attention-queue/hc-path`, and make that file yours with mode
600. The pane and every agent it starts then use the same `hc`, whatever their
`PATH` says. `PATH` alone is enough for reading the queue but not for spawning.
Installing over an older copy upgrades it in place; an older installer refuses
to overwrite a newer one, so it can't hide mail the older code doesn't know. `attention-queue/README.md`, `WORKFLOW.md`, `MONITOR-GUIDANCE.md` and
`MONITOR-API.md` cover filing, the monitor and the command contracts. Evidence
for a workstream has to be a Markdown file under `~/wt`, the same folder the
Library reads reports from.

### Launch tiers

The Spawn picker is empty until you give it tiers. Copy the example, then edit it:

```sh
mkdir -p ~/.config/herdr-attention-queue
install -m 600 herdr/attention-queue/monitor-tiers.example.json ~/.config/herdr-attention-queue/monitor-tiers.json
```

Each tier is a label and the program it runs: an absolute path, then its
arguments. The pane adds the bootstrap prompt as the last argument. The example
runs `claude --model …` for Haiku, Sonnet, Opus and Fable, and `codex --model …`
for Luna, Terra, Sol and Astra. Change the paths if your `claude` or `codex`
lives somewhere else (`which claude`), and change the model ids to the ones your
account has. Keep the long `--model` form: Roster reads the model from it. A tier
whose program is missing shows as unavailable. The pane never swaps in another
model: if you edit this file after picking a tier, the launch refuses and asks
you to pick again.

All eight tiers start disabled ("Normal-content access not reviewed for this
route"). That's deliberate. Enable a tier only after you've checked that its
route (model, provider and account) may see your project content, including
whatever retention terms apply. Then add `"normal_until": "YYYY-MM-DD"` to that
tier, the last day you're vouching for it. After that date it disables itself
until you check again and move the date.
- `codex_no_daemon` starts each Codex session outside the shared app-server, so
  the pane can confirm the new session is the terminal it started. The pane
  checks that `codex --help` lists `--no-daemon` before it launches.
- `blocked: "retention"` or `blocked: "identity"` on a tier keeps it listed but
  disabled.
- `cwd` is where new sessions start, and `guidance` is the file the monitor is
  told to read. The pane only checks that the path is absolute and never reads
  it.

Credentials never go in this file. `monitor_launch.py` has the full schema at
the top. It also accepts a `zsh_preset` that names a function from a
digest-pinned launcher file, for setups that start every model through their
own shell functions.

## Tests

```sh
node --test herdr/tests/*.test.mjs herdr/library/tests/parse.test.mjs
cd herdr/attention-queue && /usr/bin/python3 -B -m unittest -q
sh qa/native-check.sh && node --experimental-vm-modules qa/behavior.mjs
```

The JS tests load each mod's real `main.js` against stand-ins for `gpui-kit`,
`gpui-base` and `herdr`, so they check logic, not layout. `MODS=<folder>` points
them at another copy, such as `~/.config/herdr-app/mods`. `herdr-app check
<folder>` loads a mod once in the real runtime. `qa/native-check.sh` runs that
check inside a macOS sandbox, so it is macOS-only, and it expects the app at
`~/Applications/Herdr.app`. Each pane's README says what
has and hasn't been seen rendered.
