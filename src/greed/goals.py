"""My items for the week, from the team's newest calendar-week ticket: what is under my name in its
People section, each marked when it is also one of the week's goals ("This week")."""
import re
import time

from . import config, db, sh

STOPWORDS = {"and", "the", "for", "from", "with", "between", "notes", "demo", "implementation", "tasks"}


def adf_text(node: dict) -> str:
    return "".join(c.get("text", "") for c in node.get("content", []) if c.get("type") == "text").strip()


def list_items(node: dict) -> list[dict]:
    return [i for l in node.get("content", []) if l.get("type") in ("bulletList", "orderedList") for i in l.get("content", [])]


def item_title(item: dict) -> str:
    return next((adf_text(p) for p in item.get("content", []) if p.get("type") == "paragraph"), "")


def topic_words(text: str) -> list[str]:
    return [w for w in re.split(r"[^a-z0-9]+", text.lower()) if len(w) >= 3 and w not in STOPWORDS]


def topic_match(a: str, b: str) -> bool:
    """Same topic: two words in a row of one appear in a row in the other ("bulk-editing")."""
    wa, wb = topic_words(a), topic_words(b)
    pairs = set(zip(wb, wb[1:]))
    return any(p in pairs for p in zip(wa, wa[1:]))


def parse(doc: list[dict], person: str) -> list[dict]:
    sections, heading = {}, None
    for node in doc:
        if node.get("type") == "heading":
            heading = adf_text(node)
        elif heading:
            sections.setdefault(heading, []).extend(list_items({"content": [node]}))
    week = [item_title(i).lower() for i in sections.get("This week", [])]
    mine = next((i for i in sections.get("People", []) if item_title(i) == person), {})
    return [{"text": t, "week": any(topic_match(t, w) for w in week)} for t in (item_title(i) for i in list_items(mine)) if t]


def fetch() -> None:
    """acli is slow and the ticket changes weekly: once a day, or on demand."""
    db.put("goals_fetching", True)
    try:
        key = sh.acli("search", "--jql", config.GOALS_JQL, "--fields", "key,summary", "--limit", "1")[0]["key"]
        doc = sh.acli("view", key, "--fields", "description")["fields"]["description"]["content"]
        db.put("goals", {"items": parse(doc, config.GOALS_PERSON), "ticket": key, "fetched": time.strftime("%Y-%m-%d"), "error": ""})
    except (sh.CommandError, OSError, ValueError, KeyError, IndexError, TypeError) as e:
        logged_out = "unauthorized" in (getattr(e, "stderr", "") or "")
        g = db.get("goals", {"items": [], "ticket": "", "fetched": ""})
        g["error"] = "acli logged out: run acli jira auth login" if logged_out else type(e).__name__
        db.put("goals", g)
    finally:
        db.put("goals_fetching", False)


def due() -> bool:
    return (db.get("goals") or {}).get("fetched") != time.strftime("%Y-%m-%d")
