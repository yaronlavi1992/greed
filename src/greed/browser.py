"""The agents' browsers: one Vibium session per ticket, each on its own copy of a signed-in profile.
Sessions attached to one shared Chrome reset each other's pages, so they never share one."""
import re
import shutil
from pathlib import Path

from . import chrome_import, config, panes, sh

LOGIN = "greed-login"


def _vibium(name: str, *args, **kw) -> str:
    return sh.run("vibium", "--session", name, *args, **kw)


def running(name: str) -> bool:
    return sh.ok("vibium", "--session", name, "url")


def sessions() -> list[str]:
    return sorted(p.name for p in config.BROWSER_SESSIONS.glob("*") if p.is_dir())


def start(name: str) -> None:
    name = name.lower()
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", name) or name == LOGIN:
        raise SystemExit(f"greed: {name!r} is not a browser session name")
    profile = config.BROWSER_SESSIONS / name
    if profile.is_dir():
        if running(name):
            return
        stop(name)
    if config.BROWSER_LOGIN_OPEN.exists():
        raise SystemExit("greed: the login browser is open; finish with `greed browser --login-done`")
    config.BROWSER_PROFILE.mkdir(parents=True, exist_ok=True, mode=0o700)
    config.BROWSER_SESSIONS.mkdir(parents=True, exist_ok=True, mode=0o700)
    shutil.copytree(config.BROWSER_PROFILE, profile, symlinks=True)
    try:
        _vibium(name, "--headless", "--user-data-dir", profile, "go", "about:blank")
        _vibium(name, "viewport", 1600, 1000)
    except sh.CommandError:
        stop(name)
        raise


def stop(name: str) -> None:
    name = name.lower()
    profile = config.BROWSER_SESSIONS / name
    if not profile.is_dir():
        return
    _vibium(name, "stop", check=False)
    shutil.rmtree(profile)


def import_chrome(profile: str) -> int:
    """My Chrome logins, for every browser started from now on; one already open keeps what it has."""
    if config.BROWSER_LOGIN_OPEN.exists():
        raise SystemExit("greed: the login browser is open; finish with `greed browser --login-done`")
    config.BROWSER_PROFILE.mkdir(parents=True, exist_ok=True, mode=0o700)
    return chrome_import.run(profile)


def login() -> None:
    """A visible browser on the profile every session is copied from, to sign in once."""
    config.BROWSER_PROFILE.mkdir(parents=True, exist_ok=True, mode=0o700)
    _vibium(LOGIN, "--user-data-dir", config.BROWSER_PROFILE, "go", "about:blank")
    config.BROWSER_LOGIN_OPEN.touch()


def login_done() -> None:
    _vibium(LOGIN, "stop")
    config.BROWSER_LOGIN_OPEN.unlink(missing_ok=True)


def open_page(name: str, path: str) -> None:
    start(name)
    _vibium(name.lower(), "page", "new", Path(path).as_uri())


def close_sessions(key: str) -> list[str]:
    mine = [s for s in sessions() if s == key.lower() or s.startswith(key.lower() + "-")]
    for s in mine:
        stop(s)
    return mine


def stale(prs: list[dict]) -> list[str]:
    """Sessions of tickets that are over: the worktree is gone, or every PR is merged or closed."""
    keys = {k[1] for k in (re.match(r"([A-Z]+-\d+)-", w.get("branch") or Path(w["path"]).name.upper())
                           for w in panes.worktrees() if w.get("is_linked_worktree")) if k}
    out = []
    for name in sessions():
        if m := re.match(r"([a-z]+-\d+)(-|$)", name):
            key = m[1].upper()
            mine = [p for p in prs if p["headRefName"].startswith(key + "-")]
            over = bool(mine) and not any(p["state"] == "OPEN" for p in mine)
            if key not in keys or over:
                out.append(name)
    return out
