---
name: report
description: The one format for any HTML report I read about a change — a review, a verification, an address round, a walkthrough. Each finding or claim is a row with its screenshot beside it and the draft comment under it, built by `greed report`. Use whenever a skill or I ask for a report, findings page or evidence page.
---

# Reports I read

I read reports to decide, not to study. Every one has the same shape, and none is written as HTML by
hand: write a spec, run `greed report <spec.json>`, report the path. The command embeds the images, so
the page shows the same in the app, a browser, or sent to someone.

## What goes in

- **A verdict line** first: what I should do, in one sentence.
- **One row per finding or claim.** A short id (`R1`), a title that states the point, a tag (`blocking`,
  `default`, `nit`, or `pass` / `fail` / `inconclusive`), `file:line` where there is one, and at most
  two sentences of text.
- **The screenshot in the row**, whenever the point is about something a person can see: a screen, a
  state, a diff view, an error. Take it when you find the thing, cropped to the region that shows it.
  A before and an after are two images in the same row. A GIF where the point is a motion or a
  sequence. A row about pure code has no image; don't decorate.
- **The draft comment in the row**, exactly as it would be posted, when the row leads to one. Written
  by `~/Documents/notes/20-workflows/voice.md`.
- **A section with no rows says what was checked** in its note ("Checked `components/common` and
  `utils/` for an existing date field: nothing"). The command refuses an empty section without one.

Leave out: how you got there, what you ruled out, restatements of the diff, praise.

## Spec

```json
{"title": "PROJ-3147 · PR 2957 review", "subtitle": "round 2 · 25 Nov", "verdict": "Two comments worth posting; not blocking.",
 "links": [{"label": "PR", "url": "https://github.com/…"}],
 "sections": [
  {"heading": "Findings", "rows": [
    {"id": "R1", "title": "Linked record is gone from the page", "tag": "default",
     "where": "TrackerItemPage.tsx:88", "text": "`In APP` was the way into the editor.",
     "images": ["shots/PROJ-3147/item-page.png"], "comment": "I don't see the link to the record any more, was that intended?"}]},
  {"heading": "Reuse", "note": "Checked `TrackerItemFields.tsx` and `components/common`: nothing to reuse."}]}
```

Image paths are relative to the spec file, or absolute. Keep the spec next to the report
(`reviews/<name>.json` → `reviews/<name>.html`), so a later round edits rows instead of starting over.
