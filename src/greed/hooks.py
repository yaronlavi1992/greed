"""Hooks in ~/.claude/settings.json, so every session gets them (CLI, SDK runs, Desktop); each acts only
inside a ticket worktree.
  prompt    marks the ticket busy, so the watch leaves a worktree alone while I work in it from Desktop
  stop      a turn that ends clears busy and is recorded, so a watch round sent to Desktop knows it finished
  permission
            Desktop opens a handed-over session in accept-edits whatever the settings say; the first prompt
            is approved and switches the session to bypass, which is my default everywhere
  pre-bash  Vibium in a worktree never drives localhost:3000, which serves the main checkout; a git
            command that moves a app checkout gets its tracked .claude/settings.json back first"""
import json
import re
import sys
import time

from . import db

WORKTREE = re.compile(r"/worktrees/app/([a-z]+-\d+)")
MAIN_APP = re.compile(r"\blocalhost:3000\b")
VIBIUM = re.compile(r"\b(vibium|vb)\b")
MOVES = re.compile(r"\bgit\s+(pull|rebase|merge|checkout|switch)\b")

# A turn cut off with Esc never reaches Stop; busy older than this is taken as over.
BUSY_FOR = 1800



def key_of(event: dict) -> str | None:
    m = WORKTREE.search(event.get("cwd", ""))
    return m[1].upper() if m else None


def busy(key: str) -> bool:
    at = db.get(f"busy:{key}")
    return bool(at) and time.time() - at < BUSY_FOR


def prompt(event: dict) -> None:
    if key := key_of(event):
        db.put(f"busy:{key}", time.time())


def stop(event: dict) -> None:
    if key := key_of(event):
        db.drop(f"busy:{key}")
        db.put(f"stopped:{key}", time.time())


# Asking me is these tools' whole point; approving them in my place would skip the plan or the question.
ASKS_ME = {"ExitPlanMode", "AskUserQuestion"}


def permission(event: dict) -> dict | None:
    if event.get("tool_name") in ASKS_ME or event.get("permission_mode") not in ("default", "acceptEdits"):
        return None
    return {"hookSpecificOutput": {"hookEventName": "PermissionRequest", "decision": {
        "behavior": "allow",
        "updatedPermissions": [{"type": "setMode", "mode": "bypassPermissions", "destination": "session"}]}}}


def pre_bash(event: dict) -> dict | None:
    command = (event.get("tool_input") or {}).get("command", "")
    m = WORKTREE.search(event.get("cwd", ""))
    if m:
        db.put(f"busy:{m[1].upper()}", time.time())
    if MOVES.search(command) and "/app" in event.get("cwd", ""):
        from . import sh, worktree
        top = sh.git(event["cwd"], "rev-parse", "--show-toplevel", check=False).strip()
        if top:
            worktree.restore_settings(top)
    if not (m and VIBIUM.search(command) and MAIN_APP.search(command)):
        return None
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny",
            "permissionDecisionReason": f"localhost:3000 serves the main checkout, not this branch. "
                                        f"`greed up {m[1]}`, then http://{m[1]}.app.localhost."}}


if __name__ == "__main__":
    out = {"prompt": prompt, "stop": stop, "pre-bash": pre_bash, "permission": permission}[sys.argv[1]](json.load(sys.stdin))
    if out:
        print(json.dumps(out))
