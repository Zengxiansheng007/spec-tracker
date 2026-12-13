"""Transactional catalogue shared by page and offline delivery."""
import json
import re
import sqlite3
from datetime import datetime
from contextlib import closing
from pathlib import Path
from uuid import uuid4

from records import Invalid
from prd_groups import ownership, names
from prd_editions import scan, original, preview, availability, public_doc, combine, assemble, content_key, review
from prd_sources import allowed, projects, roots, read, key


class Library:
    def __init__(self, db):
        self.db = db.with_suffix(".prd.db")
        self.queue = db.with_suffix(".prd-pending")

    def enqueue(self, event):
        self.queue.mkdir(parents=True, exist_ok=True)
        receipt = self.queue / (datetime.now().strftime("%Y%m%d%H%M%S%f-") + uuid4().hex + ".json")
        temp = receipt.with_suffix(".tmp")
        temp.write_text(json.dumps(event), encoding="utf-8")
        temp.replace(receipt)

    def replay(self, state, scope):
        done = []
        if state.get("configured"):
            for file in sorted(self.queue.glob("*.json")):
                try:
                    event = json.loads(file.read_text(encoding="utf-8"))
                    register(event, state["docs"], scope, state["receipts"])
                    done.append(file)
                except (OSError, Invalid, TypeError, KeyError, ValueError):
                    continue
        return done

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
            done = []
            result = self.dispatch(state, action, data, done)
            if write:
                con.execute("INSERT OR REPLACE INTO library VALUES(1,?)", (json.dumps(state),))
        for path in done:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass  # replay is idempotent
        return result

    def dispatch(self, state, action, data, done):
        choices = roots(state, data if action == "scope" else None)
        scope = {Path(p): active for p, active in choices.items()}
        decisions = state.setdefault("decisions", {})
        docs = state["docs"]
        overrides = state.setdefault("overrides", {})
        receipts = state.setdefault("receipts", {})
        if action == "register":
            if not state.get("configured"):
                return {"status":"unconfigured"}
            # A confirmation may arrive before the next UI sync, after storage recovers.
            done.extend(self.replay(state, scope))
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
            done.extend(self.replay(state, scope))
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
    if data.get("event") not in ("review", "approve", "correction"):
        raise Invalid("仅登记实际送审的人工稿。")
    path = Path(data["path"]).resolve()
    if not allowed(path, scope):
        return {"status": "excluded", "message": "请在查找范围中加入该项目。"}
    text = read(path) if path.suffix.lower() == ".md" else ""
    if not text:
        raise Invalid("无法读取这份人工稿。")
    if not re.fullmatch(r"v[0-9]+(?:\.[0-9]+)*", data.get("version","")):
        raise Invalid("请提供人工稿版本。")
    receipt = {k: data[k] for k in ("version","project","skills","document_id","sent","record") if k in data}
    if not isinstance(receipt.get("skills", []),list) or any(
            not isinstance(s,str) or not re.fullmatch("[a-z0-9-]+",s) for s in receipt.get("skills",[])):
        raise Invalid("请提供有效的 Skill 名称。")
    if any(not isinstance(v,str) for k,v in receipt.items() if k!="skills"):
        raise Invalid("交付信息格式不正确。")
    receipt.setdefault("sent", datetime.now().isoformat(timespec="seconds"))
    datetime.fromisoformat(receipt["sent"])
    previous = receipts.get(str(path))
    if previous and previous["version"] == receipt["version"]:
        receipt.update(sent=previous["sent"])
        receipt = {**previous, **receipt}
    current = content_key(text)
    if data["event"] == "review":
        receipt.setdefault("submitted", current)
    if data["event"] == "correction" and receipt.get("approval") and receipt.get("record"):
        record = Path(receipt["record"]).resolve()
        if allowed(record, scope):
            # Carry confirmed typo edits only with the exact old and new manuscript hashes.
            proof = f"已核实纯文字修正 {receipt['version']} {receipt.get('digest')} {key(text)}"
            if proof in read(record).splitlines():
                receipt.update(approval=current, submitted=current)
    receipt["digest"] = key(text)
    if (data["event"] == "approve" and receipt.get("record")
            and receipt.get("submitted") == current):
        record = Path(receipt["record"]).resolve()
        if allowed(record, scope) and review(text, receipt["version"], read(record)) == "已确认":
            receipt["approval"] = content_key(text)
            receipt["confirmed"] = data.get("sent", receipt["sent"])[:10]
    item = next(assemble(path, text, None, scope, receipt), None)
    if not item:
        raise Invalid("请提供完整的人工稿。")
    receipts[str(path)] = receipt
    combine(docs, item)
    return {"status":"registered", "version":item["version"], "review":item["review"]}
