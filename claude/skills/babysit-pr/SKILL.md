---
description: Fix-up of one of my APP PRs, started by greed's watch on its worktree — resolve conflicts with its base or fix red CI, verify, push. Never touches review threads.
argument-hint: "<pr-number> conflicts|ci [--dry-run]"
effort: medium
---

You are executing `/babysit-pr`. Arguments: `$ARGUMENTS`

greed's watch started you on the PR's worktree, usually while I am away. Work through without
asking. Run the push exactly as written below: a ticket-branch push goes through on its own, and
anything else asks me — let that prompt wait and never route around it.

## Rules

- Work only in the current checkout, on the PR's head branch.
- Push only `git push --force-with-lease origin <branch>` after a rebase, or plain `git push` for
  new commits. A rejected push ends the run.
- Never reply to, resolve, or comment on threads. Never edit the PR title, body, labels or
  reviewers. Never approve or merge. Never amend or squash existing commits. Never skip hooks.
- Unsure is a stop, not a guess: a conflict where both sides change behaviour and the intent is
  unclear, a failure you cannot attribute. Put the tree back to where it started
  (`git rebase --abort`, or `git reset --hard <starting HEAD>` — it was clean when you began) and
  say what the user has to decide.
- `--dry-run`: investigate and report what you would do. Change nothing, push nothing.

## 1. Check you may act

`gh pr view <n> --json author,headRefName,headRefOid,baseRefName,mergeable,statusCheckRollup`.
Stop unless the author is `gh api user --jq .login`, the current branch is `headRefName`, `HEAD`
equals `headRefOid`, and `git status --porcelain` is empty. Note the starting `HEAD` and the base
(`baseRefName`) — a stacked PR's base is its parent's branch, not `main`.

## 2a. conflicts

1. `git fetch origin <base>`, then list `git log --format='%h %s' origin/<base>..HEAD`. A stacked
   branch also carries its parent's commits (subjects naming another ticket), which no longer match
   once the parent is rebased or squash-merged:
   - only this ticket's commits → `git rebase origin/<base>`
   - this ticket's commits on top of another ticket's → `git rebase --onto origin/<base> <newest
     other-ticket commit>`, so only this ticket's commits are replayed
   - anything else (unkeyed or interleaved commits) → stop: cutting there could drop work
2. For each conflicted file, read both sides and the base commits that touched it
   (`git log -p origin/<base> --since=<PR's first commit date> -- <file>`). Keep the base's
   structure and re-apply the PR's intent on top. Never resolve by dropping one side's behaviour
   wholesale.
3. After the rebase, check the layers the PR touches:
   - frontend: `cd frontend && pnpm exec tsc --noEmit`, plus
     `pnpm exec vitest run --changed origin/<base>`
   - backend: `cd backend && ./gradlew compileJava compileTestJava -q`, plus
     `./gradlew test --tests <unit test classes for the files you resolved>`. Skip
     `*IntegrationTest` (they need Docker; CI runs them) unless the resolution touched a
     `*Repository` or query class.
4. All green → `git push --force-with-lease origin <branch>`.

## 2b. ci

1. `gh pr checks <n>`; for each failed run `gh run view <run-id> --log-failed | tail -200`.
2. Caused by the PR (a test, lint, type or build error in or due to its changes): read
   `docs/conventions/general.md` and that layer's `docs/conventions/{backend,frontend}.md`, make the smallest fix,
   reproduce the failing check locally and see it pass, then commit with the repo format — subject
   `fix: <head branch name>`, a one-line body saying what broke — and `git push`.
3. Not caused by the PR (flaky test, infra, main itself broken): `gh run rerun <run-id> --failed`
   once and report which.

## 3. Report

Two or three lines: the reason, what you did, what was verified, pushed or not.
