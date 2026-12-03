"""Desktop's Code tab doesn't follow symlinked skill folders, so each skill in greed/claude/skills is a real
copy in ~/.claude/skills. greed's copy is the one in git; an edit made to the installed copy (a session
fixing a skill in place) flows back into greed as an uncommitted change instead of being overwritten.
Both sides changed since the last sync: neither is touched, and the installed one is saved beside greed's."""
import hashlib
import shutil
from pathlib import Path

from . import config, db

SRC = Path(__file__).resolve().parents[2] / "claude" / "skills"
DST = Path.home() / ".claude" / "skills"


def digest(d: Path) -> str:
    h = hashlib.sha256()
    for f in sorted(p for p in d.rglob("*") if p.is_file() and p.name != ".DS_Store"):
        h.update(str(f.relative_to(d)).encode())
        h.update(f.read_bytes())
    return h.hexdigest()


def copy(a: Path, b: Path) -> None:
    if b.is_symlink() or b.is_file():
        b.unlink()
    elif b.exists():
        shutil.rmtree(b)
    shutil.copytree(a, b, ignore=shutil.ignore_patterns(".DS_Store"))


def sync(src: Path = SRC, dst: Path = DST) -> list[str]:
    out = []
    for s in sorted(p for p in src.iterdir() if p.is_dir() and p.suffix != ".installed"):
        d, key = dst / s.name, f"skill:{s.name}"
        if not d.exists() or d.is_symlink():
            copy(s, d)
            db.put(key, digest(s))
            out.append(f"{s.name} installed")
            continue
        hs, hd, last = digest(s), digest(d), db.get(key)
        if hs == hd:
            if last != hs:
                db.put(key, hs)
        elif hd == last:
            copy(s, d)
            db.put(key, hs)
            out.append(f"{s.name} updated")
        elif hs == last:
            copy(d, s)
            db.put(key, hd)
            out.append(f"{s.name} edited in ~/.claude/skills, copied back into greed")
        else:
            side = s.parent / f"{s.name}.installed"
            if not side.exists():
                shutil.copytree(d, side)
                out.append(f"{s.name} changed on both sides; installed copy saved as {side.name}, nothing overwritten")
    return out


if __name__ == "__main__":
    import tempfile
    t = Path(tempfile.mkdtemp())
    config.STATE = t
    store: dict = {}
    db.get, db.put = store.get, store.__setitem__
    (t / "src/a").mkdir(parents=True)
    (t / "src/a/SKILL.md").write_text("v1")
    (t / "dst").mkdir()
    assert sync(t / "src", t / "dst") == ["a installed"]
    (t / "src/a/SKILL.md").write_text("v2")
    assert sync(t / "src", t / "dst") == ["a updated"] and (t / "dst/a/SKILL.md").read_text() == "v2"
    (t / "dst/a/SKILL.md").write_text("v3")
    assert "copied back" in sync(t / "src", t / "dst")[0] and (t / "src/a/SKILL.md").read_text() == "v3"
    (t / "src/a/SKILL.md").write_text("s4")
    (t / "dst/a/SKILL.md").write_text("d4")
    assert "both sides" in sync(t / "src", t / "dst")[0]
    assert (t / "src/a/SKILL.md").read_text() == "s4" and (t / "dst/a/SKILL.md").read_text() == "d4"
    assert sync(t / "src", t / "dst") == []
    print("ok")
