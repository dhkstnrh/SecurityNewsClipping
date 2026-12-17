import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import daily_feeds as daily
import urgent_collector as collector
from src.mobile import validate_search_log

NOW = datetime(2026, 12, 16, 13, tzinfo=collector.KST)


class DailyPagesTest(unittest.TestCase):
    def test_complete_snapshot_includes_tail_deduplicates_and_respects_cutoff(self):
        def row(n, stamp):
            return {"source": "msrc", "url": f"https://msrc.microsoft.com/update/{n}",
                    "published": stamp.isoformat(), "updated": None}
        batch = [row(n, NOW - timedelta(minutes=n)) for n in range(271)]
        batch.extend([row(149, NOW), row(150, NOW + timedelta(seconds=1)),
                      row(271, NOW - timedelta(days=1)), row(272, NOW + timedelta(seconds=1))])
        with TemporaryDirectory() as tmp, patch.object(daily, "scan_feeds", return_value={"msrc": (batch, {})}):
            state = Path(tmp) / "empty.db"
            with patch("tempfile.tempdir", tmp):
                result = daily.collect(state, NOW.date(), "1300", NOW, pages=True)
            self.assertEqual([p["count"] for p in result["pages"]], [150, 121])
            urls = [item["url"] for p in result["pages"] for item in json.loads(Path(p["file"]).read_bytes())]
            self.assertEqual(len(urls), 271)
            self.assertEqual(set(urls), {r["url"] for r in batch[:271]})
            self.assertEqual(result["sources"]["msrc"]["omitted"], 0)
            self.assertEqual(result["sources"]["msrc"]["duplicates"], 1)
            with patch.object(daily, "OUTPUT_BYTES", 33000):
                limited = daily.collect(state, NOW.date(), "1300", NOW)
            self.assertEqual(limited["sources"]["msrc"]["status"], "partial")
            self.assertIn("--pages", limited["warning"])
            self.assertFalse(state.exists())

    def test_page_write_failure_leaves_no_ready_snapshot(self):
        with TemporaryDirectory() as tmp, patch("tempfile.tempdir", tmp), patch.object(daily, "OUTPUT_BYTES", 1):
            with self.assertRaises(ValueError):
                daily.write_pages([{"source": "msrc"}])
            self.assertFalse(list(Path(tmp).iterdir()))

    def test_google_freshness_and_fallback(self):
        for age, stale in [(6, False), (120, True)]:
            day = NOW - timedelta(days=age)
            body = f"""<rss><channel><item><title>Announcement</title>
            <link>https://blog.google/security/example/</link>
            <pubDate>{day.isoformat()}</pubDate></item></channel></rss>""".encode()
            stats = {}
            with patch.object(collector, "download", return_value=(200, body)) as get:
                items = collector.fetch("google-security", NOW, telemetry=stats, daily=True)
            self.assertEqual(get.call_args.args[0], "https://blog.google/security/rss/")
            self.assertEqual(len(items), 1)
            self.assertEqual(bool(stats["google-security"].get("partial")), stale)
            sources = {"google-security": {"status": "partial" if stale else "ok"}}
            tasks = daily.search_tasks(sources, NOW - timedelta(days=1), NOW)
            self.assertEqual(len(tasks), len(daily.SEARCH_SITES) + int(stale))
            for host in ("ddaily.co.kr", "zdnet.co.kr", "yna.co.kr", "cisa.gov"):
                self.assertTrue(any(host in task["query"] for task in tasks))

    def test_coverage_requires_distinct_results_and_primary_source(self):
        text = (Path(__file__).parents[1] / "examples/report.md").read_text(encoding="utf-8")
        validate_search_log(text)
        for outlet in daily.SEARCH_SITES:
            with self.assertRaises(ValueError):
                validate_search_log(text.replace(outlet, "누락"))
        with self.assertRaises(ValueError):
            validate_search_log(text.replace("지디넷코리아 · 제한", "지디넷코리아 · 확인"))
        validate_search_log(text.replace("지디넷코리아 · 제한", "지디넷코리아 · 확인 · [기관 발표](https://example.org/release)"))
