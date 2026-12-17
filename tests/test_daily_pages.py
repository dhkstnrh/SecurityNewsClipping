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


class OfficialFeedRecovery(unittest.TestCase):
    oracle = b"""<item><title>Oracle Critical Patch Update Advisory - April 2016</title>
        <pubDate>Tue, 19 Apr 2016 12:30:54 -0700</pubDate><guid>CPUApr2016</guid>
        <link>http://www-content.oracle.com/technetwork/security-advisory/cpuapr2016v3-2985753.html</link></item>"""
    cert = b"""<rss><channel><item><title>Critical advisory</title>
        <link>https://cert.europa.eu/publications/security-advisories/example/</link>
        <pubDate>Wed, 16 Dec 2026 02:00:00 CET</pubDate></item></channel></rss>"""

    def test_oracle_exact_archive_only_and_partial_retained(self):
        stats = {}
        other = self.oracle.replace(b"CPUApr2016", b"other")
        for extra in (other, self.oracle.replace(b"2016 12:", b"2026 12:"),
                      self.oracle.replace(b"v3-", b"v4-"), self.oracle.replace(b"April", b"May")):
            with patch.object(collector, "download", return_value=(200, b"<rss>"+self.oracle+extra+b"</rss>")) as get:
                rows = collector.fetch("oracle", NOW, telemetry=stats, daily=True)
            self.assertEqual(get.call_count, 1)
            self.assertEqual([r["url"] for r in rows], ["https://www.oracle.com/security-alerts/cpuapr2016v3.html"])
            self.assertEqual(stats["oracle"]["partial"], 1)
            self.assertEqual(stats["oracle"]["archive_rewrites"], 1)
            self.assertTrue(rows[0]["published"].startswith("2016-04-19"))
        self.assertNotIn("www-content.oracle.com", collector.ARTICLE_HOSTS["oracle"])

    def test_cert_timeout_then_success_not_duplicated(self):
        stats = {}
        with patch.object(collector, "download", side_effect=[TimeoutError(), (200, self.cert)]) as get:
            rows = collector.fetch("cert-eu", NOW, telemetry=stats, daily=True)
        self.assertEqual(len(rows), 1)
        self.assertEqual([c.args[2] for c in get.call_args_list], [14, 8])
        self.assertEqual(stats["cert-eu"]["attempts"][0]["error"], "TimeoutError")
        self.assertNotIn("error", stats["cert-eu"])
        with patch.object(daily, "scan_feeds", return_value={"cert-eu": (rows + rows, stats["cert-eu"])}):
            result = daily.collect(Path("unused-example.sqlite3"), NOW.date(), "1300", NOW)
        self.assertEqual(len(result["articles"]), 1)
        self.assertEqual(result["sources"]["cert-eu"]["duplicates"], 1)

    def test_cert_budget_block_and_invalid_response(self):
        from urllib.error import HTTPError, URLError
        for code, headers in [(302, {}), (403, {}), (429, {}), (503, {"Retry-After": "120"})]:
            err = HTTPError("https://cert.europa.eu/", code, "stop", headers, None)
            with patch.object(collector, "download", side_effect=err) as get:
                self.assertIsNone(collector.fetch("cert-eu", NOW, daily=True))
                self.assertEqual(get.call_count, 1)
        with patch.object(collector, "download", return_value=(200, b"<html/>")) as get:
            self.assertIsNone(collector.fetch("cert-eu", NOW, daily=True))
            self.assertEqual(get.call_count, 1)
        for remaining, expected in [(2, 1), (30, 2)]:
            stats = {}
            with patch.object(collector, "download", side_effect=URLError(TimeoutError())) as get:
                self.assertIsNone(collector.fetch("cert-eu", NOW, telemetry=stats,
                                                  deadline=collector.monotonic()+remaining))
            self.assertEqual(get.call_count, expected)
            self.assertIn("error", stats["cert-eu"])

    def test_read_stage_and_partial_bytes(self):
        from unittest.mock import MagicMock
        response = MagicMock(status=200)
        response.read1.side_effect = [b"abc", TimeoutError()]
        trace = {}
        with patch.object(collector, "build_opener") as builder:
            builder.return_value.open.return_value.__enter__.return_value = response
            with self.assertRaises(TimeoutError):
                collector.download(collector.FEEDS["cert-eu"][1], trace=trace)
        self.assertEqual(trace, {"phase": "read", "http": 200, "bytes": 3})

    def test_failure_requires_search_and_next_window(self):
        import sqlite3
        from src import checkpoints
        samples = {"cert-eu": (None, {"error": "TimeoutError"}),
                   "oracle": ([], {"partial": 1, "row_warning": True})}
        with TemporaryDirectory() as tmp, patch.object(daily, "scan_feeds", return_value=samples):
            state = Path(tmp)/"brief.db"
            run = daily.collect(state, NOW.date(), "1300", NOW)
            for key in samples:
                self.assertIn(key, [task["outlet"] for task in run["search_tasks"]])
                self.assertFalse(run["sources"][key]["row_warning"])
            db = sqlite3.connect(state)
            try:
                checkpoints.stage(db, "daily:fixture", run["collection"])
                db.execute("UPDATE source_checks SET completed='verified'")
                db.commit()
            finally:
                db.close()
            checks, _ = checkpoints.prior_checks(state, NOW + timedelta(days=1))
            for key in samples:
                self.assertEqual(checks[key].isoformat(), run["start"])
