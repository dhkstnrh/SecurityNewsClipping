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
                                                          self.now.isoformat()]),encoding="utf8")
        validate()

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
        self.assertEqual(len((self.root / "source.jsonl").read_text().splitlines()), 1)
        self.assertIn("TAIL", show("--row", "150", "--offset", "4000"))
        self.assertIn("TAIL", show("4000"))
        with self.assertRaisesRegex(audit.AuditError, "source row"):
            show("--row", "151")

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
