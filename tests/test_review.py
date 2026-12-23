import json
import sqlite3
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import urgent_discord as sender
import urgent_collector as feeds
from src import review, editorial, mobile, checkpoints


class ReviewTests(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).resolve().parents[1]
        self.card = json.loads((root / 'examples/card.json').read_bytes())
        self.report = (root / 'examples/report.md').read_text(encoding="utf8")
        self.item = self.card["events"][0]
        self.now = datetime.fromisoformat("2026-12-11T13:05:00+09:00")
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute(sender.DELIVERY_SCHEMA)

    def save(self, delivery, step):
        editorial.reserve(self.db, delivery, step, editorial.manifest(self.card))
        self.db.execute("INSERT INTO deliveries VALUES (?,?,'sent',?,NULL)",
                        (delivery, step, self.now.isoformat()))

    def test_verified_identity_is_visible(self):
        for cve, alias, product in (("CVE-2026-127507", "Oracle24Shell", "Oracle DB"),
                                    ("CVE-2026-142748", "NemesIIS", "IIS")):
            item = self.item
            field = self.card["fields"][0]
            item["aliases"] = [alias]
            item["event"] = field["event"] = cve
            item["identity"] = dict(cve=cve, alias=alias, product=product, discoverer="미확인",
                                    cvss="미확인", exploitation="악용 미확인", patch="패치 공개",
                                    source="[제조사 공지](https://example.org/advisory)")
            field["name"] = f"{product} {alias} {cve} 악용 미확인 패치 공개"
            editorial.manifest(self.card)
            review.scheduled(self.card, self.now, False)
            mobile.render(self.card)
            for token in (alias, cve, product, "패치 공개", "악용 미확인"):
                with self.assertRaises(ValueError):
                    review.visible(item, field["name"].replace(token, ""), full=True)
            item["identity"]["cvss"] = "10.9"
            with self.assertRaises(ValueError):
                editorial.manifest(self.card)

    def test_failed_feed_fallback_and_private_log(self):
        import daily_feeds
        self.assertIn("Google Security", review.required({}))
        tasks = daily_feeds.search_tasks({"google-security": {"status": "ok"},
                                         "xint": {"status": "failed"}, "oracle": {"status": "partial"}},
                                        self.now - timedelta(days=1), self.now)
        self.assertEqual({x["outlet"] for x in tasks} - set(review.SITES), {"xint", "oracle"})
        body = sender.briefing_payload(self.card, self.report.encode(), strict=True)
        self.assertNotIn("searches", json.dumps(body))
        self.assertNotIn("site:", json.dumps(body))
        db = self.db
        db.execute("INSERT INTO deliveries VALUES ('old','original','sent',?,NULL)", (self.now.isoformat(),))
        self.save("daily:fixture", "card")
        self.assertEqual(db.execute("SELECT status FROM deliveries WHERE event='old'").fetchone()[0], "sent")

    def test_nhn_customers_do_not_share_keys(self):
        self.item.update(event="nhn", role="supplier", aliases=[], canonical_title="")
        self.save("nhn", "notice")
        self.item.update(role="customer", supplier={"event": "nhn",
                         "source": "[공식 관계 확인](https://example.org/relation)"})
        with self.assertRaises(ValueError):
            editorial.manifest(self.card)
        for name in ("payco", "kiashop", "tdeal"):
            self.item["event"] = name
            self.save(name, "notice")
        self.item.update(event="other")
        self.item["supplier"]["event"] = "unknown"
        with self.assertRaises(editorial.EventConflict):
            self.save("other", "notice")

    def test_important_analysis_once_only(self):
        self.item["importance"]["damage"]["level"] = "high"
        key = self.item["event"]
        self.save(key, "alert")
        self.item["review"]["prior"] = key + " alert"
        self.item.update(status="update", revision="analysis", analysis_of="alert",
                         changes=[dict(kind="other", field="defensive-analysis", before=None,
                                       after="고객에게 문자로 전달된 링크를 공식 앱에서 재확인한다",
                                       source="[보호 지침](https://example.org/security/incident-update)")])
        with self.assertRaises(editorial.EventConflict):
            self.save("daily:first", "card")
        self.item["changes"][0]["source"] = "[새로운 보호 지침](https://example.org/new)"
        self.save("daily:first", "card")
        self.item["changes"][0]["source"] = "[새로운 보호 지침](https://example.org/newer)"
        self.item["changes"][0]["after"] += "!"
        self.item["revision"] = "again"
        with self.assertRaises(editorial.EventConflict):
            self.save("daily:next", "card")

    def test_search_failure_and_omission_are_distinct(self):
        review.scheduled(self.card, self.now, True, self.report)
        checkpoints.stage(self.db, "daily:test", self.card["collection"], self.report.encode())
        self.assertEqual(self.db.execute("SELECT count(*) FROM review_log").fetchone()[0], 13)
        row = self.card["searches"]["CISA"]
        row["result"] = "미확인"
        with self.assertRaises(ValueError):
            review.scheduled(self.card, self.now, True)
        row.update(at=None, query=None)
        review.scheduled(self.card, self.now, True)
        with self.assertRaises(ValueError):
            review.scheduled(self.card, self.now, True, self.report)
        del self.card["searches"]["NHN Cloud"]
        with self.assertRaises(ValueError):
            review.scheduled(self.card, self.now, True)

    def test_kisa_non_patch_and_high_exclusion_return(self):
        from daily_feeds import patch_reviews
        from tempfile import TemporaryDirectory
        with TemporaryDirectory() as directory:
            path = Path(directory) / "state.db"
            item = dict(source="kisa", title="긴급 점검 공지", url="https://example.org/notice")
            tasks = patch_reviews(path, self.now, [item])
            key, = tasks
            with sqlite3.connect(path) as db:
                review.persist(db, "daily:2026-12-11:1300",
                               {key: dict(notice=tasks[key], prior="없음", decision="제외",
                                          grade="High", reason="무관, 제품 적용 범위 추가 확인")})
            db.close()
            self.assertEqual(patch_reviews(path, self.now+timedelta(days=1), []), tasks)

    def test_runtime_queue_dedup_hold_and_release(self):
        from daily_feeds import patch_reviews
        import tempfile
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "history.sqlite3"
            end = self.now - timedelta(minutes=5)
            row = {"source": "php", "title": "PHP security release",
                   "url": "https://www.php.net/archive/2026.php#2026-12-17-1"}
            tasks = patch_reviews(path, end, [row, row])
            key, = tasks
            self.card["collection"]["patch_reviews"] = tasks
            with self.assertRaises(ValueError):
                review.scheduled(self.card, self.now, True)
            decision = dict(self.card["searches"]["Apple"], decision="보류",
                            reason="공식 공지의 적용 조건을 원문에서 추가 확인")
            self.card["patch_decisions"][key] = decision
            review.scheduled(self.card, self.now, True)
            db = sqlite3.connect(path)
            try:
                review.persist(db, "daily:2026-12-11:1300", self.card["collection"]["searches"])
                db.commit()
                self.assertEqual(patch_reviews(path, end + timedelta(days=1), []), tasks)
                self.assertFalse(patch_reviews(path, end + timedelta(days=7), []))
                decision.update(decision="제외", grade="High", result="확인", url=row["url"],
                                reason="실제 악용 여부를 아직 확인할 수 없음")
                with self.assertRaises(ValueError):
                    review.scheduled(self.card, self.now, True)
                decision.update(reason="중복, 동일 릴리스와 수정 버전을 이전 회차에 안내")
                with self.assertRaises(ValueError):
                    review.scheduled(self.card, self.now, True)
                decision.update(prior="daily:2026-12-11:0730 동일 공식 공지")
                review.scheduled(self.card, self.now, True)
                review.persist(db, "daily:2026-12-12:0730", self.card["collection"]["searches"])
                db.commit()
                self.assertFalse(patch_reviews(path, end + timedelta(days=2), []))
            finally:
                db.close()

    def test_scheduled_send_persists_patch_and_edition(self):
        import tempfile
        from contextlib import closing
        from unittest.mock import patch
        from daily_feeds import patch_reviews
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "isolated.sqlite3"
            notice = {"source": "php", "title": "PHP security release",
                      "url": "https://www.php.net/archive/2026.php#2026-12-17-1"}
            tasks = patch_reviews(state, self.now - timedelta(minutes=5), [notice])
            key, = tasks
            self.card["collection"]["patch_reviews"] = tasks
            self.card["patch_decisions"][key] = {**self.card["searches"]["Apple"],
                "decision": "보류", "reason": "공식 공지의 적용 조건을 원문에서 추가 확인"}
            review.scheduled(self.card, self.now, True, self.report)
            def transport(url, body=None):
                if body is None:
                    return {"channel_id": sender.CHANNEL}
                message = {"id": str(123456789012345 * 1000 + 678 + len(sent)), "channel_id": sender.CHANNEL}
                sent.append(body)
                if isinstance(body, tuple):
                    filename, report, content = body
                    return {**message, "content": content,
                            "attachments": [{"filename": filename, "size": len(report)}]}
                return {**message, **body}
            sent = []
            with closing(feeds.connect(state)) as db, patch.object(sender, "webhook", return_value="mock"), \
                 patch.object(sender, "discord", side_effect=transport), \
                 patch.object(sender, "multipart_report", side_effect=transport):
                db.execute(sender.DELIVERY_SCHEMA)
                self.assertEqual(sender.send_brief(db, self.now.date(), "1300", self.card,
                                                   self.report.encode(), strict=True), 0)
                self.assertEqual(dict(db.execute("SELECT source,count(*) FROM review_log WHERE subject=? GROUP BY source",
                                                 ("daily:2026-12-11:1300",)))[key], 1)
                self.assertEqual(db.execute("SELECT count(*) FROM review_log WHERE source LIKE 'edition:%'").fetchone()[0], 4)
                self.assertEqual(db.execute("SELECT count(*) FROM review_log WHERE source='coverage:github'").fetchone()[0], 1)
            self.assertEqual(patch_reviews(state, self.now + timedelta(days=1), []), tasks)

    def test_urgent_rejection_is_not_daily_rejection(self):
        import tempfile
        from daily_feeds import patch_reviews
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "history.sqlite3"
            db = sqlite3.connect(path)
            try:
                db.execute("CREATE TABLE candidates(id,content,observed,disposition)")
                for grade in ("High", "Info"):
                    item = {"title": "PHP security release", "url": "https://example.org/" + grade}
                    db.execute("INSERT INTO candidates VALUES (?,?,?,?)",
                               (grade, json.dumps(item), self.now.isoformat(), "rejected"))
                    review.persist(db, grade, {"rejected": {"grade": grade}})
                db.commit()
                task, = patch_reviews(path, self.now + timedelta(days=1), []).values()
                self.assertTrue(task["url"].endswith("/High"))
            finally:
                db.close()

    def test_four_stories_three_highlights_with_bulletin(self):
        self.card["events"] = [dict(self.item, event=f"fixture-{i}") for i in range(4)]
        self.card["fields"] = [dict(self.card["fields"][0], event=f"fixture-{i}") for i in range(3)]
        self.card["description"] = self.card["description"].replace("국내 1건", "국내 4건").replace("핵심 1건", "핵심 3건")
        head, rest = self.report.split("#### 1.")
        issue, tail = rest.split("## 지난 7일 종합")
        report = head.replace("1건", "4건") + "\n---\n\n".join(
            ("**주요 단신, 패치**\n\n" if i == 4 else "") + f"#### {i}." + issue
            for i in range(1, 5)) + "## 지난 7일 종합" + tail
        mobile.readable(report)
        mobile.validate_mobile_report(self.card, report)
        self.assertEqual(len(mobile.render(self.card)[0]["fields"]), 3)
        self.card["fields"].append(dict(self.card["fields"][0], event="fixture-3"))
        self.card["description"] = self.card["description"].replace("핵심 3건", "핵심 4건")
        with self.assertRaises(ValueError):
            sender.briefing_payload(self.card, report.encode(), strict=True)

    def test_unpublished_runtime_bulletin_returns_after_window(self):
        import tempfile
        from daily_feeds import patch_reviews
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "history.sqlite3"
            item = dict(source="php", title="PHP security release",
                        url="https://www.php.net/archive/2026.php#2026-12-17-1")
            tasks = patch_reviews(path, self.now, [item])
            key, = tasks
            db = sqlite3.connect(path)
            try:
                review.persist(db, "daily:2026-12-11:1300",
                               {key: dict(notice=tasks[key], prior="없음", decision="제외",
                                          reason="범위외, 이전 발표로 제외")})
                db.commit()
                self.assertEqual(patch_reviews(path, self.now + timedelta(days=1), []), tasks)
                self.assertFalse(patch_reviews(path, self.now + timedelta(days=7), []))
            finally:
                db.close()

    def test_php_archives_and_unchanged_urgent_scope(self):
        self.assertNotIn("php", feeds.FEEDS)
        self.assertNotIn("nodejs", feeds.FEEDS)
        rows = "".join(f'<entry><title>PHP {day}</title><category term="security"/>'
                       f'<id>https://www.php.net/archive/2026.php#2026-12-{day}-1</id>'
                       f'<published>2026-12-{day}T14:00:00Z</published></entry>'
                       for day in (16, 17))
        result = list(feeds.parse_feed("php", "security", ("<feed>" + rows + "</feed>").encode(),
                                       self.now, daily=True))
        self.assertEqual(len({row["url"] for row in result}), 2)
        self.assertIn("php", review.required({"php": ["partial"]}))
        self.assertIn("nodejs", review.required({"nodejs": ["failed"]}))

    def test_editorial_inventory_guards_reader_coverage(self):
        from copy import deepcopy
        start = self.now - timedelta(minutes=5)
        for tier in review.DESKS:
            card = deepcopy(self.card)
            card["edition_plan"][tier]["eligible"].append(
                dict(event="missing", title="검증 기사", url="https://example.org/story"))
            with self.assertRaises(ValueError):
                review.edition(card, self.report, start, self.now)
        plan = self.card["edition_plan"]
        row = plan["P3"]["eligible"][0]
        plan["P1"]["eligible"].append(row)
        with self.assertRaises(ValueError):
            review.edition(self.card, self.report, start, self.now)
        plan["P1"]["eligible"].clear()
        for missing in ("예시 기관 고객정보 노출", "https://example.org/security/incident-update"):
            with self.assertRaises(ValueError):
                review.edition(self.card, self.report.replace(missing, "removed"), start, self.now)
        self.assertEqual(review.edition(self.card, self.report, start, self.now)["P3"], [1, 1])

    def test_adopted_external_news_must_reach_the_reader(self):
        row = self.card["searches"]["Apple"]
        row.update(decision="채택", result="확인", grade="Medium", url="https://example.org/omitted")
        with self.assertRaisesRegex(ValueError, "inventory mismatch"):
            review.edition(self.card, self.report, self.now - timedelta(minutes=5), self.now)

    def test_missing_or_failed_search_is_not_empty_coverage(self):
        start = self.now - timedelta(minutes=5)
        for state in ("실패", "미수집", "제한"):
            row = self.card["edition_plan"]["P2"]["해외"]
            row.update(state=state, query=None if state == "미수집" else "security notices",
                       at=None if state == "미수집" else self.now.isoformat())
            with self.assertRaises(ValueError):
                review.edition(self.card, self.report, start, self.now)
            report = self.report.replace("P2, 적격 0, 수록 0, 국내 확인, 해외 확인, 적격 없음",
                                         f"P2, 적격 0, 수록 0, 국내 확인, 해외 {state}, 판단 제한")
            review.edition(self.card, report, start, self.now)

    def test_claim_rollback_and_retry(self):
        db = self.db
        db.execute("CREATE TABLE candidates(id,identity,observed,content,disposition)")
        db.execute("CREATE TABLE review_attempts(candidate_id PRIMARY KEY,attempts,available_at,claim_token)")
        db.execute("INSERT INTO candidates VALUES ('id','x',?,'{}',NULL)", (self.now.isoformat(),))
        db.execute("INSERT INTO review_attempts VALUES ('id',1,?,'valid')",
                   ((self.now + timedelta(minutes=2)).isoformat(),))
        db.commit()
        evidence = {"id": self.item["review"]}
        with self.assertRaises(ValueError):
            feeds.apply_review(db, ["id"], "processed", "wrong", self.now, evidence=evidence)
        feeds.apply_review(db, ["id"], "processed", "valid", self.now, evidence=evidence)
        self.assertEqual(db.execute("SELECT count(*) FROM review_log").fetchone()[0], 1)
