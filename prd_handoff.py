"""Delivery-side adapter for independent and managed PRD handoffs."""
import argparse
import json
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

from prd import Library
from records import Invalid
from tracker import data_dir


def deliver(db, event):
    if event["event"] in ("summary", "draft"):
        return {"status": "skipped"}
    ledger = Library(db)
    try:
        result = ledger.request(dict(event, action="register"))
        if result["status"] != "unconfigured":
            return result
    except (Invalid, OSError, ValueError, sqlite3.Error):
        pass
    try:
        ledger.enqueue(event)
        return {"status": "pending", "message": "已交稿，管理台待补录"}
    except OSError:
        return {"status": "manual", "message": "已交稿，管理台待补录。请保留交付依据，恢复后重新登记。"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=data_dir() / "specs.db")
    parser.add_argument("--flow", required=True, choices=("independent", "managed"))
    parser.add_argument("--event", required=True, choices=("review","approve","correction","summary","draft"))
    parser.add_argument("--path", required=True, type=Path)
    parser.add_argument("--version", required=True)
    parser.add_argument("--document-id", required=True)
    parser.add_argument("--project")
    parser.add_argument("--skill", action="append", dest="skills")
    parser.add_argument("--record", type=Path)
    parser.add_argument("--sent", default=datetime.now().isoformat(timespec="microseconds"))
    data = vars(parser.parse_args())
    db = data.pop("db").resolve()
    handoff = {k: str(v.resolve()) if isinstance(v, Path) else v
               for k,v in data.items() if v is not None}
    result = deliver(db, handoff)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
