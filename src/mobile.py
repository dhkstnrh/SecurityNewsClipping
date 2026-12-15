"""Shared mobile briefing contract. Labels describe evidence, not CVSS."""
import re
from collections import Counter

from src.editorial import LINK, assessment, direct_link

REGIONS = {"국내": "🇰🇷 국내", "해외": "🌐 해외"}
TYPES = {"사고": "🚨 사고", "취약점": "🐛 취약점", "연구": "🔬 연구", "AI": "🤖 AI",
         "정책": "🏛️ 정책", "동향": "📈 동향", "OT": "🏭 OT", "공급망": "📦 공급망"}
STATUS = {"new": "🆕 신규", "update": "🔄 업데이트", "resolved": "✅ 조치 완료"}
LEVELS = (("🔵 Info", 0x2563EB), ("🟡 Medium", 0xFACC15),
          ("🟠 High", 0xF97316), ("🔴 Critical 즉시대응", 0xDC2626))


def priority(item):
    evidence = assessment(item)
    points = evidence.get("points", 0)
    if not evidence.get("changes") or "importance" not in evidence:
        raise ValueError("mobile events require evidence and changes")
    if item.get("immediate_action"):
        action = item["immediate_action"]
        if (not isinstance(action, str) or not direct_link(action) or not LINK.sub("", action).strip()
                or len(action) > 400
                or not any(item["importance"][key]["level"] == "high"
                           for key in ("exploitation", "damage"))):
            raise ValueError("critical requires confirmed harm or exploitation and a sourced action")
        return 3
    return 2 if points >= 8 else 1 if points >= 3 else 0


def badge(item):
    if item.get("region") not in REGIONS or item.get("category") not in TYPES:
        raise ValueError("invalid mobile region or category")
    status = item.get("status")
    if status not in STATUS:
        raise ValueError("missing publication status")
    if status == "resolved" and not any(
        c["field"] == "remediation" and c["after"] == "조치 완료" and c["before"]
        for c in item.get("changes", [])
    ):
        raise ValueError("completion requires sourced remediation transition")
    return LEVELS[priority(item)][0] + " · " + STATUS[status]


def events(card):
    return [item for item in card["events"] if item.get("mode") != "digest"]


def render(card):
    items = {item["event"].lower(): item for item in events(card)}
    fields = []
    grades = []
    for index, field in enumerate(card["fields"], 1):
        item = items.get(field["event"].lower())
        if not item:
            raise ValueError("missing mobile event")
        lines = field["value"].splitlines()
        if (len(lines) not in (3, 4) or any(not re.fullmatch(r"• .+[.!?。]", line) or
                re.search(r"[.!?。]\s+\S", line) for line in lines[:-1])
                or not lines[-1].startswith("• ") or not LINK.fullmatch(lines[-1][2:])
                or not direct_link(lines[-1]) or len(LINK.findall(field["value"])) != 1):
            raise ValueError("use two or three sentences and one direct link")
        name = field["name"]
        if not isinstance(name, str) or not name.strip() or "\n" in name:
            raise ValueError("invalid mobile headline")
        label = badge(item)
        title = f"{index}. {REGIONS[item['region']]} · {TYPES[item['category']]} | {name}"
        fields.append({**field, "name": title + "\n" + label})
        grades.append(priority(item))
    if items and not fields:
        raise ValueError("mobile highlights required")
    counts = Counter(item["region"] for item in items.values())
    summary = f"국내 {counts['국내']}건 · 해외 {counts['해외']}건"
    if ("KST" not in card["title"] or summary not in card["description"]
            or not re.search(r"\d{2}:\d{2}.*[~–].*\d{2}:\d{2}", card["description"])
            or f"📌 핵심 {len(fields)}건" not in card["description"]):
        raise ValueError("mobile header requires KST, counts and highlights")
    return {**card, "fields": fields}, LEVELS[max(grades, default=0)][1]


def validate_mobile_report(card, text):
    items = events(card)
    counts = Counter(item["region"] for item in items)
    groups = Counter((item["region"], item["category"]) for item in items)
    text = text.replace("\r\n", "\n")
    header, marker, rest = text.partition("\n## 📌 핵심\n")
    body, footer, details = rest.rpartition("\n## 수집 상태\n")
    if (not header.startswith("# ") or "KST" not in header or not marker or not footer
            or not re.search(r"\d{2}:\d{2}.*[~–].*\d{2}:\d{2}", header)
            or f"국내 {counts['국내']}건 · 해외 {counts['해외']}건" not in header
            or not body.strip() or "피드" in header or "\n## " in details
            or not all(term in details for term in ("성공", "실패", "신선도", "범위"))):
        raise ValueError("invalid briefing header or feed footer")
    sections = re.split(r"(?m)^#### \d+\. ", body)
    if len(sections) != len(items) + 1:
        raise ValueError("mobile issue count mismatch")
    region = category = None
    for item, before, section in zip(items, sections, sections[1:]):
        for line in before.splitlines():
            if line.startswith("## "):
                region, category = line, None
            elif line.startswith("### "):
                category = line
        area, kind = item["region"], item["category"]
        if (region != f"## {REGIONS[area]} ({counts[area]}건)"
                or category != f"### {TYPES[kind]} ({groups[area, kind]}건)"):
            raise ValueError("incorrect region, type or count")
        issue = re.split(r"(?m)^#{2,3} ", section)[0]
        lines = issue.splitlines()
        if (len(lines) < 3 or not re.match(r"> \d{4}-\d{2}-\d{2} .+", lines[1])
                or not lines[1].endswith(" · " + badge(item)) or "🔍 개요" not in issue or "🔗 원문" not in issue
                or not direct_link(issue.split("🔗 원문", 1)[1])):
            raise ValueError("missing publication context, overview or evidence")
        required = {"사고": ("📊 피해", "🛠️ 대응", "⚠️ 2차 피해"),
                    "취약점": ("영향 버전", "실제 악용", "패치"),
                    "연구": ("방법", "분모", "한계", "실무 영향"),
                    "정책": ("대상", "시점", "실무 영향")}
        if any(label not in issue for label in required.get(kind, ())):
            raise ValueError("missing category evidence")
