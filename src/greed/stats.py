"""greed stats [--days N] [-v] [--repeats] [--snapshot] — how often each human gate in the greed flow
passed untouched, how often each reviewer's findings were worth fixing, how much rework my merged
PRs took, and where sessions hit friction.

Reads what already exists: Claude Code transcripts of herdr worktree sessions, greed's event feed,
review assessments, main's history, my merged PRs, and the per-session data /insights leaves in
~/.claude/usage-data. A gate's override rate near zero for a few weeks is the signal that the gate
can go. --repeats asks Claude which findings recur across PRs. --snapshot also records the numbers
in ~/.local/state/greed/stats.jsonl, one row per ISO week, so a change to the flow can be judged
against the weeks before it.
"""
import argparse
import glob
import json
import os
import re
import subprocess
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from statistics import median

from . import agent, config, db

PROJECTS = os.path.expanduser("~/.claude/projects")
SNAPSHOTS = str(config.STATE / "stats.jsonl")
USAGE_DATA = os.path.expanduser("~/.claude/usage-data")
REPO = str(config.REPO)

ACCEPT = re.compile(r"^\W*(approved?|apporved|go|lgtm|yes|ok|proceed|ship it)\b", re.I)
NOISE = re.compile(r"^\s*(<|You are executing|Base directory|\[Request interrupted|Caveat:)")
PLAN = re.compile(r"/plans/[^/]+\.html$")
BEFORE_AFTER = re.compile(r"-before-after\.html$")
PUSH = re.compile(r"\bgit\s+push\b")
REVIEW_POST = re.compile(r"pulls/\S+/reviews\b.*(--method|-X)\s+POST", re.S)
REJECTED = ("doesn't want to proceed", "The user denied this", "The user stopped this run")
NEEDS_APPROVAL = "requires approval"
MIN_SAMPLES = 20
# greed rm archives a worktree's assessments; the live worktrees hold the rest.
ASSESSMENTS = [str(config.STATE / "assessments/*-assessment-*.html"),
               str(config.WORKTREES / "*/reviews/*-assessment-*.html"),
               f"{REPO}/reviews/*-assessment-*.html"]
VERDICTS = ("fix", "push back", "already addressed", "needs the author", "defer")
REPEATS_PROMPT = """These are review findings from different PRs on one repo, one per line: PR, id, verdict, reviewer,
file, and what was said. Group the ones that describe the same kind of mistake, or the same false
alarm, and appear in at least two different PRs. Per group, one line: the pattern, the PR numbers,
and the durable fix: a lint rule, a docs line, or, when the findings were pushed back, an entry
for ~/Documents/greed/claude/false-positives.md. Nothing else; say "no repeats" if there are none."""


def user_text(record):
    content = (record.get("message") or {}).get("content")
    if isinstance(content, str):
        text = content
    elif isinstance(content, list):
        if any(b.get("type") == "tool_result" for b in content):
            return None
        text = " ".join(b.get("text", "") for b in content if b.get("type") == "text")
    else:
        return None
    text = text.strip()
    return None if not text or NOISE.match(text) else text


def records(path):
    with open(path) as f:
        for line in f:
            try:
                yield json.loads(line)
            except json.JSONDecodeError:
                continue


def scan_session(path, since, gates, overrides):
    ticket = re.sub(r"^.*worktrees-app-([a-z]+-\d+).*$", r"\1", path).upper()
    first = None
    plan_seen = plan_done = False
    awaiting_go = False
    review_cmd = review_posted = False
    pushes = {}
    for r in records(path):
        ts = r.get("timestamp")
        if not ts:
            continue
        when = datetime.fromisoformat(ts.replace("Z", "+00:00"))
        first = first or when
        if r.get("type") == "assistant":
            for b in (r.get("message") or {}).get("content") or []:
                if b.get("type") == "text" and 'Say "go"' in b.get("text", ""):
                    awaiting_go = True
                if b.get("type") != "tool_use":
                    continue
                args = b.get("input") or {}
                file_path = args.get("file_path", "")
                if b.get("name") in ("Write", "Edit") and PLAN.search(file_path) and not BEFORE_AFTER.search(file_path):
                    plan_seen = True
                cmd = args.get("command", "")
                if b.get("name") == "Bash" and PUSH.search(cmd):
                    pushes[b["id"]] = when
                if b.get("name") == "Bash" and REVIEW_POST.search(cmd):
                    review_posted = True
        elif r.get("type") == "user":
            content = (r.get("message") or {}).get("content")
            for b in content if isinstance(content, list) else []:
                if b.get("type") == "tool_result" and b.get("tool_use_id") in pushes and when >= since:
                    out = json.dumps(b.get("content"))
                    gates["push"][
                        "rejected" if any(r in out for r in REJECTED) else "blocked" if NEEDS_APPROVAL in out
                        else "failed" if b.get("is_error") else "passed"] += 1
            if "/review-pr" in json.dumps((r.get("message") or {}).get("content"))[:400]:
                review_cmd = True
            text = user_text(r)
            if text is None or r.get("isMeta"):
                continue
            if plan_seen and not plan_done:
                plan_done = True
                if when >= since:
                    ok = bool(ACCEPT.match(text))
                    gates["plan"]["passed" if ok else "overridden"] += 1
                    ok or overrides.append((when, ticket, "plan", text))
            elif awaiting_go:
                awaiting_go = False
                if when >= since:
                    ok = text.lower().strip(" .!") in ("go", "post")
                    gates["address"]["passed" if ok else "overridden"] += 1
                    ok or overrides.append((when, ticket, "address", text))
    if review_cmd and first and first >= since:
        gates["review"]["posted" if review_posted else "drafted only"] += 1


def watch_actions(since):
    """What the watch did, from greed's event feed."""
    kinds = [("review started", "reviews started"), ("→ eval", "evals started"), ("babysit", "babysits"),
             ("rebased", "plain rebases"), ("merged, removed", "worktrees removed"), ("triaged", "triages"),
             ("failed", "failures")]
    counts = Counter()
    for e in db.q("SELECT text FROM events WHERE at >= ?", since.timestamp()):
        for needle, kind in kinds:
            if needle in e["text"]:
                counts[kind] += 1
                break
    return counts


def approvals(since):
    """Permission prompts answered from greed, per tool: allowed untouched, or denied."""
    out = {}
    for r in db.q("SELECT tool, allow, answer FROM asks WHERE decided = 1 AND at >= ? AND tool != 'AskUserQuestion'", since.timestamp()):
        c = out.setdefault(r["tool"], Counter())
        c["allowed" if r["allow"] else "pane" if r["answer"] == "__pane__" else "denied"] += 1
    return out


def telemetry(since):
    """Claude Code's own metrics for the sessions greed started, by run kind."""
    rows = db.q("SELECT m.name, sum(m.value) v, coalesce(r.kind, 'interactive') kind FROM metrics m "
                "LEFT JOIN (SELECT DISTINCT session, kind FROM runs) r ON r.session = m.session "
                "WHERE m.at >= ? GROUP BY m.name, kind", since.timestamp())
    out = {}
    for r in rows:
        out.setdefault(r["kind"], {})[r["name"].removeprefix("claude_code.")] = r["v"]
    return out


def text(html):
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&").strip()


def reviewer_group(cell):
    """The checklist's reviewer column is free text; what matters is whose findings they are."""
    if cell is None or re.fullmatch(r"[A-Z]+\d+", cell):
        return "unattributed"
    if "claude[bot]" in cell or "review" in cell:
        return "claude[bot] (CI)"
    if "local" in cell or "/code-review" in cell:
        return "local review"
    return "humans"


def checklist(html):
    """The assessment's checklist table, read by its header names, which vary between runs."""
    for table in re.findall(r"<table.*?</table>", html, re.S):
        trs = re.findall(r"<tr.*?</tr>", table, re.S)
        cells = lambda tr: [text(c) for c in re.findall(r"<t[hd][^>]*>(.*?)</t[hd]>", tr, re.S)]
        head = [h.lower() for h in cells(trs[0])] if trs else []
        col = lambda *words: next((i for i, h in enumerate(head) if any(w in h for w in words)), None)
        verdict = col("verdict")
        if verdict is None:
            continue
        fid, who, said, where = col("id") or 0, col("reviewer", "author", "source", "who"), col("ask", "finding", "summary", "point"), col("file", "where")
        for tr in trs[1:]:
            row = cells(tr)
            at = lambda i: row[i] if i is not None and i < len(row) else None
            m = re.match(r"([A-Z]+\d+)\b", at(fid) or "")
            if m and at(verdict):
                yield m[1], at(verdict).lower(), at(who), at(said) or "", at(where) or ""


CODE_REVIEWS = [str(config.STATE / "assessments/*-code-review-*.json"),
                str(config.WORKTREES / "*/reviews/*-code-review-*.json")]


def code_review_trial(since) -> Counter:
    """How /code-review's findings scored against our own review: overlap, new or noise."""
    files = {}
    for pattern in CODE_REVIEWS:
        for path in glob.glob(pattern):
            files.setdefault(os.path.basename(path), path)
    out, prs = Counter(), set()
    for name, path in files.items():
        # A re-review of the same PR is written as code-review-r2-<date>, -r3-, and so on.
        m = re.search(r"^(.*)-code-review-(?:r\d+-)?(\d{4}-\d\d-\d\d)\.json$", name)
        if not m or datetime.strptime(m[2], "%Y-%m-%d").replace(tzinfo=timezone.utc) < since:
            continue
        out["runs"] += 1
        prs.add(m[1])
        with open(path) as f:
            for finding in json.load(f):
                out[finding.get("verdict", "other")] += 1
    if prs:
        out["prs"] = len(prs)
    return out


def findings(since):
    """Every assessed review finding; a later assessment of the same PR wins for a finding id."""
    files = {}
    for pattern in ASSESSMENTS:
        for path in glob.glob(pattern):
            files.setdefault(os.path.basename(path), path)
    latest = {}
    for name in sorted(files, key=lambda n: re.sub(r"^.*-assessment-", "", n)):
        m = re.search(r"pr(\d+)-assessment-(\d{4}-\d\d-\d\d)", name)
        if not m or datetime.strptime(m[2], "%Y-%m-%d").replace(tzinfo=timezone.utc) < since:
            continue
        with open(files[name], errors="replace") as f:
            html = f.read()
        for fid, verdict, who, said, where in checklist(html):
            latest[(m[1], fid)] = {"pr": m[1], "id": fid, "reviewer": reviewer_group(who), "path": where, "said": said[:200],
                                   "verdict": next((v for v in VERDICTS if verdict.startswith(v)), "other")}
    return list(latest.values())


def reverts(days):
    out = subprocess.run(["git", "-C", REPO, "log", "origin/main", f"--since={days} days ago", "-i",
                          "--grep=^revert", "--format=%cs %s"], capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line]


def gh_json(*args):
    out = subprocess.run(["gh", *args], cwd=REPO, capture_output=True, text=True)
    if out.returncode:
        raise RuntimeError(f"gh {' '.join(args)}: {out.stderr.strip()}")
    return json.loads(out.stdout)


def pr_rework(pr):
    """What one merged PR cost after it was opened. Commits are dated by authoring, which a rebase keeps."""
    parse = lambda ts: datetime.fromisoformat(ts.replace("Z", "+00:00"))
    reviews = sorted(parse(r["submittedAt"]) for r in pr["reviews"] if r.get("submittedAt"))
    commits = gh_json("pr", "view", str(pr["number"]), "--json", "commits")["commits"]
    runs = gh_json("run", "list", "--branch", pr["headRefName"], "-L", "100", "--json", "conclusion")
    return {
        "hours_to_merge": (parse(pr["mergedAt"]) - parse(pr["createdAt"])).total_seconds() / 3600,
        "commits_after_review": sum(parse(c["authoredDate"]) > reviews[0] for c in commits) if reviews else 0,
        "review_comments": gh_json("api", f"repos/{{owner}}/{{repo}}/pulls/{pr['number']}")["review_comments"],
        "red_ci_runs": sum(r["conclusion"] == "failure" for r in runs),
    }


def rework(since):
    prs = gh_json("pr", "list", "--author", "@me", "--state", "merged", "--search", f"merged:>={since:%Y-%m-%d}",
                  "-L", "200", "--json", "number,createdAt,mergedAt,headRefName,reviews")
    with ThreadPoolExecutor(8) as pool:
        rows = list(pool.map(pr_rework, prs))
    if not rows:
        return {"prs": 0}
    return {"prs": len(rows), **{k: round(median(r[k] for r in rows), 1) for k in rows[0]}}


def friction(since):
    """Per-session friction as /insights recorded it, grouped by the command that opened the session.
    Only /insights refreshes this data, and it classifies friction for a subset of the sessions."""
    facets = {}
    for path in glob.glob(f"{USAGE_DATA}/facets/*.json"):
        with open(path) as f:
            facet = json.load(f)
        facets[facet["session_id"]] = facet
    groups, newest = {}, None
    for path in glob.glob(f"{USAGE_DATA}/session-meta/*.json"):
        with open(path) as f:
            meta = json.load(f)
        started = datetime.fromisoformat(meta["start_time"].replace("Z", "+00:00"))
        newest = max(newest or started, started)
        if started < since:
            continue
        prompt = meta.get("first_prompt") or ""
        g = groups.setdefault(prompt.split()[0] if prompt.startswith("/") else "ad hoc", Counter())
        g["sessions"] += 1
        g["interruptions"] += meta.get("user_interruptions", 0)
        g["tool_errors"] += meta.get("tool_errors", 0)
        facet = facets.get(meta["session_id"])
        if facet:
            g["classified"] += 1
            g["friction"] += sum(facet.get("friction_counts", {}).values())
            g["achieved"] += facet.get("outcome") in ("fully_achieved", "mostly_achieved")
    return {name: dict(g) for name, g in groups.items()}, newest


def record(row):
    """One row per ISO week: a second snapshot in the same week replaces the first."""
    week = lambda day: datetime.fromisoformat(day).isocalendar()[:2]
    rows = []
    if os.path.exists(SNAPSHOTS):
        with open(SNAPSHOTS) as f:
            rows = [json.loads(line) for line in f if line.strip()]
    if rows and week(rows[-1]["date"]) == week(row["date"]):
        rows.pop()
    os.makedirs(os.path.dirname(SNAPSHOTS), exist_ok=True)
    with open(SNAPSHOTS, "w") as f:
        f.writelines(json.dumps(r) + "\n" for r in rows + [row])


DRAFT_PROMPT = """Read {findings}: review findings from different PRs on this repo, one per line (PR, id,
verdict, reviewer, file, what was said). Find the ones that describe the same kind of mistake, or the same
false alarm, in at least two different PRs. For each, draft the durable fix so it never needs a review comment
again, preferring the most deterministic one that fits: an oxlint rule (frontend/.oxlintrc.json),
a backend test that fails on the pattern (ArchUnit-style), a better API that makes the mistake impossible, and
only then a docs line, or a ~/Documents/greed/claude/false-positives.md entry for repeated false alarms. Show
the exact config or code. Write it all to {out} as a short markdown list, newest PRs first; change no other
file. If nothing repeats, write "no repeats"."""


REFLECT_PROMPT = """Read {messages}: every message I typed to Claude in the last 7 days, one per line
(time | session | text). Find the corrections I made at least twice: the same kind of mistake pointed out
again, the same follow-up asked again ("terser", "tested?", "readiness?"), the same rule restated. For each,
draft the fix that makes the correction unnecessary, preferring structure over words: a greed check or
default, a hook, a script, a step in an existing command, and only then a sharper line with an example of
the failure. Edits target only my private files: ~/.claude/CLAUDE.md, ~/Documents/greed/claude/skills/,
~/.claude/skills/, ~/Documents/greed/src/. Show each as the exact diff, with the count and two quotes as
evidence. Write it all to {out}; change no other file. If nothing repeats, write "no repeats"."""


def my_messages(since: float) -> list[str]:
    """What I typed, not tool results, reminders or compaction summaries."""
    out = []
    for path in glob.glob(f"{PROJECTS}/*/*.jsonl"):
        if os.path.getmtime(path) < since:
            continue
        with open(path, errors="ignore") as f:
            lines = [line for line in f if '"type":"user"' in line]
        for line in lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            text = (e.get("message") or {}).get("content")
            if isinstance(text, list):
                text = " ".join(x.get("text", "") for x in text if x.get("type") == "text")
            if e.get("isSidechain") or e.get("isMeta") or not isinstance(text, str) or not text.strip() or \
                    text.startswith(("<", "This session is being continued", "Caveat:")) or e.get("timestamp", "") < \
                    datetime.fromtimestamp(since, timezone.utc).isoformat():
                continue
            text = re.sub(r"<pasted_content.*?</pasted_content>", "[paste]", text, flags=re.S)
            out.append(f"{e['timestamp'][:16]} | {e.get('sessionId', '')[:6]} | {' '.join(text.split())[:400]}")
    return sorted(out)


def weekly_repeats(log) -> None:
    """Once per ISO week, on a weekday in work hours: recurring review findings become drafted
    checks, for me to turn into lint rules, tests or docs."""
    now = time.localtime()
    week = time.strftime("%G-W%V")
    if now.tm_wday > 4 or not 9 <= now.tm_hour < 18 or db.get("repeats_week") == week:
        return
    db.put("repeats_week", week)
    folder = config.STATE / "repeats"
    folder.mkdir(exist_ok=True)
    msgs, reflected = folder / f"{week}-messages.txt", folder / f"{week}-reflect.md"
    msgs.write_text("\n".join(my_messages(time.time() - 7 * 86400)))
    agent.start("reflect", REPO, "reflect", [agent.step(REFLECT_PROMPT.format(messages=msgs, out=reflected))], persist=False)
    db.event("", f"reflect: drafting fixes for my repeated corrections → {reflected}")
    found = findings(datetime.now(timezone.utc) - timedelta(days=30))
    if len({f["pr"] for f in found}) < 2:
        return
    src, out = folder / f"{week}-findings.txt", folder / f"{week}.md"
    src.write_text("\n".join(f"#{f['pr']} {f['id']} [{f['verdict']}] {f['reviewer']} {f['path']}: {f['said']}" for f in found))
    agent.start("repeats", REPO, "repeats", [agent.step(DRAFT_PROMPT.format(findings=src, out=out))], persist=False)
    db.event("", f"repeats: drafting checks → {out}")
    log("repeats draft started")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="greed stats")
    ap.add_argument("--days", type=int, default=30)
    ap.add_argument("-v", "--verbose", action="store_true", help="list every override")
    ap.add_argument("--repeats", action="store_true", help="ask Claude which findings recur across PRs")
    ap.add_argument("--snapshot", action="store_true", help=f"record this week's numbers in {SNAPSHOTS}")
    a = ap.parse_args(argv)
    since = datetime.now(timezone.utc) - timedelta(days=a.days)
    found = findings(since)
    if a.repeats:
        if len({f["pr"] for f in found}) < 2:
            print(f"findings from fewer than two PRs in the last {a.days} days — nothing to compare")
            return
        lines = "\n".join(f"#{f['pr']} {f['id']} [{f['verdict']}] {f['reviewer']} {f['path']}: {f['said']}" for f in found)
        subprocess.run(["claude", "-p", "--no-session-persistence", REPEATS_PROMPT], input=lines, text=True)
        return

    gates = {g: Counter() for g in ("plan", "address", "push", "review")}
    overrides = []
    for path in glob.glob(f"{PROJECTS}/-Users-*-herdr-worktrees-app-*/*.jsonl"):
        if os.path.getmtime(path) >= since.timestamp():
            scan_session(path, since, gates, overrides)

    print(f"last {a.days} days\n")
    labels = {"plan": "plan approval", "address": "address-review go", "push": "push approval", "review": "review-pr"}
    for gate, counts in gates.items():
        total = sum(counts.values())
        if not total:
            print(f"  {labels[gate]:<18} no data")
            continue
        if gate == "review":
            print(f"  {labels[gate]:<18} {counts['posted']} of {total} runs posted, the rest had nothing worth posting or were dropped")
            continue
        passed = counts["passed"]
        detail = ", ".join(f"{v} {k}" for k, v in counts.most_common())
        thin = " — too few to judge" if total < MIN_SAMPLES else ""
        print(f"  {labels[gate]:<18} {passed}/{total} untouched ({100 * passed // total}%) — {detail}{thin}")

    by_reviewer = {}
    for f in found:
        by_reviewer.setdefault(f["reviewer"], Counter())[f["verdict"]] += 1
    for reviewer, counts in sorted(by_reviewer.items(), key=lambda kv: -sum(kv[1].values())):
        total = sum(counts.values())
        detail = ", ".join(f"{v} {k}" for k, v in counts.most_common())
        thin = " — too few to judge" if total < MIN_SAMPLES else ""
        print(f"  {reviewer:<18} {counts['push back']}/{total} findings pushed back ({100 * counts['push back'] // total}%) — {detail}{thin}")

    for tool, counts in sorted(approvals(since).items(), key=lambda kv: -sum(kv[1].values())):
        total = sum(counts.values())
        thin = " — too few to judge" if total < MIN_SAMPLES else ""
        print(f"  allow {tool:<12} {counts['allowed']}/{total} allowed — " + ", ".join(f"{v} {k}" for k, v in counts.most_common()) + thin)

    trial = code_review_trial(since)
    if trial:
        found_n = sum(v for k, v in trial.items() if k not in ("runs", "prs"))
        print(f"  /code-review trial  {trial['runs']} runs on {trial['prs']} PRs, {found_n} findings — {trial['new']} new and real, "
              f"{trial['overlap']} already in our review, {trial['noise']} noise")

    actions = watch_actions(since)
    if actions:
        print("\n  watch: " + ", ".join(f"{v} {k}" for k, v in actions.most_common()))
    tel = telemetry(since)
    if tel:
        print("\n  telemetry (Claude Code metrics, by run kind):")
        for kind, m in sorted(tel.items(), key=lambda kv: -kv[1].get("cost.usage", 0)):
            print(f"    {kind:<12} ${m.get('cost.usage', 0):.2f}, {int(m.get('token.usage', 0)) // 1000}k tokens, "
                  f"{int(m.get('lines_of_code.count', 0))} lines, {int(m.get('commit.count', 0))} commits, "
                  f"{int(m.get('pull_request.count', 0))} PRs, {m.get('active_time.total', 0) / 3600:.1f}h active")
    rv = reverts(a.days)
    print(f"  reverts on main: {len(rv)}" + "".join(f"\n    {line}" for line in rv))

    reworked = rework(since)
    if reworked["prs"]:
        print(f"\n  rework, median of {reworked['prs']} merged PRs: {reworked['hours_to_merge']}h to merge, "
              f"{reworked['commits_after_review']} commits after first review, "
              f"{reworked['review_comments']} review comments, {reworked['red_ci_runs']} red CI runs")
    else:
        print("\n  rework: no merged PRs")

    groups, newest = friction(since)
    if newest is None:
        print("  friction: no /insights data — run /insights")
    else:
        stale = " — stale, run /insights" if datetime.now(timezone.utc) - newest > timedelta(days=7) else ""
        print(f"\n  friction per session, from /insights (newest session {newest:%m-%d}{stale}):")
        for name, g in sorted(groups.items(), key=lambda kv: -kv[1]["sessions"]):
            n, classified = g["sessions"], g.get("classified", 0)
            rated = (f", {g.get('friction', 0) / classified:.1f} friction points, {g.get('achieved', 0)}/{classified} achieved"
                     if classified else "")
            print(f"    {name:<22} {n:>3} sessions — {g.get('interruptions', 0) / n:.1f} interruptions, "
                  f"{g.get('tool_errors', 0) / n:.1f} tool errors{rated}")

    if a.snapshot:
        record({"date": f"{datetime.now():%Y-%m-%d}", "days": a.days, "gates": {g: dict(c) for g, c in gates.items()},
                "reviewers": {r: dict(c) for r, c in by_reviewer.items()}, "watch": dict(actions), "telemetry": tel,
                "reverts": len(rv), "rework": reworked, "friction": groups})
        print(f"\n  recorded in {SNAPSHOTS}")

    if overrides:
        shown = sorted(overrides) if a.verbose else sorted(overrides)[-5:]
        print(f"\n  {'overrides' if a.verbose else 'latest overrides (-v for all)'}:")
        for when, ticket, gate, text in shown:
            print(f"    {when:%m-%d} {ticket:<8} {gate:<8} {text.replace(chr(10), ' ')[:90]}")


