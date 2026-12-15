"""Collect public feeds and preview candidates, or deliver a reviewed briefing."""

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory

import urgent_collector as collector


def scan(preview):
    now = datetime.now(collector.UTC)
    results = collector.scan_feeds(now)
    with TemporaryDirectory(prefix="security-news-") as directory:
        with closing(collector.connect(Path(directory) / "preview.sqlite3")) as db:
            count = collector.collect(db, (batch for batch, _ in results.values()), now)
            candidates = db.execute(
                "SELECT content FROM candidates ORDER BY observed DESC, id LIMIT 3"
            ).fetchall() if preview else []
    issues = [
        f"{source} ({stats.get('error') or 'partial'})"
        for source, (batch, stats) in results.items() if batch is None or stats.get("partial")
    ]
    print(f"Live scan | Sources OK: {len(results) - len(issues)}/{len(results)} | Candidates: {count}")
    if issues:
        print("Source issues: " + ", ".join(issues))
    if preview:
        print("Preview | Unreviewed feed metadata")
        for (content,) in candidates:
            item = json.loads(content)
            title = "".join(character for character in item["title"] if character.isprintable())
            timestamp = max(filter(None, (item["published"], item["updated"])))
            print(f"- {timestamp} [{item['source']}] {title[:140]}")
    return 2 if issues else 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument("--scan", action="store_true", help="Scan live feeds and print counts")
    modes.add_argument("--preview", action="store_true", help="Scan and preview up to three items (default)")
    modes.add_argument("--discord", nargs=4, metavar=("DATE", "SLOT", "CARD", "REPORT"),
                       help="Deliver a reviewed briefing using the configured Discord webhook")
    parser.add_argument("--reviewed", action="store_true", help="Confirm review of the Discord inputs")
    parser.add_argument("--approved-sha256", help="Digest from independent publisher review")
    args = parser.parse_args(argv)
    if args.reviewed != bool(args.discord):
        parser.error("--discord and --reviewed must be used together")
    if args.discord:
        import urgent_discord

        return urgent_discord.run(["brief", *args.discord, "--approved-sha256", args.approved_sha256 or ""])
    try:
        return scan(preview=not args.scan)
    except (OSError, sqlite3.Error, ValueError) as error:
        print(f"scan error: {type(error).__name__}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(errors="backslashreplace")
    sys.exit(main())
