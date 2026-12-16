"""Daily collection receipts. Never advance a cursor from collection alone."""
import json
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path

from urgent_collector import DAILY_FEEDS, FEEDS
from src.trends import DAILY, WEEKLY

REQUIRED = set(FEEDS) | set(DAILY_FEEDS) | set(DAILY)
OVERLAP = timedelta(hours=2)
BACKFILL = timedelta(days=7)


def prior_checks(path, cutoff):
    checks, review = {}, []
    if not path.exists():
        return checks, review
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if {"candidates", "review_attempts"} <= tables:
            for (raw,) in db.execute("""SELECT c.content FROM candidates c
                    LEFT JOIN review_attempts a ON c.id=a.candidate_id
                    WHERE c.disposition='daily_review' AND coalesce(a.available_at,c.observed)>=?""",
                                     ((cutoff - BACKFILL).astimezone(timezone.utc).isoformat(),)):
                review.append(json.loads(raw))
        if "source_checks" in tables:
            for source, start, end, status in db.execute("""
                SELECT source, base, cutoff, status FROM source_checks
                WHERE completed IS NOT NULL AND cutoff < ? ORDER BY cutoff""", (cutoff.isoformat(),)):
                if status == "ok":
                    checks[source] = datetime.fromisoformat(end)
                else:
                    checks.setdefault(source, datetime.fromisoformat(start))
    return checks, review


def validate(card, text, window, now):
    if card.get("layout") != "mobile":
        raise ValueError("scheduled mobile required")
    end = datetime.fromisoformat(window["cutoff"])
    start = datetime.fromisoformat(window["start"]) if window["start"] else end - timedelta(days=1)
    period = (start.strftime("%Y-%m-%d %H:%M" if start.date() != end.date() else "%H:%M")
              + "~" + end.strftime("%Y-%m-%d %H:%M KST" if start.date() != end.date() else "%H:%M KST"))
    lines = text.partition("##")[0].splitlines()
    if len(lines) < 3:
        raise ValueError("scheduled period mismatch")
    for title, description in [(card["title"], card["description"]), (lines[0], lines[2])]:
        if (re.findall(r"\d{4}-\d{2}-\d{2}", title) != [end.strftime("%Y-%m-%d")]
                or re.findall(r"\d{2}:\d{2}", title) != [end.strftime("%H:%M")]
                or ("오전" in title and end.hour >= 12) or ("오후" in title and end.hour < 12)
                or not description.startswith(period + " ")):
            raise ValueError("scheduled period mismatch")
    data = card.get("collection", {})
    rows = data.get("sources", {})
    if not isinstance(rows, dict):
        raise ValueError("collection window mismatch")
    if (data.get("start") != start.isoformat() or data.get("cutoff") != end.isoformat()
            or not REQUIRED <= set(rows) <= REQUIRED | {WEEKLY}):
        raise ValueError("collection window mismatch")
    for status, checked in rows.values():
        if status not in ("ok", "failed", "partial") or not end <= datetime.fromisoformat(checked) <= min(now, end + timedelta(minutes=80)):
            raise ValueError("invalid source observation")
    footer = text.partition("## 수집 상태")[2]
    if any(not re.search(r"(?<![a-z0-9-])" + re.escape(source) + r"(?![a-z0-9-])", footer, re.I)
           for source, row in rows.items() if row[0] != "ok"):
        raise ValueError("invalid briefing header or feed footer")
    for item in card.get("events", []):
        stamp = item.get("official_at")
        if stamp and (datetime.fromisoformat(stamp.replace("Z", "+00:00")) > end if len(stamp) > 10
                      else stamp > end.date().isoformat()):
            raise ValueError("scheduled period conflict")
    return data


def stage(db, event, data):
    db.execute("""CREATE TABLE IF NOT EXISTS source_checks (
        event TEXT, source TEXT, base TEXT, cutoff TEXT, status TEXT, checked TEXT, completed TEXT,
        PRIMARY KEY(event,source))""")
    db.execute("DELETE FROM source_checks WHERE event=? AND completed IS NULL", (event,))
    if data:
        db.executemany("INSERT INTO source_checks VALUES (?,?,?,?,?,?,NULL)",
                       [(event, source, data["start"], data["cutoff"], status, checked)
                        for source, (status, checked) in data["sources"].items()])


def complete(db, event, now):
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='source_checks'").fetchone():
        db.execute("""UPDATE source_checks SET completed=? WHERE event=? AND completed IS NULL
                      AND 2=(SELECT count(*) FROM deliveries WHERE event=? AND revision IN ('card','report')
                      AND status='sent' AND message_id IS NOT NULL)""", (now.isoformat(), event, event))


def cleanup(snapshot):
    """Remove only complete, enumerated temporary page sets from this run."""
    import tempfile
    root = Path(tempfile.gettempdir()).resolve()
    plan = {}
    for group in ("pages", "review_pages"):
        for i, page in enumerate(snapshot.get(group, []), 1):
            for key, suffix in (("index", "jsonl"), ("file", "json")):
                path = Path(page[key])
                parent = path.parent
                if (not path.is_absolute() or parent.parent.resolve() != root
                        or not re.fullmatch(r"brief-pages-[a-z0-9_]{8}", parent.name)
                        or parent.resolve() != root / parent.name or parent.is_symlink()
                        or path.name != f"page-{i:04d}.{suffix}" or path.is_symlink() or not path.is_file()):
                    raise ValueError("unexpected page path")
                plan.setdefault(parent, set()).add(path)
    for folder, pages in plan.items():
        if set(folder.iterdir()) != pages:
            raise ValueError("unexpected extra files")
    for folder, pages in plan.items():
        for page in pages:
            page.unlink()
        folder.rmdir()


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--cleanup", type=Path)
    parser.add_argument("card", type=Path, nargs="?")
    parser.add_argument("snapshot", type=Path, nargs="?")
    parser.add_argument("output", type=Path, nargs="?")
    args = parser.parse_args()
    if args.cleanup:
        cleanup(json.loads(args.cleanup.read_bytes()))
        raise SystemExit(0)
    if not all((args.card, args.snapshot, args.output)):
        parser.error("card snapshot output required")
    card = json.loads(args.card.read_bytes())
    card["collection"] = json.loads(args.snapshot.read_bytes())["collection"]
    with args.output.open("x", encoding="utf8") as target:
        json.dump(card, target, ensure_ascii=False, indent=2)
