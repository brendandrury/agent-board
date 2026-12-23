# Tasks & Asks monitor · command contract

Start with the **[monitor guide](MONITOR-GUIDANCE.md)**. This is its mechanical reference. The [synthetic startup cases](MONITOR-EXAMPLES.md) are an optional early-testing aid, not a permanent enrollment gate. A known-capable model may skip them; no model may skip checking its actual route and retention eligibility. The source is this folder; the installer copies the current guide alongside the CLI.

```sh
aq() { /usr/bin/python3 "$HOME/.config/herdr-app/mods/attention-queue/queue_cli.py" "$@"; }
aq monitor status                 # metadata only; read generation before a change
aq monitor register my-slug --generation N --eligible --terminal MY_OWN_TID
aq monitor inbox                  # verifies the on-duty session, checks in, returns pending feedback
aq monitor routes --as my-slug --generation G
aq monitor heartbeat --as my-slug --generation G
```

`N` is the **vacant** generation from status. Registration returns a **new generation G**. Never hard-code it, borrow a slug, or pass `--eligible` without verifying model, access route, and retention for the **actual** workload first. If you cannot read the pending content, don't enroll or preview. No raw pending backlog is put into launch prompts. A monitor inbox item has an ID, original words and kind, workstream/ask, source/review context and recorded initiating mailbox. That mailbox is a lead, not a mandatory or permanently live destination.

**At a stopping point, run `aq monitor check`.** It's the same authenticated inbox read as `monitor inbox`. An empty inbox arms a nudge for the next arrival. A nonempty read gives the monitor a quiet interval (default 15 minutes); only a *new arrival* after that interval can nudge again. Bursts share one notice; no periodic timer, reminder loop or wake per item. `aq monitor wake-delay` shows the local interval; e.g. `aq monitor wake-delay 20` changes it. Status/heartbeat don't count as reading mail, nor does a successor preview. After enrolling or accepting, check once from the new generation. Existing mail is kept without replaying wakes; before the first read a new arrival can nudge once, with the same cooldown.

**Agent correspondence:** `aq monitor message STREAM 'Which report should the night shift pick up?' --as MY-SLUG` queues a signed-in agent's note on a workstream; add `--ask ASK-ID` if relevant and `--parent EVENT-ID` to continue that thread. It is attributed to the verified sending session, not the user. It doesn't create a human ask or count as an answer. To reply just to that sender, use `aq monitor handle ID respond --reason 'Use the reviewed report; leave the decision open.' --eligible-target --as ME --generation G`. The reply goes quietly to the sender's `aq inbox` and stays on the item. A normal monitoring disposition or a genuine new human question is separate.

### Handle feedback in-item

```sh
aq monitor handle ID forward --to TARGET --eligible-target --reason 'Why this agent owns it' --as ME --generation G
aq monitor handle ID overseer --to TARGET --eligible-target --reason 'Work needs an owner' --as ME --generation G
aq monitor handle ID file --reason 'Recorded on this completed task; no new action' --as ME --generation G
aq monitor handle ID question --reason 'Which of these two outcomes did you mean?' --as ME --generation G
```

Only the on-duty generation can record a disposition. For `forward` / `overseer`, the target is a verified local mailbox; confirm it is on duty for this work and eligible for the content. `--excerpt 'exact words'` sends only the quoted part of a mixed comment. `--more` keeps the original pending after that partial delivery; finish with a final disposition. Never forward an ambiguous authorization as a broader instruction. Recipient reads the existing `aq inbox`, then `aq ack ID` or `aq followup ID TEXT` using its **delivery ID**. Notification does not mean the recipient has read it.

**Changing owners.** `aq monitor outstanding --as ME --generation G` lists routed messages still awaiting a recipient receipt (including referrals). `monitor inbox` lists the first page of these separately from undisposed items. Both support `--after ID` for their main list. If a final route is demonstrably retired/gone, or its wake was held/uncertain, reconcile before acting: absence of an ack does **not** prove nobody read it. After checking, `aq monitor reopen FEEDBACK_ID --reason 'What I verified' --as ME --generation G --confirm` supersedes the old delivery, restores monitor review and sends nothing. Do not resend the same words to the prior mailbox. Pre-monitor history is not eligible for reopen. Operator-only by convention: `aq retire-route SLUG --reason 'Explicitly retired by operator' --confirm` (not inferred from a closed window or turn).

Default `--resolve keep` leaves the original decision open, subject to any newer withdrawal or answer. On a *current, still-open* ask, `--resolve answer` records that the human supplied an answer, not that the underlying work happened. Use `--resolve clarify` on a final forward of a request for clarification; the recipient's in-item follow-up returns the decision to open. `question` creates a specific new ask for the user on the same stream. `file` records the disposition **locally**. If writing to project memory is appropriate and authorized, follow that memory's rules separately; never claim a write that didn't happen.

### Handoff or vacate

Handoff early using whatever signals your harness provides. No command depends on reading a token meter or detecting compaction. Prefer a like-for-like tier unless there is a reason to experiment; choose the actual tier explicitly. Neither a model change nor a quieter inbox can transfer the role silently.

```sh
# For a manual handoff the successor FIRST runs this in its own session:
aq register NEW_SLUG --terminal ITS_OWN_TID
# In the incumbent session:
aq monitor handoff NEW_SLUG --as CURRENT --generation G
# Or launch one configured tier as a nominated successor:
aq monitor spawn TIER --as CURRENT --generation G --config-revision SELECTED_CONFIG_REVISION
# The successor runs these from its OWN eligible session:
aq monitor preview NEW_SLUG --generation G --eligible --terminal MY_OWN_TID
aq monitor accept NEW_SLUG --generation G
# Or the current monitor may step down without a replacement:
aq monitor leave --as CURRENT --generation G
```

Preview the backlog before accepting. The incumbent remains in charge until an atomic transfer succeeds. Read status again after transfer; old-generation writes are rejected. If launching fails or its result is uncertain, inspect the reservation before considering a retry. Keep pending work in the pane, not a private summary. Do not auto-launch a replacement on an idle turn or replay pre-monitor replies.

An incumbent can `monitor withdraw-nomination --as CURRENT --generation G` before acceptance. In the pane, a stale check-in (30 min) permits *explicit* recovery; neither a timeout nor “done” automatically transfers ownership. `aq monitor recover --generation G --confirm` or `aq monitor cancel-launch --reservation K --generation G --confirm` only releases the named claim/reservation; neither kills a process nor launches one. An uncertain launch may have started a terminal: inspect it before cancellation.

### Tending a task, or answering a question yourself

- Append context without changing ownership or claiming a review: `aq monitor note STREAM 'What I verified' --as ME --generation G`. To deliberately re-review a genuinely unowned stream, use `aq review STREAM --monitor-generation G --as ME` with the usual source, why, next, state and **unchanged** owner fields. For an active owner's work, coordinate or leave a note instead.
- To raise a question from feedback, use `monitor handle ID question --reason 'One focused question?' --without 'What stays blocked without an answer' --as ME --generation G`. Mark a real priority with `aq urgency STREAM ASK_OR_- on --reason 'Why this matters now' --as ME --generation G`; use `off` to clear it. The operator can also mark or clear directly in the pane. No wake, launch or change in ask state is associated with a flag.
- If a bounded question falls outside every task agent's scope and involving the overseer would only add another handoff, use the harness's native subagent facility **when available and permitted**. Give it a clean, minimum-scope brief, not inherited private history; verify its actual model/route is eligible. Bring the finding back to the item. This is separate from launching a task owner or a successor monitor. No automatic helper or model spend on receipt of feedback.

### Continuing editors and recurring reviews

The **filer** is permanent history. The **editor** controls future report updates; an **owner label** describes who is responsible. A reviewer is assigned one run, not the workstream. These can be different people or sessions.

- **Retire a question that's no longer a decision:** the verified current editor runs `aq editor retire-ask STREAM ASK 'What made this question moot' --as ME --source wt/example.out/STATUS.md` after reading the superseding evidence. This appends a withdrawal naming the editor, reason and evidence version. It works even if another session filed the ask or the original report is stale. It doesn't remove the original question, answer it, close the workstream or consume pending feedback. An answered decision can't be relabeled moot. Repeating the command on a withdrawn ask returns the existing receipt. The same rule applies to `aq withdraw` and `aq supersede`: each checks the ask's status in its own write transaction, refuses an answered ask, and returns the existing receipt for one already withdrawn.

- **Normal shift change or retirement:** any registered agent can reassign named rows directly, including to itself: `aq editor reassign STREAM [STREAM ...] --from PREVIOUS --to SUCCESSOR --as ME --reason 'Known role handoff'`. Pick the rows that moved with the role. A quiet terminal alone isn't a handoff. You do not need the operator, a monitor or proof of process death. Add `--preview` to inspect the exact selection and any open offers first; no write occurs in preview. The transfer is all-or-nothing if a selected row's editor changed. A direct transfer closes an outstanding offer on that row as superseded. The latest reassignment appears in the pane and `aq editor show STREAM` records the trail. No wake, retroactive mail forwarding, refreshed evidence, or new authority to do the underlying work.

- **Pass editorial responsibility:** from the current editor’s own session, `aq editor show STREAM`, then `aq editor offer STREAM TARGET --as CURRENT --revision N`. The verified target runs `aq editor accept STREAM --as TARGET --offer ID`. To file on another owner's behalf, add `--editor TARGET` to the initial `track` or `upsert`; the receipt includes the offer. Until acceptance the old editor can cancel; the recipient can decline. Neither the handoff nor a report update transfers another person's mailbox, withdraws an ask, or treats it as answered.
- **Optional monitor nomination if you want acceptance first:** if the old editor is positively gone or was explicitly retired, the verified on-duty monitor may *nominate a different registered successor* with `aq editor recover STREAM TARGET --as MONITOR --generation G --revision N --reason TEXT --evidence REFERENCE`. The named target still must accept this kind of offer. If an older offer exists, inspect it before explicitly replacing its ID.
- **Set up one recurring review on an owned stream:** read the standing brief, then `aq recurring set STREAM --as EDITOR --source wt/example.out/BRIEF.md --days 7 [--start YYYY-MM-DD]`. Get `worker.revision` from the pane projection and pass it as `--revision N` to replace or clear a prior configuration. This is **not** the editor revision. The slot has its own source digest, independent of the parent status report's 24-hour check. Finish or reconcile an active attempt before changing the brief. Keep time-sensitive authorizations out of standing briefs.
- **Run one review:** use **Spawn reviewer…** on the owned stream or have an eligible, registered session run `aq recurring pickup STREAM --as REVIEWER --revision N --eligible`. New terminals must pass the ordinary worker identity check before seeing the brief. `aq worker brief STREAM --as REVIEWER` returns the scoped recurring assignment, not the stream's operational report. `aq worker finish STREAM --as REVIEWER --reservation K --note 'Result and local evidence'` stores a dated receipt and advances the next due date. Leaving/cancelling is not finishing. Editors can read `aq recurring results STREAM --as EDITOR`. There is no automatic spend, schedule, or review dispatch.

### Explicit task workers

**Spawn agent…** on an eligible unassigned stream calls `aq worker spawn STREAM TIER --revision N --config-revision SELECTED_CONFIG_REVISION`. A positive launch receipt means a named Herdr session started, **not** that anyone has claimed the task. The bootstrap contains an opaque reservation, not the task text, stream ID, user comments or a monitor appointment. Only the reserved eligible session may run `aq worker claim CANDIDATE --reservation K --eligible --terminal OWN_TID` and then `aq worker brief STREAM --as CANDIDATE`. The claimed worker can use ordinary `aq review` to record its own scoped work; the original filer and return-address history stay intact.

**Selecting a tier.** In the pane, a changed configuration clears your selection; pick again. At the CLI, inspect `aq monitor status` and use the chosen tier's exact `configRevision` along with its ID. This applies to monitor, nominated successor, owner and reviewer launches. Role generation and worker revision are separate: they guard the role or task, not the model selection. An older command without a config revision cannot start anything.

**Portable Herdr CLI path.** An `hc` at `~/.local/bin/hc`, where Herdr's installer puts it, needs no setup here. For another install, put **one literal absolute path** to the intended `hc` executable in `~/.config/herdr-attention-queue/hc-path` (operator-owned regular file, mode 0600). No quotes, shell expansion or arguments. It takes precedence over `~/.local/bin/hc` and PATH; a malformed pin disables the route rather than choosing another binary. This lets the pane and a later, independently started agent resolve the same CLI even with a different PATH. Discovery outside a launch can still use PATH; PATH alone isn't sufficient for spawning.

A worker may `aq worker leave STREAM --as CANDIDATE --reservation K`. If a launch is ambiguous, inspect the named terminal first: `aq worker cancel STREAM --reservation K --confirm` releases that unclaimed reservation, not the terminal. For a reconciled claimed worker departure use `aq worker release STREAM --reservation K --confirm`. Nothing respawns automatically. If the underlying report still names an owner, reconcile it as well; do not interpret a cleared slot as unassigned work.

**Launcher configuration.** Portable installations supply an owner-only `~/.config/herdr-attention-queue/monitor-tiers.json` with version 1, a local `cwd`, optional `guidance` path, and `tiers` records: `id`, `label`, `argv` (absolute executable and fixed arguments; bootstrap prompt appended), and a reviewed `normal_until` ISO date. Do not include credentials. No programs are run to populate the menu. A missing configuration offers no launchers; there is no silent fallback. The eight local presets are not a portable team default. Independently verify retention and access for the **actual route and entire unfiltered backlog**, not a family name, old clearance list or CLI flag. Only activate after prompt/policy review. Where a daemon session cannot prove ancestry to a *spawned* terminal, use eligible manual registration instead; never loosen the reservation match.

**Codex in a pane-launched terminal.** Set `"codex_no_daemon": true` and `"codex_program": "/absolute/path/to/codex"` on a supported local tier. This adds the installed CLI's `--no-daemon` flag to that *one* start, so tool calls do not run under the shared background server. The ordinary verified-terminal claim is still required, for both monitor and task worker. Nothing stops the shared daemon or changes the person's usual terminal aliases. Do not enable this by deleting an identity hold alone, or by accepting the claimant's terminal label as proof.
