---
description: Write this week's entry in my weekly notes — the main themes, built from my dailies and the team's calendar-week ticket
argument-hint: "[extra notes]"
effort: medium
---

You are executing `/weekly`. Arguments: `$ARGUMENTS`

The file is `~/Documents/notes/10-meetings/weekly.md`, newest entry first, each one headed
`## Calendar week <n> [<DD.MM.YY>] · <ticket key>`. Read the newest three entries first for the
format and voice.

## 1. Ticket

The team's newest calendar-week ticket:
`acli jira workitem search --jql 'project = PROJ AND summary ~ "Calendar week" ORDER BY created DESC' --fields key,summary,status --limit 1 --json`.
Its summary (`Calendar week 44 [23.10.26]`) gives the heading's week and date, its key the
`· PROJ-…` suffix. If weekly.md already has an entry for that key, update that entry. If the newest
ticket is older than the newest entry, say that this week's ticket isn't created yet and stop —
never create or edit the ticket.

## 2. Gather (read-only)

- The daily entries since the previous weekly entry's date, from
  `~/Documents/notes/10-meetings/daily.md`. They are the main source.
- My Jira tickets in progress or selected for development:
  `acli jira workitem search --jql 'assignee = currentUser() AND statusCategory != Done' --fields key,summary,status --json`.
- Briefings in `~/Documents/notes/20-workflows/briefings/` (tracker, search): "Where things
  stand", decisions and next actions from Teams that the dailies only summarize.
  Briefing lines end `(<source>, checked MM-DD)` or `(inferred)`: never state an `(inferred)` line as
  fact, and check a line against its source again before the entry relies on it.
- `$ARGUMENTS`, verbatim intent, wins over everything above.

## 3. Write

Three to six top-level bullets: the themes I spend the week on, not individual PRs. A theme with
a notable part gets one or two sub-bullets. Recurring duties (forum posts) stay as their own short
bullet when they took real time. Title case for each bullet, as in the recent entries; no PR
numbers or links, except a link already given in `$ARGUMENTS`.

Insert the entry at the top of the file and show it. Don't commit the notes repo.

## 4. Talking points

The meeting asks what I'll work on next week. In chat only, after the entry: a bullet list, one short line per top-level bullet, plus one per
next-week topic that isn't a bullet yet (my `Selected for Development` tickets, "next" items in the
dailies). Terse, senior dev, as I'd say it in the weekly meeting — where it stands, then next
week's step, e.g. "Bulk editing: PRs in review, next week merge and start translation". Only my
own work: no colleague names. No ticket keys, PR numbers or tooling.

## 5. Workflow numbers

Not for the meeting, and never in the notes. If `~/.claude/usage-data/report.html` is older than
six days, stop here and ask me to run `/insights` first: only it refreshes the friction data, and
a slash command can't start it. Otherwise run `greed stats --snapshot` and read the last two rows of
`~/.local/state/greed/stats.jsonl`. In chat, at most five lines: what moved since the previous row in
rework, friction and gate overrides, and the one command whose friction is worst. With a single
row, show its numbers and say there is nothing to compare yet. Report numbers only — no proposed
fixes unless I ask.
