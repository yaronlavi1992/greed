---
description: Review someone else's APP PR end to end — /review report, live test of the change, terse inline drafts; posts only with --post or on "post"
argument-hint: "[pr-number] [--post]"
effort: high
---

You are executing `/review-pr`. Arguments: `$ARGUMENTS`

This chains what is otherwise six prompts: review, test live, verify, keep only what is worthy,
draft, post. Nothing reaches GitHub until the last step, and that step needs `--post` in the
arguments or the user saying "post".

## 1. Resolve the PR and the round

PR number from the arguments, else `gh pr view --json number` on the current branch. Ticket key
from the head branch (`PROJ-1234-…`, `ML-1234-…`).

Look up my latest review on the PR (`gh api repos/{owner}/{repo}/pulls/<n>/reviews`, author =
`gh api user --jq .login`). If one exists, this is a **re-review**: the scope is
`git diff <that review's commit_id>..origin/<head branch>`, plus whether each of my earlier
threads was addressed (GraphQL `reviewThreads`, my comments only). Say which round it is in one line.

`git fetch origin` and make sure the checkout is on the PR head and clean before reading code.

## 2. Review

Before reading the diff, load what we already know. The report gets a "Context" section listing each
source read, or "none" where a source doesn't exist:
- the ticket's epic (`acli jira workitem view <KEY>`, its parent), the epic's other tickets and their
  open PRs, so the review judges fit with the rest of the work
- the design doc the epic links (Confluence; `agent-browser` when the API can't reach it)
- the briefing for the epic or area in `~/Documents/notes/20-workflows/briefings/`; check a line
  against its source before a finding relies on it, and never cite an `(inferred)` line as fact
- for a revert or hotfix: the PR it reverts and the request behind it. That diff is the spec; check
  every point of the request against it

Follow `.claude/commands/review.md` Steps 1–6 for this PR, unchanged, including the HTML
report in `reviews/`. In a re-review, Steps 4–5 cover only the re-review scope above, and the report
gets an extra section: each earlier thread of mine — addressed, partly, or not.

Then run `greed comments` in the worktree: every comment the PR adds. Each should say a why the code
can't; one that narrates what the code does, or explains why a workaround is fine instead of fixing
the cause, is a finding (suggest the rename or the fix that makes it unnecessary).

Three questions get their own answer in the report, every time, because a diff can pass every other
check and still be the wrong shape. Each one ends in findings or in a note naming what you searched:

- **Rules and patterns:** does each changed file do things the way `docs/conventions/` and its
  neighbours do (naming, error handling, state, tests, comments)? Read two sibling files per changed
  file before judging.
- **Reuse:** for each new helper, component, hook, type, query or test fixture the PR adds, grep for
  one that already does it. Name what you grepped.
- **Simpler or different:** would another approach make this diff smaller or remove a moving part (a
  native element, an existing endpoint, doing it server-side, not doing it at all)? Say which and what
  it would save, or say why the PR's approach is the right one in a line.

Keep findings out of chat until the Step 5 report: they aren't verified until Step 4. Short progress notes are fine.

## 3. Test live

Test the PR itself, whether or not Step 2 found anything — a code read misses what only shows up
when the feature runs. Skip this step only when the diff has no behaviour a running app could show
(CI, infra, docs, test-only, a pure refactor), and say which.

Follow `/verify` (`~/.claude/skills/verify/SKILL.md`) steps 1–4 with the PR's claims: the ticket's
acceptance criteria, every behaviour the PR description claims, and the edge cases the diff makes
likely. Note whether you started the stack. Every check lands in `plans/<KEY>-evidence.tsv` with its
evidence file; a `fail` is a finding like any other. The stack runs against dev; changing dev data
to reproduce is fine.
- Where a finding claims a regression, reproduce it on `main` too.

## 4. Verify

Every finding gets checked before it can be posted. Drop what is shown wrong; keep what could not
be shown either way. Also drop a finding that matches an entry in `~/Documents/greed/claude/false-positives.md`.

- **Code-level claims** (a missing guard, a wrong branch, an unhandled null): trace the caller and
  the state that triggers it. If the trace breaks, drop the finding.
- **Behaviour claims** (the UI does X, the API returns Y, data ends up Z): reproduce on the stack
  from Step 3. A claim that did not reproduce, or could not be tried (Step 3 skipped, no data
  for the state), stays in the Step 2 report, updated to mark it **unreproduced** with what was
  tried. It is never drafted or posted; list the unreproduced ids under the draft table.

## 5. Draft

Load `review-comments` and apply its filter gate. What survives becomes inline comments:

- One comment per finding, on the PR's own changed lines (`side: RIGHT`, line numbers at head).
- Written to a professional peer: no praise, no padding, no lecturing. Where the fix is a judgment
  call, ask ("wdyt?", "would X work here?") instead of prescribing; prescribe only a definitive fix.
- The shortest wording that keeps the point: the ask first, the evidence in one line after. I should
  never need to ask for it terser. A `suggestion` block
  whenever the fix is definitive and fits the commented lines exactly.
- No review body. No replies on existing threads, mine or anyone's.
- Run the comment bodies through `unslop` before showing them.

Then build the page I read, with the `report` skill (`greed report`), at
`reviews/<KEY>-pr<n>-review-<YYYY-MM-DD>.html`: a "Findings" section with one row per surviving finding
(its screenshot from Step 3 or 4 in the row, its comment as it will be posted), then "Rules and
patterns", "Reuse" and "Simpler or different" as their own sections, then "Unreproduced" if any. A
finding about something visible has its screenshot; take one now if Step 3 didn't. In chat, give the
path and nothing from the rows. Screenshots are not uploaded to GitHub; I do that for the ones I want.
Save every screenshot under `plans/` (gitignored), never the worktree root: an untracked file there
keeps greed's watch from removing the worktree after the merge.

Then, and nothing else:
- **Tested:** what ran live, `N pass · N fail · N inconclusive`, and the evidence log path.
- **Bottom line:** "approve-worthy" (a re-review with nothing surviving and every earlier thread
  addressed), or the comment count and the most important one.
- The merge-readiness lines from CLAUDE.md.

Stop here unless the arguments contain `--post`; post when I say "post".

## 6. Post (only on `--post` or "post")

One review via `gh api repos/{owner}/{repo}/pulls/<n>/reviews --method POST`, `event: COMMENT`,
`commit_id` = current head, the drafted `comments`, and no body. If GitHub rejects the empty body,
retry once with a one-line body naming the comment count. A 422 on a line means it is not in the
diff: drop that comment from the call and tell the user which. Never approve or request changes —
that is the user's call.

## 7. Clean up

`agent-browser --session <key> tab close` and `close`. If this command started the stack, `greed down
<key>` after posting — or tell the user it is still up if you stopped at the draft.

Report: report path, round, verdict, posted or drafted, stack state.
