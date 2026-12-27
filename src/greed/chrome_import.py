"""Copies my Chrome logins for the agents: every cookie, read through Chrome itself because only it can decrypt
them, and local storage. Works on a temporary copy of the profile, so my own Chrome can stay open."""
import io
import json
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from contextlib import contextmanager
from pathlib import Path

from . import config, sh

MAC = sys.platform == "darwin"
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome" if MAC else "/usr/bin/google-chrome-stable")
CHROME_DATA = Path.home() / ("Library/Application Support/Google/Chrome" if MAC else ".config/google-chrome")
LOGIN_FILES = ("Cookies", "Cookies-journal", "Network", "Preferences", "Secure Preferences", "Accounts", "Web Data")
# Chrome never saves a session cookie to disk, and every browser starts from the saved profile.
SESSION_COOKIE_LIFE = 30 * 86400
RELEASES = "https://googlechromelabs.github.io/chrome-for-testing/LATEST_RELEASE_"
DOWNLOADS = "https://storage.googleapis.com/chrome-for-testing-public"


def _chromedriver() -> Path:
    major = sh.run(CHROME, "--version").split()[-1].split(".")[0]
    arch = ("mac-arm64" if platform.machine() == "arm64" else "mac-x64") if MAC else "linux64"
    driver = config.CHROMEDRIVERS / major / f"chromedriver-{arch}" / "chromedriver"
    if not driver.exists():
        with urllib.request.urlopen(RELEASES + major, timeout=20) as r:
            version = r.read().decode().strip()
        with urllib.request.urlopen(f"{DOWNLOADS}/{version}/{arch}/chromedriver-{arch}.zip", timeout=60) as r:
            zipfile.ZipFile(io.BytesIO(r.read())).extractall(config.CHROMEDRIVERS / major)
        driver.chmod(0o755)
    return driver


def _post(url: str, body: dict) -> dict:
    req = urllib.request.Request(url, json.dumps(body).encode(), {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=40) as r:
        return json.loads(r.read())["value"]


def _copy_login(profile: Path, to: Path) -> None:
    (to / "Default").mkdir()
    shutil.copy2(profile.parent / "Local State", to)
    for name in LOGIN_FILES:
        src = profile / name
        if src.is_dir():
            shutil.copytree(src, to / "Default" / name)
        elif src.exists():
            shutil.copy2(src, to / "Default")


@contextmanager
def _chrome(driver: Path, options: dict):
    """A headless Chrome, as a function that calls its DevTools protocol; closed cleanly, so its profile is saved."""
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    process = subprocess.Popen([str(driver), f"--port={port}"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(50):
            try:
                urllib.request.urlopen(base + "/status", timeout=1).close()
                break
            except OSError:
                time.sleep(0.1)
        caps = {"capabilities": {"alwaysMatch": {"goog:chromeOptions": options}}}
        session = f"{base}/session/{_post(base + '/session', caps)['sessionId']}"
        try:
            yield lambda cmd, **params: _post(f"{session}/goog/cdp/execute", {"cmd": cmd, "params": params})
        finally:
            urllib.request.urlopen(urllib.request.Request(session, method="DELETE"), timeout=20).close()
    finally:
        process.terminate()
        process.wait(10)


def _read_cookies(data: Path) -> list[dict]:
    # chromedriver's own switches would swap the real keyring for a fake one, leaving every cookie unreadable.
    args = ["--headless=new", f"--user-data-dir={data}", "--profile-directory=Default", "--no-first-run"]
    if not MAC:
        args.append("--password-store=gnome-libsecret")
    options = {"binary": str(CHROME), "excludeSwitches": ["use-mock-keychain", "password-store"], "args": args}
    with _chrome(_chromedriver(), options) as cdp:
        return cdp("Storage.getCookies")["cookies"]


def as_params(cookies: list[dict], now: float) -> list[dict]:
    """What Chrome reports about each cookie, as what it takes to set the same one and keep it on disk."""
    out = []
    for c in cookies:
        p = {k: c[k] for k in ("name", "value", "path", "secure", "httpOnly", "sameSite", "priority", "sourceScheme",
                               "sourcePort", "partitionKey") if k in c}
        p["url"] = f"{'https' if c['secure'] else 'http'}://{c['domain'].lstrip('.')}{c['path']}"
        # A domain makes the cookie valid on subdomains; one Chrome reports without a dot is for its host alone.
        if c["domain"].startswith("."):
            p["domain"] = c["domain"]
        p["expires"] = now + SESSION_COOKIE_LIFE if c.get("session") else c["expires"]
        out.append(p)
    return out


def _write_cookies(cookies: list[dict]) -> None:
    paths = dict(line.split(": ", 1) for line in sh.run("vibium", "paths").splitlines() if ": " in line)
    options = {"binary": paths["Chrome"], "args": ["--headless=new", f"--user-data-dir={config.BROWSER_PROFILE}", "--no-first-run"]}
    with _chrome(Path(paths["Chromedriver"]), options) as cdp:
        cdp("Storage.clearCookies")
        cdp("Storage.setCookies", cookies=as_params(cookies, time.time()))


def run(profile_name: str = "Default") -> int:
    profile = CHROME_DATA / profile_name
    if not profile.is_dir():
        raise SystemExit(f"greed: no Chrome profile at {profile}")
    with tempfile.TemporaryDirectory(prefix="greed-import-") as tmp:
        _copy_login(profile, Path(tmp))
        cookies = _read_cookies(Path(tmp))
    if not cookies:
        raise SystemExit("greed: Chrome returned no cookies; nothing imported")
    storage = config.BROWSER_PROFILE / "Default/Local Storage"
    if storage.exists():
        shutil.rmtree(storage)
    if (profile / "Local Storage").is_dir():
        shutil.copytree(profile / "Local Storage", storage)
    _write_cookies(cookies)
    return len(cookies)
