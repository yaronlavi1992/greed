"""Running the tools greed composes: git, gh, acli, herdr. Each call raises with its stderr on failure."""
import json
import os
import shutil
import subprocess
from pathlib import Path

from . import config


class CommandError(RuntimeError):
    def __init__(self, argv: list[str], code: int, stderr: str):
        self.argv, self.code, self.stderr = argv, code, stderr
        super().__init__(f"{' '.join(argv[:4])} exited {code}: {stderr.strip()[-400:]}")


def env() -> dict[str, str]:
    """A launcher, a fresh pane or the Claude mod never ran the login shell, so herdr, brew tools and nvm's
    node are put on PATH here."""
    e = dict(os.environ)
    path = e.get("PATH") or os.defpath
    for d in (Path.home() / ".local/bin", Path("/opt/homebrew/bin")):
        if str(d) not in path.split(":"):
            path = f"{d}:{path}"
    if not shutil.which("pnpm", path=path):
        versions = sorted(Path.home().glob(".nvm/versions/node/*/bin"))
        if versions:
            path = f"{versions[-1]}:{path}"
    e["PATH"] = path
    return e


def run(*argv, cwd=None, check=True, input=None, timeout=120) -> str:
    argv = [str(a) for a in argv]
    p = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, input=input, timeout=timeout, env=env())
    if check and p.returncode:
        raise CommandError(argv, p.returncode, p.stderr)
    return p.stdout


def ok(*argv, cwd=None) -> bool:
    try:
        run(*argv, cwd=cwd)
        return True
    except (CommandError, subprocess.TimeoutExpired, FileNotFoundError):
        return False


def js(*argv, cwd=None, timeout=120):
    return json.loads(run(*argv, cwd=cwd, timeout=timeout) or "null")


def git(tree, *args, check=True) -> str:
    # Polls run `git status` on trees a session is working in; its index refresh takes index.lock and
    # fails that session's checkout or commit mid-poll.
    return run("git", "--no-optional-locks", "-C", tree, *args, check=check).strip()


def detach(argv: list[str], log: Path, cwd=None, env_extra: dict | None = None) -> int:
    """Starts a process that outlives greed, in its own session, output to a log."""
    e = env()
    e.update(env_extra or {})
    with open(log, "w") as f:
        p = subprocess.Popen([str(a) for a in argv], cwd=cwd, stdin=subprocess.DEVNULL, stdout=f,
                             stderr=subprocess.STDOUT, start_new_session=True, env=e)
    return p.pid


def gh(*args, cwd=None):
    return js("gh", *args, cwd=cwd or config.REPO)


def acli(*args, timeout=60):
    return js("acli", "jira", "workitem", *args, "--json", timeout=timeout)


def herdr(*args):
    return js("herdr", *args)
