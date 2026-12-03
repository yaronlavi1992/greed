#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["ccl_chromium_reader @ git+https://github.com/cclgroupltd/ccl_chromium_reader.git@ef840de30221c4d65bc96d2f4d9057e9ef2f526d"]
# ///
"""Every Teams message the desktop app cached after --since (epoch ms), as one JSON list: DMs, group
and meeting chats, and channel posts. Reads a copy of the cache, never the live one."""
import argparse
import ast
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path.home() / ".claude/skills/teams-channel/scripts"))
import teams_channel as t  # noqa: E402

MAX_TEXT = 2000


def records(db, store):
    for rec in db[store].iterate_records(live_only=True, bad_deserializer_data_handler=lambda *_: None):
        if rec is not None and isinstance(rec.value, dict):
            yield rec.value


def kind_of(cid: str, conv: dict) -> str:
    if cid.endswith("@unq.gbl.spaces"):
        return "dm"
    if "meeting" in cid:
        return "meeting"
    return "channel" if (conv.get("threadProperties") or {}).get("spaceThreadTopic") else "chat"


def title_of(conv: dict) -> str:
    tp = conv.get("threadProperties") or {}
    if tp.get("spaceThreadTopic"):
        return f"{tp['spaceThreadTopic']}/{tp.get('topic') or 'General'}"
    return t.decode(conv.get("chatTitle")) or t.decode(tp.get("topic")) or ""


def mentions(props) -> list[str]:
    try:
        props = props if isinstance(props, dict) else ast.literal_eval(str(props))
        raw = props.get("mentions") or "[]"
        return [m.get("mri", "") for m in (json.loads(raw) if isinstance(raw, str) else raw) if isinstance(m, dict)]
    except (ValueError, SyntaxError, TypeError):
        return []


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", type=float, required=True)
    a = ap.parse_args()
    with tempfile.TemporaryDirectory() as d:
        w = t.open_db(Path(d))
        convs = {str(c.get("id")): c for c in records(t.find_db(w, "Teams:conversation-manager:"), "conversations")}
        best, me = {}, None
        for chain in records(t.find_db(w, "Teams:replychain-manager:"), "replychains"):
            delivered = chain.get("latestDeliveryTime")
            if not isinstance(delivered, (int, float)) or delivered <= a.since or not isinstance(chain.get("messageMap"), dict):
                continue
            key = (str(chain.get("conversationId")), str(chain.get("replyChainId")))
            if key not in best or delivered > best[key][0]:
                best[key] = (delivered, chain["messageMap"])
        out = []
        for (cid, chain_id), (_, msgs) in best.items():
            conv = convs.get(cid, {})
            for m in msgs.values():
                at = float(m.get("originalArrivalTime") or 0)
                if not isinstance(m, dict) or at <= a.since or not t.absent(m.get("deletionInfo")):
                    continue
                mine = str(m.get("isSentByCurrentUser")) == "True"
                if mine:
                    me = m.get("creator")
                text = t.to_text(m.get("content"))
                if not text:
                    continue
                out.append({"conversation": cid, "kind": kind_of(cid, conv), "title": title_of(conv), "thread": chain_id,
                            "at": at, "author": t.decode(m.get("imDisplayName")), "mine": mine,
                            "mentions": mentions(m.get("properties")), "text": text[:MAX_TEXT]})
        # A DM has no title in the cache; the other person's name is the useful one.
        other = {m["conversation"]: m["author"] for m in out if m["kind"] == "dm" and not m["mine"]}
        for m in out:
            m["mentions_me"] = bool(me) and me in m.pop("mentions")
            if m["kind"] == "dm" and not m["title"]:
                m["title"] = other.get(m["conversation"], "")
        json.dump(sorted(out, key=lambda m: m["at"]), sys.stdout, ensure_ascii=False)


if __name__ == "__main__":
    main()
