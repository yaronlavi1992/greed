"""My on-call week. While it is on, the daemon keeps ~/.claude/on-call/board.html current with a
headless /on-call, started only when the Teams cache moved and the channel's threads changed:
reading the cache is free, a Claude pass is not."""
import hashlib
import json
import re
import shutil
import subprocess
import time
from datetime import date, timedelta
from pathlib import Path

from . import agent, config, db, sh

OPEN_COLS = {"needs": "needs you", "waiting": "waiting"}


def monday() -> str:
    today = date.today()
    return (today - timedelta(days=today.weekday())).isoformat()


def since() -> str | None:
    return db.get("oncall_since")


def turn_on() -> str:
    """A new duty week starts from an empty board, the last one kept beside it. Switching back on
    within the same week keeps the board, and with it what I resolved myself."""
    week = monday()
    board = config.ONCALL_BOARD
    if not board.exists() or board.stat().st_mtime < time.mktime(date.fromisoformat(week).timetuple()):
        if board.exists():
            board.rename(board.with_name(f"board-{date.today().isoformat()}.html"))
        shutil.copy2(config.ONCALL_TEMPLATE, board)
        db.drop("oncall_hash")
    db.drop("oncall_checked")
    db.put("oncall_since", week)
    return f"on-call on: greed refreshes {board} when the channel changes, in work hours"


def turn_off() -> str:
    db.drop("oncall_since")
    return "on-call off"


def days() -> int:
    return (date.today() - date.fromisoformat(since() or monday())).days + 1


def read_board(path: Path = config.ONCALL_BOARD) -> tuple[str, re.Match, dict]:
    text = path.read_text()
    m = re.search(r'id="board-data">(.*?)</script>', text, re.S)
    return text, m, json.loads(m[1])


def cards() -> list[dict]:
    """The board's open cards, newest first ("Fri 10-30" sorts by its month-day)."""
    try:
        items = [i for i in read_board()[2]["items"] if i.get("col") in OPEN_COLS]
    except (OSError, ValueError, TypeError, KeyError):
        return []
    return sorted(items, key=lambda i: i.get("date", "")[-5:], reverse=True)


def needs() -> set[str]:
    return {c["title"] for c in cards() if c["col"] == "needs"}


def resolve_in(text: str, m: re.Match, board: dict, title: str, today: str) -> str:
    hits = [i for i in board["items"] if i.get("title") == title]
    if not hits:
        raise SystemExit(f"no card titled {title!r}")
    for i in hits:
        i.update(col="done", resolvedByMe=True, status=f"Resolved by me {today}. {i.get('status', '')}")
    data = json.dumps(board, indent=2, ensure_ascii=False).replace("</", "<\\/")
    return text[:m.start(1)] + "\n" + data + "\n" + text[m.end(1):]


def resolve(title: str) -> str:
    # The refresh reads the board, runs for minutes, then writes it back: an edit in between would be lost.
    if refreshing():
        raise SystemExit("board is refreshing, resolve again in a minute")
    text, m, board = read_board()
    config.ONCALL_BOARD.write_text(resolve_in(text, m, board, title, time.strftime("%a %m-%d")))
    return f"resolved: {title}"


def refreshing() -> bool:
    return db.one("SELECT 1 FROM runs WHERE kind = 'oncall' AND status IN ('queued', 'running', 'asking')") is not None


def teams_moved() -> float:
    """The newest write under the Teams cache, which moves when the app syncs a new post."""
    newest = 0.0
    try:
        for p in config.TEAMS_IDB.rglob("*"):
            newest = max(newest, p.stat().st_mtime)
    except OSError:
        pass
    return newest


def harvest() -> str:
    out = sh.run(config.TEAMS_READER, config.ONCALL_CHANNEL, "--days", days(), check=False, timeout=120)
    return "\n".join(l for l in out.splitlines() if not l.startswith("#"))


def in_hours() -> bool:
    now = time.localtime()
    return now.tm_wday < 5 and config.ONCALL_HOURS[0] <= now.tm_hour < config.ONCALL_HOURS[1]


def maybe_refresh(log) -> None:
    """Called every minute by the daemon."""
    collect()
    if not since() or not in_hours() or refreshing():
        return
    moved = teams_moved()
    if moved <= db.get("oncall_moved", 0) and time.time() - db.get("oncall_checked", 0) < 3600:
        return
    if time.time() - db.get("oncall_checked", 0) < config.ONCALL_MIN_GAP:
        return
    db.put("oncall_checked", time.time())
    db.put("oncall_moved", moved)
    h = hashlib.sha1(harvest().encode()).hexdigest()[:12]
    if h == db.get("oncall_hash"):
        return
    db.put("oncall_pending_hash", h)
    db.put("oncall_before", sorted(needs()))
    agent.start("on-call", str(config.REPO), "oncall", [agent.step(f"/on-call {days()} --since {since()}")],
                permission="bypassPermissions", persist=False)
    log("on-call refresh started")


def collect() -> None:
    """A finished refresh: its hash recorded, and the one notification left anywhere in my setup when
    someone new is waiting on me while on call."""
    for r in db.q("SELECT * FROM runs WHERE kind = 'oncall' AND status IN ('done', 'failed')"):
        if db.handled(f"oncall-run:{r['id']}"):
            continue
        db.mark(f"oncall-run:{r['id']}")
        if r["status"] == "done":
            db.put("oncall_hash", db.get("oncall_pending_hash"))
        after = needs()
        new = sorted(after - set(db.get("oncall_before", [])))
        if new:
            subprocess.run(["osascript", "-e", "on run argv", "-e",
                            'display notification (item 2 of argv) with title (item 1 of argv) sound name "Ping"',
                            "-e", "end run", f"On-call: {len(new)} need you", ", ".join(new)], capture_output=True)
        db.event("on-call", f"on-call: {len(after)} need you" if r["status"] == "done" else "on-call refresh failed",
                 ", ".join(new))


def investigate(title: str) -> int:
    key = f"on-call: {title[:24]}"
    if db.one(f"SELECT 1 FROM runs WHERE key = ? AND status IN {agent.OPEN}", key):
        print(f"already investigating: {title}")
        return 0
    return agent.start(key, str(config.REPO), "investigate",
                       [agent.step(f"/on-call-investigate {title}")], fresh=True)
