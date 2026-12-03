---
description: Prepare the entry for my next 1-1 — weekly check-in, what happened since the last one, and what is still open from it
argument-hint: "[date of the 1-1] [extra notes]"
effort: medium
---

You are executing `/one-on-one`. Arguments: `$ARGUMENTS`

The file is `~/Documents/notes/10-meetings/1:1.md`, newest entry first, entries separated by
`---`, each headed `## DD-MM-YYYY`. Read the newest two entries first: they set the format, and
the previous one holds what is still open.

## 1. Date and window

The 1-1's date from the arguments, else today. The window runs from the previous entry's date to
then. An entry for that date already exists → update it; never touch older entries.

## 2. Gather (read-only)

- The daily entries in the window from `~/Documents/notes/10-meetings/daily.md`, and the weekly
  entries from `weekly.md`. They are the main source.
- The previous entry's `### Open from last time` and `### My notes`: what was raised or promised
  there and not visibly settled since.
- Briefings in `~/Documents/notes/20-workflows/briefings/` (tracker, search): "Where things
  stand", decisions and next actions from Teams that the dailies only summarize.
  Briefing lines end `(<source>, checked MM-DD)` or `(inferred)`: never state an `(inferred)` line as
  fact, and check a line against its source again before the entry relies on it.
- `$ARGUMENTS`, verbatim intent, wins over everything above.

## 3. Write

```
## DD-MM-YYYY

- **Favorite:** …
- **Least favorite:** …
- **Looking forward:** …
- **Not looking forward:** …

### Since last 1-1 (DD-MM)
- …

### Open from last time
- …

### My notes:
```

- The four check-in lines are my call: draft each from the window (`—` when nothing fits) and
  say they are drafts.
- `Since last 1-1`: four to seven bullets, outcomes only, grouped by theme like the dailies, in
  plain words.
- `Open from last time`: only items still unresolved; leave the section out when there are none.
  Nothing is added that I didn't raise myself — no suggested discussion topics.
- `My notes:` stays empty for me to fill in during the meeting.

Insert the entry at the top (after the file's header block) and show it. Don't commit the notes
repo.
