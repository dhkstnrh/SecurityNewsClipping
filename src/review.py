"""Private review evidence. No network access or publisher credentials."""
import json
import re
from datetime import datetime, timedelta
from urllib.parse import urlsplit

SITES = {"S2W": "s2w.inc", "Mandiant": "cloud.google.com/blog/topics/threat-intelligence",
         "NHN Cloud": "nhncloud.com/kr/support/notice", "Apple": "support.apple.com",
         "디지털데일리": "www.ddaily.co.kr", "지디넷코리아": "zdnet.co.kr",
         "연합뉴스": "www.yna.co.kr", "CISA": "www.cisa.gov/cybersecurity-advisories"}
CVE = re.compile(r"\bCVE-\d{4}-\d{4,}\b", re.I)


FALLBACK = {"php": "www.php.net", "nodejs": "nodejs.org/en/blog/vulnerability",
            "cert-eu": "cert.europa.eu/publications/security-advisories",
            "xint": "xint.io/blog", "theori": "theori.io/blog",
            "project-zero": "projectzero.google", "talos": "blog.talosintelligence.com",
            "unit42": "unit42.paloaltonetworks.com", "wiz": "wiz.io/blog",
            "oracle": "oracle.com/security-alerts", "apple-security": "security.apple.com/blog"}


def required(sources):
    sites = SITES.copy()
    if sources.get("google-security", ("failed",))[0] != "ok":
        sites["Google Security"] = "blog.google/security"
    for key, domain in FALLBACK.items():
        if key in sources and sources[key][0] != "ok":
            sites[key] = domain
    return sites


def check(ok):
    if not ok:
        raise ValueError("invalid review evidence")


def phrase(value, limit=200):
    check(isinstance(value, str) and 0 < len(value.strip()) <= limit and "\n" not in value)
    return value.strip()


def review(row, now, start, *, outlet=None):
    check(set(row) == {"at", "query", "result", "url", "grade", "decision", "reason", "prior"})
    result = row["result"]
    check(result in ("확인", "없음", "실패", "제한", "미확인"))
    check(row["decision"] in ("채택", "제외", "보류"))
    check(row["grade"] in ("Critical", "High", "Medium", "Info", "미확인"))
    phrase(row["reason"])
    phrase(row["prior"], 160)
    if result == "미확인":
        check(row["at"] is None and row["query"] is None)
    else:
        at = datetime.fromisoformat(row["at"])
        check(at.tzinfo and start <= at <= now)
        query = phrase(row["query"], 400)
        if outlet:
            check(query.split()[0] == "site:" + outlet)
    if result == "확인":
        url = urlsplit(phrase(row["url"], 500))
        check(url.scheme == "https" and url.hostname and url.username is None
              and url.port in (None, 443) and url.path.strip("/") and "/webhooks/" not in url.path)
    else:
        check(row["url"] is None and row["decision"] != "채택")
    if row["decision"] == "채택":
        check(row["grade"] != "미확인")


DESKS = {
    "P1": ("실제 악용 긴급 피해 긴급 조치", "active exploitation emergency mitigation major disruption"),
    "P2": ("주요 소프트웨어 보안 패치 업데이트", "vendor security releases patches advisories"),
    "P3": ("침해 사고 유출 통지 보안 연구", "incident disclosure breach notification security research"),
    "P4": ("정책 업계 AI 개발 도구 클라우드 출시", "technology policy industry developer cloud AI releases"),
}


def discovery_tasks(start, end):
    """Open web prompts are independent of the fixed feed list."""
    return [{"desk": desk, "area": area, "q": query,
             "lookback": (end - timedelta(days=7)).isoformat(),
             "start": start.isoformat(), "end": end.isoformat()}
            for desk, queries in DESKS.items() for area, query in zip(("국내", "해외"), queries)]


def edition(card, report, start, now):
    """Reconcile an independent shortlist with reader-visible stories, never card fields."""
    from src.editorial import LINK
    from src.mobile import metadata
    plan = card.get("edition_plan")
    if not isinstance(plan, dict) or set(plan) != set(DESKS):
        raise ValueError("missing P1-P4 inventory")
    articles = [i for i in card["events"] if i.get("mode") != "digest"]
    body, marker, footer = metadata(report).replace("\r\n", "\n").partition("\n**📡 수집 현황**\n")
    sections = re.split(r"(?m)^#### \d+\. ", body)[1:]
    check(marker and len(sections) == len(articles))
    expected = {}
    stats = {}
    for tier, group in plan.items():
        check(set(group) == {"국내", "해외", "eligible", "excluded"})
        states = []
        for area in ("국내", "해외"):
            entry = group[area]
            state = entry["state"]
            check(state in ("확인", "실패", "미수집", "제한"))
            phrase(entry["note"], 300)
            if state == "미수집":
                check(entry["at"] is None and entry["query"] is None)
            else:
                stamp = datetime.fromisoformat(entry["at"])
                check(stamp.tzinfo and start <= stamp <= now)
                phrase(entry["query"], 400)
            states.append(area + " " + state)
        if all(s.endswith(" 확인") for s in states):
            check(group["국내"]["query"] != group["해외"]["query"])
        check(isinstance(group["eligible"], list) and isinstance(group["excluded"], list))
        for row in group["excluded"]:
            check(row["why"] in ("중복", "미확인", "무관"))
            phrase(row["reason"], 300)
            phrase(row["candidate"], 350)
        for row in group["eligible"]:
            key = phrase(row["event"], 160).lower()
            if key in expected:
                raise ValueError("duplicate eligible event " + key)
            expected[key] = (tier, phrase(row["title"], 240), phrase(row["url"], 1024))
        n = len(group["eligible"])
        stats[tier] = [n, 0]
        status = ", ".join(states)
        if not n:
            status += ", " + ("적격 없음" if all(s.endswith(" 확인") for s in states) else "판단 제한")
        line = f"- {tier}, 적격 {n}, 수록 {n}, {status}"
        actual = [x for x in footer.splitlines() if x.startswith(f"- {tier}, ")]
        if actual != [line]:
            raise ValueError("expected coverage line " + line)
    keys = {item["event"].lower() for item in articles}
    if keys != set(expected) or len(keys) != len(articles):
        raise ValueError("inventory mismatch " + ", ".join(sorted(keys ^ set(expected))))
    adopted = {url for item in articles for _, url in links(item)}
    for name, row in card.get("searches", {}).items():
        if row["decision"] == "채택" and row["url"] not in adopted:
            raise ValueError("inventory mismatch adopted source " + name)
    for item, section in zip(articles, sections):
        key = item["event"].lower()
        tier, title, url = expected[key]
        part = re.split(r"(?m)^---$|^#{2,3} ", section)[0]
        refs = part.partition("**🔗 참고자료**")[2]
        if (part.splitlines()[0] != title or url != item["review"]["url"]
                or url not in [link for _, link in LINK.findall(refs)]):
            raise ValueError("missing reader evidence " + key)
        stats[tier][1] += 1
    return stats


def scheduled(card, now, daily, report=None):
    from src.mobile import priority
    start = now - timedelta(minutes=45)
    if daily:
        data = card["collection"]
        start = datetime.fromisoformat(data["cutoff"])
        sites = required(data["sources"])
        if "counts" in data:
            check(set(data["counts"]) == set(data["sources"]))
            for parsed, duplicates, selected, latest in data["counts"].values():
                check(all(type(x) is int and x >= 0 for x in (parsed, duplicates, selected)))
                check(latest is None or datetime.fromisoformat(latest).tzinfo)
        searches = card["searches"]
        check(isinstance(searches, dict) and set(sites) <= set(searches) and len(searches) <= 100)
        for name, row in searches.items():
            phrase(name, 160)
            check(not name.startswith(("feed:", "patch:", "edition:")))
            review(row, now, start, outlet=sites.get(name))
            if report is not None and name in SITES:
                from src.mobile import canonical
                footer = canonical(report).rpartition("## 수집 상태")[2]
                matching = [line for line in footer.splitlines() if line.startswith(
                    f"- {name}, {row['result']}, ")]
                check(len(matching) == 1 and (not row["url"] or row["url"] in matching[0]))
        data["searches"] = dict(searches)
        if report is not None:
            edition(card, report, start, now)
            for tier, group in card["edition_plan"].items():
                data["searches"]["edition:" + tier] = group
        if "php" in data["sources"] or "nodejs" in data["sources"]:
            check("patch_reviews" in data)
        notices = data.get("patch_reviews", {})
        decisions = card.get("patch_decisions", {})
        for source, prefix in (("php", "https://www.php.net/"), ("nodejs", "https://nodejs.org/")):
            if source in data.get("counts", {}):
                check(sum(n["url"].startswith(prefix) for n in notices.values()) >= data["counts"][source][2])
        check(isinstance(decisions, dict) and set(notices) == set(decisions))
        for key, notice in notices.items():
            from hashlib import sha256
            check(key == "patch:" + sha256(phrase(notice["url"], 1024).encode()).hexdigest()[:20])
            check(datetime.fromisoformat(notice["first"]) <= start)
            phrase(notice["title"], 350)
            row = decisions[key]
            check(key.startswith("patch:") and key not in searches)
            review(row, now, start)
            check(len(row["reason"].strip()) >= 10)
            if row["decision"] == "제외":
                if row["prior"] in ("없음", "미확인"):
                    check(not re.search(r"회차 이전|기간 외|악용 미확인|악용 여부 미확인", row["reason"]))
                check(row["reason"].startswith(("중복, ", "무관, ", "중복 · ", "무관 · ")))
                if row["reason"].startswith(("중복, ", "중복 · ")):
                    check(row["prior"] not in ("없음", "미확인"))
            if row["decision"] == "채택":
                check(any(row["url"] in [url for _, url in links(item)] for item in card["events"]
                          if item.get("mode") != "digest"))
            elif row["decision"] == "제외":
                check(row["result"] == "확인" and row["grade"] != "미확인")
            data["searches"][key] = {**row, "notice": notice}
    for item in card.get("events", []):
        if item.get("mode") == "digest":
            continue
        row = item["review"]
        review(row, now, start)
        check(row["decision"] == "채택" and row["grade"] == ("Info", "Medium", "High", "Critical")[priority(item)])
        check(row["url"] in [url for _, url in links(item)])
        if item.get("status") != "new":
            check(row["prior"] not in ("없음", "미확인"))
        if item.get("category") == "취약점" or CVE.fullmatch(item["event"]):
            check("identity" in item)
        if item.get("category") == "사고":
            check(item.get("role") in ("supplier", "customer", "independent", "unknown"))
        if not daily:
            check("analysis_of" not in item)
            field, = card["fields"]
            visible(item, field["name"] + " " + field["value"], full=True)


def links(item):
    from src.editorial import LINK
    return LINK.findall(item["summary"] + " ".join(c["source"] for c in item.get("changes", [])))


def metadata(item, data):
    from src.editorial import KEY, original_link
    for key in ("mitigation", "identity", "analysis_of", "review", "role", "supplier"):
        if key in item:
            data[key] = item[key]
    if "supplier" in item:
        parent = item["supplier"]
        check(item.get("role") == "customer" and KEY.fullmatch(parent["event"])
              and parent["event"].lower() not in {item["event"].lower(), *(a.lower() for a in item.get("aliases", []))}
              and original_link(parent["source"]))
    if "identity" in item:
        identity = item["identity"]
        check(set(identity) == {"alias", "cve", "discoverer", "cvss", "product", "exploitation", "patch", "source"})
        for value in identity.values():
            phrase(value, 350)
        check(len(links({"summary": identity["source"]})) == 1 and original_link(identity["source"]) and identity["product"] != "미확인")
        cve = identity["cve"]
        check((cve == "미확인" and not CVE.fullmatch(item["event"])) or
              (CVE.fullmatch(cve) and item["event"].upper() == cve.upper()))
        if identity["alias"] != "미확인" and KEY.fullmatch(identity["alias"]):
            check(identity["alias"].lower() in {a.lower() for a in item.get("aliases", [])})
        if cve == "미확인":
            check(not CVE.search(item["summary"] + " " + item.get("canonical_title", "")))
        check(identity["cvss"] == "미확인" or re.fullmatch(r"(?:[0-9]\.\d|10\.0)", identity["cvss"]))
        check(identity["exploitation"] in ("악용 확인", "악용 미확인", "악용 없음 확인"))
        if item["importance"]["exploitation"]["level"] in ("limited", "high"):
            check(identity["exploitation"] == "악용 확인")
        if identity["exploitation"] == "악용 확인":
            check(item["importance"]["exploitation"]["level"] in ("limited", "high"))
    if "analysis_of" in item:
        check(item["analysis_of"].lower() in item["review"]["prior"].lower())
        check(KEY.fullmatch(item["analysis_of"]) and item.get("status") == "update"
              and item.get("mode", "update") == "update" and item.get("topic", "security") == "security")
        change, = [c for c in item["changes"] if c["field"] == "defensive-analysis"]
        check(len(links({"summary": change["source"]})) == 1 and change["before"] is None and len(change["after"].strip()) >= 12 and original_link(change["source"]))
    elif any(c["field"] == "defensive-analysis" for c in item.get("changes", [])):
        check(False)


def visible(item, text, *, full):
    identity = item.get("identity")
    if identity:
        keys = ["product", "alias", "cve"]
        if full:
            keys += ["cvss", "discoverer", "exploitation", "patch"]
        visible_text = re.sub(r"\]\(https://[^)]+\)", "]", text).casefold()
        for key in keys:
            value = identity[key]
            if value != "미확인":
                if key == "cvss":
                    check(re.search(r"(?<![\d.])" + re.escape(value) + r"(?!\d)", visible_text))
                else:
                    check(value.casefold() in visible_text)
    if full and "analysis_of" in item:
        check(any(c["field"] == "defensive-analysis" and c["after"] in text for c in item["changes"]))


def history(db, delivery, event, data):
    from src.editorial import EventConflict, LINK
    if "supplier" in data:
        parent = data["supplier"]["event"].lower()
        if not db.execute("""SELECT 1 FROM editorial_assessments a JOIN deliveries d
                ON (a.delivery,a.step)=(d.event,d.revision) WHERE a.event=? AND d.status='sent'
                AND json_extract(a.data,'$.role')='supplier'""", (parent,)).fetchone():
            raise EventConflict("unverified supplier event")
    if "role" in data:
        for raw, in db.execute("""SELECT a.data FROM editorial_assessments a JOIN deliveries d
                ON (a.delivery,a.step)=(d.event,d.revision) WHERE a.event=? AND d.status='sent'""", (event,)):
            old = json.loads(raw)
            if old.get("role") in ("customer", "supplier") and old["role"] != data["role"]:
                raise EventConflict("separate supplier and customer events")
            if "supplier" in old and old["supplier"]["event"].lower() != data.get("supplier", {}).get("event", "").lower():
                raise EventConflict("supplier relationship changed")
    if "analysis_of" not in data:
        return
    if not delivery.startswith(("daily:", "preview:")):
        raise EventConflict("daily analysis only")
    prior = db.execute("""SELECT a.data,e.summary FROM editorial_assessments a JOIN deliveries d
        ON (a.delivery,a.step)=(d.event,d.revision) JOIN editorial_events e
        ON (a.delivery,a.step,a.event)=(e.delivery,e.step,e.event)
        WHERE a.event=? AND lower(d.event)=? AND lower(d.revision)=lower(?) AND d.status='sent'""",
                       (event, event, data["analysis_of"])).fetchone()
    if not prior or json.loads(prior[0]).get("points", 0) < 8:
        raise EventConflict("verified high priority alert required")
    change = next(c for c in data["changes"] if c["field"] == "defensive-analysis")
    url = LINK.findall(change["source"])[0][1].split("?")[0].split("#")[0].rstrip("/")
    for raw, summary in db.execute("""SELECT a.data,e.summary FROM editorial_assessments a
            JOIN deliveries d ON (a.delivery,a.step)=(d.event,d.revision)
            JOIN editorial_events e ON (a.delivery,a.step,a.event)=(e.delivery,e.step,e.event)
            WHERE a.event=? AND d.status IN ('sent','abandoned_unverified')""", (event,)):
        if "analysis_of" in json.loads(raw) or url in raw + summary:
            raise EventConflict("analysis repeated or missing fresh source")


def persist(db, event, rows):
    db.execute("""CREATE TABLE IF NOT EXISTS review_log (
        subject TEXT, source TEXT, evidence TEXT, recorded TEXT DEFAULT CURRENT_TIMESTAMP,
        UNIQUE(subject,source,evidence))""")
    db.executemany("INSERT OR IGNORE INTO review_log(subject,source,evidence) VALUES (?,?,?)",
                   [(event, key, json.dumps(row, sort_keys=True)) for key, row in rows.items()])
