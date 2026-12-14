"""Persist internal Friday measurements in the delivery database."""
import json
from datetime import datetime, time, timedelta


def rows(db, table, query, parameters):
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
        return db.execute(query, parameters).fetchall()
    return []


def save_week(db, day, kst, utc):
    end = datetime.combine(day, time(13), kst)
    start = end - timedelta(days=7)
    # Include this Friday's scheduled 13:00 slot and exclude last Friday's.
    # Collection and urgent sends use the half-open real-time interval.
    bounds = (start.astimezone(utc).isoformat(), end.astimezone(utc).isoformat())
    scans = rows(db, "quality_scans",
                 "SELECT received, duplicates, sources FROM quality_scans WHERE at >= ? AND at < ?", bounds)
    sources = {}
    for _, _, measurement in scans:
        for source, complete in json.loads(measurement).items():
            counts = sources.setdefault(source, {"successful": 0, "attempted": 0})
            counts["attempted"] += 1
            counts["successful"] += int(complete)
    expected = []
    for offset in range(8):
        date = start.date() + timedelta(days=offset)
        for slot, hour, minute in (("0730", 7, 30), ("1300", 13, 0)):
            if start < datetime.combine(date, time(hour, minute), kst) <= end:
                expected.append(f"daily:{date.isoformat()}:{slot}")
    successes = 0
    selections = []
    for event in expected:
        receipts = db.execute(
            "SELECT count(*) FROM deliveries WHERE event=? AND revision IN ('card','report') "
            "AND status='sent' AND message_id IS NOT NULL", (event,)).fetchone()[0]
        successes += int(receipts == 2)
        selections.extend(rows(db, "quality_briefs", "SELECT selected FROM quality_briefs WHERE event=?", (event,)))
    urgent = db.execute(
        "SELECT count(*) FROM deliveries WHERE event NOT LIKE 'daily:%' "
        "AND status='sent' AND message_id IS NOT NULL AND at >= ? AND at < ?", bounds).fetchone()[0]
    verification = rows(db, "quality_verification",
                        "SELECT count(*) FROM quality_verification WHERE at >= ? AND at < ?", bounds)
    db.execute("CREATE TABLE IF NOT EXISTS weekly_quality (cutoff TEXT PRIMARY KEY, measurements TEXT NOT NULL)")
    document = {
        "start": start.isoformat(), "cutoff": end.isoformat(),
        "scans_measured": len(scans),
        "collected": sum(row[0] for row in scans) if scans else None,
        "duplicates": sum(row[1] for row in scans) if scans else None,
        "brief_selected": sum(row[0] for row in selections) if selections else None,
        "briefs_measured": len(selections), "urgent_sent": urgent,
        "source_attempts": sources,
        "original_verification_failures_recorded": verification[0][0] if verification else None,
        "scheduled_delivery": {"verified": successes, "planned": len(expected)},
    }
    db.execute("INSERT INTO weekly_quality VALUES (?, ?) ON CONFLICT(cutoff) DO NOTHING",
               (end.isoformat(), json.dumps(document, sort_keys=True)))
