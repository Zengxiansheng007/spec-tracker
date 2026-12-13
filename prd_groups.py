"""Business ownership comes from requested or evidenced changes, not tool mentions."""
import json
import re
from pathlib import Path

from prd_sources import allowed, field, read


def names(value):
    return [n.strip(" `") for n in re.split("[,，、;；]", value) if n.strip(" `")]


def requested(text, item):
    projects = names(item["project"])
    if not projects and item["title"].startswith("本地 "):
        projects = [item["title"].removeprefix("本地 ")]
    groups = {"项目/"+p: "普通项目" for p in projects}
    skills = names(field(text, r"(?:关联|需修改|改动|目标|涉及)\s*Skill[s]?"))
    for match in re.finditer(r"(?:需要|要求|应|将|必须)?(?:修改|改造|新增|更新|新建|改进)\s*(?:Skill\s*)?`([a-z][a-z0-9-]+)`\s*(?:Skill|技能)|"
                             r"`([a-z][a-z0-9-]+)`\s*(?:在.{1,30}时，先|应当|必须|需要新增)|"
                             r"(?:新建|修改|改进)\s*Skill\s+`?([a-z][a-z0-9-]+)", text):
        if not text[max(0, match.start()-2):match.start()].endswith(("不", "无需", "禁止")):
            skills.append(next(s for s in match.groups() if s))
    groups.update({"Skill/"+s: "需求涉及" for s in skills})
    return groups


def evidence(path, item, scope):
    """A sibling change manifest binds pre/post files or an exported commit/PR diff to this edition."""
    record = path.with_suffix(".changes.json").resolve()
    if not allowed(record, scope):
        return {}
    try:
        changes = json.loads(read(record) or "[]")
    except ValueError:
        return {}
    results = {}
    for change in changes if isinstance(changes, list) else []:
        if not isinstance(change, dict) or change.get("version") != item["version"]:
            continue
        skill = str(change.get("skill", ""))
        if not re.fullmatch("[a-z0-9][a-z0-9-]*", skill):
            continue

        def resolve(name):
            ref = change.get(name)
            if not isinstance(ref, str) or ref.startswith(("//", "\\\\")):
                return None
            target = (record.parent / ref).resolve()
            return target if allowed(target, scope) else None

        before, after, patch = map(resolve, ("before", "after", "diff"))
        source = ""
        if before and after and before.name == after.name and skill in before.parts and skill in after.parts:
            old, new = read(before), read(after)
            if old and new and old != new:
                source = f"{before.name} · 本机前后对比"
        if patch and patch.suffix in (".diff", ".patch"):
            for chunk in re.split(r"(?m)^diff --git ", read(patch)):
                files = re.findall(r"(?m)^(?:--- a/|\+\+\+ b/)([^\n]+)", chunk)
                if any(skill in Path(f).parts for f in files) and re.search(r"(?m)^[+-](?!\+\+ |-- ).+",chunk):
                    source = patch.name + " · 文件差异"
        if source:
            results["Skill/"+skill] = source
    return results


def ownership(item, overrides):
    suggested = dict(item["groups"])
    for group in item.get("changes", {}):
        suggested[group] = ("需求涉及 · " if group in suggested else "") + "实施时修改"
    manual = overrides.get(item["id"])
    visible = suggested if manual is None else {k:suggested.get(k, "手动归属") for k in manual}
    return dict(item, groups=visible, suggested=suggested, manual=manual is not None)
