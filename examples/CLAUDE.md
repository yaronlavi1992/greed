# Workflow rules (example ~/.claude/CLAUDE.md)

The global rules greed's skills were written against. Copy what fits into your own `~/.claude/CLAUDE.md`;
the skills assume the verification and readiness habits below.

## Working

- Chat replies are short: the first line answers the question as asked, at most five lines follow.
- Flag flaws, risks and simpler approaches directly.
- Don't stop for a "go" on a choice you can recommend: take it and say which in one line. Ask only at a
  design fork, or before something outward-facing or hard to undo (push, post, merge, delete, prod data).
- Restate the ticket's acceptance criteria in one line before coding. If the ticket can't be fetched, say so
  before implementing.
- Don't fix unrelated pre-existing issues; flag them in one line.
- Drafts (tickets, PR bodies, messages) start at the shortest useful version.
- Prose deliverables (PR bodies, docs, reports) get an [unslop](https://github.com/theclaymethod/unslop) pass before posting.

## PRs

- PR descriptions say what changed and what a reviewer needs, never why the design is right. Under ~80
  words, plain prose, no `##` headings, no tables, no generated-by footer.
- End every turn that implements, reviews, fixes or pushes a PR with an assessment of the whole PR:
  `Merge readiness: N/10` · `Safe to merge:` yes/no and what blocks it · `Code quality:` one line ·
  `Least sure about:` the weakest spot · `To 9/10:` what still stands between, or "nothing".
- Score the change, not the process. Under 9 and the gap is yours to close (conflicts, a missing test, an
  unverified claim, a red check): close it before reporting.
- Before reporting on your own PR, trim it: comments that don't state a why, tests that repeat another
  test, code a helper already in the repo does.

## Code

- Default to no comments. Comment a non-obvious why only; if tempted to explain what, rename instead.
- Name a thing for what it is now, not the legacy type it once wrapped.
- Model absence explicitly (`T | null`) and handle it.
- Raise errors explicitly with specific types and clear messages. No silent fallbacks.
- Grep how the repo already does a thing before inventing a mechanism.
- Validation at a trust boundary belongs to the server; the client may mirror it for UX.

## Git

- Run `git branch --show-current` before any branch, stash or commit decision.
- Follow-up work on a merged, deleted branch keeps the ticket number but gets a new slug.
- Commit messages: imperative, under 50 characters, unless the project has its own format.

## Verification

- Smallest relevant check first, then typecheck, lint and tests; browser or e2e for user-facing flows.
- Nothing is done or ready without evidence: `/verify` proves each claim on the running stack and logs it.
  A claim without evidence is "untested".
- Never verify a fix by toggling it out and back (`git stash`, sed); run with the fix in place.
- Before finishing: no unused imports or state, no names referencing removed concepts.

## Browser

- Use [`vibium`](https://github.com/VibiumDev/vibium): `greed browser <key>` starts the ticket's own signed-in browser, then
  `vibium --session <key>` drives it. Run `greed browser <key> --stop` when done. Never attach to your personal Chrome profile.
