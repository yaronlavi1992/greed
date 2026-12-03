"""The Teams side of the follower: new messages out of the desktop app's cache, which costs no tokens,
a slower sweep through the Microsoft 365 connector for what the cache never synced, and a draft put in
front of me in the app, unsent."""
import json
import re
import subprocess
from datetime import UTC, datetime

from . import agent, config, db, oncall, sh, skills

EXTRACT = skills.SRC / "follow/scripts/new_messages.py"
DRAFT = skills.SRC / "follow/scripts/teams_draft.py"
# A full cache parse costs ~20s of CPU. The cache's modification time is free to check, so a read
# follows a change within the gap; the long interval is the fallback when nothing seemed to move.
READ_EVERY = 300
MIN_READ_GAP = 45
FIRST_LOOK_BACK = 2 * 86400
CARD = re.compile(r"^Card - access it on https://go\.skype\.com")
# The desktop app only writes to disk the chats it has synced, so on some days most messages never reach
# the cache. The connector sees them all; one cheap search every half hour fills the gap.
SWEEP_EVERY = 1800
SWEEP_OVERLAP = 600
SWEEP_LOOK_BACK = 4 * 3600
SWEEP_MODEL = "haiku"
SWEEP_SCHEMA = {"type": "object", "required": ["messages"], "properties": {"messages": {"type": "array", "items": {
    "type": "object", "required": ["chatId", "id", "from", "text"], "properties": {
        "chatId": {"type": "string"}, "id": {"type": "string"}, "uri": {"type": "string"},
        "from": {"type": "string", "description": "sender display name"},
        "text": {"type": "string", "description": "the summary as given"}}}}}}
SWEEP_PROMPT = ("Use the Microsoft 365 chat_message_search tool with query \"*\" and afterDateTime {since}, limit 25, "
                "starting at offset 0 and passing each nextOffset until there is none (at most 10 pages). Return every "
                "message as given: chatId, id, uri, the sender's display name and the summary text. Change nothing in "
                "Teams and send nothing. If the tool is missing, return no messages.")


def noise(m: dict) -> bool:
    """A bot card or a meeting's scheduling record, which carry nothing to act on."""
    return bool(CARD.match(m["text"])) or m["author"] == "Workflows" or (m["kind"] == "meeting" and not m["author"])


def new(now: float) -> list[dict] | None:
    """Messages cached since the last read, or None when the cache hasn't moved and a read isn't due."""
    moved, last = oncall.teams_moved(), db.get("teams_read_at") or 0
    if not ((moved > db.get("teams_moved", 0) and now - last >= MIN_READ_GAP) or now - last >= READ_EVERY):
        return None
    db.put("teams_read_at", now)
    db.put("teams_moved", moved)
    since = db.get("teams_since") or (now - FIRST_LOOK_BACK) * 1000
    try:
        out = subprocess.run([str(EXTRACT), "--since", str(since)], capture_output=True, text=True, timeout=240, check=True).stdout
    except (subprocess.SubprocessError, OSError) as e:
        raise RuntimeError(f"Teams cache unreadable: {str(getattr(e, 'stderr', '') or e).strip()[-300:]}") from e
    got = json.loads(out)
    if got:
        db.put("teams_since", max(m["at"] for m in got))
    return [{**m, "source": "teams"} for m in got if fresh(m["conversation"], m["at"])]


def fresh(conversation: str, at: float) -> bool:
    """True the first time a message is seen, by the cache or the sweep, whichever gets there first."""
    key = f"teams-msg:{conversation}:{int(at)}"
    if db.handled(key):
        return False
    db.mark(key)
    return True


def kind_of(chat: str) -> str:
    if chat.endswith("@unq.gbl.spaces"):
        return "dm"
    if "meeting_" in chat:
        return "meeting"
    return "channel" if chat.endswith("@thread.tacv2") else "chat"


def sweep(now: float) -> list[dict] | None:
    """Messages the connector has that the cache didn't deliver. Its answer is collected on a later tick."""
    found, looked = [], False
    for r in db.q("SELECT * FROM runs WHERE kind = 'teams-sweep' AND status IN ('done', 'failed', 'cancelled')"):
        if db.handled(f"teams-sweep-run:{r['id']}"):
            continue
        db.mark(f"teams-sweep-run:{r['id']}")
        if r["status"] != "done" or not r["structured"]:
            raise RuntimeError(f"Teams sweep {r['status']}: {(r['error'] or 'no answer')[-160:]}")
        looked = True
        db.put("teams_sweep_since", db.get("teams_sweep_asked"))
        for m in json.loads(r["structured"])["messages"]:
            if not m["id"].isdigit() or not fresh(m["chatId"], int(m["id"])):
                continue
            text = m["text"]
            found.append({"source": "teams", "conversation": m["chatId"], "kind": kind_of(m["chatId"]), "title": "",
                          "thread": None, "at": float(m["id"]), "author": m["from"], "mine": m["from"] == config.MY_NAME,
                          "mentions_me": config.MY_NAME in text, "text": text, "uri": m.get("uri", "")})
    if oncall.in_hours() and now - (db.get("teams_sweep_asked") or 0) >= SWEEP_EVERY and not db.one(
            "SELECT 1 FROM runs WHERE kind = 'teams-sweep' AND status IN ('queued', 'running', 'asking')"):
        since = max(db.get("teams_sweep_since") or 0, now - SWEEP_LOOK_BACK) - SWEEP_OVERLAP
        db.put("teams_sweep_asked", now)
        iso = datetime.fromtimestamp(since, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        agent.start("teams-sweep", str(config.NOTES), "teams-sweep", [agent.step(SWEEP_PROMPT.format(since=iso), model=SWEEP_MODEL)],
                    persist=False, structured=SWEEP_SCHEMA)
    return found if looked else None


def app_running() -> bool:
    return subprocess.run(["pgrep", "-qf", "MSTeams"], capture_output=True, check=False).returncode == 0


def put_draft(conversation: str, thread: str | None, text: str) -> str:
    """Teams opened at the conversation, with the text on the clipboard when there is one; nothing is sent."""
    return sh.run(DRAFT, conversation, "--text", text, *(["--thread", thread] if thread else [])).strip()


if __name__ == "__main__":
    base = {"kind": "dm", "author": "Sam Doe", "text": "when does it merge?"}
    assert not noise(base)
    assert noise({**base, "author": "Workflows"})
    assert noise({**base, "text": "Card - access it on https://go.skype.com/cards.unsupported"})
    assert noise({**base, "kind": "meeting", "author": ""})
    print("ok")
