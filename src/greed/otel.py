"""A minimal OTLP/HTTP JSON receiver for Claude Code's own metrics (tokens, cost, lines, commits, PRs,
active time), so stats read official numbers instead of scraping transcripts. The same local server
serves greed's page (web.py)."""
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config, db


def attrs(kv: list[dict]) -> dict:
    out = {}
    for a in kv or []:
        v = a.get("value") or {}
        out[a["key"]] = next(iter(v.values()), None) if v else None
    return out


def points(body: dict) -> list[tuple]:
    rows = []
    for rm in body.get("resourceMetrics", []):
        res = attrs((rm.get("resource") or {}).get("attributes"))
        for sm in rm.get("scopeMetrics", []):
            for m in sm.get("metrics", []):
                data = m.get("sum") or m.get("gauge") or {}
                for p in data.get("dataPoints", []):
                    a = {**res, **attrs(p.get("attributes"))}
                    value = p.get("asDouble", p.get("asInt", 0))
                    at = int(p.get("timeUnixNano", 0)) / 1e9 or time.time()
                    rows.append((at, m["name"], float(value), a.get("session.id"), json.dumps(a)))
    return rows


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        from . import web
        if not web.get(self):
            self.send_error(404)

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        from . import web
        if web.post(self, body):
            return
        if self.path.endswith("/v1/metrics"):
            try:
                rows = points(json.loads(body or b"{}"))
                with db.tx() as c:
                    c.executemany("INSERT INTO metrics VALUES (?, ?, ?, ?, ?)", rows)
            except (ValueError, KeyError):
                pass
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


def serve(log) -> None:
    """Binds in the background: on a restart the old daemon can still hold the port for a few seconds,
    and giving up then left greed's page and the metrics without a server until the next restart."""
    def run():
        for attempt in range(60):
            try:
                server = ThreadingHTTPServer(("127.0.0.1", config.OTEL_PORT), Handler)
            except OSError as e:
                if attempt == 59:
                    log(f"web: port {config.OTEL_PORT} still taken after a minute ({e}); no page and no metrics")
                    return
                time.sleep(1)
                continue
            log(f"web: http://127.0.0.1:{config.OTEL_PORT}/")
            server.serve_forever()
            return
    threading.Thread(target=run, daemon=True).start()
