---
name: pr-gif
description: Record a smooth GIF of a UI interaction (visible cursor gliding to and clicking the changed control) and embed it in a GitHub PR description. Use when asked to add a GIF, demo, recording or animation of a change to a PR body or release note, or to redo/smooth an existing PR GIF.
---

# PR GIF

Record with Vibium (`greed browser <key>` starts the ticket's signed-in browser) and `take.py`, convert with `ffmpeg`, host on GitHub `user-attachments`, embed in the PR body with `gh pr edit`.

## 1. Plan the take

- Serve the change (`greed up <key>`; wait for the UI and API to answer).
- Pick dev data that shows the state. One take = one short story: rest → glide → click → hold on the result.
- **Never click anything with an external side effect** (creates a Jira issue, sends mail, writes prod data).
  Stop the take at the control the change adds, or before the irreversible click.

## 2. Record

```bash
greed browser <key>
vb() { vibium --session <key> "$@"; }
SP=<scratchpad>
vb page new <url>; vb wait load; sleep 2

# centre of each click target
vb eval "const r=document.querySelector('<sel>').getBoundingClientRect(); JSON.stringify({x:Math.round(r.x+r.width/2),y:Math.round(r.y+r.height/2)})"

# glides from <sx,sy> to each target in turn and clicks it, then holds on the result
python3 ~/.claude/skills/pr-gif/take.py <key> $SP/take <sx,sy> <x,y> [<x2,y2> ...] --hold 1.8
```

- Chrome gives Vibium no video, so `take.py` captures a frame per mouse step and writes `frames.txt` with each
  frame's duration. Glides play smoothly at 25 fps; the hold plays in real time at the capture rate.
- A hover animation during a glide plays faster than it really is. Show such a change with a hold instead.
- **Start point for the first click: close to the target**, about 120–180 px away, approaching from up-left
  (e.g. `sx = x-130, sy = y-90`). A long first glide reads as wandering and costs frames.
- Later clicks in the same take: list the targets in order; it glides from one to the next.
- Verify the state changed (`vb eval` the element) before converting.

## 3. Convert

```bash
cd $SP
ffmpeg -y -v error -f concat -safe 0 -i take/frames.txt -vf "crop=<w>:<h>:<x>:<y>,fps=25,scale=800:-1:flags=lanczos,split[a][b];[a]palettegen=stats_mode=full[p];[b][p]paletteuse=dither=sierra2_4a:diff_mode=rectangle" demo.gif
```

- `fps=25`: GIF delays are in 1/100 s, so 25 (or 50) plays evenly; 30 jitters.
- Crop to the region containing the start point, the path and the result plus some context (viewport is 1600x1000).
- Aim for ≤ ~2 MB; shorten the hold or tighten the crop before dropping fps.
- Check it: first frame (`ffmpeg -i demo.gif -frames:v 1 first.png`) shows the cursor, and a contact sheet
  (`-vf "select='not(mod(n\,12))',scale=400:-1,tile=4x2" -frames:v 1 sheet.png`) shows a smooth path ending on the clicked state.

## 4. Upload and embed

GitHub's API cannot upload images; use the PR page's comment box to get a `user-attachments` URL **without posting**:

```bash
vb page new https://github.com/<org>/<repo>/pull/<n>; vb wait load; sleep 2
vb upload '#fc-new_comment_field' $SP/demo.gif
# poll until the textarea holds the <img ... src="https://github.com/user-attachments/assets/..."> tag
vb eval "document.querySelector('#new_comment_field').value"
# clear the draft so nothing gets posted
vb eval "const t=document.querySelector('#new_comment_field'); t.value=''; t.dispatchEvent(new Event('input',{bubbles:true})); 'cleared'"
greed browser <key> --stop
```

Then `gh pr view <n> --json body --jq .body > cur.md`. Each GIF's `alt` names the screen it shows. A redo
replaces the `<img>` with that `alt` in place; a new one goes under the release-note text as
`<img width="800" alt="<screen>" src="<url>" />`. `gh pr edit <n> --body-file new.md`, then confirm nothing
is doubled: `gh pr view <n> --json body --jq .body | grep -oE '(alt|src)="[^"]*"' | sort | uniq -d` prints nothing.
