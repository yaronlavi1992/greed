#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.10"
# dependencies = ["ccl_chromium_reader @ git+https://github.com/cclgroupltd/ccl_chromium_reader.git@ef840de30221c4d65bc96d2f4d9057e9ef2f526d"]
# ///
"""Dump one Teams channel's threads from the desktop app's local IndexedDB cache.

Read-only: works on a copy of the leveldb dir, never touches the live one.
"""
import argparse, html, json, re, shutil, sys, tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ccl_chromium_reader import ccl_chromium_indexeddb as idb

IDB = Path.home() / ("Library/Containers/com.microsoft.teams2/Data/Library/Application Support/"
                     "Microsoft/MSTeams/EBWebView/WV2Profile_tfw/IndexedDB")
STEM = "https_teams.microsoft.com_0.indexeddb"


def open_db(work: Path):
    for suffix in (".leveldb", ".blob"):
        src = IDB / (STEM + suffix)
        if not src.is_dir():
            raise SystemExit(f"missing Teams cache dir: {src}")
        shutil.copytree(src, work / (STEM + suffix))
    return idb.WrappedIndexDB(str(work / (STEM + ".leveldb")), str(work / (STEM + ".blob")))


class Skipped:
    """Records whose value can't be recovered (e.g. the cache lost the backing blob)."""

    def __init__(self):
        self.n = 0

    def __call__(self, key, buf):
        self.n += 1

    def report(self, what):
        if self.n:
            print(f"warning: skipped {self.n} unreadable {what} record(s) in the Teams cache",
                  file=sys.stderr)


def find_db(wrapper, prefix):
    for dbid in wrapper.database_ids:
        if dbid.name.startswith(prefix):
            return wrapper[dbid.dbid_no]
    raise SystemExit(f"no IndexedDB database named {prefix}*")


def resolve_channel(wrapper, spec):
    """'Team/Channel' (or just 'Team', meaning its General) -> conversationId."""
    team, _, channel = spec.partition("/")
    team, channel = team.strip().lower(), (channel.strip() or "General").lower()
    db = find_db(wrapper, "Teams:conversation-manager:")
    skipped, hits = Skipped(), {}
    for rec in db["conversations"].iterate_records(
            live_only=True, bad_deserializer_data_handler=skipped):
        if rec is None:
            continue
        v = rec.value
        if not isinstance(v, dict):
            continue
        tp = v.get("threadProperties")
        if not isinstance(tp, dict):
            continue
        space, topic = tp.get("spaceThreadTopic"), tp.get("topic")
        if not isinstance(space, str) or not isinstance(topic, str):
            continue
        if space.lower() == team and topic.lower() == channel:
            hits[v.get("id")] = f"{space}/{topic}"
    if not hits:
        raise SystemExit(f"channel {spec!r} not in local cache "
                         f"(expected 'Team/Channel'; the channel must have been opened in Teams)")
    if len(hits) > 1:
        raise SystemExit(f"channel {spec!r} is ambiguous: {list(hits)}")
    skipped.report("conversation")
    return next(iter(hits))


def absent(v):
    """IndexedDB values are missing either as None or as ccl's Undefined sentinel."""
    return v is None or str(v) == "<Undefined>"


TAG = re.compile(r"<[^>]+>")


def decode(value):
    """ccl returns non-ASCII V8 one-byte strings as raw bytes; that encoding is Latin-1."""
    if isinstance(value, bytes):
        return value.decode("latin-1")
    return value if isinstance(value, str) else ""


def to_text(content):
    content = decode(content)
    if not content:
        return ""
    content = re.sub(r"<(br|/p|/div|/li|/tr)[^>]*>", "\n", content, flags=re.I)
    content = re.sub(r'<a\b[^>]*\bhref="([^"]+)"[^>]*>(.*?)</a>', r"\2 (\1)", content,
                     flags=re.I | re.S)
    text = html.unescape(TAG.sub("", content)).replace("\xa0", " ")
    return re.sub(r"\n\s*\n+", "\n", text).strip()


def threads(wrapper, conversation_id, since):
    """Live threads in one channel whose newest message is at or after `since`, plus the
    newest delivery time across every cached chain — the app's last sync, not this channel's.

    The cache keeps several versions of each reply chain, so keep the freshest per id.
    """
    db = find_db(wrapper, "Teams:replychain-manager:")
    skipped, best, synced = Skipped(), {}, 0
    for rec in db["replychains"].iterate_records(
            live_only=True, bad_deserializer_data_handler=skipped):
        if rec is None:
            continue
        v = rec.value
        if not isinstance(v, dict):
            continue
        delivered = v.get("latestDeliveryTime")
        if isinstance(delivered, (int, float)):
            synced = max(synced, delivered)
        if v.get("conversationId") != conversation_id:
            continue
        chain, msgs = str(v.get("replyChainId")), v.get("messageMap")
        if not isinstance(msgs, dict):
            continue
        rank = (delivered if isinstance(delivered, (int, float)) else 0, len(msgs))
        if chain not in best or rank > best[chain][0]:
            best[chain] = (rank, msgs)

    out = []
    for _, raw in best.values():
        msgs = []
        for m in raw.values():
            if not isinstance(m, dict) or not absent(m.get("deletionInfo")):
                continue
            ts = next((t for t in (m.get("originalArrivalTime"), m.get("clientArrivalTime"))
                       if isinstance(t, (int, float))), None)
            body = to_text(m.get("content"))
            if ts is None or not body:
                continue
            msgs.append({"at": datetime.fromtimestamp(ts / 1000, timezone.utc).astimezone(),
                         "author": decode(m.get("imDisplayName")) or "?",
                         "id": str(m.get("id")), "parent": str(m.get("parentMessageId")),
                         "text": body})
        if not msgs:
            continue
        msgs.sort(key=lambda m: m["at"])
        if msgs[-1]["at"] >= since:
            out.append(msgs)
    out.sort(key=lambda t: t[-1]["at"])
    skipped.report("thread")
    return out, (datetime.fromtimestamp(synced / 1000, timezone.utc).astimezone() if synced else None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("channel")
    ap.add_argument("--days", type=int, default=3)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    since = datetime.now(timezone.utc).astimezone() - timedelta(days=args.days)
    with tempfile.TemporaryDirectory() as tmp:
        wrapper = open_db(Path(tmp))
        cid = resolve_channel(wrapper, args.channel)
        found, synced = threads(wrapper, cid, since)

    if args.json:
        print(json.dumps({"synced": synced.isoformat() if synced else None,
                          "threads": [[{**m, "at": m["at"].isoformat()} for m in t]
                                      for t in found]},
                         indent=1, ensure_ascii=False))
        return
    print(f"# {args.channel} — {len(found)} threads active in the last {args.days}d")
    print(f"# cache holds messages up to {synced:%a %Y-%m-%d %H:%M}" if synced
          else "# cache holds no delivery times — has the Teams app ever synced?", end="\n\n")
    for t in found:
        root, replies = t[0], t[1:]
        print(f"--- {root['at']:%a %Y-%m-%d %H:%M}  {root['author']}")
        print("\n".join("    " + l for l in root["text"].splitlines()))
        for r in replies:
            print(f"  > {r['at']:%a %H:%M}  {r['author']}: {r['text']}")
        print()


def selftest():
    class Undef:
        def __str__(self):
            return "<Undefined>"

    assert absent(None) and absent(Undef()), "IndexedDB sentinels must read as absent"
    assert not absent(0) and not absent("x")

    got = to_text(b'<p>Hi <span itemscope>App</span>\xa0Dev,</p>\r\n<p>\xa0</p>'
                  b'<p>check <a href="https://x/a%20b" title="t">the DB</a></p>')
    assert got == "Hi App Dev,\ncheck the DB (https://x/a%20b)", repr(got)
    assert to_text(b"<p>\xa0</p>") == "", "whitespace-only posts must drop out"
    assert decode(b"Dr. Anna M\xfcller") == "Dr. Anna Müller", "Latin-1 names must decode"
    assert decode(b"Caf\xc3\xa9") == "Caf\xc3\xa9", "one-byte strings are never UTF-8"
    print("selftest ok")


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        selftest()
    else:
        main()
