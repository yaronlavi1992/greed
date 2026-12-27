# greed

A local daemon and web UI that watches your tickets, pull requests, reviews and chat threads, and runs
Claude Code sessions on them so nothing slips. It starts reviews when a teammate's PR settles, addresses
review comments on yours, fixes conflicts and red CI, keeps per-topic briefings current from what people
said, and puts what needs you on one list.

<img src="docs/screenshot.png" width="800" alt="greed's web UI, with sample data">

> **Status:** a personal tool, shared as-is. It is built around one developer's workflow on macOS; expect
> to read the code and adapt the skills. Issues and PRs are welcome, support is not promised.

## What it does

- **Runs Claude sessions.** Every session greed starts runs through the [Claude Agent SDK](https://code.claude.com/docs/en/agent-sdk/overview) inside its daemon.
  A permission prompt or a question pauses the run until you answer it in the UI (or `greed allow|deny|answer`).
- **Watches GitHub.** The notifications endpoint (a free 304 when nothing changed) gates a full poll. Rules
  start a review of a teammate's PR once it stops moving, address review threads on yours, and fix
  conflicts or red CI.
- **One worktree per ticket.** `greed PROJ-123 --implement` creates a branch and worktree, copies local config,
  installs dependencies and can serve each checkout's stack side by side on its own ports.
- **Live topic briefings.** `follow` queues what is new from PR discussions, Claude sessions and, when
  enabled, Teams, Confluence and meeting transcripts, and has the `/follow` skill fold it into briefing
  files and an open list. A cheap Haiku gate decides whether a pass needs the full model.
- **Reports and stats.** `greed report` builds HTML evidence pages; `greed stats` breaks down Claude Code's
  own telemetry by run kind.

## Requirements

- macOS, Python 3.14, [uv](https://docs.astral.sh/uv/)
- [Claude Code](https://code.claude.com/docs) signed in, and the GitHub CLI [`gh`](https://cli.github.com) signed in
- Optional: [herdr](https://github.com/herdrdev/herdr) for terminal panes, the Atlassian CLI
  [`acli`](https://developer.atlassian.com/cloud/acli/) for Jira and Confluence, the Microsoft Teams desktop
  app for Teams sources, [Caddy](https://caddyserver.com) for per-ticket hostnames

Each optional integration switches itself off when its tool or setting is missing.

## Install

    git clone https://github.com/yaronlavi1992/greed && cd greed
    uv sync
    mkdir -p ~/.config/greed && cp config.example.toml ~/.config/greed/config.toml   # then edit it
    uv tool install -e .
    greed                 # opens the UI and starts the daemon
    greed --help          # every command

The daemon copies `claude/skills/` into `~/.claude/skills`. Optionally add the Claude Code plugin with
`claude plugin marketplace add /path/to/greed` and `claude plugin install greed@greed`.

## With Claude Desktop

greed is built to sit beside [Claude Desktop](https://claude.ai/download) (`client = "desktop"`, the default):

- Unattended runs happen in greed's daemon; "Open" hands a ticket's session to Desktop's Code tab, and a
  worktree with a live Desktop session gets later prompts there instead of a second run.
- `greed web` prints the page's address to open in Desktop's browser pane, so the board sits next to chat.
- The plugin in `mod/greed` adds `/greed` to every Desktop and CLI session.
- Skills are copied into `~/.claude/skills` rather than symlinked, because Desktop skips symlinked skills.

With `client = "herdr"`, sessions open in herdr terminal panes instead.

## Skills

The skills in `claude/skills/` are the prompts the daemon runs: `review-pr`, `address-review`,
`babysit-pr`, `verify`, `before-after`, `report`, `follow`, `daily`, `weekly`, `one-on-one` and
`on-call-investigate`, `pr-gif`, plus `teams-channel`, the cache reader the Teams sources use. They encode one team's conventions (ticket keys, a notes repo layout, review voice),
so read and adapt them before turning the watch on. The rules also call three commands greed expects your
repo to provide: `/implement`, `/review-eval` and `/on-call`.

## Works well with

- **Claude Desktop**, as above: greed runs the unattended work, Desktop is where you talk to it.
- **[T3 Code](https://t3.codes)** ([pingdotgg/t3code](https://github.com/pingdotgg/t3code)), an open-source
  app for driving Claude Code, Codex and other agents from any computer or phone. A pleasant front end for
  the same worktrees greed creates.
- **[unslop](https://github.com/theclaymethod/unslop)**, a skill that strips AI writing patterns. The rules
  in `examples/CLAUDE.md` run it over PR bodies, docs and reports before they are posted.
- **[herdr](https://github.com/herdrdev/herdr)**, for terminal panes per worktree (`client = "herdr"`).
- **[Vibium](https://github.com/VibiumDev/vibium)** (`npm install -g vibium`), which drives the agents' browsers for the `verify`,
  `before-after` and `pr-gif` skills. `greed browser --import` gives the agents every login in your
  Chrome; `greed browser --login`, then `--login-done`, signs them in separately instead. Each ticket gets its own
  browser on a copy of that profile.

## Caveats

- **Teams** is read from the desktop app's private local cache (IndexedDB), not a supported API. It can
  break with any Teams update, and you should check it is allowed by your organization before enabling it.
- **Imported logins** (`greed browser --import`) let unattended runs reach every site you are signed in to, mail and
  banking included. They are saved unprotected in greed's state folder. Google
  refuses imported logins; use `--login` for it.
- **Unattended runs** act on your behalf with your GitHub and Claude credentials. They are told never to
  post, push to others' branches or merge without asking, but review what the watch rules do before
  leaving them on.
- **Permissions:** greed's runs use `bypassPermissions` by default. Your deny rules and the repo's `ask`
  rules still stop them, and each run works in its own worktree.

## Layout

    src/greed/          the daemon, watch rules, CLI and UI
    claude/skills/      skills, copied into ~/.claude/skills by the daemon
    claude/agents/      agent definitions, symlink into ~/.claude/agents
    mod/greed/          Claude Code plugin linking to greed's page
    vscode/greed-close  closes a worktree's VS Code window on greed rm (package with `vsce package`)
    examples/           optional pieces not installed by default, and example CLAUDE.md rules

## Develop

    uv run pytest
    uv run ruff check src

## License

MIT
