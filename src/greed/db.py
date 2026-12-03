"""One SQLite file shared by the daemon, the UI and the CLI. WAL lets them read while one writes."""
import json
import sqlite3
import threading
import time
from contextlib import contextmanager

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS kv (k TEXT PRIMARY KEY, v TEXT);
CREATE TABLE IF NOT EXISTS handled (id TEXT PRIMARY KEY, at REAL);
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, at REAL, key TEXT, text TEXT, detail TEXT);
CREATE TABLE IF NOT EXISTS runs (
  id INTEGER PRIMARY KEY, key TEXT, tree TEXT, kind TEXT, steps TEXT, step INTEGER DEFAULT 0,
  session TEXT, status TEXT, why TEXT, activity TEXT, created REAL, started REAL, ended REAL,
  error TEXT, cost REAL DEFAULT 0, tokens INTEGER DEFAULT 0, permission TEXT DEFAULT 'default',
  persist INTEGER DEFAULT 1, last TEXT, structured TEXT, seen INTEGER DEFAULT 0, control TEXT, schema TEXT);
CREATE INDEX IF NOT EXISTS runs_tree ON runs(tree, id);
CREATE TABLE IF NOT EXISTS asks (
  id INTEGER PRIMARY KEY, run INTEGER, tool TEXT, input TEXT, question TEXT,
  answer TEXT, allow INTEGER, decided INTEGER DEFAULT 0, at REAL);
CREATE TABLE IF NOT EXISTS prs (branch TEXT PRIMARY KEY, number INTEGER, url TEXT, word TEXT, who TEXT, at REAL);
CREATE TABLE IF NOT EXISTS triage (key TEXT PRIMARY KEY, hash TEXT, classification TEXT, reason TEXT,
  summary TEXT, listed INTEGER DEFAULT 0, at REAL);
CREATE TABLE IF NOT EXISTS stacks (tree TEXT PRIMARY KEY, key TEXT, url TEXT, fe INTEGER, be INTEGER,
  debug INTEGER, be_pid INTEGER, fe_pid INTEGER, since REAL);
CREATE TABLE IF NOT EXISTS panes (pane TEXT PRIMARY KEY, session TEXT, cwd TEXT, status TEXT, at REAL);
CREATE TABLE IF NOT EXISTS metrics (at REAL, name TEXT, value REAL, session TEXT, attrs TEXT);
"""


def connect() -> sqlite3.Connection:
    config.STATE.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(config.DB, timeout=10, isolation_level=None, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")
    con.execute("PRAGMA busy_timeout=10000")
    con.executescript(SCHEMA)
    return con


_local = threading.local()


def con() -> sqlite3.Connection:
    """One connection per thread: the daemon's poll, the OTLP receiver and the UI's refresh run side by side."""
    if getattr(_local, "con", None) is None:
        _local.con = connect()
    return _local.con


@contextmanager
def tx():
    c = con()
    c.execute("BEGIN IMMEDIATE")
    try:
        yield c
        c.execute("COMMIT")
    except BaseException:
        c.execute("ROLLBACK")
        raise


def q(sql: str, *args) -> list[sqlite3.Row]:
    return con().execute(sql, args).fetchall()


def one(sql: str, *args) -> sqlite3.Row | None:
    return con().execute(sql, args).fetchone()


def run(sql: str, *args) -> int:
    return con().execute(sql, args).lastrowid


def get(k: str, default=None):
    row = one("SELECT v FROM kv WHERE k = ?", k)
    return json.loads(row["v"]) if row else default


def put(k: str, v) -> None:
    run("INSERT INTO kv (k, v) VALUES (?, ?) ON CONFLICT(k) DO UPDATE SET v = excluded.v", k, json.dumps(v))


def drop(k: str) -> None:
    run("DELETE FROM kv WHERE k = ?", k)


def handled(id: str) -> bool:
    return one("SELECT 1 FROM handled WHERE id = ?", id) is not None


def mark(id: str) -> None:
    run("INSERT OR IGNORE INTO handled (id, at) VALUES (?, ?)", id, time.time())


def count_handled(prefix: str) -> int:
    return one("SELECT count(*) c FROM handled WHERE id LIKE ?", prefix + "%")["c"]


def event(key: str, text: str, detail: str = "") -> None:
    """One line of the feed the UI shows: which ticket or PR, what happened, and optional detail."""
    run("INSERT INTO events (at, key, text, detail) VALUES (?, ?, ?, ?)", time.time(), key, text, detail)
    with open(config.STATE / "events.log", "a") as f:
        f.write(f"{time.strftime('%m-%d %H:%M')} {key} {text}{' — ' + detail if detail else ''}\n")
