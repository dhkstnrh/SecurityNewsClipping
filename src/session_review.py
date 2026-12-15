"""Record observed reviews and assess a proposed manual Orca chat change."""
import re
from datetime import datetime

DAILY_REVIEW = re.compile(r"DAILY_REVIEW (\d{4}-\d{2}-\d{2}) (0730|1300)")
CONTEXT_LIMIT = re.compile(
    r"\b(?:context_length_exceeded|context_window_exceeded|"
    r"maximum context length|input exceeds (?:the )?context window|"
    r"ran out of room in the model.s context window)\b", re.I
)


def observe(db, job, runs, now, daily):
    chat = (job.get("bot", {}).get("chat") or {}).get("sessionId")
    if not chat:
        return None
    db.execute("""CREATE TABLE IF NOT EXISTS session_reviews (
        schedule TEXT NOT NULL, chat TEXT NOT NULL, review_key TEXT NOT NULL,
        kind TEXT NOT NULL, observed TEXT NOT NULL,
        PRIMARY KEY (schedule, chat, review_key, kind))""")
    for run in runs:
        if (run.get("chatSessionId") != chat or not run.get("dispatchedAt")
                or not run.get("id") or run.get("status") == "skipped_precheck"):
            continue
        key = run["id"]
        if run.get("trigger") == "scheduled" and run.get("scheduledFor"):
            key = str(run["scheduledFor"])
        output = run.get("outputSnapshot") or {}
        lines = (output.get("content") or "").strip().splitlines()
        kind = None
        if run.get("status") == "failed" and CONTEXT_LIMIT.search(run.get("error") or ""):
            kind = "context_limit"
        elif run.get("status") == "completed" and lines and not output.get("truncated"):
            match = DAILY_REVIEW.fullmatch(lines[0]) if daily else None
            if match:
                try:
                    date = datetime.fromisoformat(match[1]).date()
                except ValueError:
                    continue
                if run.get("trigger") == "scheduled" and run.get("scheduledFor"):
                    scheduled = datetime.fromtimestamp(run["scheduledFor"] / 1000, now.tzinfo)
                    if (scheduled.date(), scheduled.strftime("%H%M")) != (date, match[2]):
                        continue
                key = f"{date}:{match[2]}"
                kind = "review"
            elif not daily and lines[0] in {
                "URGENT_RESULT sent", "URGENT_RESULT quiet", "URGENT_RESULT deferred",
                "URGENT_RESULT sent_deferred", "URGENT_RESULT partial_failure", "URGENT_RESULT failed",
            }:
                kind = "review"
        if kind:
            db.execute("INSERT OR IGNORE INTO session_reviews VALUES (?, ?, ?, ?, ?)",
                       (job["id"], chat, key, kind, now.isoformat()))
    counts = dict(db.execute(
        "SELECT kind, count(*) FROM session_reviews WHERE schedule=? AND chat=? GROUP BY kind",
        (job["id"], chat)))
    reviews = counts.get("review", 0)
    failures = counts.get("context_limit", 0)
    return {"schedule": job["id"], "chat": chat, "reviews": reviews,
            "context_limits": failures, "replacement_recommended": reviews >= 60 or failures >= 2}
