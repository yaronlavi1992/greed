"""Serving checkouts side by side. The main checkout keeps the classic ports and localhost:3000; a
ticket checkout gets ports from its 4-digit number (PROJ-2648: frontend 12648, API 22648, debugger 32648)
and is reached as http://proj-2648.app.localhost, which an auth provider can allow as *.app.localhost.
That entry has no port, so a Caddy on :80 routes each host by the number in its name.
[stack] backend / frontend in the config replace the built-in Spring Boot (Gradle) + Vite launchers."""
import os
import re
import signal
import socket
import time
import urllib.request
from pathlib import Path

from . import config, db, sh

CADDY_DIR = config.TMP / "greed-caddy"
CADDYFILE = """{
\tadmin off
\tauto_https off
}
http://*.%s {
\t@ticket vars_regexp ticket {host} ^[a-z]+-(\\d{4})\\.%s$
\thandle @ticket {
\t\treverse_proxy 127.0.0.1:1{re.ticket.1}
\t}
\thandle {
\t\trespond "no greed stack for {host}" 404
\t}
}
""" % (config.SITE_DOMAIN, re.escape(config.SITE_DOMAIN))

INIT_GRADLE = """gradle.projectsLoaded {
    gradle.rootProject.allprojects {
        tasks.matching { it.name == 'bootRun' }.configureEach {
            jvmArgs "-agentlib:jdwp=transport=dt_socket,server=y,suspend=n,address=%(debug)s"
            // Uncapped, each stack's JVM may take a quarter of RAM and G1 keeps what it grows.
            jvmArgs "-Xmx1g", "-XX:+UseSerialGC", "-Xss512k", "-XX:ReservedCodeCacheSize=64m"
        }
    }
}
// bootRun would keep its Gradle daemon busy for the app's whole life, so Gradle only compiles and
// writes out bootRun's launch line; plain java runs the app.
gradle.projectsEvaluated {
    gradle.rootProject.allprojects { p ->
        def br = p.tasks.findByName('bootRun')
        if (br == null) return
        p.tasks.register('greedLaunchConfig') {
            dependsOn br.taskDependencies
            doLast {
                def out = new File('%(dir)s')
                def args = (br.allJvmArgs + br.jvmArguments.get() + (br.optimizedLaunch.get() ? ['-XX:TieredStopAtLevel=1'] : [])).unique()
                new File(out, 'jvm.args').text = args.join('\\n') + '\\n'
                new File(out, 'classpath').text = br.classpath.asPath
                new File(out, 'main').text = br.mainClass.get()
                new File(out, 'workdir').text = br.workingDir.path
            }
        }
    }
}
"""


def checkout_key(tree: str) -> str:
    if sh.git(tree, "rev-parse", "--absolute-git-dir") == sh.git(tree, "rev-parse", "--path-format=absolute", "--git-common-dir"):
        return "main"
    # On its base (`greed base on`) the tree is detached; herdr named its directory after the branch.
    branch = sh.git(tree, "branch", "--show-current") or Path(tree).name.upper()
    m = re.match(r"[A-Z]+-\d+", branch)
    if not m:
        raise SystemExit(f"greed: {Path(tree).name} is on {branch}, which names no ticket to derive ports from")
    return m[0]


def ports(key: str) -> dict:
    if key == "main":
        return {"fe": 3000, "be": 8080, "debug": 5005, "url": "http://localhost:3000"}
    number = key.split("-", 1)[1]
    if not re.fullmatch(r"\d{4}", number):
        raise SystemExit(f"greed: {key}; ports derive from a 4-digit ticket number")
    return {"fe": int("1" + number), "be": int("2" + number), "debug": int("3" + number),
            "url": f"http://{key.lower()}.{config.SITE_DOMAIN}"}


def logs(tree: str) -> tuple[Path, Path]:
    name = Path(tree).name
    return config.TMP / f"greed-up-{name}-backend.log", config.TMP / f"greed-up-{name}-frontend.log"


def kill_tree(pid: int) -> None:
    for child in sh.run("pgrep", "-P", pid, check=False).split():
        kill_tree(int(child))
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        pass


def listeners(port: int) -> list[int]:
    return [int(p) for p in sh.run("lsof", "-ti", f":{port}", "-sTCP:LISTEN", check=False).split()]


def free_ports(*ports_: int) -> None:
    """Only listeners: a browser tab holding a connection to the port is not the server."""
    for port in ports_:
        pids = listeners(port)
        for sig in (signal.SIGTERM, signal.SIGKILL):
            for p in pids:
                try:
                    os.kill(p, sig)
                except OSError:
                    pass
            for _ in range(20):
                if not listeners(port):
                    break
                time.sleep(0.25)
            pids = listeners(port)
            if not pids:
                break


def cwd_of(pid: int) -> str:
    out = sh.run("lsof", "-a", "-p", pid, "-d", "cwd", "-Fn", check=False)
    return next((l[1:] for l in out.splitlines() if l.startswith("n")), "")


def down(tree: str) -> None:
    p = ports(checkout_key(tree))
    rec = db.one("SELECT * FROM stacks WHERE tree = ?", tree)
    if rec:
        kill_tree(rec["be_pid"])
        kill_tree(rec["fe_pid"])
        db.run("DELETE FROM stacks WHERE tree = ?", tree)
    # A stack started outside greed (a session's own dev-env start) sits on the classic ports instead.
    classic = [port for port in (3000, 8080, 5005) if any((cwd_of(pid) + "/").startswith(tree.rstrip("/") + "/") for pid in listeners(port))]
    free_ports(p["fe"], p["be"], p["debug"], *classic)


def forget(tree: str) -> None:
    db.run("DELETE FROM stacks WHERE tree = ?", tree)
    for log in logs(tree):
        log.unlink(missing_ok=True)


def ensure_proxy() -> None:
    holder = next(iter(listeners(80)), None)
    if holder:
        comm = sh.run("ps", "-o", "comm=", "-p", holder, check=False).strip()
        if not comm.endswith("caddy"):
            raise SystemExit(f"greed: port 80 is held by {comm} (pid {holder}), so the ticket hosts cannot be routed")
        return
    CADDY_DIR.mkdir(parents=True, exist_ok=True)
    (CADDY_DIR / "Caddyfile").write_text(CADDYFILE)
    sh.detach(["caddy", "run", "--config", CADDY_DIR / "Caddyfile", "--adapter", "caddyfile"], CADDY_DIR / "caddy.log")
    for _ in range(20):
        if listeners(80):
            return
        time.sleep(0.25)
    raise SystemExit(f"greed: caddy did not come up on :80; see {CADDY_DIR}/caddy.log")


def up(tree: str) -> str:
    key = checkout_key(tree)
    p = ports(key)
    if not config.STACK_FRONTEND and not (Path(tree) / config.FRONTEND / "node_modules").is_dir():
        raise SystemExit(f"greed: {tree} has no frontend dependencies; install them, or wait for the background install")
    # PROJ-2880 and ML-2880 would share ports; freeing them for one would kill the other.
    other = db.one("SELECT key FROM stacks WHERE tree != ? AND fe = ?", tree, p["fe"])
    if other:
        raise SystemExit(f"greed: {other['key']} already serves on this checkout's ports; greed down it first")
    if key != "main":
        ensure_proxy()
    down(tree)
    launch = config.TMP / "greed-launch" / Path(tree).name
    launch.mkdir(parents=True, exist_ok=True)
    (launch / "init.gradle").write_text(INIT_GRADLE % {"debug": p["debug"], "dir": launch})
    origins = "" if key == "main" else f" --app.security.allowed-origins={p['url']}"
    be_log, fe_log = logs(tree)
    fill = {"tree": tree, "be_port": p["be"], "fe_port": p["fe"], "debug_port": p["debug"], "url": p["url"],
            "domain": config.SITE_DOMAIN}
    backend = config.STACK_BACKEND.format(**fill) if config.STACK_BACKEND else (f"cd {tree!r} && source tools/init-local.sh dev && cd {config.BACKEND} && "
               f"./gradlew greedLaunchConfig -I {str(launch / 'init.gradle')!r} --console=plain -q && "
               f"cd \"$(<{str(launch / 'workdir')!r})\" && exec java @{str(launch / 'jvm.args')!r} "
               f"-cp \"$(<{str(launch / 'classpath')!r})\" \"$(<{str(launch / 'main')!r})\" "
               f"--spring.profiles.active=LOCAL --server.port={p['be']}{origins}")
    be_pid = sh.detach(["zsh", "-c", backend], be_log)
    fe_dir = Path(tree) / config.FRONTEND
    if config.STACK_FRONTEND:
        fe_pid = sh.detach(["zsh", "-c", config.STACK_FRONTEND.format(**fill)], fe_log)
    elif key == "main":
        fe_pid = sh.detach(["pnpm", "--dir", fe_dir, "start"], fe_log)
    else:
        fe_pid = sh.detach(["pnpm", "--dir", fe_dir, "exec", "vite", "--host", "127.0.0.1", "--port", p["fe"], "--strictPort"],
                           fe_log, env_extra={"APP_BOX_DOMAIN": config.SITE_DOMAIN, "APP_BOX_PROXY_PORT": "80",
                                              "VITE_API_HOST": f"http://localhost:{p['be']}"})
    db.run("INSERT OR REPLACE INTO stacks VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)", tree, key, p["url"], p["fe"], p["be"],
           p["debug"], be_pid, fe_pid, time.time())
    return f"serving {Path(tree).name} on {p['url']}; API :{p['be']}, debugger :{p['debug']}\n  backend  log {be_log}\n  frontend log {fe_log}"


# --- status, for the UI ------------------------------------------------------

def port_open(port: int) -> bool:
    # Vite binds "localhost", which macOS resolves to ::1 only, so both families are tried.
    try:
        socket.create_connection(("localhost", port), timeout=0.3).close()
        return True
    except OSError:
        return False


def backend_healthy(port: int) -> bool:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/actuator/health", timeout=0.5) as r:
            return b'"UP"' in r.read()
    except OSError:
        return False


def alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def frontend_tree() -> str | None:
    pids = listeners(3000)
    if not pids:
        return None
    out = sh.run("lsof", "-a", "-p", pids[0], "-d", "cwd", "-Fn", check=False)
    cwd = next((l[1:] for l in out.splitlines() if l.startswith("n")), None)
    return cwd.removesuffix("/" + config.FRONTEND) if cwd else None


def status() -> dict[str, dict]:
    stacks = {r["tree"]: dict(r) for r in db.q("SELECT * FROM stacks")}
    # A main-checkout stack started outside greed (VS Code's hot reload) leaves no record, so
    # whichever checkout serves :3000 counts as served on the classic ports.
    if not any(s["fe"] == 3000 for s in stacks.values()):
        tree = frontend_tree()
        if tree and tree not in stacks:
            stacks[tree] = {"tree": tree, "key": "main", "url": "http://localhost:3000", "fe": 3000, "be": 8080,
                            "debug": 5005, "be_pid": 0, "fe_pid": 0, "since": time.time()}
    for s in stacks.values():
        s["frontend"], s["backend"] = port_open(s["fe"]), backend_healthy(s["be"])
        booting = any(alive(pid) for pid in (s["be_pid"], s["fe_pid"]) if pid)
        s["phase"] = "ready" if s["frontend"] and s["backend"] else "starting" if booting or s["frontend"] else "stopped"
    return stacks


def main_served() -> bool:
    """The main checkout is served when a listener on :3000 or :8080 runs from it."""
    for port in (3000, 8080):
        for pid in listeners(port):
            if (cwd_of(pid) + "/").startswith(str(config.REPO) + "/"):
                return True
    return False
