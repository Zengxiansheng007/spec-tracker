"""Local Spec records. Store only normalized fields, never raw GitHub responses."""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

LINK = re.compile(r"https://github\.com/([A-Za-z0-9-]{1,100}/[\w.-]{1,150})/issues/([1-9]\d{0,15})/?", re.ASCII | re.I)


class Invalid(ValueError):
    """A safe, user-facing error."""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def stamp(value: str) -> str:
    try:
        t = datetime.fromisoformat(value)
        if t.tzinfo is not None:
            return t.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
    except (TypeError, ValueError, OverflowError):
        pass
    raise Invalid("缺少有效的发布或更新时间。")


def identify(url: str) -> tuple[str, int]:
    match = LINK.fullmatch(url) if isinstance(url, str) else None
    if not match or match[1].split("/")[1] in (".", ".."):
        raise Invalid("请输入完整的 GitHub Issue 链接。")
    return match[1], int(match[2])


def summary(body: str | None) -> str:
    text = re.sub(r"<!--.*?-->|~~~.*?~~~|[\x60]{3}.*?[\x60]{3}", "", body or "", flags=re.S)
    parts = re.split(r"(?m)^#{1,4}[ \t]+([^\n]+)\n?", text)
    sections = {k.strip().lower(): v for k, v in zip(parts[1::2], parts[2::2])}

    def first(block):
        line = re.sub(r"\[([^\]]*)\]\([^)]+\)", r"\1", block)
        line = re.sub(r"https?://\S+|<[^>]*>|[*_#\x60]", "", line)
        return re.split(r"[。！？\n]|\.\s", line.strip(" \r\n-"))[0].strip()[:88]

    def pick(pattern):
        return next((first(v) for k, v in sections.items() if re.search(pattern, k) and first(v)), "")

    lines = [pick("problem statement|problem|背景|问题"), pick("solution|方案|简介|概述|摘要|目标")]
    return "。".join(dict.fromkeys(filter(None, lines))) or first(text) or "暂无简介"


def normalize(raw: dict, *, child: bool = False) -> dict:
    if not isinstance(raw, dict) or "pull_request" in raw or raw.get("kind", "issue") != "issue":
        raise Invalid("仅支持 GitHub Issue，不能登记 PR。")
    if not child and (raw.get("parent_issue_url") or raw.get("parent") or raw.get("parent_id")):
        raise Invalid("这是子工单，请使用父 Spec 的链接。")
    repo, number = identify(raw.get("html_url") or raw.get("url"))
    uid = str(raw.get("id", ""))
    title, state = raw.get("title"), raw.get("state")
    if not re.fullmatch("[1-9][0-9]{0,24}", uid) or number != raw.get("number", raw.get("issue_number")):
        raise Invalid("待核对，原 Issue 身份不完整或编号不匹配。")
    if state not in ("open", "closed") or not isinstance(title, str) or not title.strip():
        raise Invalid("待核对，缺少有效的标题或状态。")
    item = dict(id=uid, repo=repo, number=number, url=f"https://github.com/{repo}/issues/{number}",
                title=title.strip()[:512], state=state, reason=raw.get("state_reason"))
    if not child:
        item.update(summary=summary(raw.get("body")), created=stamp(raw.get("created_at")),
                    updated=stamp(raw.get("updated_at") or raw.get("created_at")))
    return item


class Ledger:
    def __init__(self, db: Path):
        self.db = Path(db)

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        self.db.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(self.db, timeout=3)
        try:
            con.row_factory = sqlite3.Row
            with con:
                con.execute("CREATE TABLE IF NOT EXISTS specs (id TEXT PRIMARY KEY, url TEXT UNIQUE COLLATE NOCASE,"
                            "data TEXT NOT NULL, note TEXT NOT NULL DEFAULT '')")
                con.execute("CREATE TABLE IF NOT EXISTS reviews (id TEXT PRIMARY KEY, repo TEXT NOT NULL,"
                            "data TEXT, ignored INTEGER NOT NULL DEFAULT 0)")
                con.execute("CREATE TABLE IF NOT EXISTS drafts (id TEXT PRIMARY KEY, value TEXT,"
                            "editor TEXT NOT NULL, seq INTEGER NOT NULL)")
                yield con
        finally:
            con.close()

    def register(self, item: dict, published: str | None) -> None:
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            con.execute("DELETE FROM reviews WHERE id=?", (item["id"],))
            row = con.execute("SELECT id,data FROM specs WHERE id=? OR url=?",
                              (item["id"], item["url"])).fetchone()
            payload = dict(item, history=[], tickets=None, seen=now(), tickets_at=None, error=None)
            if row:
                if row["id"] != item["id"]:
                    raise Invalid("链接与已登记的身份不符，请核对原件。")
                payload = json.loads(row["data"])
                if not published or published in payload["history"]:
                    return
                if stamp(item["updated"]) >= stamp(payload["updated"]):
                    payload.update(item, seen=now())
            if published:
                payload["history"] = sorted([*payload["history"], published])
            con.execute("INSERT INTO specs(id,url,data) VALUES(?,?,?) ON CONFLICT(id) DO UPDATE "
                        "SET data=excluded.data,url=excluded.url",
                        (item["id"], item["url"], json.dumps(payload)))

    def items(self) -> list[dict]:
        with self.connect() as con:
            return [dict(json.loads(row["data"]), note=row["note"], draft=row["value"])
                    for row in con.execute("SELECT data,note,value FROM specs s LEFT JOIN drafts d "
                                           "ON s.id=d.id ORDER BY s.rowid DESC")]

    def draft(self, edit):
        uid, value, editor, seq = edit["id"], edit["note"], edit["editor"], edit["seq"]
        if (not isinstance(uid, str) or (value is not None and not isinstance(value, str))
                or not isinstance(editor, str) or not isinstance(seq, int) or not 0 <= seq < 2**53):
            raise Invalid("草稿内容无效。")
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT note FROM specs WHERE id=?", (uid,)).fetchone()
            if not row or row[0] != edit["base"]:
                raise Invalid("备注已在另一页修改，请先复制输入内容再刷新。")
            con.execute("INSERT INTO drafts VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET "
                        "value=excluded.value,editor=excluded.editor,seq=excluded.seq "
                        "WHERE drafts.editor<>excluded.editor OR drafts.seq<excluded.seq",
                        (uid, value, editor, seq))

    def note(self, uid: str, value: str, base=None) -> None:
        if not isinstance(uid, str) or not isinstance(value, str):
            raise Invalid("备注内容无效。")
        with self.connect() as con:
            if not con.execute("UPDATE specs SET note=? WHERE id=? AND (? IS NULL OR note=?)",
                               (value, uid, base, base)).rowcount:
                raise Invalid("记录已变化，请先复制输入内容再刷新。")
            con.execute("DELETE FROM drafts WHERE id=?", (uid,))

    def refresh(self, old: dict, parent: dict | None, tickets: list | None, error: str | None) -> None:
        # Network calls never hold a database transaction. Do not overwrite a newer publication or note.
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT data FROM specs WHERE id=?", (old["id"],)).fetchone()
            data = json.loads(row["data"])
            if data["history"] != old["history"] or data["updated"] != old["updated"]:
                return
            if parent:
                data.update(parent, seen=now())
            if tickets is not None:
                data.update(tickets=tickets, tickets_at=now())
            data["error"] = error
            con.execute("UPDATE specs SET data=? WHERE id=?", (json.dumps(data), old["id"]))

    @property
    def pending(self):
        return self.db.with_name(self.db.name + ".pending")

    def deliver(self, item, when):
        try:
            self.register(item, when)
            return "registered"
        except (OSError, sqlite3.Error):
            # The fallback file contains exactly the same whitelisted fields as the list.
            try:
                import hashlib
                from uuid import uuid4
                self.pending.mkdir(parents=True, exist_ok=True)
                key = hashlib.sha256(f"{item['id']}/{when}".encode()).hexdigest()
                tmp = self.pending / (uuid4().hex + ".tmp")
                tmp.write_text(json.dumps([item, when]), encoding="utf-8")
                tmp.replace(self.pending / (key + ".json"))
                return "pending"
            except OSError:
                return "manual"

    def recover(self) -> int:
        failures = 0
        for path in self.pending.glob("*.json"):
            try:
                entry, when = json.loads(path.read_text(encoding="utf-8"))
                # Re-validate stored events before presenting links or using them for network reads.
                raw = dict(entry, created_at=entry["created"], updated_at=entry["updated"])
                verified = normalize(raw)
                verified["summary"] = str(entry["summary"])[:180]
                self.register(verified, stamp(when))
                path.unlink(missing_ok=True)
            except (OSError, TypeError, ValueError, KeyError, sqlite3.Error):
                failures += 1
        return failures


    def reviews(self):
        with self.connect() as con:
            return [json.loads(row[0]) for row in con.execute("SELECT data FROM reviews WHERE ignored=0")]

    def ignored(self):
        with self.connect() as con:
            return {row[0] for row in con.execute("SELECT id FROM reviews WHERE ignored=1")}

    def replace_reviews(self, repo, candidates):
        with self.connect() as con:
            con.execute("DELETE FROM reviews WHERE repo=? COLLATE NOCASE AND ignored=0", (repo,))
            for item in candidates:
                con.execute("INSERT OR IGNORE INTO reviews(id,repo,data) SELECT ?,?,? "
                            "WHERE NOT EXISTS(SELECT 1 FROM specs WHERE id=?)",
                            (item["id"], repo, json.dumps(item), item["id"]))

    def decide(self, uid, action):
        with self.connect() as con:
            con.execute("BEGIN IMMEDIATE")
            row = con.execute("SELECT data FROM reviews WHERE id=? AND ignored=0", (uid,)).fetchone()
            if not row or action not in ("include", "ignore"):
                raise Invalid("待确认记录已变化，请刷新。")
            if action == "ignore":
                con.execute("UPDATE reviews SET ignored=1,data=NULL WHERE id=?", (uid,))
                return
            item = json.loads(row[0])
            payload = dict(item, history=[], tickets=None, seen=now(), tickets_at=None, error=None)
            con.execute("INSERT INTO specs(id,url,data) VALUES(?,?,?)", (uid, item["url"], json.dumps(payload)))
            con.execute("DELETE FROM reviews WHERE id=?", (uid,))
