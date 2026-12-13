"""Exercise the delivery-side command without a running dashboard."""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


class Delivery(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.db = self.home / "test.db"
        self.work = self.home / "selected"
        self.work.mkdir()
        self.file = self.work / "draft.md"
        self.file.write_text("# 报表\n\n状态：已确认\n\n金额含税。",encoding="utf-8")
        self.record = self.work / "interview.md"
        self.record.write_text("# 访谈记录\n用户确认了访谈汇总 v0.1", encoding="utf-8")
        self.call("tracker.py","prd","scope",payload={"selected":[], "paths":[str(self.work)]})

    def call(self, script, *args, payload=None):
        r = subprocess.run([sys.executable,"-B",script,"--db",str(self.db),*args],
                           input=json.dumps(payload),capture_output=True,encoding="utf-8",
                           env={**os.environ,"CODEX_HOME":str(self.home),"PYTHONUTF8":"1"},timeout=20)
        self.assertEqual(r.returncode,0,r.stderr+r.stdout)
        return json.loads(r.stdout)

    def submit(self, event, version="v0.1", flow="independent"):
        return self.call("prd_handoff.py","--flow",flow,"--event",event,"--path",str(self.file),
                         "--version",version,"--document-id","billing","--project","账单",
                         "--record",str(self.record))

    def items(self, operation="list"):
        return self.call("tracker.py","prd",operation)["items"]

    def test_actual_delivery(self):
        self.submit("summary")
        self.submit("draft", flow="managed")
        self.assertEqual(self.items(),[])
        for flow in ("independent","managed"):
            self.assertEqual(self.submit("review",flow=flow)["status"],"registered")
            item, = self.items()
            self.assertEqual(item["review"],"确认记录待核实")
        self.submit("approve")
        self.assertEqual(self.items()[0]["review"],"确认记录待核实")
        self.record.write_text("文档版本确认依据：用户明确确认 v0.1 人工稿。", encoding="utf-8")
        self.submit("approve", flow="managed")
        self.assertEqual(self.items()[0]["review"],"已确认")
        self.file.write_text("# 报表\n\n状态：已确认\n\n  金额含税。",encoding="utf-8")
        self.submit("correction")
        self.assertEqual(self.items("sync")[0]["review"],"已确认")
        self.file = self.work / "revision.md"
        self.file.write_text("# 改名\n\n金额不含税。",encoding="utf-8")
        self.submit("review","v0.2")
        item, = self.items("sync")
        self.assertEqual(item["review"], "待确认")
        self.assertEqual([v["review"] for v in item["history"]], ["已确认"])

    def test_repair(self):
        # Simulate temporarily unavailable local storage, leaving the handoff queue writable.
        store = self.db.with_suffix(".prd.db")
        offline = store.rename(self.home / "unavailable")
        store.mkdir()
        try:
            result = self.submit("review")
            self.assertEqual(result["message"],"已交稿，管理台待补录")
            self.record.write_text("文档版本确认依据：用户明确确认 v0.1 人工稿。",encoding="utf-8")
            self.submit("approve")
        finally:
            store.rmdir()
            offline.rename(store)
        self.assertEqual(self.items(), [])
        self.assertEqual(self.items("sync")[0]["review"], "已确认")
        self.assertEqual(len(self.items("sync")), 1)

    def test_excluded(self):
        self.file = self.home / "excluded.md"
        self.file.write_text("# 不收录", encoding="utf-8")
        self.assertEqual(self.submit("review")["status"],"excluded")
        self.assertEqual(self.items("sync"), [])


    def test_stale_approval_and_typo(self):
        self.record.write_text("文档版本确认依据：用户明确确认 v0.1 人工稿。",encoding="utf-8")
        self.submit("review")
        self.submit("approve")
        self.file.write_text("# 报表\n\n状态：已确认\n\n金额包含税费。", encoding="utf-8")
        self.submit("correction")
        self.assertNotEqual(self.items()[0]["review"], "已确认")
        self.submit("approve")
        self.assertNotEqual(self.items()[0]["review"], "已确认")


    def test_storage_recovers_between_review_and_approval(self):
        store = self.db.with_suffix(".prd.db")
        offline = store.rename(self.home / "unavailable")
        store.mkdir()
        try:
            self.assertEqual(self.submit("review")["status"], "pending")
        finally:
            store.rmdir()
            offline.rename(store)
        self.record.write_text("文档版本确认依据：用户明确确认 v0.1 人工稿。", encoding="utf-8")
        self.submit("approve")
        item, = self.items("sync")
        self.assertEqual(item["review"], "已确认")
        self.assertEqual(item["history"], [])
