"""Read the public feeds for one briefing slot without opening the urgent queue."""

import argparse
import re
import json
import sys
import tempfile
import shutil
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path

from urgent_collector import FEEDS, KST, UTC, MAX_ITEMS, scan_feeds
from src.audit import revised_at
from src.editorial import briefing_window
from src.trends import WEEKLY
from src.review import SITES, required, discovery_tasks
from src.checkpoints import prior_checks, BACKFILL, OVERLAP

OUTPUT_BYTES = 2 * 1024 * 1024
DATE_ONLY = {"kisa-reports": KST, "cisa-kev": UTC, "kisa": KST, "pipc": KST}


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


def recent_mix(path, cutoff):
    """Count each canonical daily issue once, excluding digests and incomplete editions."""
    counts = {"security": 0, "it": 0, "unclassified": 0}
    if not path.exists():
        return counts
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as reader:
        tables = {row[0] for row in reader.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"deliveries", "editorial_events"} <= tables:
            return counts
        classified = "editorial_assessments" in tables
        data = "a.data" if classified else "NULL"
        join = ("LEFT JOIN editorial_assessments a USING(delivery,step,event)" if classified else "")
        bounds = tuple(t.strftime("daily:%Y-%m-%d:%H%M") for t in (cutoff - timedelta(days=7), cutoff))
        rows = reader.execute(f"""SELECT e.event, {data} FROM editorial_events e {join}
            WHERE e.delivery > ? AND e.delivery <= ? AND e.step='card' AND e.mode <> 'digest'
            AND e.delivery IN (SELECT event FROM deliveries WHERE revision IN ('card','report')
                AND status='sent' AND message_id IS NOT NULL GROUP BY event HAVING count(*)=2)""", bounds)
        topics = {}
        for event, raw in rows:
            topic = json.loads(raw or "{}").get("topic", "unclassified")
            if topic == "security" or topics.get(event, "unclassified") == "unclassified":
                topics[event] = topic
        for topic in topics.values():
            counts[topic] += 1
    return counts


SEARCH_SITES = SITES.copy()


def search_tasks(sources, start, end):
    sites = required({key: [row["status"]] for key, row in sources.items()})
    return [{"outlet": name, "query": f"site:{domain} (보안 OR AI OR 클라우드 OR security OR release) "
             f"after:{(start.astimezone(KST).date() - timedelta(days=1))} "
             f"before:{(end.astimezone(KST).date() + timedelta(days=1))}"}
            for name, domain in sites.items()]


def write_pages(articles, *, cutoff=None):
    """Return a manifest only when the entire private snapshot has been written."""
    directory = Path(tempfile.mkdtemp(prefix="brief-pages-"))
    pages = []
    try:
        for offset in range(0, len(articles), MAX_ITEMS):
            rows = articles[offset:offset + MAX_ITEMS]
            path = directory / f"page-{len(pages) + 1:04d}.json"
            payload = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()
            if len(payload) > OUTPUT_BYTES:
                raise ValueError("page exceeds output budget")
            with path.open("xb") as stream:
                stream.write(payload)
            index = path.with_suffix(".jsonl")
            keys = ("source", "title", "url", "eligible_at", "window_status")
            with index.open("x", encoding="utf8") as stream:
                for pos, row in enumerate(rows):
                    stream.write(json.dumps([pos, *(row.get(key) for key in keys)], ensure_ascii=False) + "\n")
            revised, versions = [], {}
            for i, row in enumerate(rows):
                end = cutoff or (datetime.fromisoformat(row["eligible_at"]) if row.get("eligible_at") else None)
                if end and revised_at(row, end):
                    revised.append(i)
                if (end and row.get("source") == "github" and row.get("id") and row.get("updated")
                        and datetime.fromisoformat(row["updated"]) <= end):
                    versions[str(i)] = row["id"]
            pages.append({"file": str(path), "index": str(index), "count": len(rows),
                          "revised": revised, "github_versions": versions})
        if not pages:
            directory.rmdir()
        return pages
    except Exception:
        shutil.rmtree(directory)
        raise


def patch_reviews(path, cutoff, articles):
    """Revisit held notices on subsequent editions, within the original seven-day window."""
    import hashlib
    tasks = {}
    def key_for(url):
        return "patch:" + hashlib.sha256(url.encode()).hexdigest()[:20]

    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='review_log'").fetchone():
                if db.execute("SELECT 1 FROM sqlite_master WHERE name='candidates'").fetchone():
                    bounds = [(cutoff - BACKFILL).astimezone(UTC).isoformat(), cutoff.astimezone(UTC).isoformat()]
                    for raw, evidence, stamp in db.execute("""SELECT c.content,r.evidence,c.observed
                            FROM candidates c JOIN review_log r ON c.id=r.subject
                            WHERE c.disposition='rejected' AND c.observed>? AND c.observed<=?
                            AND r.source='rejected'""", bounds):
                        if json.loads(evidence).get("grade") in ("High", "Critical"):
                            item = json.loads(raw)
                            if item.get("source") == "boannews" and item["url"].lower().endswith("/articleview.html"):
                                continue  # ambiguous legacy links remain separate in the audit index
                            tasks[key_for(item["url"])] = {"title": item["title"], "url": item["url"],
                                                           "first": stamp}
                lower, upper = [d.strftime("daily:%Y-%m-%d:%H%M") for d in (cutoff - BACKFILL, cutoff)]
                for key, raw in db.execute("""SELECT source,evidence FROM review_log
                        WHERE subject > ? AND subject < ? AND source LIKE 'patch:%'
                        ORDER BY subject,rowid""", (lower, upper)):
                    prior = json.loads(raw)
                    if "notice" not in prior:
                        continue
                    tasks.pop(key, None)
                    unseen = (prior["decision"] == "제외" and prior.get("prior") in ("없음", "미확인")
                              and (prior.get("grade") in ("High", "Critical") or
                                   prior.get("reason", "").startswith(("범위외, ", "대체, ", "범위외 · ", "대체 · "))))
                    if (unseen or prior["decision"] == "보류") and datetime.fromisoformat(
                            prior["notice"]["first"]) > cutoff - BACKFILL:
                        tasks[key] = prior["notice"]
    for item in articles:
        url = item["url"]
        if item["source"] in ("kisa", "php", "nodejs", "project-zero", "xint", "theori") or (item["source"] == "asec" and
                re.search(r"보안\s*업데이트|보안\s*패치", item["title"])):
            key = key_for(url)
            tasks.setdefault(key, {"title": item["title"], "url": url, "first": cutoff.isoformat()})
    return tasks


def alert_recap(path, start, end):
    """Read verified alerts only. Never create a second delivery or editorial event."""
    if not path.is_file():
        return []
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not {"deliveries", "editorial_events"} <= {x[0] for x in db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}:
            return []
        return [dict(event=event, at=at, summary=summary, kev=revision.startswith("kev-"))
                for event, revision, at, summary in db.execute("""
                    SELECT e.event,d.revision,d.at,e.summary FROM deliveries d JOIN editorial_events e
                    ON e.delivery=d.event AND e.step=d.revision
                    WHERE d.status='sent' AND d.message_id IS NOT NULL AND d.event NOT LIKE 'daily:%'
                    AND julianday(d.at)>julianday(?) AND julianday(d.at)<=julianday(?) ORDER BY d.at""",
                    (start.isoformat(), end.isoformat()))]


def coverage_tasks(sources, end, gaps=None):
    tasks = {}
    for key in ("github", "geeknews", "github-trending", WEEKLY):
        row = sources.get(key)
        if not row or not row["coverage_unknown"] and not (gaps and key in gaps):
            continue
        reason = row["limit"] or row["error"] or (row["status"] if row["status"] != "ok"
                  else "ranking_without_date" if key.startswith("github-trending") else "window_not_proven")
        if key == "geeknews":
            action = "https://news.hada.io/new 최신글과 site:news.hada.io/topic 검색 대조. 상대시간은 원문 확인, 차단 시 중단"
        elif key == "github":
            action = "https://github.com/advisories 검색에서 업데이트 시각과 최초 발표, 패치 구분"
        else:
            action = "순위 관측만 가능. 직전 목록과 함께 공식 Releases published_at 또는 변경 공지에서 변경 시각 확인"
        tasks[key] = dict(start=row["review_from"], end=end.isoformat(), oldest=row["oldest"],
                          observed=row["checked_at"], reason=reason, action=action)
        if gaps and key in gaps:
            tasks[key]["이전 공백"] = gaps[key]
    return tasks


def collect(path, day, slot, now, *, weekly=False, pages=False):
    if slot == "manual":
        end = now.astimezone(KST).replace(second=0, microsecond=0)
        if end.date() != day or not pages:
            raise ValueError("manual requires today's date and --pages")
        window = {"start": end.replace(hour=0, minute=0).isoformat(),
                  "cutoff": end.isoformat(), "window_basis": "manual"}
    else:
        window = briefing_window(path, day, slot, include_basis=True)
    cutoff = datetime.fromisoformat(window["cutoff"])
    start = datetime.fromisoformat(window["start"]) if window["start"] else cutoff - timedelta(hours=24)
    if now < cutoff:
        raise ValueError("collection before cutoff")
    end = cutoff
    counts = {"display_limit": 0, "age_limit": 0}
    gaps = {}
    checks, review = prior_checks(path, cutoff, counts=counts, gaps=gaps)

    def floor(source):
        overlap = timedelta(days=1) if source in {"kakao-tech", "gcp"} else OVERLAP
        if source in ("php", "nodejs") and source not in checks:
            return min(start, end - BACKFILL)
        if not checks and window["window_basis"] == "24h_fallback":
            return start
        return min(start, max(end - BACKFILL, min(start, checks.get(source, start)) - overlap))
    if end <= start:
        raise ValueError("collection window has not started")
    sources, articles = {}, []
    seen_urls = set()
    for source, (batch, stats) in scan_feeds(now, daily=True, weekly=weekly, github_since=floor("github")).items():
        latest = stats.get("latest")
        status = "failed" if batch is None else "partial" if stats.get("partial") else "ok"
        oldest = None
        lower = floor(source)
        selected = {}
        duplicates = 0
        for item in batch or ():
            if source in ("github-trending", WEEKLY):
                key = item["url"].casefold()
                if key in seen_urls or key in selected:
                    duplicates += 1
                    continue
                selected[key] = {**item, "window_status": "verify_release_date", "eligible_at": None}
                continue
            timestamps = [datetime.fromisoformat(item[field]) for field in ("published", "updated") if item[field]]
            if timestamps:
                oldest = min(oldest or max(timestamps), max(timestamps))
            eligible = [(stamp, value if stamp > start or source in DATE_ONLY else "late_overlap_verify") for stamp in timestamps
                        if (value := window_status(source, stamp, lower, end))
                        in {"in_window", "date_overlap_verify"}]
            if eligible:
                stamp, discovery = max(eligible)
                key = item["url"]
                if key in seen_urls:
                    duplicates += 1
                    continue
                if key in selected:
                    duplicates += 1
                if key not in selected or stamp.isoformat() > selected[key]["eligible_at"]:
                    selected[key] = {**item, "window_status": discovery, "eligible_at": stamp.isoformat()}
        ordered = sorted(selected.values(), key=lambda row: (row["eligible_at"] or "", row["url"]), reverse=True)
        seen_urls.update(item["url"] for item in ordered)
        articles.extend(ordered)
        sources[source] = {
            "status": status,
            "checked_at": stats.get("checked_at", datetime.now(UTC).isoformat()),
            "oldest": oldest.isoformat() if oldest else None,
            "review_from": lower.isoformat(),
            "backfill_limited": checks.get(source, start) < lower,
            "coverage_unknown": status != "ok" or not oldest or oldest > lower or checks.get(source, start) < lower,
            "attempts": stats.get("attempts"), "archive_rewrites": stats.get("archive_rewrites", 0),
            "row_warning": source not in {"cert-eu", "oracle"} and bool(stats.get("row_warning"))
                           and status == "partial" and not stats.get("limit")
                           and not stats.get("error"),
            "limit": stats.get("limit"), "near_limit": stats.get("near_limit", False),
            "order_steps": {k: stats.get(k, 0) for k in ("asc", "desc", "ties")} if source == "msrc" else None,
            "bytes": stats.get("bytes"), "api_pages": stats.get("pages"),
            "error": stats.get("error"),
            "http": stats.get("http"),
            "elapsed_ms": stats.get("elapsed_ms"),
            "latest": latest["utc"] if latest else None,
            "freshness": (window_status(source, datetime.fromisoformat(latest["utc"]), start, end)
                          if status != "failed" and latest else "unknown"),
            "parsed": stats.get("parsed", 0),
            "duplicates": duplicates,
            "selected": len(selected),
            "omitted": 0,
            "parse_partial": stats.get("partial", 0),
        }
    articles.sort(key=lambda item: (item["source"] in FEEDS, item.get("category") not in {"discovery", "it"},
                                    item["eligible_at"] or "", item["url"]), reverse=True)
    result = {"start": start.isoformat(), "cutoff": cutoff.isoformat(), "observed_at": now.isoformat(),
              "effective_end": end.isoformat(), "window_basis": window["window_basis"],
              "recent_7d_unique": recent_mix(path, cutoff), "sources": sources,
              "search_tasks": search_tasks(sources, start, end), "eligible_count": len(articles)}
    result["collection"] = {"start": start.isoformat(), "cutoff": cutoff.isoformat(),
                            "sources": {key: [row["status"], row["checked_at"]] for key, row in sources.items()}}
    result["discovery_tasks"] = discovery_tasks(start, end)
    result["coverage_tasks"] = coverage_tasks(sources, end, gaps)
    data = result["collection"]
    if slot == "manual":
        data["manual"] = True
    if slot != "manual":
        result["alert_recap"] = alert_recap(path, start, cutoff)
    data["patch_reviews"] = patch_reviews(path, cutoff, articles +
                                          [row for row in review[:500] if row.get("source") == "kisa"])
    data["coverage"] = {key: [row["coverage_unknown"], row["oldest"], row["review_from"], row["row_warning"]]
                        for key, row in sources.items()}
    data["counts"] = {key: [row["parsed"], row["duplicates"], row["selected"], row["latest"]]
                      for key, row in sources.items()}
    data["reviews"] = [item["id"] for item in review[:500]]
    result["review_queue"] = [{"title": r["title"], "url": r["url"]} for r in review[:50]]
    result["review_limits"] = counts
    result["review_waiting"] = max(0, len(review) - 500)
    review = review[:500]
    result["review_count"] = len(review)
    if pages and review:
        result["review_pages"] = write_pages([dict(r, window_status="daily_review", eligible_at=None) for r in review], cutoff=cutoff)
    if pages:
        result["pages"] = write_pages(articles, cutoff=cutoff)
        return result
    bounded, remaining = [], OUTPUT_BYTES - 32768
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
    if len(bounded) < len(articles):
        result["warning"] = "Output truncated. Collect with --pages for the complete snapshot."
    result["articles"] = bounded
    for key, row in sources.items():
        data["sources"][key][0] = row["status"]
        if row["omitted"]:
            data["coverage"][key][0] = True
            data["coverage"][key][3] = False
    return result


def main():
    from urgent_collector import STATE

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=STATE)
    parser.add_argument("--snapshot", type=Path, help="Write metadata for the card to a new private file")
    parser.add_argument("--pages", action="store_true", help="Write private JSON pages and print their manifest")
    parser.add_argument("--weekly", action="store_true", help="Also inspect GitHub Trending weekly")
    parser.add_argument("date", type=date.fromisoformat)
    parser.add_argument("slot", choices=["0730", "1300", "manual"])
    args = parser.parse_args()
    from contextlib import nullcontext
    from src.checkpoints import cleanup
    result = None
    try:
        if args.snapshot:
            args.snapshot.parent.mkdir(parents=True, exist_ok=True)
        with (args.snapshot.open("x", encoding="utf8") if args.snapshot else nullcontext()) as stream:
            result = collect(args.state, args.date, args.slot, datetime.now(UTC), weekly=args.weekly, pages=args.pages)
            if stream:
                if args.pages:
                    from src.audit import begin
                    begin(args.snapshot.parent, result, args.state)
                json.dump(result, stream, ensure_ascii=False)
    except FileExistsError:
        parser.error("snapshot already exists; choose a fresh private slot directory")
    except (ValueError, OSError) as error:
        if result:
            cleanup(result)
        parser.error(str(error))
    print(json.dumps(result, ensure_ascii=True))
    return 2 if any(row["status"] != "ok" for row in result["sources"].values()) else 0


if __name__ == "__main__":
    sys.exit(main())
