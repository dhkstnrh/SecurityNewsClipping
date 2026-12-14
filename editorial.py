from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlsplit
import hashlib
import re
import unicodedata

KEY = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:-]{0,159}")
LINK = re.compile(r"\[([^\]\n]{3,90})\]\((https://[^\s()]+)\)")
WEEKLY = "## 지난 7일 종합"
WEEK_SECTIONS = ("주요 사건", "주요 CVE", "연구·정책", "추세", "추적 과제")


def direct_link(text):
    for label, url in LINK.findall(text):
        host = urlsplit(url).hostname
        if host and urlsplit(url).path not in ("", "/") and label.casefold() not in {
            "출처", "원문", "링크", "보기", "source", "link"
        }:
            return True
    return False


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
        if normalized:
            keys.add("title:" + hashlib.sha256(normalized.encode()).hexdigest())
        if (seen - {event.lower()}) & keys:
            raise ValueError("duplicate event alias in manifest")
        seen.update(keys)
        validated.append((event.lower(), revision.lower(), mode, summary, stamp, sorted(keys)))
    return validated


class EventConflict(ValueError):
    pass


def reserve(db, delivery, step, entries):
    db.execute("""CREATE TABLE IF NOT EXISTS editorial_events (
        delivery TEXT, step TEXT, event TEXT, revision TEXT, mode TEXT, summary TEXT,
        PRIMARY KEY(delivery, step, event))""")
    db.execute("""CREATE TABLE IF NOT EXISTS editorial_dates (
        delivery TEXT, step TEXT, event TEXT, official_at TEXT,
        PRIMARY KEY(delivery, step, event))""")
    db.execute("""CREATE TABLE IF NOT EXISTS editorial_aliases (
        alias TEXT PRIMARY KEY, event TEXT NOT NULL)""")
    db.execute("CREATE INDEX IF NOT EXISTS editorial_event ON editorial_events(event, revision)")
    for event, revision, mode, summary, stamp, aliases in entries:
        known = {row[0] for alias in aliases for row in db.execute(
            "SELECT event FROM editorial_aliases WHERE alias = ? UNION SELECT event FROM editorial_events "
            "WHERE event = ? UNION SELECT lower(event) FROM deliveries WHERE event = ? LIMIT 3",
            (alias, alias, alias))}
        if len(known) > 1 or (known and event not in known):
            raise EventConflict("reuse canonical event key: " + ", ".join(sorted(known)))
        # A known rejection removes its delivery reservation, leaving its data inert.
        pending = db.execute("""SELECT 1 FROM editorial_events e JOIN deliveries d
            ON (e.delivery, e.step) = (d.event, d.revision)
            WHERE e.event = ? AND d.status = 'pending'""", (event,)).fetchone()
        if pending:
            raise EventConflict("event delivery requires reconciliation")
        if mode != "digest":
            duplicate = db.execute("""SELECT 1 FROM editorial_events e JOIN deliveries d
                ON (e.delivery, e.step) = (d.event, d.revision)
                WHERE e.event = ? AND e.revision = ? AND e.mode <> 'digest'
                UNION ALL SELECT 1 FROM deliveries WHERE lower(event) = ? AND lower(revision) = ?""",
                                   (event, revision, event, revision)).fetchone()
            if duplicate:
                raise EventConflict("event revision already published")
        db.execute("INSERT OR REPLACE INTO editorial_events VALUES (?, ?, ?, ?, ?, ?)",
                   (delivery, step, event, revision, mode, summary))
        db.execute("INSERT OR REPLACE INTO editorial_dates VALUES (?, ?, ?, ?)", (delivery, step, event, stamp))
        db.executemany("INSERT OR IGNORE INTO editorial_aliases VALUES (?, ?)",
                       [(alias, event) for alias in aliases])


def timeline(db, now, *, scope="official"):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    if "deliveries" not in tables or (scope == "official" and "editorial_dates" not in tables):
        return []
    events = ("LEFT JOIN editorial_events e ON (e.delivery, e.step) = (d.event, d.revision)"
              if "editorial_events" in tables else
              "LEFT JOIN (SELECT NULL event, NULL revision, NULL mode, NULL summary) e ON 0")
    dates = ("LEFT JOIN editorial_dates t ON (t.delivery, t.step, t.event) = (d.event, d.revision, e.event)"
             if "editorial_dates" in tables else "LEFT JOIN (SELECT NULL official_at) t ON 0")
    filters = {
        "official": """d.status = 'sent' AND e.mode <> 'digest' AND (
            (length(t.official_at) > 10 AND t.official_at BETWEEN ? AND ?)
            OR (length(t.official_at) = 10 AND t.official_at BETWEEN ? AND ?))""",
        "legacy": "d.status = 'sent' AND t.official_at IS NULL",
        "pending": "d.status = 'pending'",
    }
    now = now.astimezone(timezone.utc)
    floor = now - timedelta(days=7)
    kst = timezone(timedelta(hours=9))
    params = (floor.isoformat(timespec="microseconds"),
              now.isoformat(timespec="microseconds"), floor.astimezone(kst).date().isoformat(),
              now.astimezone(kst).date().isoformat()) if scope == "official" else ()
    rows = db.execute(f"""SELECT coalesce(e.event, d.event), coalesce(e.revision, d.revision),
        e.mode, e.summary, t.official_at, d.at, d.status FROM deliveries d {events} {dates}
        WHERE {filters[scope]} ORDER BY coalesce(t.official_at, d.at) DESC, d.event, d.revision LIMIT 200""", params)
    return [dict(zip(("event", "revision", "mode", "summary", "official_at", "at", "status"), row)) for row in rows]


def weekly_required(day, slot):
    return day.weekday() == 4 and slot == "1300"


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
