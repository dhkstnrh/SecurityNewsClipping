"""Inspect a manual change of the destination chat of one briefing schedule."""
import argparse
import json
import sqlite3
import subprocess
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path

from schedule_health import SCHEDULES, orca
from urgent_collector import KST, STATE, UTC


def ledger_blockers(db, now):
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    issues = []
    if "deliveries" in tables and db.execute(
        "SELECT 1 FROM deliveries WHERE status='pending' LIMIT 1"
    ).fetchone():
        issues.append("unconfirmed_delivery")
    if {"deliveries", "briefing_payloads"} <= tables and db.execute(
        """SELECT 1 FROM briefing_payloads p JOIN deliveries c
           ON c.event=p.event AND c.revision='card' AND c.status='sent'
           WHERE NOT EXISTS (SELECT 1 FROM deliveries r WHERE r.event=p.event AND r.revision='report'
                             AND ((r.status='sent' AND r.message_id IS NOT NULL) OR r.status='abandoned_unverified')) LIMIT 1"""
    ).fetchone():
        issues.append("unfinished_brief")
    if {"candidates", "review_attempts"} <= tables and db.execute(
        """SELECT 1 FROM review_attempts a JOIN candidates c ON a.candidate_id=c.id
           WHERE c.disposition IS NULL AND a.claim_token <> '' AND a.available_at > ? LIMIT 1""",
        (now.astimezone(UTC).isoformat(),),
    ).fetchone():
        issues.append("active_claim")
    return issues


def check(db, jobs, chats, bot_id, schedule_id, current, proposed, runs, now):
    job = next((item for item in jobs if item["id"] == schedule_id), {})
    bot = job.get("bot") or {}
    if (job.get("name") not in SCHEDULES or bot.get("botId") != bot_id
            or job.get("executionTargetType") != "local" or bot.get("resultsTo") != "none"
            or bot.get("runsIn") != "chat" or (bot.get("chat") or {}).get("sessionId") != current):
        return {"issues": ["unexpected_schedule_or_target"]}
    owned = {chat["id"] for chat in chats if not chat.get("closed") and not chat.get("home")}
    issues = ledger_blockers(db, now)
    if current == proposed or not {current, proposed} <= owned:
        issues.append("chat_not_distinct_open_and_owned")
    if any(((other.get("bot") or {}).get("chat") or {}).get("sessionId") in {current, proposed}
           for other in jobs if other["id"] != schedule_id):
        issues.append("chat_shared_with_another_schedule")
    terminal = {"completed", "failed", "cancelled", "canceled", "skipped_precheck", "skipped", "interrupted"}
    if any(run.get("status") not in terminal for run in runs):
        issues.append("active_or_unknown_run")
    if job.get("enabled") and (job.get("nextRunAt") or 0) <= (now + timedelta(minutes=30)).timestamp() * 1000:
        issues.append("next_run_too_close_or_unknown")
    tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    warnings = []
    if "deliveries" in tables and db.execute(
            "SELECT 1 FROM deliveries WHERE status='abandoned_unverified' LIMIT 1").fetchone():
        warnings.append("ledger_unverified")
    counts = {}
    if "session_reviews" in tables:
        counts = dict(db.execute(
            "SELECT kind, count(*) FROM session_reviews WHERE schedule=? AND chat=? GROUP BY kind",
            (schedule_id, current)))
    reviews = counts.get("review", 0)
    failures = counts.get("context_limit", 0)
    if reviews < 60 and failures < 2:
        issues.append("replacement_threshold_not_met")
    return {"schedule": schedule_id, "current": current, "proposed": proposed,
            "reviews": reviews, "context_limits": failures, "issues": issues, "warnings": warnings,
            "operator_must_verify": ["both_writers_idle", "new_chat_exclusively_dedicated",
                                     "only_one_operator", "last_two_receipts_reviewed"]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=STATE)
    parser.add_argument("--orca-cli")
    parser.add_argument("--bot", required=True)
    parser.add_argument("--schedule", required=True)
    parser.add_argument("--current", required=True)
    parser.add_argument("--proposed", required=True)
    args = parser.parse_args()
    try:
        bots = orca("list", group="bot", executable=args.orca_cli)["bots"]
        bot_id, = [bot["id"] for bot in bots if bot["name"] == args.bot]
        chats = orca("chats", "--bot", args.bot, group="bot", executable=args.orca_cli)["chats"]
        runs = orca("runs", "--id", args.schedule, "--limit", "100", executable=args.orca_cli)["runs"]
        jobs = orca("list", executable=args.orca_cli)["automations"]
        with closing(sqlite3.connect(args.state.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            result = check(db, jobs, chats, bot_id, args.schedule, args.current, args.proposed, runs,
                           datetime.now(KST))
    except (OSError, ValueError, KeyError, sqlite3.Error, subprocess.SubprocessError) as error:
        result = {"issues": [f"verification_unavailable:{type(error).__name__}"]}
    print(json.dumps(result))
    return 2 if result["issues"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
