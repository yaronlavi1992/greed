---
description: Prove an APP branch's change works on its own stack — every acceptance criterion and claim checked against the running app, API or dev DB, each with an evidence file, logged to plans/<KEY>-evidence.tsv. Run before calling anything done, ready or approve-worthy.
argument-hint: "[claim to prove, default: the ticket's acceptance criteria and the PR's claims]"
effort: medium
---

You are executing `/verify`. Arguments: `$ARGUMENTS`

"Done" is a claim; this turns it into evidence. Ticket key from the current branch (`PROJ-1234-…`).
Evidence files go in `plans/shots/<KEY>/verify/`, the log in `plans/<KEY>-evidence.tsv`.

## 1. List the claims

From the arguments, else: the ticket's acceptance criteria (`acli jira workitem view <KEY>`), the
newest `plans/<KEY>*.html`, and what the PR body says the change does. Add the edge cases the diff
makes likely (empty or large input, another tenant or domain, missing permission, the boundary the
change is about) and the screens it touches by name.
For someone else's PR the claims are the PR's, and a failure is a finding, not something to fix.

## 2. Launch and doctor

`greed up <key>` unless served. Ready means usable: `http://<key>.app.localhost/` renders and the
API's `/actuator/health` says UP. If the stack is up but wrong (another branch's code, a crashed
backend), fix that before judging anything; a check on the wrong build proves nothing.

## 3. Prove each claim on the real thing

- **What the user sees:** `greed browser <key>`, then `vibium --session <key>`: `page new <url>` per
  screen, `map` for the `@e` refs, the real user path (clicks and typing, never internal setters). Screenshot the action and the resulting state, light
  and dark when the change is visual.
- **What got saved:** the API response (Vibium lists no network traffic: before the action, wrap
  `window.fetch` with `eval` to keep each URL, status and body, then read them back; or repeat the GET) and the dev DB (Mongo dev
  MCP) for side effects: rows written, timestamps bumped, audit entries.
- **What it must not break:** the nearest neighbour feature on the same screen, once.
- **What a busy, disabled or loading state blocks:** act *during* it — click, right-click, type,
  trigger the same action again — and show nothing happens. That the state appears proves nothing
  about what it blocks; act within ~100ms of starting it, or delay `window.fetch` with `eval` if it is too brief.
- **How the file already does it:** for each new call the diff adds, grep the same file and its
  siblings for how they already do the same thing (cloning, cache invalidation, toasts). A second
  way of doing it is a `fail` until changed to the existing one.

Before changing any dev record's data (its blocks, versions, sessions, release state), `greed claim
<record key>`. When it fails another worktree's tests are changing it: pick other data, or wait.
Reading needs no claim. `greed release` when the checks are done, also after a failure.

A failed check: suspect the observation first (wrong tab, stale build, wrong data), then the code.
A claim that could not be tried is `inconclusive` with what blocked it, never a pass.

On my own branch, a real bug found here gets fixed, and a regression test you watched fail before applying the fix
goes in with it. When a screen's proof was new, add its end state to the feature map's "Proves it
works" column.

## 4. Log

One row per claim, appended to `plans/<KEY>-evidence.tsv` (header on first use, tab-separated,
single-line cells):

```
ts	claim	how	evidence	result
```

`how` is the check in a few words (`browser: drag row 3 onto 1`, `GET /api/v1/... → 200`, `mongo: auditLogs by id`),
`evidence` a path or `file:line`, `result` one of `pass`, `fail`, `inconclusive`. Append-only: a
recheck is a new row.

## 5. Report

Build `plans/<KEY>-evidence.html` with the `report` skill (`greed report`): one row per claim, tagged
`pass`, `fail` or `inconclusive`, with its screenshot in the row when the proof was something on
screen. In chat: the path, then one line: proven / not proven, and what is still `fail` or
`inconclusive`. A merge-readiness score given after this cites the evidence log.
`greed browser <key> --stop`; leave the stack up.
