"""User-local PRD catalogue. Only metadata is persisted, never manuscript bodies."""
import hashlib
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime
from pathlib import Path

from records import Invalid


def key(text):
    return hashlib.sha256(text.encode()).hexdigest()


def field(text, label):
    match = re.search(rf"(?mi)^(?:- )?(?:{label})[：:][ \t]*(.+)$", text)
    return match[1].strip() if match else ""


def describe(path, text):
    title = re.search(r"(?m)^# (.+)$", text)
    version = re.search(r"\bv\d+(?:\.\d+)+", text[:700])
    summary = next((s.strip() for s in text.split("\n\n")
                    if s.strip() and not s.startswith(("#", "**", "<", "-", "["))
                    and not re.match(r"^\S{1,14}[：:]", s)), "")
    return dict(title=title[1].strip() if title else path.stem,
                summary=(field(text, "简介") or summary.split("\n")[0])[:140],
                project=field(text, "项目"), version=version[0] if version else "未标版次",
                date=field(text, "送审日期") or datetime.fromtimestamp(path.stat().st_mtime).date().isoformat(),
                review="待确认")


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
            state = json.loads(row[0]) if row else {"paths": [], "docs": {}}
            result = self.dispatch(state, action, data)
            if write:
                con.execute("INSERT OR REPLACE INTO library VALUES(1,?)", (json.dumps(state),))
            return result

    def dispatch(self, state, action, data):
        if action == "read":
            doc = state["docs"][data["id"]]
            return {"body": Path(doc["path"]).read_text(encoding="utf-8-sig")}
        if action == "scope":
            for value in data["paths"]:
                path = Path(value).resolve()
                if not path.is_file() or path.suffix.lower() != ".md":
                    raise Invalid("请选择人工稿 Markdown 文件。")
                if str(path) not in state["paths"]:
                    state["paths"].append(str(path))
        if action in ("scope", "sync"):
            for value in state["paths"]:
                path = Path(value)
                text = path.read_text(encoding="utf-8-sig")
                if field(text, "生成工具") == "grill-with-docs":
                    uid = key(value)
                    state["docs"][uid] = dict(describe(path, text), path=value, id=uid)
        return {"items": list(state["docs"].values()), "paths": state["paths"]}
