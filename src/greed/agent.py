"""Every Claude session greed starts runs through the Agent SDK, in the daemon. A run is a chain of
prompts in one session; each step resumes the session, so context carries over, and a step can be
held back by a guard that checks for the file the previous step should have left. A permission
prompt or a question pauses the run and waits for an answer from the UI or the CLI; "open session"
hands the session to an interactive claude in a herdr tab. A worktree whose session already lives in
a pane gets the prompts there instead, through herdr; one with a Claude Desktop session gets them as
cross-session messages, so the round runs where I can watch it."""
import asyncio
import json
import time
import warnings
from pathlib import Path

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    PermissionResultAllow,
    PermissionResultDeny,
    RateLimitEvent,
    ResultMessage,
    TextBlock,
    ToolUseBlock,
)

from . import config, db, hooks, panes, sh, worktree

warnings.filterwarnings("ignore", message="can_use_tool will not be invoked")

CONTINUE = "You were interrupted mid-task. Continue where you left off."
OPEN = ("queued", "running", "asking")
# A run that ended and is waiting on me, until I act on it.
NEEDS_ME = ("waiting", "failed")


DESKTOP_TURN_LIMIT = 6 * 3600


def as_message(prompt: str) -> str:
    """A slash command arrives in another session as plain text and never runs, so the message asks
    Claude to run the skill."""
    if prompt.startswith("/"):
        name, _, args = prompt[1:].partition(" ")
        prompt = f"Run the {name} skill" + (f" with arguments: {args}" if args else "") + ", exactly as if I had typed /" + prompt[1:] + "."
    return f"From greed's watch, on my behalf: {prompt.rstrip('.')}. Work on it here; no reply to the sender is needed."


CODE_REVIEW_TALLY = ("Compare the findings /code-review just reported with this PR's review report under reviews/ "
                     "(the newest {key}-pr{pr}-review-*.html). Write reviews/{key}-pr{pr}-code-review-<today as "
                     "YYYY-MM-DD>.json: a JSON list with one object per /code-review finding: \"finding\" (one line), "
                     "\"verdict\" (overlap: our review already has it; new: real and ours missed it; noise: wrong, "
                     "trivial or out of scope), and \"why\" (one line, checked against the code). Post nothing.")


# --- the chains ----------------------------------------------------------------

def step(prompt: str, effort: str | None = None, guard: str | None = None, model: str | None = None,
         advisor: str | None = None) -> dict:
    return {"prompt": prompt, "effort": effort, "guard": guard, "model": model, "advisor": advisor}


def chain(mode: str, key: str, auto_approve: bool = False, pr: str = "", reason: str = "") -> list[dict]:
    number = key.removeprefix(config.JIRA_PROJECT + "-")
    if mode == "implement":
        # Planning runs at high effort; once a plan is on disk the session drops to medium, which
        # implements a written plan as well and about twice as fast. The untouched branch is the only
        # honest "before", so its screenshots are taken before approval lets code change.
        s = [step(f"/implement {number}", "high"), step("/before-after before", "medium", "plan")]
        if auto_approve:
            s += [step("approved", "medium", "plan"), step("/before-after after", "medium", "plan"),
                  step("/verify", "medium", "plan")]
        return s
    if mode == "review":
        return [step(f"/review-pr {pr}".strip())]
    if mode == "review-eval":
        s = [step(f"/review-pr {pr}".strip()), step(f"/review-eval {pr}".strip(), guard="report")]
        # A trial: /code-review on the same PR, its findings scored against our own review.
        return s + [step(f"/code-review medium {pr}".strip(), guard="report"), step(CODE_REVIEW_TALLY.format(key=key, pr=pr), guard="report")]
    if mode == "eval":
        return [step(f"/review-eval {pr}".strip()), step(f"/address-review {pr}".strip(), guard="report")]
    if mode == "babysit":
        return [step(f"/babysit-pr {pr} {reason}".strip())]
    if mode == "discuss":
        return [step(f"Read the ticket {key}. Summarize the open points in a few lines and wait for me before "
                     "planning or coding.")]
    raise ValueError(f"no chain for mode {mode}")


def start(key: str, tree: str, kind: str, steps: list[dict], permission: str = "bypassPermissions", persist: bool = True,
          session: str | None = None, fresh: bool = False, structured: dict | None = None) -> int:
    """Queues a run; the daemon starts it. fresh=True starts a new session instead of resuming the tree's."""
    if session is None and not fresh and persist:
        session = latest_session(tree) if tree != str(config.REPO) else None
    return db.run("INSERT INTO runs (key, tree, kind, steps, session, status, created, permission, persist, schema) "
                  "VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?)", key, tree, kind, json.dumps(steps), session,
                  time.time(), permission, int(persist), json.dumps(structured) if structured else None)


def latest_session(tree: str) -> str | None:
    row = db.one("SELECT session FROM runs WHERE tree = ? AND session IS NOT NULL AND persist = 1 ORDER BY id DESC LIMIT 1", tree)
    return row["session"] if row else None


def latest(tree: str) -> dict | None:
    row = db.one("SELECT * FROM runs WHERE tree = ? AND kind != 'compact' ORDER BY id DESC LIMIT 1", tree)
    return dict(row) if row else None


def busy(tree: str) -> bool:
    return db.one(f"SELECT 1 FROM runs WHERE tree = ? AND status IN {OPEN}", tree) is not None


# --- guards ------------------------------------------------------------------

def written_since(tree: str, folder: str, since: float, skip: str = "") -> bool:
    d = Path(tree) / folder
    return d.is_dir() and any(f.stat().st_mtime >= since for f in d.glob("*.html") if not (skip and f.name.endswith(skip)))


def guard_holds(guard: str | None, tree: str, since: float) -> bool:
    """The plan is the only stop auto-approve may answer; a turn that stopped to ask writes no plan
    or report, so the next step is not sent on top of it."""
    if guard == "plan":
        return written_since(tree, "plans", since, "-before-after.html")
    if guard == "report":
        return written_since(tree, "reviews", since)
    return True


def plan_awaiting_approval(tree: str) -> bool:
    d = Path(tree) / "plans"
    if not d.is_dir() or not any(f for f in d.glob("*.html") if not f.name.endswith("-before-after.html")):
        return False
    return not sh.git(tree, "status", "--porcelain", check=False) and \
        sh.git(tree, "rev-list", "--count", "origin/main..HEAD", check=False) == "0"


def why_done(tree: str, last: str) -> str:
    if 'Say "go"' in (last or ""):
        return 'say "go"'
    if tree != str(config.REPO) and plan_awaiting_approval(tree):
        return "plan ready"
    return "done"


# --- asks ----------------------------------------------------------------------

def short(value, limit: int) -> str:
    text = value if isinstance(value, str) else json.dumps(value)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[:limit - 1] + "…"


def tool_label(name: str, tool_input: dict) -> str:
    arg = tool_input.get("command") or tool_input.get("file_path") or tool_input.get("url") or ""
    return f"{name}({short(arg, 40)})" if arg else name


def decide(ask: int, allow: bool, answer: str = "") -> None:
    db.run("UPDATE asks SET allow = ?, answer = ?, decided = 1 WHERE id = ?", int(allow), answer, ask)


def pending_ask(run: int) -> dict | None:
    row = db.one("SELECT * FROM asks WHERE run = ? AND decided = 0 ORDER BY id DESC LIMIT 1", run)
    return dict(row) if row else None


# --- running -------------------------------------------------------------------

class Runner:
    def __init__(self, log):
        self.log = log
        self.tasks: dict[int, asyncio.Task] = {}

    def revive(self) -> None:
        """Runs cut off by a daemon restart, a reboot or a crash continue where they were."""
        for r in db.q("SELECT id FROM runs WHERE status IN ('running', 'asking')"):
            db.run("UPDATE runs SET status = 'queued', why = 'revive' WHERE id = ?", r["id"])
            db.run("UPDATE asks SET decided = 1, allow = 0, answer = 'daemon restarted' WHERE run = ? AND decided = 0", r["id"])

    def limited_until(self) -> float:
        until = db.get("limited_until", 0)
        try:
            windows = json.loads(config.LIMITS_FILE.read_text()).values()
            until = max([until] + [w["resets_at"] for w in windows if w["used_percentage"] >= 100])
        except (OSError, ValueError, KeyError, AttributeError):
            pass
        return until if until > time.time() else 0

    async def tick(self) -> None:
        self.tasks = {k: t for k, t in self.tasks.items() if not t.done()}
        if self.limited_until():
            return
        for r in db.q("SELECT * FROM runs WHERE status = 'queued' ORDER BY id"):
            if len(self.tasks) >= config.MAX_RUNNING:
                return
            r = dict(r)
            if r["tree"] != str(config.REPO) and any(t for i, t in self.tasks.items()
                                                     if db.one("SELECT 1 FROM runs WHERE id = ? AND tree = ?", i, r["tree"])):
                continue
            self.tasks[r["id"]] = asyncio.create_task(self.execute(r))

    async def execute(self, r: dict) -> None:
        rid, tree = r["id"], r["tree"]
        revived = r.get("why") == "revive"
        db.run("UPDATE runs SET status = 'running', started = coalesce(started, ?), why = '', error = '' WHERE id = ?",
               time.time(), rid)
        try:
            in_repo = tree == str(config.REPO)
            # On-call investigations run in the main checkout but are meant to be driven by hand, so they
            # get a Desktop session of their own like a worktree run does.
            wants_desktop = r["persist"] and (not in_repo or r["kind"] == "investigate")
            pane = panes.claude_in(tree) if not in_repo and r["persist"] else None
            if pane and pane.get("agent_status") in ("working", "blocked"):
                db.run("UPDATE runs SET status = 'queued' WHERE id = ?", rid)
                await asyncio.sleep(30)
                return
            desktop = panes.desktop_session(tree) if not in_repo and r["persist"] and not pane else None
            if wants_desktop and not pane and not desktop and config.CLIENT == "desktop":
                try:
                    desktop = await asyncio.to_thread(panes.desktop_new, tree, r["key"], r["kind"] in ("review", "review-eval"))
                except panes.DesktopUnreachable as e:
                    self.log(f"run {rid} {r['key']}: no Desktop session ({e}); running in the background")
            if pane:
                await self.in_pane(r, pane["pane_id"])
            elif desktop:
                if hooks.busy(r["key"]):
                    db.run("UPDATE runs SET status = 'queued' WHERE id = ?", rid)
                    await asyncio.sleep(30)
                    return
                try:
                    await self.in_desktop(r, desktop)
                except panes.DesktopUnreachable as e:
                    self.log(f"run {rid} {r['key']}: Desktop unreachable ({e}); running in the background")
                    if r["session"] == desktop["cliSessionId"]:
                        # Resuming the session Desktop holds would fork its transcript under it.
                        r["session"] = None
                        db.run("UPDATE runs SET session = NULL WHERE id = ?", rid)
                    await self.in_sdk(r, revived)
            else:
                await self.in_sdk(r, revived)
        except Exception as e:
            db.run("UPDATE runs SET status = 'failed', error = ?, why = ?, ended = ? WHERE id = ?",
                   str(e)[-500:], f"failed: {short(str(e), 40)}", time.time(), rid)
            self.log(f"run {rid} {r['key']} failed: {e}")

    async def in_pane(self, r: dict, pane: str) -> None:
        steps, since = json.loads(r["steps"]), r["started"] or time.time()
        for i in range(r["step"], len(steps)):
            s = steps[i]
            if not guard_holds(s.get("guard"), r["tree"], since):
                break
            db.run("UPDATE runs SET step = ?, activity = ? WHERE id = ?", i, f"in pane: {s['prompt'][:60]}", r["id"])
            state = await asyncio.to_thread(panes.prompt_and_wait, pane, s["prompt"])
            if state != "idle" and state != "done":
                break
        db.run("UPDATE runs SET status = 'pane', ended = ?, why = 'in pane' WHERE id = ?", time.time(), r["id"])

    async def in_desktop(self, r: dict, session: dict) -> None:
        """Each step is a message the session acts on; the Stop hook marks when its turn ends."""
        steps, since = json.loads(r["steps"]), r["started"] or time.time()
        for i in range(r["step"], len(steps)):
            s = steps[i]
            if not guard_holds(s.get("guard"), r["tree"], since):
                break
            db.run("UPDATE runs SET step = ?, activity = ? WHERE id = ?", i, f"in Desktop: {s['prompt'][:60]}", r["id"])
            sent = time.time()
            await asyncio.to_thread(panes.desktop_say, r["tree"], session, as_message(s["prompt"]))
            while (db.get(f"stopped:{r['key']}") or 0) < sent:
                if time.time() - sent > DESKTOP_TURN_LIMIT:
                    raise RuntimeError(f"no turn end in Desktop after {DESKTOP_TURN_LIMIT // 3600}h")
                await asyncio.sleep(5)
        db.run("UPDATE runs SET status = 'pane', ended = ?, why = 'in Desktop' WHERE id = ?", time.time(), r["id"])

    def options(self, r: dict, s: dict, session: str | None) -> ClaudeAgentOptions:
        rid = r["id"]

        async def can_use_tool(name: str, tool_input: dict, _ctx):
            questions = tool_input.get("questions") if name == "AskUserQuestion" else None
            label = ("question: " + short(questions[0].get("header") or questions[0].get("question") or "", 40)) if questions \
                else f"allow {tool_label(name, tool_input)}?"
            ask = db.run("INSERT INTO asks (run, tool, input, question, at) VALUES (?, ?, ?, ?, ?)", rid, name,
                         json.dumps(tool_input), json.dumps(questions) if questions else None, time.time())
            db.run("UPDATE runs SET status = 'asking', why = ? WHERE id = ?", label, rid)
            while not (row := db.one("SELECT * FROM asks WHERE id = ? AND decided = 1", ask)):
                await asyncio.sleep(0.5)
            db.run("UPDATE runs SET status = 'running', why = '' WHERE id = ? AND status = 'asking'", rid)
            if row["answer"] == "__pane__":
                db.run("UPDATE runs SET control = 'pane' WHERE id = ?", rid)
                return PermissionResultDeny(message="The user is taking this over in a terminal.", interrupt=True)
            if questions:
                if not row["allow"]:
                    return PermissionResultDeny(message=row["answer"] or "The user declined to answer.")
                return PermissionResultAllow(updated_input={**tool_input, "answers": {
                    q.get("question", ""): row["answer"] for q in questions}})
            if row["allow"]:
                return PermissionResultAllow()
            return PermissionResultDeny(message=row["answer"] or "The user denied this.")

        structured = json.loads(r["schema"]) if r.get("schema") else None
        extra = {} if r["persist"] else {"no-session-persistence": None}
        if s.get("advisor"):
            extra["advisor"] = s["advisor"]
        return ClaudeAgentOptions(
            cwd=r["tree"], resume=session, permission_mode=r["permission"], setting_sources=["user", "project", "local"],
            effort=s.get("effort"), model=s.get("model"), env=dict(config.OTEL_ENV), extra_args=extra,
            # A screenshot read comes back as one base64 message; the 1 MB default fails the run on it.
            max_buffer_size=32 * 1024 * 1024,
            # Even in bypass mode the CLI still routes the repo's "ask" rules and AskUserQuestion here,
            # whatever the SDK's shadowing warning says; headless runs have nobody to answer.
            can_use_tool=can_use_tool if r["persist"] else None,
            output_format={"type": "json_schema", "schema": structured} if structured else None,
            system_prompt={"type": "preset", "preset": "claude_code", "append": config.UNATTENDED})

    async def in_sdk(self, r: dict, revived: bool) -> None:
        rid, tree = r["id"], r["tree"]
        steps, since = json.loads(r["steps"]), r["started"] or time.time()
        session, last, result = r["session"], "", None
        for i in range(r["step"], len(steps)):
            s = steps[i]
            if i > 0 and not guard_holds(s.get("guard"), tree, since):
                break
            if i == r["step"] and revived and session:
                s = {**s, "prompt": CONTINUE}
            if r["kind"] in worktree.UNATTENDED and i == 0 and not revived:
                await asyncio.to_thread(worktree.snapshot_before, tree, r["key"], r["kind"])
            db.run("UPDATE runs SET step = ?, activity = ? WHERE id = ?", i, short(s["prompt"], 60), rid)
            async with ClaudeSDKClient(self.options(r, s, session)) as client:
                await client.query(s["prompt"])
                async for m in client.receive_response():
                    if isinstance(m, AssistantMessage):
                        for b in m.content:
                            if isinstance(b, ToolUseBlock):
                                db.run("UPDATE runs SET activity = ? WHERE id = ?", tool_label(b.name, b.input), rid)
                            elif isinstance(b, TextBlock) and b.text.strip():
                                last = b.text
                                db.run("UPDATE runs SET activity = ? WHERE id = ?", short(b.text.strip().splitlines()[0], 80), rid)
                        if m.session_id and m.session_id != session:
                            session = m.session_id
                            db.run("UPDATE runs SET session = ? WHERE id = ?", session, rid)
                    elif isinstance(m, RateLimitEvent):
                        info = m.rate_limit_info
                        if info.status == "rejected" and info.resets_at:
                            db.put("limited_until", info.resets_at)
                            db.event("", f"usage limit: paused until {time.strftime('%H:%M', time.localtime(info.resets_at))}")
                    elif isinstance(m, ResultMessage):
                        result = m
                        session = m.session_id or session
                        usage = m.usage or {}
                        tokens = sum(usage.get(k) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
                        db.run("UPDATE runs SET session = ?, cost = cost + ?, tokens = ?, last = ?, structured = coalesce(?, structured) WHERE id = ?",
                               session, m.total_cost_usd or 0, tokens, (m.result or last)[-2000:],
                               json.dumps(m.structured_output) if m.structured_output is not None else None, rid)
                    control = db.one("SELECT control FROM runs WHERE id = ?", rid)["control"]
                    if control in ("pane", "stop"):
                        await client.interrupt()
                        break
            control = db.one("SELECT control FROM runs WHERE id = ?", rid)["control"]
            if control in ("pane", "stop"):
                db.run("UPDATE runs SET control = NULL WHERE id = ?", rid)
                if control == "pane":
                    await asyncio.to_thread(to_pane, rid, CONTINUE)
                else:
                    db.run("UPDATE runs SET status = 'cancelled', ended = ?, why = 'stopped' WHERE id = ?", time.time(), rid)
                return
            if result and result.is_error:
                limited = self.limited_until()
                if limited:
                    # The step is retried from where it stopped once the window resets.
                    db.run("UPDATE runs SET status = 'queued', why = 'revive' WHERE id = ?", rid)
                    return
                raise RuntimeError(result.result or result.subtype or "error")
        headless = not r["persist"]
        status = "done" if headless else "waiting"
        db.run("UPDATE runs SET status = ?, ended = ?, why = ?, seen = ? WHERE id = ?", status, time.time(),
               "" if headless else why_done(tree, last), int(headless), rid)



def to_pane(rid: int, prompt: str = "") -> str:
    """Hands a run's session to an interactive claude in a new tab of its worktree; a run cut off
    mid-turn gets the prompt to carry on, or the pane would sit idle."""
    r = dict(db.one("SELECT * FROM runs WHERE id = ?", rid))
    live = panes.claude_in(r["tree"]) if r["tree"] != str(config.REPO) else None
    if live and panes.session_of(live) == r["session"]:
        panes.focus(live["pane_id"])
    else:
        args = (["--resume", r["session"]] if r["session"] else []) + ([prompt] if prompt else [])
        panes.run_claude(r["tree"], f"{r['key']}-{r['kind']}", args, panes.workspace_of(r["tree"]))
    db.run("UPDATE runs SET status = CASE WHEN status IN ('running', 'asking', 'waiting', 'failed') THEN 'pane' ELSE status END, "
           "seen = 1, ended = coalesce(ended, ?) WHERE id = ?", time.time(), rid)
    return r["session"] or ""


def take_over(rid: int) -> None:
    """Open in pane: a run still going is interrupted first, and the daemon opens the pane once it stopped."""
    r = db.one("SELECT status FROM runs WHERE id = ?", rid)
    if r["status"] in ("running", "asking"):
        db.run("UPDATE runs SET control = 'pane' WHERE id = ?", rid)
        ask = pending_ask(rid)
        if ask:
            decide(ask["id"], False, "__pane__")
    elif r["status"] == "queued":
        db.run("UPDATE runs SET status = 'cancelled' WHERE id = ?", rid)
    else:
        to_pane(rid)


def stop(rid: int) -> None:
    r = db.one("SELECT status FROM runs WHERE id = ?", rid)
    if r["status"] == "queued":
        db.run("UPDATE runs SET status = 'cancelled', why = 'stopped' WHERE id = ?", rid)
    elif r["status"] in ("running", "asking"):
        db.run("UPDATE runs SET control = 'stop' WHERE id = ?", rid)
        ask = pending_ask(rid)
        if ask:
            decide(ask["id"], False, "The user stopped this run.")


def reply(tree: str, key: str, text: str) -> int:
    """A prompt of mine into the tree's session, as its own run."""
    for r in db.q("SELECT id FROM runs WHERE tree = ? AND status IN ('waiting', 'failed')", tree):
        db.run("UPDATE runs SET status = 'idle', seen = 1 WHERE id = ?", r["id"])
    return start(key, tree, "reply", [step(text)])


def seen(rid: int) -> None:
    db.run("UPDATE runs SET seen = 1, status = CASE WHEN status IN ('waiting', 'failed') THEN 'idle' ELSE status END WHERE id = ?", rid)
