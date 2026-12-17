import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit
import hashlib
import json
import re
import unicodedata

KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}")
LINK = re.compile(r"\[([^\]\n]{3,90})\]\((https://[^\s()]+)\)")
WEEKLY = "## 지난 7일 종합"
WEEK_SECTIONS = ("주요 사건", "주요 CVE", "연구·정책", "추세", "추적 과제")
REGION = re.compile(r"## (?:🇰🇷 |🌐 )?(국내|해외)(?: \(\d+건\))?")
ISSUE = re.compile(r"#### (\d+)\. (.+)")
DIMENSIONS = {"exploitation": 4, "domestic_impact": 3, "damage": 3, "research": 2}
MILESTONES = {"first_report", "cause", "impact", "patch", "investigation", "exploitation", "other"}
VULNERABILITY_ID = re.compile(r"(?:cve-\d{4}-\d{4,}|ghsa-[a-z0-9]{4}-[a-z0-9]{4}-[a-z0-9]{4})")


def direct_link(text):
    for label, url in LINK.findall(text):
        host = urlsplit(url).hostname
        if host and urlsplit(url).path not in ("", "/") and label.casefold() not in {
            "출처", "원문", "링크", "보기", "source", "link"
        }:
            return True
    return False


def original_link(text):
    for label, url in LINK.findall(text):
        parsed = urlsplit(url)
        host = (parsed.hostname or "").rstrip(".").lower()
        if any(host == domain or host.endswith("." + domain) for domain in (
            "news.hada.io", "feeds.feedburner.com", "etnews.com", "arstechnica.com", "zdnet.co.kr",
            "ddaily.co.kr", "yna.co.kr", "boannews.com", "dailysecu.com", "bleepingcomputer.com",
            "securityweek.com", "thehackernews.com")):
            continue
        if host in {"github.com", "www.github.com"} and (
            parsed.path.startswith("/trending") or len(parsed.path.strip("/").split("/")) <= 2
        ):
            continue
        if direct_link(f"[{label}]({url})"):
            return True
    return False


def assessment(item):
    """Validate optional evidence and normalize the published event changes."""
    evidence = item.get("importance")
    changes = item.get("changes")
    result = {}
    if evidence is not None:
        if not isinstance(evidence, dict) or set(evidence) != set(DIMENSIONS):
            raise ValueError("importance requires all four dimensions")
        points = 0
        unknown = []
        for name, weight in DIMENSIONS.items():
            row = evidence[name]
            if not isinstance(row, dict) or row.get("level") not in ("unknown", "none", "limited", "high"):
                raise ValueError("invalid importance level")
            reason = row.get("reason")
            if not isinstance(reason, str) or not 1 <= len(reason.strip()) <= 400:
                raise ValueError("importance requires an evidence explanation")
            level = row["level"]
            if level == "unknown":
                unknown.append(name)
            else:
                if not direct_link(reason):
                    raise ValueError("assessed importance requires a direct source")
                points += weight * {"none": 0, "limited": 1, "high": 2}[level]
        result["importance"] = evidence
        result["points"] = points
        result["unknown"] = unknown
    if changes is not None:
        if not isinstance(changes, list) or not 1 <= len(changes) <= 20:
            raise ValueError("changes requires one to twenty milestones")
        seen = set()
        for row in changes:
            if not isinstance(row, dict) or not isinstance(row.get("kind"), str) or row["kind"] not in MILESTONES:
                raise ValueError("invalid milestone")
            field, before, after, source = (row.get(key) for key in ("field", "before", "after", "source"))
            if (not isinstance(field, str) or not KEY.fullmatch(field)
                    or not isinstance(after, str) or not 1 <= len(after.strip()) <= 200
                    or (before is not None and (not isinstance(before, str) or not 1 <= len(before.strip()) <= 200))
                    or not isinstance(source, str) or len(source) > 350 or not direct_link(source)):
                raise ValueError("invalid milestone value or source")
            key = fact_field(field)
            if key in seen or (before is not None and fact_value(before) == fact_value(after)):
                raise ValueError("milestone requires a distinct material change")
            seen.add(key)
        result["changes"] = changes
    return result


def fact_value(value):
    if value is None:
        return None
    normalized = " ".join(unicodedata.normalize("NFKC", value).casefold().split())
    return re.sub(r"(?<![\d,])\d{1,3}(?:,\d{3})+(?![\d,])",
                  lambda match: match[0].replace(",", ""), normalized)


def fact_field(field):
    return re.sub(r"[._-]+", "_", field.casefold())


def ranked(card):
    rows = [{"event": entry[0], "revision": entry[1], **entry[6]}
            for entry in manifest(card) if entry[2] != "digest"]
    return sorted(rows, key=lambda row: (-row.get("points", -1), row["event"]))


def manifest(card, *, official=False):
    items = card.get("events", [])
    if not isinstance(items, list) or len(items) > 100:
        raise ValueError("invalid events")
    validated = []
    seen = set()
    for item in items:
        event, revision, summary = (item[key] for key in ("event", "revision", "summary"))
        mode = item.get("mode", "update")
        if (not KEY.fullmatch(event) or not KEY.fullmatch(revision) or event.lower().startswith("daily:")
                or event.lower() in seen or not 1 <= len(summary) <= 350
                or mode not in {"update", "correction", "digest"} or not direct_link(summary)):
            raise ValueError("invalid event manifest")
        seen.add(event.lower())
        aliases = item.get("aliases", [])
        if not isinstance(aliases, list) or len(aliases) > 20 or any(not KEY.fullmatch(key) for key in aliases):
            raise ValueError("invalid event aliases")
        stamp = item.get("official_at")
        if stamp and re.fullmatch(r"\d{4}-\d{2}-\d{2}", stamp):
            stamp = date.fromisoformat(stamp).isoformat()
        elif stamp:
            stamp = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
            if stamp.tzinfo is None:
                raise ValueError("official time requires offset")
            stamp = stamp.astimezone(timezone.utc).isoformat(timespec="microseconds")
        elif official:
            raise ValueError("official time required")
        keys = {event.lower(), *(key.lower() for key in aliases)}
        title = item.get("canonical_title", "")
        if not isinstance(title, str) or len(title) > 256:
            raise ValueError("invalid canonical title")
        normalized = "".join(ch for ch in unicodedata.normalize("NFKC", title).casefold() if ch.isalnum())
        metadata = assessment(item)
        from src.review import metadata as capture
        capture(item, metadata)
        topic = item.get("topic", "security")
        if topic not in ("security", "it"):
            raise ValueError("invalid editorial topic")
        if topic == "it":
            if (card.get("layout") != "mobile" or item.get("category") not in ("AI", "동향")
                    or item.get("immediate_action") or not original_link(summary)
                    or not metadata.get("changes")
                    or any(not original_link(change["source"]) for change in metadata["changes"])
                    or any(row["level"] in ("limited", "high") for key, row in metadata.get("importance", {}).items()
                           if key in ("damage", "exploitation"))):
                raise ValueError("IT coverage requires a primary announcement without security impact")
        metadata["topic"] = topic
        if card.get("layout") == "mobile" and mode != "digest":
            metadata["publication_status"] = item["status"]
            if item.get("immediate_action"):
                metadata["immediate_action"] = item["immediate_action"]
        if "changes" in metadata:
            vulnerabilities = {key for key in keys if VULNERABILITY_ID.fullmatch(key)}
            if vulnerabilities and (
                event.lower() not in vulnerabilities
                or sum(key.startswith("cve-") for key in vulnerabilities) > 1
            ):
                raise ValueError("distinct vulnerabilities and incidents require separate event keys")
        if normalized:
            keys.add("title:" + hashlib.sha256(normalized.encode()).hexdigest())
        if (seen - {event.lower()}) & keys:
            raise ValueError("duplicate event alias in manifest")
        seen.update(keys)
        validated.append((event.lower(), revision.lower(), mode, summary, stamp, sorted(keys), metadata))
    return validated


class EventConflict(ValueError):
    pass


ACTIVE_ALIAS = """SELECT a.event FROM editorial_event_aliases a JOIN deliveries d
    ON (a.delivery, a.step) = (d.event, d.revision)
    WHERE a.alias = ? AND d.status IN ('sent', 'pending', 'abandoned_unverified')"""


def verify_status(db, entries):
    for event, _, mode, _, _, _, metadata in entries:
        status = metadata.get("publication_status")
        if not status:
            continue
        rows = timeline(db, datetime.now(timezone.utc), scope="event", event=event)
        if any(row["status"] == "pending" for row in rows):
            raise EventConflict("pending event requires reconciliation")
        if bool(rows) != (status != "new") or (mode == "correction" and not rows):
            raise EventConflict("publication status conflicts with history")
        if status == "resolved":
            rows = [row for row in rows if row["status"] == "sent"]
            changes = [change for row in sorted(rows, key=lambda row: row["at"])
                       for change in row.get("changes", []) if change["field"] == "remediation"]
            if not changes or not any(change["field"] == "remediation"
                                      and change["before"] == changes[-1]["after"]
                                      for change in metadata["changes"]):
                raise EventConflict("unverified remediation history")


def reserve(db, delivery, step, entries):
    verify_status(db, entries)
    db.execute("""CREATE TABLE IF NOT EXISTS editorial_events (
        delivery TEXT, step TEXT, event TEXT, revision TEXT, mode TEXT, summary TEXT,
        PRIMARY KEY(delivery, step, event))""")
    db.execute("""CREATE TABLE IF NOT EXISTS editorial_dates (
        delivery TEXT, step TEXT, event TEXT, official_at TEXT,
        PRIMARY KEY(delivery, step, event))""")
    db.execute("""CREATE TABLE IF NOT EXISTS editorial_aliases (
        alias TEXT PRIMARY KEY, event TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS editorial_event ON editorial_events(event, revision)")
    db.execute("""CREATE TABLE IF NOT EXISTS editorial_assessments (
        delivery TEXT, step TEXT, event TEXT, data TEXT NOT NULL,
        PRIMARY KEY(delivery, step, event))""")
    db.execute("""CREATE TABLE IF NOT EXISTS editorial_event_aliases (
        alias TEXT, delivery TEXT, step TEXT, event TEXT NOT NULL,
        PRIMARY KEY(alias, delivery, step, event))""")
    # A definite rejection may be retried with a different set of events.
    for table in ("editorial_events", "editorial_dates", "editorial_assessments", "editorial_event_aliases"):
        db.execute(f"DELETE FROM {table} WHERE delivery = ? AND step = ?", (delivery, step))
    for event, revision, mode, summary, stamp, aliases, metadata in entries:
        from src.review import history
        history(db, delivery, event, metadata)
        known = {row[0] for alias in aliases for row in db.execute(
            "SELECT event FROM editorial_aliases WHERE alias = ? UNION " + ACTIVE_ALIAS +
            " UNION SELECT lower(event) FROM deliveries WHERE lower(event) = ?",
            (alias, alias, alias))}
        if len(known) > 1 or (known and event not in known):
            raise EventConflict("reuse canonical event key: " + ", ".join(sorted(known)))
        # A known rejection removes its delivery reservation, leaving its data inert.
        pending = db.execute("""SELECT 1 FROM editorial_events e JOIN deliveries d
            ON (e.delivery, e.step) = (d.event, d.revision)
            WHERE e.event = ? AND d.status = 'pending'
            UNION ALL SELECT 1 FROM deliveries WHERE lower(event) = ? AND status = 'pending'""",
                             (event, event)).fetchone()
        if pending:
            raise EventConflict("event delivery requires reconciliation")
        if mode != "digest":
            unverified = set()
            uncertain = False
            for (data,) in db.execute("""SELECT a.data FROM editorial_assessments a JOIN deliveries d
                    ON (a.delivery,a.step)=(d.event,d.revision)
                    WHERE a.event=? AND d.status='abandoned_unverified'""", (event,)):
                uncertain = True
                unverified.update((fact_field(c["field"]), fact_value(c["after"]))
                                  for c in json.loads(data).get("changes", []))
            if uncertain and not any((fact_field(c["field"]), fact_value(c["after"])) not in unverified
                                     for c in metadata.get("changes", [])):
                raise EventConflict("unverified delivery requires a new fact")
            duplicate = db.execute("""SELECT 1 FROM editorial_events e JOIN deliveries d
                ON (e.delivery, e.step) = (d.event, d.revision)
                WHERE e.event = ? AND e.revision = ? AND e.mode <> 'digest'
                UNION ALL SELECT 1 FROM deliveries WHERE lower(event) = ? AND lower(revision) = ?""",
                                   (event, revision, event, revision)).fetchone()
            if duplicate:
                raise EventConflict("event revision already published")
            changes = metadata.get("changes", [])
            if changes:
                previous = {}
                for (data,) in db.execute("""SELECT a.data FROM editorial_assessments a
                    JOIN deliveries d ON (a.delivery, a.step) = (d.event, d.revision)
                    JOIN editorial_events e ON (a.delivery, a.step, a.event) = (e.delivery, e.step, e.event)
                    WHERE a.event = ? AND d.status = 'sent' AND e.mode <> 'digest'
                    ORDER BY d.at, d.event, d.revision""", (event,)):
                    for change in json.loads(data).get("changes", []):
                        previous[fact_field(change["field"])] = fact_value(change["after"])
                for change in changes:
                    field = fact_field(change["field"])
                    if field in previous:
                        if previous[field] == fact_value(change["after"]):
                            raise EventConflict(f"{field} already published")
                        if previous[field] != fact_value(change["before"]):
                            raise EventConflict(f"{field} does not match latest published value")
                    elif previous and change["before"] is not None:
                        raise EventConflict(f"{field} has no verified previous value")
        db.execute("INSERT OR REPLACE INTO editorial_events VALUES (?, ?, ?, ?, ?, ?)",
                   (delivery, step, event, revision, mode, summary))
        db.execute("INSERT OR REPLACE INTO editorial_dates VALUES (?, ?, ?, ?)", (delivery, step, event, stamp))
        db.execute("INSERT OR REPLACE INTO editorial_assessments VALUES (?, ?, ?, ?)",
                   (delivery, step, event, json.dumps(metadata)))
        if "changes" in metadata:
            db.executemany("INSERT OR IGNORE INTO editorial_event_aliases VALUES (?, ?, ?, ?)",
                           [(alias, delivery, step, event) for alias in aliases])
        else:
            db.executemany("INSERT OR IGNORE INTO editorial_aliases VALUES (?, ?)",
                           [(alias, event) for alias in aliases])


def timeline(db, now, *, scope="official", event=None):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "deliveries" not in tables or (scope == "official" and "editorial_dates" not in tables):
        return []
    events = ("LEFT JOIN editorial_events e ON (e.delivery, e.step) = (d.event, d.revision)"
              if "editorial_events" in tables else
              "LEFT JOIN (SELECT NULL event, NULL revision, NULL mode, NULL summary) e ON 0")
    dates = ("LEFT JOIN editorial_dates t ON (t.delivery, t.step, t.event) = (d.event, d.revision, e.event)"
             if "editorial_dates" in tables else "LEFT JOIN (SELECT NULL official_at) t ON 0")
    assessments = ("LEFT JOIN editorial_assessments a ON (a.delivery, a.step, a.event) = (d.event, d.revision, e.event)"
                   if "editorial_assessments" in tables else "LEFT JOIN (SELECT NULL data) a ON 0")
    filters = {
        "official": """d.status = 'sent' AND e.mode <> 'digest' AND (
            (length(t.official_at) > 10 AND t.official_at BETWEEN ? AND ?)
            OR (length(t.official_at) = 10 AND t.official_at BETWEEN ? AND ?))""",
        "legacy": "d.status = 'sent' AND t.official_at IS NULL",
        "pending": "d.status = 'pending'",
        "event": "d.status IN ('sent', 'pending', 'abandoned_unverified') AND coalesce(e.mode, '') <> 'digest'",
    }
    now = now.astimezone(timezone.utc)
    floor = now - timedelta(days=7)
    kst = timezone(timedelta(hours=9))
    params = (floor.isoformat(timespec="microseconds"),
              now.isoformat(timespec="microseconds"), floor.astimezone(kst).date().isoformat(),
              now.astimezone(kst).date().isoformat()) if scope == "official" else ()
    event_filter = ""
    if event:
        alias = db.execute("SELECT event FROM editorial_aliases WHERE alias = ?", (event.lower(),)).fetchone() \
            if "editorial_aliases" in tables else None
        if alias is None and "editorial_event_aliases" in tables:
            alias = db.execute(ACTIVE_ALIAS, (event.lower(),)).fetchone()
        event_filter = " AND lower(coalesce(e.event, d.event)) = ?"
        params += (alias[0] if alias else event.lower(),)
    limit = "" if scope == "event" and event else " LIMIT 200"
    rows = db.execute(f"""SELECT coalesce(e.event, d.event), coalesce(e.revision, d.revision),
        e.mode, e.summary, t.official_at, d.at, d.status, a.data FROM deliveries d {events} {dates} {assessments}
        WHERE ({filters[scope]}){event_filter} ORDER BY coalesce(t.official_at, d.at) DESC, d.event, d.revision{limit}""", params)
    columns = ("event", "revision", "mode", "summary", "official_at", "at", "status")
    return [dict(zip(columns, row[:-1]), **json.loads(row[-1] or "{}")) for row in rows]


def weekly_required(day, slot):
    return day.weekday() == 4 and slot == "1300"


def validate_report_layout(report, *, has_updates):
    lines = report.splitlines()
    region = category = False
    issues = []
    for index, line in enumerate(lines):
        if line.startswith("## "):
            region = bool(REGION.fullmatch(line) or re.fullmatch(r"## 주요 IT 동향 \(\d+건\)", line))
            category = False
        elif line.startswith("### "):
            category = region and re.fullmatch(r"### .+ \(\d+건\)", line) is not None
        elif line.startswith("#### ") and (region or ISSUE.fullmatch(line)):
            issue = ISSUE.fullmatch(line)
            if not category or not issue or int(issue[1]) != len(issues) + 1:
                raise ValueError("briefing issue requires region, category and consecutive number")
            if not re.match(r"> \d{4}-\d{2}-\d{2}\b", lines[index + 1] if index + 1 < len(lines) else ""):
                raise ValueError("briefing issue requires a date on the next line")
            issues.append(index)
    if has_updates and not issues:
        raise ValueError("briefing updates require issue sections")
    if not issues:
        return
    preface = {re.sub(r"^\d+\.\s+", "", line.strip()) for line in lines[:issues[0]]}
    for start, stop in zip(issues, issues[1:] + [len(lines)]):
        if ISSUE.fullmatch(lines[start])[2] in preface:
            raise ValueError("briefing preface repeats issue title")
        section = lines[start + 2:stop]
        end = next((i for i, line in enumerate(section) if line.startswith(("# ", "## ", "### "))), len(section))
        if not any(direct_link(line) for line in section[:end]):
            raise ValueError("briefing issue requires a descriptive direct link")
        if stop < len(lines) and not any(
            line == "---" and not section[i - 1].strip() and not section[i + 1].strip()
            for i, line in enumerate(section[:end]) if 0 < i < len(section) - 1
        ):
            raise ValueError("briefing issues require a blank-line-delimited separator")


def validate_weekly(report):
    lines = report.splitlines()
    if lines.count(WEEKLY) != 1:
        raise ValueError("Friday roundup missing")
    weekly_start = lines.index(WEEKLY)
    body = lines[:weekly_start]
    body_start = next((index for index, line in enumerate(body) if line.startswith("## ")), len(body))
    if not any(line.strip() and not line.lstrip().startswith("#") for line in body[body_start + 1:]):
        raise ValueError("Friday briefing body missing")
    section = lines[weekly_start + 1:]
    end = next((index for index, line in enumerate(section) if line.startswith("## ")), len(section))
    section = section[:end]
    headings = [i for i, line in enumerate(section) if line.startswith("### ")]
    if ([section[i][4:] for i in headings] != list(WEEK_SECTIONS)
            or any(not any(line.strip() for line in section[start + 1:stop])
                   for start, stop in zip(headings, headings[1:] + [end]))):
        raise ValueError("Friday roundup incomplete")


def briefing_window(path, day, slot, *, include_basis=False):
    from urgent_collector import KST

    cutoff = datetime.combine(day, datetime.min.time(), KST) + timedelta(
        minutes=450 if slot == "0730" else 780)
    previous = []
    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as reader:
            if reader.execute("SELECT 1 FROM sqlite_master WHERE name='deliveries'").fetchone():
                previous = reader.execute(
                    "SELECT event FROM deliveries WHERE event LIKE 'daily:%' AND event < ? "
                    "AND revision IN ('card','report') AND status='sent' AND message_id IS NOT NULL "
                    "GROUP BY event HAVING count(*) = 2 ORDER BY event DESC LIMIT 1",
                    (f"daily:{day.isoformat()}:{slot}",)).fetchall()
    start = None
    basis = "24h_fallback"
    if previous:
        _, raw_day, previous_slot = previous[0][0].split(":")
        start = datetime.fromisoformat(raw_day).replace(
            hour=int(previous_slot[:2]), minute=int(previous_slot[2:]), tzinfo=KST)
        basis = "ledger"
    if slot == "0730" and day.weekday() == 0:
        weekend = (cutoff - timedelta(days=3)).replace(hour=13, minute=0)
        if start is None or weekend < start:
            start = weekend
            basis = "monday_weekend_floor"
    result = {"start": start.isoformat() if start else None, "cutoff": cutoff.isoformat()}
    if include_basis:
        result["window_basis"] = basis
    return result
