"""The agents' Chrome (agent-chrome), reached over its DevTools port, and the tabs left on work that is over."""
import json
import re
import urllib.request
from pathlib import Path

from . import config, panes, sh


def _get(path: str):
    with urllib.request.urlopen(config.AGENT_CDP + path, timeout=2) as r:
        return json.loads(r.read() or b"null")


def up() -> bool:
    try:
        _get("/json/version")
        return True
    except OSError:
        return False


def tabs() -> list[dict]:
    try:
        return [t for t in _get("/json/list") if t.get("type") == "page"]
    except (OSError, ValueError):
        return []


def close(urls: set[str]) -> int:
    n = 0
    for t in tabs():
        if t["url"] in urls:
            try:
                urllib.request.urlopen(f"{config.AGENT_CDP}/json/close/{t['id']}", timeout=2).read()
                n += 1
            except OSError:
                pass
    return n


def site_pattern(key: str) -> re.Pattern:
    return re.compile(rf"^https?://{re.escape(key.lower())}\.{re.escape(config.SITE_DOMAIN)}([/:?#]|$)")


def close_site_tabs(key: str) -> int:
    pat = site_pattern(key)
    return close({t["url"] for t in tabs() if pat.match(t["url"])})


def close_sessions(key: str) -> None:
    try:
        sessions = sh.js("agent-browser", "session", "list", "--json")["data"]["sessions"]
    except (sh.CommandError, ValueError, KeyError, TypeError, FileNotFoundError):
        return
    for s in sessions:
        if s.lower() == key.lower() or s.lower().startswith(key.lower() + "-"):
            sh.run("agent-browser", "--session", s, "close", check=False)


def stale(prs: list[dict], slug: str) -> list[str]:
    """Tabs on work that is over: a merged or closed PR's page, a ticket site whose worktree is gone or
    whose PRs are all over, and blank tabs."""
    keys = {k[1] for k in (re.match(r"([A-Z]+-\d+)-", w.get("branch") or Path(w["path"]).name.upper())
                           for w in panes.worktrees() if w.get("is_linked_worktree")) if k}
    out = []
    for url in {t["url"] for t in tabs()}:
        if url == "about:blank":
            out.append(url)
        elif m := re.match(rf"^https://github\.com/{re.escape(slug)}/pull/(\d+)", url):
            state = next((p["state"] for p in prs if p["number"] == int(m[1])), None)
            if state is None:
                try:
                    state = sh.gh("pr", "view", m[1], "--json", "state")["state"]
                except (sh.CommandError, ValueError):
                    state = ""
            if state in ("MERGED", "CLOSED"):
                out.append(url)
        elif m := re.match(rf"^https?://([a-z]+-\d+)\.{re.escape(config.SITE_DOMAIN)}", url):
            key = m[1].upper()
            mine = [p for p in prs if p["headRefName"].startswith(key + "-")]
            over = bool(mine) and not any(p["state"] == "OPEN" for p in mine)
            if key not in keys or over:
                out.append(url)
    return out
