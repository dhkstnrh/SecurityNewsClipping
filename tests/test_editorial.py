import io
import json
import sqlite3
import unittest
from contextlib import redirect_stdout
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from src import editorial
import schedule_health
import urgent_collector as collector
from urgent_collector import UTC
import urgent_discord as discord
from src.quality import save_week

NOW = datetime(2026, 12, 11, 4, tzinfo=UTC)
LINK = "[공식 조사 결과](https://example.org/disclosures/1)"
EVENT = {"event": "example-event", "revision": "scope-confirmed", "summary": "범위를 확인함 " + LINK, "official_at": NOW.isoformat()}
CARD = {"title": "보안 브리핑", "description": "1건", "fields": [
    {"event": EVENT["event"], "name": "[국내] 사건", "value": "• 영향 범위 확인\n• " + LINK}
], "events": [EVENT]}


class EditorialTest(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.db.execute(discord.DELIVERY_SCHEMA)
        self.addCleanup(self.db.close)

    def test_card_requires_direct_link_and_mobile_lengths(self):
        discord.briefing_payload(CARD, b"full report", strict=True)
        for value in ("• 출처 [링크](https://example.org/)", "• " + "가" * 721 + LINK,
                      "• 영향 확인\n" * 7 + "• " + LINK, LINK):
            with self.subTest(value=value), self.assertRaises(ValueError):
                discord.briefing_payload({**CARD, "fields": [{"name": "사건", "value": value}]},
                                         b"full report", strict=True)

    def test_friday_quality_boundary_and_idempotency(self):
        day = date(2026, 12, 11)
        self.db.execute("CREATE TABLE quality_scans (at TEXT, received INTEGER, duplicates INTEGER, sources TEXT)")
        self.db.executemany("INSERT INTO quality_scans VALUES (?, ?, ?, ?)", [
            ((NOW - timedelta(days=7)).isoformat(), 5, 2, json.dumps({"one": True, "two": False})),
            (NOW.isoformat(), 9, 8, json.dumps({"one": True})),
        ])
        self.db.executemany("INSERT INTO deliveries VALUES (?, ?, 'sent', ?, ?)", [
            (discord.brief_event(day, "1300"), step, NOW.isoformat(), str(number))
            for number, step in enumerate(("card", "report"), 1)
        ])
        save_week(self.db, day, discord.KST, UTC)
        self.db.execute("DELETE FROM quality_scans")
        save_week(self.db, day, discord.KST, UTC)
        report = json.loads(self.db.execute("SELECT measurements FROM weekly_quality").fetchone()[0])
        self.assertEqual((report["collected"], report["duplicates"]), (5, 2))
        self.assertEqual(report["scheduled_delivery"], {"planned": 14, "verified": 1})
        self.assertEqual(report["source_attempts"]["two"], {"attempted": 1, "successful": 0})
        self.assertIsNone(report["brief_selected"])

    def test_structured_urgent_completion_requires_receipts(self):
        slot = NOW.astimezone(discord.KST)
        run = {"scheduledFor": int(slot.timestamp() * 1000), "trigger": "scheduled", "status": "completed"}
        with TemporaryDirectory() as directory:
            path = Path(directory) / "blank.sqlite3"
            for output, expected in (
                ("URGENT_RESULT deferred", "deferred"),
                ("URGENT_RESULT deferred  \n\n원문 확인 보류", "deferred"),
                ("URGENT_RESULT sent\n\n요약", "completion_unverified"),
                ("URGENT_RESULT quiet\n\nDISCORD_RECEIPT incident v1", "completion_unverified"),
                ("URGENT_RESULT sent", "completion_unverified"),
                ("URGENT_RESULT sent_deferred\nDISCORD_RECEIPT incident v1", "ledger_missing"),
                ("URGENT_RESULT partial_failure", "partial_failure"),
            ):
                with self.subTest(output=output):
                    run["outputSnapshot"] = {"content": output}
                    self.assertEqual(schedule_health.slot_state([run], slot, urgent_state=path), expected)

    def test_historical_receipts_are_get_only_and_require_matching_bytes(self):
        day = date(2026, 12, 10)
        ids = [str(123456789012345 * 1000 + number) for number in (678, 679)]
        report = b"# Verified original"
        payload, _ = discord.validated_brief(day, "0730", CARD, report, historical=True)
        common = {"channel_id": discord.CHANNEL, "webhook_id": "mock-hook",
                  "timestamp": "2026-12-10T08:50:00+09:00", "content": ""}
        messages = [{"id": "mock-hook", "channel_id": discord.CHANNEL},
                    {**common, "id": ids[0], "embeds": payload["embeds"]},
                    {**common, "id": ids[1], "attachments": [
                        {"filename": "security-brief-2026-12-10-0730.md", "size": len(report),
                         "url": "https://cdn.discordapp.com/attachments/mock/report.md"}]}]
        with patch.object(discord, "webhook", return_value="https://example.org/mock"), patch.object(
            discord, "discord", side_effect=messages * 2,
        ) as transport, patch.object(discord, "download", side_effect=[(200, b"altered"), (200, report)]):
            with self.assertRaisesRegex(ValueError, "attachment content"):
                discord.recover_brief(self.db, day, "0730", CARD, report, ids)
            self.assertEqual(self.db.execute("SELECT count(*) FROM deliveries").fetchone()[0], 0)
            discord.recover_brief(self.db, day, "0730", CARD, report, ids)
        self.assertEqual(self.db.execute("SELECT count(*) FROM deliveries").fetchone()[0], 2)
        self.assertTrue(all(len(call.args) == 1 for call in transport.call_args_list))

    def test_real_delivery_path_dedup_correction_and_digest(self):
        calls = []
        def receipt(url, body=None):
            if body is None:
                return {"channel_id": discord.CHANNEL}
            calls.append(url)
            return {"channel_id": discord.CHANNEL, "id": str(123456789012345 * 1000 + 670 + len(calls)), **(body or {})}

        entries = editorial.manifest(CARD)
        with patch.object(discord, "webhook", return_value="mock"), patch.object(discord, "discord", receipt):
            with redirect_stdout(io.StringIO()):
                discord.send(self.db, EVENT["event"], EVENT["revision"], {}, entries=entries)
                with self.assertRaises(editorial.EventConflict):
                    discord.send(self.db, "daily:2026-12-11:1300", "card", {}, entries=entries)
                digest = editorial.manifest({"events": [{**EVENT, "mode": "digest"}]})
                discord.send(self.db, "daily:2026-12-11:1300", "card", {}, entries=digest)
                correction = editorial.manifest({"events": [{**EVENT, "mode": "correction", "revision": "corrected"}]})
                discord.send(self.db, EVENT["event"], "corrected", {}, entries=correction)
        self.assertEqual(len(calls), 3)
        actual = NOW + timedelta(days=7)
        self.assertEqual(len(editorial.timeline(self.db, actual)), 2)
        self.assertEqual(editorial.timeline(self.db, actual + timedelta(microseconds=1)), [])
        self.assertEqual(editorial.timeline(self.db, actual + timedelta(days=8)), [])

    def test_ambiguous_delivery_blocks_other_edition(self):
        entries = editorial.manifest(CARD)
        with patch.object(discord, "webhook", return_value="mock"), patch.object(
            discord, "discord", return_value={"channel_id": discord.CHANNEL}
        ):
            with self.assertRaises(TimeoutError):
                discord.send(self.db, EVENT["event"], EVENT["revision"], {}, entries=entries,
                             post=lambda *_: (_ for _ in ()).throw(TimeoutError()))
            with self.assertRaises(editorial.EventConflict):
                discord.send(self.db, "daily:2026-12-11:1300", "card", {}, entries=entries)
        self.assertEqual(editorial.timeline(self.db, datetime.now(UTC), scope="pending")[0]["status"], "pending")

    def test_friday_heading_and_cutoff(self):
        friday = date(2026, 12, 11)
        self.assertTrue(editorial.weekly_required(friday, "1300"))
        self.assertFalse(editorial.weekly_required(friday, "0730"))
        self.assertFalse(editorial.weekly_required(friday + timedelta(days=1), "1300"))
        report = "\n".join(["## 국내", "본문", editorial.WEEKLY] +
                           ["### " + title + "\n본문" for title in editorial.WEEK_SECTIONS])
        editorial.validate_weekly(report)
        with self.assertRaises(ValueError):
            discord.send_brief(self.db, friday, "1300", CARD, b"# Missing", strict=True)
        with self.assertRaises(ValueError):
            editorial.validate_weekly(report.replace("### 추세", "## 다른 섹션\n### 추세"))
        for broken in (report.replace("### 추세\n본문", "### 추세"),
                       report.replace("### 추세", "### 추적 과제", 1),
                       report.replace("## 국내\n본문", "## 국내")):
            with self.assertRaises(ValueError):
                editorial.validate_weekly(broken)

    def test_digest_cannot_appear_in_card_and_same_validation_rejects_sunday(self):
        card = {**CARD, "events": [{**EVENT, "mode": "digest"}]}
        monday = date(2026, 12, 14)
        with self.assertRaises(ValueError):
            discord.validated_brief(monday, "0730", card, b"report")
        with self.assertRaises(ValueError):
            discord.validated_brief(monday - timedelta(days=1), "0730", {**card, "fields": []}, b"report")
        discord.validated_brief(monday, "0730", {**card, "fields": []}, b"report")

    def test_new_report_layout_accepts_two_issues_and_rejects_editorial_regressions(self):
        report = (
            "# 정기판\n\n- **요약** 피해 범위를 확인했다.\n\n"
            "## 국내 (1건)\n\n### 사건 & 사고 (1건)\n\n"
            "#### 1. 기관 조사 발표\n> 2026-12-11 KST\n\n" + LINK + "\n\n---\n\n"
            "## 해외 (1건)\n\n### 업계 동향 & 트렌드 (1건)\n\n"
            "#### 2. 연구 결과\n> 2026-12-11 KST\n\n" + LINK + "\n"
        )
        day = date(2026, 12, 11)
        discord.validated_brief(day, "0730", CARD, report.encode())
        for invalid in (
            report.replace("- **요약** 피해 범위를 확인했다.", "1. 기관 조사 발표"),
            report.replace("#### 2.", "#### 1."),
            report.replace("### 사건 & 사고 (1건)", "### 사건 & 사고"),
            report.replace("> 2026-12-11 KST", "> 공개일 미정"),
            report.replace("\n---\n", "\n"),
            report.replace(LINK, "근거 없음", 1),
            "# 이슈 본문 없음",
        ):
            with self.subTest(report=invalid), self.assertRaises(ValueError):
                discord.validated_brief(day, "0730", CARD, invalid.encode())

    def test_canonical_alias_and_legacy_scope(self):
        original = {**EVENT, "aliases": ["alias-one"], "canonical_title": "Known Incident"}
        editorial.reserve(self.db, "original", "v1", editorial.manifest({"events": [original]}))
        for alternate in ({"event": "alias-one"}, {"event": "different", "aliases": [],
                                                   "canonical_title": "KNOWN-incident"}):
            with self.assertRaises(editorial.EventConflict):
                editorial.reserve(self.db, "second", "v1", editorial.manifest({"events": [{**original, **alternate}]}))
        self.db.execute("INSERT INTO deliveries VALUES ('legacy', 'v1', 'sent', ?, NULL)", (NOW.isoformat(),))
        self.assertEqual(editorial.timeline(self.db, NOW, scope="legacy")[0]["event"], "legacy")
        self.assertEqual(editorial.timeline(self.db, NOW), [])


class HealthTest(unittest.TestCase):
    def test_schedule_keeps_old_failure_and_checks_ledger_with_new_success(self):
        name, minutes = next(iter(schedule_health.SCHEDULES.items()))
        now = NOW.astimezone(collector.KST) + timedelta(hours=1)
        afternoon = schedule_health.expected_slot(now, minutes)
        morning = afternoon.replace(hour=7, minute=30)
        def run(slot, **extra):
            return {"trigger": "scheduled", "scheduledFor": int(slot.timestamp() * 1000),
                    "status": "completed", **extra}
        rows = [run(morning, error="already has an active writer"), run(afternoon)]
        with TemporaryDirectory() as path, sqlite3.connect(":memory:") as monitor:
            state = Path(path) / "absent.sqlite3"
            self.assertEqual(schedule_health.slot_state(rows, morning), "locked")
            self.assertEqual(schedule_health.slot_state(rows, afternoon, daily_state=state), "ledger_missing")
            snapshots = {name: {morning.isoformat(): "locked", afternoon.isoformat(): "ok"}}
            self.assertEqual(list(schedule_health.persist_snapshot(monitor, snapshots, now).values()), ["locked"])
            self.assertEqual(monitor.execute("SELECT first_issue FROM schedule_slots WHERE slot = ?",
                                             (morning.isoformat(),)).fetchone()[0], "locked")
            receipt = {"outputSnapshot": {"content": "DISCORD_RECEIPT incident rev"}}
            self.assertEqual(schedule_health.slot_state([run(afternoon, **receipt)], afternoon,
                                                        urgent_state=state), "ledger_missing")
            self.assertEqual(schedule_health.slot_state([run(afternoon)], afternoon,
                                                        urgent_state=state), "completion_unverified")

    def test_outage_repetition_threshold_and_recovery(self):
        with sqlite3.connect(":memory:") as db:
            error = {"test": {"error": "TimeoutError"}}
            self.assertEqual(collector.source_health(db, error, NOW)[0]["to"], "failed")
            for i in range(1, 5):
                self.assertEqual(collector.source_health(db, error, NOW + timedelta(hours=4 * i)), [])
            self.assertEqual(collector.source_health(db, error, NOW + timedelta(hours=20))[0]["to"], "long_outage")
            partial = {"test": {"partial": 1, "latest": {"utc": NOW.isoformat()}}}
            self.assertEqual(collector.source_health(db, partial, NOW + timedelta(hours=24)), [])
            partial["test"]["partial"] = 0
            self.assertEqual(collector.source_health(db, partial, NOW + timedelta(hours=25))[0]["to"], "ok")
            self.assertEqual(db.execute("SELECT streak FROM source_health").fetchone()[0], 0)

    def test_schedule_expected_and_notification_transition(self):
        now = NOW.astimezone(collector.KST) + timedelta(hours=1)
        minutes = (450, 780)
        scheduled = int(schedule_health.expected_slot(now, minutes).timestamp() * 1000)
        row = {"scheduledFor": scheduled, "trigger": "scheduled", "status": "dispatch_failed",
               "error": "The agent is not signed in."}
        self.assertEqual(schedule_health.run_state([row], now, minutes), "login_failed")
        self.assertEqual(schedule_health.run_state([{**row, "trigger": "manual"}], now, minutes), "missing")
        self.assertEqual(schedule_health.run_state([{**row, "status": "completed", "error": None}], now, minutes), "ok")
        with sqlite3.connect(":memory:") as db:
            self.assertTrue(schedule_health.transitions(db, {"test": "missing"}, now))
            self.assertFalse(schedule_health.transitions(db, {"test": "missing"}, now))
            self.assertEqual(schedule_health.transitions(db, {"test": "ok"}, now), {"test": "ok"})

    def test_dry_run_does_not_create_sqlite(self):
        from unittest.mock import patch
        import json
        with TemporaryDirectory() as path:
            base = Path(path)
            card, report, state = (base / name for name in ("card.json", "report.md", "state.sqlite3"))
            card.write_text(json.dumps(CARD), encoding="utf8")
            report.write_text(
                "# Example\n\n## 국내\n\n### 사건 & 사고 (1건)\n\n"
                "#### 1. 예시 사건\n> 2026-12-10 KST\n\n" + LINK + "\n",
                encoding="utf8",
            )
            with patch("sys.argv", ["brief", "--state", str(state), "brief", "2026-12-10", "1300",
                                    str(card), str(report), "--dry-run"]):
                with redirect_stdout(io.StringIO()):
                    self.assertEqual(discord.main(), 0)
            self.assertFalse(state.exists())


if __name__ == "__main__":
    unittest.main()
