"""The rules. Each poll reads cheap facts and starts Claude only where a PR or a ticket needs it:

  someone else's PR, my review due, CI settled    → /review-pr + /review-eval in its worktree
  my PR (draft too) conflicting, or red CI        → /babysit-pr in its worktree; the push asks me
  my PR with feedback not yet assessed             → /review-eval + /address-review, 3 rounds at most
  my PR approved and behind its base               → rebase and push, Claude only on conflict
  a worktree whose PR merged                        → removed, unless it holds work the merge does not
  my PR out of draft with a reviewer                → its ticket to Ready for review
  my ticket selected for development, no branch     → listed in the pane with an implement button

Each trigger fires once per state, recorded in the handled table. dry=True logs decisions and acts on none."""
import time

from . import agent, config, db, github, hooks, panes, sh, stack, worktree


class Poll:
    def __init__(self, dry: bool = False, log=print):
        self.dry, self.log = dry, log
        self.dispatched = self.acted = 0

    def would(self, key: str, what: str) -> bool:
        """In a dry run, logs what would happen and says to skip it."""
        if self.dry:
            self.log(f"dry-run {key} {what}")
            self.acted += 1
        return self.dry

    def did(self, key: str, text: str, detail: str = "") -> None:
        self.acted += 1
        db.event(key, text, detail)

    def dispatch(self, key: str, mode: str, steps: list[dict]) -> bool:
        """One session per worktree: a later round resumes the session already there, and waits while
        it is busy. A worktree that does not exist yet is created from the ticket's branch."""
        try:
            tree, _ = worktree.create(key, review=True)
        except SystemExit as e:
            db.event(key, "no worktree", str(e))
            return False
        live = panes.claude_in(tree)
        if agent.busy(tree) or (live and live.get("agent_status") in ("working", "blocked")):
            return False
        agent.start(key, tree, mode, steps)
        self.dispatched += 1
        return True

    def run(self) -> None:
        facts = github.fetch()
        login, prs, fb = facts["me"], facts["prs"], facts["feedback"]
        sh.run("git", "-C", config.REPO, "fetch", "--quiet", "origin", check=False, timeout=120)
        self.fast_forward_main()
        limited = agent.Runner(self.log).limited_until()
        trees = {w["branch"]: w["path"] for w in panes.linked()}
        if limited:
            if not db.handled(f"limit:{int(limited)}"):
                db.mark(f"limit:{int(limited)}")
                db.event("", f"usage limit: paused until {time.strftime('%H:%M', time.localtime(limited))}")
        else:
            for pr in prs:
                if self.dispatched >= config.WATCH_MAX:
                    break
                self.pr_rules(pr, login, fb, trees)
        self.merged_cleanup(prs, login, trees)
        if config.JIRA:
            self.jira_review(prs, login)
            if not limited:
                self.selected_tickets()
        if not self.acted:
            self.log(f"nothing to do ({len(prs)} open PRs)")

    def fast_forward_main(self) -> None:
        """The main checkout follows origin/main only where that cannot surprise me: on main, nothing
        uncommitted, a pure fast-forward, and not served, since a running backend keeps the old code."""
        r = config.REPO
        if sh.git(r, "branch", "--show-current") != "main" or sh.git(r, "status", "--porcelain", "--untracked-files=no"):
            return
        if int(sh.git(r, "rev-list", "--count", "main..origin/main")) == 0 or stack.main_served():
            return
        if self.would("main", "would fast-forward to origin/main"):
            return
        if sh.ok("git", "-C", r, "merge", "--ff-only", "--quiet", "origin/main"):
            self.did("main", "main pulled")

    def pr_rules(self, pr: dict, login: str, fb: dict, trees: dict) -> None:
        n, branch, head = pr["number"], pr["headRefName"], pr["headRefOid"]
        key, title, c = github.ticket(branch), pr["title"][:60], github.ci(pr)
        if pr["isDraft"] and not github.mine(pr, login):
            return
        if not key:
            if not db.handled(f"nokey:{n}"):
                if not self.dry:
                    db.mark(f"nokey:{n}")
                self.did(f"#{n}", "branch names no ticket, skipped", title)
            return
        if not github.mine(pr, login):
            if not github.review_due(pr, login) or c == "pending" or db.handled(f"review:{n}:{head}"):
                return
            # An author mid-push would get a full review per commit; wait until they signal they are done.
            try:
                signals = github.ready_signals(n)
            except (sh.CommandError, KeyError, TypeError) as e:
                self.log(f"#{n}: no ready signals ({e}); going by the quiet period")
                signals = []
            if github.review_wait(pr, login, signals, time.time()) > 0:
                return
            if self.would(key, f"#{n} would get /review-pr + /review-eval"):
                return
            if self.dispatch(key, "review-eval", agent.chain("review-eval", key, pr=str(n))):
                db.mark(f"review:{n}:{head}")
                self.did(key, "review started", f"#{n} {title}")
            return

        tree = trees.get(branch)
        ready = bool(tree) and not sh.git(tree, "status", "--porcelain", check=False) and \
            sh.git(tree, "rev-parse", "HEAD", check=False) == head and not agent.busy(tree) and not hooks.busy(key) and \
            not ((live := panes.claude_in(tree)) and live.get("agent_status") in ("working", "blocked"))

        if pr.get("mergeable") == "CONFLICTING" or c == "failed":
            reason = "conflicts" if pr.get("mergeable") == "CONFLICTING" else "ci"
            id = f"{reason}:{n}:{head}"
            if db.handled(id):
                return
            if not tree:
                if not self.dry:
                    db.mark(id)
                self.did(key, f"{reason}, no worktree", f"#{n}: greed {key}")
                return
            if not ready:
                self.dry and self.log(f"dry-run #{n} {reason}, waiting: {key} is dirty, busy, or not at the PR head")
                return
            if self.would(key, f"#{n} would get /babysit-pr {reason}"):
                return
            if not still_open(n):
                return
            if self.dispatch(key, "babysit", agent.chain("babysit", key, pr=str(n), reason=reason)):
                db.mark(id)
                self.did(key, f"{'conflicts' if reason == 'conflicts' else 'red CI'} → babysit", f"#{n}")
            return

        # A draft still goes stale against its base; feedback rounds and auto-rebase wait until it's ready.
        if pr["isDraft"]:
            return

        if n in fb:
            # A reviewer's comments land one at a time, so a round starts after two quiet minutes.
            if time.time() - fb[n]["at"] < config.FEEDBACK_QUIET:
                return
            id = f"eval:{n}:{fb[n]['id']}"
            if not db.handled(id):
                # Each bot round finds a few more old issues, not new ones; after three the PR is mine to rethink.
                if db.count_handled(f"eval:{n}:") >= config.EVAL_ROUNDS:
                    if self.would(key, f"#{n} new feedback after {config.EVAL_ROUNDS} rounds, would leave it for me"):
                        return
                    db.mark(id)
                    self.did(key, "feedback, left for you", f"#{n} after {config.EVAL_ROUNDS} review rounds")
                    return
                if self.would(key, f"#{n} would get /review-eval + /address-review"):
                    return
                if self.dispatch(key, "eval", agent.chain("eval", key, pr=str(n))):
                    db.mark(id)
                    self.did(key, "feedback → eval", f"#{n}")
                return

        if pr.get("reviewDecision") == "APPROVED" and ready and \
                not sh.ok("git", "-C", tree, "merge-base", "--is-ancestor", f"origin/{pr['baseRefName']}", "HEAD"):
            base = pr["baseRefName"]
            id = f"rebase:{n}:{head}:{sh.git(config.REPO, 'rev-parse', f'origin/{base}')}"
            if db.handled(id) or self.would(key, f"#{n} approved and behind {base}, would rebase and push") or \
                    not still_open(n):
                return
            db.mark(id)
            worktree.snapshot_before(tree, key, "rebase")
            if rebase_onto_base(tree, key, base):
                if sh.ok("git", "-C", tree, "push", "--quiet", "--force-with-lease", "origin", branch):
                    self.did(key, "approved, rebased", f"#{n} onto {base}")
                else:
                    self.did(key, "push rejected after rebase", f"#{n}: check {tree}")
            else:
                sh.git(tree, "rebase", "--abort", check=False)
                if self.dispatch(key, "babysit", agent.chain("babysit", key, pr=str(n), reason="conflicts")):
                    self.did(key, "rebase conflicts → babysit", f"#{n}")
                else:
                    self.did(key, "rebase conflicts, retrying", f"#{n}: {key} busy, retried when {base} moves")

    def merged_cleanup(self, prs: list[dict], login: str, trees: dict) -> None:
        """A merged PR's worktree goes the way greed rm takes it by hand, but only when nothing in it would
        be lost: clean, nothing past the merged head, no agent mid-turn."""
        open_branches = {p["headRefName"] for p in prs}
        for branch, tree in trees.items():
            if branch in open_branches:
                continue
            # Asked per branch: a merge older than the last few dozen would never match a shared list.
            hits = sh.gh("pr", "list", "--state", "merged", "--head", branch, "--json",
                         "number,headRefName,headRefOid,mergedAt,author")
            if not hits:
                continue
            pr = max(hits, key=lambda p: p["mergedAt"])
            n, key = pr["number"], github.ticket(branch)
            live = panes.claude_in(tree)
            # A head pushed after this checkout isn't local yet, and a missing commit would read as newer work.
            sh.run("git", "-C", tree, "fetch", "-q", "origin", pr["headRefOid"], check=False)
            if sh.git(tree, "status", "--porcelain", check=False) or agent.busy(tree) or \
                    (live and live.get("agent_status") in ("working", "blocked")) or \
                    not sh.ok("git", "-C", tree, "merge-base", "--is-ancestor", "HEAD", pr["headRefOid"]):
                if not db.handled(f"keep:{n}"):
                    if not self.dry:
                        db.mark(f"keep:{n}")
                    self.did(key, "merged, kept (work left)", f"#{n}: uncommitted work, newer commits, or a busy agent")
                continue
            if self.would(key, f"#{n} merged, would remove"):
                continue
            # What GitHub's "Delete branch" button does after a merge, for my PRs only.
            if pr["author"]["login"] == login:
                sh.run("gh", "api", "-X", "DELETE", f"repos/{github.slug()}/git/refs/heads/{branch}", check=False)
            try:
                worktree.remove(key, say=self.log)
                self.did(key, "merged, removed", f"#{n}")
            except (SystemExit, sh.CommandError, OSError) as e:
                self.did(key, "merged, remove failed", str(e))

    def jira_review(self, prs: list[dict], login: str) -> None:
        """My PR out of draft with a reviewer puts its ticket in review; only from In Progress, so a ticket
        someone parked elsewhere stays put; once per PR."""
        for pr in prs:
            key = github.ticket(pr["headRefName"])
            if pr["author"]["login"] != login or pr["isDraft"] or not github.reviewers(pr) or \
                    not key or not key.startswith(config.JIRA_PROJECT + "-"):
                continue
            id = f"jira-review:{pr['number']}"
            if db.handled(id):
                continue
            try:
                status = sh.acli("view", key, "--fields", "status")["fields"]["status"]["name"]
            except (sh.CommandError, ValueError, KeyError, TypeError):
                continue
            if status != config.JIRA_IN_PROGRESS or self.would(key, "would move to Ready for review"):
                continue
            if sh.ok("acli", "jira", "workitem", "transition", "--key", key, "--status", config.JIRA_REVIEW, "--yes"):
                db.mark(id)
                self.did(key, "jira → ready for review", f"#{pr['number']}")

    def selected_tickets(self) -> None:
        """My tickets selected for development with no branch yet, kept for the pane's implement buttons.
        Nothing starts from this list: I pick."""
        try:
            tickets = sh.acli("search", "--jql", f'project = {config.JIRA_PROJECT} AND assignee = currentUser() '
                                                 f'AND status = "{config.JIRA_SELECTED}"', "--fields", "key,summary", "--limit", "20")
        except (sh.CommandError, ValueError) as e:
            db.put("jira_error", str(e)[-200:])
            return
        db.drop("jira_error")
        remote = sh.git(config.REPO, "ls-remote", "--heads", "origin", check=False)
        listed = []
        for t in tickets:
            key, summary = t["key"], t["fields"]["summary"]
            if panes.worktree_for(key) or f"refs/heads/{key}-" in remote:
                continue
            listed.append(key)
            db.run("INSERT INTO triage (key, summary, at) VALUES (?, ?, ?) ON CONFLICT(key) DO UPDATE SET summary = excluded.summary",
                   key, summary, time.time())
        if not self.dry:
            db.run(f"UPDATE triage SET listed = (key IN ({','.join('?' * len(listed))}))", *listed)


def still_open(n: int) -> bool:
    """The poll's PR list can be a minute old; a PR merged since must not be rebased, pushed (which would
    bring back its deleted branch) or babysat."""
    return sh.gh("pr", "view", str(n), "--json", "state").get("state") == "OPEN"


def parent_boundary(log: list[tuple[str, str]], key: str) -> str | None:
    """A stacked branch carries its parent's commits, which stop matching once the parent is rebased or
    squash-merged. Given origin/base..HEAD newest first as (sha, subject), returns the newest commit of
    another ticket (None when there is none). Raises unless the history is this ticket's commits on top
    of other tickets' ones: cutting anywhere else could drop work."""
    import re
    seen = None
    for sha, subject in log:
        s = subject.upper()
        own = re.search(re.escape(key.upper()) + r"([^0-9]|$)", s) is not None
        other = not own and re.search(r"[A-Z]+-[0-9]+", s) is not None
        if (own and seen) or (not own and not other):
            raise ValueError("history is not this ticket's commits on top of other tickets'")
        if other and not seen:
            seen = sha
    return seen


def rebase_onto_base(tree: str, key: str, base: str) -> bool:
    log = [tuple(l.split("\t", 1)) for l in sh.git(tree, "log", "--format=%H%x09%s", f"origin/{base}..HEAD").splitlines() if l]
    try:
        boundary = parent_boundary(log, key)
    except ValueError:
        return False
    worktree.restore_settings(tree)
    args = ["rebase", "--quiet", "--onto", f"origin/{base}", boundary] if boundary else ["rebase", "--quiet", f"origin/{base}"]
    return sh.ok("git", "-C", tree, *args)
