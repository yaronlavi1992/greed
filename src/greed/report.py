"""One look for every report I read about a change: each finding or claim is a row with its screenshot
beside it and the comment I would post under it. `greed report spec.json` turns a spec into a single HTML
file with the images embedded, so the page shows the same anywhere and no session writes its own HTML.

Spec: {"title", "subtitle"?, "verdict"?, "links"?: [{"label", "url"}], "sections": [{"heading", "note"?,
"rows": [{"id"?, "title", "tag"?, "where"?, "text"?, "images"?: [path], "comment"?}]}]}. Image paths are
relative to the spec. A section without rows shows its note, which says what was checked."""
import base64
import html
import json
import re
import subprocess
import tempfile
from pathlib import Path

WIDTH = 1400
TAG_COLOURS = {"blocking": "bad", "fail": "bad", "default": "warn", "inconclusive": "warn", "unreproduced": "warn",
               "nit": "mute", "pass": "ok", "fixed": "ok"}
CSS = """:root{--bg:#fff;--fg:#1a1f2b;--mute:#5b6475;--line:#dfe3ea;--card:#f6f7f9;--ok:#0a7d5a;--warn:#a15c00;--bad:#b3261e}
@media (prefers-color-scheme:dark){:root{--bg:#11151c;--fg:#e6e9ef;--mute:#9aa3b2;--line:#2a313d;--card:#181d26;--ok:#3ecf9a;--warn:#f0b35a;--bad:#ff7a70}}
body{background:var(--bg);color:var(--fg);font:15px/1.5 -apple-system,system-ui,sans-serif;max-width:1280px;margin:0 auto;padding:24px 16px 64px}
h1{font-size:22px;margin:0 0 4px}h2{font-size:17px;margin:32px 0 10px;border-bottom:1px solid var(--line);padding-bottom:6px}
.sub,.note,.where{color:var(--mute)}.sub a{color:inherit;margin-right:12px}
.verdict{border-left:4px solid var(--warn);background:var(--card);padding:10px 14px;border-radius:6px;margin-top:14px}
.row{display:grid;grid-template-columns:minmax(0,5fr) minmax(0,7fr);gap:16px;border:1px solid var(--line);border-left:4px solid var(--c,var(--line));border-radius:6px;background:var(--card);padding:14px;margin:12px 0}
.row.text-only{grid-template-columns:1fr}@media (max-width:820px){.row{grid-template-columns:1fr}}
.id{font-weight:700;font-size:18px;margin-right:8px}.title{font-weight:600}
.tag{display:inline-block;font-size:12px;border:1px solid currentColor;border-radius:10px;padding:0 8px;margin-left:8px;color:var(--c,var(--mute))}
.ok{--c:var(--ok)}.warn{--c:var(--warn)}.bad{--c:var(--bad)}.mute{--c:var(--mute)}
.where{font:12px ui-monospace,Menlo,monospace;margin:4px 0}p{margin:6px 0}
.comment{border-left:3px solid var(--line);padding:6px 10px;margin-top:10px;background:var(--bg);border-radius:0 4px 4px 0;white-space:pre-wrap}
.comment::before{content:"Draft comment";display:block;font-size:11px;text-transform:uppercase;letter-spacing:.05em;color:var(--mute)}
img{width:100%;border:1px solid var(--line);border-radius:4px;display:block;margin-bottom:8px}
code{font:13px ui-monospace,Menlo,monospace;background:var(--bg);padding:1px 4px;border-radius:4px}"""


def prose(text: str) -> str:
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", html.escape(text))


def embedded(path: Path) -> str:
    """The image as a data URI. A GIF keeps its frames; anything else is scaled down and stored as JPEG."""
    if not path.is_file():
        raise FileNotFoundError(f"report image missing: {path}")
    if path.suffix.lower() == ".gif":
        return "data:image/gif;base64," + base64.b64encode(path.read_bytes()).decode()
    with tempfile.TemporaryDirectory() as d:
        out = Path(d) / "i.jpg"
        subprocess.run(["sips", "-s", "format", "jpeg", "-s", "formatOptions", "75", "-Z", str(WIDTH), str(path),
                        "--out", str(out)], capture_output=True, check=True)
        return "data:image/jpeg;base64," + base64.b64encode(out.read_bytes()).decode()


def row(r: dict, base: Path, embed=embedded) -> str:
    images = "".join(f'<img loading="lazy" alt="{html.escape(r["title"])}" src="{embed(base / i)}">' for i in r.get("images") or [])
    tag = r.get("tag") or ""
    left = (f'<span class="id">{html.escape(r["id"])}</span>' if r.get("id") else "") + f'<span class="title">{prose(r["title"])}</span>'
    left += f'<span class="tag">{html.escape(tag)}</span>' if tag else ""
    left += f'<div class="where">{html.escape(r["where"])}</div>' if r.get("where") else ""
    left += "".join(f"<p>{prose(p)}</p>" for p in (r.get("text") or "").split("\n\n") if p.strip())
    left += f'<div class="comment">{prose(r["comment"])}</div>' if r.get("comment") else ""
    return (f'<div class="row {TAG_COLOURS.get(tag.lower(), "")}{"" if images else " text-only"}"><div>{left}</div>'
            + (f"<div>{images}</div>" if images else "") + "</div>")


def build(spec: dict, base: Path, embed=embedded) -> str:
    links = "".join(f'<a href="{html.escape(l["url"])}">{html.escape(l["label"])}</a>' for l in spec.get("links") or [])
    body = f'<h1>{html.escape(spec["title"])}</h1><div class="sub">{prose(spec.get("subtitle") or "")} {links}</div>'
    body += f'<div class="verdict">{prose(spec["verdict"])}</div>' if spec.get("verdict") else ""
    for s in spec["sections"]:
        body += f'<h2>{html.escape(s["heading"])}</h2>'
        body += f'<p class="note">{prose(s["note"])}</p>' if s.get("note") else ""
        if not s.get("rows") and not s.get("note"):
            raise ValueError(f'section "{s["heading"]}" has no rows and no note saying what was checked')
        body += "".join(row(r, base, embed) for r in s.get("rows") or [])
    return (f'<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,'
            f'initial-scale=1"><title>{html.escape(spec["title"])}</title><style>{CSS}</style>{body}</html>')


def main(argv: list[str]) -> str:
    spec_path = Path(argv[0]).resolve()
    out = Path(argv[1]).resolve() if len(argv) > 1 else spec_path.with_suffix(".html")
    out.write_text(build(json.loads(spec_path.read_text()), spec_path.parent))
    return str(out)


if __name__ == "__main__":
    page = build({"title": "T", "verdict": "fine", "sections": [
        {"heading": "Findings", "rows": [{"id": "R1", "title": "a `b` <c>", "tag": "Blocking", "images": ["x.png"],
                                          "comment": "wdyt?"}]},
        {"heading": "Reuse", "note": "checked `utils/`, nothing"}]}, Path("."), embed=lambda p: "data:x")
    assert 'class="row bad"' in page and "<code>b</code> &lt;c&gt;" in page and 'src="data:x"' in page
    assert "Draft comment" in CSS and "wdyt?" in page and "checked <code>utils/</code>, nothing" in page
    try:
        build({"title": "T", "sections": [{"heading": "Reuse"}]}, Path("."))
        raise SystemExit("an empty section must be refused")
    except ValueError:
        pass
    print("ok")
