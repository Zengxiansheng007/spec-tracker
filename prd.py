"""Transactional catalogue shared by page and offline delivery."""
import json
import re
from datetime import datetime
import sqlite3
from contextlib import closing
from pathlib import Path

from records import Invalid
from prd_groups import ownership, names
from prd_editions import scan, original, preview, availability, public_doc, combine, assemble
from prd_sources import allowed, projects, roots, read


class Library:
    def __init__(self, db):
        self.db = db.with_suffix(".prd.db")

    def request(self, data):
        self.db.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.db, timeout=10)) as con, con:
            con.execute("CREATE TABLE IF NOT EXISTS library(id INTEGER PRIMARY KEY, data TEXT)")
            action = data["action"]
            write = action not in ("list", "read")
            if write:
                con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT data FROM library WHERE id=1").fetchone()
            state = json.loads(row[0]) if row else {"docs": {}}
            result = self.dispatch(state, action, data)
            if write:
                con.execute("INSERT OR REPLACE INTO library VALUES(1,?)", (json.dumps(state),))
            return result

    def dispatch(self, state, action, data):
        choices = roots(state, data if action == "scope" else None)
        scope = {Path(p): active for p, active in choices.items()}
        decisions = state.setdefault("decisions", {})
        docs = state["docs"]
        overrides = state.setdefault("overrides", {})
        receipts = state.setdefault("receipts", {})
        if action == "register":
            return register(data, docs, scope, receipts)
        if action == "assign":
            uid = docs[data["id"]]["id"]
            if data.get("undo"):
                overrides.pop(uid, None)
            else:
                overrides[uid] = (["项目/"+p for p in names(data["project"])] +
                                  ["Skill/"+s for s in names(data["skills"])])
        if action == "read":
            doc = docs[data["id"]]
            file = Path(doc["path"]).resolve()
            if not allowed(file, scope) or not included(doc, decisions):
                raise Invalid("不在当前查找范围。")
            selected = next((v for v in [doc, *doc["history"]]
                             if v["version"] == data["version"]), None)
            if not selected:
                raise Invalid("请重新选择版本。")
            if doc.get("access") or selected.get("access") or not original(doc, scope):
                raise Invalid("原稿暂不可用，请同步 PRD。")
            if "resource" in data:
                return {"body": preview(selected, data, scope)}
            return {"body": original(selected, scope)}
        if action == "decide":
            uid = data["id"]
            if docs[uid]["origin"] != "来源待核对" or data["choice"] not in ("include","ignore",""):
                raise Invalid("请重新核对来源。")
            decisions[uid] = data["choice"]
        if action in ("scope", "sync"):
            scan(docs, scope, receipts)
            availability(docs, scope)
        items, review = [], []
        for uid, doc in docs.items():
            if not allowed(Path(doc["path"]), scope):
                continue
            if doc["origin"] == "来源待核对" and not doc.get("access"):
                review.append(dict(id=uid, title=doc["title"], path=doc["path"],
                                   choice=decisions.get(uid,"")))
            if included(doc, decisions):
                items.append(public_doc(ownership(doc, overrides)))
        available = dict(choices)
        if not state.get("configured"):
            available.update({str(p): False for p in projects()})
        return {"items": items, "roots": available, "candidates": review}


def included(doc, choices):
    return doc["origin"] != "来源待核对" or choices.get(doc["id"]) == "include"


def register(data, docs, scope, receipts):
    if data.get("event") != "review":
        raise Invalid("仅登记实际送审的人工稿。")
    path = Path(data["path"]).resolve()
    if not allowed(path, scope):
        return {"status": "excluded", "message": "请在查找范围中加入该项目。"}
    text = read(path) if path.suffix.lower() == ".md" else ""
    if not text:
        raise Invalid("无法读取这份人工稿。")
    if not re.fullmatch(r"v[0-9]+(?:\.[0-9]+)*", data.get("version","")):
        raise Invalid("请提供人工稿版本。")
    receipt = {k: data[k] for k in ("version","project","skills","document_id","sent") if k in data}
    if not isinstance(receipt.get("skills", []),list) or any(
            not isinstance(s,str) or not re.fullmatch("[a-z0-9-]+",s) for s in receipt.get("skills",[])):
        raise Invalid("请提供有效的 Skill 名称。")
    if any(not isinstance(v,str) for k,v in receipt.items() if k!="skills"):
        raise Invalid("交付信息格式不正确。")
    receipt.setdefault("sent", datetime.now().isoformat(timespec="seconds"))
    datetime.fromisoformat(receipt["sent"])
    previous = receipts.get(str(path))
    if previous and previous["version"] == receipt["version"]:
        receipt["sent"] = previous["sent"]
    item = next(assemble(path, text, None, scope, receipt), None)
    if not item:
        raise Invalid("请提供完整的人工稿。")
    receipts[str(path)] = receipt
    combine(docs, item)
    return {"status":"registered", "version":item["version"], "review":item["review"]}
