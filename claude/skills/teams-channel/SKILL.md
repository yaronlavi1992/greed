---
name: teams-channel
description: Read a Microsoft Teams channel's threads from the desktop app's local cache — no browser, no Graph API, no tokens
model: opus
effort: low
---

# Reading a Teams channel

`scripts/teams_channel.py` reads channel threads straight out of the Teams desktop app's
IndexedDB cache. No browser automation, no CDP, no Graph API, no tokens or app
registration — the desktop app already synced the messages to disk.

```bash
~/.claude/skills/teams-channel/scripts/teams_channel.py "Support/General" --days 3
~/.claude/skills/teams-channel/scripts/teams_channel.py "Company/General" --days 7 --json
~/.claude/skills/teams-channel/scripts/teams_channel.py --selftest
```

The channel argument is `Team/Channel`; a bare `Team` means its General channel. `uv` runs
it with its one dependency declared inline, so there is nothing to install. Expect ~20s —
it scans every cached reply chain.

Output is one block per thread: root post, then each reply with author and timestamp.
Link text carries its href, so a post whose only distinguishing detail is the record
URL stays distinguishable.

## What it reads

`~/Library/Containers/com.microsoft.teams2/.../MSTeams/EBWebView/WV2Profile_tfw/IndexedDB/`,
via [ccl_chromium_reader](https://github.com/cclgroupltd/ccl_chromium_reader). Channel
names resolve through the `conversation-manager` database; threads come from
`replychain-manager`.

The script copies the cache to a temp dir before reading, so a live Teams process is never
touched and never locked.

## Limits worth knowing

- **Only what the desktop app synced.** A channel must have been opened in Teams at least
  once. The header prints the newest delivery time across the whole cache (the app's last
  sync, not the channel's last post) — check it before trusting a triage pass, because a
  Teams app that has not run recently yields stale data. `--json` carries it as `synced`.
- **Full thread bodies, unlike the UI.** Every reply is present, not just the few the
  collapsed "Open N replies" row shows. This is the main reason to prefer it over scraping.
- **Undocumented format.** A Teams update can move the paths or rename the stores. The
  failure mode is a clear `SystemExit`, not silent wrong output.
- **Unreadable records are reported, never hidden.** The cache sometimes points at a blob
  it has since dropped; those records are skipped with a count on stderr.
- **Read-only.** There is no send path here, deliberately.
