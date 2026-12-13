"""Loopback-only HTTP UI. Static asset allowlist and same-origin JSON writes."""
import hashlib
import json
import os
import secrets
import select
import threading
import sqlite3
import webbrowser
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from github_api import GitHub
from lifetime import Lifetime
from records import Invalid, Ledger
from service import Desk
from prd import Library

PROTOCOL = 4
ROOT = Path(__file__).resolve().parent
LOCAL = "127.0.0.1"
ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/prd.js": ("prd.js", "text/javascript"), "/prd.css": ("prd.css", "text/css"),
          "/style.css": ("style.css", "text/css"), "/mark.svg": ("mark.svg", "image/svg+xml")}


class LocalServer(ThreadingHTTPServer):
    def service_actions(self):
        with self.life.lock:
            if self.life.expired() and not self.desk.stopped.is_set():
                with self.desk.lock:
                    self.desk.stopped.set()
                threading.Thread(target=self.shutdown, daemon=True).start()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def send_bytes(self, status, content, mime):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; "
                         "object-src 'none'; base-uri 'none'; form-action 'self'")
        self.end_headers()
        self.wfile.write(content)

    def reply(self, data, status=200):
        try:
            self.send_bytes(status, json.dumps(data, ensure_ascii=False).encode(), "application/json")
        except ConnectionError:
            # A closing tab can drop the socket after a successful commit.
            self.close_connection = True

    def allowed(self):
        host = f"{LOCAL}:{self.server.server_port}"
        return (self.headers.get("Host") == host and
                self.headers.get("Origin", "http://" + host) == "http://" + host and
                self.headers.get("Sec-Fetch-Site") not in ("cross-site", "same-site"))

    def presence(self):
        # The browser closes its EventSource on pagehide. TCP EOF covers crashes and killed tabs.
        life = self.server.life
        with life.lock:
            self.server.desk.active()
            life.enter()
        try:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(b"data: open\n\n")
            while not self.server.desk.stopped.is_set():
                if select.select([self.connection], [], [], 0.25)[0]:
                    return
            self.wfile.write(b"data: exit\n\n")
        except OSError:
            pass
        finally:
            life.leave()

    def listing(self):
        desk = self.server.desk
        return {"items": desk.items(), "reviews": desk.store.reviews()}

    def do_GET(self):
        if not self.allowed():
            return self.reply({"error": "仅允许本机页面访问。"}, 403)
        try:
            if self.path in ASSETS:
                name, mime = ASSETS[self.path]
                return self.send_bytes(200, (ROOT / "static" / name).read_bytes(), mime)
            if self.path == "/api/prd":
                return self.reply(self.server.library.request({"action": "list"}))
            if self.path == "/api/items":
                return self.reply(self.listing())
            if self.path == "/api/progress":
                return self.reply(self.server.desk.snapshot())
            if self.path == "/api/presence":
                return self.presence()
            if self.path == "/health":
                return self.reply({"status": "ready"})
            if self.path == "/identity":
                return self.reply(self.server.identity)
            return self.reply({"error": "未找到。"}, 404)
        except (OSError, sqlite3.Error, ValueError):
            self.reply({"error": "暂时无法读取本地清单。"}, 503)

    def do_POST(self):
        if not self.allowed() or self.headers.get_content_type() != "application/json":
            return self.reply({"error": "请从本机管理台操作。"}, 403)
        desk = self.server.desk
        try:
            size = int(self.headers.get("Content-Length", 0))
            if not 0 < size <= 1024 * 1024:
                raise Invalid("请求大小无效。")
            data = json.loads(self.rfile.read(size))
            if not isinstance(data, dict):
                raise Invalid("请求格式无效。")
            desk.active()
            if self.path == "/api/prd":
                if data.get("action") not in ("read", "scope", "list", "sync", "assign", "decide"):
                    raise Invalid("未知清单操作。")
                return self.reply(self.server.library.request(data))
            if self.path == "/api/exit":
                desk.finish(data.get("edit"))
                try:
                    self.reply({"saved": True})
                    self.wfile.flush()
                finally:
                    self.server.shutdown()
                return
            if self.path == "/api/draft":
                desk.draft(data)
                return self.reply({"saved": True})
            if self.path == "/api/review":
                desk.decide(data["id"], data["action"])
                return self.reply(self.listing())
            if self.path == "/api/preview":
                return self.reply(desk.preview(data["url"]))
            if self.path == "/api/confirm":
                return self.reply({"id": desk.confirm(data["key"]), **self.listing()})
            if self.path == "/api/sync":
                return self.reply({**desk.sync(data.get("retry")), **self.listing()})
            if self.path == "/api/note":
                desk.note(data["id"], data["note"], data.get("base"))
                return self.reply(self.listing())
            self.reply({"error": "未找到。"}, 404)
        except Invalid as exc:
            self.reply({"error": str(exc)}, 400)
        except (KeyError, ValueError, TypeError):
            self.reply({"error": "请求格式无效。"}, 400)
        except (OSError, sqlite3.Error):
            self.reply({"error": "无法写入清单，请检查本机权限或磁盘空间。"}, 503)


def make_server(db, github, instance=None):
    desk = Desk(Ledger(db), github)
    desk.items()
    server = LocalServer((LOCAL, 0), Handler)
    server.life = Lifetime()
    server.desk = desk
    server.library = Library(db)
    server.identity = {"source_sha256": hashlib.sha256((ROOT / "tracker.py").read_bytes()).hexdigest(),
                       "protocol": PROTOCOL, "pid": os.getpid(), "database": str(db.resolve()),
                       "instance_id": instance or secrets.token_hex(16)}
    return server


def active_port(session, db):
    try:
        previous = json.loads(session.read_text(encoding="utf-8"))
        port = int(previous["port"])
        con = HTTPConnection(LOCAL, port, timeout=1)
        try:
            con.request("GET", "/identity")
            result = json.loads(con.getresponse().read(4096))
            if (result["instance_id"] == previous["key"] and result["database"] == str(db)
                    and result.get("protocol") == PROTOCOL):
                return port
        finally:
            con.close()
    except (OSError, HTTPException, ValueError, KeyError, TypeError):
        pass
    return None


def open_browser(port):
    url = f"http://{LOCAL}:{port}/"
    if not webbrowser.open(url):
        raise Invalid("请在浏览器中打开 " + url)


def launch(db, port_file=None, instance=None):
    session = db.with_suffix(".session")
    if not port_file:
        port = active_port(session, db)
        if port:
            return open_browser(port)
    with make_server(db, GitHub(db=db), instance) as server:
        info = {"port": server.server_port}
        if port_file:
            port_file.write_text(json.dumps(info), encoding="utf-8")
        else:
            info["key"] = server.identity["instance_id"]
            session.write_text(json.dumps(info), encoding="utf-8")
            open_browser(server.server_port)
        server.serve_forever()
