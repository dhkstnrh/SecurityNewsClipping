"""Inspect the two local Orca schedules without triggering any external delivery."""
import argparse
import json
import os
import re
import sqlite3
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

from urgent_collector import KST, STATE, connect
from urgent_discord import brief_event, brief_gate, read_deliveries

SCHEDULES = {
    "일간 보안 브리핑 · 디스코드": (7 * 60 + 30, 13 * 60),
    "중대 침해·취약점 속보": tuple(hour * 60 for hour in (2, 6, 10, 14, 18, 22)),
}
URGENT_RESULTS = {
    "sent": ("sent", True), "quiet": ("quiet", False),
    "deferred": ("deferred", False), "sent_deferred": ("sent_deferred", True),
    "partial_failure": ("partial_failure", None), "failed": ("failed", False),
}


def orca(*args, executable=None):
    executable = executable or os.environ.get("ORCA_CLI_COMMAND") or (
        "orca" if sys.platform == "win32" else "orca-ide")
    result = subprocess.run([executable, "automations", *args, "--environment", "local", "--json"],
                            capture_output=True, timeout=18, check=True)
    document = json.loads(result.stdout.decode("utf-8-sig"))
    if not document.get("ok"):
        raise ValueError("Orca query failed")
    return document["result"]


def expected_slot(now, minutes):
    deadline = now - timedelta(minutes=45)
    midnight = deadline.replace(hour=0, minute=0, second=0, microsecond=0)
    return max(instant for offset in (-1, 0) for minute in minutes
               if (instant := midnight + timedelta(days=offset, minutes=minute)) <= deadline)


def run_state(runs, now, minutes):
    return slot_state(runs, expected_slot(now, minutes))


def slot_state(runs, slot, *, daily_state=None, urgent_state=None):
    expected = int(slot.timestamp() * 1000)
    quiet_slot = daily_state is not None and slot.strftime("%H%M") in {"0700", "1330"}
    candidates = [row for row in runs if row.get("trigger") == "scheduled"
                  and abs((row.get("scheduledFor") or 0) - expected) <= 60_000]
    if not candidates:
        return "quiet" if quiet_slot else "missing"
    row = max(candidates, key=lambda run: run.get("runNumber", 0))
    if re.search(r"not signed in|login required|authentication failed|unauthenticated",
                 str(row.get("error") or ""), re.I):
        return "login_failed"
    if re.search(r"active writer|already.*(?:running|locked)|conversation.*locked",
                 str(row.get("error") or ""), re.I):
        return "locked"
    started = row.get("startedAt") or row.get("dispatchedAt")
    if started and started >= expected + 30 * 60_000:
        return "delayed"
    status = row.get("status")
    if quiet_slot:
        if status == "skipped_precheck" and (row.get("precheckResult") or {}).get("exitCode") == 1:
            return "quiet"
        return "unexpected_quiet_slot_run"
    if daily_state is not None and status in {"completed", "skipped_precheck"}:
        receipts = {item["revision"]: item for item in read_deliveries(
            daily_state, brief_event(slot.date(), slot.strftime("%H%M")))}
        if any(item["status"] == "pending" for item in receipts.values()):
            return "ledger_pending"
        if all(receipts.get(step, {}).get("status") == "sent" and receipts[step]["message_id"]
               for step in ("card", "report")):
            return "ok"
        if status == "completed" or (row.get("precheckResult") or {}).get("exitCode") == 1:
            return "ledger_missing"
    if status == "completed":
        if urgent_state is not None:
            captured = row.get("outputSnapshot") or {}
            content = str(captured.get("content") or "").strip()
            if captured.get("truncated"):
                return "completion_unverified"
            lines = content.splitlines()
            result = None
            if lines and lines[0].startswith("URGENT_RESULT "):
                result = URGENT_RESULTS.get(lines.pop(0).split(" ", 1)[1])
                if result is None or (result[1] is not None and result[1] != bool(lines)):
                    return "completion_unverified"
                if not lines:
                    return result[0]
            receipt_pattern = re.compile(r"DISCORD_RECEIPT ([\w.:-]{1,160}) ([\w.:-]{1,160})", re.ASCII)
            matches = [receipt_pattern.fullmatch(line) for line in lines]
            if 0 < len(matches) <= 25 and all(matches):
                states = set()
                for match in matches:
                    event, revision = match.groups()
                    items = read_deliveries(urgent_state, event, revision=revision)
                    if items and items[0]["status"] == "sent" and items[0]["message_id"]:
                        states.add("ok")
                    else:
                        states.add("ledger_pending" if items and items[0]["status"] == "pending" else "ledger_missing")
                return next((status for status in ("ledger_pending", "ledger_missing") if status in states),
                            result[0] if result else "ok")
            return "quiet" if content in {"NO_REPLY", "DISCORD_NO_ALERT"} else "completion_unverified"
        return "ok"
    if status == "skipped_precheck":
        code = (row.get("precheckResult") or {}).get("exitCode")
        if urgent_state is not None and code in {2, 3}:
            return "source_failure" if code == 2 else "source_partial"
        return {1: "quiet", 2: "precheck_failure", 3: "precheck_attention"}.get(code, "precheck_error")
    return status or "unknown"


def snapshot(now, state=STATE, executable=None):
    def query(*args):
        return orca(*args, executable=executable) if executable else orca(*args)

    jobs = query("list")["automations"]

    def check(name):
        matches = [job for job in jobs if job["name"] == name]
        if len(matches) != 1:
            return "missing_schedule" if not matches else "ambiguous_schedule"
        job = matches[0]
        if not job["enabled"]:
            return "disabled"
        try:
            runs = query("runs", "--id", job["id"], "--limit", "100")["runs"]
            latest = expected_slot(now, SCHEDULES[name])
            midnight = latest.replace(hour=0, minute=0, second=0, microsecond=0)
            daily_state = state if SCHEDULES[name] == (450, 780) else None
            minutes = (420, 450, 780, 810) if daily_state is not None else SCHEDULES[name]
            slots = [midnight + timedelta(days=offset, minutes=minute)
                     for offset in range(-7, 1) for minute in minutes]
            # A saturated run page cannot establish absence before its oldest record.
            oldest = min((row.get("scheduledFor") or 0 for row in runs), default=0) if len(runs) >= 100 else 0
            oldest = max(oldest, job.get("createdAt") or 0)
            return {slot.isoformat(): slot_state(runs, slot, daily_state=daily_state,
                                                 urgent_state=state if daily_state is None else None)
                    for slot in slots
                    if latest - timedelta(days=7) < slot <= now - timedelta(minutes=45)
                    and slot.timestamp() * 1000 >= oldest}
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            return "orca_unavailable"

    with ThreadPoolExecutor(max_workers=2) as pool:
        return dict(zip(SCHEDULES, pool.map(check, SCHEDULES)))


def transitions(db, states, now):
    db.execute("""CREATE TABLE IF NOT EXISTS schedule_health (
        name TEXT PRIMARY KEY, status TEXT NOT NULL, checked TEXT NOT NULL)""")
    with db:
        db.execute("BEGIN IMMEDIATE")
        changes = {}
        for name, status in states.items():
            old = db.execute("SELECT status FROM schedule_health WHERE name = ?", (name,)).fetchone()
            if (old and old[0] != status) or (not old and status not in {"ok", "quiet", "sent"}):
                changes[name] = status
            db.execute("INSERT OR REPLACE INTO schedule_health VALUES (?, ?, ?)",
                       (name, status, now.isoformat()))
    return changes


def persist_snapshot(db, states, now):
    db.execute("""CREATE TABLE IF NOT EXISTS schedule_slots (
        name TEXT, slot TEXT, status TEXT NOT NULL, first_issue TEXT, checked TEXT NOT NULL,
        PRIMARY KEY(name, slot))""")
    slots = {}
    for name, value in states.items():
        if not isinstance(value, dict):
            slots[name] = value
            continue
        for slot, status in value.items():
            slots[f"{name} {slot}"] = status
            with db:
                db.execute("""INSERT INTO schedule_slots VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(name, slot) DO UPDATE SET status = excluded.status,
                    first_issue = coalesce(schedule_slots.first_issue, excluded.first_issue),
                    checked = excluded.checked""",
                           (name, slot, status, None if status in {"ok", "quiet", "sent"} else status, now.isoformat()))
    changed = transitions(db, slots, now)
    with db:
        db.execute("DELETE FROM schedule_slots WHERE slot < ?", ((now - timedelta(days=30)).isoformat(),))
        db.execute("DELETE FROM schedule_health WHERE checked < ?", ((now - timedelta(days=30)).isoformat(),))
    return changed


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, default=STATE)
    parser.add_argument("--gate", action="store_true")
    parser.add_argument("--scheduled-at", type=datetime.fromisoformat)
    parser.add_argument("--probe", action="store_true")
    parser.add_argument("--orca-cli", help="Absolute Orca executable for scheduler shells with a different PATH")
    parser.add_argument("--recorded", action="store_true", help="Read recent persisted slot observations")
    args = parser.parse_args()
    if args.scheduled_at is not None and (not args.gate or args.scheduled_at.tzinfo is None):
        parser.error("--scheduled-at requires --gate and a timezone offset")
    if args.recorded:
        rows = []
        if args.state.exists():
            from contextlib import closing
            with closing(sqlite3.connect(args.state.resolve().as_uri() + "?mode=ro", uri=True)) as reader:
                reader.row_factory = sqlite3.Row
                if reader.execute("SELECT 1 FROM sqlite_master WHERE name = 'schedule_slots'").fetchone():
                    rows = [dict(row) for row in reader.execute(
                        "SELECT * FROM schedule_slots ORDER BY slot DESC LIMIT 100")]
        print(json.dumps(rows))
        return 0
    now = datetime.now(KST)
    try:
        states = snapshot(now, args.state, args.orca_cli)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError):
        states = dict.fromkeys(SCHEDULES, "orca_unavailable")
    if args.probe:
        print(json.dumps(states))
    else:
        try:
            with connect(args.state) as db:
                changes = persist_snapshot(db, states, now)
            if changes:
                print(json.dumps({"schedule_changes": changes}), file=sys.stderr)
        except (OSError, sqlite3.Error):
            print("local schedule health unavailable", file=sys.stderr)
    scheduled = args.scheduled_at.astimezone(KST) if args.scheduled_at else None
    if not args.gate:
        return 0
    try:
        return brief_gate(args.state, datetime.now(KST), scheduled)
    except (OSError, sqlite3.Error):
        print("briefing ledger unavailable", file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(main())
