"""What GitHub says about my open PRs, reduced to facts the watch and the UI act on. The status word
logic and the feedback rules are pure functions over gh's JSON, so they are tested without a network."""
import re
import time
from datetime import datetime

from . import config, db, sh

FEEDBACK_QUERY = """query($q: String!) { search(query: $q, type: ISSUE, first: 50) { nodes { ... on PullRequest {
  number reviewThreads(first: 100) { nodes { isResolved comments(last: 1) { nodes { databaseId createdAt author { login } reactionGroups { viewerHasReacted } } } } }
  reviews(last: 20) { nodes { databaseId createdAt state isMinimized body author { login } reactionGroups { viewerHasReacted } } }
  comments(last: 20) { nodes { databaseId createdAt isMinimized author { __typename login } reactionGroups { viewerHasReacted } } }
  commits(last: 1) { nodes { commit { committedDate } } } } } } }"""

DISCUSSION_QUERY = """query($q: String!) { search(query: $q, type: ISSUE, first: 30) { nodes { ... on PullRequest {
  number title url mergedAt closedAt state repository { nameWithOwner } author { login }
  comments(last: 20) { nodes { createdAt url body author { __typename login } } }
  reviews(last: 20) { nodes { submittedAt url body state author { __typename login }
    comments(first: 30) { nodes { createdAt url body path author { __typename login } } } } } } } } }"""
# The review bots answer to the watch; nothing they write is a decision a briefing should keep.
REVIEW_BOTS = {"claude", "copilot-pull-request-reviewer"}
MAX_NOTE = 2000

PR_FIELDS = ("number,title,isDraft,headRefName,headRefOid,baseRefName,author,assignees,url,commits,"
             "reviewRequests,reviews,mergeable,reviewDecision,statusCheckRollup")
FAILED = {"FAILURE", "ERROR", "TIMED_OUT", "STARTUP_FAILURE", "ACTION_REQUIRED"}


def ts(iso: str) -> float:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()


def slug() -> str:
    url = sh.git(config.REPO, "remote", "get-url", "origin")
    return re.sub(r"\.git$", "", re.sub(r"^.*github\.com[:/]", "", url))


def me() -> str:
    cached = db.get("gh_me")
    if not cached:
        cached = sh.run("gh", "api", "user", "--jq", ".login").strip()
        db.put("gh_me", cached)
    return cached


def latest_checks(pr: dict) -> list[dict]:
    """The newest run of each check: a re-run that passed replaces the failure before it, which GitHub's
    rollup keeps listing next to it."""
    newest = {}
    for c in pr.get("statusCheckRollup") or []:
        key = (c.get("workflowName") or "", c.get("name") or c.get("context") or "")
        at = c.get("startedAt") or c.get("completedAt") or ""
        if key not in newest or at >= (newest[key].get("startedAt") or newest[key].get("completedAt") or ""):
            newest[key] = c
    return list(newest.values())


def ci(pr: dict) -> str:
    checks = latest_checks(pr)
    if any((c.get("status") or "COMPLETED") != "COMPLETED" or (c.get("state") or "") in ("PENDING", "EXPECTED") for c in checks):
        return "pending"
    if any((c.get("conclusion") or c.get("state") or "") in FAILED for c in checks):
        return "failed"
    return "ok"


def mine(pr: dict, login: str) -> bool:
    """A PR whose last commit is mine counts as mine: one I took over."""
    last = (pr.get("commits") or [{}])[-1]
    return pr["author"]["login"] == login or any(a.get("login") == login for a in last.get("authors") or [])


def my_review(pr: dict, login: str) -> dict | None:
    reviews = [r for r in pr.get("reviews") or [] if r["author"]["login"] == login]
    return max(reviews, key=lambda r: r["submittedAt"]) if reviews else None


def reviewers(pr: dict) -> list[str]:
    return [a["login"] for a in pr.get("assignees") or []] + [r.get("login") for r in pr.get("reviewRequests") or [] if r.get("login")]


def ticket(branch: str) -> str | None:
    m = re.match(r"([A-Za-z]+-\d+)", branch or "")
    return m[1].upper() if m else None


def review_due(pr: dict, login: str) -> bool:
    """Someone else's PR wants my review: I'm asked or assigned and haven't reviewed, or it moved since my last review."""
    if mine(pr, login):
        return False
    mr = my_review(pr, login)
    if login in [r.get("login") for r in pr.get("reviewRequests") or []] or (mr is None and login in reviewers(pr)):
        return True
    return mr is not None and (mr.get("commit") or {}).get("oid") != pr["headRefOid"]


READY_QUERY = """query($owner: String!, $name: String!, $n: Int!) { repository(owner: $owner, name: $name) {
  pullRequest(number: $n) { timelineItems(last: 30, itemTypes: [REVIEW_REQUESTED_EVENT, READY_FOR_REVIEW_EVENT]) {
    nodes { __typename ... on ReviewRequestedEvent { createdAt requestedReviewer { ... on User { login } } }
            ... on ReadyForReviewEvent { createdAt } } } } } }"""


def ready_signals(n: int) -> list[dict]:
    """When the author last said the PR is ready: each review request and each move out of draft."""
    owner, name = slug().split("/")
    out = sh.js("gh", "api", "graphql", "-f", f"query={READY_QUERY}", "-f", f"owner={owner}", "-f", f"name={name}",
                "-F", f"n={n}")
    return out["data"]["repository"]["pullRequest"]["timelineItems"]["nodes"]


def pushed_at(pr: dict) -> float:
    """When the head arrived. A commit made earlier and pushed later carries its old date, so the start
    of the head's first check counts too."""
    last = (pr.get("commits") or [{}])[-1]
    times = [ts(last["committedDate"])] if last.get("committedDate") else []
    started = [ts(c["startedAt"]) for c in pr.get("statusCheckRollup") or [] if c.get("startedAt")]
    return max(times + ([min(started)] if started else []), default=0.0)


def review_wait(pr: dict, login: str, signals: list[dict], now: float) -> float:
    """Seconds still to wait before reviewing a teammate's head; 0 means now. The author asking for my
    review, or leaving draft, after the last push says they are done. Otherwise the head has to sit
    still: briefly when its checks are green, longest when they failed and a fix is likely coming."""
    pushed = pushed_at(pr)
    for s in signals:
        asked_me = s.get("__typename") == "ReadyForReviewEvent" or (s.get("requestedReviewer") or {}).get("login") == login
        if asked_me and s.get("createdAt") and ts(s["createdAt"]) >= pushed:
            return 0.0
    state = ci(pr)
    quiet = config.REVIEW_QUIET_RED if state == "failed" else \
        config.REVIEW_QUIET_GREEN if pr.get("statusCheckRollup") else config.REVIEW_QUIET
    return max(0.0, pushed + quiet - now)


def feedback(nodes: list[dict], login: str) -> dict[int, dict]:
    """PR number → newest feedback not from me: an unresolved thread whose last word is not mine and
    has no reaction of mine; a review whose body holds findings (claude[bot] puts PR-level findings
    there); or a person's conversation comment. Reviews and comments cannot be resolved, so one counts
    as handled once hidden, reacted to, or followed by a comment or push of mine."""
    out = {}
    for n in nodes:
        mine_at = [c["createdAt"] for c in n["comments"]["nodes"] if (c.get("author") or {}).get("login") == login]
        mine_at += [c["commit"]["committedDate"] for c in n["commits"]["nodes"]]
        answered = max(mine_at) if mine_at else ""
        reacted = lambda x: any(g["viewerHasReacted"] for g in x.get("reactionGroups") or [])
        cands = [t["comments"]["nodes"][0] for t in n["reviewThreads"]["nodes"]
                 if not t["isResolved"] and t["comments"]["nodes"] and not reacted(t["comments"]["nodes"][0])]
        for r in n["reviews"]["nodes"]:
            body = re.sub(r"<!--[^>]*-->", "", r.get("body") or "").strip()
            if r["state"] in ("COMMENTED", "CHANGES_REQUESTED") and not r["isMinimized"] and r["createdAt"] > answered \
                    and not reacted(r) and body and not body.startswith("No findings"):
                cands.append(r)
        for c in n["comments"]["nodes"]:
            if (c.get("author") or {}).get("__typename") == "User" and not c["isMinimized"] and c["createdAt"] > answered \
                    and not reacted(c):
                cands.append(c)
        cands = [c for c in cands if (c.get("author") or {}).get("login") != login]
        if cands:
            newest = max(cands, key=lambda c: c["createdAt"])
            out[n["number"]] = {"id": newest["databaseId"], "at": ts(newest["createdAt"])}
    return out


def status_word(pr: dict, login: str, fb: dict, assessed) -> tuple[str, str]:
    """One word per open PR for the UI, the first that applies, and who moves next: me, the watch, or others."""
    is_mine = pr["author"]["login"] == login
    mr = my_review(pr, login)
    turn = None
    if not is_mine and login in reviewers(pr):
        # A comment-only review after "changes requested" keeps that verdict standing: the author owes the
        # next move, not me. A comment-only review with no verdict yet still leaves my approval due.
        verdicts = [r for r in pr.get("reviews") or [] if r["author"]["login"] == login and r["state"] in ("APPROVED", "CHANGES_REQUESTED")]
        verdict = max(verdicts, key=lambda r: r["submittedAt"]) if verdicts else None
        on_head = mr and (mr.get("commit") or {}).get("oid") == pr["headRefOid"]
        turn = "waiting" if on_head and (mr["state"] != "COMMENTED" or (verdict and verdict["state"] == "CHANGES_REQUESTED")) else "review"
    c = ci(pr)
    if pr.get("mergeable") == "CONFLICTING" and (is_mine or turn is None):
        return "conflict", "watch"
    if c == "pending":
        return "ci run", "others"
    if pr.get("isDraft"):
        return "draft", "me" if is_mine else "others"
    if turn == "review":
        return "review", "me"
    if turn == "waiting":
        return "waiting", "others"
    if pr.get("reviewDecision") == "APPROVED" and c != "failed":
        return "approved", "me" if is_mine else "others"
    if is_mine and pr["number"] in fb:
        return "feedback", "me" if assessed(pr["number"], fb[pr["number"]]["id"]) else "watch"
    if pr.get("reviewDecision") == "CHANGES_REQUESTED":
        return "changes", "watch" if is_mine else "others"
    if c == "failed":
        return "failing", "watch" if is_mine else "others"
    if reviewers(pr):
        return "waiting", "others"
    return "unassigned", "me" if is_mine else "others"


def discussion_nodes(since: float) -> list[dict]:
    """The PRs in my organisation that involve me and moved since then, with their recent discussion."""
    moved = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(since))
    q = f"involves:{me()} org:{slug().split('/')[0]} is:pr updated:>={moved}"
    return sh.gh("api", "graphql", "-f", f"q={q}", "-f", f"query={DISCUSSION_QUERY}")["data"]["search"]["nodes"]


def discussed(nodes: list[dict], login: str, since: float) -> list[dict]:
    """What people wrote on those PRs after since, oldest first, in the shape the follower queues."""
    out = []
    for pr in nodes:
        if not pr:
            continue
        notes = [(c["createdAt"], c, "") for c in pr["comments"]["nodes"]]
        # A merge or a close is the status change a briefing most often misses: nobody comments on it.
        ended = pr.get("mergedAt") or (pr.get("closedAt") if pr.get("state") == "CLOSED" else None)
        if ended:
            notes.append((ended, {"url": pr["url"], "body": "", "author": {"login": ""}}, "merged" if pr.get("mergedAt") else "closed"))
        for r in pr["reviews"]["nodes"]:
            if r["body"] or r["state"] in ("APPROVED", "CHANGES_REQUESTED"):
                notes.append((r["submittedAt"], r, r["state"].lower().replace("_", " ")))
            notes += [(c["createdAt"], c, c["path"]) for c in r["comments"]["nodes"]]
        for at, n, label in notes:
            author = n.get("author") or {}
            if not at or ts(at) <= since or author.get("__typename") == "Bot" or author.get("login") in REVIEW_BOTS:
                continue
            out.append({"source": "github", "conversation": n["url"], "kind": "pr", "thread": None, "at": ts(at) * 1000,
                        "title": f"{pr['repository']['nameWithOwner']}#{pr['number']} {pr['title']}",
                        "author": author.get("login", ""), "mine": author.get("login") == login,
                        "my_pr": (pr.get("author") or {}).get("login") == login, "mentions_me": f"@{login}" in n["body"],
                        "text": (f"[{label}] " if label else "") + n["body"][:MAX_NOTE]})
    return sorted(out, key=lambda m: m["at"])


def fetch() -> dict:
    """My open PRs and the feedback on them, with each PR's status word stored for the UI."""
    login = me()
    nodes = sh.gh("api", "graphql", "-f", f"q=repo:{slug()} is:pr is:open author:@me", "-f", f"query={FEEDBACK_QUERY}")
    fb = feedback(nodes["data"]["search"]["nodes"], login)
    prs = sh.gh("pr", "list", "--search", "involves:@me", "--state", "open", "--limit", "30", "--json", PR_FIELDS)
    now = time.time()
    with db.tx() as c:
        c.execute("DELETE FROM prs")
        for pr in prs:
            word, who = status_word(pr, login, fb, lambda n, i: db.handled(f"eval:{n}:{i}"))
            c.execute("INSERT OR REPLACE INTO prs VALUES (?, ?, ?, ?, ?, ?)", (pr["headRefName"], pr["number"], pr["url"], word, who, now))
    db.put("prs_at", now)
    return {"me": login, "prs": prs, "feedback": fb}


def main_moved() -> bool:
    """A merge to main doesn't notify me, yet it is what puts my PRs in conflict. ls-remote is one cheap
    request outside the API rate limit, like an editor's autofetch."""
    try:
        out = sh.run("git", "-C", str(config.REPO), "ls-remote", "origin", "refs/heads/main", check=False, timeout=30)
    except Exception:
        return False
    sha = out.split()[0] if out.strip() else None
    if not sha or sha == db.get("main_sha"):
        return False
    db.put("main_sha", sha)
    return True


def changed_since_last_look() -> bool:
    """GitHub's notifications endpoint answers 304 while nothing touched me, which costs no rate limit.
    CI results do not notify, so the watch still does a full poll on a timer."""
    since = db.get("gh_notifications_lm")
    args = ["gh", "api", "-i", "notifications"] + (["-H", f"If-Modified-Since: {since}"] if since else [])
    try:
        out = sh.run(*args, check=False, timeout=30)
    except Exception:
        return True
    status = out.split("\n", 1)[0]
    if " 304" in status:
        return False
    m = re.search(r"^Last-Modified: (.+?)\r?$", out, re.M | re.I)
    if m:
        db.put("gh_notifications_lm", m[1])
    return True
