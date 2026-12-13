"""Desktop launcher and publication receipt entry."""
import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

from records import Ledger, Invalid


def data_dir() -> Path:
    local = Path(os.environ.get("LOCALAPPDATA") or Path.home() / ".local/share")
    # Windows can expose a temporary LocalAppData to an agent. A receipt written there
    # would silently disappear from the desktop. Normal permission checks still apply.
    if local.name.startswith("#!sandbox.") and local.parent.name == "AC":
        local = Path.home() / "AppData" / "Local"
    return local / "SpecTracker"


def main():
    parser = argparse.ArgumentParser()
    folder = data_dir()
    parser.add_argument("--db", type=Path, default=folder / "specs.db")
    commands = parser.add_subparsers(dest="action")
    pub = commands.add_parser("publish")
    source = pub.add_mutually_exclusive_group(required=True)
    source.add_argument("receipt", type=Path, nargs="?")
    source.add_argument("--url")
    pub.add_argument("--published-at", help="Original UTC publication timestamp for a confirmed republish")
    commands.add_parser("list")
    prd = commands.add_parser("prd", help="Local PRD delivery and catalogue")
    prd.add_argument("operation", choices=("scope", "list", "register", "sync"))
    prd.add_argument("receipt", nargs="?", default="-", type=str)
    add = commands.add_parser("import-token", help="Encrypt only the dedicated local Spec Tracker credential")
    add.add_argument("--source", type=Path, required=True, help="Path of the registered note")
    add.add_argument("--owner", required=True, help="Expected GitHub account")
    server = commands.add_parser("serve")
    server.add_argument("--port-file", type=Path, required=True)
    server.add_argument("--instance-id", required=True)
    args = parser.parse_args()
    store = Ledger(args.db.resolve())
    if args.action == "prd":
        from prd import Library
        payload = {}
        if args.operation in ("scope", "register"):
            raw = sys.stdin.buffer.read(1048576) if args.receipt == "-" else Path(args.receipt).read_bytes()
            payload = json.loads(raw.decode("utf-8-sig"))
            if not isinstance(payload, dict):
                raise Invalid("登记信息格式无效。")
        return Library(store.db).request(dict(payload, action=args.operation))
    if args.action in (None, "serve"):
        from webapp import launch
        launch(store.db, getattr(args, "port_file", None), getattr(args, "instance_id", None))
        return None
    if args.action == "import-token":
        from github_api import import_credential
        try:
            with args.source.open("rb") as stream:
                import_credential(stream, store.db, args.owner)
        except OSError:
            raise Invalid("无法读取指定笔记或保存加密凭据，请检查 Windows 用户和文件权限。") from None
        return {"status": "encrypted"}
    if args.action == "list":
        return store.items()
    if args.action == "publish":
        from github_api import GitHub
        from service import publication
        if args.url:
            value = {"url": args.url}
        elif str(args.receipt) == "-":
            value = json.loads(sys.stdin.buffer.read(1048576).decode("utf-8-sig"))
        else:
            value = json.loads(args.receipt.read_text(encoding="utf-8-sig"))
        if args.published_at:
            value["published_at"] = args.published_at
        item, published = publication(GitHub(db=store.db), value)
        status = store.deliver(item, published)
        return {"status": status, "url": item["url"]}


def report(message):
    if sys.stdout:
        print(message)
    else:
        import ctypes
        ctypes.windll.user32.MessageBoxW(0, message, "Spec 管理台", 0x10)


if __name__ == "__main__":
    if sys.stdout:
        sys.stdout.reconfigure(encoding="utf-8")
    try:
        result = main()
        if result is not None:
            print(json.dumps(result, ensure_ascii=False))
            if isinstance(result, dict) and result.get("status") in ("pending", "manual"):
                sys.exit(3)
    except Invalid as exc:
        report(json.dumps({"error": str(exc)}, ensure_ascii=False))
        sys.exit(2)
    except (ValueError, TypeError, AttributeError, OSError, sqlite3.Error):
        report('{"error":"Receipt or local data unavailable"}')
        sys.exit(2)
