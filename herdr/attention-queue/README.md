# Tasks & Asks for Herdr

library: review

**Start with [WORKFLOW.md](WORKFLOW.md)** for who files, who receives the reply, and how to reconcile an old ask. Only fresh open decisions with a registered return mailbox belong in **Needs a response**; other candidates are **Owner pickup**, not work for you.

**Installer compatibility:** this release uses a v3 install marker (v2 for attributed monitor mail, v3 for the overseer mailbox) because older helpers cannot display some current mail. The installer upgrades recognized v1 and v2 installations after the staged build passes its check, without modifying the queue database. It does not leave a v1 or v2 marker. Older installers will refuse this directory; do not recreate an older marker to force an update. Bump the marker again if a future release would make earlier readers silently hide correspondence.

**Spawn uses the tier you picked.** If the launcher configuration changes after selection, choose again. The pane won't silently launch the updated model or retry. If `hc` isn't in `~/.local/bin`, launching needs an [explicit executable path](MONITOR-API.md#explicit-task-workers) shared by the pane and agents; `PATH` alone isn't enough. Running sessions are unchanged.

**Open Tasks & Asks from the command palette** (“Tasks & Asks”, or the older name “Attention Queue”), beside a pane or in its own tab. Installing it adds no Space of its own; give it one if you want it always a click away. Start with **Glance**. **All Workstreams** includes scheduled, shelved and completed work. Choose a row for evidence, ownership and conversation history. The mod ID and local helper/database paths still use `attention-queue`; this rename requires no migration.

- **Respond…** saves your comment on that exact question or workstream, even if it is closed, stale, or unassigned. The monitor chooses the destination. A pending response is not an answered decision; answering one decision does not close the workstream.
- **Request clarification** queues a question in one click. A forwarded agent's follow-up returns to the same item. **Monitor** shows status, pending count, receipts and deliberate launch/handoff controls. A vacancy does not lose feedback. Old local-only notes stay put. Don't put credentials, access tokens or other secrets in this pane.
- **Set revisit date** accepts a local calendar date. The item stays in Scheduled until that date, then also appears in **Back for review** until rescheduled or cleared. No timer service, external calendar, notification or dispatch. **Shelve…** records the reason. Neither action discards separate explicit questions. A person's date/shelf choice survives subsequent agent status updates; **Clear revisit / Take off shelf** shows the latest reported state again. “Revisit January 10” is not “the service shuts down January 10.”

## What the data means

Workstreams are filed by agents from existing local reports. These are **selected records, not exhaustive coverage, real-time external state, or new authority**. Missing entries don't mean missing work. The pane doesn't mine chat history, decide who needs you from a terminal status, or import a whole backlog. It keeps plans separate from evidence, as agent-board does, without opening another web UI or keeping two parallel lists.

Every claim has a human-readable source under `~/wt`, a reviewer, the time of the review and a digest of the *entire reviewed file*. On each view the helper compares the file to the reviewed version. A changed/unreadable file or expired review sends a question to **Needs recheck**, not the current decision count. Even an unrelated edit can invalidate a claim; that conservative false alarm is intentional. An unchanged file is not proof that upstream facts haven't changed. Active, blocked or question-bearing records age out after 24 hours, other non-completed ones after seven days, completed records after 30 days. Refreshing the screen never renews a review. A dated revisit still appears even when its underlying evidence needs rechecking.

The first run imports `seed.json` **once** (it ships empty, so you start with no workstreams); after that the authoritative queue is `~/.local/share/herdr-attention-queue/queue.sqlite3`. New work, dated plans, asks, replies and acknowledgments persist across pane and app restarts. The checking-only UI fixture is synthetic; it is not a fallback in the real pane.

There is a second guard: a newer sibling `REVIEW.md`, `SECOND-READ.md`, `STATUS.md`, `REPORT.md` or `RESULT.md` invalidates the claim even if its named source never changed. It catches a real kind of race: a worker reports a decision, then a separate pre-push review finds a technical blocker. The guard only marks the claim for a recheck; the ask stays open. If the question is now obsolete, its filer withdraws it explicitly (`aq withdraw`), so it is closed **without an answer** and doesn't come back as open when the review is renewed. Nothing is authorized either way. This is bounded local evidence, not an exhaustive search for contradicting facts.

## For agents: file a workstream or carry a request forward

Use the installed helper, not the SQLite file directly:

```sh
aq() { /usr/bin/python3 "$HOME/.config/herdr-app/mods/attention-queue/queue_cli.py" "$@"; }
aq --help
aq register YOUR-UNIQUE-LOWERCASE-SLUG              # foreground Claude/agent PTY
# Codex with an out-of-PTY app-server: verify your OWN address, then:
aq register YOUR-UNIQUE-LOWERCASE-SLUG --terminal YOUR-OWN-TERMINAL
```

Replace placeholders with real lowercase slugs and actual reports. Review the source first; reading the view is not reviewing the evidence. A thread can file the work **where a conversation already happens** (so you don't enter it twice). These are examples, not work orders:

```sh
aq track --id engine-retirement --title 'Engine retirement' --as my-session \
  --lane other --state moving --owner 'Example team' --source wt/example.out/STATUS.md \
  --why 'Owner reported the migration is under test' --next 'Compatibility results'
aq ask engine-retirement pick-window 'Which cutover window should we use?' \
  'No cutover will happen without a decision.' --as my-session
aq schedule engine-retirement 2027-01-10           # only when actually requested
aq inbox                                          # does not acknowledge
aq followup 123 'Here is the evidence you asked for.'  # or: aq ack 123
aq withdraw engine-retirement pick-window 'Superseded by the new plan'
# If a previous agent filed the question, its current workstream editor can retire it as moot:
aq editor retire-ask engine-retirement pick-window 'No window is needed after cancellation' --as MY-SLUG --source wt/example.out/STATUS.md
```

There is no ambient listener that interprets arbitrary speech. The agent you tell records the workstream/date. `track` creates a stream, `ask` adds an independently addressed ask, and `review` deliberately checks a report. The original filer is the first editor; once a named successor accepts an offer, that successor can `review` or `upsert` the same stream. Keep its original `origin` on an upsert. Existing ask IDs, wording and mailboxes are immutable, and omitted asks are kept. For inspection, `aq view` returns the pane's projection.

**When responsibility changes, the agents can update the row.** Any registered agent can run `aq editor reassign STREAM [STREAM ...] --from PREVIOUS --to SUCCESSOR --as ME --reason 'What changed'`. Name yourself as successor if you are picking up the role. Use it for a real shift change, retired owner or agreed correction, not just because another agent hasn't replied. Choose the rows that actually followed the role; leave unrelated work alone. No monitor, operator click, or acceptance required. The pane shows who changed it and why. Only the report editor moves: asks, mail, owner labels, worker slots and approvals stay put.

**When you want agreement first:** use `track --editor THEIR-REGISTERED-SLUG` on first filing, or `aq editor offer STREAM NEXT --as CURRENT --revision N` for an existing row. The target can accept it from its own session. Offers are useful when ownership is unsettled, not a requirement for routine succession.

**Sending to the overseer:** `aq overseer send 'row: what happened'` reaches whoever is on duty, or is saved when nobody is. Use it in briefs instead of a terminal address. Taking, handing over and leaving the role are in [OVERSEER-API.md](OVERSEER-API.md).

## Urgency and task assignment

Flag the stream or one particular ask from its detail view. A flagged open decision moves up in Glance, but an urgent issue a worker already owns doesn't become a human decision. The flag never pings anyone.

On a current, explicitly unassigned, moving or blocked workstream, **Spawn agent…** offers the same local tiers as the monitor. Select a tier, then click **Spawn** to start one named worker in Herdr. Opening a task or choosing a tier does nothing by itself. **Started** is not **claimed**: the worker must prove its identity before it gets the scoped brief. A shelved task stays shelved; a missing filer or expired source is not proof of vacancy. If launch is uncertain, inspect the named session before releasing its reservation. Don't try another tier to see what happened.

**Porting caveat.** The urgency marker and task-launch button are stopgaps. We're using a Herdr Space and its pane as a task dashboard and dispatcher; they weren't built for that. The marker is text and color **inside this pane**, not a system alert or a change to the whole Space. The real home for these controls is a custom task UI. Keep the durable store and verified assignment logic separate so that UI can reuse them.

**Weekly reviews on an owned task.** A separate unassigned row isn't necessary. The verified editor reads the standing assignment and runs `aq recurring set STREAM --as EDITOR --source wt/example.out/BRIEF.md --days 7`. This pins the brief's current contents. **Spawn reviewer…** launches one reviewer on that stream; a registered agent can also opt into the same slot with `aq recurring pickup`. The reviewer does not take the owner's editing rights. A status report can age out overnight without invalidating a weekly brief. A changed or missing brief, active slot, shelf, schedule or completed task blocks new pickup. Finishing a review records the result and next due date; it doesn't change the status report or launch another reviewer. See [the operator commands](MONITOR-API.md#continuing-editors-and-recurring-reviews).

## How delivery works

1. New feedback is saved once in the **logical monitor inbox**. If the monitor last found it empty, the next arrival can nudge it. A busy monitor gets a quiet interval (15 minutes by default); further arrivals are coalesced. Neither an idle timer nor a handoff replays old notes. A registered agent can send an attributed, in-item note with `aq monitor message`. It's correspondence, not a human decision.
2. The monitor reads `aq monitor inbox` and records a disposition on the item. Routed messages require an eligible, non-retired, live mailbox. The database commits before any terminal wake; raw comments never go through terminal keystrokes. The file and question dispositions send nothing to a worker. Filing here is not writing shared project memory.
3. A specialist reads `aq inbox` and explicitly acknowledges or follows up using its *delivery ID*. **Notified ≠ read.** Held/uncertain messages remain visible to the monitor; do not blindly resend. A retired inbox cannot claim routed messages. See [MONITOR-API.md](MONITOR-API.md) for registration, handoff, deliberate recovery and launch configuration.

The local Codex tiers use `--no-daemon` **only when this pane launches them**. Their tool calls stay under the new session rather than a shared server, so the pane can check the tool's ancestry against the terminal it started. A launch still isn't a claim: if the new session can't verify its identity, it gets no monitor backlog or task brief. Existing Codex sessions, ordinary launch aliases and the shared daemon are not changed.

This is same-user local software, not an isolation boundary against hostile processes on the Mac. Manual self-enrollment for an already daemon-hosted Codex session explicitly asserts its own terminal and also binds inbox access to the enrolling thread fingerprint. Claude PTY enrollment binds the live agent process; a conversation change inside one continuous Claude process is not necessarily observable. Herdr's draft guard is finite and its terminal wake isn't atomically PID-bound; only a fixed notice can cross that race. No permission to publish, merge, dispatch or run external work is conferred by a wake. The recipient must interpret the exact item/reply scope.

The inbox's `origin` is the recipient mailbox, **not a signature by you**. The UI and other same-user processes can submit local messages with the helper. Don't upgrade an unattributed reply or an agent's test into human authorization for an outward or otherwise gated action; confirm provenance and scope through the normal approval path when required.

## Install, check, remove

```sh
mkdir -p ~/.config/herdr-app/mods   # the installer stops if it's missing
cd herdr/attention-queue
/usr/bin/python3 -B -m unittest -q
sh qa/native-check.sh
node --experimental-vm-modules qa/behavior.mjs
/usr/bin/python3 -B install.py
```

The installer updates only this named mod and refuses to replace an unrelated folder. It does not change key bindings, layouts or queue data. Native and fixture checks have different limits; see `qa/README.md`. To retire it: close its dedicated Herdr space, remove `~/.config/herdr-app/mods/attention-queue/`, and **keep** the queue database unless you specifically want to erase its history. No service to stop.
