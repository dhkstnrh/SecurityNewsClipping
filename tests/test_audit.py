import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

import daily_feeds
import urgent_collector as collector
from src import audit, checkpoints, review


def scheduled_fixture(root, card, report):
    c = audit.read(card)
    stamp = c["collection"]["cutoff"]
    run = dict(c["collection"], collection=c["collection"])
    run["alert_recap"] = []
    audit.begin(root, run, root / "absent.db")
    audit.save(root / "run.json", run)
    audit.freeze(root, audit.read(card.parent / "audit.json")["sample"])
    audit.start_edit(root)
    with (root / "search.jsonl").open("w", encoding="utf8") as out:
        for name, row in c["searches"].items():
            if row["result"] == "미확인":
                continue
            value = {"확인": "관련", "없음": "0건"}.get(row["result"], row["result"])
            print(json.dumps([name, value, row["at"], "fixture"]), file=out)
        for tier, group in c["edition_plan"].items():
            for area in ("국내", "해외"):
                print(json.dumps([tier+area, "관련", group[area]["at"], "fixture"]), file=out)
    audit.compile_review(root, c)
    audit.save(root / "card.json", c)
    text = report.read_text(encoding="utf8") + "\n- 후보 판단 0/0, 원문 확인 0, 제목 판단 0, 미열람 0\n"
    (root / "report.md").write_text(text, encoding="utf8")
    return root / "card.json", root / "report.md"


class Audit(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.state = self.root / "test.db"
        self.now = datetime(2026, 12, 22, tzinfo=timezone.utc)
        self.db = collector.connect(self.state)
        self.addCleanup(self.db.close)

    def item(self, q, age=0):
        url = "https://www.boannews.com/news/articleView.html" + q
        return collector.make_item("boannews", url, "news", url, "개인정보 100만명 유출 해킹 사고",
                                   "", self.now-timedelta(hours=age), None, self.now)

    def test_daily_alert_receipts_and_contents(self):
        with self.db as db:
            db.execute("CREATE TABLE editorial_events(delivery,step,event,summary)")
            db.execute("CREATE TABLE IF NOT EXISTS deliveries(event,revision,status,at,message_id)")
            for i, status in enumerate(("sent", "pending", "sent")):
                event = "daily:test" if i == 2 else str(i)
                db.execute("INSERT INTO deliveries VALUES (?,?,?,?,?)",
                           (event,"a",status,self.now.isoformat(),"receipt"))
                db.execute("INSERT INTO editorial_events VALUES (?,?,?,?)",
                           (event,"a",event,"[official notice](https://example.org/a)"))
        alerts = daily_feeds.alert_recap(self.state, self.now-timedelta(hours=1), self.now)
        self.assertEqual(len(alerts), 1)
        self.assertEqual(daily_feeds.alert_recap(self.state, self.now, self.now+timedelta(hours=1)), [])
        def validate(text):
            audit.reader_checks(self.root, {"alert_recap":alerts}, {"events":[]}, text)
        link = "[official notice](https://example.org/a)\n"
        with self.assertRaises(audit.AuditError):
            validate("missing")
        titles = "".join(f"#### {i}. topic {i}\n" for i in range(1,11))
        with self.assertRaises(audit.AuditError):
            validate(link+titles)
        validate(link+"**목차**\n"+titles.replace("#### ", "- ")+titles)
        with self.assertRaises(audit.AuditError):
            validate(link+"- **회사는** 조치했다")

    def test_advisory_log_required(self):
        url = "https://example.org/advisory"
        item = dict(identity={"source":f"[official advisory]({url})"},
                    mitigation={"opened":True},importance={},region="해외")
        def validate():
            audit.reader_checks(self.root, {}, {"events":[item]}, "#### 1. Title\n> date\n")
        with self.assertRaises(audit.AuditError):
            validate()
        (self.root/"advisory.jsonl").write_text(json.dumps([audit.digest(url),audit.digest("notice"),
                                                          self.now.isoformat()])+"\n",encoding="utf8")
        validate()
        with self.assertRaisesRegex(audit.AuditError, "preserve advisory evidence"):
            audit.check_advisory(self.root, item, preserve=True)
        folder = self.root / "source-evidence"
        folder.mkdir()
        path = folder / (audit.digest("notice") + ".txt")
        path.write_bytes(b"notice")
        audit.check_advisory(self.root, item, preserve=True)
        with (self.root/"advisory.jsonl").open("a", encoding="utf8") as log:
            print(json.dumps([audit.digest(url),audit.digest("revision"),self.now.isoformat()]), file=log)
        with self.assertRaisesRegex(audit.AuditError, "preserve advisory evidence"):
            audit.check_advisory(self.root, item, preserve=True)
        (folder/(audit.digest("revision")+".txt")).write_bytes(b"revision")
        audit.check_advisory(self.root, item, preserve=True)
        path.write_bytes(b"changed")
        with self.assertRaisesRegex(audit.AuditError, "preserve advisory evidence"):
            audit.check_advisory(self.root, item, preserve=True)

    def test_new_rule_allows_complete_contents_after_articles(self):
        titles = "".join(f"#### {i}. topic {i}\n> date\n\n" for i in range(1,11))
        toc = "**목차**\n" + "\n".join(f"- {i}. topic {i}" for i in range(1,11))
        body = titles + "\n" + toc
        with self.assertRaisesRegex(audit.AuditError, "incomplete contents"):
            audit.reader_checks(self.root, {}, {"events": []}, body)
        audit.reader_checks(self.root, {"collection": {"audit_rule": audit.RULE}}, {"events": []}, body)
        with self.assertRaisesRegex(audit.AuditError, "incomplete contents"):
            audit.reader_checks(self.root, {"collection": {"audit_rule": audit.RULE}}, {"events": []}, body.replace("- 4. topic 4", ""))

    def test_numbers_and_patch(self):
        a, b = self.item("?idxno=1"), self.item("?idxno=2")
        self.assertNotEqual(a["identity"], b["identity"])
        self.assertEqual(a, self.item("?idxno=1&utm_source=a"))
        self.assertTrue(self.item("?idx=3"))
        for q in ("", "?idxno=1&idx=2", "?idxno=&idxno=1", "?idxno=x"):
            self.assertIsNone(self.item(q))
        collector.collect(self.db, [[a, b]], self.now)
        with self.db:
            self.db.execute("UPDATE candidates SET disposition='rejected'")
            for x in (a, b):
                review.persist(self.db, x["id"], {"rejected": {"grade": "High"}})
        self.assertEqual(len(daily_feeds.patch_reviews(self.state, self.now, [])), 2)

    def test_legacy_hold_no_alert(self):
        for age in (2, 48):
            x = self.item("?idxno=" + str(age), age)
            old = {**x, "id": "old"+str(age), "url": x["url"].split("?")[0],
                   "identity": x["identity"].split("?")[0]}
            with self.db:
                self.db.execute("INSERT INTO candidates VALUES (?,?,?,?,?)", (
                    old["id"], old["identity"], old["observed"], json.dumps(old), "processed"))
            self.assertEqual(collector.collect(self.db, [[x]], self.now), 0)
        self.assertEqual(self.db.execute("SELECT count(*) FROM candidates").fetchone()[0], 3)
        self.assertEqual(len(checkpoints.prior_checks(self.state, self.now)[1]), 1)

    def test_info_and_expiry(self):
        x = self.item("?idxno=4")
        collector.collect(self.db, [[x]], self.now)
        with self.db:
            self.db.execute("UPDATE candidates SET disposition='rejected'")
            review.persist(self.db, x["id"], {"rejected": {"grade":"Info", "reason":"이틀 전 공지"}})
        self.assertFalse(list(audit.rechecks(self.state, self.now+timedelta(days=7))))
        run = dict(cutoff=self.now.isoformat(), collection={}, eligible_count=1,
                   pages=daily_feeds.write_pages([{**x,"title":"노는법 변경 제목"}]))
        self.addCleanup(checkpoints.cleanup, run)
        audit.begin(self.root, run, self.state)
        rows = audit.read(self.root / "index.json")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows["1"]["urgent"][0], "Info")
        self.assertIn("노는법", next(audit.titles(rows)))

    def test_complete_display(self):
        title = "long "*80+"8.5 Million"
        self.assertIn(title, next(audit.titles({"1": dict(title=title, source="test")})))
        self.assertTrue(audit.evidence("x"*5000+"\n### Mitigation\nkeep").startswith("### Mitigation\nkeep"))
        self.assertTrue(audit.evidence("x"*5000+" Mitigation Upgrade now").startswith("Mitigation"))
        self.assertIn("절 없음", audit.evidence("text"))
        self.assertIn("실패", audit.evidence(""))
        self.assertFalse(audit.signal("Chromium CVE-2026-153314"))
        self.assertTrue(audit.signal("Data breach hits 8.5 Million"))

    def test_between_and_unread(self):
        index = {"1": {"title": "비트윈 유출"}}
        for choices in ({}, {"1":["채택","확인","between"]}):
            with self.assertRaises(ValueError):
                audit.compare(index, choices, set())
        self.assertEqual(audit.compare(index, {"1":["미열람","",""]}, set()), (1, ["1"], 0, 0, 0))
        self.assertEqual(audit.compare(index, {"1":["비대상","별도 검토 필요",""]}, set()), (0, ["1"], 0, 1, 1))
        self.assertEqual(audit.assess({"between":{"state":"신규"}}, set(), {})["missing"], ["between"])

    def test_coverage_search_requires_log(self):
        ex = Path(__file__).resolve().parents[1] / "examples"
        card, report = scheduled_fixture(self.root, ex / "card.json", ex / "report.md")
        c = audit.read(card)
        c["searches"]["coverage:github"].update(result="없음", at=self.now.isoformat(),
                                                     query="site:github.com/advisories")
        with self.assertRaisesRegex(audit.AuditError, "missing search result"):
            audit.searches(self.root, c)
        c["searches"]["coverage:github"]["result"] = "미확인"
        with self.assertRaisesRegex(ValueError, "missing coverage search"):
            from src import editorial
            from datetime import timedelta
            window = editorial.briefing_window(self.state, datetime.fromisoformat(c["collection"]["cutoff"]).date(), "1300")
            checkpoints.validate(c, report.read_text(encoding="utf8").replace("github, 실패", "github, 검색 확인"),
                                 window, datetime.fromisoformat(c["collection"]["cutoff"]) + timedelta(minutes=1))

    def test_repeated_decisions_are_title_only(self):
        index = {str(i): {"title": f"ordinary {i}"} for i in range(6)}
        decisions = {key: ["보류", "제목만 보고 일괄 보류함", ""] for key in index}
        self.assertEqual(audit.compare(index, decisions, set())[2:], (0, 6, 6))
        index["1"]["title"] = "개인정보 100만명 유출"
        with self.assertRaisesRegex(audit.AuditError, "individual review reason"):
            audit.compare(index, decisions, set())

    def test_important_title_holds_need_explicit_deadline(self):
        cutoff = datetime(2026, 12, 29, 7, 30, tzinfo=collector.KST)
        row = dict(title="Remote code execution in checker", source="github",
                   url="https://example.org/advisory", at=cutoff.isoformat())
        index = {"1": row}
        decisions = {"1": ["보류", "수정판과 기존 공지의 변경 차이를 확인하지 못함", ""]}
        with self.assertRaisesRegex(audit.AuditError, "explicit next-slot"):
            audit.reconcile(self.root, index, decisions, set(), cutoff)
        due = cutoff.replace(hour=13, minute=0).isoformat()
        audit.save(self.root / "deferrals.json", {"1": dict(reason=decisions["1"][1], due=due)})
        with self.assertRaisesRegex(audit.AuditError, "access evidence"):
            audit.reconcile(self.root, index, decisions, set(), cutoff)
        (self.root/"unavailable.jsonl").write_text(json.dumps(["1", row["url"], cutoff.isoformat(), "403", audit.digest("HTTP 403")]))
        pending, expired = audit.reconcile(self.root, index, decisions, set(), cutoff)
        self.assertEqual((len(pending), expired), (1, []))
        self.assertEqual(pending[0]["due"], due)
        index["1"]["first_seen"] = (cutoff-timedelta(days=7)).isoformat()
        pending, expired = audit.reconcile(self.root, index, decisions, set(), cutoff)
        self.assertEqual((pending, len(expired)), ([], 1))
        self.assertEqual(expired[0]["first_seen"], index["1"]["first_seen"])

    def test_informational_change_needs_original_and_before_after(self):
        cutoff = datetime(2026, 12, 29, 7, 30, tzinfo=collector.KST)
        index = {"1": dict(title="CVE-2026-12345 update", source="msrc",
                           url="https://example.org/advisory", at=cutoff.isoformat())}
        decisions = {"1": ["비대상", "감사 표기만 변경되어 기술적 차이가 없음", ""]}
        with self.assertRaisesRegex(audit.AuditError, "requires source"):
            audit.reconcile(self.root, index, decisions, set(), cutoff)
        with self.assertRaisesRegex(audit.AuditError, "technical or informational"):
            audit.reconcile(self.root, index, decisions, {"1"}, cutoff)
        text = "CVE-2026-12345 기존 감사 표기 감사 표기 수정, 패치와 영향 범위 변경 없음"
        h = audit.digest(text)
        (self.root/"source-evidence").mkdir()
        (self.root/"source-evidence"/(h+".txt")).write_bytes(text.encode())
        (self.root/"source.jsonl").write_text(json.dumps(["1", h, cutoff.isoformat()]))
        audit.save(self.root / "changes.json", {"1": dict(kind="정보성", before="기존 감사 표기",
                   after="감사 표기 수정, 패치와 영향 범위 변경 없음", source=index["1"]["url"])})
        self.assertEqual(audit.reconcile(self.root, index, decisions, {"1"}, cutoff), ([], []))

        path = self.root/"changes.json"
        old = audit.read(path)["1"]
        for change in (dict(source="https://example.org/unrelated"),dict(before=old["after"]),dict(after="absent")):
            path.write_text(json.dumps({"1":dict(old, **change)}))
            with self.assertRaises(audit.AuditError):
                audit.reconcile(self.root, index, decisions, {"1"}, cutoff)

    def test_frozen_contract_cannot_be_removed(self):
        ex = Path(__file__).resolve().parents[1] / "examples"
        card, report = scheduled_fixture(self.root, ex / "card.json", ex / "report.md")
        c = audit.read(card)
        run = audit.read(self.root/"run.json")
        for obj in (c, run):
            del obj["collection"]["audit_rule"]
        (self.root/"run.json").write_text(json.dumps(run))
        with self.assertRaisesRegex(audit.AuditError, "frozen input"):
            audit.compile_review(self.root,c)

    def test_prior_must_match_confirmed_original(self):
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS deliveries(event,revision,status,at,message_id);
            CREATE TABLE editorial_events(delivery,step,event,mode,summary);
            CREATE TABLE editorial_assessments(delivery,step,event,data);
            INSERT INTO editorial_events VALUES('alert','v1','prior','new','CVE-2026-11111');
            INSERT INTO deliveries VALUES('alert','v1','pending','',NULL);
        """)
        bundle = audit.queue_bundle({}, {}, [], [])
        for key, anchor, ok in (("prior","CVE-2026-11111",False),("wrong","CVE-2026-11111",False),
                                ("prior","CVE-2026-22222",False),("prior","CVE-2026-11111",True)):
            bundle["prior"] = [[key,anchor]]
            quality = dict(queue=audit.summary(bundle))
            if ok:
                audit.validate_queue(self.db, "daily:test", quality, bundle)
            else:
                with self.assertRaisesRegex(audit.AuditError, "unrelated prior"):
                    audit.validate_queue(self.db, "daily:test", quality, bundle)
            self.db.execute("UPDATE deliveries SET status='sent',message_id='1'")

        self.db.execute("CREATE TABLE editorial_aliases(alias,event)")
        self.db.execute("INSERT INTO editorial_aliases VALUES ('CVE-2026-15101','prior')")
        bundle["prior"] = [["prior","CVE-2026-1510"]]
        with self.assertRaisesRegex(audit.AuditError,"unrelated prior"):
            audit.validate_queue(self.db,"daily:test",dict(queue=audit.summary(bundle)),bundle)
        bundle["prior"] = [["prior","CVE-2026-15101"]]
        audit.validate_queue(self.db,"daily:test",dict(queue=audit.summary(bundle)),bundle)

    def test_followups_only_from_completed_edition_and_keep_first_observation(self):
        cutoff = datetime(2026, 12, 29, 7, 30, tzinfo=collector.KST)
        item = dict(source="github", title="Needs verification", url="https://example.org/advisory",
                    at=cutoff.isoformat(), first_seen=cutoff.isoformat(), due=cutoff.replace(hour=13).isoformat(),
                    held_reason="공식 자료의 변경 차이를 확인하지 못함")
        self.db.execute("CREATE TABLE source_checks (event TEXT,cutoff TEXT,completed TEXT)")
        self.db.execute("INSERT INTO source_checks VALUES ('daily:test',?,NULL)", (cutoff.isoformat(),))
        self.db.execute("CREATE TABLE IF NOT EXISTS deliveries(event,revision,status,at,message_id)")
        self.db.execute("CREATE TABLE delivery_refs(event,revision,ref)")
        self.db.execute("INSERT INTO delivery_refs VALUES ('daily:test','card','attempt')")
        self.db.execute("INSERT INTO deliveries VALUES ('daily:test','card','sent','','1')")
        raw = {"1":dict(url=None, legacy_id="abc", title="held", source="boannews")}
        bundle = audit.queue_bundle(raw, {"1":["보류","no url",""]}, [item], [])
        self.assertEqual(bundle["isolated"][0]["id"], "abc")
        quality = dict(rule=audit.RULE, queue=audit.summary(bundle))
        review.persist(self.db,"daily:test", {"coverage:audit":quality,
                       "coverage:queue":dict(attempt="attempt",bundle=bundle)})
        self.db.commit()
        later = cutoff.replace(hour=13)
        self.assertEqual(audit.followups(self.state, later), [])
        self.db.execute("UPDATE source_checks SET completed=?", (cutoff.isoformat(),))
        self.db.commit()
        self.assertEqual(audit.followups(self.state, later), [])
        self.db.execute("INSERT INTO deliveries VALUES ('daily:test','report','sent','','2')")
        self.db.commit()
        self.assertEqual(audit.followups(self.state, later), [item])
        run = dict(cutoff=later.isoformat(), collection={})
        audit.begin(self.root, run, self.state)
        carried = audit.read(self.root / "index.json")["1"]
        self.assertEqual(carried["first_seen"], cutoff.isoformat())
        self.assertEqual(carried["held_reason"], item["held_reason"])
        self.assertEqual(run["collection"]["audit_rule"], audit.RULE)

        root = self.root/"renewed"
        root.mkdir()
        page = root/"page"
        page.write_text(json.dumps([0,"github","new issue",item["url"],later.isoformat(),"in_window"]))
        audit.begin(root,dict(cutoff=(cutoff+timedelta(days=7)).isoformat(),collection={},
                    pages=[dict(index=str(page),count=1)],eligible_count=1),self.state)
        self.assertEqual(audit.read(root/"index.json")["1"]["first_seen"],(cutoff+timedelta(days=7)).isoformat())
        self.db.execute("UPDATE delivery_refs SET ref='competing'")
        self.db.commit()
        self.assertEqual(audit.followups(self.state,later),[])
        self.db.execute("UPDATE delivery_refs SET ref='attempt'")
        self.db.execute("DELETE FROM review_log WHERE source='coverage:queue'")
        self.db.commit()
        self.assertEqual(audit.followups(self.state,later),[])

    def test_queue_retry_late_receipt_and_expiry(self):
        t = self.now
        self.db.execute("CREATE TABLE IF NOT EXISTS deliveries(event,revision,status,at,message_id)")
        self.db.execute("CREATE TABLE delivery_refs(event,revision,ref)")
        def row(letter):
            return dict(url="https://example.org/"+letter, title=letter, at=t.isoformat(), source="example",
                        first_seen=t.isoformat(), due=(t+timedelta(hours=6)).isoformat(), held_reason="review")
        a,b,c = map(row,"abc")
        def stage(name, hour, token, items, expired=(), closed=()):
            event = "daily:"+name
            bundle = audit.queue_bundle({}, {}, items, list(expired))
            bundle["closed"].extend(audit.digest(x["url"]) for x in closed)
            data = dict(cutoff=(t+timedelta(hours=hour)).isoformat(),start=t.isoformat(),
                        coverage={},sources={"example":["ok",t.isoformat()]},audit_rule=audit.RULE,
                        quality=dict(rule=audit.RULE,queue=audit.summary(bundle)))
            with self.db:
                checkpoints.stage(self.db,event,data,bundle=bundle,attempt=token)
                self.db.execute("DELETE FROM delivery_refs WHERE event=?", (event,))
                self.db.execute("INSERT INTO delivery_refs VALUES (?,'card',?)",(event,token))
        def confirm(name):
            event = "daily:"+name
            with self.db:
                for rev in ("card","report"):
                    self.db.execute("INSERT INTO deliveries VALUES (?,?,'sent','',?)",(event,rev,name+rev))
                checkpoints.complete(self.db,event,t)
        stage("old",0,"reject",[c])
        stage("old",0,"replace",[a,b])
        stage("new",6,"later",[c],closed=[a])
        confirm("new")
        next_time = t+timedelta(hours=12)
        self.assertEqual(audit.followups(self.state,next_time),[c])
        confirm("old")
        self.assertEqual(audit.followups(self.state,next_time),[b,c])
        stage("end",168,"end",[],expired=[b,c])
        confirm("end")
        feed = {b["url"]:dict(at=b["at"]), c["url"]:dict(at=next_time.isoformat())}
        self.assertEqual(audit.followups(self.state,t+timedelta(hours=170),feed),[])
        self.assertEqual(feed[b["url"]]["first_seen"],t.isoformat())
        self.assertNotIn("first_seen",feed[c["url"]])
        with self.db:
            self.db.execute("UPDATE review_log SET evidence=replace(evidence,'https://example.org/b','bad') "
                            "WHERE subject='daily:end' AND source='coverage:queue'")
        import io
        from contextlib import redirect_stderr
        with redirect_stderr(io.StringIO()) as warning:
            self.assertEqual(audit.followups(self.state,t+timedelta(hours=170)),[b,c])
        self.assertIn("isolated queues 1 daily:end",warning.getvalue())

    def test_failure_is_row_specific(self):
        import sys
        from unittest.mock import patch
        index = {k:dict(source="github",title="sample",url="https://example.org/"+k,at=self.now.isoformat())
                 for k in ("1","2")}
        audit.save(self.root/"index.json",index)
        path = self.root/"denied"
        path.write_bytes(b"HTTP 403")
        with patch.object(sys,"argv",["audit","source",str(self.root),"--row","1","--failed","403","--file",str(path)]):
            with self.assertRaisesRegex(audit.AuditError,"source unavailable"):
                audit.main()
        self.assertEqual(set(audit.failures(self.root)),{"1"})
        with self.assertRaisesRegex(audit.AuditError, "unverified reason"):
            audit.reconcile(self.root,index,{"1":["미검증","시간 부족",""]},set(),self.now)
        self.assertFalse((self.root/"source.jsonl").exists())

    def test_shared_changes_check_each_row(self):
        index = {k: dict(source="msrc", title="CVE-2026-1000"+k, url="https://example.org/"+k)
                 for k in ("1","2")}
        choices = {k:["비대상","감사 대상 정보만 수정된 공지",""] for k in index}
        audit.save(self.root/"shared-changes.json",[dict(rows=list(index),kind="정보성",
                   before="first name",after="second name")])
        folder = self.root/"source-evidence"
        folder.mkdir()
        for valid in (False, True):
            text = "CVE-2026-10001 first name second name informational change only\nCVE-2026-10002 first name "
            if valid:
                text += "second name informational change only"
            fingerprint = audit.digest(text)
            (folder/(fingerprint+".txt")).write_bytes(text.encode())
            (self.root/"source.jsonl").write_text("\n".join(json.dumps([k,fingerprint,""]) for k in index))
            if valid:
                self.assertEqual(audit.reconcile(self.root,index,choices,set(index),self.now),([],[]))
            else:
                with self.assertRaisesRegex(audit.AuditError,"unrelated shared"):
                    audit.reconcile(self.root,index,choices,set(index),self.now)

    def test_failed_responses_identity_and_corrected_source(self):
        import sys
        from unittest.mock import patch
        row = dict(title="sample",source="msrc",url="https://example.org/CVE-2026-1510")
        audit.save(self.root/"index.json",{"1":row})
        path = self.root/"raw"
        def enter(text,*args):
            path.write_bytes(text.encode())
            with patch.object(sys,"argv",["audit","source",str(self.root),"--row","1","--file",str(path),*args]):
                audit.main()
        for text in ("HTTP Error 403: Forbidden","HTTP Error 429: Too Many Requests",
                     "<urlopen error getaddrinfo failed>","curl: (28) Operation timed out",
                     "The read operation timed out","TimeoutError","ConnectionResetError",
                     "<html><title>403 Forbidden</title></html>","timeout",""):
            with self.assertRaisesRegex(audit.AuditError,"source unavailable"):
                enter(text)
        self.assertFalse(audit.failures(self.root))
        with self.assertRaisesRegex(audit.AuditError,"failure detail"):
            enter("timeout","--failed","timeout")
        with self.assertRaisesRegex(audit.AuditError,"source unavailable"):
            enter("","--failed","empty")
        self.assertEqual(audit.failures(self.root)["1"][2],"empty")
        with self.assertRaisesRegex(audit.AuditError,"source identity"):
            enter("CVE-2026-15101 wrong identifier")
        self.assertFalse((self.root/"source.jsonl").exists())
        enter("CVE-2026-1510 corrected announcement")
        self.assertEqual(len((self.root/"source.jsonl").read_text().splitlines()),1)

    def test_time_limit_is_visible_and_is_not_a_selection(self):
        index = {"1":dict(source="github",title="actively exploited",url="https://example.org/high",at=None),
                 "2":dict(source="github",title="update",url="https://example.org/low",at=None)}
        delayed = ["미검증","시간 부족",""]
        choices = dict.fromkeys(index,delayed)
        with self.assertRaisesRegex(audit.AuditError,"highest priority"):
            audit.reconcile(self.root,index,choices,set(),self.now)
        choices["1"] = ["보류","최신 공식 발표와 조치 시점 추가 확인",""]
        pending,_ = audit.reconcile(self.root,index,choices,{"1"},self.now)
        self.assertEqual(pending[1]["unverified"],"시간 부족")
        self.assertNotIn("attempt",pending[1])
        self.assertIn("시간 부족 미검증 1건",audit.footer(dict(original=1,title_only=0,unread=0,
                      decisions=[1,2],unverified={"시간 부족":1})))
        for label in ("채택","중복","비대상"):
            choices["2"] = [label,"제목만으로 확인한 것으로 처리하려는 입력","example"]
            with self.assertRaisesRegex(audit.AuditError,"requires source"):
                audit.reconcile(self.root,index,choices,{"1"},self.now)

    def test_duplicate_relations_and_initial_exclusion(self):
        url = "https://example.org/a"
        row = dict(title="new announcement",source="github",url=url,at=None)
        audit.save(self.root/"changes.json",{"1":dict(kind="최초 공개, 대상 아님", source=url)})
        choice = ["비대상","최초 공개된 권고의 적용 환경이 편집 대상 밖임",""]
        self.assertEqual(audit.reconcile(self.root,{"1":row},{"1":choice},{"1"},self.now),([],[]))
        carried = dict(row, first_seen=(self.now-timedelta(days=1)).isoformat())
        self.assertEqual(audit.priority(carried), audit.priority(row))
        self.assertEqual(audit.reconcile(self.root,{"1":carried},{"1":choice},{"1"},self.now),([],[]))
        with self.assertRaisesRegex(audit.AuditError, "initial scope"):
            audit.reconcile(self.root,{"1":dict(carried,revised=True)},{"1":choice},{"1"},self.now)
        choices = {"1":["중복","같은 회차의 대표 기사와 확인한 대응이 동일하다","story"],
                   "2":["채택","대표 기사","story"]}
        index = {"1":row,"2":dict(row,url="https://example.org/other")}
        self.assertEqual(audit.relations(index,choices,{"story"})[1][0][:3],["1","2","story"])
        self.assertEqual(audit.relations(index,choices,set())[0],[["story",None]])

    def test_expiring_update_and_oldest_first(self):
        from unittest.mock import patch
        cut = datetime(2026,12,29,7,30,tzinfo=collector.KST)
        near = cut - timedelta(days=7) + timedelta(hours=5,minutes=30)
        url = "https://example.org/"
        def item(key, start):
            return dict(source="github",title="new release",url=url+key,at=start.isoformat(),
                        first_seen=start.isoformat(),due=cut.isoformat(),held_reason="review")
        pending = [item("recent",cut-timedelta(days=1)),item("old",near),item("updated",near)]
        page = self.root/"feed"
        page.write_text(json.dumps([0,"github","new release",url+"updated",cut.isoformat(),"in_window"]))
        with patch.object(audit,"followups",return_value=pending):
            audit.begin(self.root,dict(cutoff=cut.isoformat(),collection={},eligible_count=1,
                        pages=[dict(index=str(page),count=1)]),self.state)
        index = audit.read(self.root/"index.json")
        self.assertEqual([r["url"] for r in index.values()],[url+"old",url+"recent",url+"updated"])
        self.assertTrue(index["3"]["revised"])
        self.assertEqual(index["3"]["first_seen"],cut.isoformat())
        queue,expired = audit.reconcile(self.root,{"3":index["3"]},{"3":["보류","재확인",""]},
                                        {"3"},cut.replace(hour=13,minute=0))
        self.assertEqual(expired,[])
        self.assertTrue(queue[0]["revised"])

    def test_first_observation_respects_revision_cutoff(self):
        from unittest.mock import patch
        cut = self.now
        rows = [dict(source="github", url=f"https://example.org/{i}", title="notice",
                     published=(cut-timedelta(days=1)).isoformat(), updated=stamp,
                     eligible_at=cut.isoformat(), window_status="in_window")
                for i, stamp in enumerate((cut.isoformat(), (cut-timedelta(days=1)).isoformat(),
                                           (cut+timedelta(seconds=1)).isoformat(), None))]
        with patch("tempfile.tempdir", str(self.root)):
            pages = daily_feeds.write_pages(rows)
        with patch.object(audit, "rechecks", return_value=[(dict(rows[0], url="https://example.org/r"), ["High","review"])]):
            audit.begin(self.root, dict(cutoff=cut.isoformat(), collection={}, eligible_count=4, pages=pages), self.state)
        index = audit.read(self.root/"index.json")
        self.assertEqual({r["url"] for r in index.values() if r.get("revised")}, {rows[0]["url"],"https://example.org/r"})
        self.assertEqual(audit.priority(index["5"]), 3)
        audit.save(self.root/"changes.json", {"5":dict(kind="최초 공개, 대상 아님", source=rows[0]["url"])})
        with self.assertRaisesRegex(audit.AuditError, "initial scope"):
            audit.reconcile(self.root, {"5":index["5"]}, {"5":["비대상","처음 공지된 제품이 대상 범위 밖임",""]}, {"5"}, cut)

    def test_github_registration_and_prior_version(self):
        from unittest.mock import patch
        cut = self.now
        def item(i, gap, source="github"):
            return dict(source=source, id=str(i), url=f"https://example.org/{i}", title="update_match field",
                        published=(cut-timedelta(seconds=gap)).isoformat(), updated=cut.isoformat(),
                        eligible_at=cut.isoformat(), window_status="in_window")
        rows = [item(i, gap) for i, gap in enumerate((0, 2, 5, 299, 300, 301))]
        rows += [item(6, 2, "msrc"), dict(item(7, 2), title="Update: scope changed"), item(8, 2)]
        checks = [dict(r, url=r["url"]+"r") for r in rows[:7]] + [dict(rows[8], id="previous")]
        with patch("tempfile.tempdir", str(self.root)):
            pages = daily_feeds.write_pages(rows)
        with patch.object(audit, "rechecks", return_value=[(r, ["Medium","review"]) for r in checks]):
            audit.begin(self.root, dict(cutoff=cut.isoformat(), collection={}, eligible_count=len(rows), pages=pages), self.state)
        index = audit.read(self.root/"index.json")
        self.assertEqual({r["url"].split("/")[-1] for r in index.values() if r.get("revised")},
                         {"5","6","7","8","5r","6r"})
        row = next(r for r in index.values() if r["url"] == rows[1]["url"])
        self.assertEqual(audit.priority(row), 2)
        decision = {"1":["비대상","공식 최초 게시 이력을 확인한 결과 적용 환경이 대상 밖임",""]}
        quote = "Published on Dec 22, 2026"
        api = '"published_at": "2026-12-21T22:00:01Z"'
        invalid = [api.replace("published_at", name) for name in
                   ("updated_at", "republished_at", "first_published_at", "published_at_extra", "published_at2")]
        body = quote + "\n{" + ", ".join([api, *invalid]) + "}"
        h = audit.digest(body)
        def reconcile():
            return audit.reconcile(self.root, {"1":row}, decision, {"1"}, cut, sources={"1":h}, texts={h:body})
        change = dict(kind="최초 공개, 대상 아님", source=row["url"])
        for value in ("", "Published on Dec 21, 2026", api.replace("01Z", "02Z"), *invalid, quote, api):
            (self.root/"changes.json").write_text(json.dumps({"1":dict(change, initial=value)}), encoding="utf8")
            if value in (quote, api):
                self.assertEqual(reconcile(), ([],[]))
            else:
                with self.assertRaisesRegex(audit.AuditError, "initial publication evidence"):
                    reconcile()
        pending, _ = audit.reconcile(self.root, {"1":row}, {"1":["보류","확인 중",""]}, {"1"}, cut)
        self.assertNotIn("check_initial", pending[0])
        self.assertNotIn("github_version", pending[0])
        later = self.root/"later"
        later.mkdir()
        with patch("tempfile.tempdir", str(self.root)), patch.object(audit, "followups", return_value=pending):
            pages = daily_feeds.write_pages([dict(rows[1], title="changed affected versions", eligible_at=None)], cutoff=cut)
            audit.begin(later, dict(cutoff=cut.isoformat(), collection={}, review_count=1, review_pages=pages), self.state)
        self.assertTrue(audit.read(later/"index.json")["1"]["revised"])

    def test_powershell_failure_log(self):
        import sys
        from unittest.mock import patch
        audit.save(self.root/"index.json", {"1":dict(title="notice", url="https://example.org/a")})
        path = self.root/"error.txt"
        for message, kind in (("작업 시간을 초과했습니다.", "timeout"),
                              ("원격 이름을 확인할 수 없습니다.: 'no-such-host.invalid'", "dns"),
                              ("The remote name could not be resolved: 'no-such-host.invalid'", "dns"),
                              ("기본 연결이 닫혔습니다. 받기에서 예기치 않은 오류가 발생했습니다.", "reset")):
            self.assertEqual(audit.failure_kind(message), kind)
            self.assertIsNone(audit.failure_kind(message+" 오류를 해결하는 방법"))
            self.assertIsNone(audit.failure_kind(message+"\n오류를 해결하는 방법"))
            path.write_text("Invoke-WebRequest : "+message+"\n위치 test.ps1:1", encoding="utf8")
            with patch.object(sys, "argv", ["audit","source",str(self.root),"--row","1","--failed",kind,"--file",str(path)]):
                with self.assertRaisesRegex(audit.AuditError, "source unavailable"):
                    audit.main()
            self.assertEqual(audit.failures(self.root)["1"][2], kind)
        self.assertFalse((self.root/"source.jsonl").exists())

    def test_output_failure_cannot_complete_review(self):
        import sys
        from unittest.mock import patch
        audit.save(self.root/"index.json", {"1":{"title":"notice"}})
        path = self.root/"in.txt"
        path.write_text("notice",encoding="utf8")
        with patch.object(sys,"argv",["audit","source",str(self.root),"--row","1","--file",str(path)]), \
                patch("builtins.print", side_effect=BrokenPipeError), self.assertRaises(BrokenPipeError):
            audit.main()
        for name in ("source-progress.jsonl","source.jsonl"):
            self.assertFalse((self.root/name).exists())

    def test_transport_errors_are_not_time_short(self):
        for body,kind in (("Invoke-WebRequest : The remote server returned an error: (403) Forbidden.","403"),
                          ("Invoke-RestMethod: Response status code does not indicate success: 429 (Too Many Requests).","429"),
                          ("Invoke-WebRequest : The operation has timed out","timeout"),
                          ("HTTP 401 Unauthorized","4xx"),("HTTP Error 410: Gone","4xx"),
                          ("HTTP 451","4xx"),("curl: (22) The requested URL returned error: 403","403"),
                          ("Request failed with status code 403","403"),("curl: (35) TLS connect error","reset"),
                          ("원격 서버에서 (403) 사용할 수 없음 오류를 반환했습니다.","403"),
                          ("작업 시간이 초과되었습니다.","timeout")):
            self.assertEqual(audit.failure_kind(body),kind)
        for body in ("404 Media reports","500 organizations affected","Timeout handling flaw","Forbidden header bypass"):
            self.assertFalse(audit.blocked(body))

    def test_shortage_footer_preserves_both_categories(self):
        quality = dict(decisions=[1,31],original=1,title_only=0,unread=0,unverified={"시간 부족":30},
                       time_short=dict(harm=29,high=3))
        self.assertIn("시간 부족 미검증 30건 (악용 또는 피해 신호 29건, High 이상 재검토 3건)",audit.footer(quality))

    def test_current_edition_different_advisory_id(self):
        index = {"1":dict(source="github",title="Duplicate Advisory",url="https://example.org/GHSA-abcd-efgh-1234"),
                 "2":dict(source="github",title="vendor",url="https://example.org/notice")}
        choices = {"1":["중복","같은 회차의 대표 기사와 확인한 대응이 동일하다","cve-2026-15101"],
                   "2":["채택","대표 기사","cve-2026-15101"]}
        with self.assertRaisesRegex(audit.AuditError,"identifier link"):
            audit.relations(index,choices,{"cve-2026-15101"})
        choices["1"][1] = "CVE-2026-15101에서 원문과 대조해 동일한 사건으로 통합"
        self.assertEqual(len(audit.relations(index,choices,{"cve-2026-15101"})[1]),1)

    def test_meaningless_changes_and_technical_updates(self):
        row = dict(title="CVE-2026-1510",source="msrc",url="https://example.org/notice",at=None)
        choice = ["비대상","공급사 수정 내역과 이전 표기를 비교했다",""]
        text = "CVE-2026-1510 affected severity fixed 1.9 fixed 2.0"
        h = audit.digest(text)
        (self.root/"source-evidence").mkdir()
        (self.root/"source-evidence"/(h+".txt")).write_bytes(text.encode())
        (self.root/"source.jsonl").write_text(json.dumps(["1",h,""]))
        for old,new in (("a","e"),(".","0"),("affected","severity"),("fixed 1.9","fixed 2.0")):
            (self.root/"changes.json").write_text(json.dumps({"1":dict(kind="정보성",source=row["url"],before=old,after=new)}))
            with self.assertRaises(audit.AuditError):
                audit.reconcile(self.root,{"1":row},{"1":choice},{"1"},self.now)

    def test_independent(self):
        cases = {str(i): {"state":"신규"} for i in range(10)}
        output = audit.assess(cases, set(list(cases)[:6]), dict.fromkeys(cases,"근거"))
        self.assertEqual(output["included"], [6,10])
        self.assertEqual(output["explained"], [10,10])
        stamp = self.now-timedelta(days=100)
        audit.save(self.root / "run.json", dict(start=(stamp-timedelta(days=1)).isoformat(),
                   cutoff=stamp.isoformat(), collection={"audit":"a"}))
        case = dict(event="example", state="신규", url="https://example.org/a", at=stamp.date().isoformat(), reason="보도")
        sample = dict(editor="editor", judge="judge", cases=[case, dict(case)])
        audit.freeze(self.root, sample)
        self.assertEqual(list(audit.read(self.root / "sample.json")["cases"]), ["example"])
        self.assertEqual(audit.read(self.root / "sample.json")["cases"]["example"]["state"], "판정불가")
        audit.start_edit(self.root)
        with self.assertRaises(ValueError):
            audit.freeze(self.root, sample)

    def test_search_evaluation_and_receipt(self):
        ex = Path(__file__).resolve().parents[1] / "examples"
        card, report = scheduled_fixture(self.root, ex / "card.json", ex / "report.md")
        c = audit.read(card)
        text = report.read_text(encoding="utf8")
        audit.evaluate(self.root, c, text, audit.read(ex / "audit.json")["judgement"])
        self.assertEqual(audit.read(self.root / "evaluation.json")["included"], [1, 1])
        with self.assertRaises(ValueError):
            audit.verify(self.root, c, text.replace("미열람 0", "미열람 3"))
        for value, body in (("실패","HTTP 500"),("0건","[]"),("부적격","outside window")):
            audit.record_search(self.root, value, value, body)
        self.assertEqual(len({x[0] for x in audit.searches(self.root, c).values()}), 5)
        with self.assertRaises(ValueError):
            audit.freeze(self.root, dict(editor="same", judge="same", cases=[]))

    def test_five_and_privacy(self):
        self.assertFalse(audit.public("https://example.org/a?token=test"))
        paths = []
        for stamp in ("22T13", "23T07", "23T13", "25T13", "28T07"):
            p = self.root / stamp
            p.mkdir()
            paths.append(p)
            audit.save(p / "evaluation.json", dict(rule=audit.RULE, cutoff="2026-12-"+stamp+":00:00+09:00",
                       included=None, explained=None, missing=[], unread=0, limit="no judge"))
        results = audit.five(paths)
        self.assertEqual(len(results), 5)
        self.assertTrue(all(row["status"] == "미평가" for row in results))
        with self.assertRaises(ValueError):
            audit.five(paths[:-1]+[paths[0]])
        for p in paths:
            entry = audit.read(p / "evaluation.json")
            entry["rule"] = "coverage-2"
            (p / "evaluation.json").write_text(json.dumps(entry), encoding="utf8")
        self.assertEqual(len(audit.five(paths)), 5)
        entry["rule"] = audit.RULE
        (paths[0] / "evaluation.json").write_text(json.dumps(entry), encoding="utf8")
        with self.assertRaisesRegex(audit.AuditError, "five with same rules"):
            audit.five(paths)

    def test_source_file_and_error(self):
        import io
        import sys
        from contextlib import redirect_stdout, redirect_stderr
        from unittest.mock import patch
        import urgent_discord
        p = self.root / "text.txt"
        for label in ("임시 조치", "해결 방법", "Mitigation:"):
            p.write_text("### " + label + "\n임시 응답", encoding="utf-8-sig")
            result = audit.evidence(audit.input_text(p, None))
            self.assertIn("임시 응답", result)
            self.assertNotIn("절 없음", result)
        for body in ("HTTP 403 Forbidden", "Access denied"):
            self.assertEqual(audit.evidence(body), "가져오기 실패")
        for raw in (b"### ???", b"\xff", b"\0"):
            p.write_bytes(raw)
            with self.assertRaises(audit.AuditError):
                audit.input_text(p, None)
        err = io.StringIO()
        with patch.object(urgent_discord, "main", side_effect=lambda _: audit.mitigation(
                {"identity": {}}, "private-content", {})), redirect_stderr(err):
            self.assertEqual(urgent_discord.run([]), 2)
        self.assertEqual(err.getvalue().strip(), "audit: missing mitigation fields")
        with patch.object(urgent_discord, "main", side_effect=ValueError("audit: private-content")), redirect_stderr(err):
            self.assertEqual(urgent_discord.run([]), 2)
        self.assertNotIn("private-content", err.getvalue())

    def test_source_row_and_offset_are_independent(self):
        import io
        import sys
        from contextlib import redirect_stdout
        from unittest.mock import patch
        audit.save(self.root / "index.json", {"150": {"title": "fixture"}})
        path = self.root / "source.txt"
        path.write_text("### Mitigation\n" + "A" * 4500 + "TAIL", encoding="utf8")
        def show(*options):
            output = io.StringIO()
            with patch.object(sys, "argv", ["audit", "source", str(self.root), *options, "--file", str(path)]), redirect_stdout(output):
                audit.main()
            return output.getvalue()
        first = show("--row", "150")
        self.assertIn("Mitigation", first[:150])
        self.assertIn("--row 150 --offset 4000", first)
        self.assertEqual(audit.read(self.root / "index.json")["150"]["title"], "fixture")
        self.assertFalse((self.root / "source.jsonl").exists())
        self.assertIn("TAIL", show("--row", "150", "--offset", "4000"))
        self.assertEqual(len((self.root / "source.jsonl").read_text().splitlines()), 1)
        self.assertIn("TAIL", show("4000"))
        with self.assertRaisesRegex(audit.AuditError, "source row"):
            show("--row", "151")

    def test_source_tail_does_not_claim_missing_middle_and_preserves_crlf(self):
        import io
        import sys
        from contextlib import redirect_stdout
        from unittest.mock import patch
        audit.save(self.root / "index.json", {"1": {"title": "fixture"}})
        path = self.root / "source.txt"
        raw = ("### Mitigation\r\n" + "A" * 9000).encode()
        path.write_bytes(raw)
        def show(offset):
            with patch.object(sys, "argv", ["audit", "source", str(self.root), "--row", "1",
                    "--advisory", "https://example.org/advisory", "--offset", str(offset), "--file", str(path)]), redirect_stdout(io.StringIO()):
                audit.main()
        show(8000)
        show(0)
        self.assertFalse((self.root / "source.jsonl").exists())
        self.assertFalse((self.root / "advisory.jsonl").exists())
        show(4000)
        self.assertEqual(len((self.root / "source.jsonl").read_text().splitlines()), 1)
        body = raw.decode()
        self.assertEqual((self.root / "source-evidence" / (audit.digest(body)+".txt")).read_bytes(), raw)

    @unittest.skipUnless(__import__("os").name == "nt", "Windows PowerShell 5.1")
    def test_powershell_51(self):
        import subprocess
        import sys
        def ps(cmd):
            return subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                "if ($PSVersionTable.PSVersion.Major -ne 5) {exit 10}; " + cmd + "; exit $LASTEXITCODE"],
                cwd=Path(__file__).resolve().parents[1], capture_output=True, timeout=30)
        python = "& '" + sys.executable.replace("'", "''") + "' -B -X utf8 "
        folder = "'" + str(self.root).replace("'", "''") + "'"
        path = self.root / "body.txt"
        path.write_text("### 완화책\n정적 응답", encoding="utf-8-sig")
        script = self.root / "input.py"
        script.write_text("print('### 완화책\\n정적 응답')", encoding="utf8")
        result = ps(python + folder[:-1] + "\\input.py' | " + python + "-m src.audit source .")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b"damaged input", result.stderr)
        (self.root / "editing.json").write_text("{}")
        for action in ("source " + folder, "search " + folder + " P1국내 관련"):
            result = ps(python + "-m src.audit " + action + " --file " + folder[:-1] + "\\body.txt'")
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("정적 응답", result.stdout.decode("utf8"))
            self.assertNotIn(b"\xef\xbb\xbf", result.stdout)

    def test_hold_only_unsafe_row(self):
        rows = [dict(source="test", title="sample", url="https://example.org/a"+suffix)
                for suffix in ("", "?key=hidden")]
        run = dict(collection={}, cutoff=self.now.isoformat(), eligible_count=2, pages=daily_feeds.write_pages(rows))
        self.addCleanup(checkpoints.cleanup, run)
        audit.begin(self.root, run, self.state)
        index = audit.read(self.root / "index.json")
        self.assertEqual(index["1"]["url"], rows[0]["url"])
        self.assertNotIn("hidden", str(index))
        self.assertEqual(audit.read(self.root / "decisions.json")["2"][0], "보류")

    def test_manual_guard(self):
        import urgent_discord as sender
        from unittest.mock import patch
        self.assertNotEqual(sender.brief_event(self.now.date(), "manual"),
                            sender.brief_event(self.now.date(), "1300"))
        with patch.object(sender, "send") as transport:
            with self.assertRaises(audit.AuditError):
                sender.send_brief(self.db, self.now.date(), "manual")
            transport.assert_not_called()

    def test_shared_table(self):
        prior = {}
        item = dict(event="a", review={"result":"확인","url":"link"}, identity=dict(product="PHP", patch="1.2", source="link"),
                    mitigation=dict(state="있음", opened=True, text="정적 응답", condition="특정 구성"))
        audit.mitigation(item, "link | 특정 구성 정적 응답", prior)
        self.assertFalse(prior)
        audit.mitigation(item, "link 특정 구성 정적 응답\n| A | B |\n|---|---|\n| a | b |", prior)
        item["mitigation"].update(table="a", text="포함 제한")
        audit.mitigation(dict(item,event="b"), "link 특정 구성 포함 제한", prior)
        item["identity"]["patch"] = "1.3"
        with self.assertRaises(ValueError):
            audit.mitigation(item, "link 특정 구성 포함 제한", prior)
        item["mitigation"].update(state="미확인", reason="설명")
        with self.assertRaises(ValueError):
            audit.mitigation(item, "link 특정 구성 포함 제한 미확인", prior)
