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


def prior_checks(path, cutoff, *, counts=None, gaps=None):
    checks, review = {}, []
    if not path.exists():
        return checks, review
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if {"candidates", "review_attempts"} <= tables:
            seen = dict(db.execute("SELECT candidate,count(*) FROM daily_reviews WHERE completed IS NOT NULL "
                                   "GROUP BY candidate")) if "daily_reviews" in tables else {}
            if counts is not None:
                counts["display_limit"] = sum(n >= 4 for n in seen.values())
                counts["age_limit"] = db.execute("""SELECT count(*) FROM candidates c
                    LEFT JOIN review_attempts a ON c.id=a.candidate_id
                    WHERE c.disposition='daily_review' AND coalesce(a.available_at,c.observed)<?""",
                    ((cutoff - BACKFILL).astimezone(timezone.utc).isoformat(),)).fetchone()[0]
            for candidate, raw in db.execute("""SELECT c.id,c.content FROM candidates c
                    LEFT JOIN review_attempts a ON c.id=a.candidate_id
                    WHERE c.disposition='daily_review' AND coalesce(a.available_at,c.observed)>=? ORDER BY c.observed,c.id""",
                                     ((cutoff - BACKFILL).astimezone(timezone.utc).isoformat(),)):
                if seen.get(candidate, 0) < 4:
                    review.append(json.loads(raw))
        if "source_checks" in tables:
            warnings = set(db.execute("SELECT event,source FROM source_coverage WHERE row_warning=1")) \
                if "source_coverage" in tables else set()
            for source, start, end, status, event in db.execute("""
                SELECT source, base, cutoff, status, event FROM source_checks
                WHERE completed IS NOT NULL AND cutoff < ? ORDER BY cutoff""", (cutoff.isoformat(),)):
                if source in ("php", "nodejs") and status != "ok":
                    checks.setdefault(source, datetime.fromisoformat(end) - BACKFILL)
                elif status == "ok" or (event, source) in warnings:
                    checks[source] = datetime.fromisoformat(end)
                else:
                    checks.setdefault(source, datetime.fromisoformat(start))
        if gaps is not None and "coverage_gaps" in tables:
            for source, start, end, reason in db.execute("""SELECT source,start,end,closed_reason FROM coverage_gaps
                WHERE completed IS NOT NULL AND event IN
                (SELECT event FROM source_checks WHERE completed IS NOT NULL AND cutoff < ?)
                ORDER BY completed,rowid""", (cutoff.isoformat(),)):
                if reason:
                    gaps.pop(source, None)
                else:
                    gaps[source] = [start, end]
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
                or not description.startswith((period + ", ", period + " "))):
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
    from src.mobile import canonical
    footer = canonical(text).partition("## 수집 상태")[2]
    if any(not re.search(r"(?<![a-z0-9-])" + re.escape(source) + r"(?![a-z0-9-])", footer, re.I)
           for source, row in rows.items() if row[0] != "ok"):
        raise ValueError("invalid briefing header or feed footer")
    coverage = data.get("coverage", {})
    if set(coverage) != set(rows):
        raise ValueError("missing coverage metadata")
    reviews = data.get("reviews", [])
    if not isinstance(reviews, list) or len(reviews) > 500 or len(set(reviews)) != len(reviews) or any(
            not re.fullmatch("[0-9a-f]{64}", key) for key in reviews):
        raise ValueError("invalid review references")
    for key, (unknown, oldest, lower, warning) in coverage.items():
        undated = key in ("github-trending", WEEKLY)
        boundary = datetime.fromisoformat(lower)
        if (type(unknown) is not bool or type(warning) is not bool or boundary > start
                or (warning and rows[key][0] != "partial")
                or (not unknown and (undated or rows[key][0] != "ok" or not oldest
                                     or datetime.fromisoformat(oldest) > boundary))):
            raise ValueError("invalid coverage metadata")
        if unknown:
            label = "날짜 없음" if undated else "범위 미확인"
            prefix = f"- {label}, {key}, "
            entries = [line[len(prefix):] for line in footer.splitlines() if line.startswith(prefix)]
            if len(entries) != 1 or not re.fullmatch(r"(검색 확인|미확인|제한|실패), \S.+", entries[0].strip()):
                raise ValueError("missing coverage explanation")
            if key in ("github", "geeknews") and entries[0].startswith("검색 확인"):
                search = card.get("searches", {}).get("coverage:" + key)
                if not data.get("audit") or not search or search.get("result") not in ("확인", "없음"):
                    raise ValueError("missing coverage search")
    for item in card.get("events", []):
        stamp = item.get("official_at")
        if stamp and (datetime.fromisoformat(stamp.replace("Z", "+00:00")) > end if len(stamp) > 10
                      else stamp > end.date().isoformat()):
            raise ValueError("scheduled period conflict")
    return data


def stage(db, event, data, report=b"", *, bundle=None, attempt=None):
    db.execute("""CREATE TABLE IF NOT EXISTS coverage_gaps (
        event TEXT, source TEXT, start TEXT, end TEXT, closed_reason TEXT, completed TEXT,
        PRIMARY KEY(event,source,start))""")
    db.execute("DELETE FROM coverage_gaps WHERE event=? AND completed IS NULL", (event,))
    db.execute("""CREATE TABLE IF NOT EXISTS source_coverage (
        event TEXT, source TEXT, unknown INTEGER, oldest TEXT, review_from TEXT, row_warning INTEGER,
        explanation TEXT, PRIMARY KEY(event,source))""")
    db.execute("""CREATE TABLE IF NOT EXISTS daily_reviews (
        event TEXT, candidate TEXT, completed TEXT, PRIMARY KEY(event,candidate))""")
    db.execute("DELETE FROM source_coverage WHERE event=?", (event,))
    db.execute("DELETE FROM daily_reviews WHERE event=? AND completed IS NULL", (event,))
    if data:
        cutoff = datetime.fromisoformat(data["cutoff"])
        for source in ("geeknews", "github"):
            if source not in data["coverage"] or source not in data["sources"]:
                continue
            previous = db.execute("""SELECT start,end,closed_reason FROM coverage_gaps WHERE source=?
                AND completed IS NOT NULL ORDER BY completed DESC,rowid DESC LIMIT 1""",
                                  (source,)).fetchone()
            if previous and previous[2]:
                previous = None
            unknown, oldest, lower, _ = data["coverage"][source]
            status = data["sources"][source][0]
            current = (lower, oldest if oldest and datetime.fromisoformat(oldest) >
                       datetime.fromisoformat(lower) else data["cutoff"]) if unknown else None
            if not previous and not current:
                continue
            start = min((x[0] for x in (previous, current) if x), key=datetime.fromisoformat)
            end = max((x[1] for x in (previous, current) if x), key=datetime.fromisoformat)
            search = data.get("searches", {}).get("coverage:" + source, {})
            reason = ("피드 확인" if previous and status == "ok" and oldest and
                      datetime.fromisoformat(oldest) <= datetime.fromisoformat(previous[0]) else
                      "검색 확인" if search.get("result") in ("확인", "없음") else None)
            expiry = (cutoff - BACKFILL).isoformat()
            if not reason and datetime.fromisoformat(start) < cutoff - BACKFILL:
                if datetime.fromisoformat(end) > cutoff - BACKFILL:
                    db.execute("INSERT INTO coverage_gaps VALUES (?,?,?,?,?,NULL)",
                               (event, source, start, expiry, "7일 경과"))
                    start = expiry
                else:
                    reason = "7일 경과"
            db.execute("INSERT INTO coverage_gaps VALUES (?,?,?,?,?,NULL)",
                       (event, source, start, end, reason))
        from src.review import persist
        persist(db, event, data.get("searches", {}))
        # A rejected card can be replaced. Keep exactly the current attempt.
        db.execute("DELETE FROM review_log WHERE subject=? AND source IN ('coverage:audit','coverage:queue')", (event,))
        from src import audit
        if data.get("audit_rule") == audit.RULE:
            audit.check(attempt and data["quality"]["rule"] == audit.RULE, "missing attempt")
            audit.validate_queue(db, event, data["quality"], bundle)
            persist(db, event, {"coverage:queue": dict(attempt=attempt, bundle=bundle)})
        if "quality" in data:
            persist(db, event, {"coverage:audit": data["quality"]})
        persist(db, event, {"feed:" + key: values for key, values in data.get("counts", {}).items()})
        from src.mobile import canonical
        lines = canonical(report.decode("utf-8-sig")).rpartition("## 수집 상태")[2].splitlines()
        for key, values in data.get("coverage", {}).items():
            label = "날짜 없음" if key in ("github-trending", WEEKLY) else "범위 미확인"
            note = next((line for line in lines if line.startswith(f"- {label}, {key}, ")), None)
            db.execute("INSERT INTO source_coverage VALUES (?,?,?,?,?,?,?)", (event, key, *values, note))
        db.executemany("INSERT INTO daily_reviews VALUES (?,?,NULL)",
                       [(event, key) for key in data.get("reviews", [])])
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

        if db.execute("SELECT 1 FROM sqlite_master WHERE name='daily_reviews'").fetchone():
            db.execute("""UPDATE daily_reviews SET completed=? WHERE event=? AND completed IS NULL
                          AND EXISTS (SELECT 1 FROM source_checks WHERE event=? AND completed IS NOT NULL)""",
                       (now.isoformat(), event, event))
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='coverage_gaps'").fetchone():
            db.execute("""UPDATE coverage_gaps SET completed=? WHERE event=? AND completed IS NULL
                          AND EXISTS (SELECT 1 FROM source_checks WHERE event=? AND completed IS NOT NULL)""",
                       (now.isoformat(), event, event))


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
    parser.add_argument("--inventory", type=Path)
    parser.add_argument("--compare", type=Path, help="Compare compiled card with report without sending")
    parser.add_argument("card", type=Path, nargs="?")
    parser.add_argument("snapshot", type=Path, nargs="?")
    parser.add_argument("output", type=Path, nargs="?")
    args = parser.parse_args()
    if args.cleanup:
        cleanup(json.loads(args.cleanup.read_bytes()))
        raise SystemExit(0)
    if args.compare:
        from src.review import edition
        if not args.card:
            parser.error("compiled card required")
        card = json.loads(args.card.read_bytes())
        cutoff = datetime.fromisoformat(card["collection"]["cutoff"])
        try:
            stats = edition(card, args.compare.read_text(encoding="utf-8-sig"), cutoff, datetime.now(timezone.utc))
        except (ValueError, KeyError, TypeError) as exc:
            parser.error(str(exc))
        print(json.dumps({"eligible_and_published": stats}, sort_keys=True))
        raise SystemExit(0)
    if not all((args.card, args.snapshot, args.output)):
        parser.error("card snapshot output required")
    if args.output.exists():
        parser.error("card already exists; use a new name in this private slot directory")
    card = json.loads(args.card.read_bytes())
    snapshot = json.loads(args.snapshot.read_bytes())
    card["collection"] = snapshot["collection"]
    if "discovery_tasks" in snapshot and not args.inventory:
        parser.error("supply the pre-edit inventory with --inventory")
    if args.inventory:
        if "edition_plan" in card:
            parser.error("choose one inventory")
        card["edition_plan"] = json.loads(args.inventory.read_bytes())
    if "audit" in card["collection"]:
        from src.audit import compile_review, timing
        compile_review(args.snapshot.parent, card)
        timing(args.snapshot.parent, "compiled")
    with args.output.open("x", encoding="utf8") as target:
        json.dump(card, target, ensure_ascii=False, indent=2)
