"""Read the public feeds for one briefing slot without opening the urgent queue."""

import argparse
import json
import sys
from datetime import date, datetime, timedelta
from pathlib import Path

from urgent_collector import KST, UTC, MAX_ITEMS, scan_feeds
from src.editorial import briefing_window

OUTPUT_BYTES = 2 * 1024 * 1024
DATE_ONLY = {"cisa-kev": UTC, "kisa": KST, "pipc": KST}


def window_status(source, stamp, start, end):
    if source in DATE_ONLY:
        zone = DATE_ONLY[source]
        day_start = stamp.astimezone(zone).replace(hour=0, minute=0, second=0, microsecond=0)
        if day_start > end:
            return "after_window"
        if day_start + timedelta(days=1) <= start:
            return "older_than_window"
        return "date_overlap_verify"
    if stamp > end:
        return "after_window"
    return "in_window" if stamp > start else "older_than_window"


def collect(path, day, slot, now):
    window = briefing_window(path, day, slot, include_basis=True)
    cutoff = datetime.fromisoformat(window["cutoff"])
    start = datetime.fromisoformat(window["start"]) if window["start"] else cutoff - timedelta(hours=24)
    end = min(now, cutoff)
    if end <= start:
        raise ValueError("collection window has not started")
    sources, articles = {}, []
    for source, (batch, stats) in scan_feeds(now, daily=True).items():
        latest = stats.get("latest")
        status = "failed" if batch is None else "partial" if stats.get("partial") else "ok"
        selected = {}
        for item in batch or ():
            timestamps = [datetime.fromisoformat(item[field]) for field in ("published", "updated") if item[field]]
            eligible = [(stamp, value) for stamp in timestamps
                        if (value := window_status(source, stamp, start, end))
                        in {"in_window", "date_overlap_verify"}]
            if eligible:
                stamp, discovery = max(eligible)
                key = item["url"]
                if key not in selected or stamp.isoformat() > selected[key]["eligible_at"]:
                    selected[key] = {**item, "window_status": discovery, "eligible_at": stamp.isoformat()}
        ordered = sorted(selected.values(), key=lambda row: (row["eligible_at"], row["url"]), reverse=True)
        if len(ordered) > MAX_ITEMS:
            status = "partial"
        articles.extend(ordered[:MAX_ITEMS])
        sources[source] = {
            "status": status,
            "error": stats.get("error"),
            "http": stats.get("http"),
            "latest": latest["utc"] if latest else None,
            "freshness": (window_status(source, datetime.fromisoformat(latest["utc"]), start, end)
                          if status != "failed" and latest else "unknown"),
            "parsed": stats.get("parsed", 0),
            "selected": min(len(selected), MAX_ITEMS),
            "omitted": max(0, len(selected) - MAX_ITEMS),
        }
    articles.sort(key=lambda item: (item["eligible_at"], item["url"]), reverse=True)
    bounded, remaining = [], OUTPUT_BYTES - 16384
    for item in articles:
        size = len(json.dumps(item)) + 2
        if size <= remaining:
            bounded.append(item)
            remaining -= size
        else:
            row = sources[item["source"]]
            row["status"] = "partial"
            row["omitted"] += 1
            row["selected"] -= 1
    return {"start": start.isoformat(), "cutoff": cutoff.isoformat(), "observed_at": now.isoformat(),
            "effective_end": end.isoformat(), "window_basis": window["window_basis"],
            "sources": sources, "articles": bounded}


def main():
    from urgent_collector import STATE

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=STATE)
    parser.add_argument("date", type=date.fromisoformat)
    parser.add_argument("slot", choices=["0730", "1300"])
    args = parser.parse_args()
    try:
        result = collect(args.state, args.date, args.slot, datetime.now(UTC))
    except ValueError as error:
        parser.error(str(error))
    print(json.dumps(result))
    return 2 if any(row["status"] != "ok" for row in result["sources"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
