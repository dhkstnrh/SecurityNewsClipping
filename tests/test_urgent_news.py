import contextlib
import io
import json
import sys
import unittest
from datetime import datetime, timedelta
from email.utils import format_datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import monotonic
from urllib.error import HTTPError
from unittest.mock import patch

import urgent_collector as collector
from urgent_collector import UTC
import urgent_discord as discord


class CollectorTest(unittest.TestCase):
    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.state = Path(self.temp.name) / "queue.sqlite3"
        self.now = datetime.now(UTC).replace(microsecond=0)

    def command(self, *arguments):
        output = io.StringIO()
        with patch.object(sys, "argv", ["collector", "--state", str(self.state), *arguments]):
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(io.StringIO()):
                return collector.main(), output.getvalue()

    def test_feed_location_and_retention_boundaries(self):
        self.assertIsNone(collector.NoRedirect().redirect_request(None, None, 302, "", {}, "https://example.org"))
        with self.assertRaisesRegex(ValueError, "HTTPS"):
            collector.download("http://example.org")
        item = collector.make_item("boannews", "https://www.boannews.com/news?private=value", "news",
                                   "https://www.boannews.com/news?private=value&idx=42#section",
                                   "Fixture", "", self.now, None, self.now, daily=True)
        self.assertEqual(item["url"], "https://www.boannews.com/news?idx=42")
        self.assertEqual(item["source_id"], item["url"])
        self.assertEqual(collector.cleanup_preview(self.state, self.now)["processed_candidates"], 0)
        self.assertFalse(self.state.exists())
        with contextlib.closing(collector.connect(self.state)) as db, db:
            old = (self.now - timedelta(days=91)).isoformat()
            db.executemany("INSERT INTO candidates VALUES (?, 'fixture', ?, '{}', ?)",
                           [("processed", old, "processed"), ("open", old, None)])
        self.assertEqual(collector.cleanup_preview(self.state, self.now)["processed_candidates"], 1)
        with contextlib.closing(collector.connect(self.state)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM candidates").fetchone()[0], 2)

    def test_parser_limits_signal_partial_results(self):
        stats = {}
        with patch.object(collector, "MAX_ROWS", 1):
            self.assertEqual(list(collector.limited_rows([1, 2], stats, monotonic() + 5)), [1])
        self.assertEqual(stats, {"partial": 1, "limit": "rows"})
        self.assertEqual(list(collector.limited_rows([1], stats, monotonic() - 1)), [])

    def test_oversize_detail_is_reviewed_once(self):
        body = self.board_rows("kisa", [(1, "제품 보안 업데이트 권고", self.now.date().isoformat())])
        stats = {"parsed": 0, "latest": None}
        with patch.object(collector, "download", side_effect=ValueError("feed exceeds limit")) as get:
            rows = list(collector.parse_board("kisa", body, self.now, stats, monotonic()+4))
        self.assertEqual(get.call_count, 1)
        self.assertEqual(rows[0]["detail_error"], "bytes")
        with contextlib.closing(collector.connect(self.state)) as db:
            collector.collect(db, [rows], self.now)
            collector.collect(db, [rows], self.now)
            self.assertEqual(db.execute("select count(*) from candidates").fetchone()[0], 1)

    def test_original_403_is_not_retried(self):
        original = "https://example.org/advisories/item"
        with patch.object(collector, "download", side_effect=HTTPError(original, 403, "", {}, None)) as get:
            self.assertIsNone(collector.kisa_advisory_text(original))
        get.assert_called_once_with(original)

    def scan(self, item):
        def fetch(source, now, details, telemetry, deadline, *, daily=False):
            telemetry[source] = {"latest": {"utc": now.isoformat()}}
            return [item] if item else []
        with patch.object(collector, "fetch", side_effect=fetch):
            return self.command("scan")[0]

    def pending(self):
        return json.loads(self.command("pending")[1])

    def sample(self, description, age_hours=0):
        date = format_datetime(self.now - timedelta(hours=age_hours))
        xml = f"""<rss version="2.0"><channel><item>
          <guid>incident-377</guid><title>통신사 긴급 해킹 공개</title>
          <link>https://www.boannews.com/article</link><description>{description}</description>
          <pubDate>{date}</pubDate>
        </item></channel></rss>"""
        return next(collector.parse_feed("boannews", "news", xml.encode(), self.now))

    def test_gate_retry_ack_and_material_update(self):
        self.assertEqual(self.scan(None), 1)
        self.assertEqual(self.pending(), [])
        initial = self.sample("고객 정보 유출 확인")
        self.assertEqual(self.scan(initial), 0)
        self.assertEqual(self.pending(), [initial])
        self.assertEqual(self.scan(initial), 0)
        self.assertEqual(len(self.pending()), 1)
        with patch.object(collector, "fetch", return_value=None):
            self.assertEqual(self.command("scan")[0], 0)
        self.assertEqual(self.command("ack", "rejected", initial["id"])[0], 0)
        self.assertEqual(self.scan(initial), 1)
        update = self.sample("고객 정보 유출 100만 명 확인")
        self.assertEqual(self.scan(update), 0)
        self.assertEqual(self.pending(), [update])
        self.assertEqual(self.command("ack", "processed", update["id"])[0], 0)
        self.assertEqual(self.scan(update), 1)
        with patch.object(collector, "fetch", return_value=None):
            self.assertEqual(self.command("scan")[0], 2)

    def test_lookback_and_timestamp_only_changes(self):
        old = self.sample("고객 정보 유출 확인", 50)
        latest = self.sample("고객 정보 유출 확인")
        self.assertEqual(self.scan(old), 1)
        self.assertEqual(old["id"], latest["id"])
        self.assertEqual(self.scan(latest), 0)

    def test_partial_source_failure_keeps_healthy_source_results(self):
        candidate = self.sample("고객 정보 유출 확인")
        with patch.object(collector, "fetch", side_effect=lambda source, now, details, telemetry, deadline, **kwargs:
                          [candidate] if source == "boannews" else None):
            self.assertEqual(self.command("scan")[0], 0)
            self.assertEqual(self.pending(), [candidate])
            self.assertEqual(self.command("ack", "rejected", candidate["id"])[0], 0)
            self.assertEqual(self.command("scan")[0], 3)

    def test_claims_backoff_and_recover_after_crash(self):
        candidate = self.sample("고객 정보 유출 확인")
        db = collector.connect(self.state)
        self.addCleanup(db.close)
        second = collector.connect(self.state)
        self.addCleanup(second.close)
        self.assertEqual(collector.collect(db, [[candidate]], self.now), 1)
        first = collector.claim_reviews(db, self.now)
        self.assertEqual(first["candidates"], [candidate])
        self.assertEqual(collector.claim_reviews(second, self.now)["candidates"], [])
        later = self.now + collector.CLAIM_TIMEOUT
        recovered = collector.claim_reviews(second, later)
        with self.assertRaises(ValueError):
            collector.apply_review(db, [candidate["id"]], "rejected", first["claim"], later)
        collector.apply_review(second, [candidate["id"]], "deferred", recovered["claim"], later)
        self.assertEqual(collector.collect(db, [[candidate]], later + timedelta(hours=4)), 0)
        retry = collector.claim_reviews(db, later + timedelta(hours=8))
        self.assertEqual(retry["candidates"], [candidate])
        collector.apply_review(db, [candidate["id"]], "rejected", retry["claim"], later)
        self.assertEqual(collector.collect(second, [[candidate]], later + timedelta(hours=24)), 0)

    def test_large_privacy_incident_filter(self):
        base = {"source": "dailysecu", "source_id": "article", "kind": "news",
                "url": "https://www.dailysecu.com/article", "details": "",
                "published": self.now, "updated": None, "now": self.now}
        self.assertIsNotNone(collector.make_item(title="해킹으로 개인정보 45,980건 유출", **base))
        self.assertIsNotNone(collector.make_item(title="해킹으로 개인정보 4만5,980건 유출", **base))
        self.assertIsNone(collector.make_item(title="해킹으로 개인정보 118건 유출", **base))

    def board_rows(self, source, rows):
        _, _, path, query = collector.BOARDS[source]
        return "".join(
            f'<tr><td>공지</td><td><a href="{path}?{query.replace("&", "&amp;")}'
            f'&amp;pageIndex=1&amp;nttId={source_id}">{title}'
            f'<span class="new">N</span></a></td><td>{date}</td></tr>'
            for source_id, title, date in rows
        ).encode()

    def test_kisa_selects_critical_advisory_and_keeps_incident_on_detail_failure(self):
        self.now = datetime(2026, 12, 14, 0, tzinfo=UTC)
        body = self.board_rows("kisa", [
            (1, "제품 보안 업데이트 권고", "2026-12-13"),
            (2, "다른 제품 보안 업데이트 권고", "2026-12-13"),
            (3, "계정탈취 피싱 주의 권고", "2026-12-12"),
            (4, "오래된 제품 보안 업데이트 권고", "2026-12-01"),
            (5, "교육 참가 접수 공지", "2026-12-13"),
            (6, "일반 제품 보안 업데이트 권고", "2026-12-13"),
        ])
        stats = {"parsed": 0, "latest": None}

        def download(url):
            if url.endswith("nttId=2"):
                raise TimeoutError()
            if url.endswith("nttId=6"):
                return 200, b'<div class="content_html">CVSS 7.0</div> Critical in adjacent article'
            self.assertTrue(url.endswith("nttId=1"))
            return 200, b'<div class="content_html"><div>CVSS 9.8 CVE-2026-9001</div></div>'

        with patch.object(collector, "download", side_effect=download) as request:
            with contextlib.redirect_stderr(io.StringIO()) as errors:
                items = list(collector.parse_board("kisa", body, self.now, stats))
        self.assertEqual(request.call_count, 4)
        self.assertFalse(stats.get("partial"))
        self.assertEqual(stats["detail_failures"], {"2": "TimeoutError"})
        self.assertIn("kisa advisory: TimeoutError", errors.getvalue())
        self.assertNotIn("nttId", errors.getvalue())
        self.assertEqual(stats["parsed"], 6)
        self.assertEqual(stats["latest"]["title"], "제품 보안 업데이트 권고")
        self.assertEqual([item["source_id"] for item in items], ["1", "2", "3"])
        self.assertEqual(items[0]["cves"], ["CVE-2026-9001"])

    def test_pipc_title_filter_date_only_lookback_and_deduplication(self):
        self.now = datetime(2026, 12, 14, 0, tzinfo=UTC)
        body = self.board_rows("pipc", [
            (1, "개인정보위, 개인정보 유출 예방 교육 안내", "2026-12-14"),
            (2, "개인정보위, 개인정보 유출한 기업 제재", "2026-12-12"),
            (2, "개인정보위, 개인정보 유출한 기업 제재", "2026-12-12"),
            (3, "개인정보 유출 신고 조사 결과", "2026-12-11"),
            (4, "긴급 기술지원체계 본격 가동", "2026-12-14"),
        ])
        stats = {"parsed": 0, "latest": None}
        items = list(collector.parse_board("pipc", body, self.now, stats))
        self.assertEqual(stats["parsed"], 4)
        self.assertEqual(stats["latest"]["source_id"], "1")
        self.assertEqual([item["source_id"] for item in items], ["2", "3"])
        self.assertEqual(items[0]["url"], "https://pipc.go.kr/np/cop/bbs/selectBoardArticle.do"
                         "?bbsId=BS074&mCode=C020010000&nttId=2")
        self.assertEqual(items[0]["published"], "2026-12-11T15:00:00+00:00")
        db = collector.connect(self.state)
        self.addCleanup(db.close)
        self.assertEqual(collector.collect(db, [items], self.now), 1)
        self.assertEqual(collector.collect(db, [items], self.now), 1)
        self.assertEqual(self.pending(), [items[0]])
        self.assertEqual(self.command("ack", "rejected", items[0]["id"])[0], 0)
        self.assertEqual(collector.collect(db, [items], self.now), 0)

    def test_discord_delivery_with_mock_transport(self):
        db = collector.connect(self.state)
        self.addCleanup(db.close)
        db.execute(discord.DELIVERY_SCHEMA)
        body = discord.checked_card({"title": "확인된 보안 공지", "description": "패치 적용"})
        self.assertEqual(body["allowed_mentions"], {"parse": []})
        def transport_reply(url, body=None):
            if body is None:
                return {"channel_id": discord.CHANNEL}
            return {"channel_id": discord.CHANNEL, "id": "123456789012345678", **(body or {})}
        with patch.object(discord, "webhook", return_value="https://example.invalid"), patch.object(
            discord, "discord", side_effect=transport_reply,
        ) as transport:
            self.assertEqual(discord.send(db, "incident-377", "official-1", body), 0)
            self.assertEqual(discord.send(db, "incident-377", "official-1", body), 0)
            self.assertEqual(transport.call_count, 2)
            with self.assertRaises(ValueError):
                discord.checked_card({"title": "invalid", "description": "discord.com/api/webhooks/fake"})

    def test_ambiguous_delivery_blocks_other_revisions(self):
        db = collector.connect(self.state)
        self.addCleanup(db.close)
        db.execute(discord.DELIVERY_SCHEMA)
        with patch.object(discord, "webhook", return_value="https://example.invalid"), patch.object(
            discord, "discord", side_effect=[{"channel_id": discord.CHANNEL}, TimeoutError(),
                                            {"channel_id": discord.CHANNEL}],
        ) as transport:
            with self.assertRaises(TimeoutError):
                discord.send(db, "incident-377", "official-1", {})
            self.assertEqual(discord.send(db, "incident-377", "official-1", {}), 2)
            self.assertEqual(discord.send(db, "incident-377", "official-2", {}), 2)
        self.assertEqual(transport.call_count, 3)

    def test_daily_retry_resumes_attachment_without_resending_card(self):
        db = collector.connect(self.state)
        self.addCleanup(db.close)
        db.execute(discord.DELIVERY_SCHEMA)
        day = self.now.date()
        card = {"title": "오전 브리핑", "description": "요약"}
        data = "# 전문".encode()
        metadata = {"channel_id": discord.CHANNEL}
        def card_reply(url, body=None):
            if body is None:
                return metadata
            return {**metadata, "id": "123456789012345678", **(body or {})}
        def upload_reply(url, payload):
            if upload.call_count == 1:
                raise HTTPError(url, 429, "", {}, None)
            filename, content, reference = payload
            return {**metadata, "id": "123456789012345679", "content": reference,
                    "attachments": [{"filename": filename, "size": len(content)}]}
        with patch.object(discord, "webhook", return_value="https://example.invalid"), patch.object(
            discord, "discord", side_effect=card_reply,
        ) as transport, patch.object(discord, "multipart_report", side_effect=upload_reply) as upload:
            with self.assertRaises(HTTPError):
                discord.send_brief(db, day, "0730", card, data)
            self.assertEqual(discord.send_brief(db, day, "0730"), 0)
            self.assertEqual(discord.send_brief(db, day, "0730", card, data), 0)
        self.assertEqual(transport.call_count, 4)
        self.assertEqual(upload.call_count, 2)
        self.assertEqual(upload.call_args.args[1][:2], (f"security-brief-{day.isoformat()}-0730.md", data))
        self.assertEqual(db.execute("SELECT count(*) FROM briefing_payloads").fetchone()[0], 0)

    def test_daily_gate_checks_slot_and_receipts(self):
        morning = self.now.astimezone(collector.KST).replace(hour=7, minute=30)
        self.assertEqual(discord.brief_gate(self.state, morning - timedelta(minutes=30)), 1)
        self.assertEqual(discord.brief_gate(self.state, morning), 0)
        self.assertFalse(self.state.exists())
        db = collector.connect(self.state)
        self.addCleanup(db.close)
        db.execute(discord.DELIVERY_SCHEMA)
        event = discord.brief_event(morning.date(), "0730")
        with db:
            db.execute("INSERT INTO deliveries VALUES (?, 'card', 'pending', ?, NULL)",
                       (event, self.now.isoformat()))
        self.assertEqual(discord.brief_gate(self.state, morning), 3)
        with db:
            db.execute("UPDATE deliveries SET status = 'sent'")
            db.execute("INSERT INTO deliveries VALUES (?, 'report', 'sent', ?, NULL)",
                       (event, self.now.isoformat()))
        self.assertEqual(discord.brief_gate(self.state, morning), 1)
        self.assertEqual(discord.brief_gate(self.state, morning.replace(hour=13, minute=0)), 0)
        self.assertEqual(discord.brief_gate(self.state, morning + timedelta(minutes=30), morning), 3)
        self.assertEqual(discord.brief_gate(self.state, morning, morning - timedelta(minutes=30)), 1)

    def test_rejected_card_replaced_and_competing_card_cannot_change_attachment(self):
        db = collector.connect(self.state)
        competing = collector.connect(self.state)
        self.addCleanup(db.close)
        self.addCleanup(competing.close)
        db.execute(discord.DELIVERY_SCHEMA)
        day = self.now.date()
        metadata = {"channel_id": discord.CHANNEL}
        cards = []
        old = {"title": "old", "description": "summary"}
        fixed = {"title": "fixed", "description": "summary"}

        def transport(url, body=None):
            if body is None:
                return metadata
            cards.append(body["embeds"][0]["title"])
            if len(cards) == 1:
                raise HTTPError(url, 400, "", {}, None)
            self.assertEqual(discord.send_brief(competing, day, "0730", old, b"wrong"), 2)
            return {**metadata, **body, "id": "123456789012345678"}

        def upload(url, payload):
            filename, data, reference = payload
            self.assertEqual(data, b"corrected report")
            return {**metadata, "id": "123456789012345679", "content": reference,
                    "attachments": [{"filename": filename, "size": len(data)}]}

        with patch.object(discord, "webhook", return_value="mock"), patch.object(
            discord, "discord", side_effect=transport
        ), patch.object(discord, "multipart_report", side_effect=upload):
            with self.assertRaises(HTTPError):
                discord.send_brief(db, day, "0730", old, b"original report")
            self.assertEqual(discord.send_brief(db, day, "0730", fixed, b"corrected report"), 0)
        self.assertEqual(cards, ["old", "fixed"])

    def test_attachment_confirm_rejects_card_and_wrong_size(self):
        db = collector.connect(self.state)
        self.addCleanup(db.close)
        db.execute(discord.DELIVERY_SCHEMA)
        day = self.now.date()
        event = discord.brief_event(day, "0730")
        card_id, report_id = "123456789012345678", "123456789012345679"
        metadata = {"id": "webhook", "channel_id": discord.CHANNEL}
        messages = {}

        def transport(url, body=None):
            if body:
                messages[card_id] = {**metadata, **body, "id": card_id, "webhook_id": "webhook"}
                return messages[card_id]
            return messages[url.rsplit("/", 1)[-1]] if "/messages/" in url else metadata

        def upload(url, payload):
            filename, data, reference = payload
            self.assertEqual(reference, "Markdown 전문")
            messages[report_id] = {**metadata, "id": report_id, "webhook_id": "webhook",
                                   "timestamp": self.now.isoformat(), "content": reference, "attachments": [{"filename": filename, "size": 0}]}
            raise TimeoutError()

        with patch.object(discord, "webhook", return_value="mock"), patch.object(
            discord, "discord", side_effect=transport
        ), patch.object(discord, "multipart_report", side_effect=upload):
            with self.assertRaises(TimeoutError):
                discord.send_brief(db, day, "0730", {"title": "test", "description": "test"}, b"report")
            for wrong in (card_id, report_id):
                with self.assertRaises(ValueError):
                    discord.confirm_delivery(db, event, "report", wrong)
            messages[report_id]["attachments"][0].update(
                size=6, url="https://cdn.discordapp.com/attachments/mock/report.md")
            with patch.object(discord, "download", return_value=(200, b"forged")):
                with self.assertRaisesRegex(ValueError, "attachment content"):
                    discord.confirm_delivery(db, event, "report", report_id)
            with patch.object(discord, "download", return_value=(200, b"report")):
                discord.confirm_delivery(db, event, "report", report_id)
            self.assertEqual(discord.send_brief(db, day, "0730"), 0)

    def test_large_backlog_is_bounded_and_expired_token_cannot_ack(self):
        db = collector.connect(self.state)
        self.addCleanup(db.close)
        with db:
            db.executemany("INSERT INTO candidates VALUES (?, ?, ?, '{}', NULL)",
                           ((str(i), str(i), self.now.isoformat()) for i in range(10_000)))
        first = collector.claim_reviews(db, self.now)
        self.assertEqual(len(first["candidates"]), collector.CLAIM_LIMIT)
        second = collector.claim_reviews(db, self.now + collector.CLAIM_TIMEOUT)
        self.assertNotEqual(first["claim"], second["claim"])
        with self.assertRaises(ValueError):
            collector.apply_review(db, ["0"], "rejected", first["claim"], self.now + collector.CLAIM_TIMEOUT)
        self.assertEqual(len(self.pending()), 200)

    def test_github_material_change_and_title_only_edit(self):
        now = self.now.isoformat()
        row = {"published_at": now, "updated_at": now, "summary": "Initial", "ghsa_id": "GHSA-demo",
               "html_url": "https://github.com/advisories/GHSA-demo",
               "vulnerabilities": [{"first_patched_version": "1", "vulnerable_version_range": "<1"}]}

        def fingerprint():
            return next(collector.parse_feed("github", "github", json.dumps([row]), self.now))["id"]

        initial = fingerprint()
        row["summary"] = "Edited title"
        self.assertEqual(initial, fingerprint())
        row["vulnerabilities"][0]["first_patched_version"] = "2"
        self.assertNotEqual(initial, fingerprint())

    def test_scan_deadline_keeps_completed_sources_and_limits_response(self):
        blocked = Event()
        try:
            result = collector.bounded_map(["slow", "fast"], lambda key: blocked.wait() if key == "slow" else key,
                                           monotonic() + 0.2, 2)
            self.assertEqual(result, {"fast": "fast"})
        finally:
            blocked.set()

        class Response(io.BytesIO):
            status = 200

        with patch.object(collector, "MAX_BYTES", 4), patch.object(
            collector, "build_opener"
        ) as opener:
            opener.return_value.open.return_value = Response(b"12345")
            with self.assertRaisesRegex(ValueError, "exceeds limit"):
                collector.download("https://example.invalid")

    def test_confirm_pending_delivery_uses_get_only(self):
        db = collector.connect(self.state)
        self.addCleanup(db.close)
        db.execute(discord.DELIVERY_SCHEMA)
        message_id = "123456789012345678"
        metadata = {"id": "webhook", "channel_id": discord.CHANNEL}
        with patch.object(discord, "webhook", return_value="https://example.invalid"), patch.object(
            discord, "discord", return_value=metadata,
        ) as transport:
            def timeout(url, body):
                nonlocal delivered
                delivered = {**body, "id": message_id, "timestamp": self.now.isoformat(), "channel_id": discord.CHANNEL, "webhook_id": "webhook"}
                raise TimeoutError()

            delivered = {}
            with self.assertRaises(TimeoutError):
                discord.send(db, "incident", "v1", {"embeds": [{"title": "New"}]}, post=timeout)
            self.assertEqual(delivered["content"], "")
            saved = json.loads(db.execute("SELECT expected FROM delivery_evidence").fetchone()[0])
            self.assertRegex(saved["local_ref"], r"^[a-f0-9]{32}$")
            self.assertNotIn(saved["local_ref"], json.dumps(delivered))
            with self.assertRaisesRegex(ValueError, "attempt changed"), db:
                discord.mark_sent(db, "incident", "v1", message_id, reference="stale")
            stale = dict(delivered, timestamp=(self.now - timedelta(minutes=5)).isoformat())
            transport.side_effect = [metadata, stale]
            with self.assertRaisesRegex(ValueError, "outside reservation"):
                discord.confirm_delivery(db, "incident", "v1", message_id)
            transport.reset_mock()
            transport.side_effect = [metadata, {**delivered, "embeds": [{"title": "Old"}]},
                                     metadata, delivered]
            with self.assertRaises(ValueError):
                discord.confirm_delivery(db, "incident", "v1", message_id)
            self.assertEqual(db.execute("SELECT status FROM deliveries").fetchone()[0], "pending")
            discord.confirm_delivery(db, "incident", "v1", message_id)
        self.assertEqual(db.execute("SELECT ref FROM delivery_refs").fetchone()[0], saved["local_ref"])
        self.assertEqual([len(call.args) for call in transport.call_args_list], [1, 1, 1, 1])
        self.assertEqual(db.execute("SELECT status FROM deliveries").fetchone()[0], "sent")



if __name__ == "__main__":
    unittest.main()
