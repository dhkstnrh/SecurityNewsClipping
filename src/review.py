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


FALLBACK = {"cert-eu": "cert.europa.eu/publications/security-advisories",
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
            check(not name.startswith("feed:"))
            review(row, now, start, outlet=sites.get(name))
            if report is not None and name in SITES:
                footer = report.rpartition("## 수집 상태")[2]
                matching = [line for line in footer.splitlines() if line.startswith(
                    f"- {name} · {row['result']} · ")]
                check(len(matching) == 1 and (not row["url"] or row["url"] in matching[0]))
        data["searches"] = searches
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
    for key in ("identity", "analysis_of", "review", "role", "supplier"):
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
