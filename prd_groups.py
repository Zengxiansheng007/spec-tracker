"""Business ownership comes from requested or evidenced changes, not tool mentions."""
import re

from prd_sources import field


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
