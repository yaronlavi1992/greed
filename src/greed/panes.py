"""herdr as the place where sessions are seen and talked to: worktree workspaces, tabs, and the
live Claude agents in them. herdr reports each agent's state and session id itself."""
import json
import os
import shlex
import subprocess
import time
from pathlib import Path

from . import config, sh

AGENT_PRIORITY = ["blocked", "working", "done", "idle", "unknown"]


def worktrees() -> list[dict]:
    if config.HERDR:
        return sh.herdr("worktree", "list", "--cwd", config.REPO)["result"]["worktrees"]
    return git_worktrees(sh.git(config.REPO, "worktree", "list", "--porcelain"))


def git_worktrees(porcelain: str) -> list[dict]:
    """`git worktree list --porcelain` in the shape herdr reports; the first entry is the main checkout."""
    out = []
    for i, block in enumerate(b for b in porcelain.strip().split("\n\n") if b):
        fields = dict((line.split(" ", 1) + [""])[:2] for line in block.splitlines())
        out.append({"path": fields["worktree"], "branch": fields.get("branch", "").removeprefix("refs/heads/") or None,
                    "is_linked_worktree": i > 0})
    return out


def linked() -> list[dict]:
    """Detached worktrees (mid-rebase, mid-bisect) have no branch and are skipped until they have one again."""
    return [w for w in worktrees() if w.get("is_linked_worktree") and w.get("branch")]


def worktree_for(key: str) -> list[dict]:
    # A detached tree (`greed base on`) has no branch; herdr named its directory after the branch.
    return [w for w in worktrees() if w.get("is_linked_worktree") and
            (w.get("branch") or Path(w["path"]).name.upper()).startswith(key.upper() + "-")]


def agents() -> list[dict]:
    try:
        return sh.herdr("agent", "list")["result"]["agents"]
    except (sh.CommandError, ValueError, KeyError, FileNotFoundError):
        return []


def in_tree(cwd: str | None, tree: str) -> bool:
    cwd = cwd or ""
    return cwd == tree or cwd.startswith(tree + "/")


def claude_in(tree: str, all_agents: list[dict] | None = None) -> dict | None:
    """The live Claude pane in a worktree that most needs attention, if any."""
    found = [a for a in (all_agents if all_agents is not None else agents())
             if a.get("agent") == "claude" and in_tree(a.get("cwd"), tree)]
    found.sort(key=lambda a: AGENT_PRIORITY.index(a.get("agent_status") or "unknown"))
    return found[0] if found else None


def session_of(agent: dict) -> str | None:
    return ((agent or {}).get("agent_session") or {}).get("value")


def env_args() -> list[str]:
    return [x for k, v in config.OTEL_ENV.items() for x in ("--env", f"{k}={v}")]


def tab(tree: str, label: str, workspace: str | None, focus: bool = False) -> dict:
    """A new tab in the worktree's workspace, opening the workspace first when it is closed."""
    if workspace or tree == str(config.REPO):
        out = sh.herdr("tab", "create", *(["--workspace", workspace] if workspace else []), "--cwd", tree,
                       "--label", label, *env_args(), "--focus" if focus else "--no-focus")
        return out["result"]
    wt = next((w for w in linked() if w["path"] == tree), None)
    out = sh.herdr("worktree", "open", "--cwd", config.REPO, "--path", tree,
                   "--label", (wt or {}).get("branch") or os.path.basename(tree), "--focus" if focus else "--no-focus")
    r = out["result"]
    sh.run("herdr", "tab", "rename", r["root_pane"]["tab_id"], label, check=False)
    return r


DESKTOP_SESSIONS = Path.home() / "Library/Application Support/Claude/claude-code-sessions"
INBOXES = Path("/tmp/cc-socks")


class DesktopUnreachable(Exception):
    pass


def desktop_sessions() -> list[dict]:
    """Desktop's sessions that aren't archived."""
    found = [json.loads(f.read_text()) for f in DESKTOP_SESSIONS.glob("*/*/local_*.json")]
    return [s for s in found if not s.get("isArchived") and s.get("cliSessionId")]


def desktop_session(tree: str) -> dict | None:
    """The worktree's most recently active Desktop session."""
    return max((s for s in desktop_sessions() if s.get("cwd") == tree),
               key=lambda s: s.get("lastActivityAt") or 0, default=None)


REVIEW_MARK = "R"


def desktop_new(tree: str, key: str, review: bool = False) -> dict:
    """A Desktop session for a worktree that has none: started headless, then handed to Desktop, so a
    watch round or a new ticket runs where I can watch it. Desktop titles a session by its branch; one
    for someone else's PR is named with a mark in front, so the sidebar tells my work from my reviews."""
    name = ["--name", f"{REVIEW_MARK} {Path(tree).name}"] if review else []
    r = subprocess.run(["claude", "-p", f"This session works on {key} in this worktree. Reply only: ready",
                        "--output-format", "json", *name], cwd=tree, capture_output=True, text=True, timeout=180, check=False)
    sid = json.loads(r.stdout or "{}").get("session_id")
    if not sid:
        raise DesktopUnreachable(f"no session started in {tree}: {r.stderr.strip()[-200:]}")
    subprocess.run(["script", "-q", "/dev/null", "claude", "--desktop", "--resume", sid], cwd=tree,
                   stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False)
    for _ in range(30):
        if found := next((s for s in desktop_sessions() if s["cliSessionId"] == sid), None):
            return found
        time.sleep(1)
    raise DesktopUnreachable(f"Desktop didn't pick up session {sid}")


def desktop_inbox(session_id: str) -> Path | None:
    """Each live session's Claude process binds an inbox socket named after its pid."""
    pids = sh.run("pgrep", "-f", session_id, check=False).split()
    return next((INBOXES / f"{p}.sock" for p in pids if (INBOXES / f"{p}.sock").exists()), None)


def desktop_say(tree: str, session: dict, text: str) -> None:
    """Starts a turn in the Desktop session through cross-session messaging, opening the session first
    when Desktop has no process for it. A bypassing session holds messages from senders that don't
    bypass, so the sender runs in the receiver's mode."""
    sid = session["cliSessionId"]
    inbox = desktop_inbox(sid)
    if not inbox:
        subprocess.run(["script", "-q", "/dev/null", "claude", "--desktop", "--resume", sid], cwd=tree,
                       stdin=subprocess.DEVNULL, capture_output=True, timeout=60, check=False)
        for _ in range(30):
            if inbox := desktop_inbox(sid):
                break
            time.sleep(1)
        else:
            raise DesktopUnreachable(f"Desktop opened no process for session {sid}")
    mode = "bypassPermissions" if session.get("permissionMode") == "bypassPermissions" else "acceptEdits"
    out = sh.run("claude", "-p", "--model", "haiku", "--permission-mode", mode, "--allowedTools", "SendMessage",
                 "--output-format", "stream-json", "--verbose", "--",
                 f"Call SendMessage once with to={json.dumps('uds:' + str(inbox))} and message={json.dumps(text)}.",
                 check=False, timeout=120)
    result = sent(out)
    if result is None or '"success":true' not in result.replace(" ", ""):
        raise DesktopUnreachable((result or out).strip()[-200:] or "no answer from the sender")


def sent(stream: str) -> str | None:
    """SendMessage's own result in a stream-json run, not the model's retelling of it, which varies."""
    calls = set()
    for line in stream.splitlines():
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        for block in (msg.get("message") or {}).get("content") or []:
            if not isinstance(block, dict):
                continue
            if block.get("type") == "tool_use" and block.get("name") == "SendMessage":
                calls.add(block.get("id"))
            elif block.get("type") == "tool_result" and block.get("tool_use_id") in calls:
                c = block.get("content")
                return c if isinstance(c, str) else "".join(b.get("text", "") for b in c or [] if isinstance(b, dict))
    return None


def run_claude(tree: str, label: str, args: list[str], workspace: str | None = None, focus: bool = True) -> str:
    """Opens an interactive claude in the worktree: in Claude Desktop (its session, else the tree's newest),
    or with GREED_CLIENT=herdr in a new tab there, returning its pane. Desktop takes no prompt from
    outside, so a prompt in args is dropped there."""
    if config.CLIENT == "desktop":
        resume = args[args.index("--resume"):args.index("--resume") + 2] if "--resume" in args else ["--continue"]
        # --desktop refuses to run without a terminal; script(1) gives it one.
        subprocess.Popen(["script", "-q", "/dev/null", "claude", "--desktop", *resume], cwd=tree, stdin=subprocess.DEVNULL,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return ""
    r = tab(tree, label, workspace, focus)
    pane = r["root_pane"]["pane_id"] if "root_pane" in r else r["pane_id"] if "pane_id" in r else r["panes"][0]["pane_id"]
    env = " ".join(f"{k}={shlex.quote(v)}" for k, v in config.OTEL_ENV.items())
    sh.run("herdr", "pane", "run", pane, f"{env} claude {' '.join(shlex.quote(a) for a in args)}".strip())
    return pane


def workspace_of(tree: str) -> str | None:
    wt = next((w for w in linked() if w["path"] == tree), None)
    return (wt or {}).get("open_workspace_id")


def focus(pane: str) -> None:
    sh.run("herdr", "agent", "focus", pane, check=False)


def status(pane: str) -> str:
    try:
        r = sh.herdr("agent", "get", pane)["result"]
    except (sh.CommandError, ValueError, KeyError):
        return "gone"
    return (r.get("agent") or r).get("agent_status") or "unknown"


def prompt_and_wait(pane: str, text: str, timeout_ms: int = 6 * 3600 * 1000) -> str:
    """herdr submits the prompt (refusing a pane blocked on a dialog), waits for the turn to settle,
    and greed reads the state it settled in: idle, done or blocked."""
    sh.run("herdr", "agent", "prompt", pane, text, "--wait", "--timeout", str(timeout_ms), timeout=timeout_ms / 1000 + 30)
    return status(pane)
