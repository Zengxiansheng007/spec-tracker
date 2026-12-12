"""Isolated browser acceptance with a real loopback service and a read-only fixture."""
import os
import tempfile
import threading
import unittest
from pathlib import Path

from playwright.sync_api import sync_playwright, expect

from test_tracker import issue
from webapp import make_server


class Fixture:
    def __init__(self):
        self.rows = {}
        for repo, n, uid, title, summary, state in [
            ("platform", 18, 118, "批量导出月度报表", "按选定月份打包导出报表，保留原有列顺序。", "open"),
            ("platform", 21, 121, "下载记录与失败重试", "在下载记录中重新发起失败的任务。", "open"),
            ("platform", 6, 106, "筛选条件记忆", "再次打开时还原筛选条件。", "closed"),
            ("mobile", 18, 218, "移动端权限申请", "支持查看审批状态及申请记录。", "open")]:
            row = issue(n, repo, uid, title=title, body="## Solution\n" + summary, state=state)
            self.rows[row["html_url"]] = row
        self.offline = False

    def get(self, url):
        from records import Invalid
        if self.offline:
            raise Invalid("连接失败")
        return self.rows[url]

    def tickets(self, parent):
        if parent["id"] != 118:
            return []
        return [issue(n + 30, "platform", 130 + n, title=title, state="closed" if n < 3 else "open",
                      state_reason="not_planned" if n == 2 else None)
                for n, title in enumerate(["选择报表月份", "导出内容校验", "旧版样式兼容", "批量下载", "回归验证"])]


class BrowserTests(unittest.TestCase):
    def test_desk(self):
        def capture(name):
            if os.environ.get("SPEC_PROOF_DIR"):
                target = Path(os.environ["SPEC_PROOF_DIR"]) / (name + ".png")
                page.screenshot(path=str(target), full_page=True, animations="disabled")

        remote = Fixture()
        with tempfile.TemporaryDirectory() as folder, make_server(Path(folder)/"a.db", remote) as server:
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(headless=True, timeout=90000)
                    page = browser.new_page(viewport={"width": 1360, "height": 900}, locale="zh-CN")
                    page.set_default_timeout(15000)
                    errors, calls = [], []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.on("request", lambda r: calls.append(r.url))
                    origin = "http://127.0.0.1:" + str(server.server_port)
                    response = page.goto(origin, timeout=45000)
                    self.assertEqual(200, response.status)
                    expect(page.get_by_text("还没有 Spec", exact=True)).to_be_visible()
                    sync = page.get_by_role("button", name="手动同步")
                    expect(sync).to_be_enabled()
                    capture("empty")
                    url = list(remote.rows)[0]
                    page.get_by_role("button", name="补录 Spec").first.click()
                    page.locator("input[type=url]").fill(url)
                    page.get_by_role("button", name="预览", exact=True).click()
                    expect(page.get_by_text("批量导出月度报表")).to_be_visible()
                    page.get_by_role("button", name="确认补录").click()
                    row = page.locator('article[data-id="118"]')
                    expect(row).to_be_visible()
                    from records import normalize
                    for value in remote.rows.values():
                        server.desk.store.register(normalize(value), value["created_at"])
                    sync.click()
                    expect(page.locator("article")).to_have_count(3)
                    expect(sync).to_be_enabled()
                    before = calls.count(origin + "/api/sync")
                    row.get_by_role("button", name="展开工单").click()
                    expect(row).to_contain_text("3/5")
                    expect(row).to_contain_text("取消")
                    page.bring_to_front()
                    self.assertEqual(before, calls.count(origin + "/api/sync"))
                    row.get_by_role("button", name="添加备注").click()
                    page.locator("textarea").fill("周五复测大文件\n确认列顺序")
                    page.get_by_role("button", name="保存备注").click()
                    expect(row).to_contain_text("确认列顺序")
                    capture("desk")
                    page.set_viewport_size({"width": 390, "height": 844})
                    capture("mobile")
                    self.assertTrue(page.evaluate("document.documentElement.scrollWidth<=innerWidth"))
                    page.set_viewport_size({"width": 1360, "height": 900})
                    page.locator("select").select_option("sample/platform")
                    expect(page.locator("article")).to_have_count(2)
                    page.locator('[data-state="closed"]').click()
                    expect(page.locator("article")).to_have_count(1)
                    page.locator('[data-state="open"]').click()
                    remote.rows[url]["state"] = "closed"
                    sync.click()
                    expect(row).to_have_count(0)
                    remote.rows[url]["state"] = "open"
                    sync.click()
                    expect(row).to_contain_text("周五复测")
                    remote.offline = True
                    sync.click()
                    expect(row).to_contain_text("未更新")
                    row.get_by_role("button", name="编辑备注").click()
                    page.locator("textarea").fill("离线笔记")
                    page.get_by_role("button", name="保存备注").click()
                    expect(row).to_contain_text("离线笔记")
                    page.reload()
                    expect(row).to_contain_text("离线笔记")
                    self.assertFalse(errors, errors)
                    self.assertTrue(all(u.startswith(origin + "/") for u in calls))
                    browser.close()
            finally:
                server.shutdown()


    def test_discovery_retry_and_exit(self):
        from test_v2 import Samples
        from records import Ledger
        remote = Samples()
        with tempfile.TemporaryDirectory() as folder, make_server(Path(folder)/"b.db", remote) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(headless=True, timeout=90000)
                    page = browser.new_page(viewport={"width": 1280, "height": 800}, locale="zh-CN")
                    page.set_default_timeout(8000)
                    errors = []
                    page.on("pageerror", lambda e: errors.append(str(e)))
                    page.add_init_script("window.close = () => {};")
                    page.goto("http://127.0.0.1:" + str(server.server_port), timeout=45000)
                    expect(page.locator("#exit")).to_have_text("保存并退出")
                    expect(page.locator("article")).to_have_count(1)
                    expect(page.locator("#warning")).to_contain_text("sample/beta")
                    remote.failing = None
                    page.get_by_role("button", name="重试").click()
                    expect(page.locator("article")).to_have_count(2)
                    page.locator('[data-state="review"]').click()
                    expect(page.locator("article")).to_have_count(2)
                    if os.getenv("SPEC_PROOF_DIR"):
                        page.screenshot(path=str(Path(os.environ["SPEC_PROOF_DIR"])/"pending.png"))
                    page.get_by_role("button", name="忽略", exact=True).first.click()
                    expect(page.locator("article")).to_have_count(1)
                    page.get_by_role("button", name="确认收录").click()
                    page.locator('[data-state="open"]').click()
                    expect(page.locator("article")).to_have_count(3)
                    row = page.locator('[data-id="118"]')
                    row.locator(".editnote").click()
                    area = page.locator("textarea")
                    area.fill("待恢复的备注")
                    expect(page.locator("#draftStatus")).to_contain_text("已暂存")
                    page.reload()
                    expect(row).to_contain_text("草稿")
                    row.locator(".editnote").click()
                    expect(area).to_have_value("待恢复的备注")
                    area.fill("退出前的最后修改")
                    page.route("**/api/exit", lambda r: r.fulfill(status=503, json={"error":"磁盘不可写"}))
                    page.locator("#exitEdit").click()
                    expect(page.locator("#invalid")).to_contain_text("磁盘不可写")
                    expect(area).to_have_value("退出前的最后修改")
                    self.assertFalse(server.desk.stopped.is_set())
                    page.unroute("**/api/exit")
                    page.locator("#exitEdit").click()
                    expect(page.get_by_text("已保存并退出", exact=True)).to_be_visible()
                    thread.join(5)
                    self.assertFalse(thread.is_alive())
                    saved = next(r for r in Ledger(Path(folder)/"b.db").items() if r["id"]=="118")
                    self.assertEqual("退出前的最后修改", saved["note"])
                    self.assertFalse(errors, errors)
                    browser.close()
            finally:
                server.shutdown()

    def test_close_and_reopen(self):
        import time
        from lifetime import Lifetime
        with tempfile.TemporaryDirectory() as folder, make_server(Path(folder)/"c.db", Fixture()) as server:
            def wait_pages(n):
                end = time.monotonic() + 10
                while server.life.pages != n and time.monotonic() < end:
                    time.sleep(.05)
                self.assertEqual(n, server.life.pages)

            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with sync_playwright() as pw:
                    browser = pw.chromium.launch(headless=True, timeout=90000)
                    context = browser.new_context()
                    a, b = context.new_page(), context.new_page()
                    origin = "http://127.0.0.1:" + str(server.server_port)
                    a.goto(origin)
                    b.goto(origin)
                    wait_pages(2)
                    server.life.grace = 2
                    a.close()
                    wait_pages(1)
                    time.sleep(2.5)
                    self.assertTrue(thread.is_alive())
                    c = context.new_page()
                    b.close()
                    wait_pages(0)
                    c.goto(origin)
                    wait_pages(1)
                    time.sleep(2.5)
                    self.assertTrue(thread.is_alive())
                    c.close()
                    wait_pages(0)
                    thread.join(6)
                    self.assertFalse(thread.is_alive())
                    browser.close()
            finally:
                server.shutdown()
