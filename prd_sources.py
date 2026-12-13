"""Discover human manuscripts from selected workspace roots and interview references."""
import hashlib
import os
import re
import tomllib
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote

from records import Invalid


def key(text):
    return hashlib.sha256(text.encode()).hexdigest()


def field(text, label):
    match = re.search(rf"(?mi)^(?:- )?(?:{label})[：:][ \t]*(.+)$", text)
    return match[1].strip() if match else ""


def projects():
    config = Path(os.getenv("CODEX_HOME") or Path.home() / ".codex") / "config.toml"
    try:
        entries = tomllib.loads(config.read_text(encoding="utf-8-sig")).get("projects", {})
        return list(dict.fromkeys(Path(k).resolve() for k in entries
                                  if Path(k).is_absolute() and not k.startswith("\\\\")))
    except (OSError, ValueError):
        return []


def roots(state, save=None):
    choices = state.setdefault("roots", {})
    candidates = projects()
    if save is not None:
        selected = {Path(p).resolve() for p in save["selected"]}
        for value in save["paths"]:
            path = Path(value.strip('"')).resolve()
            if not path.is_dir() and not (path.is_file() and path.suffix.lower() == ".md"):
                raise Invalid("请填写存在的本机目录或 Markdown 文件路径。")
            selected.add(path)
        for path in {*candidates, *map(Path, choices), *selected}:
            choices[str(path)] = path in selected
        state["configured"] = True
    elif state.get("configured"):
        known = set(map(Path, choices))
        for path in candidates:
            if path not in known:
                choices[str(path)] = True
    return choices


def allowed(path, scope):
    for part in (path, *path.parents):
        if part in scope:
            return scope[part]
    return False


def links(source, text, scope):
    for label, target in re.findall(r"(?<!!)\[([^\]\n]*)\]\(([^)\n]+)\)", text):
        raw = unquote(target.split("#")[0].strip("<>"))
        if not raw or "://" in raw or raw.startswith(("//", "\\\\")):
            continue
        path = (source.parent / raw).resolve()
        if allowed(path, scope):
            yield label, path


def read(path):
    try:
        if path.stat().st_size <= 8_000_000:
            return path.read_text(encoding="utf-8-sig")
    except (OSError, ValueError):
        pass
    return ""


def candidates(scope):
    files, interviews, refs = set(), set(), {}
    for path, active in scope.items():
        if not active:
            continue
        if path.is_file():
            files.add(path)
            continue
        default = path / "docs"
        folders = [default / "requirements", default / "interviews", path]
        for folder in folders:
            if not allowed(folder.resolve(), scope) or not folder.is_dir():
                continue
            try:
                for item in folder.glob("*.md"):
                    item = item.resolve()
                    if allowed(item, scope):
                        (interviews if folder.name == "interviews" else files).add(item)
            except OSError:
                continue
    for path in sorted(interviews):
        record = read(path)
        if "访谈" not in record[:350] or not re.search(r"Q\d+|访谈问题|问题与选项", record):
            continue
        for line in record.splitlines():
            if not re.search("目标文档|人工稿|人工 PRD|需求文档|人工版", line):
                continue
            for label, draft in links(path, line, scope):
                if draft.suffix.lower() != ".md" or draft in interviews:
                    continue
                if not re.search("目标文档|人工稿|人工 PRD|需求文档|人工版", label) and "目标文档" not in line:
                    continue
                refs[draft] = (path, record, line)
                files.add(draft)
    for path in sorted(files):
        if path.suffix.lower() != ".md" or not allowed(path.resolve(), scope):
            continue
        text = read(path)
        if text:
            yield path, text, refs.get(path)


def describe(path, text, ref):
    title = re.search(r"(?m)^# (.+)$", text)
    title = title[1].strip() if title else path.stem
    version = re.search(r"\bv\d+(?:\.\d+)+", text[:700])
    explicit = field(text, "生成工具|来源|generator") == "grill-with-docs"
    if field(text, "状态|交付状态") in ("未送审", "草稿", "内部草稿", "未交付"):
        return None
    if re.search(r"访谈记录|访谈纪要|验证样例|阅读预览|执行附册|研究资料", title):
        return None
    if not explicit and not ref and not re.search("PRD|产品需求|需求文档|送审|待确认|^版本[：:]", text[:500], re.M):
        return None
    reason = "交付记录" if explicit else "来源待核对"
    if ref and version and not explicit:
        version_text = re.escape(version[0]) + r"(?![\d.])"
        if re.search(version_text, ref[2]) or re.search(version_text, ref[1][:450]):
            reason = "由访谈记录匹配"
    summary = next((s.strip() for s in text.split("\n\n")
                    if s.strip() and not s.startswith(("#", "**", "<", "-", "["))
                    and not re.match(r"^\S{1,14}[：:]", s)), "")
    return dict(title=title, summary=(field(text, "简介") or summary.split("\n")[0])[:140],
                project=field(text, "项目"), version=version[0] if version else "未标版次",
                date=field(text, "送审日期") or datetime.fromtimestamp(path.stat().st_mtime).date().isoformat(),
                review="待确认", origin=reason, interview=str(ref[0]) if ref else "")
