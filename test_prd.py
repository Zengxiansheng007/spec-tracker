"""Acceptance through the local browser and the offline delivery entry."""
import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from playwright.sync_api import expect, sync_playwright

from test_ui import Fixture
from webapp import make_server


class Reader(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        pw = sync_playwright().start()
        cls.addClassCleanup(pw.stop)
        cls.browser = pw.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = self.root / "test.db"
        env = patch.dict(os.environ, CODEX_HOME=str(self.root))
        env.start()
        self.addCleanup(env.stop)
        self.remote = Fixture()
        self.server = make_server(self.db, self.remote)
        self.addCleanup(self.server.server_close)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.shutdown)
        self.page = self.browser.new_page(locale="zh-CN")
        self.addCleanup(self.page.close)
        self.page.set_default_timeout(15000)
        self.errors = []
        self.page.on("pageerror", lambda e: self.errors.append(str(e)))
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def tearDown(self):
        self.assertEqual([], self.errors)

    def button(self, name):
        return self.page.get_by_role("button", name=name, exact=True)

    def enter(self):
        self.page.goto(self.url, timeout=45000)
        self.button("PRD").click()

    def choose(self, *paths):
        self.button("查找范围").click()
        self.page.get_by_label("补充目录或文件").fill("\n".join(map(str, paths)))
        self.button("保存并查找").click()
        expect(self.page.get_by_label("补充目录或文件")).not_to_be_visible()

    def write(self, path, body):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(body, encoding="utf-8")
        return file

    def test_single(self):
        file = self.write("report.md", "# 月报设置\n\n生成工具：grill-with-docs\n版本：v0.1\n"
                          "项目：报表中心\n送审日期：2026-12-01\n\n按自然月汇总。\n\n## 选择月份\n月初可查看上月结果。")
        self.enter()
        self.choose(file)
        self.choose(file)
        row = self.page.locator(".prd-row")
        expect(row).to_have_count(1)
        for value in ["月报设置", "按自然月汇总", "v0.1", "待确认", "2026-12-01"]:
            expect(row).to_contain_text(value)
        self.page.set_viewport_size({"width": 390, "height": 844})
        expect(row.locator("time")).to_be_visible()
        row.click()
        expect(self.page.get_by_role("dialog")).to_contain_text("月初可查看上月结果")
        self.button("关闭阅读栏").click()
        self.enter()
        expect(row).to_have_count(1)
        self.assertTrue(self.page.evaluate("document.documentElement.scrollWidth <= innerWidth"))


    def projects(self, *roots):
        self.write("config.toml", "\n".join("[projects.'" + str(self.root / name) + "']" for name in roots))

    def test_scope(self):
        self.projects("chosen", "excluded")
        self.write("chosen/docs/requirements/a.md", "# 第一份\n生成工具：grill-with-docs\n版本：v1.0")
        self.write("chosen/docs/requirements/b.md", "# 第二份\n版本：v1.0")
        self.write("chosen/docs/interviews/b.md", "# 访谈记录\n目标文档 [第二份 v1.0](../requirements/b.md)\n### Q001")
        self.write("chosen/docs/requirements/c.md", "# 存疑\n版本：v1.0")
        self.write("chosen/docs/requirements/example.md", "# 验证样例\n版本：v1.0")
        self.write("excluded/docs/requirements/no.md", "# 不得加入\n生成工具：grill-with-docs")
        self.enter()
        self.button("查找范围").click()
        self.page.get_by_role("checkbox", name=str(self.root / "chosen")).check()
        self.button("保存并查找").click()
        count = self.page.locator("#prdCount")
        expect(count).to_have_text("2 份")
        expect(self.page.get_by_text("由访谈记录匹配", exact=False).first).to_be_visible()
        self.button("收录").click()
        expect(count).to_have_text("3 份")
        self.button("撤销收录").click()
        expect(count).to_have_text("2 份")
        self.button("忽略").click()
        self.button("撤销忽略").click()
        expect(self.button("收录")).to_be_visible()
        self.projects("chosen", "excluded", "another")
        self.write("another/docs/requirements/x.md", "# 新加入\n生成工具：grill-with-docs")
        self.enter()
        expect(self.page.get_by_text("新加入", exact=True)).to_be_visible()
        expect(self.page.get_by_text("不得加入")).to_have_count(0)


    def draft(self, name, fields="", version="v0.1", text="规则正文"):
        return self.write("docs/requirements/"+name+".md", "# "+name+"\n生成工具：grill-with-docs\n"
                          "版本："+version+"\n送审日期：2026-12-01\n"+fields+"\n\n"+text)

    def test_group(self):
        self.draft("普通", "项目：阅读器", text="可以使用 alpha 阅读。")
        self.draft("共用", "关联 Skill：alpha、beta")
        self.draft("混合", "项目：阅读器\n需修改 Skill：beta")
        self.draft("未归档")
        self.enter()
        self.choose(self.root)
        expect(self.page.locator("#prdCount")).to_have_text("4 份")
        rows = self.page.locator(".prd-row")
        expect(rows).to_have_count(6)
        self.button("Skill").click()
        expect(rows).to_have_count(3)
        self.page.get_by_placeholder("搜索名称、简介或分组").fill("alpha")
        expect(rows).to_have_count(1)
        rows.click()
        self.button("关闭阅读栏").click()
        expect(rows).to_have_count(1)
        self.page.get_by_placeholder("搜索名称、简介或分组").clear()
        self.button("待归类").click()
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text("未归档")


    def sync(self):
        self.button("手动同步").click()
        expect(self.button("手动同步")).to_be_enabled()

    def test_evidence(self):
        import json
        self.draft("交付", "项目：控制台", text="曾使用 alpha 完成工作。")
        self.enter()
        self.choose(self.root)
        rows = self.page.locator(".prd-row")
        expect(rows).to_have_count(1)
        self.write("old/alpha/SKILL.md", "交稿")
        self.write("new/alpha/SKILL.md", "交稿并登记")
        self.write("docs/requirements/交付.changes.json", json.dumps([
            dict(version="v0.1", skill="alpha", before="../../old/alpha/SKILL.md",
                 after="../../new/alpha/SKILL.md")]))
        self.sync()
        expect(rows).to_have_count(2)
        expect(self.page.get_by_text("实施时修改", exact=True)).to_be_visible()
        rows.first.click()
        self.button("更正归属").click()
        self.page.get_by_label("关联 Skill").fill("beta")
        self.button("保存归属").click()
        self.button("关闭阅读栏").click()
        self.enter()
        expect(self.page.get_by_text("Skill · beta")).to_be_visible()
        rows.first.click()
        expect(self.page.get_by_text("手动归属与自动建议不同", exact=False)).to_be_visible()
        self.button("撤销更正").click()
        self.button("关闭阅读栏").click()
        expect(self.page.get_by_text("Skill · alpha")).to_be_visible()
        expect(self.page.locator("#prdCount")).to_have_text("1 份")


    def test_editions(self):
        import zipfile
        root = self.root / "docs"
        file = self.draft("导出", "文档标识：export\n状态：已确认", "v0.4")
        log = self.write("docs/interviews/review.md", "# 访谈记录\n目标文档 [导出 v0.4](../requirements/导出.md)\n"
                         "### Q001\n- 用户确认访谈汇总 v0.4\n")
        for i in range(1, 5):
            with zipfile.ZipFile(root / "interviews" / f"v0.{i}.zip", "w") as archive:
                archive.writestr("docs/requirements/导出.md", f"# 旧名\n版本：v0.{i}\n\n历史第{i}版")
            with log.open("a", encoding="utf-8") as f:
                f.write(f"[v0.{i} 人工稿快照](v0.{i}.zip)\n")
        self.enter()
        self.choose(self.root)
        rows = self.page.locator(".prd-row")
        expect(rows).to_have_count(1)
        expect(rows).to_contain_text("确认记录待核实")
        with log.open("a", encoding="utf-8") as f:
            f.write("文档版本确认依据：用户明确确认 v0.4 人工稿。\n")
        self.sync()
        expect(rows).to_contain_text("已确认")
        rows.click()
        versions = self.page.get_by_label("历史版本")
        expect(versions.locator("option")).to_have_count(4)
        versions.select_option(index=3)
        expect(self.page.locator("#prdPaper")).to_contain_text("历史第1版")
        self.button("关闭阅读栏").click()
        self.draft("业务变更", "文档标识：export", "v0.5")
        self.sync()
        expect(rows).to_contain_text("v0.5")
        expect(rows).to_contain_text("待确认")
        rows.click()
        versions.select_option(index=1)
        expect(self.page.locator("#prdPaper")).to_contain_text("已确认")
        self.button("关闭阅读栏").click()
        self.write("另一个/docs/requirements/同名.md", file.read_text(encoding="utf-8"))
        self.choose(self.root / "另一个")
        expect(rows).to_have_count(2)


    def test_preview(self):
        import json
        self.draft("选稿", text="历史目标\n[研究资料](../research/design.md)\n"
                   "[实施规格](https://github.com/sample/mobile/issues/18)\n" + "正文段落\n\n"*80)
        self.write("docs/requirements/agent/选稿.json", json.dumps({
            "human_prd":{"path":"../选稿.md","content_version":"v0.1","document_id":"choice"}}))
        self.write("docs/interviews/选稿.md", "# 访谈记录\n目标文档 [选稿 v0.1](../requirements/选稿.md)\n### Q001")
        self.write("docs/research/design.md", "# 研究\n验证可用")
        self.enter()
        self.choose(self.root)
        self.button("规格清单").click()
        for repo in ("platform", "mobile"):
            self.button("补录 Spec").first.click()
            self.page.get_by_label("GitHub Issue 链接").fill(f"https://github.com/sample/{repo}/issues/18")
            self.button("预览").click()
            self.button("确认补录").click()
            expect(self.page.get_by_role("dialog")).not_to_be_visible()
        self.page.locator("#repo").select_option("sample/platform")
        self.button("PRD").click()
        self.page.locator(".prd-row").click()
        drawer = self.page.locator("#reader")
        expect(drawer).to_be_visible()
        drawer.evaluate("el=>el.scrollTop=180")
        for name, value in [("执行附册","document_id"),("访谈记录","Q001"),("研究资料","验证可用"),
                            ("关联 Spec","移动端权限申请")]:
            self.button(name).click()
            expect(self.page.locator("#modal")).to_contain_text(value)
            self.button("关闭预览").click()
            self.assertEqual(180, drawer.evaluate("el=>el.scrollTop"))
        self.button("关联 Spec").click()
        self.button("前往规格清单").click()
        expect(self.page.locator("#repo")).to_have_value("sample/mobile")
        expect(self.page.locator("#list")).to_contain_text("移动端权限申请")
        expect(self.page.locator("#list .tickets")).to_be_visible()


    def test_unavailable(self):
        file = self.draft("业务计划", "项目：办公", text="仅原件可读")
        self.enter()
        self.choose(self.root)
        row = self.page.locator(".prd-row")
        expect(row).to_contain_text("业务计划")
        file.unlink()
        self.sync()
        expect(row).to_contain_text("原稿暂不可用")
        expect(row).to_contain_text("上次核实")
        stamp = row.inner_text()
        self.sync()
        self.assertEqual(stamp, row.inner_text())
        self.draft("业务计划", "项目：办公", text="仅原件可读")
        self.sync()
        row.click()
        expect(self.page.locator("#prdPaper")).to_contain_text("仅原件可读")
        self.draft("业务计划", "访问：受限\n公开标识：A-9\n访问说明：联系维护者", text="仅原件可读")
        self.button("同步 PRD").click()
        expect(self.page.get_by_role("dialog")).not_to_be_visible()
        expect(row).to_contain_text("A-9")
        expect(row).to_contain_text("联系维护者")
        expect(self.page.locator("body")).not_to_contain_text("业务计划")
        expect(self.page.locator("body")).not_to_contain_text("仅原件可读")
        self.draft("业务计划", "状态：已撤回", text="仅原件可读")
        self.sync()
        expect(row).to_contain_text("已撤回")
        expect(row).to_be_disabled()


    def cli(self, *args, data=None, db=None, code=0):
        import json
        import subprocess
        import sys
        task = subprocess.run([sys.executable, "-B", "tracker.py", "--db", str(db or self.db),
                               "prd", *args], input=json.dumps(data), capture_output=True,
                              encoding="utf-8", timeout=25)
        self.assertEqual(task.returncode, code, task.stdout + task.stderr)
        return json.loads(task.stdout)

    def test_offline(self):
        db = self.root / "offline.db"
        self.cli("scope", data={"paths":[str(self.root)],"selected":[]}, db=db)
        path = self.write("other/review.md", "# 即时登记\n\n第一版已完成。")
        data = dict(path=str(path), version="v1.0", document_id="instant",
                    sent="2026-12-12", event="review", project="记录")
        for _ in range(2):
            self.assertEqual(self.cli("register", data=data, db=db)["status"], "registered")
        item, = self.cli("list", db=db)["items"]
        self.assertEqual((item["title"], item["review"], item["history"]), ("即时登记", "待确认", []))

    def test_switch(self):
        calls = []
        self.page.on("request", lambda r: calls.append(r.url))
        self.draft("第一版", "文档标识：first", text="第一版原文\n\n"*80)
        self.enter()
        self.choose(self.root)
        self.button("规格清单").click()
        expect(self.button("手动同步")).to_be_enabled()
        before = calls.count(self.url+"/api/sync")
        path = self.draft("即时登记")
        data = dict(path=str(path), version="v0.1", sent="2026-12-02", event="review")
        self.cli("register", data=data)
        self.draft("待查漏")
        self.button("PRD").click()
        expect(self.page.locator("#prdCount")).to_have_text("2 份")
        self.page.locator(".prd-row").filter(has_text="第一版").click()
        drawer = self.page.locator("#reader")
        expect(drawer).to_be_visible()
        drawer.evaluate("e=>e.scrollTop=360")
        self.assertEqual(drawer.evaluate("e=>e.scrollTop"), 360)
        self.remote.offline = True
        self.draft("后续版", "文档标识：first", "v0.2", "新内容")
        self.button("同步 PRD").click()
        expect(self.page.locator("#prdCount")).to_have_text("3 份")
        expect(drawer).to_contain_text("第一版原文")
        self.assertEqual(drawer.evaluate("e=>e.scrollTop"), 360)
        self.button("关闭阅读栏").click()
        self.page.locator(".prd-row").filter(has_text="后续版").click()
        expect(drawer).to_contain_text("新内容")
        self.button("关闭阅读栏").click()
        self.assertEqual(before,calls.count(self.url+"/api/sync"))
        self.draft("尚未登记")
        self.button("规格清单").click()
        self.sync()
        self.button("PRD").click()
        expect(self.page.locator("#prdCount")).to_have_text("3 份")


    def test_markdown_and_missing_appendix(self):
        self.draft("示例报表", text="## 对照表\n\n| 条件 | 结果 |\n| --- | --- |\n| **上月** | 可见 |\n")
        file = self.write("docs/requirements/agent/示例报表.json",
                          '{"human_prd":{"path":"../示例报表.md","content_version":"v0.1"}}')
        self.enter()
        self.choose(self.root)
        self.page.locator(".prd-row").click()
        expect(self.page.get_by_role("cell", name="上月")).to_be_visible()
        file.unlink()
        self.button("执行附册").click()
        expect(self.button("执行附册暂不可用")).to_be_disabled()
        expect(self.page.get_by_role("cell",name="可见")).to_be_visible()


    def test_archive_and_undelivered(self):
        import zipfile
        self.draft("正式", "项目：客户管理", version="v0.2")
        self.draft("未送审", "状态：内部草稿")
        self.write("docs/interviews/history.md","# 访谈记录\n目标文档 [正式 v0.2](../requirements/正式.md)\n"
                   "### Q001\n[v0.1 人工稿快照](previous.zip)")
        with zipfile.ZipFile(self.root/"docs/interviews/previous.zip","w") as z:
            z.writestr("docs/requirements/正式.md","# 旧版\n版本：v0.1\n\n原文")
            z.writestr("docs/requirements/agent/正式.json",'{"version":"v0.1","title":"旧版附册"}')
        self.enter()
        self.choose(self.root)
        expect(self.page.locator("#prdCount")).to_have_text("1 份")
        self.page.locator(".prd-row").click()
        self.page.get_by_label("历史版本").select_option(index=1)
        self.button("执行附册").click()
        expect(self.page.locator("#modal")).to_contain_text("旧版附册")
