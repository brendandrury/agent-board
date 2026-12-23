# Using Tasks & Asks

library: internal

Use **Herdr → Tasks & Asks** for decisions and workstream status. The pane owns the durable inbox. The [monitor](MONITOR-DESIGN.md) routes new comments; the original filer is a lead, not an automatic destination. Don't run a standing relay agent, sweep chat for items to forward, or keep a separate waiting-on list beside the pane. Dispatch, independent review and your existing approval limits are unchanged.

**For you, the person the pane works for.** Open **Glance** for decisions and already-owned urgent work. **All Workstreams** includes shelved and completed work. Respond on the exact question or leave a stream note; **Request clarification** uses the same inbox. **Monitor** shows who is on duty, pending feedback and receipts. A vacant role still accepts feedback. **Routed** means saved for a specific recipient; **notified** is not **acknowledged**. Old local-only notes stay in history. **Set revisit date** resurfaces the stream on or after that local date; it does not dispatch anyone.

**For the monitor.** Start with [the monitor guide](MONITOR-GUIDANCE.md) and [the command contract](MONITOR-API.md). The [synthetic examples](MONITOR-EXAMPLES.md) are for early testing, not a gate for known-capable models. Verify actual model, provider route and retention eligibility for the entire backlog before opening it. Route to an eligible live owner, refer to the overseer, file locally, or ask the user one focused question. An unowned, low-priority task can stay in the log. Marking urgency is only a visual cue; it isn't a ping to the user or a request to spawn. An agent doing a deliberately scoped research check for the monitor isn't the owner of the underlying task.

**For the agent who needs a decision:**

If you need the **monitor**, not the user, use `aq monitor message STREAM 'Your note' --as YOUR-SLUG`. For example, ask which evidence packet belongs to the incoming night shift. Its answer can come back quietly to `aq inbox`. Use `aq ask` when you actually need the user's decision.

If you inherit a shift, pick up the rows that actually followed the role. Use `aq editor reassign STREAM [STREAM ...] --from OLD --to NEW --as ME --reason 'What changed'` from your own registered session. You can name yourself or a colleague. A documented handoff, departure or agreed correction is a good reason; someone being slow to answer isn't. Use an offer if you want the successor's agreement first. Don't refile or ask the user to unlock it. Reassignment updates who maintains the report, not who said yes to an ask or who can read old replies.

If you're filing another agent's work, name the owner and offer the registered owner editing rights with `track --editor THEIR-SLUG`. A recurring review belongs on its owned workstream: pin the standing brief, then use **Spawn reviewer…**. [Command examples](MONITOR-API.md#continuing-editors-and-recurring-reviews).

1. **Read before filing.** Find the workstream and existing asks in the pane or `aq view`. Check the latest owner report **and review**. Ask only if a decision from the user changes what happens *now*. “Waiting on someone else's review” is status, not their task. A future adoption gate belongs in **Next** or on a requested revisit date until it becomes actionable. An urgent issue with an owner can be visible without a human ask.
2. **Own the return path.** Enroll your own session under a unique slug. For new work use `track`; on an existing workstream use `ask` with your registered slug. One workstream can have multiple distinct questions, but reuse the stream; do not file the same decision twice. Record who owns the work, why it matters, the evidence reviewed, the next observable result, and what happens without a reply. Link to a suitable local report rather than pasting restricted evidence or private records.
3. **Close the loop in-item.** Read your inbox on the local wake and at handoff. `ack ID` records receipt; `followup ID TEXT` answers a clarification or reports what happened on the same item. Answering one question does not close the project. If your own ask becomes moot, `withdraw` it with the reason. For an inherited ask, the workstream editor can use `aq editor retire-ask STREAM ASK 'Why it is moot' --as ME --source wt/example.out/STATUS.md`. The question stays in history as withdrawn, not answered. A newer review or expired evidence needs deliberate rechecking; rereading the pane is not verification.
4. **Keep the distinction between authority and delivery.** A local note is not authenticated proof of the sender. Preserve exact scope and use the normal authorization path for gated actions. Do not forward historical notes to a guessed successor, auto-retry a send with an uncertain result, or take a “revisit” as a “go”. Before a session ends, resolve its open asks or arrange a named successor to file a fresh ask; never transfer old inbox identity.

```sh
aq() { /usr/bin/python3 "$HOME/.config/herdr-app/mods/attention-queue/queue_cli.py" "$@"; }
aq view
# From the initiating agent's own terminal:
aq register my-unique-slug                # Codex daemon: add --terminal YOUR-OWN-tID
aq ask existing-stream unique-question 'What choice do you need?' \
  'If there is no reply, this specific step stays paused.' --as my-unique-slug
aq inbox
# Use the actual returned message ID:
aq followup 123 'Here is what we checked and what remains open.'
```

For `track`, `review`, `shelve`, `schedule`, enrollment details, safe delivery and limits see the [local guide](README.md). A sandboxed agent behind a terminal wrapper can specify its **own** `--terminal`; the helper checks the calling process's ancestry rather than trusting the address. If registration still fails, keep the candidate in a named handoff and report the blocker. Don't give it a pretend recipient. No ambient chat or external-system ingestion: the agent who hears a real request records it so the user doesn't have to enter it twice.
