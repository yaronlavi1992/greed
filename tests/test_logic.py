import json
import re

import pytest

from greed import (
    browser,
    chrome_import,
    config,
    follow,
    github,
    goals,
    hooks,
    oncall,
    otel,
    panes,
    sh,
    stack,
    watch,
    web,
    worktree,
)

ME = "me"


def pr(**kw):
    base = {"number": 1, "title": "t", "isDraft": False, "headRefName": "PROJ-1-x", "headRefOid": "h2",
            "baseRefName": "main", "author": {"login": "other"}, "assignees": [], "url": "u",
            "commits": [{"authors": [{"login": "other"}]}], "reviewRequests": [], "reviews": [],
            "mergeable": "MERGEABLE", "reviewDecision": "", "statusCheckRollup": []}
    base.update(kw)
    return base


def word(p, fb=None, assessed=lambda n, i: False):
    return github.status_word(p, ME, fb or {}, assessed)


def test_status_words_follow_the_first_rule_that_applies():
    assert word(pr(mergeable="CONFLICTING", author={"login": ME})) == ("conflict", "watch")
    assert word(pr(statusCheckRollup=[{"status": "IN_PROGRESS"}])) == ("ci run", "others")
    assert word(pr(isDraft=True, author={"login": ME})) == ("draft", "me")
    assert word(pr(reviewRequests=[{"login": ME}])) == ("review", "me")
    reviewed = {"author": {"login": ME}, "state": "APPROVED", "submittedAt": "2026-01-01T00:00:00Z", "commit": {"oid": "h2"}}
    asked = {"author": {"login": ME}, "state": "CHANGES_REQUESTED", "submittedAt": "2026-01-01T00:00:00Z", "commit": {"oid": "h1"}}
    noted = {"author": {"login": ME}, "state": "COMMENTED", "submittedAt": "2026-01-02T00:00:00Z", "commit": {"oid": "h2"}}
    assert word(pr(assignees=[{"login": ME}], reviews=[asked, noted])) == ("waiting", "others"), "my changes request still stands"
    assert word(pr(assignees=[{"login": ME}], reviews=[noted])) == ("review", "me"), "comments only: my verdict is still due"
    assert word(pr(assignees=[{"login": ME}], reviews=[reviewed])) == ("waiting", "others")
    assert word(pr(reviewDecision="APPROVED", author={"login": ME})) == ("approved", "me")
    assert word(pr(author={"login": ME}), {1: {"id": 9, "at": 0}}) == ("feedback", "watch")
    assert word(pr(author={"login": ME}), {1: {"id": 9, "at": 0}}, lambda n, i: True) == ("feedback", "me")
    assert word(pr(reviewDecision="CHANGES_REQUESTED", author={"login": ME})) == ("changes", "watch")
    assert word(pr(statusCheckRollup=[{"conclusion": "FAILURE"}], author={"login": ME})) == ("failing", "watch")
    assert word(pr(assignees=[{"login": "x"}])) == ("waiting", "others")
    assert word(pr(author={"login": ME})) == ("unassigned", "me")


def test_review_is_due_when_asked_or_moved_since_my_review():
    assert github.review_due(pr(reviewRequests=[{"login": ME}]), ME)
    assert github.review_due(pr(assignees=[{"login": ME}]), ME)
    old = {"author": {"login": ME}, "state": "COMMENTED", "submittedAt": "2026-01-01T00:00:00Z", "commit": {"oid": "h1"}}
    assert github.review_due(pr(reviews=[old]), ME)
    assert not github.review_due(pr(reviews=[{**old, "commit": {"oid": "h2"}}]), ME)
    assert not github.review_due(pr(author={"login": ME}, reviewRequests=[{"login": ME}]), ME)
    assert not github.review_due(pr(), ME)


def test_review_starts_when_the_author_says_ready_or_the_head_sits_still():
    at = lambda minute: f"2026-01-01T00:{minute:02d}:00Z"
    now = lambda minute: github.ts(at(minute))
    head = pr(commits=[{"authors": [{"login": "other"}], "committedDate": at(10)}])
    green = {**head, "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS", "startedAt": at(10)}]}
    red = {**head, "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "FAILURE", "startedAt": at(10)}]}
    asked = lambda minute, who=ME: {"__typename": "ReviewRequestedEvent", "createdAt": at(minute), "requestedReviewer": {"login": who}}
    assert github.review_wait(red, ME, [asked(11)], now(11)) == 0
    assert github.review_wait(head, ME, [{"__typename": "ReadyForReviewEvent", "createdAt": at(12)}], now(12)) == 0
    assert github.review_wait(head, ME, [asked(5)], now(11)) > 0, "a request before the last push says nothing about it"
    assert github.review_wait(head, ME, [asked(11, "someone-else")], now(11)) > 0
    assert github.review_wait(green, ME, [], now(14)) > 0 and github.review_wait(green, ME, [], now(15)) == 0
    assert github.review_wait(head, ME, [], now(19)) > 0 and github.review_wait(head, ME, [], now(20)) == 0
    assert github.review_wait(red, ME, [], now(39)) > 0 and github.review_wait(red, ME, [], now(40)) == 0
    late = {**green, "statusCheckRollup": [{"status": "COMPLETED", "conclusion": "SUCCESS", "startedAt": at(30)}]}
    assert github.review_wait(late, ME, [], now(31)) > 0, "an old commit pushed late counts from its first check"


def test_a_pr_whose_last_commit_is_mine_counts_as_mine():
    assert github.mine(pr(commits=[{"authors": [{"login": ME}]}]), ME)


def node(threads=(), reviews=(), comments=(), pushed="2026-01-01T00:00:00Z"):
    return {"number": 7, "reviewThreads": {"nodes": list(threads)}, "reviews": {"nodes": list(reviews)},
            "comments": {"nodes": list(comments)}, "commits": {"nodes": [{"commit": {"committedDate": pushed}}]}}


def c(id, at, who="bot", typ="Bot", reacted=False, **kw):
    return {"databaseId": id, "createdAt": at, "author": {"login": who, "__typename": typ},
            "reactionGroups": [{"viewerHasReacted": reacted}], "isMinimized": False, **kw}


def test_feedback_is_the_newest_unanswered_word_not_mine():
    t = {"isResolved": False, "comments": {"nodes": [c(1, "2026-01-02T00:00:00Z")]}}
    assert github.feedback([node([t])], ME)[7]["id"] == 1
    assert github.feedback([node([{**t, "isResolved": True}])], ME) == {}
    reacted = {"isResolved": False, "comments": {"nodes": [c(1, "2026-01-02T00:00:00Z", reacted=True)]}}
    assert github.feedback([node([reacted])], ME) == {}
    review = c(2, "2026-01-03T00:00:00Z", state="COMMENTED", body="<!-- x -->\nfix this")
    assert github.feedback([node(reviews=[review])], ME)[7]["id"] == 2
    assert github.feedback([node(reviews=[{**review, "body": "No findings"}])], ME) == {}
    assert github.feedback([node(reviews=[review], pushed="2026-01-04T00:00:00Z")], ME) == {}
    person = c(3, "2026-01-05T00:00:00Z", who="ana", typ="User")
    assert github.feedback([node(comments=[person])], ME)[7]["id"] == 3
    mine = c(4, "2026-01-06T00:00:00Z", who=ME, typ="User")
    assert github.feedback([node(comments=[person, mine])], ME) == {}


def test_parent_boundary_cuts_only_between_own_and_other_tickets_commits():
    assert watch.parent_boundary([("a", "PROJ-2 fix"), ("b", "PROJ-2 start")], "PROJ-2") is None
    assert watch.parent_boundary([("a", "PROJ-2 fix"), ("b", "PROJ-1 parent"), ("c", "PROJ-1 more")], "PROJ-2") == "b"
    with pytest.raises(ValueError):
        watch.parent_boundary([("a", "PROJ-1 parent"), ("b", "PROJ-2 mine")], "PROJ-2")
    with pytest.raises(ValueError):
        watch.parent_boundary([("a", "PROJ-2 fix"), ("b", "wip")], "PROJ-2")
    assert watch.parent_boundary([("a", "PROJ-20 other"), ("b", "PROJ-1 x")], "PROJ-2") == "a"


def test_ticket_keys_slugs_and_ports(monkeypatch):
    monkeypatch.setattr(worktree.config, "JIRA_PROJECT", "PROJ")
    assert worktree.ticket_key("2690") == "PROJ-2690"
    assert worktree.ticket_key("ml-2949") == "ML-2949"
    assert worktree.slugify("Don't break: the PDF export, again!") == "dont-break-the-pdf-export-again"
    assert len(worktree.slugify("word " * 30)) <= 55
    assert stack.ports("PROJ-2648") == {"fe": 12648, "be": 22648, "debug": 32648, "url": "http://proj-2648.app.localhost"}
    assert stack.ports("main")["fe"] == 3000
    with pytest.raises(SystemExit):
        stack.ports("PROJ-26")


def test_caddyfile_routes_by_the_number_in_the_host():
    assert "^[a-z]+-(\\d{4})\\.app\\.localhost$" in stack.CADDYFILE
    assert "reverse_proxy 127.0.0.1:1{re.ticket.1}" in stack.CADDYFILE


def test_resolving_a_card_moves_it_to_done_and_keeps_the_page():
    board = {"items": [{"title": "A", "col": "needs", "status": "open"}, {"title": "B", "col": "waiting", "status": ""}]}
    text = f'<html><script type="application/json" id="board-data">{json.dumps(board)}</script></html>'
    m = re.search(r'id="board-data">(.*?)</script>', text, re.S)
    out = oncall.resolve_in(text, m, board, "A", "Mon 11-09")
    data = json.loads(re.search(r'id="board-data">(.*?)</script>', out, re.S)[1])
    a = data["items"][0]
    assert a["col"] == "done" and a["resolvedByMe"] and a["status"].startswith("Resolved by me Mon 11-09")
    assert data["items"][1]["col"] == "waiting" and out.startswith("<html>") and out.endswith("</html>")
    with pytest.raises(SystemExit):
        oncall.resolve_in(text, m, board, "nope", "x")


def test_goal_topics_match_on_two_words_in_a_row():
    assert goals.topic_match("Bulk editing in document editor", "bulk-editing rollout")
    assert not goals.topic_match("editing bulk", "bulk editing")
    doc = [{"type": "heading", "content": [{"type": "text", "text": "This week"}]},
           {"type": "bulletList", "content": [{"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "Bulk editing rollout"}]}]}]},
           {"type": "heading", "content": [{"type": "text", "text": "People"}]},
           {"type": "bulletList", "content": [{"type": "listItem", "content": [
               {"type": "paragraph", "content": [{"type": "text", "text": "Me"}]},
               {"type": "bulletList", "content": [{"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "bulk editing"}]}]},
                                                  {"type": "listItem", "content": [{"type": "paragraph", "content": [{"type": "text", "text": "on-call"}]}]}]}]}]}]
    assert goals.parse(doc, "Me") == [{"text": "bulk editing", "week": True}, {"text": "on-call", "week": False}]


def test_otlp_json_points_carry_name_value_and_session():
    body = {"resourceMetrics": [{"resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "claude-code"}}]},
            "scopeMetrics": [{"metrics": [{"name": "claude_code.cost.usage", "sum": {"dataPoints": [
                {"asDouble": 0.5, "timeUnixNano": "1700000000000000000",
                 "attributes": [{"key": "session.id", "value": {"stringValue": "s1"}}]}]}}]}]}]}
    (at, name, value, session, attrs), = otel.points(body)
    assert (name, value, session, at) == ("claude_code.cost.usage", 0.5, "s1", 1700000000.0)
    assert json.loads(attrs)["service.name"] == "claude-code"



def test_pr_discussion_becomes_follower_items_without_bots_or_old_notes():
    at = lambda minute: f"2026-01-01T00:{minute:02d}:00Z"
    note = lambda minute, login, body, kind="User", **kw: {"createdAt": at(minute), "url": f"u{minute}", "body": body,
                                                          "author": {"__typename": kind, "login": login}, **kw}
    node = {"number": 7, "title": "feat", "url": "u", "repository": {"nameWithOwner": "o/r"}, "author": {"login": ME},
            "comments": {"nodes": [note(1, "jon", "old"), note(5, "jon", f"@{ME} which field?"), note(6, "bot", "x", "Bot"),
                                   note(7, "claude", "review"), note(8, ME, "statusField")]},
            "reviews": {"nodes": [{"submittedAt": at(9), "url": "r9", "body": "", "state": "APPROVED", "author": {"__typename": "User", "login": "an"},
                                   "comments": {"nodes": [note(9, "an", "rename this", path="a/B.java")]}},
                                  {"submittedAt": None, "url": "r", "body": "pending", "state": "PENDING", "author": {"login": ME}, "comments": {"nodes": []}}]}}
    got = github.discussed([{}, node], ME, github.ts(at(2)))
    ended = {**node, "mergedAt": at(10), "state": "MERGED", "comments": {"nodes": []}, "reviews": {"nodes": []}}
    assert [(m["text"], m["mine"], m["conversation"]) for m in github.discussed([ended], ME, github.ts(at(2)))] == [("[merged] ", False, "u")]
    assert [(m["author"], m["text"], m["mine"], m["mentions_me"]) for m in got] == [
        ("jon", f"@{ME} which field?", False, True), (ME, "statusField", True, False),
        ("an", "[approved] ", False, False), ("an", "[a/B.java] rename this", False, False)]
    assert all(m["source"] == "github" and m["kind"] == "pr" and m["my_pr"] and m["title"] == "o/r#7 feat" for m in got)
    assert follow.urgent(got[0]) and not follow.urgent(got[2])
    assert follow.worth_a_pass(got[0], "") and not follow.worth_a_pass(got[1], "")
    mine = {"source": "teams", "kind": "dm", "author": ME, "mine": True, "text": "we go with B", "conversation": "19:a@unq.gbl.spaces"}
    assert follow.worth_a_pass(mine, TOPICS) and not follow.worth_a_pass({**mine, "conversation": "19:other"}, TOPICS)
    assert follow.worth_a_pass({**got[1], "title": "o/r#7 feat: PROJ-2683-uploads"}, TOPICS)


TOPICS = """# Topics

## Tracker
- Briefing: tracker-lead-briefing.html
- Conversations:
  - `19:a@unq.gbl.spaces` (DM Jon)
- People: Jon
- Keywords: Tracker, PROJ-3058, PROJ-3100, intake

## Search
- Briefing: search-briefing.html
- Conversations:
  - `19:meeting_x@thread.v2` (App <> ML: Search sync, meeting chat)
- Pages:
  - https://example.atlassian.net/wiki/spaces/SPACE/pages/111111/Design+notes
  - https://example.atlassian.net/wiki/spaces/SPACE/pages/222222/Requirements
- People: Mia
- Keywords: search, PROJ-2683, PROJ-31070
"""


def test_topics_map_tickets_pages_and_meetings():
    tracker, yellow = follow.topics(TOPICS)
    assert (tracker["name"], tracker["briefing"], tracker["pages"]) == ("Tracker", "tracker-lead-briefing.html", [])
    assert yellow["pages"] == ["111111", "222222"]
    of = lambda key: (follow.topic_of(key, TOPICS) or {}).get("name")
    assert of("PROJ-3058") == "Tracker" and of("PROJ-3100") == "Tracker" and of("PROJ-2683") == "Search"
    assert of("PROJ-3116") is None and of("PROJ-3107") is None and of("PROJ-310") is None, "a key is matched whole, not as a prefix"
    named = lambda title: (follow.topic_named(title, TOPICS) or {}).get("name")
    assert named("App <> ML: Search sync") == "Search" and named("Tracker weekly") == "Tracker"
    assert named("Daily checkup") is None and named("") is None
    assert "111111, 222222" in follow.pages_cql(yellow["pages"], 0) and "type = comment" in follow.pages_cql(yellow["pages"], 0)


def test_open_list_items_carry_their_draft_and_where_they_live():
    got = follow.open_items("- [ ] N4 · Sam · DM · asks when · since 11-24 <!-- conversation=19:a_b@unq.gbl.spaces -->\n"
                            "  > Merged this morning.\n  > On dev now.\n  Action: none\n"
                            "- [ ] N5 · Jon · General · review <!-- conversation=19:x@thread.tacv2 thread=123 -->\n  > Will do.\n"
                            "- [ ] N6 · An · PR #7 · asks which field <!-- conversation=https://github.com/o/r/pull/7#issuecomment-1 -->\n  > statusField.\n")
    assert [(i["n"], i["thread"], i["draft"]) for i in got] == [
        ("N4", None, "Merged this morning.\nOn dev now."), ("N5", "123", "Will do."), ("N6", None, "statusField.")]
    assert got[2]["conversation"].startswith("https://")


def test_session_turns_and_relays():
    line = lambda **e: json.dumps(e)
    got = follow.turns([
        line(type="user", message={"content": "<command-name>/x</command-name>"}),
        line(type="user", message={"content": "did the default change land?"}),
        line(type="assistant", sessionId="s1", timestamp="t", message={"stop_reason": "tool_use", "content": [{"type": "text", "text": "checking"}]}),
        line(type="assistant", sessionId="s1", timestamp="t", message={"stop_reason": "end_turn", "content": [{"type": "text", "text": "yes, the API owns it now"}]}),
        line(type="assistant", isSidechain=True, message={"stop_reason": "end_turn", "content": [{"type": "text", "text": "subagent"}]}),
        "not json"])
    assert [(t["asked"], t["said"]) for t in got] == [("did the default change land?", "yes, the API owns it now")]
    r = follow.relays("# Relays\n\n- [ ] R3 · PROJ-2683 · Alex agreed the API owns the default\n  > Alex agreed: the API decides.\n  > Drop the check.\n")
    assert follow.tldrs("# Sessions\n\n- PROJ-3169 · 2026-11-27 12:40 · stuck · Release blocked by PROJ-3109.\n  ? who turns the scheduler off?\n"
                        "- PROJ-1 · 2026-11-27 12:41 · Old line without a state.\n") == {
        "PROJ-3169": {"at": "2026-11-27 12:40", "state": "stuck", "tldr": "Release blocked by PROJ-3109.", "questions": ["who turns the scheduler off?"]},
        "PROJ-1": {"at": "2026-11-27 12:41", "state": None, "tldr": "Old line without a state.", "questions": []}}
    assert r == [{"n": "R3", "key": "PROJ-2683", "why": "Alex agreed the API owns the default", "text": "Alex agreed: the API decides.\nDrop the check."}]


def test_work_rows_get_the_first_state_that_applies():
    base = dict(reviewing=False, word=None, who=None, run=None, busy=False, unread=False, take=None)
    st = lambda **kw: web.row_state(**{**base, **kw})
    take = lambda state: {"state": state}
    assert st(run={"status": "asking"}, busy=True) == "needs", "a prompt waiting on me beats a running session"
    assert st(busy=True, take=take("needs-me")) == "working"
    assert st(take=take("needs-me")) == "needs" and st(unread=True) == "needs"
    assert st(unread=True, take=take("ok"), word="waiting") == "review", "read and nothing needed: its PR decides"
    assert st(take=take("stuck"), word="approved") == "stuck" and st(run={"status": "failed"}) == "stuck"
    assert st(take=take("waiting"), word="failing") == "waiting", "blocked on others' work, nothing to decide"
    assert st(word="approved") == "ready" and st(word="waiting") == "review" and st(word="draft") == "idle" and st() == "idle"
    assert st(word="feedback", who="me") == "needs" and st(word="feedback", who="watch") == "review"
    assert st(word="failing", who="watch") == "stuck" and st(word="failing", who="watch", busy=True) == "working"
    assert st(reviewing=True, word="review", who="me") == "needs" and st(reviewing=True, word="changes", who="others") == "waiting"


def test_a_passing_rerun_replaces_the_failure_before_it():
    run = lambda name, at, outcome: {"workflowName": "W", "name": name, "status": "COMPLETED", "startedAt": at, "conclusion": outcome}
    assert github.ci(pr(statusCheckRollup=[run("note", "2026-11-27T08:11:00Z", "FAILURE"), run("note", "2026-11-27T14:41:00Z", "SUCCESS")])) == "ok"
    assert github.ci(pr(statusCheckRollup=[run("note", "2026-11-27T14:41:00Z", "SUCCESS"), run("note", "2026-11-27T15:00:00Z", "FAILURE")])) == "failed"
    assert github.ci(pr(statusCheckRollup=[run("a", "2026-11-27T14:41:00Z", "SUCCESS"), run("b", "2026-11-27T08:00:00Z", "FAILURE")])) == "failed"


def test_gate_runs_light_only_on_an_explicit_no():
    assert follow.tier(None)[0] == "full"
    assert follow.tier('{"needs_me": true, "reason": "asks me"}') == ("full", "asks me")
    assert follow.tier('{"needs_me": false, "reason": "status only"}') == ("light", "status only")


def test_git_worktrees_reads_porcelain_like_herdr():
    from greed import panes
    out = panes.git_worktrees("worktree /r\nHEAD abc\nbranch refs/heads/main\n\n"
                              "worktree /w/proj-1-x\nHEAD def\nbranch refs/heads/PROJ-1-x\n\n"
                              "worktree /w/proj-2-y\nHEAD 123\ndetached\n")
    assert out == [{"path": "/r", "branch": "main", "is_linked_worktree": False},
                   {"path": "/w/proj-1-x", "branch": "PROJ-1-x", "is_linked_worktree": True},
                   {"path": "/w/proj-2-y", "branch": None, "is_linked_worktree": True}]


def test_config_reads_toml(tmp_path, monkeypatch):
    import importlib

    from greed import config
    f = tmp_path / "c.toml"
    f.write_text('[repo]\npath = "/x/repo"\n[jira]\nproject = ""\n[teams]\nenabled = true\noncall_channel = "A/B"\n')
    monkeypatch.setenv("GREED_CONFIG", str(f))
    monkeypatch.delenv("GREED_REPO", raising=False)
    try:
        c = importlib.reload(config)
        assert str(c.REPO) == "/x/repo" and c.WORKTREES.name == "repo" and not c.JIRA
        assert c.ONCALL_CHANNEL == "A/B" and c.TEAMS == c.TEAMS_IDB.is_dir()
    finally:
        monkeypatch.delenv("GREED_CONFIG")
        importlib.reload(config)


@pytest.fixture
def vibium(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "BROWSER_PROFILE", tmp_path / "profile")
    monkeypatch.setattr(config, "BROWSER_SESSIONS", tmp_path / "sessions")
    monkeypatch.setattr(config, "BROWSER_LOGIN_OPEN", tmp_path / "login-open")
    calls = []
    monkeypatch.setattr(sh, "run", lambda *argv, **kw: calls.append([str(a) for a in argv]) or "")
    return calls


def test_a_browser_runs_on_its_own_copy_of_the_login(vibium):
    config.BROWSER_PROFILE.mkdir()
    (config.BROWSER_PROFILE / "Cookies").write_text("login")
    browser.start("PROJ-1")
    copy = config.BROWSER_SESSIONS / "proj-1"
    assert (copy / "Cookies").read_text() == "login"
    assert str(copy) in vibium[0]
    browser.stop("proj-1")
    assert not copy.exists() and (config.BROWSER_PROFILE / "Cookies").exists()


def test_no_browser_starts_while_the_login_is_open(vibium):
    browser.login()
    with pytest.raises(SystemExit):
        browser.start("proj-1")
    browser.login_done()
    browser.start("proj-1")


def test_a_session_name_cannot_leave_the_sessions_folder(vibium):
    with pytest.raises(SystemExit):
        browser.start("../profile")


def test_closing_a_ticket_leaves_similar_keys_open(vibium):
    for name in ("proj-1", "proj-1-after", "proj-12"):
        browser.start(name)
    assert browser.close_sessions("PROJ-1") == ["proj-1", "proj-1-after"]
    assert browser.sessions() == ["proj-12"]


def test_stale_browsers_are_those_of_finished_tickets(vibium, monkeypatch):
    for name in ("proj-1", "proj-2", "proj-3", "scratch"):
        browser.start(name)
    monkeypatch.setattr(panes, "worktrees", lambda: [
        {"path": f"/w/{b}", "branch": b, "is_linked_worktree": True} for b in ("PROJ-1-a", "PROJ-2-b")])
    prs = [{"headRefName": "PROJ-1-a", "state": "OPEN"}, {"headRefName": "PROJ-2-b", "state": "MERGED"}]
    assert browser.stale(prs) == ["proj-2", "proj-3"]


@pytest.mark.parametrize("command,denied", [
    ("vibium --session proj-1 go http://localhost:3000", True),
    ("vb go localhost:3000/x", True),
    ("curl localhost:3000", False),
    ("vibium go http://proj-1.app.localhost", False)])
def test_vibium_in_a_worktree_never_drives_the_main_checkout(command, denied, monkeypatch):
    monkeypatch.setattr(hooks.db, "put", lambda *a: None)
    event = {"cwd": "/x/worktrees/app/proj-1-a", "tool_input": {"command": command}}
    assert bool(hooks.pre_bash(event)) is denied


def test_an_imported_cookie_keeps_its_scope_and_outlives_the_browser():
    base = {"value": "v", "path": "/", "secure": True, "httpOnly": True, "sameSite": "Lax"}
    host, wide = chrome_import.as_params([
        {**base, "name": "__Host-a", "domain": "a.com", "session": True, "expires": -1},
        {**base, "name": "b", "domain": ".a.com", "session": False, "expires": 500}], now=100)
    assert "domain" not in host and host["url"] == "https://a.com/"
    assert host["expires"] == 100 + chrome_import.SESSION_COOKIE_LIFE
    assert wide["domain"] == ".a.com" and wide["expires"] == 500


def test_no_import_while_the_login_is_open(vibium):
    browser.login()
    with pytest.raises(SystemExit):
        browser.import_chrome("Default")
