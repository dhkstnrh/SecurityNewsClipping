import json
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tools import restore_schedule as restore
from tools import rotation_check as rotation
import schedule_health as health
import urgent_discord as discord
from src.session_review import observe
from urgent_collector import KST, connect

NOW = datetime(2026, 12, 11, 14, tzinfo=KST)
NAMES = list(health.SCHEDULES)


def job(name=NAMES[0]):
    return {"id": "original", "name": name, "enabled": True, "executionTargetType": "local",
            "nextRunAt": int((NOW + timedelta(hours=1)).timestamp() * 1000),
            "bot": {"botId": "bot", "runsIn": "chat", "resultsTo": "none", "chat": {"sessionId": "old"}}}


def run(i, **changes):
    return {"id": f"run-{i}", "chatSessionId": "old", "trigger": "scheduled",
            "scheduledFor": i + 1, "dispatchedAt": i + 2, "status": "completed",
            "outputSnapshot": {"content": "URGENT_RESULT quiet"}, **changes}


class ScheduleOperationsTest(unittest.TestCase):
    def test_threshold_dedup_exclusions_and_isolation(self):
        with closing(sqlite3.connect(":memory:")) as db:
            completed = [run(i) for i in range(59)]
            skipped = run(200)
            skipped["status"] = "skipped_precheck"
            empty = run(201)
            empty["outputSnapshot"]["content"] = "NO_REPLY"
            duplicate = run(43)
            duplicate["id"] = "retry"
            moved = run(202)
            moved["chatSessionId"] = "other"
            status = observe(db, job(NAMES[1]), completed + [skipped, empty, duplicate, moved], NOW, False)
            self.assertEqual(status["reviews"], 59)
            self.assertFalse(status["replacement_recommended"])
            status = observe(db, job(NAMES[1]), [run(59)], NOW, False)
            self.assertEqual(status["reviews"], 60)
            self.assertTrue(status["replacement_recommended"])
            new_job = job(NAMES[1])
            new_job["bot"]["chat"]["sessionId"] = "other"
            self.assertEqual(observe(db, new_job, [], NOW, False)["reviews"], 0)

    def test_only_explicit_context_errors_and_distinct_daily_editions(self):
        with closing(sqlite3.connect(":memory:")) as db:
            failed = run(1)
            failed.update(status="failed", error="context_length_exceeded")
            ignored = run(2)
            ignored.update(status="failed", error="login failed")
            status = observe(db, job(), [failed, failed, ignored], NOW, True)
            self.assertEqual(status["context_limits"], 1)
            self.assertFalse(status["replacement_recommended"])
            second = {**failed, "id": "another", "scheduledFor": 3}
            edition = {"outputSnapshot": {"content": "DAILY_REVIEW 2026-12-11 1300"}}
            scheduled = int(NOW.replace(hour=13).timestamp() * 1000)
            status = observe(db, job(), [second, {**run(4), **edition, "scheduledFor": scheduled},
                                        {**run(5), **edition, "trigger": "manual"}], NOW, True)
            self.assertEqual(status["context_limits"], 2)
            self.assertEqual(status["reviews"], 1)
            self.assertTrue(status["replacement_recommended"])

    def test_rotation_checks_open_owned_exclusive_chat_writer_and_pending(self):
        with TemporaryDirectory() as directory, closing(connect(Path(directory) / "db")) as db:
            jobs = [job()]
            chats = [{"id": "old"}, {"id": "new"}, {"id": "home", "home": True}]
            failed = [{**run(i), "status": "failed", "error": "context_window_exceeded"} for i in range(2)]
            observe(db, jobs[0], failed, NOW, True)

            def assess(proposed="new", runs=failed):
                return rotation.check(db, jobs, chats, "bot", "original", "old", proposed, runs, NOW)

            self.assertEqual(assess()["issues"], [])
            self.assertIn("both_writers_idle", assess()["operator_must_verify"])
            self.assertIn("chat_not_distinct_open_and_owned", assess("home")["issues"])
            self.assertIn("active_or_unknown_run", assess(runs=[{"status": "running"}])["issues"])
            db.execute(discord.DELIVERY_SCHEMA)
            db.execute("INSERT INTO deliveries VALUES ('event', 'v1', 'pending', ?, NULL)", (NOW.isoformat(),))
            self.assertIn("unconfirmed_delivery", assess()["issues"])
            db.execute(discord.BRIEF_SCHEMA)
            db.execute("INSERT INTO briefing_payloads VALUES ('daily:fixture','{}','example')")
            db.execute("INSERT INTO deliveries VALUES ('daily:fixture','card','sent','date','known')")
            self.assertIn("unfinished_brief", assess()["issues"])
            db.execute("INSERT INTO deliveries VALUES ('daily:fixture','report','abandoned_unverified','date',NULL)")
            self.assertNotIn("unfinished_brief", assess()["issues"])
            self.assertIn("ledger_unverified", assess()["warnings"])
            jobs.append({**job(NAMES[1]), "id": "other"})
            self.assertIn("chat_shared_with_another_schedule", assess()["issues"])

    def test_isolated_monitor_persists_slots_and_current_gate_uses_scheduled_time(self):
        def stamp(time):
            return int(time.timestamp() * 1000)
        cutoff = NOW.replace(hour=13)
        late = cutoff + timedelta(minutes=20)
        completed = {"id": "finished", "trigger": "scheduled", "scheduledFor": stamp(cutoff),
                     "startedAt": stamp(late), "status": "completed"}
        current = {**completed, "status": "running"}
        self.assertEqual(health.gate_slot([current], late), cutoff)
        self.assertEqual(health.slot_state([completed], cutoff), "delayed")
        with TemporaryDirectory() as directory:
            state = Path(directory) / "isolated.sqlite3"
            recent = job()
            recent["createdAt"] = stamp(cutoff)
            with patch.object(health, "orca", side_effect=lambda command, *args, **kwargs: (
                {"automations": [recent]} if command == "list" else {"runs": [completed]}
            )):
                health.monitor(NOW, state, "fake")
            with closing(sqlite3.connect(state)) as db:
                self.assertEqual(db.execute("SELECT status FROM schedule_slots WHERE slot=?",
                                            (cutoff.isoformat(),)).fetchone(), ("delayed",))
            self.assertEqual(discord.brief_gate(state, late, cutoff), 0)
            self.assertEqual(discord.brief_gate(state, late + timedelta(seconds=1), cutoff), 3)

    def test_weekly_report_is_generated_by_receipt_confirmation(self):
        with closing(sqlite3.connect(":memory:")) as db:
            for schema in (discord.DELIVERY_SCHEMA, discord.BRIEF_SCHEMA, discord.EVIDENCE_SCHEMA):
                db.execute(schema)
            event = discord.brief_event(NOW.date(), "1300")
            with db:
                db.executemany("INSERT INTO deliveries VALUES (?, ?, ?, ?, ?)", [
                    (event, "card", "sent", NOW.isoformat(), "mock-card"),
                    (event, "report", "pending", NOW.isoformat(), None),
                ])
            with db:
                discord.mark_sent(db, event, "report", "mock-report")
            with db:
                discord.mark_sent(db, event, "report", "mock-report")
            results = db.execute("SELECT measurements FROM weekly_quality").fetchall()
            self.assertEqual(len(results), 1)
            self.assertEqual(json.loads(results[0][0])["scheduled_delivery"], {"verified": 1, "planned": 14})

    def test_urgent_precheck_preserves_collector_exit_and_error_categories(self):
        with TemporaryDirectory() as directory:
            state = str(Path(directory) / "isolated.sqlite3")
            with patch.object(sys, "argv", ["schedule_health.py", "--urgent-scan", "--state", state]), \
                    patch.object(health, "monitor") as monitor, \
                    patch.object(health.subprocess, "run", return_value=subprocess.CompletedProcess([], 3)) as scan:
                self.assertEqual(health.main(), 3)
            self.assertEqual(monitor.call_args.args[1], Path(state))
            self.assertEqual(scan.call_args.args[0][-3:], ["--state", state, "scan"])
            run_row = {
                "trigger": "scheduled", "status": "skipped_precheck", "scheduledFor": int(NOW.timestamp() * 1000),
                "precheckResult": {"exitCode": 3, "stderr": 'collector error: OperationalError'},
            }
            self.assertEqual(health.slot_state([run_row], NOW, urgent_state=Path(state)), "precheck_error")
            run_row["precheckResult"]["stderr"] = '{"failed_sources":["example"]}'
            self.assertEqual(health.slot_state([run_row], NOW, urgent_state=Path(state)), "source_partial")

    def test_restore_preview_and_disabled_create_use_same_prompt_and_safety_options(self):
        for edition, marker, timeout in (("daily", "daily_prompt.txt", "60"),
                                         ("urgent", "URGENT_RESULT", "45")):
            with self.subTest(edition=edition):
                args = [edition, "--bot", "test-bot", "--chat", "test-chat", "--orca-cli", sys.executable]
                output = subprocess.check_output([sys.executable, "-B", "restore_schedule.py", *args])
                cmd = json.loads(output)
                self.assertEqual(cmd[cmd.index("--prompt") + 1], restore.schedule_prompt(edition))
                self.assertIn(marker, cmd[cmd.index("--prompt") + 1])
                self.assertIn("--disabled", cmd)
                self.assertEqual(cmd[cmd.index("--precheck-timeout") + 1], timeout)
                with patch.object(sys, "argv", ["restore_schedule.py", *args, "--create-disabled"]), \
                        patch.object(restore.subprocess, "run") as mock_cli:
                    restore.main()
                self.assertEqual(mock_cli.call_args_list[0].args[0][1:3], ["automations", "trigger-options"])
                self.assertEqual(mock_cli.call_args_list[1].args[0], cmd)

    def test_existing_edit_keeps_target_and_recovers_partial_update(self):
        spec = json.loads((restore.ROOT / "schedules" / "daily.json").read_text(encoding="utf-8"))
        original = {**job(), "rrule": spec["trigger"], "timezone": spec["timezone"],
                    "missedRunGraceMinutes": 20, "prompt": "old", "precheck": {"command": "old-check", "timeoutSeconds": 60}}
        actual = original.copy()
        edits = []
        partial = False

        def fake_cli(command, *args, **kwargs):
            if command == "trigger-options":
                return {}
            if command == "list":
                return {"bots": [{"name": "test-bot", "id": "bot"}]}
            if command == "show":
                return {"automation": actual.copy()}
            self.assertEqual(args[0], "original")
            self.assertEqual(args[1::2], ("--prompt", "--precheck"))
            edits.append((args[2], args[4]))
            actual["prompt"] = args[2]
            if not partial or args[2] == "old":
                actual["precheck"] = {**actual["precheck"], "command": args[4]}
            if partial and args[2] == "new":
                raise subprocess.TimeoutExpired("orca", 7)
            return {}

        def edit():
            return restore.edit_existing("fake", "original", "test-bot", "old", spec, "new", "new-check")

        with patch.object(restore, "orca", side_effect=fake_cli):
            self.assertEqual(edit()["prompt"], "new")
            self.assertEqual(edit()["bot"]["chat"]["sessionId"], "old")
            self.assertEqual(edits, [("new", "new-check")])
            partial = True
            actual.update(original)
            with self.assertRaisesRegex(RuntimeError, "partial edit reverted"):
                edit()
            self.assertEqual(actual, original)
            self.assertEqual(edits[-2:], [("new", "new-check"), ("old", "old-check")])
