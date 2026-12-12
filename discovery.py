"""Conservative identification of open parent specifications."""
import re


def classify(row: dict) -> str | None:
    if ("pull_request" in row or row.get("state") != "open" or row.get("kind", "issue") != "issue"
            or any(row.get(field) for field in ("parent_issue_url", "parent_id", "parent"))):
        return None
    title = row.get("title") or ""
    body = re.sub(r"<!--.*?-->|[\x60]{3}.*?[\x60]{3}|~~~.*?~~~", "", row.get("body") or "", flags=re.S)
    headings = re.findall(r"(?m)^#{1,4}[ \t]+(.+)", body.lower())
    if (any(re.match(r"parent\b|父级|父规格|父工单|上级规格|what to build\b", h) for h in headings)
            or re.search(r"^\[\d+-\d+\]|(?:^|\s)T\d{2}\b", title)):
        return None
    labels = {str(x.get("name") if isinstance(x, dict) else x).casefold() for x in row.get("labels") or []}
    explicit = re.search(r"^\[(?:[\w-]+-)?(?:spec|规格)\]|规格\s*v?\d+\.\d+|(?:增量|实施|开发)规格(?:\s|$)|^spec\s*[:：]", title, re.I)
    signals = sum(any(re.match(pattern, h) for h in headings) for pattern in (
        r"problem statement\b|问题|背景", r"solution\b|(?:解决)?方案", r"user stories\b|用户故事",
        r"implementation decisions\b|实施决[定策]|实现决策"))
    if explicit or labels & {"spec", "规格", "type: spec", "specification"} or signals >= 3:
        return "spec"
    if signals >= 2 or re.search(r"\bspec(?:ification)?\b|规格|需求文档", title, re.I):
        return "review"
    return None
