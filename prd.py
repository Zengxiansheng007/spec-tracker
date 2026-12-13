"""Transactional catalogue shared by page and offline delivery."""
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from records import Invalid
from prd_groups import requested, evidence, ownership, names
from prd_sources import allowed, candidates, describe, key, projects, read, roots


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
            return {"body": read(file)}
        if action == "decide":
            uid = data["id"]
            if docs[uid]["origin"] != "来源待核对" or data["choice"] not in ("include","ignore",""):
                raise Invalid("请重新核对来源。")
            decisions[uid] = data["choice"]
        if action in ("scope", "sync"):
            for path, text, ref in candidates(scope):
                item = describe(path, text, ref)
                if item:
                    uid = key(str(path))
                    docs[uid] = dict(item, path=str(path), id=uid, groups=requested(text, item),
                                     changes=evidence(path, item, scope))
        items, review = [], []
        for uid, doc in docs.items():
            if not allowed(Path(doc["path"]), scope):
                continue
            if doc["origin"] == "来源待核对":
                review.append(dict(id=uid, title=doc["title"], path=doc["path"],
                                   choice=decisions.get(uid,"")))
            if included(doc, decisions):
                items.append(ownership(doc, overrides))
        available = dict(choices)
        if not state.get("configured"):
            available.update({str(p): False for p in projects()})
        return {"items": items, "roots": available, "candidates": review}


def included(doc, choices):
    return doc["origin"] != "来源待核对" or choices.get(doc["id"]) == "include"
