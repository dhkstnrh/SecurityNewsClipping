import io
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime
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

    def test_reviewed_discord_uses_validation_and_deduplication(self):
        example = Path(__file__).resolve().parent / "examples"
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
            with patch.object(discord, "STATE", state), patch.object(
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
                self.assertEqual(main.main([*args, "--reviewed"]), 0)
                self.assertEqual(main.main([*args, "--reviewed"]), 0)
                self.assertEqual(transport.call_count, 3)
                upload.assert_called_once()


if __name__ == "__main__":
    unittest.main()
