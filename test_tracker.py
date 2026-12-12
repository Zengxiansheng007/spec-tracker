import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


def issue(number=18, repo="alpha", uid=118, **fields):
    return dict({"html_url": f"https://github.com/sample/{repo}/issues/{number}",
                 "number": number, "id": uid, "title": "批量导出", "state": "open",
                 "body": "## Problem Statement\n无法导出。\n## Solution\n支持按月导出报表。\n## User Stories\n正文专用字串",
                 "created_at": "2026-12-11T03:10:00Z", "updated_at": "2026-12-11T03:10:00Z"}, **fields)


class TrackerTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = Path(folder.name) / "specs.db"

    def command(self, *args, code=0):
        result = subprocess.run([sys.executable, "-B", "tracker.py", "--db", str(self.db), *args],
                                capture_output=True, encoding="utf-8", timeout=60,
                                env={**os.environ, "PYTHONUTF8": "1"})
        self.assertEqual(code, result.returncode, result.stdout + result.stderr)
        return json.loads(result.stdout)

    def publish(self, value, code=0):
        path = self.db.parent / "receipt.json"
        path.write_text(json.dumps(value), encoding="utf-8")
        return self.command("publish", str(path), code=code)

    def test_register_without_page(self):
        self.publish(issue())
        item, = self.command("list")
        self.assertEqual(("sample/alpha", 18, "批量导出"), (item["repo"], item["number"], item["title"]))
        self.assertIn("支持按月导出报表", item["summary"])
        self.assertEqual(["2026-12-11T03:10:00Z"], item["history"])
        self.assertNotIn("正文专用字串".encode(), self.db.read_bytes())

    def test_republish_and_two_repositories(self):
        self.publish(issue())
        self.publish(issue(repo="beta", uid=218))
        second = dict(issue=issue(title="新版", updated_at="2026-12-12T01:00:00Z"),
                      published_at="2026-12-12T01:00:00Z")
        self.publish(second)
        self.publish(second)
        self.publish(issue())
        items = {x["repo"]: x for x in self.command("list")}
        self.assertEqual(2, len(items))
        self.assertEqual("新版", items["sample/alpha"]["title"])
        self.assertEqual(2, len(items["sample/alpha"]["history"]))
        self.assertEqual(1, len(items["sample/beta"]["history"]))

    def test_preview_confirm_and_note(self):
        from records import Ledger
        from service import Desk
        ui = Desk(Ledger(self.db), Remote())
        preview = ui.preview(issue()["html_url"])
        self.assertEqual([], ui.items())
        ui.confirm(preview["key"])
        ui.note("118", "第一行\n第二行")
        ui.note("118", "第一行\n周五")
        self.publish(issue())
        item, = Desk(Ledger(self.db), Remote()).items()
        self.assertEqual("第一行\n周五", item["note"])
        self.assertEqual(1, len(item["history"]))

    def test_follow_parent_reopen_and_ticket_failure(self):
        from records import Ledger, Invalid
        from service import Desk
        remote = Remote()
        ui = Desk(Ledger(self.db), remote)
        ui.confirm(ui.preview(issue()["html_url"])["key"])
        remote.children = [issue(n, uid=n, state="closed") for n in range(25, 60)]
        ui.sync()
        previous, = ui.items()
        self.assertEqual(("open", 35), (previous["state"], len(previous["tickets"])))
        remote.current = issue(state="closed")
        remote.children = Invalid("部分请求失败")
        ui.sync()
        x, = ui.items()
        self.assertEqual(("closed", 35, previous["tickets_at"]), (x["state"], len(x["tickets"]), x["tickets_at"]))
        self.assertIn("失败", x["error"])
        ui.note("118", "离线更新")
        remote.current, remote.children = issue(), []
        ui.sync()
        x, = ui.items()
        self.assertEqual(("open", [], None, "离线更新"), (x["state"], x["tickets"], x["error"], x["note"]))


class Remote:
    def __init__(self):
        self.current = issue()
        self.children = []

    def get(self, url):
        return self.current

    def tickets(self, parent):
        if isinstance(self.children, Exception):
            raise self.children
        return self.children


class GitHubTests(unittest.TestCase):
    def test_read_direct_pages_and_reject_foreign_urls(self):
        from github_api import GitHub
        from records import Invalid, normalize
        calls = []

        def get(path):
            calls.append(path)
            if path.endswith("page=2"):
                return [issue(n, uid=n) for n in range(31, 36)]
            return [issue(n, uid=n) for n in range(1, 31)]

        client = GitHub(get)
        root = issue(sub_issues_summary={"total": 35})
        self.assertEqual(35, len(client.tickets(root)))
        self.assertEqual(2, len(calls))
        with self.assertRaises(Invalid):
            client.get("https://other.test/sample/alpha/issues/18")
        for obj in [issue(parent_issue_url="parent"), issue(pull_request={}), issue(number=1, html_url=issue()["html_url"])]:
            with self.assertRaises(Invalid):
                normalize(obj)
        with self.assertRaises(Invalid):
            GitHub(lambda _: [issue()]).tickets(root)

    def test_pending_when_local_write_fails_then_replay_once(self):
        from records import Ledger
        from service import Desk
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name)
        database = path / "specs.db"
        database.mkdir()
        receipt = path / "input.json"
        receipt.write_text(json.dumps(issue()), encoding="utf-8")
        cmd = [sys.executable, "-B", "tracker.py", "--db", str(database), "publish", str(receipt)]
        result = subprocess.run(cmd, capture_output=True, timeout=60)
        self.assertEqual("pending", json.loads(result.stdout)["status"])
        database.rmdir()
        ui = Desk(Ledger(database), Remote())
        ui.sync()
        ui.sync()
        item, = ui.items()
        self.assertEqual(["2026-12-11T03:10:00Z"], item["history"])


class HttpTests(unittest.TestCase):
    def test_local_desk(self):
        from webapp import make_server
        from http.client import HTTPConnection
        import threading
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        server = make_server(Path(folder.name) / "s.db", Remote())
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)

        def call(url, obj=None, origin=None, expected=200):
            con = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            headers = {"Content-Type": "application/json"}
            if origin:
                headers["Origin"] = origin
            con.request("POST" if obj is not None else "GET", url, json.dumps(obj) if obj is not None else None, headers)
            response = con.getresponse()
            self.assertEqual(expected, response.status)
            data = json.loads(response.read())
            con.close()
            return data

        self.assertEqual([], call("/api/items")["items"])
        call("/api/sync", {}, "https://other.test", 403)
        call("/api/preview", {"url": "file:///unexpected"}, expected=400)
        preview = call("/api/preview", {"url": issue()["html_url"]})
        self.assertEqual([], call("/api/items")["items"])
        call("/api/confirm", {"key": preview["key"]})
        call("/api/note", {"id": "118", "note": "hello"})
        self.assertEqual("hello", call("/api/items")["items"][0]["note"])
        self.assertEqual([], call("/api/sync", {})["items"][0]["tickets"])


class ReceiptTests(unittest.TestCase):
    def test_lean_receipt_timing_and_content(self):
        from service import publication
        from records import Invalid
        remote = Remote()
        lean = issue()
        for k in ("body", "created_at", "updated_at"):
            lean.pop(k)
        data, when = publication(remote, {"issue": lean})
        self.assertEqual("2026-12-11T03:10:00Z", when)
        self.assertIn("支持按月导出", data["summary"])
        with self.assertRaises(Invalid):
            publication(remote, {"issue": dict(lean, id=15)})
        with self.assertRaises(Invalid):
            publication(remote, {"issue": lean, "result": "unknown"})
        with self.assertRaises(Invalid):
            publication(remote, {"issue": issue(pull_request={})})

    def test_minimal_stdin_without_github(self):
        from records import Ledger
        with tempfile.TemporaryDirectory() as work:
            db = Path(work)/"check.db"
            raw = issue()
            raw.pop("body")
            raw["summary"] = "按月导出报表"
            process = subprocess.run([sys.executable, "-B", "tracker.py", "--db", str(db), "publish", "-"],
                                     input=json.dumps({"issue": raw}, ensure_ascii=False).encode(),
                                     capture_output=True, timeout=60)
            self.assertEqual(0, process.returncode, process.stdout)
            self.assertEqual("按月导出报表", Ledger(db).items()[0]["summary"])

    def test_direct_install(self):
        with tempfile.TemporaryDirectory() as base:
            sandbox = Path(base)
            entry = sandbox / "to-spec" / "SKILL.md"
            entry.parent.mkdir()
            entry.write_text("original\n## Validation\npreserved\n", encoding="utf-8")
            desk = sandbox / "desktop"
            desk.mkdir()
            cmd = ["pwsh.exe", "-NoLogo", "-NonInteractive", "-File",
                   str(Path("install.ps1").resolve()), "-Stage", str(sandbox)]
            for _ in range(2):
                done = subprocess.run(cmd, capture_output=True, timeout=120)
                self.assertEqual(0, done.returncode, done.stderr[-1000:])
            value = entry.read_text(encoding="utf-8-sig")
            self.assertEqual(1, value.count("<!-- local-spec-tracker:start -->"))
            self.assertIn("## Validation\npreserved", value)
            self.assertTrue((desk/"Spec 管理台.lnk").is_file())
            self.assertEqual(1, len(list((sandbox/"backup").glob("*.md"))))
