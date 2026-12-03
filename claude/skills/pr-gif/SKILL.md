---
name: pr-gif
description: Record a smooth GIF of a UI interaction (visible cursor gliding to and clicking the changed control) and embed it in a GitHub PR description. Use when asked to add a GIF, demo, recording or animation of a change to a PR body or release note, or to redo/smooth an existing PR GIF.
---

# PR GIF

Record with `agent-browser` (the agents' Chrome on :9223 from `bin/agent-chrome`, one `--session <ticket>`),
convert with `ffmpeg`, host on GitHub `user-attachments`, embed in the PR body with `gh pr edit`.

## 1. Plan the take

- Serve the change (`greed up <key>`; wait for the UI and API to answer).
- Pick dev data that shows the state. One take = one short story: rest → glide → click → hold on the result.
- **Never click anything with an external side effect** (creates a Jira issue, sends mail, writes prod data).
  Stop the take at the control the change adds, or before the irreversible click.

## 2. Record

```bash
ab() { agent-browser --session <key> "$@"; }
SP=<scratchpad>
ab tab new <url>; ab wait --load networkidle; sleep 2

# centre of the first click target
ab eval "const r=document.querySelector('<sel>').getBoundingClientRect(); JSON.stringify({x:Math.round(r.x+r.width/2),y:Math.round(r.y+r.height/2)})"

ab record start $SP/take.webm --fps 60 --cursor
ab mouse move <sx> <sy>; ab mouse move <sx+2> <sy+1>   # second move makes the cursor overlay appear at rest
sleep 0.8
ab mouse move <x> <y> --human --seed 7 --duration 700 --steps 60
sleep 0.4
ab mouse down; sleep 0.12; ab mouse up                 # down/up, not `click <sel>` — click teleports the cursor
sleep 1.8                                               # hold on the result
ab record stop
ab tab close; ab close
```

- **Start point for the first click: close to the target**, about 120–180 px away, approaching from up-left
  (e.g. `sx = x-130, sy = y-90`). A long first glide reads as wandering and costs frames.
- Later clicks in the same take: glide target-to-target with `--human`, `--duration` ~500–900 ms scaled to distance,
  ~0.3–0.5 s pause before each click.
- Verify the state changed (`ab eval` the element) before converting.

## 3. Convert

```bash
cd $SP
ffmpeg -y -v error -ss 0.45 -i take.webm -vf "crop=<w>:<h>:<x>:<y>,fps=25,scale=800:-1:flags=lanczos,split[a][b];[a]palettegen=stats_mode=diff[p];[b][p]paletteuse=dither=sierra2_4a:diff_mode=rectangle" demo.gif
```

- `-ss 0.45` trims the cursor-less lead-in frames.
- `fps=25`: GIF delays are in 1/100 s, so 25 (or 50) plays evenly; 30 jitters.
- Crop to the region containing the start point, the path and the result plus some context (viewport is 1600x1000).
- Aim for ≤ ~2 MB; shorten the hold or tighten the crop before dropping fps.
- Check it: first frame (`ffmpeg -i demo.gif -frames:v 1 first.png`) shows the cursor, and a contact sheet
  (`-vf "select='not(mod(n\,12))',scale=400:-1,tile=4x2" -frames:v 1 sheet.png`) shows a smooth path ending on the clicked state.

## 4. Upload and embed

GitHub's API cannot upload images; use the PR page's comment box to get a `user-attachments` URL **without posting**:

```bash
ab tab new https://github.com/<org>/<repo>/pull/<n>; ab wait --load networkidle
ab upload '#fc-new_comment_field' $SP/demo.gif
# poll until the textarea holds the <img ... src="https://github.com/user-attachments/assets/..."> tag
ab eval "document.querySelector('#new_comment_field').value"
# clear the draft so nothing gets posted
ab eval "const t=document.querySelector('#new_comment_field'); t.value=''; t.dispatchEvent(new Event('input',{bubbles:true})); 'cleared'"
ab tab close; ab close
```

Then `gh pr view <n> --json body --jq .body > cur.md`. Each GIF's `alt` names the screen it shows. A redo
replaces the `<img>` with that `alt` in place; a new one goes under the release-note text as
`<img width="800" alt="<screen>" src="<url>" />`. `gh pr edit <n> --body-file new.md`, then confirm nothing
is doubled: `gh pr view <n> --json body --jq .body | grep -oE '(alt|src)="[^"]*"' | sort | uniq -d` prints nothing.
