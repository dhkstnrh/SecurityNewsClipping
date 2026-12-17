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
        self.assertEqual(self.db.execute("SELECT count(*) FROM review_log").fetchone()[0], 8)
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
