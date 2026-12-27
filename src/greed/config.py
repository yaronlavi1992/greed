"""Everything specific to one machine and one repo, read from ~/.config/greed/config.toml (or $GREED_CONFIG).
Every key is optional; config.example.toml lists them with their defaults. An integration whose tool or
setting is missing is switched off rather than failing every tick."""
import os
import shutil
import tomllib
from pathlib import Path

HOME = Path.home()
CONFIG_FILE = Path(os.environ.get("GREED_CONFIG", HOME / ".config/greed/config.toml"))


def _load() -> dict:
    try:
        with CONFIG_FILE.open("rb") as f:
            return tomllib.load(f)
    except FileNotFoundError:
        return {}


_cfg = _load()


def _get(section: str, key: str, default=None):
    return _cfg.get(section, {}).get(key, default)


def _path(value) -> Path:
    return Path(os.path.expanduser(str(value)))


REPO = _path(os.environ.get("GREED_REPO") or _get("repo", "path", HOME / "code/app"))
STATE = _path(os.environ.get("GREED_STATE") or _get("greed", "state", HOME / ".local/state/greed"))
DB = STATE / "greed.db"
TMP = Path(os.environ.get("TMPDIR", "/tmp/"))
NOTES = _path(_get("notes", "path", HOME / "Documents/notes"))
BRIEFINGS = NOTES / _get("notes", "briefings", "20-workflows/briefings")
MEETING_NOTES = NOTES / _get("notes", "meetings", "10-meetings")
DAEMON_LOG = STATE / "daemon.log"
DAEMON_PID = STATE / "daemon.pid"
MY_NAME = _get("me", "name", "")

FRONTEND = _get("repo", "frontend", "frontend")
BACKEND = _get("repo", "backend", "backend")
LOCAL_CONFIG = _get("repo", "local_config", [])
SITE_DOMAIN = _get("stack", "domain", "app.localhost")
# Shell commands that start a checkout's backend and frontend; {tree}, {be_port}, {fe_port}, {debug_port},
# {url} and {domain} are filled in. Unset backend falls back to the built-in Spring Boot (Gradle) launcher.
STACK_BACKEND = _get("stack", "backend")
STACK_FRONTEND = _get("stack", "frontend")
STACKS_LOG_DIR = TMP

HERDR = shutil.which("herdr") is not None and _get("herdr", "enabled", True)
WORKTREES = _path(_get("herdr", "worktrees", HOME / ".herdr/worktrees" / REPO.name))

JIRA_PROJECT = _get("jira", "project", "")
JIRA = bool(JIRA_PROJECT) and shutil.which("acli") is not None
JIRA_SELECTED = _get("jira", "selected_status", "Selected for Development")
JIRA_IN_PROGRESS = _get("jira", "in_progress_status", "In Progress")
JIRA_REVIEW = _get("jira", "review_status", "Ready for review")
GOALS_JQL = _get("jira", "goals_jql", "")
GOALS_PERSON = _get("jira", "goals_person", MY_NAME)
ATLASSIAN_SITE = _get("jira", "site", "")
CONFLUENCE = bool(ATLASSIAN_SITE)

WATCH_INTERVAL = int(os.environ.get("GREED_WATCH_INTERVAL", 180))
FULL_POLL_EVERY = 600  # seconds between full polls when GitHub says nothing changed
NOTIFICATIONS_EVERY = 60
WATCH_MAX = int(os.environ.get("GREED_WATCH_MAX", 4))
EVAL_ROUNDS = 3
FEEDBACK_QUIET = 120
# How long a teammate's head must sit still before I review it, by how sure it is that they are done.
# A review request or a move out of draft after the last push needs no wait at all.
REVIEW_QUIET_GREEN = 5 * 60
REVIEW_QUIET = 10 * 60
REVIEW_QUIET_RED = 30 * 60
MAX_RUNNING = 4

ONCALL_BOARD = HOME / ".claude/on-call/board.html"
ONCALL_TEMPLATE = HOME / ".claude/on-call/board.template.html"
ONCALL_CHANNEL = _get("teams", "oncall_channel", "")
TEAMS_READER = HOME / ".claude/skills/teams-channel/scripts/teams_channel.py"
TEAMS_IDB = HOME / ("Library/Containers/com.microsoft.teams2/Data/Library/Application Support/"
                    "Microsoft/MSTeams/EBWebView/WV2Profile_tfw/IndexedDB")
ONCALL_HOURS = tuple(_get("teams", "oncall_hours", [8, 19]))
ONCALL_MIN_GAP = 300
TEAMS = _get("teams", "enabled", False) and TEAMS_IDB.is_dir()
ONCALL = TEAMS and bool(ONCALL_CHANNEL)

BROWSER_PROFILE = STATE / "browser/profile"
CHROMEDRIVERS = STATE / "browser/chromedriver"
BROWSER_LOGIN_OPEN = STATE / "browser/login-open"
BROWSER_SESSIONS = STATE / "browser/sessions"
OTEL_PORT = 4318
# Claude Code exports its own metrics; every session greed starts sends them to the daemon.
# Where interactive sessions open: "desktop" (Claude Desktop) or "herdr" (a pane), the fallback while moving off it.
CLIENT = os.environ.get("GREED_CLIENT") or _get("greed", "client", "desktop")
OTEL_ENV = {
    "CLAUDE_CODE_ENABLE_TELEMETRY": "1",
    "OTEL_METRICS_EXPORTER": "otlp",
    "OTEL_EXPORTER_OTLP_PROTOCOL": "http/json",
    "OTEL_EXPORTER_OTLP_ENDPOINT": f"http://127.0.0.1:{OTEL_PORT}",
    "OTEL_METRIC_EXPORT_INTERVAL": "10000",
}
# The status line still records the subscription windows for sessions greed did not start.
LIMITS_FILE = STATE / "limits.json"

# Appended to every run greed starts, which has nobody watching it live.
UNATTENDED = """This run is unattended. Never put subagents or shell commands in the background: the run
ends with your turn and kills whatever is still running, so wait for them. Do the reversible work (code,
local commits, drafts, notes) without asking. A call only I make (posting to GitHub or Teams, pushing to
someone else's branch, merging, messaging a person) you don't make: end the turn with the question and
what I need to answer it. My answer comes back to this session as a new prompt."""
