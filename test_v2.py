import tempfile
import threading
import unittest
from pathlib import Path

from github_api import GitHub
from records import Invalid, Ledger, normalize
from service import Desk
from test_tracker import issue


class DiscoveryTests(unittest.TestCase):
    def test_pages_and_signals(self):
        calls = []

        def fetch(path):
            calls.append(path)
            if path == "/user":
                return {"login": "sample"}
            if path.startswith("/user/repos?"):
                self.assertIn("affiliation=owner", path)
                self.assertIn("visibility=all", path)
                if path.endswith("page=1"):
                    return [{"full_name": "sample/p" + str(n)} for n in range(100)]
                return [{"full_name": "other/skipped"}, {"full_name": "sample/alpha", "private": True,
                                                          "fork": True, "archived": True}]
            self.assertIn("/repos/sample/alpha/issues?state=open", path)
            return [issue(n, uid=n) for n in range(1, 101)] if path.endswith("page=1") else [issue(101, uid=101)]

        gh = GitHub(fetch)
        self.assertEqual(101, len(gh.owned()))
        self.assertEqual(101, len(gh.open_issues("sample/alpha")))
        self.assertEqual(5, len(calls))
        from discovery import classify
        for value in [issue(), issue(title="登录规格 v0.1", body=""), issue(title="[TPD-SPEC] 登录", body=""),
                      issue(body="## 问题\nA\n## 方案\nB\n## 用户故事\nC"), issue(labels=[{"name": "spec"}], body="")]:
            self.assertEqual("spec", classify(value))
        for value in [issue(pull_request={}), issue(parent_issue_url="parent"), issue(state="closed"),
                      issue(title="[Spec] 的实现", body="## Parent\n#82"), issue(body="修复", labels=["ready-for-agent"])]:
            self.assertIsNone(classify(value))
        self.assertEqual("review", classify(issue(body="## Problem Statement\nA\n## Solution\nB")))
        self.assertEqual("review", classify(issue(body="", title="导入需求规格草案")))


class Samples:
    def __init__(self):
        self.by_repo = {"sample/alpha": [issue(), issue(19, uid=119, body="", title="导入规格草案"),
                                         issue(20, uid=120, body="## Problem Statement\nA\n## Solution\nB"),
                                         issue(21, uid=121, pull_request={}), issue(22, uid=122, parent_id=118)],
                        "sample/beta": [issue(repo="beta", uid=218)]}
        self.failing = "sample/beta"
        self.listed = []
        self.individual = {}

    def owned(self):
        return list(self.by_repo)

    def open_issues(self, repo):
        self.listed.append(repo)
        if self.failing == repo:
            raise Invalid("仓库不可用")
        return self.by_repo[repo]

    def get(self, url):
        if url not in self.individual:
            raise Invalid("原件不可用")
        return self.individual[url]

    def tickets(self, parent):
        return [issue(33, uid=333, state="closed")] if parent["id"] == 118 else []


class SyncTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Ledger(Path(tmp.name) / "specs.db")
        self.remote = Samples()
        self.desk = Desk(self.store, self.remote)

    def test_discover_decide_retry_and_refresh(self):
        result = self.desk.sync()
        self.assertEqual((2, 1, 2, 1), tuple(result[x] for x in ("done", "added", "pending", "errors")))
        self.assertEqual(["sample/beta"], list(result["failed"]))
        row, = self.desk.items()
        self.assertEqual(("118", "333", []), (row["id"], row["tickets"][0]["id"], row["history"]))
        self.desk.note("118", "本地")
        self.desk.decide("119", "ignore")
        self.desk.decide("120", "include")
        self.assertEqual([], self.store.reviews())
        self.remote.failing = None
        follow = self.desk.sync("sample/beta")
        self.assertEqual((1, 1, 0), (follow["done"], follow["added"], follow["errors"]))
        self.assertEqual(["sample/alpha", "sample/beta", "sample/beta"], self.remote.listed)
        with self.assertRaises(Invalid):
            self.desk.sync("other/forbidden")
        self.desk = Desk(self.store, self.remote)
        self.remote.by_repo["sample/alpha"].pop(0)
        self.assertEqual(1, self.desk.sync()["errors"])
        item = lambda: next(x for x in self.desk.items() if x["id"] == "118")
        self.assertEqual("open", item()["state"])
        self.assertEqual([], self.store.reviews())
        self.remote.individual[row["url"]] = issue(state="closed")
        self.assertEqual(1, self.desk.sync()["closed"])
        self.assertEqual("closed", item()["state"])
        self.remote.by_repo["sample/alpha"].append(issue())
        self.assertEqual(1, self.desk.sync()["reopened"])
        self.assertEqual("本地", item()["note"])
        self.assertEqual(3, len(self.desk.items()))
        self.assertEqual(0, self.desk.sync()["added"])
        self.assertNotIn("正文专用字串".encode(), self.store.db.read_bytes())

    def test_missing_auth_does_not_erase(self):
        self.store.register(normalize(issue()), None)
        self.desk.note("118", "已导入")
        def blocked(path):
            raise Invalid("请配置 SPEC_TRACKER_GITHUB_TOKEN")
        result = Desk(self.store, GitHub(blocked)).sync()
        self.assertIn("SPEC_TRACKER_GITHUB_TOKEN", result["message"])
        self.assertEqual(1, result["errors"])
        self.assertEqual("已导入", self.desk.items()[0]["note"])


class ExitTests(unittest.TestCase):
    def test_last_tab_timer(self):
        from lifetime import Lifetime
        clock = [0]
        lifetime = Lifetime(clock=lambda: clock[0])
        lifetime.enter()
        lifetime.enter()
        lifetime.leave()
        clock[0] = 10000
        self.assertFalse(lifetime.expired())
        lifetime.leave()
        clock[0] += 899
        self.assertFalse(lifetime.expired())
        lifetime.enter()
        clock[0] += 2
        self.assertFalse(lifetime.expired())
        lifetime.leave()
        clock[0] += 900
        self.assertTrue(lifetime.expired())

    def test_draft_failure_cancel_and_exit(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Ledger(Path(folder) / "desk.db")
            store.register(normalize(issue()), None)
            desk = Desk(store, Samples())
            edit = dict(id="118", note="保留输入", base="", editor="a", seq=2)
            desk.draft(edit)
            desk.draft(dict(edit, seq=1, note="过期"))
            self.assertEqual("保留输入", Ledger(store.db).items()[0]["draft"])
            with self.assertRaises(Invalid):
                desk.finish(dict(edit, base="失效版本"))
            self.assertFalse(desk.stopped.is_set())
            self.assertEqual("保留输入", desk.items()[0]["draft"])
            desk.draft(dict(edit, note=None, seq=3))
            self.assertIsNone(desk.items()[0]["draft"])
            desk.finish(dict(edit, note="最后一笔"))
            row, = Ledger(store.db).items()
            self.assertEqual(("最后一笔", None), (row["note"], row["draft"]))
            self.assertTrue(desk.stopped.is_set())
            with self.assertRaises(Invalid):
                desk.sync()

    def test_exit_mid_sync(self):
        entered, go = threading.Event(), threading.Event()
        calls = []
        class Blocking(Samples):
            def owned(self):
                return ["sample/alpha", "sample/beta", "sample/gamma"]

            def open_issues(self, repo):
                calls.append(repo)
                if repo == "sample/beta":
                    entered.set()
                    go.wait(10)
                return self.by_repo[repo]
        with tempfile.TemporaryDirectory() as folder:
            desk = Desk(Ledger(Path(folder) / "desk.db"), Blocking())
            errors = []
            def background():
                try:
                    desk.sync()
                except Invalid as exc:
                    errors.append(str(exc))
            task = threading.Thread(target=background)
            task.start()
            try:
                self.assertTrue(entered.wait(10))
                self.assertEqual(1, desk.snapshot()["done"])
                desk.finish(None)
            finally:
                go.set()
                task.join(10)
            self.assertFalse(task.is_alive())
            self.assertEqual(1, len(errors))
            self.assertEqual(["sample/alpha", "sample/beta"], calls)
            self.assertEqual(["118"], [r["id"] for r in desk.items()])


class LoopbackTests(unittest.TestCase):
    def test_quit_after_commit(self):
        import json
        from http.client import HTTPConnection
        from webapp import make_server
        with tempfile.TemporaryDirectory() as folder, make_server(Path(folder)/"t.db", Samples()) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                def call(path, data=None):
                    con = HTTPConnection("127.0.0.1", server.server_port, timeout=10)
                    con.request("POST" if data is not None else "GET", "/api/" + path,
                                json.dumps(data) if data is not None else None, {"Content-Type": "application/json"})
                    response = con.getresponse()
                    payload = json.loads(response.read())
                    con.close()
                    return response.status, payload
                self.assertEqual(200, call("progress")[0])
                status, result = call("sync", {})
                self.assertEqual(2, len(result["reviews"]))
                self.assertEqual(200, call("review", {"id":"119", "action":"ignore"})[0])
                self.assertEqual(1, len(call("items")[1]["reviews"]))
                change = dict(id="118", base="", note="本地", seq=1, editor="A")
                self.assertEqual(200, call("draft", change)[0])
                self.assertEqual(400, call("exit", {"edit": dict(change, id="0")})[0])
                self.assertEqual(200, call("items")[0])
                self.assertEqual((200, {"saved": True}), call("exit", {"edit": change}))
                thread.join(5)
                self.assertFalse(thread.is_alive())
                self.assertEqual("本地", Ledger(Path(folder)/"t.db").items()[0]["note"])
            finally:
                server.shutdown()


class IntegrationTests(unittest.TestCase):
    def test_desktop_and_publish_share_storage(self):
        import tracker
        import os
        from unittest.mock import patch
        account = Path.home() / "AppData" / "Local"
        with patch.dict(os.environ, LOCALAPPDATA=str(account / "Packages" / "openai.codex_x" / "AC" / "#!sandbox.1234")):
            self.assertEqual(account / "SpecTracker", tracker.data_dir())
        with patch.dict(os.environ, LOCALAPPDATA=str(account / "normal")):
            self.assertEqual(account / "normal" / "SpecTracker", tracker.data_dir())

    def test_unchanged_source_keeps_verified_summary(self):
        with tempfile.TemporaryDirectory() as folder:
            ledger = Ledger(Path(folder)/"t.db")
            ledger.register(dict(normalize(issue()), summary="已核对的简介"), None)
            remote = Samples()
            desk = Desk(ledger, remote)
            desk.sync()
            self.assertEqual("已核对的简介", desk.items()[0]["summary"])
            remote.by_repo["sample/alpha"][0].update(body="## Solution\n新增表格", updated_at="2026-12-12T00:00:00Z")
            desk.sync()
            self.assertEqual("新增表格", desk.items()[0]["summary"])

    def test_no_credentials_can_still_check_known_public_parent(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as folder, patch.dict("os.environ", clear=True):
            ledger = Ledger(Path(folder)/"t.db")
            ledger.register(normalize(issue()), None)
            client = GitHub()
            with patch.object(client, 'get', return_value=issue(state="closed", sub_issues_summary={"total":0})):
                result = Desk(ledger,client).sync()
            self.assertEqual(1,result["closed"])
            self.assertIn("SPEC_TRACKER_GITHUB_TOKEN", result["message"])

    def test_client_closed_during_sync_reply(self):
        from webapp import Handler
        from unittest.mock import Mock
        handler = object.__new__(Handler)
        handler.send_bytes = Mock(side_effect=ConnectionAbortedError("tab closed"))
        handler.reply({"items":[]})
        handler.send_bytes.assert_called_once()
