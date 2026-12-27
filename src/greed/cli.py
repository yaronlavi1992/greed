"""greed <ticket> [--implement [--auto-approve] | --discuss | --review | --eval | --review-eval]
                                        the ticket's worktree (created when missing) and a Claude run on it;
                                        with no flag, an interactive claude in a new tab there
greed say <ticket> <text>               a prompt of mine into the ticket's session
greed open <ticket>                     the ticket's session in an interactive tab (interrupting a run)
greed stop <ticket>                     stop the ticket's run
greed allow|deny <ticket> [message]     answer the permission prompt the ticket's run waits on
greed answer <ticket> <text>            answer the question the ticket's run waits on
greed rm <ticket>                       delete the worktree, its workspace and branch, unpushed work included
greed up|down [ticket]                  serve or stop a checkout (default: the main checkout)
greed browser <session> [--stop]        start a ticket's Vibium browser on a copy of the agents' login, or stop it
greed browser --import [profile]        give the agents every login in my Chrome (default profile: Default)
greed browser --login | --login-done    or sign them in separately, in a visible browser; then save it
greed browsers [--close]                browsers still open on merged or closed work
greed comments                          comments the current branch adds (vs its merge base with origin/main)
greed claim <record>                    hold a dev record this worktree's tests change; fails while another holds it
greed release [record]                  let go of one, or of all this worktree holds
greed claims                            who holds what
greed evidence <ticket>                 the ticket's newest plan or review page, in its browser
greed undo <ticket>                     the worktree back to before the last unattended run
greed base <ticket> on|off              a worktree's code on its base and back (for /before-after)
greed watch on|off|once [--dry-run]     the PR rules; the daemon keeps running sessions either way
greed oncall on|off|investigate <title>|resolve <title>
greed report <spec.json> [out.html]     one HTML page: each finding with its screenshot and draft comment
greed follow done N3                    take an item off the open list
greed follow draft N3                   open an item where it lives (Teams, a PR, a page) with its draft on the clipboard
greed follow send|dismiss R3 [--text T]  send a drafted relay into its ticket's session (as edited), or drop it
greed follow on|off                     keep the topic briefings live from Teams, PRs, Confluence and meetings (on by default)
greed daemon start|stop|status|run
greed status --json                     what greed's page shows, as JSON
greed web                               the address of greed's page, for Desktop's browser pane
greed log [-n N]                        the event feed
greed stats [--days N] [-v] [--snapshot]
"""
import argparse
import json
import sys
import time

from . import agent, claims, config, daemon, db, oncall, panes, sh, stack, worktree


def usage() -> None:
    sys.stderr.write(__doc__)
    sys.exit(1)


def run_for(key: str) -> dict:
    tree = worktree.one(key)["path"]
    r = agent.latest(tree)
    if not r:
        raise SystemExit(f"greed: no run for {key}")
    return r


def ticket(args: list[str]) -> None:
    p = argparse.ArgumentParser(prog="greed")
    p.add_argument("ticket")
    g = p.add_mutually_exclusive_group()
    for flag in ("implement", "discuss", "review", "eval", "review-eval"):
        g.add_argument(f"--{flag}", action="store_true")
    p.add_argument("--auto-approve", action="store_true")
    a = p.parse_args(args)
    mode = next((m for m in ("implement", "discuss", "review", "eval", "review_eval") if getattr(a, m)), "open").replace("_", "-")
    key = worktree.ticket_key(a.ticket)
    tree, fresh = worktree.create(key, review=mode in ("review", "eval", "review-eval"))
    if mode == "open":
        panes.run_claude(tree, f"{key}-claude", [], panes.workspace_of(tree), focus=False)
    else:
        daemon.ensure()
        agent.start(key, tree, mode, agent.chain(mode, key, a.auto_approve))
        if mode == "implement" and config.JIRA and key.startswith(config.JIRA_PROJECT + "-"):
            sh.run("acli", "jira", "workitem", "transition", "--key", key, "--status", config.JIRA_IN_PROGRESS, "--yes", check=False)
    print(f"{key} ({mode})\n  worktree {tree}" + ("\n  deps     installing in background" if fresh else ""))


def watch(args: list[str]) -> None:
    if not args:
        usage()
    if args[0] == "on":
        db.put("watch_on", True)
        db.put("poll_now", True)
        daemon.ensure()
        print("watch on")
    elif args[0] == "off":
        db.put("watch_on", False)
        print("watch off")
    elif args[0] == "once":
        from .watch import Poll
        Poll(dry="--dry-run" in args).run()
    else:
        usage()


def main() -> None:
    args = sys.argv[1:]
    if not args:
        usage()
        return
    cmd, rest = args[0], args[1:]
    try:
        if cmd in ("-h", "--help", "help"):
            print(__doc__)
        elif cmd == "claim" and len(rest) == 1:
            claims.take(rest[0], claims.mine("."))
            print(f"{rest[0]} held")
        elif cmd == "release":
            print(" ".join(claims.release(claims.mine("."), rest[0] if rest else None)) or "nothing held")
        elif cmd == "claims":
            for n, (k, at) in claims.held().items():
                print(f"{n}  {k}  since {time.strftime('%m-%d %H:%M', time.localtime(at))}")
        elif cmd == "evidence" and rest:
            key = worktree.ticket_key(rest[0])
            page = worktree.newest_html(worktree.one(key)["path"])
            if not page:
                raise SystemExit(f"greed: no plan or review page in {key}'s worktree")
            from . import browser
            browser.open_page(key, page)
            print(page)
        elif cmd == "say" and len(rest) >= 2:
            key = worktree.ticket_key(rest[0])
            daemon.ensure()
            agent.reply(worktree.one(key)["path"], key, " ".join(rest[1:]))
        elif cmd == "open" and rest:
            agent.take_over(run_for(worktree.ticket_key(rest[0]))["id"])
        elif cmd == "stop" and rest:
            agent.stop(run_for(worktree.ticket_key(rest[0]))["id"])
        elif cmd in ("allow", "deny", "answer") and rest:
            r = run_for(worktree.ticket_key(rest[0]))
            ask = agent.pending_ask(r["id"])
            if not ask:
                raise SystemExit("greed: nothing is waiting on an answer")
            agent.decide(ask["id"], cmd != "deny", " ".join(rest[1:]))
        elif cmd in ("rm", "remove", "del", "delete") and rest:
            worktree.remove(worktree.ticket_key(rest[0]))
        elif cmd in ("up", "down"):
            tree = worktree.one(worktree.ticket_key(rest[0]))["path"] if rest else str(config.REPO)
            print(stack.up(tree) if cmd == "up" else (stack.down(tree) or f"stopped {tree}"))
        elif cmd == "comments":
            print("\n".join(worktree.added_comments(".")) or "no added comments")
        elif cmd == "browser" and rest:
            from . import browser
            if rest[0] == "--import" and len(rest) <= 2:
                print(f"imported {browser.import_chrome(rest[1] if len(rest) == 2 else 'Default')} cookies and local storage")
            elif rest == ["--login"]:
                browser.login()
                print("sign in, then run `greed browser --login-done`")
            elif rest == ["--login-done"]:
                browser.login_done()
            elif len(rest) == 2 and rest[1] == "--stop":
                browser.stop(rest[0])
            elif len(rest) == 1 and not rest[0].startswith("-"):
                browser.start(rest[0])
                print(f"vibium --session {rest[0].lower()}")
            else:
                usage()
        elif cmd == "browsers":
            from . import browser
            stale = browser.stale(sh.gh("pr", "list", "--state", "all", "--limit", "300", "--json", "number,state,headRefName"))
            print("\n".join(f"  {name}" for name in stale) or "no stale browsers")
            if "--close" in rest:
                for name in stale:
                    browser.stop(name)
        elif cmd == "undo" and rest:
            print("\n".join(worktree.undo(worktree.ticket_key(rest[0]))))
        elif cmd == "base" and len(rest) == 2 and rest[1] in ("on", "off"):
            print(worktree.base(worktree.ticket_key(rest[0]), rest[1] == "on"))
        elif cmd == "watch":
            watch(rest)
        elif cmd == "status" and rest == ["--json"]:
            from . import web
            print(json.dumps(web.state()))
        elif cmd == "web":
            print(f"http://127.0.0.1:{config.OTEL_PORT}/")
        elif cmd == "report" and rest:
            from . import report
            print(report.main(rest))
        elif cmd == "follow" and len(rest) == 2 and rest[0] == "draft":
            from . import follow
            print(follow.draft(rest[1]))
        elif cmd == "follow" and len(rest) == 2 and rest[0] == "done":
            from . import follow
            print(follow.close(rest[1]))
        elif cmd == "follow" and len(rest) == 2 and rest[0] in ("send", "dismiss"):
            from . import follow
            daemon.ensure()
            print(follow.relay(rest[1], rest[0] == "send"))
        elif cmd == "follow" and len(rest) == 4 and rest[0] == "send" and rest[2] == "--text":
            from . import follow
            daemon.ensure()
            print(follow.relay(rest[1], True, rest[3]))
        elif cmd == "follow" and rest in (["on"], ["off"]):
            db.put("follow_off", rest == ["off"])
            print(f"follow {rest[0]}")
        elif cmd == "oncall" and rest:
            if rest[0] == "on":
                print(oncall.turn_on())
            elif rest[0] == "off":
                print(oncall.turn_off())
            elif rest[0] == "investigate" and len(rest) > 1:
                daemon.ensure()
                oncall.investigate(" ".join(rest[1:]))
            elif rest[0] == "resolve" and len(rest) > 1:
                print(oncall.resolve(" ".join(rest[1:])))
            else:
                usage()
        elif cmd == "daemon" and rest:
            if rest[0] == "run":
                daemon.main()
            elif rest[0] == "start":
                print(f"daemon pid {daemon.ensure()}")
            elif rest[0] == "stop":
                print("daemon stopped" if daemon.stop() else "daemon was not running")
            elif rest[0] == "status":
                p = daemon.pid()
                print(f"daemon {'pid ' + str(p) if p else 'not running'}, watch {'on' if db.get('watch_on') else 'off'}")
            else:
                usage()
        elif cmd == "log":
            n = int(rest[1]) if rest[:1] == ["-n"] and len(rest) > 1 else 30
            for e in reversed(db.q("SELECT * FROM events ORDER BY id DESC LIMIT ?", n)):
                print(f"{time.strftime('%m-%d %H:%M', time.localtime(e['at']))} {e['key']:10} {e['text']}"
                      f"{' — ' + e['detail'] if e['detail'] else ''}")
        elif cmd == "stats":
            from .stats import main as stats
            stats(rest)
        elif cmd.startswith("-"):
            usage()
        else:
            ticket(args)
    except sh.CommandError as e:
        raise SystemExit(f"greed: {e}")
