import json
import sqlite3
import unittest
from contextlib import closing
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

import daily_feeds
import urgent_collector as feeds
import urgent_discord as discord
from src import trends
from src.editorial import manifest, reserve

NOW = datetime(2026, 12, 16, 13, tzinfo=feeds.KST)
ENTRY = """<entry><title>Release</title><id>https://news.hada.io/topic?id=123</id>
<published>2026-12-16T11:00:00+09:00</published></entry>"""
REPO = b'<article><h2><a href="/Org/App">App</a></h2></article>'


class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name) / "fixture.db"

    def test_daily_article_identifiers_and_report_anchors(self):
        for source, prefix, suffix in [
            ("boannews", "https://www.boannews.com/news/articleView.html?idxno=", "&utm_source=test"),
            ("jpcert", "https://www.jpcert.or.jp/wr/2026/weekly.html#", ""),
            ("kisa-reports", "https://www.boho.or.kr/kr/bbs/view.do?bbsId=B0000127&nttId=", ""),
        ]:
            urls = [feeds.make_item(source, "", "security", prefix + key + suffix, "Update", "",
                                    NOW, None, NOW, daily=True)["url"] for key in ("1", "2")]
            self.assertEqual(urls, [prefix + "1", prefix + "2"])

    def test_additional_feeds_are_daily_only_and_deduplicate_across_sections(self):
        sample = b"""<rss><channel><item><title>Release</title><link>https://www.etnews.com/123</link>
        <pubDate>Wed, 16 Dec 2026 10:00:00 +0900</pubDate></item></channel></rss>"""

        def get(url, *args):
            if url in (feeds.DAILY_FEEDS["et-ai"][1], feeds.DAILY_FEEDS["et-security"][1]):
                return 200, sample
            if url == feeds.DAILY_FEEDS["asec"][1]:
                return 200, b"<rss><channel/></rss>"
            raise TimeoutError()

        with patch.object(feeds, "download", side_effect=get):
            result = daily_feeds.collect(self.state, NOW.date(), "1300", NOW)
        self.assertEqual([row["source"] for row in result["articles"]], ["et-security"])
        self.assertEqual(result["sources"]["et-ai"]["duplicates"], 1)
        self.assertEqual(result["sources"]["asec"]["status"], "failed")
        self.assertEqual(result["sources"]["github-blog"]["status"], "failed")
        self.assertIsNotNone(result["sources"]["et-ai"]["elapsed_ms"])
        self.assertFalse(set(feeds.FEEDS) & set(feeds.DAILY_FEEDS))

    def test_fixed_delegation_and_partial_atom(self):
        redirect = HTTPError(trends.GEEKNEWS, 302, "", {"Location": trends.ATOM}, None)
        body = ("<feed>" + ENTRY + "<entry/></feed>").encode()
        with patch.object(feeds, "download", side_effect=[redirect, (200, body)]) as get:
            rows, stats = trends.fetch("geeknews", trends.GEEKNEWS, NOW, None)
        self.assertEqual(get.call_args.args[0], trends.ATOM)
        self.assertEqual(len(rows), 1)
        self.assertEqual(stats["partial"], 1)
        self.assertTrue(rows[0]["verify_original"])
        bad = HTTPError(trends.GEEKNEWS, 302, "", {"Location": trends.ATOM + "/other"}, None)
        with patch.object(feeds, "download", side_effect=bad) as get:
            self.assertIsNone(trends.fetch("geeknews", trends.GEEKNEWS, NOW, None)[0])
            self.assertEqual(get.call_count, 1)

    def test_empty_failure_and_undated_weekly_overlap(self):
        def response(url, deadline):
            if url == trends.GEEKNEWS:
                return 200, b"<feed/>"
            if url == trends.TRENDING:
                return 200, REPO
            if url.endswith("since=weekly"):
                return 200, REPO + REPO.replace(b"/App", b"/Other")
            raise TimeoutError()

        with patch.object(feeds, "download", side_effect=response), patch.object(feeds, "fetch", return_value=None):
            result = daily_feeds.collect(self.state, NOW.date(), "1300", NOW, weekly=True)
            urgent = feeds.scan_feeds(NOW)
        self.assertEqual(set(urgent), set(feeds.FEEDS))
        self.assertEqual(len(urgent), 11)
        self.assertEqual(result["sources"]["geeknews"]["selected"], 0)
        self.assertEqual(result["sources"]["geeknews"]["status"], "ok")
        self.assertEqual(result["sources"][trends.WEEKLY]["duplicates"], 1)
        self.assertEqual(len(result["articles"]), 2)
        self.assertTrue(all(row["eligible_at"] is None for row in result["articles"]))
        self.assertFalse(self.state.exists())

    def test_broken_markup_is_not_a_success(self):
        with patch.object(feeds, "download", return_value=(200, b"<html>error</html>")):
            rows, stats = trends.fetch("github-trending", trends.TRENDING, NOW, None)
        self.assertIsNone(rows)
        self.assertEqual(stats["error"], "ValueError")

    def test_seven_day_mix_counts_only_completed_unique_daily_events(self):
        with closing(sqlite3.connect(self.state)) as db:
            db.execute(discord.DELIVERY_SCHEMA)
            reserve(db, "fixture", "card", [])
            for day, key, mode, topic in [
                ("09", "outside", "update", "it"), ("10", "same", "update", "it"),
                ("11", "same", "update", "it"), ("12", "security", "update", "security"),
                ("13", "recap", "digest", "it"), ("14", "legacy", "update", None),
                ("15", "incomplete", "update", "it"),
            ]:
                delivery = f"daily:2026-12-{day}:1300"
                for revision in ("card", "report"):
                    if day != "15" or revision == "card":
                        db.execute("INSERT INTO deliveries VALUES (?,?,'sent','now','id')", (delivery, revision))
                db.execute("INSERT INTO editorial_events VALUES (?,'card',?,'v1',?,'summary')",
                           (delivery, key, mode))
                if topic:
                    db.execute("INSERT INTO editorial_assessments VALUES (?,'card',?,?)",
                               (delivery, key, json.dumps({"topic": topic})))
            db.commit()
            before = list(db.iterdump())
            self.assertEqual(daily_feeds.recent_mix(self.state, NOW), {"security": 1, "it": 1, "unclassified": 1})
            self.assertEqual(before, list(db.iterdump()))

    def test_it_section_and_primary_announcement(self):
        card = json.loads((Path(__file__).parents[1] / "examples/card.json").read_text(encoding="utf-8"))
        item = card["events"][0]
        item.update(official_at="2026-12-16", topic="it", category="동향", event="fixture-release", canonical_title="Fixture", aliases=[])
        item["importance"]["damage"] = {"level": "unknown", "reason": "미확인"}
        link = "[가상 도구의 변경 내역](https://example.org/releases/2)"
        item["summary"] = "지원 버전 변경 " + link
        item["changes"] = [dict(kind="other", field="support", before=None, after="2", source=link)]
        card["fields"] = [dict(event=item["event"], name="가상 도구 버전 변경",
                               value="• 가상 도구의 지원 버전이 바뀌었다.\n• 사용자는 호환성을 확인한다.\n• " + link)]
        report = f"""# 가상 예시 KST
07:30~13:00 KST · 국내 1건 · 해외 0건
## 📌 핵심
지원 버전 변경
## 주요 IT 동향 (1건)
### 🇰🇷 국내 · 📈 동향 (1건)
#### 1. 가상 도구
> 2026-12-16 발표 · 🟡 Medium · 🆕 신규
**🔍 개요** 지원 버전 변경
**사용자 영향** 호환성 확인
**🔗 원문**
- {link}
## 수집 상태
성공 13/13 · 실패 0 · 신선도 확인 · 범위 일간
"""
        body, entries = discord.validated_brief(NOW.date(), "1300", card, report.encode())
        self.assertEqual(entries[0][6]["topic"], "it")
        self.assertEqual(len(body["embeds"][0]["fields"]), 1)
        for url in (trends.GEEKNEWS, trends.TRENDING, "https://github.com/org/project"):
            item["summary"] = f"[목록만 인용]({url})"
            with self.assertRaises(ValueError):
                manifest(card)
