---
description: Act on a /review-eval assessment of my own APP PR — apply the fixes, bot and human, draft terse replies, and after "go" push, reply to and resolve bot threads, and reply to human threads as I approved.
argument-hint: "[pr-number]"
---

You are executing `/address-review`. Arguments: `$ARGUMENTS`

This is the step after `/review-eval` on one of my PRs. It runs in two halves with my "go"
between them: nothing is pushed, posted or resolved before I say it.

## Rules

- Only my PR: `gh pr view <n> --json author,headRefName,headRefOid` — author must be
  `gh api user --jq .login`, the current branch `headRefName`, the tree clean, `HEAD` at
  `headRefOid`. Otherwise stop and say why.
- Bot feedback (author `__typename` is `Bot` or the login ends in `[bot]`) gets the whole flow.
  Human feedback (threads, reviews and PR comments from people) gets the same fixes, and its
  replies are drafts I approve in the "go" step, written per `~/Documents/notes/20-workflows/voice.md`.
  On "go" they are posted as approved or as I edited them. A human thread is never resolved: the
  reviewer resolves it. A pushed fix on human feedback also gets a 👍 reaction.
- Push before replying. A reply never names a commit.
- Never edit the PR title, labels or reviewers. Never approve, merge, amend or skip hooks. The body
  changes only for a GIF that shows a screen a pushed fix changed: re-record it with `pr-gif`, which
  replaces it in place.

## 1. Load the assessment

The newest `reviews/*pr<n>-assessment-*.html`. None, or older than the newest feedback on the
PR → run `/review-eval <n>` first. Take each finding's id, reviewer, thread id, severity
and verdict from it; re-read thread state from GraphQL (`reviewThreads` with `id isResolved
isOutdated comments { nodes { databaseId author { __typename login } body } }`) so nothing
already resolved is acted on.

## 2. Prepare (no push, no posting)

Read `~/Documents/greed/claude/false-positives.md` first. A bot finding that matches an entry there is **Push back**,
whatever the assessment says, with the entry's reason as the reply.

Per finding, bot or human, by verdict:

- **Fix** — make the change the assessment describes, following `docs/conventions/general.md` and
  that side's `docs/conventions/{backend,frontend}.md`. A finding names one site; fix the class. Grep every
  other caller, mutation or path that hits the same key, field or pattern and fix those too, and
  name them in the reply (e.g. re-extract invalidates a cache, so does re-crop). Leave it uncommitted. Reply: `Done.`, or one
  sentence on what the code does now when "Done." would not tell a later reader what changed.
- **Push back** — no code. Reply: the counter-argument in one line, led by `Not needed:`,
  `Deliberate:` or `Won't fix:`.
- **Already addressed** — no code. Reply: `Done.`
- **Outdated bot thread whose point no longer stands** — no code, no reply, resolve only.
- **Defer** or **Needs the author** — leave the thread alone and list it for me.

A bot PR-level comment (e.g. the `<!-- review -->` one) gets a single PR comment instead,
one entry per item: the item quoted verbatim as a `>` blockquote, then `Done (<what>).` or
`Won't fix: <reason>.` on the next line. The bot comment is then hidden as resolved, so the quote
is the only thing that tells a reader what the reply answers.

Replies are documentation, not argument: nobody re-reads them, so the shortest line that records
what happened. Run them through `unslop` before showing.

Then run the smallest checks for what changed:

- frontend: `cd frontend && pnpm exec tsc --noEmit` and
  `pnpm exec vitest run --changed origin/main`
- backend: `cd backend && ./gradlew compileJava compileTestJava -q` and
  `./gradlew test --tests <unit test classes for the changed files>`. Skip
  `*IntegrationTest` (they need Docker; CI runs them) unless the change touched a
  `*Repository` or query class.

A failing check you cannot fix within the finding's scope → revert that finding's change, move it
to the list for me, and say why.

A Fix that changes what a screen shows or does is verified live and shown to me: `greed up <key>`
unless the stack is up, then drive it with `greed browser <key>` and `vibium --session <key>` on
`http://<key, lowercase>.app.localhost`. Capture the screen *before* making that fix (the PR
head as it is), then the same screen after it: screenshots for a static change, a GIF (as the
`pr-gif` skill records one) for an interaction. Save them under `reviews/<KEY>-pr<n>-proof/`. Run
`/before-after` when `plans/<KEY>-before-after.html` exists; it has to be regenerated against the
new code. A fix that does not work live counts as a failing check.

Then build what I read before saying "go", with the `report` skill (`greed report`), at
`reviews/<KEY>-pr<n>-address-<YYYY-MM-DD>.html`, a local file, never posted or published:

- Verdict: how many fixed / pushed back / left for me, and anything blocking.
- "Findings": a row per finding, in plain words, never a bare id since I have not read the
  assessment: what the reviewer says, what we do about it and why, tagged by severity. Its before
  and after images or GIF go in the row, or the check that covers it in the text. The reply as it
  will be posted is the row's comment; for human feedback it is a draft awaiting my approval.
- "Left for me": Defer and Needs-the-author items, one row each, only if there are any.

In chat: the bottom line, the file path, and `Say "go", or e.g. "skip R5, go".`

Stop here.

## 3. Ship (only on "go")

1. Apply what I said: a skipped Fix has its change undone and its thread left untouched; an edited
   reply is posted as I wrote it. Re-run the checks if code changed since step 2.
2. If there are code changes: one commit, subject `fix: <head branch name>`, a body line per
   finding id, then `git push`. A rejected push ends the run.
3. Per bot thread, via GraphQL: `addPullRequestReviewThreadReply` (never the REST replies endpoint),
   then `resolveReviewThread`. PR-level: `gh pr comment <n> --body-file -`, then `minimizeComment`
   with `classifier: RESOLVED` on the bot comment.
4. Per human thread: post the approved reply with `addPullRequestReviewThreadReply` (a PR-level
   comment: `gh pr comment`), without resolving it. When its Fix was pushed, also `addReaction` with
   `content: THUMBS_UP` on the comment it came from (the thread's last comment from that person).
5. Per PR-body GIF whose screen a pushed fix changed: re-record and replace it (`pr-gif`). List
   which GIFs were redone in the report.

When I skipped a finding because it is wrong rather than just not for now, append one line for it
to `~/Documents/greed/claude/false-positives.md` (the pattern, `—`, why it does not hold), skipping it if an entry
already covers it.

Report: pushed or not, bot threads replied and resolved by id, human threads replied to by id, and
what is left for me.
