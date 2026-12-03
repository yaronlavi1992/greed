"""Dev records a session is changing. A directory per claim under STATE/claims, so `mkdir` is the
atomic take; its `owner` file names the ticket. Shared dev data otherwise gets edited by two sessions'
tests at once, each breaking the other's assertions."""
import time
from pathlib import Path

from . import config, panes, sh, worktree

DIR = config.STATE / "claims"
STALE_AFTER = 3600  # an owner neither running nor in a working or blocked pane for this long has let go


def owner(name: str) -> tuple[str, float] | None:
    d = DIR / name
    if not d.is_dir():
        return None
    f = d / "owner"
    return (f.read_text().strip() or "?", f.stat().st_mtime) if f.is_file() else ("?", d.stat().st_mtime)


def take(name: str, key: str) -> None:
    DIR.mkdir(parents=True, exist_ok=True)
    try:
        (DIR / name).mkdir()
    except FileExistsError:
        held = owner(name)
        if held and held[0] != key:
            raise SystemExit(f"greed: {name} is held by {held[0]} since {time.strftime('%H:%M', time.localtime(held[1]))}; "
                             "wait or pick other data") from None
    (DIR / name / "owner").write_text(key)


def release(key: str, name: str | None = None) -> list[str]:
    gone = []
    for n, (k, _) in held().items():
        if (name is None or n == name) and k == key:
            for f in (DIR / n).iterdir():
                f.unlink()
            (DIR / n).rmdir()
            gone.append(n)
    return gone


def held() -> dict[str, tuple[str, float]]:
    return {d.name: o for d in sorted(DIR.iterdir()) if (o := owner(d.name))} if DIR.is_dir() else {}


def sweep() -> list[str]:
    agents = panes.agents()
    freed = []
    for name, (key, at) in held().items():
        if key == "?" or time.time() - at < STALE_AFTER:
            continue
        trees = panes.worktree_for(key)
        tree = trees[0]["path"] if trees else None
        live = tree and (worktree.busy_run(tree) or ((a := panes.claude_in(tree, agents)) and a.get("agent_status") in ("working", "blocked")))
        if not live:
            freed += release(key, name)
    return freed


def mine(tree: str) -> str:
    key = worktree.key_of_branch(sh.git(tree, "branch", "--show-current", check=False))
    if not key:
        raise SystemExit("greed: run this in a ticket worktree")
    return key


if __name__ == "__main__":
    import tempfile
    config.STATE = Path(tempfile.mkdtemp())
    DIR = config.STATE / "claims"
    take("RES-79", "PROJ-1")
    take("RES-79", "PROJ-1")
    try:
        take("RES-79", "PROJ-2")
        raise AssertionError("second owner got the claim")
    except SystemExit as e:
        assert "held by PROJ-1" in str(e)
    assert release("PROJ-2", "RES-79") == []
    assert release("PROJ-1") == ["RES-79"] and held() == {}
    print("ok")
