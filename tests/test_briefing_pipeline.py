import io
import unittest
from contextlib import closing, redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch
from urllib.error import HTTPError

import daily_feeds
from src import editorial
import urgent_collector as collector
import urgent_discord as discord
from tests.test_editorial import CARD, EVENT, LINK


class BriefingPipelineTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.state = Path(directory.name) / "isolated.sqlite3"

    def test_monday_regular_article_and_failure_leave_urgent_state_untouched(self):
        now = datetime(2026, 12, 14, 9, tzinfo=collector.KST)
        xml = b"""<rss><channel>
        <item><title>Research report</title><link>https://www.boannews.com/article/1</link>
        <pubDate>Sat, 12 Dec 2026 02:00:00 +0900</pubDate></item>
        <item><title>After cutoff</title><link>https://www.boannews.com/article/2</link>
        <pubDate>Mon, 14 Dec 2026 07:45:00 +0900</pubDate></item>
        </channel></rss>"""
        self.assertFalse(any(collector.parse_feed("boannews", "news", xml, now)))
        self.assertEqual(len(list(collector.parse_feed("boannews", "news", xml, now, daily=True))), 2)
        with closing(collector.connect(self.state)) as db:
            before = list(db.iterdump())
            def download(url, *_):
                if url != collector.FEEDS["boannews"][1]:
                    raise TimeoutError()
                return 200, xml
            with patch.object(collector, "download", side_effect=download):
                run = daily_feeds.collect(self.state, now.date(), "0730", now)
            self.assertEqual(list(db.iterdump()), before)
        self.assertEqual(run["start"], "2026-12-11T13:00:00+09:00")
        self.assertEqual([item["title"] for item in run["articles"]], ["Research report"])
        self.assertEqual(len(run["sources"]), 13 + len(collector.DAILY_FEEDS))
        self.assertEqual(run["sources"]["boannews"]["freshness"], "after_window")
        self.assertEqual(run["sources"]["kisa"]["status"], "failed")

    def test_duplicate_prefers_latest_eligible_time_and_keeps_cutoff(self):
        now = datetime(2026, 12, 15, 4, 20, tzinfo=collector.UTC)
        cutoff = "2026-12-15T04:00:00+00:00"
        early = "2026-12-15T03:00:00+00:00"
        url = "https://www.boannews.com/article"
        candidates = [
            {"source": "boannews", "url": url, "title": "later outside slot",
             "published": early, "updated": "2026-12-15T04:10:00+00:00"},
            {"source": "boannews", "url": url, "title": "at cutoff",
             "published": early, "updated": cutoff},
        ]
        with patch.object(daily_feeds, "scan_feeds", return_value={"boannews": (candidates, {})}):
            result = daily_feeds.collect(self.state, now.date(), "1300", now)
        self.assertEqual([(item["title"], item["eligible_at"]) for item in result["articles"]],
                         [("at cutoff", cutoff)])


    def test_rank_and_persist_urgent_then_daily_without_wrong_merge(self):
        now = datetime(2026, 12, 15, 4, tzinfo=collector.UTC)
        day = date(2026, 12, 15)
        mock_ids = []
        evidence = {dimension: {"level": "unknown", "reason": "No published evidence"}
                    for dimension in editorial.DIMENSIONS}
        evidence["damage"] = {"level": "high", "reason": "Confirmed population " + LINK}

        def event(revision, before, after, **overrides):
            return {**EVENT, "revision": revision, "official_at": now.isoformat(), "importance": evidence,
                    "canonical_title": "Investigation update",
                    "changes": [{"kind": "impact", "field": "affected-people", "before": before,
                                 "after": after, "source": LINK}], **overrides}

        def transport(url, body=None):
            if body is None:
                return {"channel_id": discord.CHANNEL}
            mock_ids.append(url)
            message = {"id": str(123456789012345 * 1000 + len(mock_ids)), "channel_id": discord.CHANNEL}
            if isinstance(body, tuple):
                filename, report, content = body
                return {**message, "content": content, "attachments": [{"filename": filename, "size": len(report)}]}
            return {**message, **body}

        first = event("initial", None, "100 people", aliases=["agency:notice-1"])
        second = event("scope-expanded", "100 people", "200 people", aliases=["agency:notice-1"])
        card = {**CARD, "events": [second]}
        report = ("# Briefing\n\n## 국내\n\n### 사건 & 사고 (1건)\n\n#### 1. 범위 확대\n"
                  "> 2026-12-15\n\n확인된 피해 범위 확대 " + LINK + "\n").encode()
        self.assertEqual(editorial.ranked(card)[0]["points"], 6)
        self.assertIn("exploitation", editorial.ranked(card)[0]["unknown"])
        with closing(collector.connect(self.state)) as db, redirect_stdout(io.StringIO()), \
                patch.object(discord, "webhook", return_value="mock"), \
                patch.object(discord, "discord", side_effect=transport), \
                patch.object(discord, "multipart_report", side_effect=transport):
            db.execute(discord.DELIVERY_SCHEMA)
            candidate = collector.make_item("cisa-kev", "CVE-2026-9999", "kev",
                                            collector.KEV + "?search=CVE-2026-9999",
                                            "Fixture", "", now, None, now)
            collector.collect(db, [[candidate]], now)
            claimed = collector.claim_reviews(db, now)
            self.assertEqual(len(claimed["candidates"]), 1)
            self.assertEqual(discord.send(db, first["event"], first["revision"], {},
                                          entries=editorial.manifest({"events": [first]})), 0)
            collector.apply_review(db, [candidate["id"]], "processed", claimed["claim"], now)
            self.assertEqual(discord.send_brief(db, day, "1300", card, report, strict=True), 0)
            self.assertEqual(discord.send_brief(db, day, "1300", card, report, strict=True), 0)
            for changed in (
                event("same-under-new-revision", "100 people", "200 PEOPLE"),
                event("conflicting-prior", "999 people", "300 people"),
                event("wrong-alias", None, "300 people", event="another", aliases=["agency:notice-1"]),
                event("ambiguous-title", None, "300 people", event="unconfirmed"),
            ):
                with self.assertRaises(editorial.EventConflict):
                    discord.send(db, changed["event"], changed["revision"], {},
                                 entries=editorial.manifest({"events": [changed]}))
            unrelated = event("first", None, "25 people", event="another", canonical_title="Separate incident")
            discord.send(db, "another", "first", {}, entries=editorial.manifest({"events": [unrelated]}))
        with closing(collector.connect(self.state)) as db:
            history = editorial.timeline(db, now + timedelta(days=100), scope="event", event="agency:notice-1")
            self.assertEqual({row["revision"] for row in history}, {"initial", "scope-expanded"})
            self.assertEqual({row["changes"][0]["after"] for row in history}, {"100 people", "200 people"})
            self.assertFalse(collector.claim_reviews(db, now)["candidates"])
        self.assertEqual(len(mock_ids), 4)

    def test_definite_rejection_does_not_reappear_on_changed_daily_retry(self):
        stamp = datetime(2026, 12, 15, 4, tzinfo=collector.UTC)
        daily = "daily:2026-12-15:1300"
        rejected = {**EVENT, "aliases": ["issuer:rejected"],
                    "changes": [{"kind": "first_report", "field": "status", "before": None,
                                 "after": "Public notice", "source": LINK}]}
        entries = editorial.manifest({"events": [rejected]})
        error = HTTPError("https://example.org/mock", 400, "bad request", {}, None)
        receipt = {"channel_id": discord.CHANNEL, "id": str(123456789012345 * 1000 + 678)}
        def transport(url, body=None):
            return {"channel_id": discord.CHANNEL} if body is None else {**receipt, **body}

        with closing(collector.connect(self.state)) as db, redirect_stdout(io.StringIO()), \
                patch.object(discord, "webhook", return_value="mock"), \
                patch.object(discord, "discord", side_effect=transport):
            db.execute(discord.DELIVERY_SCHEMA)
            db.execute(discord.BRIEF_SCHEMA)
            with self.assertRaises(HTTPError):
                discord.send(db, daily, "card", {}, entries=entries,
                             post=Mock(side_effect=error), snapshot=("{}", b""))
            self.assertEqual(discord.send(db, daily, "card", {}, snapshot=("{}", b"")), 0)
            self.assertEqual(editorial.timeline(db, stamp, scope="event", event=rejected["event"]), [])
            self.assertEqual(editorial.timeline(db, stamp, scope="event", event="issuer:rejected"), [])
