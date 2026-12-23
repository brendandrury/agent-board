# My tickets (prototype)

A read-only panel of the Jira tickets assigned to you: key, a best-effort
linked PR, summary, status, and "needs you" (Jira's own `Blocked` status).
Built the same way `agent-roster` reads the agent board's sessions file
instead of polling live: this mod never talks to Jira. It only reads
`~/.local/share/agent-tickets/my-tickets.json`, a snapshot that a Claude or
Codex session writes with a read-only Jira tool (any MCP server that can run a
JQL search). There is no live
Jira connection inside Herdr, so the snapshot goes stale until someone
regenerates it.

## Regenerating the snapshot

From a session with read-only Jira access (a read-only tool is enough; the
mod needs no write access):

1. Confirm which account the tool is signed in as (only needed once).
2. Search with `jql: "assignee = currentUser() AND resolution = Unresolved ORDER BY updated DESC"`
   and the fields `summary,status,priority,issuetype,updated,labels,flagged,comment`.
   Page through the results for more than one page's worth; the first
   version of this mod only pulled the first 40.
3. Turn the result into the shape below. Depending on the tool, `status` and
   `statusCategory` may need pulling out of a flattened status line, and `pr`
   is a regex match on the latest comment's text (below).
4. Write the result as JSON to `~/.local/share/agent-tickets/my-tickets.json`:

```json
{
  "fetched_at": "2026-12-21T15:30:00-05:00",
  "identity": { "displayName": "Your Name", "accountId": "..." },
  "tickets": [
    {
      "key": "PROJ-123", "url": "https://.../browse/PROJ-123",
      "summary": "...", "issuetype": "Story", "priority": "Medium",
      "updated": "2026-12-18T12:22:17.891-0500",
      "status": "In Review", "statusCategory": "indeterminate",
      "labels": [], "pr": { "number": 42, "url": "https://github.com/.../pull/42" },
      "needsMe": false
    }
  ],
  "note": "free text shown nowhere in the UI yet; keep it honest about limits"
}
```

The mod re-reads this file every 5 minutes and on open, so dropping in a
fresher file is enough; no reload or restart needed.

## Known limits (as of the first build, December 2026)

- **PR numbers are not a Jira field here.** A plain read-only Jira tool usually
  doesn't expose Jira's GitHub dev-panel data, only ordinary
  issue/search/comment reads. The `pr`
  value is a regex match (`PR #123`, a `.../pull/123` URL) against the
  latest comment's text, which the tool may truncate. On the first real
  pull, 9 of 40 tickets matched; at least 3 more clearly had an open PR
  mentioned in a comment with no recoverable number in the truncated text.
  Treat an empty PR cell as "unknown", never as "no PR".
- **"Needs you" is only Jira's literal `Blocked` status.** Nothing about
  comment authorship, flagging, or staleness is inferred yet.
- **Not live.** The snapshot is a point-in-time file; there is no mechanism
  here that refreshes it on a schedule.
- The first build pulled only the first 40 tickets (most recently updated,
  unresolved, assigned to you). Page through for more.

## Removing this prototype

Close its tab/pane in Herdr, then delete this folder and, if nothing else
should keep the snapshot around, `~/.local/share/agent-tickets/`.
