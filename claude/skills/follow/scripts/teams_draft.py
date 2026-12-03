#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""Put a reply draft in front of me in the Teams desktop app, unsent: Teams opens at the conversation
and the text is on the clipboard, so it is always paste, then Enter. The link never carries the text:
Teams fills the box from a link only sometimes, and then the paste doubles it. Sending is mine."""
import argparse
import json
import os
import subprocess
import sys
from urllib.parse import quote

TENANT = os.environ["TEAMS_TENANT_ID"]


def link(conversation: str, thread: str | None) -> str:
    if conversation.endswith("@thread.tacv2"):
        if not thread:
            raise SystemExit("a channel reply needs --thread, the id of the post it answers")
        return f"msteams:/l/message/{quote(conversation)}/{thread}?tenantId={TENANT}&parentMessageId={thread}"
    context = quote(json.dumps({"contextType": "chat"}))
    return f"msteams:/l/chat/{quote(conversation)}/conversations?context={context}"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("conversation", help="the message's `conversation` id from the pass file")
    ap.add_argument("--thread", help="the message's `thread` id, for a channel reply")
    ap.add_argument("--text", help="the draft; read from stdin when omitted")
    a = ap.parse_args()
    text = (a.text if a.text is not None else sys.stdin.read()).strip()
    if text:
        subprocess.run(["pbcopy"], input=text, text=True, check=True)
    subprocess.run(["open", link(a.conversation, a.thread)], check=True)
    print("Teams opened at the conversation" + ("; the draft is on the clipboard: paste (Cmd+V), then Enter." if text else "."))


if __name__ == "__main__":
    if sys.argv[1:] == ["--selftest"]:
        assert "/conversations?" in link("19:a_b@unq.gbl.spaces", None)
        url = link("19:x@thread.tacv2", "123")
        assert "/123?" in url and "parentMessageId=123" in url, url
        assert "/conversations?" in link("19:meeting_x@thread.v2", None)
        print("ok")
    else:
        main()
