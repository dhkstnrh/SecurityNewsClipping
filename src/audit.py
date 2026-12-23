"""Private, per-slot editorial checks. No network, publishing or ledger writes."""
import argparse
import hashlib
import json
import random
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

UTC = timezone.utc
RULE = "coverage-2"
SENSITIVE = re.compile(r"주민등록번호|주민번호|환불계좌|카드번호|결제정보|payment card|credit card|social security|"
                       r"CVSS.{0,12}(?:9\.\d|10\b)|max[- ]severity|실제 악용|악용 중|공격에 악용|actively exploited|"
                       r"exploited in|in the wild|attackers use|서비스 중단|운영 중단|접속 장애|takes? .*offline|outage|shut down", re.I)
INCIDENT = re.compile("유출|침해|탈취|피해|피싱|노출|해킹|breach|leak|stolen|expos|steal|hack|compromis|exploited", re.I)
SIZE = re.compile(r"(?<![\d.])(?:\d+(?:[.,]\d+)?\s*(?:million|billion)|[1-9]\d*\s*억|[1-9]\d+(?:\.\d+)?\s*만|"
                  r"[1-9]\d{2},?\d{3}\b|[1-9]\d{2,}k\b)", re.I)


class AuditError(ValueError):
    """Only literal diagnostic labels, never evidence or paths."""


def check(ok, label):
    if not ok:
        raise AuditError("audit: " + label)


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def save(path, obj):
    with path.open("x", encoding="utf8") as stream:
        json.dump(obj, stream, ensure_ascii=False, indent=2)


def public(url):
    try:
        p = urlsplit(url)
    except ValueError:
        return False
    return (p.scheme == "https" and p.hostname and p.username is None and "/webhooks/" not in p.path
            and not re.search(r"(?i)[?&](?:token|secret|key|signature|auth|access_token)=", url))


def signal(title):
    return bool(SENSITIVE.search(title) or (INCIDENT.search(title) and
                SIZE.search(re.sub(r"CVE-\d+-\d+", "", title, flags=re.I))))


def rechecks(state, cutoff):
    if not state.exists():
        return
    with closing(sqlite3.connect(state.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        tables = {x for x, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"review_log", "candidates"} <= tables:
            return
        for raw, evidence in db.execute("""SELECT c.content,r.evidence FROM candidates c
                JOIN review_log r ON c.id=r.subject WHERE r.source='rejected' AND c.disposition='rejected'
                AND c.observed>? AND c.observed<=? ORDER BY c.observed,c.id""",
                ((cutoff - timedelta(days=7)).isoformat(), cutoff.isoformat())):
            item, review = json.loads(raw), json.loads(evidence)
            yield item, [review.get("grade"), review.get("reason")]


def begin(root, run, state):
    rows = {}
    for group, total in (("pages", "eligible_count"), ("review_pages", "review_count")):
        count = 0
        for page in run.get(group, []):
            lines = Path(page["index"]).read_text(encoding="utf8").splitlines()
            check(len(lines) == page["count"], "page")
            for i, line in enumerate(lines):
                pos, source, title, url, stamp, status = json.loads(line)
                check(i == pos, "index")
                if not public(url):
                    rows[("held", group, count, i)] = dict(source=source, title="URL 검증 보류", url=None,
                                                           at=stamp, window="unsafe")
                    continue
                rows.setdefault(url, dict(source=source, title=title, url=url, at=stamp, window=status))
            count += len(lines)
        check(count == run.get(total, 0), "count")
    cutoff = datetime.fromisoformat(run["cutoff"]).astimezone(UTC)
    for item, reason in rechecks(state, cutoff):
        url = item["url"]
        if not public(url):
            rows[("held", item["id"])] = dict(source=item.get("source", "legacy"), title="URL 검증 보류",
                                              url=None, at=item.get("published"), window="unsafe")
            continue
        unknown = item.get("source") == "boannews" and url.lower().endswith("/articleview.html")
        key = item["id"] if unknown else url
        row = rows.setdefault(key, dict(source=item.get("source", "legacy"), title=item["title"],
                                         url=None if unknown else url, at=item.get("published"), window="recheck"))
        row["urgent"] = reason
    index = {str(i): row for i, row in enumerate(rows.values(), 1)}
    run["collection"]["audit"] = digest([run["cutoff"], index])
    save(root / "index.json", index)
    save(root / "decisions.json", {k: (["보류", "공개 URL 검증 실패로 보류", ""]
                                    if row["window"] == "unsafe" else ["미열람", "", ""])
                                   for k, row in index.items()})


def titles(index):
    for key, row in index.items():
        tag = "!" if signal(row["title"]) else ""
        note = json.dumps(row["urgent"], ensure_ascii=False) if "urgent" in row else ""
        yield f'{key}{tag} {row["source"]} {row["title"]} {note}'.rstrip()


def blocked(body):
    return bool(re.search(r"(?i)^\s*(?:HTTP(?:/[\d.]+)?\s+[45]\d\d\b|(?:403|404|500)\b|access denied|forbidden\b)",
                          body[:256]))


def input_text(path, stream):
    try:
        raw = path.read_bytes() if path else stream.buffer.read()
        body = raw.decode("utf-8-sig")
    except UnicodeError:
        raise AuditError("audit: invalid UTF-8 input") from None
    check(not re.search(r"\?{3,}|\ufffd|\x00|(?m:^#+\s*\?+\s*$)", body), "damaged input; use --file UTF-8")
    return body


def evidence(body):
    body = body.lstrip("\ufeff")
    if not body.strip() or blocked(body):
        return "가져오기 실패"
    # Raw Markdown or rendered text. Preserve the entire source, including nonstandard headings.
    body = re.sub(r"(?<!\S)(Mitigations?|Workarounds?|Affected versions|Patched versions|Data retention|Availability|임시 조치|해결 방법|완화책)(?=[: ]+)",
                  r"\n\1\n", body)
    pieces = re.split(r"(?im)(?=^[# \t]*(?:mitigations?|workarounds?|완화책|임시 조치|해결 방법|affected versions|conditions?|"
                      r"patched versions|data retention|availability)\s*[:\n])", body)
    best = [p for p in pieces if re.match(r"(?i)^[# \t]*(mitigation|workaround|완화책|임시 조치|해결 방법)", p)]
    other = [p for p in pieces if p not in best]
    return "\n".join((best or ["완화책 절 없음, 본문 직접 대조"]) + other[1:] + other[:1])


def strata(index, seed):
    rng = random.Random(seed)
    bins = [[], [], []]
    for key, row in index.items():
        if signal(row["title"]):
            continue
        special = "trending" in row["source"] or re.search("홍보|포토|수상", row["title"])
        bins[2 if special else int(not INCIDENT.search(row["title"]))].append(key)
    return [rng.sample(b, min(n, len(b))) for b, n in zip(bins, (5, 5, 2))]


def freeze(root, sample):
    check(not any((root / f).exists() for f in ("inventory.json", "draft.json", "report.md", "card.json",
                                                  "editing.json")), "late sample")
    run = read(root / "run.json")
    now = datetime.now(UTC)
    check(sample["editor"] and ((not sample["cases"] and sample.get("limit")) or
          (sample["editor"] != sample["judge"] and sample["judge"])), "independence")
    start, end = (datetime.fromisoformat(run[k]) for k in ("start", "cutoff"))
    check(end <= now, "early")
    cases = {}
    for row in sample["cases"]:
        key = row["event"].lower()
        check(key and public(row["url"]) and row["reason"].strip(), "sample evidence")
        stamp = datetime.fromisoformat(row["at"])
        if not stamp.tzinfo:
            check(start.date() <= stamp.date() <= end.date(), "sample date")
            if stamp.date() in (start.date(), end.date()):
                row["state"] = "판정불가"
        else:
            check(start < stamp <= end, "sample window")
        check(row["state"] in ("신규", "기발송", "제외", "판정불가", "불일치"), "sample state")
        if key in cases:
            check(cases[key]["state"] == row["state"], "conflicting reprint")
        cases[key] = row
    check(cases or sample.get("limit"), "missing sample limitation")
    save(root / "sample.json", dict(cases=cases, at=now.isoformat(), audit=run["collection"]["audit"],
                                     limit=sample.get("limit"), judge=sample["judge"], editor=sample["editor"]))


def start_edit(root):
    sample = read(root / "sample.json")
    if not (root / "editing.json").exists():
        check(not any((root / f).exists() for f in ("inventory.json", "draft.json", "report.md", "card.json")),
              "late editing marker")
        save(root / "editing.json", dict(sample=digest(sample), at=datetime.now(UTC).isoformat()))
    mark = read(root / "editing.json")
    check(mark["sample"] == digest(sample) and sample["at"] <= mark["at"], "sample changed")
    return mark


def display(root, page):
    start_edit(root)
    index = read(root / "index.json")
    rows = list(titles(index))
    check(1 <= page <= max(1, (len(rows)+19)//20), "page")
    block = rows[(page-1)*20:page*20]
    print(*block, sep="\n")
    print("page", page, "/", max(1, (len(rows)+19)//20), flush=True)
    with (root / "display.jsonl").open("a", encoding="utf8") as out:
        print(json.dumps([page, digest(block)]), file=out)


def record_search(root, name, result, output):
    check(result in ("관련", "0건", "부적격", "실패", "제한"), "search outcome")
    check(output.strip() and (root / "editing.json").exists(), "search evidence")
    with (root / "search.jsonl").open("a", encoding="utf8") as stream:
        row = [name, result, datetime.now(UTC).isoformat(), digest(output)]
        stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps(row, ensure_ascii=False))


def searches(root, card):
    rows = {}
    log = root / "search.jsonl"
    for line in log.read_text(encoding="utf8").splitlines() if log.exists() else []:
        name, result, at, fingerprint = json.loads(line)
        rows[name] = (result, at)
    for name, row in card["searches"].items():
        if row["result"] == "미확인":
            check(name not in rows, "unreported search")
        else:
            check(name in rows, "missing search result")
            outcome, row["at"] = rows[name]
            check(row["result"] == {"관련": "확인", "0건": "없음", "부적격": "없음",
                                    "실패": "실패", "제한": "제한"}[outcome], "search mismatch")
    for source, (unknown, *_rest) in card["collection"]["coverage"].items():
        if unknown and source in ("github", "geeknews"):
            name = "coverage:" + source
            check(name in card["searches"], "missing coverage search")
            check(card["searches"][name]["result"] == ("미확인" if name not in rows else
                  {"관련": "확인", "0건": "없음", "부적격": "없음", "실패": "실패", "제한": "제한"}[rows[name][0]]),
                  "coverage search mismatch")
    for tier, group in card["edition_plan"].items():
        for area in ("국내", "해외"):
            row = group[area]
            if row["state"] == "미수집":
                check(tier + area not in rows, "unreported desk")
            else:
                check(tier + area in rows, "missing discovery result")
                outcome, row["at"] = rows[tier + area]
                check(row["state"] == {"관련": "확인", "실패": "실패"}.get(outcome, "제한"), "desk result")
    return rows


def assess(cases, actual, reasons):
    eligible = {k for k, v in cases.items() if v["state"] == "신규"}
    missing = eligible - actual
    return dict(included=[len(eligible - missing), len(eligible)] if eligible else None,
                explained=[sum(bool(reasons.get(k, "").strip()) for k in cases), len(cases)] if cases else None,
                missing=sorted(missing))


def compare(index, decisions, actual, opened=()):
    check(set(index) == set(decisions), "row mismatch")
    unread, audit = 0, []
    title_only = original = 0
    repeated = {}
    for key, row in index.items():
        decision, why, event = decisions[key]
        check(decision in ("채택", "중복", "비대상", "보류", "미열람"), "decision")
        if row.get("window") == "unsafe":
            check(decision == "보류", "unsafe link held")
        if decision == "미열람":
            check(not event, "unread event")
            unread += 1
            audit.append(key)
            continue
        check(why.strip(), "reason")
        if signal(row["title"]) or "urgent" in row:
            check(len(why.strip()) >= 10, "review reason")
            check(why.strip() not in repeated, "individual review reason")
        repeated[why.strip()] = repeated.get(why.strip(), 0) + 1
        if key in opened:
            original += 1
        else:
            title_only += 1
        if decision == "채택":
            check(event.lower() in actual, "missing selected event")
        elif decision == "중복":
            check(event.strip(), "prior")
        else:
            audit.append(key)
    return unread, audit, original, title_only, max(repeated.values(), default=0)


def compile_review(root, card):
    index, decisions = read(root / "index.json"), read(root / "decisions.json")
    sample, mark = read(root / "sample.json"), read(root / "editing.json")
    data = card["collection"]
    check("audit" in data, "missing audit data")
    check(mark["sample"] == digest(sample) and sample["at"] <= mark["at"]
          and sample["audit"] == data["audit"] == digest([data["cutoff"], index]), "frozen input")
    actual = {x["event"].lower() for x in card["events"] if x.get("mode") != "digest"}
    opened_log = root / "source.jsonl"
    opened = {json.loads(line)[0] for line in opened_log.read_text(encoding="utf8").splitlines()} if opened_log.exists() else set()
    unread, _, original, title_only, repeated = compare(index, decisions, actual, opened)
    display_log = root / "display.jsonl"
    seen = dict(json.loads(line) for line in display_log.read_text(encoding="utf8").splitlines()) if display_log.exists() else {}
    rows = list(titles(index))
    for offset in range(0, len(rows), 20):
        if seen.get(offset // 20 + 1) != digest(rows[offset:offset+20]):
            check(all(decisions[str(i+1)][0] == "미열람" or index[str(i+1)]["window"] == "unsafe" for i in range(offset, min(offset+20, len(rows)))),
                  "display full titles before deciding")
    logs = searches(root, card)
    sources = data["sources"]
    good = {s for s, x in sources.items() if x[0] == "ok"}
    metrics = dict(rule=RULE, response=[len(good), len(sources)],
                   coverage=[sum(not data["coverage"][s][0] for s in good), len(sources)],
                   decisions=[len(index)-unread, len(index)], unread=unread,
                   original=original, title_only=title_only,
                   inventory=[len(actual), sum(len(g["eligible"]) for g in card["edition_plan"].values())],
                   seal=digest([mark, decisions, logs, card["edition_plan"]]))
    data["quality"] = metrics
    if unread and unread * 2 >= len(index):
        print("audit: at least half of candidates unread")
    if repeated >= 5:
        print("audit: repeated decision reason")
    print(f"- 후보 판단 {len(index)-unread}/{len(index)}, 원문 확인 {original}, 제목 판단 {title_only}, 미열람 {unread}")


def mitigation(item, section, previous):
    identity = item["identity"]
    record = item.get("mitigation")
    check(isinstance(record, dict) and {"state", "text", "condition", "opened"} <= record.keys(),
          "missing mitigation fields")
    state, text = record["state"], record["text"]
    check(state in ("있음", "원문에 없음", "미확인") and text.strip() and text in section
          and record["condition"].strip() and record["condition"] in section, "mitigation evidence")
    if state == "미확인":
        check(record["opened"] is False and (item["review"]["result"] != "확인"
              or item["review"]["url"] not in identity["source"])
              and record.get("reason", "").strip() and state in section, "unverified mitigation")
    else:
        check(record["opened"] is True and (state == "있음" or state in section), "source status")
        if state == "원문에 없음":
            check(bool(record.get("reason", "").strip()), "missing absence rationale")
    check(identity["source"].split("](")[-1].rstrip(")") in section, "advisory link")
    if record.get("state") == "있음":
        check(not re.search(r"완화책은? (?:미확인|없)", section), "contradictory mitigation")
    if "table" in record:
        key = record["table"]
        check(key in previous and previous[key] == (identity["product"], identity["patch"]), "shared versions")
    if "표 참조" in section:
        check("table" in record, "missing table reference")
    if re.search(r"(?m)^\|[^\n]+\|\r?\n\|(?:[ \t]*:?-{3,}:?[ \t]*\|){2,}[ \t]*\r?$", section):
        previous[item["event"]] = identity["product"], identity["patch"]


def check_advisory(root, item):
    url = item["identity"]["source"].split("](")[-1].rstrip(")")
    path = root / "advisory.jsonl"
    check(path.is_file() and item.get("mitigation", {}).get("opened") is True, "record advisory before publication")
    with path.open(encoding="utf8") as stream:
        for line in stream:
            link, content, stamp = json.loads(line)
            if link == digest(url) and re.fullmatch("[0-9a-f]{64}", content) and datetime.fromisoformat(stamp).tzinfo:
                return
    check(False, "missing advisory source record")


def reader_checks(root, run, card, report):
    from src.editorial import LINK
    body = report.replace("\r\n", "\n").split("**📡 수집 현황**")[0]
    sections = re.split(r"(?m)^#### \d+\. ", body)
    intro = sections.pop(0)
    if len(sections) >= 10:
        toc = intro.partition("**목차**")[2].split("\n## ")[0]
        for i, section in enumerate(sections, 1):
            check(f"- {i}. {section.splitlines()[0]}" in toc.splitlines(), "incomplete contents")
    check(not re.search(r"기술적 원인과 한계\**를 고려해 영향 버전과 패치를 대조|(?m:^- \*\*(?:첫|회사는|일부|국내|해외|\d+월|은|는|이|가)\*\*)", body),
          "replace filler or empty emphasis")
    if run.get("cutoff") and not run.get("collection", {}).get("manual"):
        when = datetime.fromisoformat(run["cutoff"])
        special = ((when.weekday(), when.hour) in {(4, 13), (0, 7)})
        if special:
            check("선정 기준" in body and "추적 과제" in body, "explain roundup selection and follow-up")
    for alert in run.get("alert_recap", []):
        urls = [url for _, url in LINK.findall(alert["summary"])]
        check(any(url in body for url in urls) or
              (alert["kev"] and alert["event"].upper() in body.upper()), "missing alert recap")
    for item, section in zip((e for e in card["events"] if e.get("mode") != "digest"), sections):
        check(len(section.splitlines()) >= 2, "missing article date")
        title, date = section.splitlines()[:2]
        if item["region"] == "국내" and item["category"] == "사고":
            check("공식" in date or "보도" in date, "identify domestic source")
        for row in item["importance"].values():
            if row["level"] != "unknown":
                reason = LINK.sub("", row["reason"]).strip()
                check(len(reason) >= 8 and reason.rstrip(".") != title.rstrip("."), "explain priority")
        if "identity" in item:
            check_advisory(root, item)


def verify(root, card, report):
    import copy
    from src.mobile import metadata
    rebuilt = copy.deepcopy(card)
    compile_review(root, rebuilt)
    check(card == rebuilt, "modified decisions or timestamps")
    run = read(root / "run.json")
    check(card["collection"]["audit"] == run["collection"]["audit"], "wrong slot")
    if "alert_recap" in run or run.get("collection", {}).get("manual"):
        reader_checks(root, run, card, report)
        check(card["collection"]["patch_reviews"] == run["collection"]["patch_reviews"], "patch inventory changed")
        tracked = {notice["url"] for notice in card["collection"]["patch_reviews"].values()}
        check(all(row["url"] in tracked for row in read(root / "index.json").values()
                  if row["source"] == "kisa" and row.get("url") and row["window"] not in ("recheck", "daily_review")),
              "missing KISA decision")
    inventory = {row["url"]: row["event"].lower() for group in card["edition_plan"].values()
                 for row in group["eligible"]}
    decisions = read(root / "decisions.json")
    for key, row in read(root / "index.json").items():
        if row["url"] in inventory:
            choice, _, event = decisions[key]
            check(choice in ("채택", "중복") and event.lower() in {
                x["event"].lower() for g in card["edition_plan"].values()
                for x in g["eligible"] if x["url"] == row["url"]}, "source decision")
    q = card["collection"]["quality"]
    done, total = q["decisions"]
    check(f"- 후보 판단 {done}/{total}, 원문 확인 {q['original']}, 제목 판단 {q['title_only']}, 미열람 {q['unread']}" in metadata(report).split("**📡 수집 현황**")[-1].splitlines(),
          "missing processing footer")
    sections = re.split(r"(?m)^#### \d+\. ", report)[1:]
    tables = {}
    for item, section in zip([x for x in card["events"] if x.get("mode") != "digest"], sections):
        if "identity" in item:
            mitigation(item, section.split("\n---")[0], tables)


def evaluate(root, card, report, judgement):
    verify(root, card, report)
    index = read(root / "index.json")
    decisions = read(root / "decisions.json")
    sample = read(root / "sample.json")
    events = {e["event"].lower(): e for e in card["events"] if e.get("mode") != "digest"}
    actual = set(events)
    check(judgement["judge"] == sample["judge"], "judge")
    facts = judgement["facts"]
    check(len(facts) == min(2, len(actual)) and set(facts) <= actual, "fact sample")
    check(not any("identity" in e for e in events.values()) or any("identity" in events[k] for k in facts),
          "include vulnerability")
    for row in facts.values():
        check(row["state"] in ("확인", "오류", "미확인") and public(row["url"]) and row["note"].strip(), "fact")
    cases = sample["cases"]
    check(set(judgement["reasons"]) <= set(cases), "sample explanations")
    result = assess(cases, actual, judgement["reasons"])
    unread, audit, _, _, _ = compare(index, decisions, actual)
    groups = strata(index, sample["audit"])
    check(all(judgement["spot"].get(k, "").strip() for group in groups for k in group), "spot audit")
    result.update(card["collection"]["quality"], cutoff=card["collection"]["cutoff"], facts=facts,
                  strata=groups, review=audit, limit=sample["limit"], sample=digest(sample),
                  judgement=judgement, card=digest(card), report=digest(report))
    save(root / "evaluation.json", result)


def five(paths):
    entries = [read(p / "evaluation.json") for p in paths]
    check(len(entries) == 5 and {e["rule"] for e in entries} == {RULE}, "five with same rules")
    times = {datetime.fromisoformat(e["cutoff"]).astimezone(timezone(timedelta(hours=9))) for e in entries}
    check(len(times) == 5 and {(4, 13), (0, 7)} <= {(t.weekday(), t.hour) for t in times}, "Friday and Monday")
    check(sum(t.weekday() == 4 and t.hour == 13 or t.weekday() == 0 and t.hour == 7 for t in times) == 2,
          "three regular slots")
    if any(e["included"] is None or e["explained"] is None for e in entries):
        print("독립 평가 미완료, 미측정 회차 포함")
    return [dict({k: row[k] for k in ("cutoff", "included", "explained", "missing", "unread", "limit")},
                 status="미평가" if row["included"] is None or row["explained"] is None else "평가")
            for row in entries]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["freeze", "titles", "source", "search", "sample", "evaluate", "five"])
    parser.add_argument("--file", type=Path, help="UTF-8 source or search response")
    parser.add_argument("--advisory", help="Public official advisory URL for the supplied text")
    parser.add_argument("--row", help="Candidate row to record as opened")
    parser.add_argument("--offset", type=int, help="Character position for continuing a source")
    parser.add_argument("root", type=Path)
    parser.add_argument("args", nargs="*")
    opt = parser.parse_args()
    root, args = opt.root, opt.args
    if opt.action != "source":
        check(opt.row is None and opt.offset is None and opt.advisory is None, "source options")
    if opt.action == "freeze":
        freeze(root, read(Path(args[0])))
    elif opt.action == "titles":
        display(root, int(args[0]))
    elif opt.action in ("source", "search"):
        import sys
        if opt.action == "source":
            check(len(args) <= 1 and (not args or args[0].isdigit()) and
                  not (args and opt.offset is not None), "source offset")
            offset = opt.offset if opt.offset is not None else int(args[0]) if args else 0
            check(offset >= 0, "source offset")
            if opt.row is not None:
                check(opt.row.isdigit() and opt.row in read(root / "index.json"), "source row")
        body = input_text(opt.file, sys.stdin)
        if blocked(body) or not body.strip():
            if opt.action == "search":
                record_search(root, args[0], "실패", body or "empty")
            raise AuditError("audit: source unavailable")
        if opt.action == "search":
            record_search(root, args[0], args[1], body)
        if opt.advisory:
            check(public(opt.advisory), "public advisory required")
            with (root / "advisory.jsonl").open("a", encoding="utf8") as stream:
                stream.write(json.dumps([digest(opt.advisory), digest(body), datetime.now(UTC).isoformat()]) + "\n")
        if opt.row is not None:
            with (root / "source.jsonl").open("a", encoding="utf8") as stream:
                stream.write(json.dumps([opt.row, digest(body), datetime.now(UTC).isoformat()]) + "\n")
        content = evidence(body) if opt.action == "source" else body
        offset = offset if opt.action == "source" else 0
        print(content[offset:offset+4000])
        if len(content) > offset+4000:
            row = " --row " + opt.row if opt.row is not None else ""
            file = " --file " + json.dumps(str(opt.file), ensure_ascii=False) if opt.file else ""
            print(f"잘림, python -B -X utf8 -m src.audit source {json.dumps(str(root), ensure_ascii=False)}{row} --offset {offset+4000}{file}")
    elif opt.action == "sample":
        print(strata(read(root / "index.json"), read(root / "sample.json")["audit"]))
    elif opt.action == "evaluate":
        from urgent_collector import STATE
        from src.review import edition
        card = read(root / "card.json")
        text = (root / "report.md").read_text(encoding="utf-8-sig")
        check(not card["collection"].get("manual"), "manual excluded")
        cutoff = datetime.fromisoformat(card["collection"]["cutoff"])
        edition(card, text, cutoff, datetime.now(UTC))
        event = cutoff.strftime("daily:%Y-%m-%d:%H%M")
        state = Path(args[1]) if len(args) > 1 else STATE
        with closing(sqlite3.connect(state.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            receipts = {x for x, in db.execute("SELECT revision FROM deliveries WHERE event=? AND status='sent' "
                                              "AND message_id IS NOT NULL", (event,))}
            check(receipts >= {"card", "report"}, "no completed delivery")
            sent = {x for x, in db.execute("SELECT event FROM editorial_events WHERE delivery=? AND mode!='digest'",
                                           (event,))}
            check(sent == {x["event"].lower() for x in card["events"] if x.get("mode") != "digest"}, "events")
            check(any(json.loads(raw) == card["collection"]["quality"] for raw, in db.execute(
                "SELECT evidence FROM review_log WHERE subject=? AND source='coverage:audit'", (event,))), "metrics")
        evaluate(root, card, text, read(Path(args[0])))
    else:
        print(json.dumps(five([root, *map(Path, args)]), ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except AuditError as error:
        raise SystemExit(str(error)) from None
