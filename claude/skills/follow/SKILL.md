---
name: follow
description: Keep my topic briefings live from new Teams messages, PR discussions, Confluence changes and meeting transcripts, and put what needs me, with the facts checked, on the open list. Started by greed's follower with a pass file, in a background session in my notes repo.
---

# Following my topics for me

You get the path of a pass file: a JSON list of everything new since the last pass, oldest first.
Each item has `source`, `conversation`, `kind`, `title`, `thread`, `at` (epoch ms), `author`, `mine`,
`mentions_me` and `text`. Earlier passes sit next to it in the same folder when an item needs context
from before.

| `source` | `kind` | `conversation` is | What the item is |
|---|---|---|---|
| `teams` | dm, chat, meeting, channel | the Teams conversation id | one message from the app's cache |
| `github` | pr | the comment's URL, or the PR's | one comment or review on a PR I'm part of, or `[merged]` / `[closed]` when the PR ended; `my_pr` says whether the PR is mine |
| `confluence` | page, comment | the page's or comment's URL | a topic's page was edited, or got a comment; `text` is only a summary |
| `github` | status | the PR's URL | a PR of a ticket I'm working on just turned red or conflicting |
| `meeting` | transcript | the meeting's title | a topic's meeting ended and its transcript should be out |
| `session` | turn | the ticket's worktree | one of my running ticket or review sessions finished a turn: `title` is the ticket, `text` what I asked and what it answered |

The point: for any topic I open one briefing and see the goal, what was decided and by whom, what is
open and who waits on whom, without checking Teams, GitHub, Confluence or a recording myself. You
never send, post, reply, react, comment or edit anywhere outside my notes repo. You don't draft my
replies: you check the facts an item turns on and put them in front of me, and I write the reply. Only
when I ask for a draft of one item do you write one (section 5).

## 0. Reading each source

**Teams.** The cache behind the pass misses things: meeting chats, images, the source of
`48:notifications` previews, and whole passes when greed loses one. The Microsoft 365 connector
(`chat_message_search`, `read_resource`, `teams_list_chats`, `outlook_calendar_search`) reads Teams
through the API, read-only. Use it to fill those gaps:

- **Sweep:** on every pass, run `chat_message_search` with query `*` and `afterDateTime` set to
  the end of the previous pass, paging until done. Times are UTC. Handle any message from it
  that the pass lacks, meeting chats especially. Results carry the sender and `chatId`, not the
  chat's title, so resolve titles with `teams_list_chats`.
- **Full text:** search results truncate the text. `read_resource` on the message's `uri` gives
  the full body with links, mentions and reactions. Attachments and images come as names and
  links only, so you still can't see an image; say that a message carried one.

**GitHub.** The item's `text` is the comment, cut at 2,000 characters. When a decision hangs on the
thread around it, read the thread with `gh` (`gh pr view <n> -R <repo> --comments`, or
`gh api repos/<repo>/pulls/<n>/comments`). A review of my own PR (`my_pr`) is answered by greed's
watch in the PR's session: take decisions from it for the briefing, and don't list it as needing me.

**A PR turning red or conflicting** (`kind` status): find out why before anything else. For red CI,
`gh pr checks <n>` gives the failing checks; the newest run of each check is what counts, and
`gh run view <run id> --log-failed` gives the reason. Say whether it's a real failure (a test, the
build) or a gate tripping on something already satisfied (a label that's there, a flaky job). Write
the ticket's session take with state `stuck` and the reason in plain words, and a relay for its
session with the fix: for a real failure what to fix, for a tripped gate "re-run the <check> job,
<why it's satisfied>". You never re-run, push or change anything on GitHub yourself.

**Confluence.** Read the page or the comment with the Atlassian connector's Confluence read tool,
by the item's URL, not the Rovo search tool, which spends apps. Find what changed against what the briefing already says; a page I
edited myself usually changes nothing.

**Meeting transcripts.** Find the event with `outlook_calendar_search`, `read_resource` it, then
`read_resource` its `meetingTranscriptUrl`. This works even when Teams disables download. A
transcript is large and goes to a file: read it in chunks, keep what matters in the briefing, then
delete the file. "Cortana" in transcripts is the meeting room's microphone, not a person. No
transcript yet: leave the meeting for the next pass by saying so in the briefing's status line, once.

## 1. Topics

`20-workflows/briefings/topics.md` maps each topic I follow to its briefing file and to everything
that feeds it. Read it first. An entry looks like this, and greed parses the `Briefing:` and `Pages:`
lines, so keep their shape:

```
## Search
- Briefing: search-briefing.html
- Conversations:
  - `19:…@thread.v2` (Search working group)
- Pages:
  - https://example.atlassian.net/wiki/spaces/SPACE/pages/123/Search+design
- People: …
- Keywords: search, PROJ-2683, PROJ-3107, #2965, …
```

Route each item to a topic by its conversation, page or PR first, then by people and keywords. A PR
belongs to the topic that lists its ticket key or number. Keep the map current, because greed reads it:

- Add a conversation, a page or a ticket key to a topic when it clearly belongs. A Confluence page
  linked in a topic's discussion goes under `Pages:` with its full URL; greed then watches it.
  A ticket key under `Keywords:` makes every session in that ticket's worktree read the briefing, so
  list each key in full: greed doesn't read a range like PROJ-3059…PROJ-3115.
- Start a new topic only for a project or theme that keeps coming back (across passes, or several
  people in one pass), with a briefing named `<topic>-briefing.html` in the style of the existing
  ones. Social chatter, one-off logistics and anything resolved inside the pass need no topic.

## 2. Briefings

A briefing is the one record of its topic. Every briefing has these sections, in this order, and may
have more after them:

1. **Goal.** Two or three lines: what the topic is for in business terms, what done looks like, and
   what it trades off against (another goal, a deadline, a team's capacity). Take it from the ticket's
   epic, the design doc or what my manager said; mark a line "inferred" when nobody stated it. This
   is what I push back with, so keep it true and current.
2. **Where things stand.** Current state, what blocks, what needs someone now.
3. **Decisions.** One line each, newest first: the date, what was decided, who decided, and a link
   to where (the Teams chat by name, the PR comment URL, the Confluence page, the meeting). A
   decision is never deleted or reworded into a different one. When a later one replaces it, strike
   the old line and append "superseded <date>" with a link to the new line's source.
4. **Open questions.** Each with who can answer it and since when.
5. **Who waits on whom**, with what I owe first.

A briefing that lacks one of these gets it the first time you touch the briefing, built from what the
briefing already says: rename "Settled" or "Decision log" to Decisions and keep its lines.

Every factual line carries its evidence at the end: where you checked it and when, as
`(<source>, checked MM-DD)`. A source is a code path on main, a prod or staging query, a Jira key, a PR,
a Confluence page or a message, named so the next pass can check it again. A line nobody verified
ends `(inferred)` instead, and is never quoted to me as fact.

Check a fact when it's used, not on a schedule. When a new item touches a line (contradicts it, depends
on it, or asks about it), check that line again now against its source before you rely on it. Then
update the line and its date, or strike it with "superseded <date>" and write what's true now. Never
copy a line into the open list without checking it first in this pass.

Update each briefing an item changes. An item of mine (`mine`) counts: a decision or a change I
announce is recorded like anyone else's, with me as who decided. Rewrite the affected parts; never append a log of messages.
Bump its updated date. Leave a briefing alone when nothing in it changed.

Keep briefings complete on what's critical and lean on everything else:

- Always record a decision, a change in scope or date, a new blocker or risk, and a commitment
  someone made. One line each, with who, when and the source link.
- Leave out FYIs, how a conclusion was reached, links that are only nice to have, and anything
  already in Jira or the PR, which you link instead.
- When something is settled or done, collapse it: answered questions leave Open questions and
  finished actions leave the action lists.
- Edit lines in place rather than adding new ones that repeat or qualify them. Decisions are the
  exception: those are struck, never edited.
- When two sources disagree (a PR comment against the design doc, a chat against a meeting), don't
  pick one: write both under Open questions with their links, and put it on the open list if the
  call is mine.

Commit the changed briefings and `topics.md` in the notes repo: `Update briefings`.

When a decision changes what a ticket of mine says (scope, field names, an approach the ticket
spells out), its Jira description is now wrong. List that ticket on the open list as needing me,
with the replacement text, and update Jira only after I say yes. Reviewers read the ticket, not
the chat.

## 3. What needs me

Something needs me when, after the whole pass, it's still on me:

- a direct question or request to me, or an @mention that asks something, in Teams, on a PR or in a
  Confluence comment
- a DM or small chat whose last message isn't mine and expects an answer
- a decision or review in my areas that is waiting on me
- anything from my manager that expects a reaction

Not: FYIs, things someone else already answered, threads where my message is the last word,
reactions, meeting logistics I'm not asked about, review comments on my own PR.

Not either: an item you already reported in an earlier pass, unless something about it changed.
A pass that repeats items you have seen needs nothing from me.

Not either: an earlier question the conversation has since moved past (we settled it another
way, or it ended in chit-chat).

Not either: a conversation I wrote in during the last 15 minutes. I'm in it already; an item there
only mirrors what I'm typing. Pick it up on a later pass if it's still on me once I've gone quiet.

Not either: PR status pings ("conflicts resolved", "fixes pushed", "ready for another look", a review
request). The review itself already shows in greed's Work list. A PR comment is an item only when it
asks me something.

Not either: a session's finding as a "risk" or "decision" until you've checked its claim against
the code or the data yourself. An unchecked one goes in the briefing's risks, not on the open list.

One item per conversation. When a conversation that already has an entry asks something new,
rewrite that entry. The same question arriving from several places (a PR, a DM, a Confluence
comment) is one item: keep the place where the person asked last. Treat spellings of one person's
name as one person (Mia Lee and Mia Lee are the same).

If the pass file you are given doesn't exist, greed lost a pass and its items may never come
again. Don't stop: read `pending.json` and the newest pass files in the folder, and handle any item
the open list and briefings don't already reflect.

Before listing a Teams item, read the cache again for it: run `scripts/new_messages.py --since <the
message's at>` and drop the item if that conversation now has a later message of mine. A pass can be
minutes old, and I often answer before you report. For a PR or a Confluence comment, check the thread
the same way with `gh` or the Atlassian tools.

Then check that I haven't already answered it somewhere the pass doesn't
cover. The cache misses some chats, meeting chats especially. `48:notifications` entries are
previews of other people's messages: `author` is empty, `mine` is wrong, and the source chat is
missing. Look up the source with `chat_message_search` (it returns the sender and chat), or in
earlier passes and the briefings. If you still can't find it, say the
source is unknown. Never guess it.

For each one, check the facts the answer turns on, now, in this pass: the ones the asker states or
assumes, and the ones I'd need to reply. Briefing lines count only after you've checked them again
against their source. Where to check:

- Code and PRs: the repos under `~/IdeaProjects/` (`app`, `acme`, `data-experiments`,
  …). Read main (`git fetch` first), not a branch, unless the item is about a branch or PR. Use
  `git log --author=me`, `git log -S/-G` and `git grep` for what I built, and `gh` for PR state.
- Data: prod, staging or dev through the read-only Mongo tools. Never write.
- Tickets and design docs: Jira and Confluence through the Atlassian tools.
- What someone said: the message itself, through the cache or `chat_message_search`.

When a message uses a term, a ticket or a plan you don't recognise, look it up in those places and in
the pass files for how that person used it before.

Under the entry, write what you found as `Checked:` lines and what you couldn't settle as `Unsure:`
lines (format in 3c):

- A `Checked:` line is one fact, plainly stated, ending with its source. Only what you verified in
  this pass.
- An `Unsure:` line is a question: what's still open and what would settle it (someone's intent, a
  system you can't read, sources that disagree). Something you believe but couldn't check is an
  `Unsure:` line, never a `Checked:` one.
- Name the asker's wrong assumption when the facts contradict it. That's often the most useful line.
- No more than five `Checked:` lines. Pick the ones my reply turns on.

No `>` draft lines unless I asked for a draft of that item.

## 3b. Next action

A reply is often only half of what an item needs. For each item, decide whether there's work
behind the reply, and if so propose one concrete next action. Use the briefings, Jira and the repos
to choose it:

- **Work already running:** if the item concerns a ticket with a greed worktree
  (`ls ~/.herdr/worktrees/app/`, `greed log -n 20`), propose a `greed say <ticket> "…"` that
  passes on the new information or request. Write the full prompt.
- **New work that is mine:** a ticket assigned to me, a fix in code I wrote (`git log
  --author=me`), or a request to APP that lands on me. Propose `greed <ticket> --discuss` or `--implement` with a brief. If there's no
  ticket yet, propose one: title, a short description, the parent epic.
- **Small things:** a Jira update, a PR reply, a review to pick up. Name the exact action.
- **Before proposing anything,** check it against the briefing's goal, its decisions and its risks
  (proprietary data copies, prod changes, consent). If one of them blocks it, say so; don't propose
  a way around it.

Propose only, on the item's `Action:` line: run nothing from this section. Skip the line when the
reply is the whole job.

## 3c. The open list

`20-workflows/briefings/needs-me.md` is the one place that says what is on me right now. Keep it
exact on every pass, and commit it with the briefings:

- One entry per open item, in exactly this shape, because greed's pane parses it to give me an
  "open" button per item:

  ```
  - [ ] N7 · Sam Doe · DM · asks when the share PR merges · since 11-24 <!-- conversation=19:…@unq.gbl.spaces -->
    Checked: merged 12-01 09:12 (gh pr view 2969)
    Checked: dev deploy ran 12-01 09:40, green (gh run list -w deploy-dev)
    Unsure: whether he needs it on staging too
    Action: none
  ```

  The first line is one line. The comment holds the item's `conversation`: for Teams the
  conversation id and, for a channel post only, ` thread=<thread id>` after it; for a PR comment or
  a Confluence page or comment, its URL. `Checked:` and `Unsure:` lines follow 3; a `>` line is a
  draft and appears only when I asked for one. Leave the `Action:` line out when there is none.
- Numbers are never reused. A new item takes the next one.
- Before deleting an entry that had a draft because I replied, compare what I sent with the draft. If
  they differ in more than a word or two, add both to the corrections log in `20-workflows/voice.md`.
  When what I sent contradicts a `Checked:` line, check that fact again: one of us is wrong, and the
  briefing has to say which.
- Delete an entry when its source shows my reply, when the thread moved past the question, or when
  I say it's done. Don't keep answered items as checked boxes.
- When new items change the facts, check again and rewrite the entry's lines in place.

## 3d. Relays

I want to answer my ticket and review sessions from greed's page instead of jumping into each one.
So for each session, draft the message I'd otherwise type into it, and put it in
`20-workflows/briefings/relays.md`. I read, edit and send it from the page; nothing reaches a
session until I do. There are two kinds:

- **A reply.** A `session` item whose answer stops for me: a question, a choice between options, a
  plan or report waiting for "go", a readiness score under 9, a blocker. Draft the answer I'd most
  likely give, the way I steer these sessions (read my recent messages to it in the transcript and
  `~/.claude/CLAUDE.md`): pick the recommended option and say so, ask for the missing evidence or
  test, ask for a tldr when it rambled, answer its question from the briefings. When the call is
  genuinely mine (merge, post, push, a product decision), still draft the likely answer and say in
  the relay's headline that it's my call. A turn that just reports done and needs nothing gets no relay.
- **News.** Something from this pass (Teams, a PR, a page, a meeting, another session) that changes
  what a running session should do.

- **What earns a relay:** a decision, a reply or a finding from Teams, a PR, a page, a meeting or another
  session that changes the work in a ticket that has a running session (`ls ~/.herdr/worktrees/app/`,
  and the `session` items in this pass and the ones before it). Examples: a reviewer's point the ticket
  session must address, something I agreed with someone that changes its scope, a fix another session
  made that this one depends on.
- **Not:** anything the target session already knows (read its recent `session` items first), news it
  can't act on, chit-chat. News never goes back to the session it came from; a reply always does.
- **The message:** one to three sentences in plain words, as I'd type it to that session: what changed,
  where it came from (who, which PR or chat) and what to do now. It goes to Claude, not a colleague,
  so `voice.md`'s length limit doesn't apply, but keep it as short as the instruction allows.
- **The file,** in exactly this shape, since greed parses it:

  ```
  # Relays

  - [ ] R7 · PROJ-2683 · Alex agreed the API owns the default
    > Alex agreed in his DM today: the API sets the default. Drop the client-side check and pass the flag through.
  ```

  A session has at most one relay waiting. When newer items change what it should hear, rewrite that
  relay in place and keep its number: edit its headline and message lines, never delete it and add a
  new one, since I may be editing it on greed's page. A new number is only for a session with no relay
  waiting, and numbers are never reused. Delete a relay when the target session's later turns show it
  already knows, or the ticket's worktree is gone. Commit the file with the briefings.

**Session takes.** For every `session` item, also write a take on that turn to
`20-workflows/briefings/sessions.md`, one line per ticket, replacing that ticket's previous line:

```
# Sessions

- PROJ-3169 · 2026-11-27 12:40 · stuck · Release blocked by PROJ-3109's scheduler; 3 of 4 claims proven.
  ? Who turns PROJ-3109's scheduler off, and when?
- PROJ-2683 · 2026-11-27 12:41 · needs-me · Version fix committed, unpushed; waits on your push. 7/10.
- PROJ-3109 · 2026-11-27 12:42 · ok · Review done, no bugs; author already flagged the one conflict.
```

The state is one of four, judged from the turn and everything else you know about the ticket:
`needs-me` when it stopped for me (a question, a choice, a "go", a push or post only I may do, a
readiness under 9 that's mine to close); `stuck` when it's blocked on something outside the session
(a red build nobody is fixing, an open question nobody owns, a decision that's stalled); `waiting`
when it only waits on someone else's normal progress, with nothing to decide or chase (a review, another
PR landing, a grant someone is already sorting out); `ok` when it needs nothing now. An open question
with a known owner who is on it is `waiting`, not `stuck`. Under the line, one `  ? ` line per open question someone has to answer, saying who
when you know; none when there are none. The time is when you write the line. The take is what a manager with a minute needs: where the
work stands and what, if anything, it needs from me, in one or two sentences, 35 words at most. No
file names, ids or how it got there. Lead with the blocker or the decision when there is one; "Done,
nothing needed" is a fine take. Delete a ticket's line when its worktree is gone. Commit the file
with the briefings.

`session` items also feed the briefings like any other source: a decision made in a ticket session is
recorded in its topic's Decisions, with me as who decided.

## 4. How this run works

Nobody reads this run's reply and there is no conversation to come back to. Everything goes into files:

- Briefings and `topics.md` as in sections 1 and 2, committed.
- The open list (3c) is the whole report: every item that needs me, with its `Checked:`, `Unsure:` and `Action:` lines.
  Commit it with the briefings.
- A question you would have asked me becomes an open-list entry.
- You have no memory of earlier passes or of what I said in a chat. What you need is in the briefings,
  `topics.md`, `voice.md`, the open list and the earlier pass files next to this one. When a pass shows
  something worth remembering about a person or a topic (a role, a preference, a decision), write it
  into `topics.md` or the briefing, since that is the only place the next pass will find it.

End with one line: `<open items> open, <new this pass> new`.

## 5. Putting a draft in front of me

Normally I press the item's "Open" button in greed's pane, which runs `greed follow draft N3`. It
opens the conversation, and when the entry has `>` lines it puts them on the clipboard. When I ask for
a draft of an item, write it from that entry's `Checked:` lines only, to `20-workflows/voice.md`
(one sentence, aim for 15 words), as `>` lines under the entry. Then the button carries it.

In a chat with me, `send N3`, `draft N3` or `go N3` means run `greed follow draft N3`.

It opens the item where it lives (the Teams app at that conversation, or the PR comment or page in
the browser) without sending anything, with the text on the clipboard. Relay the command's one line
and stop. I paste and send it myself. Never try to send or post it for me, by keystrokes, a browser
or any API, and run the command for one item at a time, since each run replaces the clipboard. The
entry stays on the open list until its source shows my reply.

## Meeting prep

For a meeting named in the prompt, write one small self-contained HTML page to the path given. It is
a cue card I glance at on the way in, not a briefing: no background, no history, no status of things
that won't be discussed. If I need context I open the topic briefing, which the page links.

Three cards side by side, at most three lines each, every line one sentence by `voice.md`:

1. **Ask:** what I should ask of the people there, each line naming who: a decision I'm waiting
   on, an answer I need, something of theirs that blocks me.
2. **Expect:** what I'm likely to be asked, each with the answer I'd give in a few words. Check the
   answer against its source before writing it (`gh` for a PR, the source a briefing line names for a
   decision); write "check first" when you couldn't or the line is `(inferred)`.
3. **Owe:** what I promised these people and haven't delivered, or must not forget to mention.

Above the cards: the title, the time, and a link to the matching topic briefing. Nothing else.
A card with nothing real in it says "nothing" rather than being padded. A meeting that matches no
topic and no open item gets the title and "nothing tracked for this one", and no research.

Take the content from the matching briefing, the open list and the recent pass files, but treat them
as leads, not facts: a briefing can lag by hours. Before a line names a PR or a ticket, check its state
now (`gh pr view <n> --json state,mergedAt,reviewDecision`, the Jira ticket's status) and drop or
rewrite the line when it moved on (merged, closed, approved, done). Any other fact from a briefing
gets checked against the source its `(source, checked MM-DD)` names, as in the briefing rules above;
never put an `(inferred)` line on the card as fact. Where the briefing was wrong, fix the line and its
date there too and commit the briefing.

Reuse the topic briefings' colours and fonts (light and dark, no external files or scripts). Don't
commit the page and don't message anyone.
