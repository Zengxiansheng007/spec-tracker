"""Identify original editions and verify delivery and approval separately."""
import json
import re
import zipfile
from datetime import datetime
from pathlib import Path

from prd_groups import requested, evidence
from prd_sources import allowed, candidates, describe, field, key, links, read


def companion(path, scope):
    file = (path.parent / "agent" / (path.stem + ".json")).resolve()
    if allowed(file, scope):
        try:
            human = json.loads(read(file)).get("human_prd", {})
            if (file.parent / human["path"]).resolve() == path:
                return file, human
        except (ValueError, KeyError, AttributeError, TypeError, OSError):
            pass
    return None, {}


def review(text, version, record):
    for line in record.splitlines():
        if not re.search(re.escape(version)+r"(?![\d.])", line):
            continue
        if re.search(r"未确认|未获确认|不确认|待确认|^[- ]*\[ \]|汇总确认依据", line):
            continue
        if re.search(r"文档版本确认依据.*用户.*确认|用户.*确认整份|^>\s*确认需求文档|确认依据.*交付.*用户.*回复[“「]确认 v|用户原话.*确认 v|用户.*确认.{0,5}v[\d.]+ 人工稿", line):
            return "已确认"
    return "确认记录待核实" if "已确认" in text[:250] else "待确认"


def archived(file, member):
    try:
        with zipfile.ZipFile(file) as archive:
            if archive.getinfo(member).file_size <= 8_000_000:
                return archive.read(member).decode("utf-8-sig")
    except (ValueError, KeyError, RuntimeError, OSError, zipfile.BadZipFile):
        pass
    return ""


def snapshots(path, ref, scope):
    if not ref:
        return
    for label, file in links(ref[0], ref[1], scope):
        if file.suffix.lower() != ".zip" or re.search("验证|样例|示例", label):
            continue
        if not re.search(r"原件|原文件|人工稿|快照|归档|旧版", label):
            continue
        try:
            with zipfile.ZipFile(file) as archive:
                members = [n for n in archive.namelist() if Path(n).name == path.name]
            if len(members) == 1:
                text = archived(file, members[0])
                if text:
                    yield file, members[0], text
        except (OSError, ValueError, zipfile.BadZipFile):
            continue


def original(doc, scope):
    file = Path(doc["path"]).resolve()
    if not allowed(file, scope):
        return ""
    text = archived(file, doc["member"]) if doc.get("member") else read(file)
    return text if key(text) == doc["digest"] else ""


def sort_key(doc):
    return doc["sent"], tuple(map(int, re.findall(r"\d+", doc["version"])))


def combine(docs, item):
    uid = item["id"]
    previous = docs.get(uid)
    editions = {}
    if previous:
        editions.update({v["version"]: v for v in previous.get("history", [])})
        editions[previous["version"]] = {k:v for k,v in previous.items() if k != "history"}
    old = editions.get(item["version"])
    if (not old or not item.get("member") or old.get("member")
            or old.get("access") == "原稿暂不可用"):
        editions[item["version"]] = item
    latest, *history = sorted(editions.values(), key=sort_key, reverse=True)
    docs[uid] = dict(latest, history=history)


def content_key(text):
    plain = re.sub(r"(?m)^(状态[：:])(?:已确认|待确认)\s*$", r"\1", text)
    plain = re.sub(r"(·\s*)(?:已确认|待确认)(?=\*\*)", r"\1", plain)
    return key("\n".join(line.strip() for line in plain.splitlines() if line.strip()))


def assemble(path, text, ref, scope, delivery=None):
    item = describe(path, text, ref)
    if not item and not delivery:
        return
    delivery = delivery or {}
    if not item:
        item = describe(path, "生成工具：grill-with-docs\n"+text, ref)
        if not item:
            return
    if delivery.get("record"):
        record_path = Path(delivery["record"]).resolve()
        if allowed(record_path, scope):
            ref = (record_path, read(record_path), "")
            item["interview"] = str(record_path)
    project = next((p for p in path.parents if scope.get(p)), path.parent)
    appendix, human = companion(path, scope)
    identity = (delivery.get("document_id") or field(text, "文档标识|document_id")
                or human.get("document_id"))
    uid = key(str(project) + "\n" + str(identity) if identity else str(path))
    record = ref[1] if ref else ""
    item["version"] = delivery.get("version", item["version"])
    if delivery:
        item.update(origin="交付记录", project=delivery.get("project") or item["project"])
    item.update(id=uid, path=str(path), digest=key(text),
                review=review(text, item["version"], record),
                changes=evidence(path, item, scope), groups=requested(text, item),
                appendix=str(appendix) if appendix else "")
    date = re.search(r"(\d{4})[ 年-]+(\d{1,2})[ 月-]+(\d{1,2})", text[:400])
    if date:
        item["date"] = "%04d-%02d-%02d" % tuple(map(int,date.groups()))
    item["sent"] = delivery.get("sent") or field(text, "送审日期") or item["date"]
    item["date"] = item["sent"][:10]
    if delivery:
        item["review"] = review(text, item["version"], "")
        if (delivery.get("approval") == content_key(text)
                and review(text, item["version"], record) == "已确认"):
            item.update(review="已确认", date=delivery["confirmed"])
    for skill in delivery.get("skills", []):
        item["groups"]["Skill/"+skill] = "需求涉及"
    item["checked"] = datetime.now().isoformat(timespec="seconds")
    item["access"] = access(text)
    if item["access"] == "受限":
        item.update(title=field(text, "公开标识") or "受限 PRD", summary=field(text, "访问说明") or "请联系原稿维护者")
    item["resources"] = resources(path, text, item, ref, scope)
    yield item
    for file, member, body in snapshots(path, ref, scope):
        version = re.search(r"v\d+(?:\.\d+)+", body[:600])
        if version and version[0] != item["version"]:
            title = re.search(r"(?m)^# (.+)", body)
            refs = resources(file, body, {}, ref, scope)
            historical = (Path(member).parent / "agent" / (Path(member).stem + ".json")).as_posix()
            if archived(file, historical):
                refs["执行附册"] = [historical]
            yield dict(item, title=title[1] if title else item["title"], path=str(file), member=member,
                       version=version[0], digest=key(body), review=review(body, version[0], record),
                       date=datetime.fromtimestamp(file.stat().st_mtime).date().isoformat(),
                       sent="", access=access(body), appendix="", resources=refs)


def scan(docs, scope, receipts):
    seen = set()
    for path, text, ref in candidates(scope):
        seen.add(str(path))
        receipt = receipts.get(str(path))
        for item in assemble(path, text, ref, scope, receipt):
            combine(docs, item)
    for value in receipts.keys() - seen:
        path = Path(value).resolve()
        if allowed(path, scope):
            text = read(path)
            if text:
                for item in assemble(path, text, None, scope, receipts[value]):
                    combine(docs, item)


def resources(path, text, item, ref, scope):
    entries = {}

    def add(label, value):
        if value and value not in entries.setdefault(label, []):
            entries[label].append(value)
    add("执行附册", item.get("appendix"))
    if ref:
        add("访谈记录", str(ref[0]))
    for source, body in [(path, text)] + ([(ref[0], ref[1])] if ref else []):
        for label, target in links(source, body, scope):
            if target.suffix.lower() not in (".md", ".txt", ".json"):
                continue
            if "研究" in label or "research" in target.parts:
                add("研究资料", str(target))
            if "访谈" in label and "interviews" in target.parts:
                add("访谈记录", str(target))
        for line in body.splitlines():
            if re.search(r"关联\s*Spec|实施规格|规格发布|发布并回查|\[Spec\b", line, re.I):
                for url in re.findall(r"https://github\.com/[\w.-]+/[\w.-]+/issues/\d+", line):
                    add("关联 Spec", url)
    return entries


def preview(edition, data, scope):
    files = edition.get("resources", {}).get(data["resource"], [])
    index = int(data["index"])
    if not 0 <= index < len(files):
        return ""
    if edition.get("member") and data["resource"] == "执行附册":
        archive = Path(edition["path"]).resolve()
        return archived(archive, files[index]) if allowed(archive, scope) else ""
    target = Path(files[index]).resolve()
    if target and allowed(target, scope) and target.suffix in (".md", ".json", ".txt"):
        return read(target)
    return ""


def access(text):
    if field(text, "访问|访问权限|可见性") in ("受限", "restricted"):
        return "受限"
    if field(text, "状态|原稿状态") == "已撤回" or re.search(r"(?m)^\*\*[^*\n]*· 已撤回\*\*", text[:250]):
        return "已撤回"
    return ""


def availability(docs, scope):
    for doc in docs.values():
        for edition in [doc, *doc.get("history", [])]:
            if edition.get("access") in ("已撤回","受限"):
                continue
            file = Path(edition["path"])
            if not original(edition, scope):
                edition["access"] = "原稿暂不可用"
                edition["problem"] = ("文件缺失或目录不可读" if not file.is_file()
                                      else "当前无法核对这版原件")
            else:
                edition["access"] = ""
                edition.pop("problem", None)


def public_doc(doc):
    if doc.get("access") in ("受限", "已撤回"):
        return dict(id=doc["id"], title=doc["title"], access=doc["access"], groups={},
                    summary=doc["summary"] if doc["access"]=="受限" else "", history=[])
    return {**doc, "history": [v for v in doc["history"] if v.get("access") not in ("受限","已撤回")]}
