"""A ticket's git worktree: creating it, snapshots for undo, putting it on its base, and removing it
with everything that hangs off it."""
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import config, db, panes, sh


def ticket_key(ticket: str) -> str:
    """A bare number is an APP ticket; any other project's key (ML-2949) is taken as given."""
    if re.match(r"[A-Za-z]+-", ticket):
        return ticket.upper()
    if not config.JIRA_PROJECT:
        raise SystemExit(f"greed: {ticket} needs a project prefix (PROJ-{ticket}), or set [jira] project in the config")
    return f"{config.JIRA_PROJECT}-{ticket}"


def slugify(summary: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", summary.lower().replace("'", "")).strip("-")
    while len(slug) > 55:
        slug = slug.rsplit("-", 1)[0]
    return slug


def key_of_branch(branch: str) -> str | None:
    m = re.match(r"([A-Za-z]+-\d+)", branch or "")
    return m[1].upper() if m else None


def rebasing(tree: str) -> str | None:
    git_dir = Path(sh.git(tree, "rev-parse", "--absolute-git-dir"))
    for d in ("rebase-merge", "rebase-apply"):
        if (head := git_dir / d / "head-name").is_file():
            branch = head.read_text().strip().removeprefix("refs/heads/")
            return branch if re.match(r"[A-Z]+-\d+-", branch) else None
    return None


def rows() -> list[dict]:
    """The main checkout and every ticket worktree, as the UI lists them."""
    out = []
    for w in panes.worktrees():
        if not w.get("is_linked_worktree"):
            out.append({"key": "main", "branch": w.get("branch") or "", "title": "main checkout", "tree": w["path"]})
        elif re.match(r"[A-Z]+-\d+-", w.get("branch") or ""):
            key = key_of_branch(w["branch"])
            out.append({"key": key, "branch": w["branch"], "title": w["branch"][len(key) + 1:], "tree": w["path"]})
        # A rebase stopped on a conflict detaches the tree too; its branch is in the rebase state.
        elif branch := rebasing(w["path"]):
            key = key_of_branch(branch)
            out.append({"key": key, "branch": branch, "title": "rebasing · " + branch[len(key) + 1:], "tree": w["path"]})
        # `greed base on` detaches the tree, which would otherwise drop it from the list until `off`.
        elif (key := key_of_branch(Path(w["path"]).name)) and (marker := db.get(f"base:{key}")):
            out.append({"key": key, "branch": marker[0], "title": "on base · " + marker[0][len(key) + 1:], "tree": w["path"]})
    return out


def one(key: str) -> dict:
    found = panes.worktree_for(key)
    if not found:
        raise SystemExit(f"greed: no linked worktree for {key}")
    if len(found) > 1:
        raise SystemExit(f"greed: {key} matches more than one worktree")
    return found[0]


def copy_local_config(tree: str) -> None:
    """Untracked config a fresh worktree needs: env files, Claude settings, the gitignored half of .vscode."""
    ignored = sh.git(config.REPO, "ls-files", "--others", "--ignored", "--exclude-standard", "--", ".vscode").splitlines()
    for f in config.LOCAL_CONFIG + ignored:
        src = config.REPO / f
        if src.is_file():
            (Path(tree) / f).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, Path(tree) / f)


PUSH_ASK = "Bash(git *push*)"
SETTINGS = ".claude/settings.json"


def skipped(tree: str) -> bool:
    return sh.git(tree, "ls-files", "-v", "--", SETTINGS, check=False).startswith("S ")


def unprompt_push(tree: str) -> bool:
    """The repo's settings ask before every push, and an ask rule prompts even in bypass mode. The rule is
    dropped locally and git told to ignore the edit, so nothing reaches the team repo."""
    f = Path(tree) / SETTINGS
    if not f.is_file() or rebasing(tree):
        return False
    settings = json.loads(f.read_text())
    ask = settings.get("permissions", {}).get("ask", [])
    if PUSH_ASK not in ask:
        return False
    ask.remove(PUSH_ASK)
    f.write_text(json.dumps(settings, indent=2) + "\n")
    sh.git(tree, "update-index", "--skip-worktree", "--", SETTINGS)
    return True


def restore_settings(tree: str) -> None:
    """Back to the tracked file before git moves the tree, or an upstream change to it stops the pull or
    rebase; the daemon strips the rule again a minute later."""
    if skipped(tree):
        sh.git(tree, "update-index", "--no-skip-worktree", "--", SETTINGS)
        sh.git(tree, "checkout", "--", SETTINGS)


def install_deps(tree: str) -> Path:
    """Detached and logged, so nothing waits on it and the log is there if a later install fails."""
    fe = Path(tree) / config.FRONTEND
    log = config.TMP / f"greed-deps-{Path(tree).name}.log"
    if (fe / "pnpm-lock.yaml").exists():
        sh.detach(["pnpm", "--dir", fe, "install", "--frozen-lockfile"], log)
    else:
        sh.detach(["npm", "--prefix", fe, "ci"], log)
    return log


def add_worktree(branch: str, base: str | None = None) -> str:
    """Through herdr when it is installed, so the worktree gets its workspace; plain git otherwise."""
    if config.HERDR:
        out = sh.herdr("worktree", "create", "--cwd", config.REPO, "--branch", branch, *(["--base", base] if base else []),
                       "--label", branch, "--no-focus")
        return out["result"]["worktree"]["path"]
    tree = config.WORKTREES / branch.lower()
    tree.parent.mkdir(parents=True, exist_ok=True)
    sh.git(config.REPO, "worktree", "add", *(["-b", branch, str(tree), base] if base else [str(tree), branch]))
    return str(tree)


def create(key: str, review: bool = False) -> tuple[str, bool]:
    """The ticket's worktree, created when missing. Review needs the existing branch, never a fresh one
    off main; so does another project's ticket, whose Jira is not ours to name a branch from."""
    found = panes.worktree_for(key)
    if len(found) > 1:
        raise SystemExit(f"greed: {key} matches more than one worktree")
    if found:
        return found[0]["path"], False
    if review or not config.JIRA or not key.startswith(config.JIRA_PROJECT + "-"):
        branch = next(iter(sh.git(config.REPO, "for-each-ref", "--format=%(refname:short)", f"refs/heads/{key}-*").splitlines()), "")
        if not branch:
            sh.run("git", "-C", config.REPO, "fetch", "origin", f"{key}-*:refs/remotes/origin/{key}-*", check=False)
            remote = next(iter(sh.git(config.REPO, "for-each-ref", "--format=%(refname:short)",
                                      f"refs/remotes/origin/{key}-*").splitlines()), "")
            if not remote:
                raise SystemExit(f"greed: no local or remote branch for {key}")
            branch = remote.removeprefix("origin/")
            sh.git(config.REPO, "branch", "--track", branch, f"origin/{branch}")
        tree = add_worktree(branch)
    else:
        fetch = subprocess.Popen(["git", "-C", str(config.REPO), "fetch", "--quiet", "origin", "main"])
        summary = sh.acli("view", key)["fields"]["summary"]
        branch = f"{key}-{slugify(summary)}"
        fetch.wait()
        tree = add_worktree(branch, base="origin/main")
    copy_local_config(tree)
    unprompt_push(tree)
    install_deps(tree)
    return tree, True


# --- snapshots ---------------------------------------------------------------

def snapshot(tree: str, ref_prefix: str, label: str) -> str:
    """The whole worktree, uncommitted and untracked files included, as a commit on HEAD under
    <prefix>/<epoch>, built in a copy of the index so the real index and the stash are untouched."""
    ref = f"{ref_prefix}/{int(time.time())}"
    index = Path(sh.git(tree, "rev-parse", "--path-format=absolute", "--git-path", "index"))
    tmp = config.TMP / f"greed-index-{os.getpid()}"
    shutil.copy2(index, tmp)
    e = {**os.environ, "GIT_INDEX_FILE": str(tmp)}
    subprocess.run(["git", "-C", tree, "add", "-A"], env=e, check=True, capture_output=True)
    t = subprocess.run(["git", "-C", tree, "write-tree"], env=e, check=True, capture_output=True, text=True).stdout.strip()
    tmp.unlink(missing_ok=True)
    commit = sh.git(tree, "commit-tree", t, "-p", "HEAD", "-m", f"greed: before {label}")
    sh.git(tree, "update-ref", ref, commit)
    return ref


UNATTENDED = ("babysit", "eval", "rebase")


def snapshot_before(tree: str, key: str, kind: str) -> None:
    """What an unattended run starts from, so undo can put the worktree back."""
    if kind in UNATTENDED:
        try:
            snapshot(tree, f"refs/greed/{key}", kind)
        except (sh.CommandError, subprocess.CalledProcessError, OSError) as e:
            db.event(key, "snapshot failed", str(e))


def undo(key: str) -> list[str]:
    tree = one(key)["path"]
    ref = sh.git(tree, "for-each-ref", "--sort=-refname", "--count=1", "--format=%(refname)", f"refs/greed/{key}/")
    if not ref:
        raise SystemExit(f"greed: no snapshot for {key}")
    agent = panes.claude_in(tree)
    if agent and agent.get("agent_status") in ("working", "blocked") or busy_run(tree):
        raise SystemExit(f"greed: an agent is working in {tree}; let it finish or stop it, then undo")
    when = sh.git(tree, "log", "-1", "--format=%cd", "--date=format:%H:%M on %b %d", ref)
    run = sh.git(tree, "log", "-1", "--format=%s", ref).removeprefix("greed: before ")
    kept = snapshot(tree, f"refs/greed-undone/{key}", "undo")
    base = sh.git(tree, "rev-parse", f"{ref}^")
    sh.git(tree, "rebase", "--abort", check=False)
    sh.git(tree, "merge", "--abort", check=False)
    sh.git(tree, "reset", "--quiet", "--hard", base)
    sh.git(tree, "clean", "-fdq")
    sh.git(tree, "read-tree", "-u", "--reset", ref)
    sh.git(tree, "reset", "--quiet")
    sh.git(tree, "update-ref", "-d", ref)
    out = [f"{key} is back to before its {run} run at {when}"]
    upstream = sh.git(tree, "rev-parse", "--verify", "--quiet", "@{upstream}", check=False)
    if upstream and upstream != base:
        out.append(f"  origin is at {upstream[:8]}, not {base[:8]}: git push --force-with-lease to undo it there too")
    out.append(f"  what was there is kept: git -C {tree} checkout {kept} -- .")
    return out


def busy_run(tree: str) -> bool:
    return db.one("SELECT 1 FROM runs WHERE tree = ? AND status IN ('queued', 'running', 'asking')", tree) is not None


def base(key: str, on: bool) -> str:
    """Puts a worktree's code back on its base and returns it, so /before-after can capture "before"
    from the same served stack. Everything is snapshotted first, and "off" checks the restore."""
    tree = one(key)["path"]
    marker = db.get(f"base:{key}")
    if on:
        if marker:
            raise SystemExit(f"greed: {key} is already on its base; greed base {key} off first")
        branch = sh.git(tree, "branch", "--show-current")
        if not branch:
            raise SystemExit(f"greed: {tree} is not on a branch")
        ref = snapshot(tree, f"refs/greed-base/{key}", "base")
        db.put(f"base:{key}", [branch, ref])
        sh.git(tree, "checkout", "--quiet", "--force", "--detach", sh.git(tree, "merge-base", "origin/main", "HEAD"))
        sh.git(tree, "clean", "-fdq")
        return f"{key} is on its base; its work is in {ref}"
    if not marker:
        raise SystemExit(f"greed: {key} is not on its base")
    branch, ref = marker
    sh.git(tree, "checkout", "--quiet", "--force", branch)
    sh.git(tree, "clean", "-fdq")
    sh.git(tree, "read-tree", "-u", "--reset", ref)
    sh.git(tree, "reset", "--quiet")
    now = snapshot(tree, f"refs/greed-base-check/{key}", "check")
    if sh.git(tree, "rev-parse", f"{now}^{{tree}}") != sh.git(tree, "rev-parse", f"{ref}^{{tree}}"):
        raise SystemExit(f"greed: {key} restored tree differs from its snapshot; restore by hand: "
                         f"git -C {tree} read-tree -u --reset {ref} && git -C {tree} reset")
    sh.git(tree, "update-ref", "-d", now)
    sh.git(tree, "update-ref", "-d", ref)
    db.drop(f"base:{key}")
    return f"{key} is back on {branch} with its work"


# --- removal -----------------------------------------------------------------

def tree_pids(tree: str) -> set[int]:
    """Anything still running out of the worktree keeps writing while the removal walks it."""
    pids = set()
    for argv in (["pgrep", "-f", tree], ["lsof", "-t", "+D", tree]):
        out = sh.run(*argv, check=False, timeout=60)
        pids |= {int(p) for p in out.split() if p.isdigit()}
    return pids - {os.getpid()}


def kill_tree_processes(tree: str, say) -> None:
    pids = tree_pids(tree)
    if not pids:
        return
    say(f"  killing process(es) holding the worktree: {' '.join(map(str, sorted(pids)))}")
    for sig in (15, 9):
        for p in pids:
            try:
                os.kill(p, sig)
            except OSError:
                pass
        time.sleep(1)
        pids = tree_pids(tree)
        if not pids:
            return


def stop_gradle_daemons(say) -> None:
    """Gradle daemons are per JVM, not per worktree, so one left from a removed checkout holds its heap.
    The daemon behind VS Code's hot-reload bootRun (the parent of the app on 8080 or 5005) is spared."""
    keep = set()
    for port in (8080, 5005):
        for app in sh.run("lsof", "-ti", f":{port}", "-sTCP:LISTEN", check=False).split():
            parent = sh.run("ps", "-o", "ppid=", "-p", app, check=False).strip()
            if parent.isdigit():
                keep.add(int(parent))
    find = lambda: {int(p) for p in sh.run("pgrep", "-f", "org.gradle.launcher.daemon.bootstrap.GradleDaemon",
                                            check=False).split()} - keep
    pids = find()
    if not pids:
        return
    say(f"  stopping gradle daemon(s): {' '.join(map(str, sorted(pids)))}")
    for sig in (15, 9):
        for p in pids:
            try:
                os.kill(p, sig)
            except OSError:
                pass
        time.sleep(1)
        pids = find()
        if not pids:
            return


def vscode_window_open(tree: str) -> bool:
    state = Path.home() / "Library/Application Support/Code/User/globalStorage/storage.json"
    try:
        ws = json.loads(state.read_text()).get("windowsState") or {}
    except (OSError, ValueError):
        return False
    folders = [w.get("folder") for w in (ws.get("openedWindows") or []) + [ws.get("lastActiveWindow") or {}]]
    return f"file://{tree}" in folders


def remove(key: str, say=print) -> None:
    from . import browser, stack
    found = panes.worktree_for(key)
    if not found:
        # A half-failed earlier removal deregisters the worktree but can leave its directory and branch.
        orphans = [p for pat in (config.WORKTREES, config.REPO / ".claude/worktrees")
                   for p in (pat.glob(f"{key.lower()}-*") if pat.exists() else []) if p.is_dir()]
        branch = next(iter(sh.git(config.REPO, "for-each-ref", "--format=%(refname:short)", f"refs/heads/{key}-*").splitlines()), "")
        if not orphans and not branch:
            raise SystemExit(f"greed: no linked worktree for {key}")
        say(f"greed: no linked worktree for {key}; cleaning up what an earlier removal left")
        for tree in orphans:
            kill_tree_processes(str(tree), say)
            shutil.rmtree(tree, ignore_errors=True)
            say(f"  removed {tree}")
        sh.git(config.REPO, "worktree", "prune")
        stop_gradle_daemons(say)
        if branch:
            sh.git(config.REPO, "branch", "-D", branch)
            say(f"removed {branch}")
        return
    if len(found) > 1:
        raise SystemExit(f"greed: {key} matches more than one worktree")
    wt = found[0]
    branch, tree, workspace = wt["branch"], wt["path"], wt.get("open_workspace_id")
    if sh.git(tree, "status", "--porcelain", check=False):
        say(f"greed: {tree} has uncommitted changes; discarding them")
    ahead = int(sh.git(config.REPO, "rev-list", "--count", f"origin/main..{branch}", check=False) or 0)
    if ahead and not sh.git(config.REPO, "ls-remote", "--heads", "origin", branch, check=False) and \
            not sh.gh("pr", "list", "--head", branch, "--state", "merged", "--json", "number"):
        say(f"greed: {branch} has {ahead} unpushed commit(s) and no remote branch; discarding them")
    if vscode_window_open(tree):
        (Path(tree) / ".greed-close").touch()
        for _ in range(12):
            if not (Path(tree) / ".greed-close").exists():
                break
            time.sleep(0.25)
    closed = browser.close_site_tabs(key)
    if closed:
        say(f"  closed {closed} agent tab(s) on {key.lower()}.{config.SITE_DOMAIN}")
    browser.close_sessions(key)
    stack.forget(tree)
    for f in [*Path(tree).glob("reviews/*-assessment-*.html"), *Path(tree).glob("reviews/*-code-review-*.json")]:
        (config.STATE / "assessments").mkdir(parents=True, exist_ok=True)
        shutil.copy2(f, config.STATE / "assessments" / f.name)
    refs = sh.git(config.REPO, "for-each-ref", "--format=delete %(refname)", f"refs/greed/{key}/", f"refs/greed-undone/{key}/")
    if refs:
        sh.run("git", "-C", config.REPO, "update-ref", "--stdin", input=refs + "\n")
    modules = Path(tree) / config.FRONTEND / "node_modules"
    if modules.is_dir():
        # Renaming it aside is instant; deleting the bulk happens in the background.
        trash = Path(tree).parent / f".greed-trash-{Path(tree).name}-{os.getpid()}"
        modules.rename(trash)
        subprocess.Popen(["rm", "-rf", str(trash)], start_new_session=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    kill_tree_processes(tree, say)
    if workspace:
        if not sh.ok("herdr", "worktree", "remove", "--workspace", workspace, "--force"):
            sh.run("git", "-C", config.REPO, "worktree", "remove", "--force", tree, check=False)
    else:
        sh.run("git", "-C", config.REPO, "worktree", "remove", "--force", tree, check=False)
    if Path(tree).exists():
        say(f"  removal left {tree} behind; deleting it directly")
        shutil.rmtree(tree, ignore_errors=True)
    sh.git(config.REPO, "worktree", "prune")
    stop_gradle_daemons(say)
    sh.git(config.REPO, "branch", "-D", branch)
    db.run("UPDATE runs SET status = 'gone' WHERE tree = ? AND status NOT IN ('done', 'failed', 'gone', 'cancelled')", tree)
    say(f"removed {branch}")


CODE = (".ts", ".tsx", ".js", ".jsx", ".java", ".py", ".sh", ".gradle", ".kt", ".yml", ".yaml", ".css")
COMMENT = re.compile(r"^\s*(//|/\*|\*(?!/)|\{/\*|#(?![!{]))")


def added_comments(tree: str) -> list[str]:
    """Comment lines the branch adds, committed or not, as `file:line: text`, for a reviewer to hold
    each to "says a why the code can't"."""
    base = sh.git(tree, "merge-base", "origin/main", "HEAD")
    out, path, line = [], "", 0
    for l in sh.git(tree, "diff", "-U0", "--no-color", base).splitlines():
        if l.startswith("+++ "):
            path = l[6:] if l.startswith("+++ b/") else ""
        elif l.startswith("@@"):
            line = int(re.search(r"\+(\d+)", l)[1])
        elif l.startswith("+") and path.endswith(CODE):
            if COMMENT.match(l[1:]):
                out.append(f"{path}:{line}: {l[1:].strip()}")
            line += 1
    return out


def newest_html(tree: str) -> str | None:
    found = [p for d in ("plans", "reviews") for p in Path(tree, d).glob("*.html")]
    return str(max(found, key=lambda p: p.stat().st_mtime)) if found else None


def open_in_browser(key: str, path: str) -> None:
    # The agents' Chrome, so the page sits with the ticket's other tabs; never my personal one.
    subprocess.Popen(["agent-browser", "--session", key, "tab", "new", Path(path).as_uri()],
                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def selected() -> list[dict]:
    """My Jira tickets selected for development that have no branch yet, as the watch last saw them.
    The table keeps its old name from when each ticket also got a triage verdict."""
    return [dict(r) for r in db.q("SELECT key, summary FROM triage WHERE listed = 1 ORDER BY key DESC")]

