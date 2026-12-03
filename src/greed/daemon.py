"""The one long-running process: it runs every queued Claude session, keeps PR status and the on-call
board fresh, receives Claude Code's metrics, and, while the watch is on, applies its rules. The UI
starts it when it is not running; turning the watch off stops the rules, not the runner."""
import asyncio
import os
import signal
import subprocess
import sys
import time

from . import agent, claims, config, db, follow, github, goals, meetings, oncall, otel, panes, sh, skills, stats, worktree
from .watch import Poll


def log(msg: str) -> None:
    with open(config.DAEMON_LOG, "a") as f:
        f.write(f"{time.strftime('%m-%d %H:%M:%S')} {msg}\n")


def pid() -> int | None:
    try:
        p = int(config.DAEMON_PID.read_text())
        cmd = subprocess.run(["ps", "-o", "command=", "-p", str(p)], capture_output=True, text=True).stdout
        return p if "greed" in cmd and "daemon" in cmd else None
    except (OSError, ValueError):
        return None


def ensure() -> int:
    p = pid()
    if p:
        return p
    config.STATE.mkdir(parents=True, exist_ok=True)
    with open(config.DAEMON_LOG, "a") as f:
        proc = subprocess.Popen([sys.executable, "-m", "greed", "daemon", "run"], stdin=subprocess.DEVNULL,
                                stdout=f, stderr=subprocess.STDOUT, start_new_session=True)
    config.DAEMON_PID.write_text(str(proc.pid))
    return proc.pid


def stop() -> bool:
    p = pid()
    if not p:
        return False
    os.kill(p, signal.SIGTERM)
    config.DAEMON_PID.unlink(missing_ok=True)
    return True


def track_panes() -> None:
    """herdr's view of every Claude pane, kept so a session cut off mid-turn by a reboot or a herdr
    restart can be resumed. Skipped when herdr is not answering:
    an empty list then would look like every pane gone."""
    try:
        live = sh.herdr("agent", "list")["result"]["agents"]
    except (sh.CommandError, ValueError, KeyError, FileNotFoundError):
        return
    now, seen = time.time(), set()
    for a in live:
        if a.get("agent") != "claude":
            continue
        seen.add(a["pane_id"])
        row = db.one("SELECT status FROM panes WHERE pane = ?", a["pane_id"])
        status = a.get("agent_status") or "unknown"
        if row is None or row["status"] != status:
            db.run("INSERT OR REPLACE INTO panes VALUES (?, ?, ?, ?, ?)", a["pane_id"], panes.session_of(a), a.get("cwd"), status, now)
    trees = {w["path"]: w["branch"] for w in panes.linked()}
    revived = 0
    for p in db.q("SELECT * FROM panes"):
        if p["pane"] in seen:
            continue
        db.run("DELETE FROM panes WHERE pane = ?", p["pane"])
        tree = next((t for t in trees if panes.in_tree(p["cwd"], t)), None)
        if p["status"] in ("working", "blocked") and tree and p["session"] and revived < 3 and \
                not db.handled(f"revive:{p['session']}") and not agent.busy(tree):
            db.mark(f"revive:{p['session']}")
            key = worktree.key_of_branch(trees[tree])
            agent.start(key, tree, "revive", [agent.step(agent.CONTINUE)], session=p["session"])
            db.event(key, "resumed after its pane was lost")
            revived += 1


class Daemon:
    def __init__(self):
        self.runner = agent.Runner(log)
        self.polling = False
        self.last = {"full": 0.0, "notif": 0.0, "minute": 0.0, "prs": 0.0, "follow": 0.0}

    async def run(self) -> None:
        config.DAEMON_PID.write_text(str(os.getpid()))
        otel.serve(log)
        self.runner.revive()
        log("daemon up")
        stop = asyncio.Event()
        loop = asyncio.get_running_loop()
        for sig in (signal.SIGTERM, signal.SIGINT):
            loop.add_signal_handler(sig, stop.set)
        while not stop.is_set():
            await self.runner.tick()
            now = time.time()
            # A changed Teams cache is noticed for free, so the follower looks more often than once a minute.
            if now - self.last["follow"] >= 20:
                self.last["follow"] = now
                asyncio.create_task(self.background(asyncio.to_thread(follow.tick, log)))
            if now - self.last["minute"] >= 60:
                self.last["minute"] = now
                asyncio.create_task(self.background(asyncio.to_thread(self.minutely)))
            if not self.polling and self.poll_due(now):
                self.polling = True
                asyncio.create_task(self.background(asyncio.to_thread(self.poll)))
            try:
                await asyncio.wait_for(stop.wait(), 1)
            except TimeoutError:
                pass
        log("daemon down")

    async def background(self, coro) -> None:
        try:
            await coro
        except Exception as e:
            log(f"background step failed: {e!r}")

    def minutely(self) -> None:
        if config.HERDR:
            track_panes()
        if config.ONCALL:
            oncall.maybe_refresh(log)
        stats.weekly_repeats(log)
        for change in skills.sync():
            log(f"skills: {change}")
        for row in worktree.rows():
            if worktree.unprompt_push(row["tree"]):
                log(f"dropped the push prompt in {row['key']}")
        for name in claims.sweep():
            log(f"released stale claim {name}")
        if config.JIRA and config.GOALS_JQL and goals.due() and not db.get("goals_fetching"):
            goals.fetch()
        if follow.on():
            if config.TEAMS:
                meetings.tick(log)
            for change in follow.link_worktrees():
                log(f"follow: {change}")

    def poll_due(self, now: float) -> bool:
        if db.get("poll_now"):
            return True
        if not db.get("watch_on"):
            # The UI's PR status column still needs refreshing while the rules are off.
            return now - self.last["prs"] >= 150
        if now - self.last["full"] >= config.FULL_POLL_EVERY:
            return True
        pending = db.one("SELECT 1 FROM prs WHERE word = 'ci run'") is not None
        if pending and now - self.last["full"] >= config.WATCH_INTERVAL:
            return True
        if now - self.last["notif"] >= config.NOTIFICATIONS_EVERY:
            self.last["notif"] = now
            return github.main_moved() | github.changed_since_last_look()
        return False

    def poll(self) -> None:
        try:
            db.drop("poll_now")
            now = time.time()
            if db.get("watch_on"):
                self.last["full"] = self.last["prs"] = now
                Poll(log=log).run()
            else:
                self.last["prs"] = now
                github.fetch()
            db.put("polled_at", time.time())
        except Exception as e:
            log(f"poll failed: {e!r}")
            db.event("", "poll failed", str(e)[-200:])
        finally:
            self.polling = False


def main() -> None:
    asyncio.run(Daemon().run())
