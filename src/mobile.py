"""Shared mobile briefing contract. Labels describe evidence, not CVSS."""
import re
from collections import Counter

from src.editorial import LINK, assessment, direct_link, original_link


ICONS = re.compile(r"[\U0001F000-\U0001FAFF\u2600-\u27bf]")
LABELS = ("📌 핵심", "🕒 경위", "📊 피해", "🔬 기술 분석", "🐛 취약점",
          "🛡️ 대응", "🔗 참고자료", "📈 IT 동향", "📡 수집 현황")


def canonical(text):
    """Normalize structural labels for checks only. Never rewrite receipt bytes."""
    return (metadata(text).replace("**📌 핵심**", "## 핵심")
            .replace("**📡 수집 현황**", "## 수집 상태")
            .replace("**🔗 참고자료**", "**원문**")
            .replace("### 연구와 정책", "### 연구·정책")
            .replace("### 연구, 정책", "### 연구·정책"))


def metadata(text):
    """Accept old separators in structural metadata without changing story names or bytes."""
    lines = text.splitlines(keepends=True)
    footer = False
    for index, line in enumerate(lines):
        if line.strip() in ("**📡 수집 현황**", "## 수집 상태"):
            footer = True
        if footer or re.match(r"> \d{4}-\d{2}-\d{2}\b", line):
            lines[index] = line.replace(" · ", ", ")
    return "".join(lines)


def readable_card(card):
    if ICONS.search(card["title"] + card["description"]):
        raise ValueError("leave priority icons to the renderer")
    for field in card["fields"]:
        if not re.search(r"\*\*[^*\n]+\*\*", LINK.sub("", field["value"])):
            raise ValueError("emphasize a key fact in each highlight")


def readable(text):
    text = text.replace("\r\n", "\n")
    lines = text.splitlines()
    if lines.count("**📌 핵심**") != 1 or lines.count("**📡 수집 현황**") != 1:
        raise ValueError("missing or repeated mobile labels")
    for line in lines:
        if ICONS.search(line) and line not in {f"**{label}**" for label in LABELS}:
            raise ValueError("icons belong only in short bold labels")
        if re.match(r"^\s*:?[-]{3,}:?\s*\|", line):
            raise ValueError("use outer table bars")
        if line.startswith("|") and (not line.endswith("|") or line.count("|") not in (3, 4)
                                     or len(line) > 64):
            raise ValueError("use a narrow comparison table")
    for number, issue in enumerate(re.split(r"(?m)^#### \d+\. ", text)[1:], 1):
        if number < text.count("\n#### ") and "\n---\n" not in issue:
            raise ValueError("separate stories")
        body = re.split(r"(?m)^## |^---$|^\*\*📡", issue)[0]
        if ("**🔗 참고자료**" not in body or not re.search(r"(?m)^- .+", body)
                or not re.search(r"(?m)^[^\n]+\*\*[^*\n]+\*\*", body.split("**🔗")[0])):
            raise ValueError("use bullets, keyword emphasis and references")



def validate_search_log(text):
    text = canonical(text)
    footer = text.replace("\r\n", "\n").rpartition("\n## 수집 상태\n")[2]
    from src.review import SITES
    for outlet in SITES:
        prefix = f"- {outlet}, "
        entries = [line[len(prefix):] for line in footer.splitlines() if line.startswith(prefix)]
        if len(entries) != 1:
            raise ValueError(f"missing or duplicate search result for {outlet}")
        status, _, detail = entries[0].partition(", ")
        if status not in ("확인", "없음", "제한", "실패", "미확인") or not detail.strip():
            raise ValueError(f"invalid search result for {outlet}")
        if status == "확인":
            if not original_link(detail) or re.search(r"(?:ddaily\.co|zdnet\.co|yna\.co)\.kr", detail, re.I):
                raise ValueError("confirmed coverage requires an independent primary announcement")


REGIONS = {"국내": "🇰🇷 국내", "해외": "🌐 해외"}
TYPES = {"사고": "🚨 사고", "취약점": "🐛 취약점", "연구": "🔬 연구", "AI": "🤖 AI",
         "정책": "🏛️ 정책", "동향": "📈 동향", "OT": "🏭 OT", "공급망": "📦 공급망"}
STATUS = {"new": "🆕 신규", "update": "🔄 업데이트", "resolved": "✅ 조치 완료"}
LEVELS = (("🔵 Info", 0x2563EB), ("🟡 Medium", 0xFACC15),
          ("🟠 High", 0xF97316), ("🔴 Critical 즉시대응", 0xDC2626))


def priority(item, *, historical=False):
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
    identity = item.get("identity") or {}
    score = identity.get("cvss", "")
    floor = bool(re.fullmatch(r"9\.\d|10\.0", str(score)) or
                 re.search("악용 의심|표적 공격 의심|악용 정황", item.get("summary", "") + " " +
                           item.get("review", {}).get("reason", "")))
    return 2 if points >= 8 else 1 if points >= 3 or (floor and not historical) else 0


def badge(item, *, old_punctuation=False, historical=False):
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
    return LEVELS[priority(item, historical=historical)][0] + (" · " if old_punctuation else ", ") + STATUS[status]


def events(card):
    return [item for item in card["events"] if item.get("mode") != "digest"]


def plain(text):
    """Accept historical emoji labels while keeping severity metadata readable."""
    for label in (*REGIONS.values(), *TYPES.values(), *STATUS.values(), *(v[0] for v in LEVELS)):
        text = text.replace(label, label.split(" ", 1)[1])
    for token in ("📌", "🔍", "⏱️", "📊", "🛠️", "⚠️", "🔬", "💡", "🔗"):
        text = text.replace(token + " ", "")
    return text


def render(card, *, legacy=False, previous=False, old_punctuation=False, historical=False):
    historical = historical or legacy or previous or old_punctuation
    separator = " · " if legacy or previous or old_punctuation else ", "
    items = {item["event"].lower(): item for item in events(card)}
    fields = []
    security_count = sum(item.get("topic") != "it" for item in items.values())
    grades = []
    critical = {key for key, item in items.items() if item.get("immediate_action")}
    shown = {field["event"].lower() for field in card["fields"]}
    if len(shown & critical) < min(3, len(critical)):
        raise ValueError("missing critical highlight")
    for index, field in enumerate(card["fields"], 1):
        item = items.get(field["event"].lower())
        if not item:
            raise ValueError("missing mobile event")
        if item.get("topic") == "it" and index <= security_count:
            raise ValueError("show security highlights before supplementary IT")
        lines = field["value"].splitlines()
        if (len(lines) not in (3, 4) or any(not re.fullmatch(r"• .+[.!?。]", line) or
                re.search(r"[.!?。]\s+\S", line) for line in lines[:-1])
                or not lines[-1].startswith("• ") or not LINK.fullmatch(lines[-1][2:])
                or not direct_link(lines[-1]) or len(LINK.findall(field["value"])) != 1):
            raise ValueError("use two or three sentences and one direct link")
        if item.get("topic") == "it" and not original_link(lines[-1]):
            raise ValueError("IT highlight requires original announcement")
        name = field["name"]
        if not isinstance(name, str) or not name.strip() or "\n" in name:
            raise ValueError("invalid mobile headline")
        if not legacy:
            from src.review import visible
            visible(item, name + " " + field["value"], full=False)
        label = badge(item, old_punctuation=separator == " · ", historical=historical)
        title = f"{index}. {REGIONS[item['region']]}{separator}{TYPES[item['category']]} | {name}"
        if not legacy:
            title = f"{index}. {name}"
            label = separator.join((item['region'], item['category'], plain(label)))
        if not legacy and not previous:
            if ICONS.search(name + field["value"]):
                raise ValueError("leave priority icons to the renderer")
            title = LEVELS[priority(item, historical=historical)][0].split()[0] + " " + name
            field = {**field, "value": "\n\n".join(lines)}
        fields.append({**field, "name": title + "\n" + label})
        grades.append(priority(item, historical=historical))
    if items and not fields:
        raise ValueError("mobile highlights required")
    counts = Counter(item["region"] for item in items.values())
    summary = f"국내 {counts['국내']}건{separator}해외 {counts['해외']}건"
    alternate = summary.replace(" · ", ", ") if separator == " · " else summary.replace(", ", " · ")
    if ("KST" not in card["title"] or not any(s in card["description"] for s in (summary, alternate))
            or not re.search(r"\d{2}:\d{2}.*[~–].*\d{2}:\d{2}", card["description"])
            or not re.search(rf"(?:^|\s)핵심 {len(fields)}건", card["description"])):
        raise ValueError("mobile header requires KST, counts and highlights")
    if not legacy:
        card = {**card, "description": card["description"].replace("📌 핵심", "핵심")}
    if not legacy and not previous and not old_punctuation:
        card = {**card, "description": card["description"].replace(alternate, summary).replace("KST · ", "KST, ")}
    return {**card, "fields": fields}, LEVELS[max(grades, default=0)][1]


def validate_mobile_report(card, text):
    items = events(card)
    counts = Counter(item["region"] for item in items)
    security = [item for item in items if item.get("topic") != "it"]
    it = [item for item in items if item.get("topic") == "it"]
    if items != security + it:
        raise ValueError("place security coverage before IT")
    security_counts = Counter(item["region"] for item in security)
    groups = Counter((item.get("topic", "security"), item["region"], item["category"]) for item in items)
    text = plain(canonical(text).replace("\r\n", "\n"))
    header, marker, rest = text.partition("\n## 핵심\n")
    body, footer, details = rest.rpartition("\n## 수집 상태\n")
    if (not header.startswith("# ") or "KST" not in header or not marker or not footer
            or not re.search(r"\d{2}:\d{2}.*[~–].*\d{2}:\d{2}", header)
            or not any(f"국내 {counts['국내']}건{s}해외 {counts['해외']}건" in header for s in (", ", " · "))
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
        topic = item.get("topic", "security")
        group_size = groups[topic, area, kind]
        if topic == "it":
            expected_region = f"## 주요 IT 동향 ({len(it)}건)"
            expected_category = f"### {REGIONS[area]}, {TYPES[kind]} ({group_size}건)"
        else:
            expected_region = f"## {REGIONS[area]} ({security_counts[area]}건)"
            expected_category = f"### {TYPES[kind]} ({group_size}건)"
        if region != plain(expected_region) or category != plain(expected_category):
            raise ValueError("incorrect region, type or count")
        issue = re.split(r"(?m)^#{2,3} ", section)[0]
        from src.review import visible
        visible(item, issue, full=True)
        lines = issue.splitlines()
        issued = item.get("official_at", "")
        if issued:
            from datetime import datetime, timezone, timedelta
            day = (datetime.fromisoformat(issued.replace("Z", "+00:00")).astimezone(
                timezone(timedelta(hours=9))).date().isoformat() if len(issued) > 10 else issued)
            if len(lines) < 2 or not lines[1].startswith("> " + day + " "):
                raise ValueError("scheduled period conflict")
        if (len(lines) < 3 or not re.match(r"> \d{4}-\d{2}-\d{2} .+", lines[1])
                or not lines[1].endswith(", " + plain(badge(item))) or "개요" not in issue or "원문" not in issue
                or not direct_link(issue.split("원문", 1)[1])):
            raise ValueError("missing publication context, overview or evidence")
        if topic == "it" and ("사용자 영향" not in issue or not original_link(issue.split("원문", 1)[1])):
            raise ValueError("IT coverage requires user impact and original announcement")
        required = {"사고": ("피해", "대응", "2차"),
                    "취약점": ("영향 버전", "실제 악용", "패치"),
                    "연구": ("방법", "분모", "한계", "실무 영향"),
                    "정책": ("대상", "시점", "실무 영향")}
        if any(label not in issue for label in required.get(kind, ())):
            raise ValueError("missing category evidence")
