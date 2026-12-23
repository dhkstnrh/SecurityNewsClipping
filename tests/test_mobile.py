import json
import sqlite3
import unittest
from contextlib import closing
from copy import deepcopy
from datetime import date
from pathlib import Path
from unittest.mock import patch

import urgent_discord as discord
from src.editorial import EventConflict, manifest, reserve, verify_status
from src.mobile import LEVELS, priority

EXAMPLES = Path(__file__).resolve().parents[1] / "examples"


class MobileTests(unittest.TestCase):
    def setUp(self):
        self.card = json.loads((EXAMPLES / "card.json").read_text(encoding="utf-8"))
        self.report = (EXAMPLES / "report.md").read_bytes()
        self.item = self.card["events"][0]
        self.field = self.card["fields"][0]

    def test_evidence_floor_and_old_receipt(self):
        for row in self.item["importance"].values():
            row["level"] = "unknown"
        self.item["identity"] = {"cvss": "9.0"}
        self.assertEqual(priority(self.item), 1)
        self.assertEqual(priority(self.item, historical=True), 0)
        self.item["identity"]["cvss"] = "8.9"
        self.assertEqual(priority(self.item), 0)
        self.item["summary"] += " 표적 공격 의심"
        self.assertEqual(priority(self.item), 1)

    def test_readability_and_receipt_versions(self):
        old = discord.briefing_payload(self.card, self.report, previous=True)["embeds"][0]
        self.assertTrue(old["fields"][0]["name"].startswith("1. "))
        current = self.embed()["fields"][0]
        self.assertTrue(current["name"].startswith("🟡 "))
        self.assertIn("**320명**", current["value"])
        self.assertIn("\n\n• ", current["value"])
        self.assertNotIn("\n\n", old["fields"][0]["value"])
        discord.readable_card(self.card)
        self.field["value"] = self.field["value"].replace("**", "")
        with self.assertRaises(ValueError):
            discord.readable_card(self.card)
        self.field["name"] = "🔴 제목"
        with self.assertRaises(ValueError):
            self.embed()

    def test_new_punctuation_preserves_original_names_and_old_receipts(self):
        self.field['name'] = '원문 이름 A·B'
        self.field['value'] = self.field['value'].replace('예시 기관', '원문 회사 A·B')
        current = self.embed()
        self.assertIn('A·B', current['fields'][0]['name'])
        self.assertIn('국내, 사고, Medium, 신규', current['fields'][0]['name'])
        self.assertNotIn(' · ', current['description'])
        self.assertIn('A·B', current['fields'][0]['value'])
        for options in ({'legacy': True}, {'previous': True}, {'old_punctuation': True}):
            historical = discord.briefing_payload(self.card, self.report, **options)['embeds'][0]
            self.assertIn(' · ', historical['fields'][0]['name'])

    def test_old_icon_card_recovery_is_get_only(self):
        import io
        from contextlib import redirect_stdout
        day = date(2026, 12, 11)
        ids = ['123456789012345678', '123456789012345679']
        old_card = deepcopy(self.card)
        old_card['description'] = old_card['description'].replace(', ', ' · ')
        old_report = self.report.decode().replace(', ', ' · ').encode()
        payload = discord.briefing_payload(old_card, old_report, strict=True, old_punctuation=True)
        common = {'channel_id': discord.CHANNEL, 'webhook_id': 'mock-hook',
                  'timestamp': '2026-12-11T14:00:00+09:00', 'content': ''}
        messages = [{'id': 'mock-hook', 'channel_id': discord.CHANNEL},
                    {**common, 'id': ids[0], 'embeds': payload['embeds']},
                    {**common, 'id': ids[1], 'attachments': [{
                        'filename': 'security-brief-2026-12-11-1300.md', 'size': len(old_report),
                        'url': 'https://cdn.discordapp.com/attachments/mock/report.md'}]}]
        with closing(sqlite3.connect(':memory:')) as db, redirect_stdout(io.StringIO()), patch.object(
                discord, 'webhook', return_value='https://example.org/mock'), patch.object(
                discord, 'discord', side_effect=messages) as transport, patch.object(
                discord, 'download', return_value=(200, old_report)):
            db.execute(discord.DELIVERY_SCHEMA)
            discord.recover_brief(db, day, '1300', old_card, old_report, ids)
            self.assertEqual(db.execute('SELECT count(*) FROM deliveries').fetchone()[0], 2)
            self.assertTrue(all(len(call.args) == 1 for call in transport.call_args_list))

    def test_mobile_structure(self):
        text = self.report.decode().replace("\r\n", "\n")
        discord.readable(text)
        discord.readable(text + "\n| A | B |\n| --- | --- |")
        for bad in ("## 📊 피해", "| A | B | C | D |", "**📌 핵심**", "**🔗🔗 참고자료**"):
            with self.assertRaises(ValueError):
                discord.readable(text + "\n" + bad)

    def embed(self):
        return discord.briefing_payload(self.card, self.report, strict=True)["embeds"][0]

    def test_mixed_priorities_use_highest_displayed_and_keep_order(self):
        self.assertEqual(priority(self.item), 1)
        second = deepcopy(self.item)
        second.update(event="fixture-two", category="OT", region="해외", status="update",
                      canonical_title="Fixture two", aliases=[])
        second["importance"]["damage"]["level"] = "high"
        self.assertEqual(priority(second), 2)
        second["immediate_action"] = "즉시 권한 회수 " + second["changes"][0]["source"]
        self.card["events"].append(second)
        self.card["fields"].append(dict(self.field, event=second["event"], name="설비 점검"))
        self.card["description"] = "07:30~13:00 KST, 국내 1건, 해외 1건\n📌 핵심 2건"
        embed = self.embed()
        self.assertEqual(embed["color"], LEVELS[3][1])
        self.assertIn("Medium, 신규", embed["fields"][0]["name"])
        self.assertIn("Critical 즉시대응, 업데이트", embed["fields"][1]["name"])
        self.assertIn("해외, OT", embed["fields"][1]["name"])
        self.assertFalse(any(field["inline"] for field in embed["fields"]))

    def test_unknown_and_unsubstantiated_immediate_action(self):
        for row in self.item["importance"].values():
            row["level"] = "unknown"
        self.assertEqual(self.embed()["color"], LEVELS[0][1])
        self.item["immediate_action"] = self.item["changes"][0]["source"]
        with self.assertRaises(ValueError):
            self.embed()

    def test_history_new_update_and_completed_action(self):
        with closing(sqlite3.connect(":memory:")) as db:
            db.execute(discord.DELIVERY_SCHEMA)
            change = self.item["changes"][0]
            change.update(field="remediation", before=None, after="진행 중")
            entries = manifest(self.card)
            reserve(db, "daily:fixture", "card", entries)
            db.execute("INSERT INTO deliveries VALUES ('daily:fixture','card','sent','2026-12-10',NULL)")
            with self.assertRaises(EventConflict):
                verify_status(db, entries)
            self.item.update(revision="fixed", status="resolved", changes=[change])
            change.update(before="미확인", after="조치 완료")
            with self.assertRaises(EventConflict):
                verify_status(db, manifest(self.card))
            change["before"] = "진행 중"
            self.assertIn("조치 완료", self.embed()["fields"][0]["name"])
            reserve(db, "daily:next", "card", manifest(self.card))

    def test_update_requires_a_previous_delivery(self):
        self.item["status"] = "update"
        with closing(sqlite3.connect(":memory:")) as db:
            with self.assertRaises(EventConflict):
                verify_status(db, manifest(self.card))

    def test_security_first_and_no_it_quota(self):
        self.assertEqual(len(self.embed()["fields"]), 1)
        for index in range(1, 4):
            key = f"security-{index}"
            self.card["events"].append(dict(self.item, event=key))
            if index < 3:
                self.card["fields"].append(dict(self.field, event=key))
        self.card["description"] = "07:30~13:00 KST, 국내 4건, 해외 0건\\n📌 핵심 3건"
        self.assertEqual(len(self.embed()["fields"]), 3)
        self.card["events"][0]["topic"] = "it"
        with self.assertRaisesRegex(ValueError, "security highlights"):
            self.embed()

    def test_three_verified_it_stories_are_not_capped(self):
        from src.mobile import validate_mobile_report
        self.card["events"] = [dict(self.item, topic="it", category="동향", event=f"it-{i}") for i in range(3)]
        text = self.report.decode().replace("\r\n", "\n")
        head, rest = text.split("## 국내 (1건)")
        issue, tail = rest.split("#### 1.")[1].split("## 지난 7일 종합")
        report = head.replace("국내 1건", "국내 3건") + "## 주요 IT 동향 (3건)\n\n### 국내, 동향 (3건)\n\n"
        report += "\n---\n\n".join(f"#### {i}." + issue.replace("개요", "개요와 사용자 영향")
                                    for i in range(1, 4)) + "## 지난 7일 종합" + tail
        validate_mobile_report(self.card, report)

    def test_invalid_long_card_and_links(self):
        for value in ["• 한 문장입니다.\n• [예시 확인](https://example.org/a)",
                      "• 설명입니다.\n• 설명입니다.\n• [예시 확인](https://example.org/)",
                      "• " + "길" * 720 + ".\n• 확인합니다.\n• [공식 발표](https://example.org/a)"]:
            self.field["value"] = value
            with self.assertRaises(ValueError):
                self.embed()

    def test_footer_counts_and_friday_weekly(self):
        friday = date(2026, 12, 11)
        discord.validated_brief(friday, "1300", self.card, self.report)
        text = self.report.decode().replace("\r\n", "\n")
        discord.validated_brief(friday, "1300", self.card, text.replace("\n", "\r\n").encode())
        for key in ["신선도", "지난 7일 종합", "국내 (1건)", "피해", "Medium", "참고자료"]:
            with self.assertRaises(ValueError, msg=key):
                discord.validated_brief(friday, "1300", self.card, text.replace(key, "").encode())

    def test_monday_digest_not_counted_as_new(self):
        digest = dict(self.item, event="recap", mode="digest", aliases=[], canonical_title="Recap")
        self.card["events"].append(digest)
        monday = date(2026, 12, 14)
        discord.validated_brief(monday, "0730", self.card, self.report)
        with self.assertRaises(ValueError):
            discord.validated_brief(monday, "1300", self.card, self.report)
