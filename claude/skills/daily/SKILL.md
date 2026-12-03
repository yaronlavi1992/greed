---
description: Write today's entry in my daily standup notes from what actually happened since the last one — PRs, reviews, tickets, support, Claude sessions
argument-hint: "[extra notes]"
effort: medium
---

You are executing `/daily`. Arguments: `$ARGUMENTS`

The file is `~/Documents/notes/10-meetings/daily.md`, newest entry first, each one headed
`## DD-MM-YYYY`. Read the newest three entries first: they set the format and the voice, and they
say what was already reported.

## 1. Window

From the newest entry's date to now. Today already has an entry → update that entry instead of
adding a second one; never touch older entries.

## 2. Gather (read-only)

- My PRs: `gh search prs --repo acme/app --author=@me --updated=">=<since>" --json number,title,state,createdAt,closedAt,url --limit 50`,
  plus `gh pr list -R acme/app --author @me` (search's index lags and misses fresh
  pushes), then `gh pr view <n> --json reviewDecision,reviews` for open ones (approved, changes requested,
  awaiting review).
- My reviews: `gh search prs --repo acme/app --reviewed-by=@me --updated=">=<since>" --json number,title,author,state --limit 50`,
  excluding my own PRs; for each, my latest review state and whether it merged.
- Jira: `acli jira workitem search --jql 'assignee = currentUser() AND updated >= "<since date>"' --fields key,summary,status --json`.
- What I worked on that left no PR: my prompts in Claude sessions since then —
  `~/.claude/projects/*/*.jsonl` modified in the window (the notes repo too: the Teams follower runs
  there), `type == "user"` entries, text blocks joined when content is a list. Strip
  `<system-reminder>…</system-reminder>` blocks before reading: Desktop prepends them, so my words
  come after. Skip `<command-…>` wrappers, compaction summaries, interruption notices and greed's
  `Call SendMessage…` relays. Support work, investigations and data fixes usually only show up here.
- greed's state in `~/.local/state/greed/greed.db` (`runs`, `events`; `at`/`created` are unix
  seconds): triages, feedback rounds and merges in the window, only to place work; never report
  the watch itself.
- Briefings in `~/Documents/notes/20-workflows/briefings/` and their commits in the window
  (`git -C ~/Documents/notes log --since=<since>`): read every briefing there, not a fixed list —
  new ones get added per topic. Their "Where things stand", decisions and next actions are the
  source of truth for that topic's state, including work that merged in other repos (platform).
  Briefing lines end `(<source>, checked MM-DD)` or `(inferred)`: never state an `(inferred)` line as
  fact, and check a line against its source again before the entry relies on it.
- `$ARGUMENTS`, verbatim intent, wins over everything above.

## 3. Focus

What I own this week ranks the entry. Take the team's newest calendar-week ticket
(`acli jira workitem search --jql 'project = PROJ AND summary ~ "Calendar week" ORDER BY created DESC' --fields key,summary --limit 1 --json`,
then `acli jira workitem view <key> --fields description --json`; the description is Atlassian
document JSON) and the newest entry in `~/Documents/notes/10-meetings/weekly.md`.

- **Week goal I own**: an item under `Me` in the ticket's `People` section that also appears under `This week` in its goals.
- **Owned**: any other item under my name there, or a bullet in my newest weekly entry.
- Everything else (support, reviews, side work) comes after.

Match by topic, not exact wording ("bulk block editing" is "Bulk-editing consolidation demo").

## 4. Write

Only what colleagues care about at standup: outcomes and what is next, not how. Same shape as
the recent entries:

- `merged:` with sub-bullets when more than one.
- The current main topic as one bullet with its state (in review, demoed, deployed to preview…),
  sub-bullets for its parts only when it has several PRs.
- `looking into:` / `working on:` for things without a PR yet.
- `support:` for forum posts, prod data fixes, helping a colleague — one line each, what was
  done or found.
- `reviews:` one line per PR in plain words (not the branch name), with a short state in
  parentheses when it is not just "reviewed" (approved, merged, left a question).

Lowercase, terse, no ticket keys, no PR numbers, no links, no tooling chatter (worktrees, agents,
skills, the watch). Drop anything already in the previous entry unless its state changed.

Order the entry by focus: week goals I own first, then owned items, then the rest, with
`support:` and `reviews:` last. Within that, keep the shapes above (a `merged:` group stays
together where it sits best).

Before writing, re-check the live state of every PR you mention (it may have merged since you
gathered). Before calling a week goal or owned item slipping or "not started", search its topic
across all time, not just the window: `gh search prs --repo acme/app "<topic>"` (any
author, merged too) and `acli jira workitem search --jql 'text ~ "<topic>"'`. Never carry a
"next"/"not started" claim over from an earlier entry or summary without that check.

Insert the entry at the top of the file and show it. Don't commit the notes repo. Then, in chat
only, one line per week goal or owned item that is slipping: it still has open work of mine
(an open ticket or PR assigned to me) and nothing moved in the window. Not slipping: an item
whose pieces are all merged (it is done; say so once, then drop it from the list), or one its
briefing shows waiting on someone else or on a planned step (say what it waits on, in one line,
only if it changed).

## 5. Talking points

In chat only, after the entry: a bullet list, one short line per entry bullet, as I'd say it at
standup — terse, senior dev, what I did and where it stands, e.g. "Translation follow-up merged,
text-candidate picker in review". Only my own work: no colleague names, no reviews of others'
PRs unless they are the whole update. No ticket keys, PR numbers or tooling.
