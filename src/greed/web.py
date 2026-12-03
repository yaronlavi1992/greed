"""greed's page: what the pane showed, as one HTML page the daemon serves on its metrics port, so it can
sit in Claude Desktop's browser pane beside a session. GET / is the page, GET /state.json what it shows,
GET /events the same state pushed as server-sent events whenever it changes, POST /action the few things its buttons do. A page from any other site could post to localhost, so an
action needs the token served inside the page (which another origin can't read) and a localhost Host."""
import json
import re
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import config, daemon, db, follow, meetings, oncall, panes, worktree

PAGE = Path(__file__).with_name("web.html")
AVATAR = Path(__file__).with_name("avatar.png")
TOKEN = secrets.token_urlsafe(24)
HOSTS = {f"127.0.0.1:{config.OTEL_PORT}", f"localhost:{config.OTEL_PORT}"}
KEY = re.compile(r"^([A-Z]+-)?\d+$")
ITEM = re.compile(r"^N\d+$")
RELAY = re.compile(r"^R\d+$")
SESSION = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def last_answer(tree: str, cli_session: str) -> str:
    """The final message of the session's last finished turn, read from the end of its transcript."""
    path = follow.project_dir(tree) / f"{cli_session}.jsonl"
    try:
        with open(path, "rb") as f:
            f.seek(max(0, path.stat().st_size - 400_000))
            lines = f.read().decode(errors="replace").splitlines()[1:]
    except OSError:
        return ""
    done = follow.turns(lines, limit=None)
    return done[-1]["said"] if done else ""


# What each GitHub status word means for the row, on my own PR.
MINE = {"approved": "ready", "waiting": "review", "ci run": "review", "unassigned": "review", "draft": "idle"}
ORDER = ["needs", "stuck", "working", "waiting", "review", "ready", "idle"]
LABEL = {"needs": "Needs me", "stuck": "Stuck", "working": "Working", "waiting": "Waiting on others", "review": "In review",
         "ready": "Ready to merge", "idle": "Idle"}


def working(tree: str, run: dict | None) -> bool:
    """A greed run on it now, or a Desktop turn under way: its transcript moved in the last minute and
    hasn't ended a turn."""
    if run and run["status"] in ("queued", "running"):
        return True
    newest = max(follow.project_dir(tree).glob("*.jsonl"), key=lambda p: p.stat().st_mtime, default=None)
    if not newest or time.time() - newest.stat().st_mtime > 60:
        return False
    with open(newest, "rb") as f:
        f.seek(max(0, newest.stat().st_size - 20_000))
        tail = f.read().decode(errors="replace").splitlines()[1:]
    for line in reversed(tail):
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("type") == "assistant":
            return (e.get("message") or {}).get("stop_reason") != "end_turn"
    return True


def row_state(*, reviewing: bool, word: str | None, who: str | None, run: dict | None, busy: bool, unread: bool,
              take: dict | None) -> str:
    """One chip per piece of work, the first that applies: what waits on me, what's blocked, what's
    moving, then where its PR stands."""
    if run and run["status"] == "asking":
        return "needs"
    if busy:
        return "working"
    # A drafted relay is the follower's nudge for the session, not a sign the work waits on me.
    if (take and take["state"] == "needs-me") or (unread and not take):
        return "needs"
    if (take and take["state"] == "stuck") or (run and run["status"] == "failed"):
        return "stuck"
    if take and take["state"] == "waiting":
        return "waiting"
    # On someone else's PR, anything but my review being due means the author has the next move.
    if reviewing:
        return "needs" if word == "review" and who == "me" else "waiting"
    # Nothing is running here (busy was checked above), so a red build or a conflict is stuck whoever
    # GitHub says should act; review feedback the watch hasn't picked up yet waits like a review.
    if word in ("conflict", "failing"):
        return "stuck"
    if word in ("feedback", "changes"):
        return "needs" if who == "me" else "review"
    return MINE.get(word or "", "idle") if word else "idle"


def work() -> list[dict]:
    """Every ticket worktree as one row: greed's state for it, its take, open questions, the drafted
    reply, its PR and its session."""
    prs = {r["branch"]: dict(r) for r in db.q("SELECT * FROM prs")}
    takes, relays = follow.tldrs(), follow.relays()
    sessions = {}
    for s in panes.desktop_sessions():
        if s.get("cwd") and (s.get("lastActivityAt") or 0) >= (sessions.get(s["cwd"], {}).get("lastActivityAt") or 0):
            sessions[s["cwd"]] = s
    out = []
    for r in worktree.rows():
        if r["key"] == "main":
            continue
        tree, pr, s = r["tree"], prs.get(r["branch"]), sessions.get(r["tree"])
        run = db.one("SELECT * FROM runs WHERE tree = ? AND kind != 'compact' ORDER BY id DESC LIMIT 1", tree)
        run = dict(run) if run else None
        reviewing = bool(db.one("SELECT 1 FROM runs WHERE tree = ? AND kind IN ('review', 'review-eval')", tree)) \
            or (pr or {}).get("word") == "review" or (s or {}).get("title", "").startswith("R ")
        turn_at = (s or {}).get("lastTurnEdgeAt", 0) / 1000
        take = takes.get(r["key"])
        # A take older than the session's last turn is about a turn already superseded.
        if take and turn_at and take["at"] < time.strftime("%Y-%m-%d %H:%M", time.localtime(turn_at - 60)):
            take = None
        unread = bool(s) and (s.get("lastTurnEdgeAt") or 0) > (s.get("lastFocusedAt") or 0)
        mine = [x for x in relays if x["key"] == r["key"]]
        state = row_state(reviewing=reviewing, word=(pr or {}).get("word"), who=(pr or {}).get("who"), run=run,
                          busy=working(tree, run), unread=unread, take=take)
        out.append({"key": r["key"], "title": r["title"].replace("-", " "), "reviewing": reviewing, "state": state,
                    "label": LABEL[state], "tldr": (take or {}).get("tldr"), "questions": (take or {}).get("questions", []),
                    "relays": mine, "pr": {"number": pr["number"], "url": pr["url"], "word": pr["word"]} if pr else None,
                    "session": (s or {}).get("cliSessionId"), "at": turn_at or None,
                    "said": last_answer(tree, s["cliSessionId"]) if s and state in ("needs", "stuck") else "",
                    "why": run["why"] if run and run["status"] == "asking" else ""})
    return sorted(out, key=lambda w: (ORDER.index(w["state"]), -(w["at"] or 0)))


def state() -> dict:
    have = {r["key"] for r in worktree.rows()}
    return {
        "daemon": daemon.pid(), "watch": bool(db.get("watch_on")), "follow": follow.on(), "oncall": bool(oncall.since()),
        "needs": [{k: i[k] for k in ("n", "line", "draft", "checked", "unsure")} for i in follow.open_items()],
        "work": work(),
        "follow_health": follow.health(), "topics": follow.topic_rows(), "meeting": meetings.status(),
        "tickets": [{"key": t["key"], "summary": t["summary"] or ""} for t in worktree.selected() if t["key"] not in have],
        "events": [{"at": e["at"], "key": e["key"] or "", "text": e["text"]} for e in db.q("SELECT * FROM events ORDER BY id DESC LIMIT 15")],
    }


STREAM_EVERY = 3
KEEPALIVE = 25
_snapshot = {"at": 0.0, "body": b""}
_snapshot_lock = threading.Lock()


def snapshot() -> bytes:
    """The state at most STREAM_EVERY seconds old, shared by every open stream, so two panes cost one build."""
    with _snapshot_lock:
        if time.time() - _snapshot["at"] >= STREAM_EVERY:
            _snapshot.update(at=time.time(), body=json.dumps(state()).encode())
        return _snapshot["body"]


def stream(handler) -> None:
    """Holds the connection and sends the state each time it changes; a comment line now and then keeps
    idle connections from being dropped. json.dumps never emits a newline, so one event is one data line."""
    handler.send_response(200)
    handler.send_header("Content-Type", "text/event-stream")
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    sent, quiet_since = None, time.time()
    try:
        while True:
            body = snapshot()
            if body != sent:
                handler.wfile.write(b"data: " + body + b"\n\n")
                sent, quiet_since = body, time.time()
            elif time.time() - quiet_since > KEEPALIVE:
                handler.wfile.write(b": ping\n\n")
                quiet_since = time.time()
            handler.wfile.flush()
            time.sleep(STREAM_EVERY)
    except (BrokenPipeError, ConnectionResetError):
        return


def argv_for(action: dict) -> list[str]:
    """The greed command an action runs; anything else is refused."""
    kind, arg = action.get("kind"), str(action.get("arg") or "")
    if kind == "switch" and arg in ("watch", "follow", "oncall"):
        return [arg, "on" if action.get("on") else "off"]
    if kind in ("draft", "done") and ITEM.match(arg):
        return ["follow", kind, arg]
    if kind in ("send", "dismiss") and RELAY.match(arg):
        text = str(action.get("text") or "").strip()
        if kind == "send" and text:
            if len(text) > 4000:
                raise ValueError("message too long")
            return ["follow", "send", arg, "--text", text]
        return ["follow", kind, arg]
    if kind == "implement" and KEY.match(arg):
        return [arg, "--implement", "--auto-approve"]
    raise ValueError(f"no such action: {kind} {arg}")


def openable(path: str) -> Path:
    """Only my notes open from the page: a briefing, a prep card or a meeting's notes."""
    p = Path(path).resolve()
    if not p.is_file() or config.NOTES.resolve() not in p.parents:
        raise ValueError(f"not a file in my notes: {path}")
    return p


def act(action: dict) -> str:
    if action.get("kind") == "session":
        sid = str(action.get("arg") or "")
        if not SESSION.match(sid):
            raise ValueError(f"not a session id: {sid}")
        subprocess.run(["open", f"claude://resume?session={sid}"], check=True)
        return "opened in Desktop"
    if action.get("kind") == "open":
        subprocess.run(["open", str(openable(str(action.get("arg") or "")))], check=True)
        return "opened"
    r = subprocess.run([sys.executable, "-m", "greed", *argv_for(action)], capture_output=True, text=True, timeout=120, check=False)
    out = (r.stdout + r.stderr).strip()
    if r.returncode:
        raise RuntimeError(out[-300:] or f"greed exited {r.returncode}")
    return out[-300:]


def get(handler) -> bool:
    if handler.path in ("/", "/index.html"):
        body = PAGE.read_text().replace("__TOKEN__", TOKEN).encode()
        reply(handler, 200, body, "text/html; charset=utf-8")
    elif handler.path == "/avatar.png":
        reply(handler, 200, AVATAR.read_bytes(), "image/png")
    elif handler.path == "/state.json":
        reply(handler, 200, json.dumps(state()).encode(), "application/json")
    elif handler.path == "/events":
        stream(handler)
    else:
        return False
    return True


def post(handler, body: bytes) -> bool:
    if handler.path != "/action":
        return False
    if handler.headers.get("Host") not in HOSTS or handler.headers.get("X-Greed-Token") != TOKEN:
        reply(handler, 403, b'{"error": "forbidden"}', "application/json")
        return True
    try:
        out = act(json.loads(body or b"{}"))
        reply(handler, 200, json.dumps({"ok": True, "out": out}).encode(), "application/json")
    except (ValueError, RuntimeError, subprocess.SubprocessError) as e:
        reply(handler, 400, json.dumps({"ok": False, "error": str(e)}).encode(), "application/json")
    return True


def reply(handler, code: int, body: bytes, kind: str) -> None:
    handler.send_response(code)
    handler.send_header("Content-Type", kind)
    handler.send_header("Cache-Control", "no-store")
    handler.end_headers()
    handler.wfile.write(body)


if __name__ == "__main__":
    assert argv_for({"kind": "switch", "arg": "follow", "on": False}) == ["follow", "off"]
    assert argv_for({"kind": "draft", "arg": "N12"}) == ["follow", "draft", "N12"]
    assert argv_for({"kind": "send", "arg": "R3"}) == ["follow", "send", "R3"]
    assert argv_for({"kind": "send", "arg": "R3", "text": " go "}) == ["follow", "send", "R3", "--text", "go"]
    assert argv_for({"kind": "implement", "arg": "PROJ-3140"}) == ["PROJ-3140", "--implement", "--auto-approve"]
    for bad in ({"kind": "draft", "arg": "N1; rm -rf ~"}, {"kind": "implement", "arg": "--help"}, {"kind": "rm", "arg": "PROJ-1"}):
        try:
            argv_for(bad)
            raise AssertionError(bad)
        except ValueError:
            pass
    try:
        openable("/etc/hosts")
        raise AssertionError("opened outside notes")
    except ValueError:
        pass
    print("ok")
