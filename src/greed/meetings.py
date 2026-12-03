"""Today's meetings and a short prep note before each, so I don't walk into one cold. The calendar is
read through the Microsoft 365 connector by a small headless run a few times a day; shortly before a
meeting a second run prepares it: my standup, weekly planning and 1-1 get the skill I'd otherwise type
(/daily, /weekly, /one-on-one), which writes the entry in my meeting notes; any other meeting gets a cue
card from the topic briefings and the open list. Nothing runs outside work hours; the daemon calls this
only while the follower is on."""
import json
import re
import time
from datetime import datetime
from pathlib import Path

from . import agent, config, db, oncall

NOTES = str(config.NOTES)
PREP_DIR = config.BRIEFINGS / "prep"
FETCH_EVERY = 2 * 3600
# Early enough to read the note, late enough that the briefings are current.
PREP_LEAD = 25 * 60
# Prep is read by me in the meeting, so it gets the model and effort I use in chat.
CALENDAR_MODEL, PREP_MODEL, PREP_EFFORT = "haiku", "opus", "medium"
MEETING_NOTES = config.MEETING_NOTES
# A meeting I already keep notes for: its skill writes the entry those notes need, which is the prep.
SKILLS = [(re.compile(r"\bdaily\b|stand-?up", re.IGNORECASE), "/daily", "daily.md"),
          (re.compile(r"weekly planning", re.IGNORECASE), "/weekly", "weekly.md"),
          (re.compile(r"\b1\s*[:o-]\s*1\b|one[- ]on[- ]one", re.IGNORECASE), "/one-on-one {date}", "1:1.md")]
SCHEMA = {"type": "object", "required": ["meetings"], "properties": {"meetings": {"type": "array", "items": {
    "type": "object", "required": ["title", "start", "end"], "properties": {
        "title": {"type": "string"},
        "start": {"type": "string", "description": "ISO 8601 with UTC offset"},
        "end": {"type": "string", "description": "ISO 8601 with UTC offset"},
        "attendees": {"type": "array", "items": {"type": "string"}},
        "all_day": {"type": "boolean"}, "declined": {"type": "boolean"}}}}}}
CALENDAR_PROMPT = ("Use the Microsoft 365 calendar search tool to list my meetings for today, {day}. Return every "
                   "meeting with its title, start and end as ISO 8601 with offset, attendee names, and whether it is "
                   "all-day or I declined it. Change nothing in the calendar. If the tool is missing, return no meetings.")
PREP_PROMPT = ("Run the follow skill's Meeting prep section for this meeting: {title}, {start} to {end}, with "
               "{attendees}. Write the page to {path}.")


def skill_for(title: str) -> tuple[str, str] | None:
    """The skill and the notes file a meeting is prepared with, or None for a cue card."""
    return next(((cmd, notes) for pattern, cmd, notes in SKILLS if pattern.search(title)), None)


def slug(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:50] or "meeting"


def today() -> list[dict]:
    """Today's meetings worth preparing for, soonest first, each with its epoch times and note path."""
    cal = db.get("calendar") or {}
    day = time.strftime("%Y-%m-%d")
    if cal.get("day") != day:
        return []
    out = []
    for m in cal.get("meetings", []):
        if m.get("all_day") or m.get("declined"):
            continue
        try:
            start, end = (datetime.fromisoformat(m[k]).timestamp() for k in ("start", "end"))
        except (KeyError, ValueError):
            continue
        skill = skill_for(m["title"])
        path = MEETING_NOTES / skill[1] if skill else PREP_DIR / f"{day}-{slug(m['title'])}.html"
        out.append({**m, "at": start, "until": end, "skill": skill[0] if skill else None, "path": str(path),
                    "mark": f"prep:{day}:{slug(m['title'])}"})
    return sorted(out, key=lambda m: m["at"])


def upcoming(now: float | None = None) -> dict | None:
    now = now or time.time()
    return next((m for m in today() if m["until"] > now), None)


def running(kind: str) -> bool:
    return db.one("SELECT 1 FROM runs WHERE kind = ? AND status IN ('queued', 'running', 'asking')", kind) is not None


def collect(log) -> None:
    for r in db.q("SELECT * FROM runs WHERE kind IN ('calendar', 'prep') AND status IN ('done', 'failed', 'cancelled')"):
        if db.handled(f"meetings-run:{r['id']}"):
            continue
        db.mark(f"meetings-run:{r['id']}")
        if r["kind"] == "prep":
            # The page shows only the next meeting, so the feed is where a past meeting's prep stays findable.
            m = next((m for m in today() if m["mark"] == r["key"]), None)
            title, path = (m["title"], m["path"]) if m else (r["key"], "")
            if r["status"] == "done":
                db.event("meeting", f"prep ready: {title}", path)
            else:
                db.event("meeting", f"prep {r['status']}: {title}", (r["error"] or "")[-200:])
        if r["status"] != "done":
            log(f"meetings: {r['kind']} run {r['status']}: {(r['error'] or '')[-200:]}")
        elif r["kind"] == "prep":
            db.mark(f"prep-done:{r['key']}")
        elif r["kind"] == "calendar" and r["structured"]:
            db.put("calendar", {"day": time.strftime("%Y-%m-%d"), **json.loads(r["structured"])})


def tick(log) -> None:
    """Called every minute by the daemon."""
    collect(log)
    if not oncall.in_hours():
        return
    now = time.time()
    if now - (db.get("calendar_asked") or 0) >= FETCH_EVERY and not running("calendar"):
        db.put("calendar_asked", now)
        agent.start("calendar", NOTES, "calendar",
                    [agent.step(CALENDAR_PROMPT.format(day=time.strftime("%Y-%m-%d")), model=CALENDAR_MODEL)],
                    persist=False, structured=SCHEMA)
    for m in today():
        if not 0 < m["at"] - now <= PREP_LEAD or db.handled(m["mark"]):
            continue
        db.mark(m["mark"])
        hhmm = lambda t: time.strftime("%H:%M", time.localtime(t))
        prompt = m["skill"].format(date=time.strftime("%d-%m-%Y", time.localtime(m["at"]))) if m["skill"] else \
            PREP_PROMPT.format(title=m["title"], start=hhmm(m["at"]), end=hhmm(m["until"]),
                               attendees=", ".join(m.get("attendees") or []) or "attendees unknown", path=m["path"])
        agent.start(m["mark"], NOTES, "prep", [agent.step(prompt, PREP_EFFORT, model=PREP_MODEL)], persist=False)
        log(f"meetings: prep started for {m['title']}" + (f" ({m['skill'].split()[0]})" if m["skill"] else ""))


def status() -> dict | None:
    m = upcoming()
    if not m:
        return None
    ready = db.handled(f"prep-done:{m['mark']}") or (not m["skill"] and Path(m["path"]).exists())
    return {"title": m["title"], "at": m["at"], "until": m["until"], "ready": ready, "path": m["path"]}


if __name__ == "__main__":
    assert slug("App X Platform sync") == "app-x-platform-sync"
    assert slug("***") == "meeting"
    assert skill_for("Daily checkup") == ("/daily", "daily.md") and skill_for("Weekly planning")[0] == "/weekly"
    assert skill_for("Me / Bo 1:1")[1] == "1:1.md" and skill_for("1-1 Bo <> Me")[1] == "1:1.md"
    assert skill_for("Interrupt handover") is None and skill_for("App X Platform sync") is None
    assert skill_for("Q1 1-10 planning") is None
    print("ok")
