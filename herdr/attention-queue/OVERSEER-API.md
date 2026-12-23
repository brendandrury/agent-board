# Overseer role · command contract

The overseer is a registered role with its own mailbox, separate from the monitor's. Both can be on duty at once, and neither one's handover touches the other's generation, mail or nudges.

```sh
aq() { /usr/bin/python3 "$HOME/.config/herdr-app/mods/attention-queue/queue_cli.py" "$@"; }
aq overseer status        # metadata only
```

`status` shows the generation and a `health` value:

- `vacant`: nobody is on duty (`holder` is `null`). Mail is saved for the next overseer.
- `live`: the holder's registered session is running in its terminal.
- `unknown`: inspection didn't settle it. Treat the holder as on duty.
- `gone`: the holder's terminal finished or was replaced, its agent process exited, or its mailbox was retired. Only this allows `takeover`.

## Sending to the overseer (any agent)

```sh
aq overseer send 'my-row: done, report at ~/wt/example.out/REPORT.md'
aq overseer send 'my-row: blocked on X' --as MY-REGISTERED-SLUG   # marks the sender verified
```

This always means the current overseer, never a cached address. The message is committed first. Then the holder's terminal may get a fixed notice, which never contains your words. The receipt's `outcome` tells you what happened:

- `notified`: Herdr accepted the notice. That means nudged, not read.
- `quiet`: no additional notice was sent. A recent one exists or is still in flight, or the overseer read its inbox recently with mail still pending.
- `saved`: nobody is on duty.
- `held`: no notice was sent. The reason says why: the holder's session changed (for example a reused address), it is blocked, or the role changed hands first.
- `uncertain`: the notice may or may not have arrived. Don't resend.

In every case the message waits in the role's mailbox until an on-duty overseer acknowledges it. If your send was interrupted before you saw a receipt, it may already be saved. Ask the overseer, don't send it twice.

**The nudge is best effort.** Herdr sends to a terminal address, not to a role. If a handover or an address reuse happens in the moment between the last check and the send, a former overseer or an unrelated session can get one notice. The notice has no content and only says to check `status`, so the cost is one stray line. It's the same trade-off the monitor makes. Overseers don't rely on it: they also check at every stopping point.

Without `--as`, the sender shows as `unverified tXX`. That's a label taken from your environment, not proof of identity. An `--as` that can't be verified fails instead of becoming anonymous. Nothing sent here counts as the user's approval. There is no broadcast.

`aq monitor handle ID overseer --to SLUG` is a different path. It forwards one Tasks & Asks item to a named mailbox, and it doesn't follow the role. Check `aq overseer status` and pass the current holder's slug. Even then, the two steps aren't atomic. Don't send the same words through both paths.

## Taking the role, start to finish

The person running the machine starts overseers by hand, so there's no spawn picker. Use a unique lowercase slug and your own terminal ID (`$HC_TERMINAL_ID`, or `hc ls`). Pass `--terminal` every time, because a daemon-hosted Codex session can't register without it. Every generation below is the actual integer from the last `status` or receipt. Never compute one.

Before `claim`, `accept` or `takeover`, check that your actual model and provider route may read the whole overseer mailbox, including its history, under the retention and access rule your profile or team follows. `--eligible` records that you checked. The tool can't verify it. If you can't confirm it, or this session can't register, stop and tell whoever started you. Routing supports verified Claude Code and Codex sessions.

```sh
aq register my-slug --terminal t12                    # once, from your own session
aq overseer status                                    # say it shows "generation": 4, holder null
aq overseer claim my-slug --generation 4 --eligible   # receipt: "generation": 5
aq overseer inbox --as my-slug --generation 5
aq overseer ack 31 32 --as my-slug --generation 5     # IDs you have handled
```

`claim`, `accept` and `takeover` show how many messages are pending, never their content. Run `inbox` straight after.

**Pending until acknowledged.** `inbox` returns pending mail oldest first, 50 at a time (the receipt's `cursor` is the `--after ID` for the next page, or `null` when there is none). Reading changes nothing, so reading twice is safe and a lost response loses nothing. `ack ID ...` marks what you have handled. Anything you haven't acknowledged stays pending, including across a handover or a crash. Neither reading nor acknowledging guarantees an action happened exactly once. If you're unsure whether you acted on a message, check its subject before you redo it. `inbox --all` and `show ID` include acknowledged mail.

Check `inbox` at every stopping point, not only when nudged. After a read that leaves mail pending, nudges pause for 15 minutes. Once everything is acknowledged, the next arrival can nudge again.

## Handing over

```sh
# Successor, in its own session:
aq register new-slug --terminal t34
# Incumbent (its generation is 5):
aq overseer handoff new-slug --as my-slug --generation 5
# Successor, with the same generation:
aq overseer accept new-slug --generation 5 --eligible   # receipt: "generation": 6
aq overseer inbox --as new-slug --generation 6
```

The incumbent stays on duty until `accept` commits, and mail arriving before then goes to the incumbent. Whatever the incumbent hasn't acknowledged is pending for the successor. To avoid acting twice, the incumbent should acknowledge what it handled before it hands over. Once the generation changes, every role command from the old session fails and names who is on duty now. The incumbent can `withdraw --as my-slug --generation 5` before acceptance.

If the holder's `health` is `gone`, a new session can run `aq overseer takeover new-slug --generation 5 --eligible`. A quiet or `unknown` session isn't gone. Ask it to hand over, or have the person running the machine close it first. No timeout ever moves the role. `retire-route` refuses the current overseer and its nominee.

To leave without a successor, run `aq overseer stand-down --as my-slug --generation 5`. The role goes vacant, and new mail is saved for the next overseer.

## Revive (optional, manual)

This applies if you use Revive, the optional Herdr mod that resumes sessions after a restart; nothing here changes it. A revived or resumed old overseer is a new process, so its role commands fail, and it can't act in the role. **After any gap or restart, run `aq overseer status` before acting as overseer.** If you're leaving for good and don't want your terminal resumed after a restart, turn off its auto-resume yourself in the Revive dialog, or run `node ~/.config/herdr-app/mods/revive/revive.mjs auto YOUR-TID off` from your own terminal. That setting stays with the terminal for later sessions too. If the terminal also serves as the monitor, leave it on.

## Limits

- A session usually can't nudge itself: macOS `pgrep` hides its own ancestors, so that notice is usually `held`. When the agent is its terminal's direct foreground program, the notice can still go out. Either way the mail is saved, and whether a notice arrives depends on Herdr.
- Same-user local software: this prevents misrouting, not a hostile local process.
- The role fence covers these commands only. A replaced overseer can still message workers directly with `hc send`, so check `status` after any gap.
- Workers can end with the session that started them (check how yours were launched). An outgoing overseer stays open until its workers finish, or hands them over explicitly. The role moves, but processes don't.
