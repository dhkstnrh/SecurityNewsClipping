import json
import io
import sqlite3
import time
import unittest
from contextlib import closing
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from urllib.error import HTTPError

import daily_feeds as daily
import urgent_collector as feeds
import urgent_discord as send
from src import checkpoints, editorial, mobile

NOW = datetime(2026, 12, 11, 13, tzinfo=feeds.KST)
SLOT = "daily:2026-12-11:1300"
ROOT = Path(__file__).resolve().parents[1]


class Candidate(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name) / "isolated.db"
        self.card = json.loads((ROOT / "examples/card.json").read_bytes())
        self.report = (ROOT / "examples/report.md").read_text(encoding="utf8")
        self.db = sqlite3.connect(self.state)
        self.addCleanup(self.db.close)
        self.db.execute(send.DELIVERY_SCHEMA)
        self.db.execute(send.EVIDENCE_SCHEMA)
        self.db.execute(send.BRIEF_SCHEMA)

    def test_cutoff_and_depth(self):
        with patch.object(daily, "scan_feeds") as scan:
            with self.assertRaisesRegex(ValueError, "before cutoff"):
                daily.collect(self.state, NOW.date(), "1300", NOW - timedelta(seconds=1))
            scan.assert_not_called()
            scan.return_value = {"msrc": ([{"source": "msrc", "published": NOW.isoformat(),
                                            "updated": None, "url": "one"}], {})}
            with patch("tempfile.tempdir", str(self.state.parent)):
                result = daily.collect(self.state, NOW.date(), "1300", NOW, pages=True)
            stats = result["sources"]["msrc"]
            self.assertEqual(stats["status"], "ok")
            self.assertTrue(stats["coverage_unknown"])
            page = result["pages"][0]
            self.assertEqual(json.loads(Path(page["index"]).read_bytes())[3],
                             json.loads(Path(page["file"]).read_bytes())[0]["url"])

            with patch("tempfile.tempdir", str(self.state.parent)):
                bad = deepcopy(result)
                bad["pages"][0]["file"] = str(self.state)
                with self.assertRaises(ValueError):
                    checkpoints.cleanup(bad)
                checkpoints.cleanup(result)
                self.assertFalse(Path(page["file"]).exists())
                self.assertTrue(self.state.exists())

    def test_failure_and_late_overlap_only_after_complete_receipts(self):
        self.db.executemany("INSERT INTO deliveries VALUES (?,?,?, ?,?)",
                            [(SLOT, step, "sent", "date", step) for step in ("card", "report")])
        data = self.card["collection"]
        data["sources"]["msrc"][0] = "failed"
        data["sources"]["github"][0] = "ok"
        data["coverage"]["github"][0] = False
        data["sources"]["geeknews"][0] = "ok"
        data["coverage"]["geeknews"][0] = True
        next_day = NOW + timedelta(days=1)
        checkpoints.stage(self.db, SLOT, data)
        self.db.commit()
        self.assertFalse(checkpoints.prior_checks(self.state, next_day)[0])
        checkpoints.complete(self.db, SLOT, NOW)
        self.db.commit()
        def batch(name):
            return ([dict(source=name, url=name + str(hours), updated=None,
                          published=(NOW - timedelta(hours=hours)).isoformat()) for hours in (0, 1, 4)], {})
        with patch.object(daily, "scan_feeds", return_value={k: batch(k) for k in ("msrc", "github", "geeknews")}):
            result = daily.collect(self.state, next_day.date(), "1300", next_day)
        self.assertEqual(result["sources"]["msrc"]["selected"], 3)
        self.assertEqual(result["sources"]["github"]["selected"], 2)
        self.assertEqual(result["sources"]["geeknews"]["selected"], 2)
        self.assertEqual({r["window_status"] for r in result["articles"]}, {"late_overlap_verify"})

    def test_paging_and_next_page_failure(self):
        def page(start, size):
            return json.dumps([dict(ghsa_id=str(n), summary="fixture", published_at=NOW.isoformat(),
                                    html_url=f"https://github.com/advisories/{n}",
                                    updated_at=(NOW - timedelta(minutes=n)).isoformat())
                               for n in range(start, start + size)]).encode()
        for second, size, partial in [((200, page(49, 3)), 53, False), (TimeoutError(), 50, True),
                                      ((200, page(0, 50)), 50, True)]:
            stats = {}
            def respond(url, deadline, trace):
                if "&after=" not in url:
                    trace["link"] = f'<{url}&after=next%3D>; rel="next"'
                    return 200, page(0, 50)
                self.assertTrue(url.endswith("&after=next%3D"))
                if isinstance(second, Exception):
                    raise second
                return second
            with patch.object(feeds, "download", side_effect=respond) as get:
                rows = feeds.fetch("github", NOW, telemetry=stats, daily=True, since=NOW - timedelta(hours=1))
            self.assertEqual(get.call_count, 2)
            self.assertEqual(len(rows), size)
            self.assertEqual(bool(stats["github"].get("partial")), partial)

    def test_cursor_boundary_and_invalid_next(self):
        data = json.dumps([dict(ghsa_id=str(i), summary="fixture", published_at=NOW.isoformat(),
                                html_url=f"https://github.com/advisories/{i}", updated_at=NOW.isoformat())
                           for i in range(50)]).encode()
        for bad, calls in [(True, 1), (False, 2)]:
            def download(url, deadline, trace):
                target = "https://example.org/" if bad else url.split("&after=")[0]
                trace["link"] = f'<{target}&after=test>; rel="next"'
                return 200, data
            stats = {}
            with patch.object(feeds, "download", side_effect=download) as get:
                rows = feeds.fetch("github", NOW, telemetry=stats, daily=True, since=NOW)
            self.assertEqual((len(rows), get.call_count), (50, calls))
            self.assertTrue(stats["github"]["partial"])

    def test_cursor_repeat_with_distinct_body_and_empty_page(self):
        def page(first, size=50):
            return json.dumps([dict(ghsa_id=str(i), summary="fixture", published_at=NOW.isoformat(),
                                    html_url=f"https://github.com/advisories/{i}", updated_at=NOW.isoformat())
                               for i in range(first, first + size)]).encode()
        for second, expected, limit in ((page(50), 100, "invalid_or_repeated_cursor"),
                                        (b"[]", 50, "empty_cursor_page")):
            calls = 0
            def respond(url, deadline=None, trace=None):
                nonlocal calls
                calls += 1
                trace["link"] = f'<{url.split("&after=")[0]}&after=same>; rel="next"'
                return 200, page(0) if calls == 1 else second
            with patch.object(feeds, "download", side_effect=respond):
                stats = {}
                rows = feeds.fetch("github", NOW, telemetry=stats, daily=True, since=NOW)
            self.assertEqual((len(rows), stats["github"]["limit"]), (expected, limit))

    def test_full_page_without_cursor_and_rate_limit(self):
        page = json.dumps([dict(ghsa_id=str(i), summary="fixture", published_at=NOW.isoformat(),
                                html_url=f"https://github.com/advisories/{i}", updated_at=NOW.isoformat())
                           for i in range(50)]).encode()
        with patch.object(feeds, "download", return_value=(200, page)):
            stats = {}
            self.assertEqual(len(feeds.fetch("github", NOW, telemetry=stats, daily=True, since=NOW)), 50)
            self.assertEqual(stats["github"]["limit"], "missing_cursor")
        failure = HTTPError("https://api.github.com", 403, "rate limit", {}, io.BytesIO())
        with patch.object(feeds, "download", side_effect=failure):
            stats = {}
            self.assertIsNone(feeds.fetch("github", NOW, telemetry=stats, daily=True, since=NOW))
            self.assertEqual(stats["github"]["error"], "RateLimit:403")
        def second(url, deadline=None, trace=None):
            if "after=" in url:
                raise HTTPError(url, 403, "rate limit", {}, io.BytesIO())
            trace["link"] = f'<{url}&after=next>; rel="next"'
            return 200, page
        with patch.object(feeds, "download", side_effect=second):
            stats = {}
            self.assertEqual(len(feeds.fetch("github", NOW, telemetry=stats, daily=True, since=NOW)), 50)
            self.assertEqual(stats["github"]["error"], "NextPage:HTTPError:403")

    def test_scan_deadline_preserves_first_page(self):
        page = json.dumps([dict(ghsa_id=str(i), summary="fixture", published_at=NOW.isoformat(),
                                html_url=f"https://github.com/advisories/{i}", updated_at=NOW.isoformat())
                           for i in range(50)]).encode()
        def respond(url, deadline=None, trace=None):
            if "after=" in url:
                time.sleep(2)
            else:
                trace["link"] = f'<{url}&after=next>; rel="next"'
            return 200, page
        from src import trends
        with patch.object(feeds, "FEEDS", {"github": feeds.FEEDS["github"]}), \
             patch.object(feeds, "DAILY_FEEDS", {}), patch.object(trends, "DAILY", {}), \
             patch.object(feeds, "SCAN_SECONDS", 1.5), patch.object(feeds, "download", side_effect=respond):
            batch, stats = feeds.scan_feeds(NOW, daily=True, github_since=NOW)["github"]
        self.assertEqual(len(batch), 50)
        self.assertEqual(stats["limit"], "pages_or_deadline")

    def test_geeknews_failure_gap_survives_unknowns(self):
        base = deepcopy(self.card["collection"])
        for i, state in enumerate(("ok", "failed", "ok", "ok", "ok")):
            when = NOW + timedelta(hours=i * 6)
            data = deepcopy(base)
            data["start"] = (when - timedelta(hours=6)).isoformat()
            data["cutoff"] = when.isoformat()
            data["sources"]["geeknews"] = [state, when.isoformat()]
            data["coverage"]["geeknews"] = [i >= 1, (when - timedelta(hours=2)).isoformat() if state == "ok" else None,
                                               (when - timedelta(hours=6)).isoformat(), False]
            event = f"daily:test:{i}"
            self.db.executemany("INSERT INTO deliveries VALUES (?,?,'sent',?,?)",
                                [(event, step, when.isoformat(), step+str(i)) for step in ("card", "report")])
            checkpoints.stage(self.db, event, data)
            checkpoints.complete(self.db, event, when)
            self.db.commit()
            if i >= 2:
                gaps = {}
                checks, _ = checkpoints.prior_checks(self.state, when + timedelta(seconds=1), gaps=gaps)
                self.assertEqual(checks["geeknews"], when)
                self.assertEqual(gaps["geeknews"][0], (NOW).isoformat())
        when += timedelta(hours=6)
        data = deepcopy(base)
        data["start"] = (when - timedelta(hours=6)).isoformat()
        data["cutoff"] = when.isoformat()
        data["sources"]["geeknews"] = ["ok", when.isoformat()]
        data["coverage"]["geeknews"] = [True, (when - timedelta(hours=2)).isoformat(),
                                           data["start"], False]
        data["searches"] = {"coverage:geeknews": {"result": "없음"}}
        event = "daily:test:closed"
        self.db.executemany("INSERT INTO deliveries VALUES (?,?,'sent',?,?)",
                            [(event, step, when.isoformat(), step) for step in ("card", "report")])
        checkpoints.stage(self.db, event, data)
        checkpoints.complete(self.db, event, when)
        self.db.commit()
        self.assertEqual(self.db.execute("SELECT closed_reason FROM coverage_gaps WHERE event=? AND source='geeknews'",
                                         (event,)).fetchone()[0], "검색 확인")
        gaps = {}
        checkpoints.prior_checks(self.state, when + timedelta(seconds=1), gaps=gaps)
        self.assertNotIn("geeknews", gaps)
        later = when + timedelta(hours=6)
        data["start"], data["cutoff"] = when.isoformat(), later.isoformat()
        data["coverage"]["geeknews"][2] = when.isoformat()
        data["coverage"]["geeknews"][1] = (when + timedelta(hours=2)).isoformat()
        data["searches"] = {}
        checkpoints.stage(self.db, "daily:test:new", data)
        self.assertEqual(self.db.execute("SELECT start FROM coverage_gaps WHERE event='daily:test:new' AND source='geeknews'").fetchone()[0],
                         when.isoformat())

    def test_expired_gap_keeps_recent_failure(self):
        for event, cutoff, lower in (("daily:old", NOW - timedelta(days=6), NOW - timedelta(days=8)),
                                     ("daily:new", NOW, NOW - timedelta(hours=12))):
            data = deepcopy(self.card["collection"])
            data["start"], data["cutoff"] = lower.isoformat(), cutoff.isoformat()
            data["sources"]["geeknews"] = ["failed", cutoff.isoformat()]
            data["coverage"]["geeknews"] = [True, None, lower.isoformat(), False]
            self.db.executemany("INSERT INTO deliveries VALUES (?,?,'sent',?,?)",
                                [(event, step, cutoff.isoformat(), step + event) for step in ("card", "report")])
            checkpoints.stage(self.db, event, data)
            checkpoints.complete(self.db, event, cutoff)
            self.db.commit()
        records = self.db.execute("SELECT start,end,closed_reason FROM coverage_gaps WHERE event='daily:new' AND source='geeknews' ORDER BY rowid").fetchall()
        self.assertEqual(len(records), 2)
        self.assertEqual(records[0][2], "7일 경과")
        self.assertEqual(records[1][0], (NOW - timedelta(days=7)).isoformat())
        self.assertIsNone(records[1][2])
        self.assertEqual(records[1][1], NOW.isoformat())
        gaps = {}
        checkpoints.prior_checks(self.state, NOW + timedelta(seconds=1), gaps=gaps)
        self.assertEqual(gaps["geeknews"], list(records[1][:2]))

    def test_unsorted_atom_keeps_candidates(self):
        from src import trends
        entries = "".join(f"<entry><title>sample {i}</title><id>https://news.hada.io/topic?id={i}</id>"
                          f"<published>{(NOW + timedelta(minutes=i)).isoformat()}</published></entry>"
                          for i in (1, 2))
        stats = dict(parsed=0, latest=None)
        self.assertEqual(len(list(trends.parse("geeknews", ("<feed>"+entries+"</feed>").encode(),
                                               NOW, stats, None))), 2)
        self.assertTrue(stats["partial"])

    def test_discovery_gap(self):
        row = dict(coverage_unknown=True, oldest=None, review_from=NOW.isoformat(),
                   checked_at=NOW.isoformat(), limit=None, error=None, status="ok")
        tasks = daily.coverage_tasks({"github-trending": row, "geeknews": row,
                                     "github": dict(row, coverage_unknown=False)}, NOW)
        self.assertEqual(set(tasks), {"github-trending", "geeknews"})
        self.assertIsNone(tasks["github-trending"]["oldest"])
        self.assertIn("/new", tasks["geeknews"]["action"])

    def test_limits_distinct_from_outage(self):
        stats = {}
        self.assertEqual(len(list(feeds.limited_rows(range(12001), stats, None, "msrc"))), 12000)
        self.assertEqual(stats["limit"], "rows")
        for i in range(6):
            feeds.source_health(self.db, {"msrc": stats}, NOW + timedelta(hours=i))
        self.assertEqual(self.db.execute("SELECT status FROM source_health").fetchone()[0], "limited")
        telemetry = {}
        with patch.object(feeds, "download", side_effect=ValueError("feed exceeds limit")) as get:
            feeds.fetch("msrc", NOW, telemetry=telemetry)
            self.assertEqual(get.call_args.kwargs["max_bytes"], 8 * 1024 * 1024)
        self.assertTrue(telemetry["msrc"]["near_limit"])
        self.assertEqual(telemetry["msrc"]["limit"], "bytes")

    def test_scheduled_period_layout_and_observation(self):
        window = editorial.briefing_window(self.state, NOW.date(), "1300")
        def validate(card):
            checkpoints.validate(card, self.report, window, NOW + timedelta(minutes=1))
        validate(self.card)
        for bad in [dict(self.card, layout=None), dict(self.card, title="unrelated"),
                    dict(self.card, collection={}), dict(self.card, description="wrong")]:
            with self.assertRaises(ValueError):
                validate(bad)
        self.card["collection"]["sources"]["msrc"][1] = (NOW - timedelta(seconds=1)).isoformat()
        with self.assertRaises(ValueError):
            validate(self.card)

    def test_trim_and_priority(self):
        self.card["description"] += "\n"
        self.card["fields"][0]["name"] += " "
        embed = send.briefing_payload(self.card, self.report.encode(), strict=True)["embeds"][0]
        self.assertFalse(embed["description"].endswith("\n"))
        self.assertFalse(embed["fields"][0]["name"].endswith(" "))
        self.card["events"].append(dict(self.card["events"][0], event="other", immediate_action="review"))
        with self.assertRaisesRegex(ValueError, "missing critical"):
            mobile.render(self.card)

    def test_manual_reconciliation_and_late_verified_receipt(self):
        entries = editorial.manifest(self.card, official=True)
        with self.db:
            editorial.reserve(self.db, SLOT, "card", entries)
            self.db.execute("INSERT INTO deliveries VALUES (?, 'card','pending','date',NULL)", (SLOT,))
            self.db.execute("INSERT INTO delivery_evidence VALUES (?, 'card',?)",
                            (SLOT, json.dumps(dict(content="fixture", embeds=[], webhook_id="mock"))))
        with self.assertRaises(editorial.EventConflict):
            send.preview_status(self.state, entries)
        with patch("sys.stdin.isatty", return_value=False):
            self.assertEqual(send.run(["--state", str(self.state), "abandon-unverified", SLOT, "card",
                                      "--reviewer", "fixture", "--reason", "reviewed", "--evidence", "case-1234", "--accept-duplicate-risk"]), 2)
        with self.assertRaises(ValueError):
            send.reconcile(self.db, SLOT, "card", "unresolved", "case-1234", approved_at="outdated")
        send.reconcile(self.db, SLOT, "card", "unresolved", "case-1234", approved_at="date")
        with self.assertRaises(ValueError):
            send.reconcile(self.db, SLOT, "card", "duplicate", "case-1234", approved_at="date")
        with patch.object(send, "webhook") as hook:
            self.assertEqual(send.send(self.db, SLOT, "card", {}), 2)
            hook.assert_not_called()
        item = self.card["events"][0]
        item.update(status="update", revision="next")
        with self.assertRaises(editorial.EventConflict):
            send.preview_status(self.state, editorial.manifest(self.card))
        item["changes"][0]["after"] = "340명"
        send.preview_status(self.state, editorial.manifest(self.card))
        self.assertEqual(self.db.execute("SELECT count(*) FROM editorial_events").fetchone()[0], 1)
        mid = "1" * 18
        with patch.object(send, "webhook", return_value="mock"), patch.object(send, "discord", side_effect=[
                dict(id="mock", channel_id=send.CHANNEL),
                dict(id=mid, channel_id=send.CHANNEL, webhook_id="mock", content="fixture", embeds=[])]):
            send.confirm_delivery(self.db, SLOT, "card", mid)
        self.assertEqual(self.db.execute("SELECT late_id FROM reconciliation").fetchone()[0], mid)
        self.assertEqual(self.db.execute("SELECT status FROM deliveries").fetchone()[0], "sent")

    def test_bad_stats_preserve_receipt(self):
        with self.db:
            self.db.execute("INSERT INTO deliveries VALUES (?, 'report','pending','date',NULL)", (SLOT,))
        with patch.object(send, "save_week", side_effect=ValueError("bad stats")), self.db:
            send.mark_sent(self.db, SLOT, "report", "2" * 18)
        self.assertEqual(self.db.execute("SELECT status FROM deliveries").fetchone()[0], "sent")
        self.assertEqual(self.db.execute("SELECT event FROM stats_retry").fetchone()[0], SLOT)

    def test_titles_and_media(self):
        for title, expected in [("쿠팡 3370만 계정 유출", True), ("신규 가입 3370만 계정", False),
                                ("국가망 전산실 화재로 정부 서비스 중단", False), ("SKT 2300만명 유심정보 유출", True),
                                ("Hackers steal data of 33 million customers", True),
                                ("CISA orders agencies to patch flaw exploited in attacks", True),
                                ("Cloud serves 33 million customers", False)]:
            kind = "english-news" if title.isascii() else "news"
            row = feeds.make_item("boannews", "fixture", kind, "https://www.boannews.com/test",
                                  title, "", NOW, None, NOW)
            self.assertEqual(bool(row), expected, title)
        self.assertFalse(editorial.original_link("[언론 보도](https://www.etnews.com/story)"))
        self.assertTrue(editorial.original_link("[프로젝트 공식 발표](https://github.com/example/project/issues/1)"))

    def test_deferred_to_daily_only(self):
        with closing(feeds.connect(self.state)) as db:
            row = dict(source="kisa", id="a" * 64, identity="notice", title="notice", category="official",
                       observed=NOW.isoformat(), published=NOW.isoformat(), updated=None, url="fixture")
            feeds.collect(db, [[row]], NOW)
            feeds.collect(db, [[dict(row, id="b" * 64, detail_missing=True)]], NOW)
            self.assertEqual(db.execute("SELECT count(*) FROM candidates").fetchone()[0], 1)
            for day in range(5):
                at = NOW + timedelta(days=day)
                claim = feeds.claim_reviews(db, at)["claim"]
                feeds.apply_review(db, [row["id"]], "deferred", claim, at, "original_unverified")
            self.assertEqual(db.execute("SELECT disposition FROM candidates").fetchone()[0], "daily_review")
            self.assertEqual(len(checkpoints.prior_checks(self.state, NOW + timedelta(days=5))[1]), 1)

    def test_unknown_host_and_msrc_threshold(self):
        xml = b"<rss><channel><item><title>New</title><link>https://example.org/item</link>" \
              b"<pubDate>Fri, 11 Dec 2026 03:00:00 GMT</pubDate></item></channel></rss>"
        stats = {}
        with patch.object(feeds, "download", return_value=(200, xml)):
            self.assertIsNone(feeds.fetch("boannews", NOW, telemetry=stats, daily=True))
        self.assertEqual(stats["boannews"]["partial"], 1)
        with patch.object(feeds, "MSRC_ROWS", 5), patch.object(
                feeds, "download", return_value=(200, xml.replace(b"example.org", b"msrc.microsoft.com"))):
            with patch.object(feeds, "MSRC_BYTES", len(xml)):
                self.assertEqual(len(feeds.fetch("msrc", NOW, telemetry=stats, daily=True)), 1)
        self.assertTrue(stats["msrc"]["near_limit"])

    def test_msrc_reverse_and_forward(self):
        items = [f"<item><title>Entry {i}</title><link>https://msrc.microsoft.com/{i}</link>"
                 f"<pubDate>Fri, 11 Dec 2026 03:0{i}:00 GMT</pubDate></item>" for i in range(6)]
        with patch.object(feeds, "MAX_ROWS", 5):
            for direction, rows in (("asc", items), ("desc", items[::-1])):
                xml = ("<rss><channel>" + "".join(rows) + "</channel></rss>").encode()
                stats = {}
                with patch.object(feeds, "download", return_value=(200, xml)):
                    result = feeds.fetch("msrc", NOW, telemetry=stats, daily=True)
                self.assertEqual(stats["msrc"][direction], 5)
                self.assertEqual(result[0]["title"], "Entry 5")

    def test_critical_overflow_requires_three_critical_rows(self):
        items = []
        fields = []
        for i in range(4):
            entry = deepcopy(self.card["events"][0])
            entry["event"] = f"case-{i}"
            entry["importance"]["damage"]["level"] = "high"
            entry["immediate_action"] = "조치 권고 " + entry["changes"][0]["source"]
            items.append(entry)
            fields.append(dict(self.card["fields"][0], event=entry["event"]))
        self.card.update(events=items, fields=fields[:3],
                         description="07:30~13:00 KST · 국내 4건 · 해외 0건\n📌 핵심 3건")
        self.assertEqual(mobile.render(self.card)[1], mobile.LEVELS[3][1])
        self.card["fields"].pop()
        with self.assertRaisesRegex(ValueError, "missing critical"):
            mobile.render(self.card)

    def test_delivery_uncertain_is_never_retired_by_age(self):
        with closing(feeds.connect(self.state)) as db:
            with db:
                db.execute("INSERT INTO candidates VALUES ('x','k',?,'{}',NULL)", (NOW.isoformat(),))
            for day in range(7):
                at = NOW + timedelta(days=day)
                claim = feeds.claim_reviews(db, at)["claim"]
                feeds.apply_review(db, ["x"], "deferred", claim, at, "delivery_uncertain")
            self.assertIsNone(db.execute("SELECT disposition FROM candidates").fetchone()[0])

    def test_first_migration_preserves_legacy_ledger(self):
        with self.db:
            self.db.execute("INSERT INTO deliveries VALUES ('legacy','one','sent','date','known')")
        before = self.db.execute("SELECT * FROM deliveries").fetchall()
        self.assertEqual(checkpoints.prior_checks(self.state, NOW), ({}, []))
        with self.db:
            checkpoints.stage(self.db, SLOT, self.card["collection"])
        self.assertEqual(before, self.db.execute("SELECT * FROM deliveries").fetchall())
        self.assertFalse(checkpoints.prior_checks(self.state, NOW + timedelta(days=1))[0])

    def test_snapshot_collision_and_two_slots(self):
        import sys
        import io
        from contextlib import redirect_stdout, redirect_stderr
        with patch.object(daily, "scan_feeds", return_value={}) as scan, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            for slot in ("0730", "1300"):
                path = self.state.parent / ("2020-12-15-" + slot) / "run.json"
                with patch.object(sys, "argv", ["daily", "2020-12-15", slot, "--state", str(self.state),
                                               "--pages", "--snapshot", str(path)]):
                    self.assertEqual(daily.main(), 0)
                    before = path.read_bytes()
                    with self.assertRaises(SystemExit):
                        daily.main()
                    self.assertEqual(before, path.read_bytes())
            self.assertEqual(scan.call_count, 2)

    def test_unknown_coverage_requires_footer_and_persists(self):
        window = editorial.briefing_window(self.state, NOW.date(), "1300")
        checkpoints.validate(self.card, self.report, window, NOW + timedelta(minutes=1))
        for key in ("범위 미확인 · securityweek", "날짜 없음 · github-trending"):
            with self.assertRaisesRegex(ValueError, "missing coverage"):
                checkpoints.validate(self.card, self.report.replace(key, ""), window, NOW + timedelta(minutes=1))
        checkpoints.stage(self.db, SLOT, self.card["collection"], self.report.encode())
        record = self.db.execute("SELECT unknown,oldest,explanation FROM source_coverage WHERE source='securityweek'").fetchone()
        self.assertEqual(record[0], 1)
        self.assertTrue(record[1])
        self.assertIn("검색 확인", record[2])

    def test_date_overlap_and_partial_progress(self):
        data = self.card["collection"]
        data["sources"]["msrc"][0] = "partial"
        data["coverage"]["msrc"][3] = True
        self.db.executemany("INSERT INTO deliveries VALUES (?,?,?, ?,?)",
                            [(SLOT, step, "sent", "date", step) for step in ("card", "report")])
        checkpoints.stage(self.db, SLOT, data)
        checkpoints.complete(self.db, SLOT, NOW)
        self.db.commit()
        next_day = NOW + timedelta(days=1)
        self.assertEqual(checkpoints.prior_checks(self.state, next_day)[0]["msrc"], NOW)
        def batch(name):
            return ([dict(source=name, url=name, published=NOW.replace(hour=0).isoformat(), updated=None)], {})
        with patch.object(daily, "scan_feeds", return_value={k: batch(k) for k in ("msrc", "kakao-tech", "gcp")}):
            result = daily.collect(self.state, next_day.date(), "1300", next_day)
        self.assertEqual({row["source"] for row in result["articles"]}, {"kakao-tech", "gcp"})

    def test_review_display_cap_and_byte_outage(self):
        with closing(feeds.connect(self.state)) as db:
            row = {"id": "a" * 64}
            db.execute("INSERT INTO candidates VALUES (?,?,?,?,'daily_review')",
                       (row["id"], "k", NOW.isoformat(), json.dumps(row)))
            for i in range(4):
                event = str(i)
                data = dict(self.card["collection"], reviews=[row["id"]])
                checkpoints.stage(db, event, data)
                db.executemany("INSERT INTO deliveries VALUES (?,?,?, ?,?)",
                               [(event, step, "sent", "date", step) for step in ("card", "report")])
                checkpoints.complete(db, event, NOW)
                db.commit()
                self.assertEqual(len(checkpoints.prior_checks(self.state, NOW)[1]), int(i < 3))
            counts = {}
            checkpoints.prior_checks(self.state, NOW, counts=counts)
            self.assertEqual(counts["display_limit"], 1)
            for i in range(6):
                feeds.source_health(db, {"msrc": {"limit": "bytes", "error": "ValueError"}}, NOW)
            self.assertEqual(db.execute("SELECT status FROM source_health").fetchone()[0], "long_outage")

    def test_retry_stats_and_privacy_false_positive(self):
        self.assertIsNone(feeds.make_item("boannews", "fixture", "news", "https://www.boannews.com/test",
                                        "개인정보보호 인증 기업 2만 개 돌파", "", NOW, None, NOW))
        with self.db:
            self.db.execute("CREATE TABLE stats_retry(event TEXT PRIMARY KEY)")
            self.db.execute("INSERT INTO stats_retry VALUES (?)", (SLOT,))
        self.assertEqual(send.run(["--state", str(self.state), "stats-retry", "--recompute", "2026-12-11"]), 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM weekly_quality").fetchone()[0], 1)
        self.assertEqual(self.db.execute("SELECT count(*) FROM stats_retry").fetchone()[0], 0)

    def test_isolated_reconciliation_needs_review_digest_and_identity(self):
        import io
        import os
        from contextlib import redirect_stdout
        with self.db:
            self.db.execute("INSERT INTO deliveries VALUES (?, 'card','pending','date',NULL)", (SLOT,))
            self.db.execute("INSERT INTO delivery_evidence VALUES (?, 'card','{}')", (SLOT,))
        args = ["--state", str(self.state), "abandon-unverified", SLOT, "card", "--reviewer", "fixture",
                "--reason", "illustration", "--evidence", "case-1234", "--accept-duplicate-risk"]
        with patch.dict(os.environ, {"SECURITY_NEWS_PUBLISHER_MODE": "isolated"}), \
                patch("sys.stdin.isatty", return_value=True), \
                patch("builtins.input", return_value=f"ACCEPT {SLOT} card date"), \
                redirect_stdout(io.StringIO()) as output:
            self.assertEqual(send.run(args), 2)
            self.assertEqual(send.run(args + ["--dry-run"]), 0)
            digest = output.getvalue().splitlines()[-1]
            self.assertEqual(send.run(args + ["--approved-sha256", digest]), 0)
        self.assertEqual(self.db.execute("SELECT reviewer FROM reconciliation_actor").fetchone()[0], "fixture")

    def test_legacy_reference_is_still_required(self):
        mid = "1" * 18
        metadata = {"channel_id": send.CHANNEL, "id": "mock"}
        original = "발송 참조 " + "a" * 32
        expected = {"content": original, "embeds": [{"title": "legacy"}], "webhook_id": "mock"}
        with self.db:
            self.db.execute("INSERT INTO deliveries VALUES (?, 'card','pending','old',NULL)", (SLOT,))
            self.db.execute("INSERT INTO delivery_evidence VALUES (?, 'card',?)", (SLOT, json.dumps(expected)))
        correct = dict(expected, id=mid, channel_id=send.CHANNEL)
        with patch.object(send, "webhook", return_value="mock"), patch.object(
                send, "discord", side_effect=[metadata, dict(correct, content=""), metadata, correct]):
            with self.assertRaisesRegex(ValueError, "reference mismatch"):
                send.confirm_delivery(self.db, SLOT, "card", mid)
            send.confirm_delivery(self.db, SLOT, "card", mid)
        self.assertEqual(self.db.execute("SELECT status FROM deliveries").fetchone()[0], "sent")

    def test_compact_and_historical_card_shapes(self):
        self.card["description"] = self.card["description"].replace("핵심", "📌 핵심")
        legacy = send.briefing_payload(self.card, self.report.encode(), legacy=True)["embeds"][0]
        current = send.briefing_payload(self.card, self.report.encode())["embeds"][0]
        self.assertIn("🇰🇷 국내 · 🚨 사고", legacy["fields"][0]["name"])
        self.assertIn("footer", legacy)
        self.assertNotIn("footer", current)
        self.assertNotIn("📌", current["description"])
        self.assertEqual(legacy["color"], current["color"])
        self.assertIn("국내 · 사고 · Medium · 신규", current["fields"][0]["name"])

    def test_duplicate_ambiguous_attempt_blocked(self):
        body = send.checked_card({"title": "fixture", "description": "same"})
        with patch.object(send, "webhook", return_value="mock"), patch.object(
                send, "discord", return_value={"channel_id": send.CHANNEL, "id": "mock"}), \
                patch.object(send, "request_discord", side_effect=TimeoutError()) as post:
            with self.assertRaises(TimeoutError):
                send.send(self.db, "one", "v1", body, post=post)
            with self.assertRaisesRegex(editorial.EventConflict, "ambiguous"):
                send.send(self.db, "two", "v1", body, post=post)
            post.assert_called_once()
