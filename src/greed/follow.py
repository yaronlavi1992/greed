"""Keeping my topic briefings live. Four sources feed one queue: the Teams app's cache, the discussion
on PRs I'm part of, the Confluence pages a topic lists, and meetings of a topic that just ended. The
first two and the last are read without Claude; Confluence takes one small headless search. When
something is new, /follow runs on it in a fresh background session, which rewrites the briefings and
puts what needs me, with a draft reply, on the open list: right away for a DM or a mention, else in
batches. A ticket's worktree gets a pointer to its topic's briefing, so its sessions start informed."""
import json
import re
import subprocess
import threading
import time
from pathlib import Path

from . import agent, config, db, github, meetings, oncall, sh, teams, worktree

NOTES = str(config.NOTES)
BRIEFINGS = config.BRIEFINGS
TOPICS = BRIEFINGS / "topics.md"
OPEN_LIST = BRIEFINGS / "needs-me.md"
RELAYS = BRIEFINGS / "relays.md"
SESSIONS = BRIEFINGS / "sessions.md"
PROJECTS = config.HOME / ".claude/projects"
DIR = config.STATE / "follow"
PENDING = DIR / "pending.json"
BATCH_EVERY = 300
RETRY_AFTER = 600
# Sonnet does the reading; Opus is consulted on the calls that need judgement (drafts in my name, what
# counts as a decision), which costs less than running the whole pass on Opus.
MODEL, EFFORT, ADVISOR = "sonnet", "medium", "opus"
PROMPT = "New items are in {path}. Run the follow skill on that file."
# Most passes only keep briefings current. Haiku reads the batch first; when nothing in it needs me, the
# pass runs light. A wrong "no" costs a weaker pass, never a skipped one, and a light pass that still puts
# something on the open list is logged as a miss. DMs and mentions skip the gate and always run full.
LIGHT_EFFORT = "low"
GATE_MODEL = "haiku"
GATE_LOG = DIR / "gate.jsonl"
GATE_SCHEMA = {"type": "object", "required": ["needs_me", "reason"], "properties": {
    "needs_me": {"type": "boolean", "description": "true when any item may need my reply, review, decision or action"},
    "reason": {"type": "string", "description": "one line"}}}
GATE_PROMPT = ("Read the items in {path} and my open list in {open_list}. Does any item possibly need me, Me, "
               "to reply, review, decide or act, or change an item already on my open list? A question to me, a "
               "request, a review asked of me, a blocker on my work, or a session of mine waiting for an answer "
               "all count. Status updates, FYIs and my own messages do not. When unsure, answer true. Change no files.")

PRS_EVERY = 300
PRS_LOOK_BACK = 86400
PAGES_EVERY = 1800
PAGES_LOOK_BACK = 86400
PAGES_MODEL = "haiku"
PAGES_SCHEMA = {"type": "object", "required": ["changes"], "properties": {"changes": {"type": "array", "items": {
    "type": "object", "required": ["id", "type", "title", "url"], "properties": {
        "id": {"type": "string"}, "type": {"type": "string", "description": "page or comment"},
        "title": {"type": "string"}, "author": {"type": "string"}, "url": {"type": "string"},
        "summary": {"type": "string"}}}}}}
PAGES_PROMPT = ("Use the Atlassian Confluence CQL search tool with cloudId {site}, limit 50, and exactly this CQL:\n"
                "{cql}\nReturn every result as given: its id, type, title, the author's display name, its web URL and "
                "its summary. Change nothing in Confluence. If the tool is missing, return no changes.")
# Teams has a meeting's transcript a few minutes after it ends.
TRANSCRIPT_LAG = 600
MAX_TEXT = 2000


# --- topics ------------------------------------------------------------------

def topics(text: str | None = None) -> list[dict]:
    """Each topic in topics.md: its name, its briefing file, its Confluence page ids and its whole entry."""
    if text is None:
        try:
            text = TOPICS.read_text()
        except OSError:
            return []
    out = []
    for block in re.split(r"^## ", text, flags=re.MULTILINE)[1:]:
        name, _, body = block.partition("\n")
        briefing = re.search(r"^- Briefing:\s*(\S+)", body, re.MULTILINE)
        pages = re.search(r"^- Pages:(.*?)(?=^- |\Z)", body, re.MULTILINE | re.DOTALL)
        out.append({"name": name.strip(), "briefing": briefing[1] if briefing else None, "body": body,
                    "pages": re.findall(r"/pages/(\d+)", pages[1]) if pages else []})
    return out


def topic_of(key: str, text: str | None = None) -> dict | None:
    """The topic that lists this ticket's key."""
    return next((t for t in topics(text) if re.search(rf"\b{re.escape(key)}\b", t["body"])), None)


def topic_named(title: str, text: str | None = None) -> dict | None:
    """The topic a meeting belongs to: one that lists it by title, or whose name is in the title."""
    low = title.casefold().strip()
    return next((t for t in topics(text) if low and (low in t["body"].casefold() or t["name"].casefold() in low)), None)


def topic_rows() -> list[dict]:
    out = []
    for t in topics():
        path = BRIEFINGS / t["briefing"] if t["briefing"] else None
        if path and path.is_file():
            out.append({"name": t["name"], "path": str(path), "updated": path.stat().st_mtime})
    return out


LINK = "CLAUDE.local.md"
LINK_MARK = "<!-- greed: topic link, rewritten when the topic map changes -->"


def link_text(topic: dict) -> str:
    return (f"{LINK_MARK}\nThis ticket belongs to the topic \"{topic['name']}\". Its briefing is kept live from Teams, PR "
            f"discussions, Confluence and meetings:\n{BRIEFINGS / topic['briefing']}\nRead its goal, decisions and open "
            "questions before planning, and again before you state what was decided or who waits on whom. Don't edit it: "
            "a decision made in this session that others should know goes in your final message.\n")


def link_worktrees() -> list[str]:
    """Every session in a ticket's worktree loads CLAUDE.local.md, so the pointer to the topic's briefing
    goes there. A file of that name I wrote myself is left alone."""
    changed = []
    for row in worktree.rows():
        tree, topic = Path(row["tree"]), topic_of(row["key"])
        f = tree / LINK
        had = f.read_text() if f.is_file() else None
        if had is not None and not had.startswith(LINK_MARK):
            continue
        want = link_text(topic) if topic and topic["briefing"] else None
        if want == had:
            continue
        if want is None:
            f.unlink()
        else:
            exclude = Path(sh.git(tree, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "info/exclude"
            if LINK not in exclude.read_text().split():
                with open(exclude, "a") as e:
                    e.write(f"{LINK}\n")
            f.write_text(want)
        changed.append(f"{row['key']} {'linked to ' + topic['name'] if want else 'unlinked'}")
    return changed


# --- sources -----------------------------------------------------------------

def prs(now: float) -> list[dict] | None:
    if now - (db.get("follow_prs_at") or 0) < PRS_EVERY:
        return None
    db.put("follow_prs_at", now)
    since = db.get("follow_prs_since") or now - PRS_LOOK_BACK
    found = github.discussed(github.discussion_nodes(since), github.me(), since)
    if found:
        db.put("follow_prs_since", max(m["at"] for m in found) / 1000)
    return found


# A PR turning one of these needs a diagnosis the GitHub word alone can't give.
TROUBLE = {"failing": "its CI is red", "conflict": "it conflicts with main"}


def pr_trouble(now: float) -> list[dict]:
    """My worktrees' PRs that just turned red or conflicting, so a pass finds out why (which check, a
    real failure or a flaky gate) and writes the take and a relay, instead of the page guessing."""
    seen, found = dict(db.get("follow_pr_words") or {}), []
    trees = {r["branch"]: r for r in worktree.rows() if r["key"] != "main"}
    for p in db.q("SELECT * FROM prs"):
        row = trees.get(p["branch"])
        if not row:
            continue
        was, seen[p["branch"]] = seen.get(p["branch"]), p["word"]
        if p["word"] in TROUBLE and was != p["word"]:
            found.append({"source": "github", "conversation": p["url"], "kind": "status", "title": row["key"], "thread": None,
                          "at": now * 1000, "author": "github", "mine": False, "mentions_me": False, "my_pr": True,
                          "text": f"PR #{p['number']} ({row['key']}): {TROUBLE[p['word']]}. Find out why and write the take."})
    db.put("follow_pr_words", seen)
    return found


def pages_cql(ids: list[str], since: float) -> str:
    listed = ", ".join(ids)
    return (f"(id in ({listed}) OR (type = comment AND container in ({listed}))) AND lastmodified >= "
            f"\"{time.strftime('%Y-%m-%d %H:%M', time.localtime(since))}\" ORDER BY lastmodified DESC")


def pages(now: float) -> list[dict] | None:
    """Confluence has no cache to read, so a small headless search asks what changed on the topics' pages,
    comments included. Its answer is collected on a later tick."""
    found, looked = [], False
    for r in db.q("SELECT * FROM runs WHERE kind = 'pages' AND status IN ('done', 'failed', 'cancelled')"):
        if db.handled(f"pages-run:{r['id']}"):
            continue
        db.mark(f"pages-run:{r['id']}")
        if r["status"] != "done" or not r["structured"]:
            raise RuntimeError(f"Confluence check {r['status']}: {(r['error'] or 'no answer')[-160:]}")
        looked = True
        db.put("follow_pages_since", db.get("follow_pages_asked"))
        for c in json.loads(r["structured"])["changes"]:
            if db.handled(f"confluence:{c['id']}") and c["type"] == "comment":
                continue
            db.mark(f"confluence:{c['id']}")
            author = c.get("author") or ""
            found.append({"source": "confluence", "conversation": c["url"], "kind": c["type"], "title": c["title"],
                          "thread": None, "at": now * 1000, "author": author, "mine": config.MY_NAME in author,
                          "mentions_me": config.MY_NAME in (c.get("summary") or ""), "text": (c.get("summary") or "")[:MAX_TEXT]})
    ids = sorted({p for t in topics() for p in t["pages"]})
    if ids and oncall.in_hours() and now - (db.get("follow_pages_asked") or 0) >= PAGES_EVERY and not running("pages"):
        since = db.get("follow_pages_since") or now - PAGES_LOOK_BACK
        db.put("follow_pages_asked", now)
        agent.start("pages", NOTES, "pages", [agent.step(PAGES_PROMPT.format(
            site=config.ATLASSIAN_SITE, cql=pages_cql(ids, since)), model=PAGES_MODEL)], persist=False, structured=PAGES_SCHEMA)
    return found if looked else None


def transcripts(now: float) -> list[dict] | None:
    found = []
    for m in meetings.today():
        if m["until"] + TRANSCRIPT_LAG > now or db.handled(f"transcript:{m['path']}"):
            continue
        db.mark(f"transcript:{m['path']}")
        if topic_named(m["title"]):
            found.append({"source": "meeting", "conversation": m["title"], "kind": "transcript", "title": m["title"],
                          "thread": None, "at": m["until"] * 1000, "author": "calendar", "mine": False, "mentions_me": False,
                          "text": "This meeting ended. Read its transcript and fold what was decided into its topic's briefing."})
    return found


MAX_TURN = 1500


def project_dir(tree: str) -> Path:
    """Where Claude Code keeps the transcripts of sessions started in this folder."""
    return PROJECTS / re.sub(r"[^A-Za-z0-9]", "-", tree)


def turns(lines: list[str], limit: int | None = MAX_TURN) -> list[dict]:
    """Each finished turn in these transcript lines: what I asked last and what Claude answered, the
    final message only. Tool calls and results stay out; they say nothing another session needs."""
    out, asked = [], ""
    for line in lines:
        try:
            e = json.loads(line)
        except ValueError:
            continue
        if e.get("isSidechain") or e.get("isMeta"):
            continue
        content = (e.get("message") or {}).get("content")
        if e.get("type") == "user":
            text = content if isinstance(content, str) else " ".join(
                b.get("text", "") for b in content or [] if isinstance(b, dict) and b.get("type") == "text")
            if text.strip() and not text.lstrip().startswith("<"):
                asked = " ".join(text.split())[:300]
        elif e.get("type") == "assistant" and (e.get("message") or {}).get("stop_reason") == "end_turn":
            said = "\n".join(b.get("text", "") for b in content or [] if b.get("type") == "text").strip()
            if said:
                out.append({"at": e.get("timestamp", ""), "session": e.get("sessionId", ""), "asked": asked, "said": said[:limit]})
    return out


def sessions(now: float) -> list[dict]:
    """What my ticket and review sessions just finished, read from their transcripts as they grow, so a
    pass can draft what another session should hear. A transcript seen for the first time is read from
    its end: what it said before is already in its own briefing or PR."""
    seen, found = dict(db.get("follow_transcripts") or {}), []
    for row in worktree.rows():
        if row["key"] == "main":
            continue
        for path in project_dir(row["tree"]).glob("*.jsonl"):
            size, at = path.stat().st_size, seen.get(str(path))
            if at is None:
                seen[str(path)] = size
                continue
            if size <= at:
                continue
            with open(path, "rb") as f:
                f.seek(at)
                chunk = f.read()
            complete = chunk[:chunk.rfind(b"\n") + 1]
            seen[str(path)] = at + len(complete)
            for t in turns(complete.decode(errors="replace").splitlines()):
                found.append({"source": "session", "conversation": row["tree"], "kind": "turn", "title": row["key"],
                              "thread": t["session"], "at": now * 1000, "author": "claude", "mine": False, "mentions_me": False,
                              "text": f"I asked: {t['asked']}\nIt answered: {t['said']}"})
    db.put("follow_transcripts", seen)
    return found


SOURCES = {"github": prs, "pr status": pr_trouble, "sessions": sessions}
if config.TEAMS:
    SOURCES |= {"teams": teams.new, "teams sweep": teams.sweep, "meetings": transcripts}
if config.CONFLUENCE:
    SOURCES["confluence"] = pages


def gather(now: float, log) -> list[dict]:
    """One source failing must not stop the others; its error shows in the pane until it reads again."""
    found, trouble = [], dict(db.get("follow_trouble") or {})
    before = dict(trouble)
    for name, source in SOURCES.items():
        try:
            got = source(now)
        except Exception as e:
            trouble[name] = str(e)[:400]
            if before.get(name) != trouble[name]:
                log(f"follow: {name}: {trouble[name]}")
            continue
        if got is not None:
            trouble.pop(name, None)
            found += got
    if trouble != before:
        db.put("follow_trouble", trouble)
    return found


# --- the pass ----------------------------------------------------------------

def urgent(m: dict) -> bool:
    """A DM, a mention, or a session of mine that just stopped and is waiting for me."""
    return not m["mine"] and (m["kind"] == "dm" or m["mentions_me"] or m["source"] == "session")


def in_topic(m: dict, text: str) -> bool:
    if m["source"] == "github":
        return any(topic_of(key, text) for key in re.findall(r"\b[A-Z]+-\d+\b", m["title"]))
    return m["source"] == "teams" and m["conversation"] in text


def worth_a_pass(m: dict, text: str) -> bool:
    """Anything from someone else, and what I wrote where a topic lives: a decision I announce
    belongs in the briefing as much as one I'm told."""
    if m["source"] == "teams" and teams.noise(m):
        return False
    return not m["mine"] or in_topic(m, text)


def queued() -> list[dict]:
    return json.loads(PENDING.read_text()) if PENDING.exists() else []


def running(kind: str = "follow") -> bool:
    return db.one("SELECT 1 FROM runs WHERE kind = ? AND status IN ('queued', 'running', 'asking')", kind) is not None


def on() -> bool:
    return not db.get("follow_off")


# A pass can outlast the gap between ticks; the next tick skips instead of reading twice.
_running = threading.Lock()


def tick(log) -> None:
    if not _running.acquire(blocking=False):
        return
    try:
        step(log)
    finally:
        _running.release()


def gate_log(entry: dict) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    with GATE_LOG.open("a") as f:
        f.write(json.dumps({"at": time.time(), **entry}, ensure_ascii=False) + "\n")


def tier(structured: str | None) -> tuple[str, str]:
    """Full unless the gate answered, and answered no."""
    if not structured:
        return "full", "gate gave no answer"
    answer = json.loads(structured)
    return ("full" if answer.get("needs_me", True) else "light"), answer.get("reason", "")


def start_pass(path: Path, level: str, reason: str, log) -> None:
    effort, advisor = (EFFORT, ADVISOR) if level == "full" else (LIGHT_EFFORT, None)
    run = agent.start("follow", NOTES, "follow", [agent.step(PROMPT.format(path=path), effort, model=MODEL, advisor=advisor)],
                      persist=False)
    db.put("follow_tier", level)
    gate_log({"pass": path.name, "run": run, "tier": level, "reason": reason})
    log(f"follow: {level} pass ({reason})")


def collect_gate(log) -> None:
    for r in db.q("SELECT * FROM runs WHERE kind = 'gate' AND status IN ('done', 'failed', 'cancelled')"):
        if db.handled(f"gate-run:{r['id']}"):
            continue
        db.mark(f"gate-run:{r['id']}")
        level, reason = tier(r["structured"] if r["status"] == "done" else None)
        start_pass(Path(db.get("follow_pass")), level, reason, log)


def collect(log) -> None:
    """A finished pass: items new on the open list go in the event feed; a failed one gets its
    items back so the next pass carries them."""
    for r in db.q("SELECT * FROM runs WHERE kind = 'follow' AND status IN ('done', 'failed', 'cancelled')"):
        if db.handled(f"follow-run:{r['id']}"):
            continue
        db.mark(f"follow-run:{r['id']}")
        if r["status"] == "done":
            db.put("follow_pass_at", time.time())
            db.drop("follow_error")
            new = [i for i in open_items() if i["n"] not in set(db.get("follow_before", []))]
            if new:
                db.event("follow", f"{len(new)} need you", "; ".join(i["line"] for i in new))
                if db.get("follow_tier") == "light":
                    gate_log({"run": r["id"], "miss": [i["n"] for i in new]})
                    db.event("follow", "gate missed", f"a light pass still opened {', '.join(i['n'] for i in new)}")
            continue
        path = Path(db.get("follow_pass") or "")
        if path.is_file():
            PENDING.write_text(json.dumps(json.loads(path.read_text()) + queued(), ensure_ascii=False))
            path.unlink()
        db.put("follow_error", (r["error"] or r["status"])[-200:])
        db.put("follow_retry_after", time.time() + RETRY_AFTER)
        log(f"follow: pass {r['status']}: {(r['error'] or '')[-200:]}; its items wait for the next pass")


def step(log) -> None:
    if not on():
        return
    collect(log)
    collect_gate(log)
    now = time.time()
    new = gather(now, log)
    pending = queued()
    if new:
        DIR.mkdir(parents=True, exist_ok=True)
        pending += new
        PENDING.write_text(json.dumps(pending, ensure_ascii=False))
    text = TOPICS.read_text() if TOPICS.is_file() else ""
    wanted = [m for m in pending if worth_a_pass(m, text)]
    if not wanted or running() or running("gate") or now < (db.get("follow_retry_after") or 0):
        return
    if not any(urgent(m) for m in wanted) and now - (db.get("follow_sent_at") or 0) < BATCH_EVERY:
        return
    path = DIR / f"pass-{time.strftime('%Y%m%d-%H%M%S')}.json"
    PENDING.rename(path)
    db.put("follow_before", [i["n"] for i in open_items()])
    db.put("follow_pass", str(path))
    db.put("follow_sent_at", now)
    if any(urgent(m) and m["source"] != "session" for m in wanted):
        start_pass(path, "full", "a DM or a mention", log)
    else:
        agent.start("gate", NOTES, "gate", [agent.step(GATE_PROMPT.format(path=path, open_list=OPEN_LIST), "low",
                                                       model=GATE_MODEL)], persist=False, structured=GATE_SCHEMA)
    by_source = {s: sum(m["source"] == s for m in wanted) for s in SOURCES}
    log("follow: pass started on " + ", ".join(f"{n} from {s}" for s, n in by_source.items() if n))


def health() -> dict:
    """Why the follower is or isn't moving, for the pane."""
    trouble = db.get("follow_trouble") or {}
    return {"read_at": db.get("teams_read_at"), "pass_at": db.get("follow_pass_at"), "running": running(),
            "error": db.get("follow_error"), "app": teams.app_running(),
            "trouble": "; ".join(f"{k}: {v}" for k, v in trouble.items()) or None}


# --- the open list -----------------------------------------------------------

FACT = re.compile(r"^\s+(Checked|Unsure):\s*(.+?)\s*$")
ENTRY = re.compile(r"- \[ \] (N\d+) · (.*?)\s*<!-- conversation=(\S+)(?: thread=(\S+))? -->\s*$")


def open_items(text: str | None = None) -> list[dict]:
    """The open list the follower keeps: each item's number, its headline, where it lives (a Teams
    conversation id, or a URL for a PR or page), the facts it checked, what it couldn't settle, and a
    draft only when I asked for one."""
    if text is None:
        try:
            text = OPEN_LIST.read_text()
        except OSError:
            return []
    items: list[dict] = []
    for line in text.splitlines():
        if m := ENTRY.match(line):
            items.append({"n": m[1], "line": m[2], "conversation": m[3], "thread": m[4], "draft": "",
                          "checked": [], "unsure": []})
        elif items and line.lstrip().startswith(">"):
            items[-1]["draft"] = (items[-1]["draft"] + "\n" + line.lstrip()[1:].strip()).strip()
        elif items and (f := FACT.match(line)):
            items[-1][f[1].lower()].append(f[2])
        elif line.startswith("- "):
            items.append({"n": "", "line": "", "conversation": "", "thread": None, "draft": "",
                          "checked": [], "unsure": []})
    return [i for i in items if i["n"]]


def draft(n: str) -> str:
    """Open item n where it lives, with its draft on the clipboard when it has one. Nothing is sent or posted."""
    item = next((i for i in open_items() if i["n"].lower() == n.lower()), None)
    if not item:
        raise SystemExit(f"no open item {n} in {OPEN_LIST}")
    if not item["conversation"].startswith("https://"):
        return teams.put_draft(item["conversation"], item["thread"], item["draft"])
    if item["draft"]:
        subprocess.run(["pbcopy"], input=item["draft"], text=True, check=True)
    sh.run("open", item["conversation"])
    return f"{item['n']}: opened {item['conversation']}" + (", draft on the clipboard" if item["draft"] else "")


TLDR = re.compile(r"^- (\S+) · (\d{4}-\d\d-\d\d \d\d:\d\d) · (?:(needs-me|stuck|waiting|ok) · )?(.+?)\s*$")
QUESTION = re.compile(r"^\s+\? (.+?)\s*$")


def tldrs(text: str | None = None) -> dict[str, dict]:
    """The follower's read of each running session's last turn, by ticket: when, its state (needs-me,
    stuck or ok), the take, and the open questions listed under it."""
    if text is None:
        try:
            text = SESSIONS.read_text()
        except OSError:
            return {}
    out, last = {}, None
    for line in text.splitlines():
        if m := TLDR.match(line):
            last = out[m[1]] = {"at": m[2], "state": m[3], "tldr": m[4], "questions": []}
        elif last and (q := QUESTION.match(line)):
            last["questions"].append(q[1])
    return out


RELAY = re.compile(r"- \[ \] (R\d+) · (\S+) · (.*?)\s*$")


def relays(text: str | None = None) -> list[dict]:
    """The messages the follower drafted for my running sessions, each waiting for me to send it."""
    if text is None:
        try:
            text = RELAYS.read_text()
        except OSError:
            return []
    items: list[dict] = []
    for line in text.splitlines():
        if m := RELAY.match(line):
            items.append({"n": m[1], "key": m[2], "why": m[3], "text": ""})
        elif items and line.lstrip().startswith(">"):
            items[-1]["text"] = (items[-1]["text"] + "\n" + line.lstrip()[1:].strip()).strip()
    return items


def drop(path: Path, entry: re.Pattern, n: str, message: str) -> None:
    """Take entry n out of a list file and commit it."""
    out, dropping, found = [], False, False
    for line in path.read_text().splitlines():
        if m := entry.match(line):
            dropping = m[1].lower() == n.lower()
            found = found or dropping
        elif line.startswith(("- ", "#")):
            dropping = False
        if not dropping:
            out.append(line)
    if not found:
        raise SystemExit(f"no item {n} in {path}")
    path.write_text("\n".join(out).rstrip("\n") + "\n")
    sh.git(NOTES, "commit", "-q", "-m", message, "--", str(path), check=False)


def relay(n: str, send: bool, text: str | None = None) -> str:
    """Send relay n into its ticket's session, as drafted or as I edited it, or drop it unsent."""
    r = next((r for r in relays() if r["n"].lower() == n.lower()), None)
    if not r:
        raise SystemExit(f"no relay {n} in {RELAYS}")
    if send:
        message = (text or r["text"]).strip()
        if not message:
            raise SystemExit(f"{r['n']} has no message")
        agent.reply(worktree.one(r["key"])["path"], r["key"], message)
    drop(RELAYS, RELAY, r["n"], f"{'Send' if send else 'Dismiss'} {r['n'].upper()}")
    return f"{r['n']} {'sent to ' + r['key'] if send else 'dismissed'}"


def close(n: str) -> str:
    """Take item n off the open list: I dealt with it some way the sources can't show."""
    drop(OPEN_LIST, ENTRY, n, f"Close {n.upper()}")
    return f"{n.upper()} closed"
