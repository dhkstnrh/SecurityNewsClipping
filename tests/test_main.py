import io
import json
from contextlib import closing
from email import policy
from email.parser import BytesParser
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import main
import urgent_collector as collector
import urgent_discord as discord


class MainTest(unittest.TestCase):
    def test_cisco_fraction_and_date_boundaries(self):
        cases = [
            ("2026-12-10 22:30:25.0", collector.UTC, "2026-12-10T22:30:25+00:00"),
            ("2026-12-11T00:05:00.12+09:00", None, "2026-12-10T15:05:00.120000+00:00"),
            ("2026-12-31T23:59:59.1-02:00", None, "2027-01-01T01:59:59.100000+00:00"),
            ("2026-12-11T00:05:00.12345Z", None, "2026-12-11T00:05:00.123450+00:00"),
        ]
        for raw, fallback, expected in cases:
            with self.subTest(raw=raw):
                self.assertEqual(collector.timestamp(raw, fallback).isoformat(), expected)
        self.assertIsNone(collector.timestamp("2026-12-10 22:30:25.0"))
        self.assertIsNone(collector.timestamp("2026-02-30 22:30:25.0", collector.UTC))

    def test_scan_modes_and_operating_state_isolation(self):
        now = datetime.now(collector.UTC)
        candidate = collector.make_item(
            "cisco", "sample", "vendor", "https://www.cisco.com/example",
            "Critical advisory CVE-2026-12345", "", now, None, now,
        )
        self.assertIsNotNone(candidate)
        with TemporaryDirectory() as directory:
            state = Path(directory) / "operating.sqlite3"
            for flags in ([], ["--preview"], ["--scan"]):
                output = io.StringIO()
                with patch.object(collector, "STATE", state), patch.object(
                    collector, "scan_feeds", return_value={"cisco": ([candidate], {})},
                ), patch.object(discord, "run") as delivery, redirect_stdout(output):
                    self.assertEqual(main.main(flags), 0)
                delivery.assert_not_called()
                self.assertIn("Candidates: 1", output.getvalue())
                self.assertEqual("Unreviewed feed metadata" in output.getvalue(), flags != ["--scan"])
            self.assertFalse(state.exists())

    def test_source_failure_is_visible(self):
        output = io.StringIO()
        with patch.object(collector, "scan_feeds", return_value={
            "cisco": (None, {"error": "ValueError"}),
            "kisa": ([], {"partial": True}),
        }), redirect_stdout(output):
            self.assertEqual(main.main([]), 2)
        self.assertIn("cisco (ValueError), kisa (partial)", output.getvalue())

    def test_publisher_needs_config_and_rejects_oversized_input(self):
        with TemporaryDirectory() as directory:
            card = Path(directory) / "large.json"
            card.write_bytes(b"x" * (discord.MAX_CARD_BYTES + 1))
            with self.assertRaisesRegex(ValueError, "exceeds limit"):
                discord.main(["rank", str(card)])
            with patch.dict("os.environ", {"SECURITY_NEWS_PUBLISHER_MODE": "isolated"}, clear=True), \
                    patch.object(discord, "request_discord") as network:
                self.assertEqual(discord.run(["brief-resume", "2026-12-15", "0730"]), 2)
                network.assert_not_called()

    def test_scheduled_commands_publish_without_independent_approval(self):
        example = Path(__file__).resolve().parents[1] / "examples"
        card = example / "card.json"
        report = example / "report.md"
        event = json.loads(card.read_text(encoding="utf-8"))["events"][0]
        now = datetime(2026, 12, 11, 13, 10, tzinfo=collector.KST)
        hook_id = "123"
        channel = str(123456789012345 * 1000 + 678)
        target = "https://discord.com/api/" + f"webhooks/{hook_id}/test-token"
        posts = []

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return now.astimezone(tz)

        def transport(url, payload=None, content_type="application/json"):
            self.assertIn(url, (target, target + "?wait=true"))
            metadata = {"id": hook_id, "channel_id": channel}
            if payload is None:
                return metadata
            posts.append(content_type)
            receipt = {**metadata, "id": str(123456789012345 * 1000 + (679 if len(posts) == 2 else 678)),
                       "webhook_id": hook_id}
            if content_type == "application/json":
                body = json.loads(payload)
                self.assertEqual(body["allowed_mentions"], {"parse": []})
                return {**receipt, **body}
            headers = f"Content-Type: {content_type}\r\nMIME-Version: 1.0\r\n\r\n".encode()
            meta, attachment = list(BytesParser(policy=policy.default).parsebytes(headers + payload).iter_parts())
            data = attachment.get_payload(decode=True)
            self.assertEqual(data, report.read_bytes())
            body = json.loads(meta.get_payload(decode=True))
            self.assertEqual(body["allowed_mentions"], {"parse": []})
            return {**receipt, "content": body["content"],
                    "attachments": [{"filename": attachment.get_filename(), "size": len(data)}]}

        with TemporaryDirectory() as directory:
            root = Path(directory)
            env = root / ".env"
            env.write_text(f"DISCORD_WEBHOOK_URL={target}\nDISCORD_CHANNEL_ID={channel}\n", encoding="utf-8")
            from tests.test_audit import scheduled_fixture
            card, report = scheduled_fixture(root, card, report)
            daily_state = root / "daily.sqlite3"
            alert_state = root / "alert.sqlite3"
            candidate = "a" * 64
            with closing(collector.connect(alert_state)) as db:
                with db:
                    db.execute("INSERT INTO candidates VALUES (?, 'fixture', ?, '{}', NULL)",
                               (candidate, now.isoformat()))
                claim = collector.claim_reviews(db, now.astimezone(collector.UTC))["claim"]
            discord.publisher_settings.cache_clear()
            self.addCleanup(discord.publisher_settings.cache_clear)
            with patch.dict("os.environ", {}, clear=True), patch.object(discord, "CHANNEL", ""), \
                    patch.object(discord, "__file__", str(root / "urgent_discord.py")), \
                    patch.object(discord, "datetime", Clock), patch.object(
                        discord, "request_discord", side_effect=transport) as mock, redirect_stdout(io.StringIO()):
                brief = ["--state", str(daily_state), "brief", "2026-12-11", "1300", str(card), str(report),
                         "--scheduled"]
                early = [*brief]
                early[4] = "0730"
                self.assertEqual(discord.run(early), 2)
                self.assertFalse(daily_state.exists())
                mock.assert_not_called()
                with patch.object(discord, "request_discord", return_value={"channel_id": "other", "id": hook_id}) as wrong:
                    self.assertEqual(discord.run(brief), 2)
                    wrong.assert_called_once_with(target, None)
                self.assertEqual(discord.run(brief), 0)
                self.assertEqual(discord.run(brief), 0)
                self.assertEqual(len(posts), 2)
                statuses = {row["revision"]: row["status"] for row in discord.read_deliveries(
                    daily_state, "daily:2026-12-11:1300")}
                self.assertEqual(statuses, {"card": "sent", "report": "sent"})

                from src import audit
                audit.save(root / "judge.json", audit.read(example / "audit.json")["judgement"])
                with patch("sys.argv", ["audit", "evaluate", str(root), str(root / "judge.json"), str(daily_state)]):
                    audit.main()
                self.assertEqual(audit.read(root / "evaluation.json")["included"], [1, 1])
                alert = ["--state", str(alert_state), "post", event["event"], event["revision"], str(card),
                         "--claim", claim, "--candidate", candidate]
                self.assertEqual(discord.run([*alert[:-1], "b" * 64]), 2)
                self.assertEqual(len(posts), 2)
                self.assertEqual(discord.run(alert), 0)
                self.assertEqual(discord.run(alert), 0)
                self.assertEqual(len(posts), 3)
                rows = discord.read_deliveries(alert_state, event["event"], revision=event["revision"])
                self.assertEqual(rows[0]["status"], "sent")

    def test_reviewed_discord_uses_validation_and_deduplication(self):
        example = Path(__file__).resolve().parents[1] / "examples"
        args = ["--discord", "2026-12-11", "1300", str(example / "card.json"), str(example / "report.md")]
        metadata = {"channel_id": discord.CHANNEL}

        def card_reply(url, body=None):
            if body is None:
                return metadata
            return {**metadata, "id": "123456789012345678", **body}

        def report_reply(url, payload):
            filename, content, reference = payload
            return {**metadata, "id": "123456789012345679", "content": reference,
                    "attachments": [{"filename": filename, "size": len(content)}]}

        with TemporaryDirectory() as directory:
            state = Path(directory) / "deliveries.sqlite3"
            with patch.dict("os.environ", {"SECURITY_NEWS_PUBLISHER_MODE": "isolated"}, clear=True), \
                    patch.object(discord, "STATE", state), patch.object(
                discord, "webhook", return_value="https://example.invalid",
            ), patch.object(
                discord, "briefing_today", return_value=discord.date.fromisoformat(args[1]),
            ), patch.object(discord, "discord", side_effect=card_reply) as transport, patch.object(
                discord, "multipart_report", side_effect=report_reply,
            ) as upload, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
                with self.assertRaises(SystemExit) as missing_review:
                    main.main(args)
                self.assertEqual(missing_review.exception.code, 2)
                self.assertFalse(state.exists())
                invalid = ["--discord", "2026-12-11", "1300", args[4], args[4], "--reviewed"]
                self.assertEqual(main.main(invalid), 2)
                transport.assert_not_called()
                upload.assert_not_called()
                self.assertEqual(main.main([*args, "--reviewed"]), 2)
                self.assertFalse(state.exists())
                approved = discord.review_digest("brief", args[1], args[2],
                                                 (example / "card.json").read_bytes(),
                                                 (example / "report.md").read_bytes())
                command = [*args, "--reviewed", "--approved-sha256", approved]
                self.assertEqual(main.main(command), 0)
                self.assertEqual(main.main(command), 0)
                self.assertEqual(transport.call_count, 3)
                upload.assert_called_once()


if __name__ == "__main__":
    unittest.main()
