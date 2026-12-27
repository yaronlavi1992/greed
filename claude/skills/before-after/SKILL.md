---
description: Before/after screenshots of an APP ticket's UI change, side by side in plans/ — first run captures "before" from the base code on the worktree's own stack, the next run captures "after" and writes the page. Started by greed around /implement.
argument-hint: "[before|after]"
effort: medium
---

You are executing `/before-after`. Arguments: `$ARGUMENTS`

Ticket key from the current branch (`PROJ-1234-…` → `PROJ-1234`, lower-case `proj-1234` for URLs).
Shots live in `plans/shots/<KEY>/`; the page is `plans/<KEY>-before-after.html`.

## Does this ticket change a screen?

Judge from the newest `plans/*.html` for this ticket, or from the diff once there is one. No
screen changes (backend-only, infra, a refactor with identical output) → say so in one line and
stop; write nothing.

## Phase

`before` or `after` from the arguments; otherwise `after` if `plans/shots/<KEY>/screens.md`
exists, else `before`.

### before

The source of "before" is always this worktree's own stack showing its base code. While code is
untouched (`git status --porcelain` clean and `git diff --quiet origin/main...HEAD`) that is simply
the stack as it is. Once code has changed — `/implement` went on from its plan in the same
turn, e.g. after a question — put the base back with `greed base <key> on`, capture, then
`greed base <key> off`. That command snapshots the work first and checks the restore against it;
never stash, revert or toggle the change any other way. `greed base <key> off` runs even when a
capture fails, and if it reports a mismatch, stop and pass its message on. When the change touches
`backend/`, restart the stack after each switch (`greed down <key>`, `greed up <key>`): only
the frontend hot-reloads. When the before was taken this way, go straight on to the after phase in
the same run.

1. Serve the local stack unless it already is: `greed up <key>`; wait for
   `http://<key>.app.localhost/` and the API's `/actuator/health`.
2. From the plan (or the diff, once there is one), list the screens and states the change touches,
   by their names and routes. Find dev data that shows each
   (Mongo dev MCP is fine to query; changing dev data to set up a state is fine after `greed claim
   <record key>`, which fails while another worktree holds it; `greed release` at clean up).
3. `greed browser <key>`, then `vibium --session <key> page new <url>` per screen on the before source,
   and `screenshot -o plans/shots/<KEY>/before-<n>-<slug>.png` for each state.
4. Write `plans/shots/<KEY>/screens.md`: per screen, the URL, the steps to reach the state, and
   the data used — enough for the after run to reproduce it exactly.

### after

Needs `screens.md`. No code changes yet → stop, nothing to compare.

1. Same stack (it hot-reloads; `greed up <key>` again if it is down).
2. Reproduce every screen in `screens.md` and save `after-<n>-<slug>.png` next to its before.
   A screen the change adds has no before — show it alone and say so in its caption.
3. Write `plans/<KEY>-before-after.html`: self-contained (inline CSS, light and dark via
   `prefers-color-scheme`), images embedded as base64 `data:` URIs (Claude Desktop's Browser pane loads no relative files), one row per screen with before left and
   after right at equal width, a one-line caption naming the screen and what changed. Header:
   ticket key linked to `https://example.atlassian.net/browse/<KEY>` and the date.

## Clean up

`greed browser <key> --stop`. Leave the stack up.

Report one line: the path written (or why nothing was), and the stack URL.
