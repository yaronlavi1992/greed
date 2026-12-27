#!/usr/bin/env python3
"""Records a cursor gliding to and clicking targets, frame by frame, in a running Vibium session.
  take.py <session> <out-dir> <start x,y> <target x,y>... [--hold SECONDS]
Writes numbered PNGs and frames.txt, an ffmpeg concat list. Glide frames play at 25 fps however long each
took to capture; frames after a click keep their real timing."""
import argparse
import subprocess
import time
from pathlib import Path

STEP = 0.04
CURSOR = """(() => {
  document.getElementById('take-cursor')?.remove();
  const c = document.createElement('div');
  c.id = 'take-cursor';
  c.style.cssText = 'position:fixed;left:0;top:0;z-index:2147483647;pointer-events:none';
  c.innerHTML = '<svg width="22" height="28" viewBox="0 0 22 28"><path d="M2 2v20l5-5 4 9 4-2-4-8h8z" fill="#111" stroke="#fff" stroke-width="1.5"/></svg>';
  document.documentElement.append(c);
  document.addEventListener('mousemove', e => { c.style.transform = `translate(${e.clientX - 2}px,${e.clientY - 2}px)`; }, true);
})()"""


def point(text):
    x, y = text.split(",")
    return float(x), float(y)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("session")
    p.add_argument("out", type=Path)
    p.add_argument("start", type=point)
    p.add_argument("targets", type=point, nargs="+")
    p.add_argument("--hold", type=float, default=1.8)
    a = p.parse_args()
    a.out.mkdir(parents=True)
    frames = []

    def vb(*args):
        subprocess.run(["vibium", "--session", a.session, *map(str, args)], check=True, stdout=subprocess.DEVNULL)

    def shot(duration):
        name = f"{len(frames):04d}.png"
        vb("screenshot", "-o", a.out / name)
        frames.append([name, duration])

    def hold(seconds):
        end = time.monotonic() + seconds
        while (began := time.monotonic()) < end:
            shot(0)
            frames[-1][1] = time.monotonic() - began

    vb("eval", CURSOR)
    x, y = a.start
    vb("mouse", "move", round(x), round(y))
    shot(0.8)
    for tx, ty in a.targets:
        steps = max(8, min(22, round(((tx - x) ** 2 + (ty - y) ** 2) ** 0.5 / 14)))
        for i in range(1, steps + 1):
            t = i / steps
            ease = t * t * (3 - 2 * t)
            vb("mouse", "move", round(x + (tx - x) * ease), round(y + (ty - y) * ease))
            shot(STEP)
        frames[-1][1] = 0.4
        vb("mouse", "down")
        vb("mouse", "up")
        x, y = tx, ty
        hold(a.hold if (tx, ty) == a.targets[-1] else 0.4)
    vb("eval", "document.getElementById('take-cursor').remove()")
    lines = [f"file '{n}'\nduration {d:.3f}" for n, d in frames]
    (a.out / "frames.txt").write_text("\n".join([*lines, f"file '{frames[-1][0]}'"]) + "\n")
    print(f"{len(frames)} frames, {sum(d for _, d in frames):.1f}s: {a.out / 'frames.txt'}")


main()
