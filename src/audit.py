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
RULE = "coverage-3"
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


def summary(bundle):
    return dict(rule=RULE, fingerprint=digest(bundle),
                **{k: len(bundle[k]) for k in ("pending", "expired", "isolated")})


def validate_queue(db, event, quality, bundle):
    check(bundle is not None and summary(bundle) == quality.get("queue"), "queue mismatch")
    tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    for key, anchor in bundle["prior"]:
        aliases = {key}
        if "editorial_aliases" in tables:
            aliases.update(x[0] for x in db.execute("SELECT event FROM editorial_aliases WHERE alias=?", (key,)))
        matches = []
        for name in aliases:
            matches.extend(db.execute("""SELECT e.event, e.summary, a.data, e.delivery, e.step
                FROM editorial_events e JOIN deliveries d ON (e.delivery,e.step)=(d.event,d.revision)
                LEFT JOIN editorial_assessments a ON (a.delivery,a.step,a.event)=(e.delivery,e.step,e.event)
                WHERE e.event=? AND e.delivery<>? AND e.mode!='digest' AND d.status='sent'
                AND d.message_id IS NOT NULL AND (e.delivery NOT LIKE 'daily:%' OR EXISTS
                (SELECT 1 FROM deliveries r WHERE r.event=e.delivery AND r.revision='report'
                AND r.status='sent' AND r.message_id IS NOT NULL))""", (name, event)))
        for name, title, data, delivery, step in matches:
            text = f"{name} {title} {data}"
            if "editorial_aliases" in tables:
                text += " " + " ".join(x[0] for x in db.execute("SELECT alias FROM editorial_aliases WHERE event=?", (name,)))
            if "editorial_event_aliases" in tables:
                text += " " + " ".join(x[0] for x in db.execute(
                    "SELECT alias FROM editorial_event_aliases WHERE event=? AND delivery=? AND step=?", (name,delivery,step)))
            if anchor is None or contains_id(text, anchor):
                break
        else:
            raise AuditError("audit: unrelated prior event")


def followups(state, cutoff, current=None):
    """Replay by cutoff so a late receipt cannot undo a newer resolution."""
    if not state.exists():
        return []
    pending = {}
    with closing(sqlite3.connect(state.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        tables = {x for x, in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {"review_log", "source_checks", "deliveries", "delivery_refs"} <= tables:
            return []
        rows = db.execute("""SELECT s.event, a.evidence, q.evidence, f.ref FROM
            (SELECT event, max(cutoff) AS cutoff FROM source_checks WHERE completed IS NOT NULL
             AND julianday(cutoff)<julianday(?) AND julianday(cutoff)>=julianday(?)-8 GROUP BY event) s
            LEFT JOIN review_log a ON a.subject=s.event AND a.source='coverage:audit'
            LEFT JOIN review_log q ON q.subject=s.event AND q.source='coverage:queue'
            LEFT JOIN delivery_refs f ON f.event=s.event AND f.revision='card'
            WHERE s.event NOT LIKE '%:manual'
            AND 2=(SELECT count(*) FROM deliveries d WHERE d.event=s.event
                AND d.revision IN ('card','report') AND d.status='sent' AND d.message_id IS NOT NULL)
            ORDER BY julianday(s.cutoff)""", (cutoff.isoformat(),)*2)
        import itertools
        import sys
        damaged = []
        for event, copies in itertools.groupby(rows, lambda r: r[0]):
            try:
                group = list(copies)
                if all(not r[2] and (not r[1] or json.loads(r[1]).get("rule") != RULE) for r in group):
                    continue
                check(len(group) == 1, "competing queue")
                _, raw, detail, ref = group[0]
                quality, record = json.loads(raw), json.loads(detail)
                check(quality["rule"] == RULE and ref and record["attempt"] == ref, "queue attempt")
                bundle = record["bundle"]
                check(summary(bundle) == quality["queue"], "queue mismatch")
                for item in bundle["pending"] + bundle["expired"]:
                    check(public(item["url"]) and all(k in item for k in ("at","title","source","held_reason","due"))
                          and datetime.fromisoformat(item["first_seen"]).tzinfo, "invalid item")
                closed = set(bundle["closed"])
            except (ValueError, TypeError, KeyError, AttributeError):
                damaged.append(event)
                continue
            for key in closed:
                pending.pop(key, None)
            for item in bundle["expired"]:
                row = (current or {}).get(item["url"])
                if row and row["at"] == item["at"]:
                    row["first_seen"] = item["first_seen"]
                if row and (item.get("revised") or (row.get("at") and item.get("at") and row["at"] != item["at"])):
                    row["revised"] = True
            for item in bundle["pending"]:
                pending[digest(item["url"])] = item
        if damaged:
            print("audit: isolated queues", len(damaged), *damaged, file=sys.stderr)
    return list(pending.values())


def revised_at(item, cutoff):
    if not item.get("published") or not item.get("updated"):
        return False
    published, updated = map(datetime.fromisoformat, (item["published"], item["updated"]))
    # shortcut: GitHub registration timestamps can drift, revisit this window with more feed samples.
    delay = timedelta(minutes=5) if item.get("source") == "github" else timedelta()
    return updated <= cutoff and updated - published > delay


def github_version(row, version):
    if version and row.get("source") == "github" and row.setdefault("github_version", version) != version:
        row["revised"] = True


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
                row = rows.setdefault(url, dict(source=source, title=title, url=url, at=stamp, window=status))
                github_version(row, page.get("github_versions", {}).get(str(pos)))
                if pos in page.get("revised", ()):
                    row["revised"] = True
            count += len(lines)
        check(count == run.get(total, 0), "count")
    cutoff = datetime.fromisoformat(run["cutoff"]).astimezone(UTC)
    for pending in followups(state, datetime.fromisoformat(run["cutoff"]), rows):
        row = dict(pending)
        if not public(row.get("url")):
            continue
        current = rows.setdefault(row["url"], {**row, "window": "followup"})
        changed = bool(current.get("at") and row.get("at") and current["at"] != row["at"])
        if changed and current.get("source") == "github":
            changed = datetime.fromisoformat(current["at"]) != datetime.fromisoformat(row["at"])
        if current.get("source") == "github" and current["title"][:350] != row["title"][:350]:
            changed = True
        if changed or row.get("revised"):
            current["revised"] = True
        if row.get("urgent"):
            current["urgent"] = row["urgent"]
        current["first_seen"] = row["first_seen"]
        if changed and next_slot(datetime.fromisoformat(run["cutoff"])) >= datetime.fromisoformat(row["first_seen"]) + timedelta(days=7):
            current["first_seen"] = run["cutoff"]
        current["due"] = row["due"]
        current["held_reason"] = row["held_reason"]
    for item, reason in rechecks(state, cutoff):
        url = item["url"]
        if not public(url):
            rows[("held", item["id"])] = dict(urgent=reason, source=item.get("source", "legacy"), title="URL 검증 보류", legacy_id=item["id"],
                                              url=None, at=item.get("published"), window="unsafe")
            continue
        unknown = item.get("source") == "boannews" and url.lower().endswith("/articleview.html")
        key = item["id"] if unknown else url
        stamp = item.get("published")
        updated = None
        if item.get("source") == "github" and item.get("updated"):
            updated = datetime.fromisoformat(item["updated"])
            if updated > cutoff or (stamp and updated < datetime.fromisoformat(stamp)):
                updated = None
            else:
                stamp = item["updated"]
        row = rows.setdefault(key, dict(source=item.get("source", "legacy"), title=item["title"],
                                         url=None if unknown else url, at=stamp, window="recheck"))
        row["urgent"] = reason
        if revised_at(item, cutoff):
            row["revised"] = True
        if updated:
            github_version(row, item.get("id"))
            if row["title"][:350] != item["title"][:350]:
                row["revised"] = True
            if row.get("at") and updated < datetime.fromisoformat(row["at"]) <= cutoff:
                row["revised"] = True
        if unknown:
            row["legacy_id"] = item["id"]
    for row in rows.values():
        if row.get("source") == "github" and row.get("url"):
            if re.match(r"(?i)^\s*(?:\[(?:updated?|revised|갱신|수정)\]|(?:updated?|revised|갱신|수정)\s*[:：-])", row["title"]):
                row["revised"] = True
            if not row.get("revised"):
                row["check_initial"] = True
    ordered = sorted(rows.values(), key=lambda row: (priority(row), datetime.fromisoformat(row.get("first_seen", run["cutoff"]))))
    index = {str(i): row for i, row in enumerate(ordered, 1)}
    run["collection"]["audit_rule"] = RULE
    run["collection"]["audit"] = digest([RULE, run["cutoff"], index])
    save(root / "index.json", index)
    timing(root, "indexed")
    save(root / "decisions.json", {k: (["보류", "공개 URL 검증 실패로 보류", ""]
                                    if row["window"] == "unsafe" else ["미열람", "", ""])
                                   for k, row in index.items()})


def titles(index):
    for key, row in index.items():
        tag = "!" if signal(row["title"]) else ""
        note = json.dumps(row["urgent"], ensure_ascii=False) if "urgent" in row else ""
        if "held_reason" in row:
            note += " 이전 보류: " + row["held_reason"] + " 재검토: " + row["due"]
        yield f'{key}{tag} {row["source"]} {row["title"]} {note}'.rstrip()


def priority(row):
    if signal(row["title"]):
        return 0
    if row.get("urgent", [None])[0] in {"Critical", "High"}:
        return 1
    if important(row):
        update = r"\bupdates?\b" if row.get("source") == "github" else "update"
        return 3 if row.get("revised") or re.search(update + "|갱신|수정|duplicate advisory", row["title"], re.I) else 2
    return 4


def failure_kind(body):
    start = body.lstrip()[:2048].lower()
    if not start:
        return "empty"
    status = re.match(r"(?:http(?:/[\d.]+| error)?\s+|request failed with status code\s+|"
                      r"curl: \(22\)[^\n]*?error:\s*|[^\n]{0,120}원격 서버에서\s*\()([45]\d\d)\b", start)
    if not status:
        status = re.match(r"(?:(?:invoke-webrequest|invoke-restmethod|iwr|irm)\s*:\s*)?"
                          r"(?:the remote server returned an error:\s*\(|response status code does not indicate success:\s*)"
                          r"([45]\d\d)\b", start)
    if not status:
        status = re.match(r"([45]\d\d)(?:\s*$|\s+(?:forbidden|not found|unauthorized|gone|too many requests|"
                          r"internal server error|bad gateway|service unavailable|gateway timeout)\b)", start)
    if not status:
        status = re.search(r"<(?:title|h1)[^>]*>\s*(?:error\s*)?([45]\d\d)\b", start)
    if status:
        if status[1].startswith("5"):
            return "5xx"
        return status[1] if status[1] in {"403", "404", "429"} else "4xx"
    start = re.sub(r"^(?:invoke-webrequest|invoke-restmethod|iwr|irm)\s*:\s*", "", start)
    first, _, rest = start.partition("\n")
    first = first.strip() if not rest.strip() or re.match(r"(?:위치 |at line:|at [a-z]:)", rest) else ""
    if re.fullmatch(r"(?:작업 시간을 초과했습니다|작업 시간이 초과되었습니다)\.?", first):
        return "timeout"
    if re.fullmatch(r"(?:원격 이름을 확인할 수 없습니다\.?|the remote name could not be resolved)(?::\s*'[^']+')?", first):
        return "dns"
    if re.fullmatch(r"기본 연결이 닫혔습니다\.(?: (?:받기|보내기)에서 예기치 않은 오류가 발생했습니다\.)?", first):
        return "reset"
    for name, pattern in (("dns", r".{0,200}(getaddrinfo failed|could not resolve host)"),
                          ("reset",r"(connectionreseterror|connection reset|<urlopen error.*reset|curl: \(35\))"),
                          ("timeout",r"(the (?:operation|request) has timed out\b|timeout\s*$|timeout after \d+|timeouterror\b|the read operation timed out|curl: \(28\)|<urlopen error.*timed out)"),
                          ("blocked", r"(access denied|forbidden\s*$|<urlopen error)")):
        if re.match(pattern, start):
            return name
    return None


def blocked(body):
    return failure_kind(body) is not None


def contains_id(text, anchor):
    # Korean particles can immediately follow an ASCII identifier.
    return bool(re.search(r"(?<![\w-])" + re.escape(anchor) + r"(?![\w-])", text, re.I | re.ASCII))


def identity_ok(row, body):
    if not public(row.get("url")):
        return "url" not in row
    anchor = anchor_for(row)
    if anchor != row["url"]:
        return contains_id(body, anchor)
    return row["url"] in body or row["title"].casefold() in body.casefold()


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


def timing(root, phase):
    # Local milestones, never part of the stable card or public attachment.
    with (root / "timing.jsonl").open("a", encoding="utf8") as out:
        print(json.dumps([phase, datetime.now(UTC).isoformat()]), file=out)


def start_edit(root):
    sample = read(root / "sample.json")
    if not (root / "editing.json").exists():
        check(not any((root / f).exists() for f in ("inventory.json", "draft.json", "report.md", "card.json")),
              "late editing marker")
        save(root / "editing.json", dict(sample=digest(sample), at=datetime.now(UTC).isoformat()))
        timing(root, "editing")
    mark = read(root / "editing.json")
    check(mark["sample"] == digest(sample) and sample["at"] <= mark["at"], "sample changed")
    return mark


def display(root, page):
    start_edit(root)
    index = read(root / "index.json")
    from itertools import islice
    pages = max(1, (len(index)+19)//20)
    check(1 <= page <= pages, "page")
    block = list(titles(dict(islice(index.items(), (page-1)*20, page*20))))
    print(*block, sep="\n")
    print("page", page, "/", pages, flush=True)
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
        check(decision in ("채택", "중복", "비대상", "보류", "미열람", "미검증"), "decision")
        if row.get("window") == "unsafe":
            check(decision == "보류", "unsafe link held")
        if decision == "미검증":
            check(not event and key not in opened and why in ("시간 부족", "구형 근거 부족"), "unverified reason")
            audit.append(key)
            unread += 1
            continue
        if decision == "미열람":
            check(not event, "unread event")
            unread += 1
            audit.append(key)
            continue
        check(why.strip(), "reason")
        if (signal(row["title"]) or "urgent" in row) and row.get("window") != "unsafe":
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


def important(row):
    return (signal(row["title"]) or row.get("source") in {"github", "msrc", "kisa", "php", "nodejs"}
            or re.search(r"\bCVE-\d{4}-\d+\b", row["title"], re.I)
            or row.get("urgent", [None])[0] in {"Critical", "High"})


def failures(root):
    path = root / "unavailable.jsonl"
    return {k: [url, at, why, h] for k, url, at, why, h in
            (json.loads(x) for x in path.read_text(encoding="utf8").splitlines())} if path.exists() else {}


def anchor_for(row):
    match = re.search(r"(?i)CVE-\d{4}-\d+|GHSA-[\w-]+", row["url"] + " " + row["title"])
    return match[0] if match else row["url"]


def next_slot(cutoff):
    from urgent_collector import KST
    cutoff = cutoff.astimezone(KST)
    return (cutoff.replace(hour=13, minute=0) if cutoff.hour < 13 else
            (cutoff + timedelta(days=1)).replace(hour=7, minute=30))


def reconcile(root, index, decisions, opened, cutoff, *, archive=False, sources=None, texts=None):
    """Require evidence or explicit deferral; never decide eligibility from a title."""
    from urgent_collector import KST
    cutoff = cutoff.astimezone(KST)
    due = next_slot(cutoff)
    deferred = read(root / "deferrals.json") if (root / "deferrals.json").exists() else {}
    changes = read(root / "changes.json") if (root / "changes.json").exists() else {}
    check(set(deferred) <= set(index) and set(changes) <= set(index), "review row mismatch")
    unavailable = failures(root)
    shared = set()
    groups = root / "shared-changes.json"
    if groups.exists():
        for group in read(groups):
            for key in group["rows"]:
                check(key in index and key not in changes and index[key]["source"] == "msrc"
                      and group["kind"] == "정보성", "shared revision row")
                shared.add(key)
                changes[key] = dict(group, source=index[key]["url"])
    pending, expired = [], []
    if sources is None:
        evidence_log = root / "source.jsonl"
        sources = {k: h for k, h, _ in map(json.loads, evidence_log.read_text(encoding="utf8").splitlines())} if evidence_log.exists() else {}
    if texts is None:
        texts = {}
    delayed, attempted = [], []
    for key, row in index.items():
        decision, reason, event = decisions[key]
        if not public(row.get("url")):
            check(decision in {"보류", "미열람"}, "invalid URL decision")
            continue
        required = important(row)
        if decision == "채택":
            check(key in opened, "selection requires source")
        if required and decision in {"채택", "중복", "비대상"}:
            check(key in opened, "important decision requires source")
            attempted.append(priority(row))
            if decision == "중복":
                check(len(reason.strip()) >= 12 and bool(event.strip()), "explain duplicate")
                continue
            if decision == "비대상":
                change = changes.get(key, {})
                if change.get("kind") == "최초 공개, 대상 아님":
                    check(change.get("source") == row["url"] and len(reason.strip()) >= 12
                          and not row.get("revised"), "initial scope")
                    if not row.get("check_initial"):
                        continue
                else:
                    check(change.get("kind") in {"기술", "정보성"} and
                          all(isinstance(change.get(f), str) and change[f].strip() for f in ("before", "after"))
                          and " ".join(change["before"].split()).casefold() != " ".join(change["after"].split()).casefold()
                          and change.get("source") == row["url"], "record technical or informational change")
                fingerprint = sources.get(key)
                check(fingerprint and re.fullmatch("[0-9a-f]{64}", fingerprint), "missing change evidence")
                if fingerprint not in texts:
                    body = (root / "source-evidence" / (fingerprint + ".txt")).read_bytes().decode("utf8")
                    check(digest(body) == fingerprint, "change evidence mismatch")
                    texts[fingerprint] = body
                text = texts[fingerprint]
                if change["kind"] == "최초 공개, 대상 아님":
                    quote = change.get("initial")
                    check(isinstance(quote, str) and len(quote.strip()) >= 12 and quote.strip() in text
                          and re.search(r"(?i)\bpublished(?:_at)?\b|initial release|최초 공개|최초 게시", quote)
                          and re.search(r"\b(?:19|20)\d{2}", quote),
                          "initial publication evidence")
                    continue
                before, after = (change[k].strip().casefold() for k in ("before","after"))
                check(all(len(re.sub(r"\W", "", x)) >= 4 and (re.search(r"\s|\d", x) or re.search("[가-힣]",x))
                          for x in (before, after)), "empty change excerpt")
                if change["kind"] == "정보성":
                    check(re.findall(r"\d+(?:\.\d+)*",before) == re.findall(r"\d+(?:\.\d+)*",after)
                          and not re.search(r"\b(?:affected|severity|fixed|impact|vulnerable|scope)\b|영향 범위 (?:확대|축소|추가|변경됨)|심각도 변경",
                                            before+" "+after), "technical change")
                parts = text.splitlines() if key in shared else re.split(r"\n\s*\n",text)
                check(any(identity_ok(row, part) and before in part.casefold() and after in part.casefold()
                          and (key not in shared or "informational change only" in part)
                          for part in parts), "unrelated shared revision" if key in shared else "unrelated change evidence")
        if required and key in opened and decision == "보류":
            attempted.append(priority(row))
        if decision not in {"보류", "미열람", "미검증"}:
            continue
        first = datetime.fromisoformat(row.get("first_seen", cutoff.isoformat()))
        check(first.tzinfo and first <= cutoff, "invalid first observation")
        if decision == "미검증":
            check(not event and key not in opened and (archive or key not in unavailable) and
                  (reason == "구형 근거 부족" if archive else reason == "시간 부족"), "unverified reason")
            if required:
                delayed.append(priority(row))
        elif required and key not in opened:
            entry = deferred.get(key, {})
            check(entry.get("reason") == reason and len(reason.strip()) >= 10
                  and entry.get("due") == due.isoformat(), "important title-only requires explicit next-slot deferral")
            attempt = unavailable.get(key)
            check(attempt and re.fullmatch("[a-f0-9]{64}", attempt[3]) and attempt[0] == row["url"] and attempt[2] in {"403", "404", "429", "4xx", "5xx", "timeout", "dns", "reset", "empty", "blocked"}
                  and cutoff <= datetime.fromisoformat(attempt[1]) <= datetime.now(UTC), "missing access evidence")
        item = {k: row[k] for k in ("source", "title", "url", "at")}
        for field in ("urgent", "revised"):
            if field in row:
                item[field] = row[field]
        item.update(first_seen=first.isoformat(), due=due.isoformat(), held_reason=reason or "미판정, 다음 회차 확인")
        if decision == "미검증":
            item["unverified"] = reason
        elif required and key not in opened:
            item["attempt"] = attempt
            attempted.append(priority(row))
        (expired if cutoff - first >= timedelta(days=7) else pending).append(item)
    if delayed and not archive:
        check(attempted or any(decisions[k][0] == "채택" for k in opened if k in decisions),
              "review highest priority before deferral")
        if not attempted or min(attempted) > min(delayed):
            print("audit: review highest priority first")
    return pending, expired


def relations(index, decisions, actual):
    prior, same = [], []
    for k, row in index.items():
        choice, reason, event = decisions[k]
        if choice != "중복" or not public(row.get("url")) or not important(row):
            continue
        key = event.lower()
        anchor = anchor_for(row)
        check(key and len(reason.strip()) >= 12, "explain duplicate")
        if key in actual:
            representative = next((i for i, (action, _, target) in decisions.items()
                                   if action == "채택" and target.lower() == key), None)
            check(representative and representative != k, "missing representative")
            if anchor != row["url"] and not contains_id(key, anchor):
                check(contains_id(reason, key) and ("통합" in reason or "동일" in reason),
                      "explain identifier link")
            same.append([k, representative, key, reason])
        else:
            prior.append([key, None if anchor == row["url"] else anchor])
    return prior, same


def queue_bundle(index, decisions, pending, expired, actual=()):
    isolated, closed = [], []
    prior, same = relations(index, decisions, actual)
    for k, row in index.items():
        choice, reason, event = decisions[k]
        if not public(row.get("url")):
            isolated.append(dict(id=row.get("legacy_id", k), source=row["source"], reason=reason,
                                 original=row.get("urgent"), title=row["title"]))
        elif choice not in {"보류", "미열람", "미검증"}:
            closed.append(digest(row["url"]))
    closed.extend(digest(x["url"]) for x in expired)
    return dict(pending=pending, expired=expired, isolated=isolated, closed=closed, prior=prior, same=same)


def footer(q):
    done, total = q["decisions"]
    line = f"- 후보 판단 {done}/{total}, 원문 확인 {q['original']}, 제목 판단 {q['title_only']}, 미열람 {q['unread']}"
    for reason, count in q.get("unverified", {}).items():
        if count:
            line += f", {reason} 미검증 {count}건"
    if "time_short" in q:
        counts = q["time_short"]
        line += f" (악용 또는 피해 신호 {counts['harm']}건, High 이상 재검토 {counts['high']}건)"
    return line


def compile_review(root, card, *, archive=False):
    return _compile(root, card, read(root / "index.json"), read(root / "decisions.json"), archive)


def _compile(root, card, index, decisions, archive=False):
    sample, mark = read(root / "sample.json"), read(root / "editing.json")
    data = card["collection"]
    check("audit" in data, "missing audit data")
    check(not archive or data.get("audit_rule") == RULE, "invalid archive rule")
    check(mark["sample"] == digest(sample) and sample["at"] <= mark["at"]
          and sample["audit"] == data["audit"] == digest(([RULE] if data.get("audit_rule") == RULE else []) + [data["cutoff"], index]), "frozen input")
    actual = {x["event"].lower() for x in card["events"] if x.get("mode") != "digest"}
    opened_log = root / "source.jsonl"
    source_rows = [json.loads(line) for line in opened_log.read_text(encoding="utf8").splitlines()] if opened_log.exists() else []
    opened = {row[0] for row in source_rows}
    if data.get("audit_rule") == RULE:
        legacy_count = len(opened)
        progress = root / "source-progress.jsonl"
        offsets = {}
        if progress.exists():
            for line in progress.read_text(encoding="utf8").splitlines():
                (keys, url, h), offset = json.loads(line)
                if keys:
                    offsets.setdefault((keys, url, h), set()).add(offset)
        complete = {}
        for (keys, url, h), seen_offsets in offsets.items():
            for key in keys.split(","):
                complete.setdefault((key, h), []).append((url, seen_offsets))
        source_rows = list({r[0]: r for r in source_rows}.values())
        lengths, contents = {}, {}
        if archive:
            # Only re-displayed, original fingerprints count in the offline rehearsal.
            original_decisions = decisions
            marked = opened
            opened = {k for k, h, _ in source_rows if (k,h) in complete}
            decisions = dict(original_decisions)
            for k, row in index.items():
                action, why, target = decisions[k]
                if not public(row.get("url")):
                    decisions[k] = ["보류",why,""]
                elif k not in opened and (important(row) or action == "채택" or k in marked):
                    decisions[k] = ["미검증","구형 근거 부족",""]
                elif important(row) and action in {"중복","비대상"}:
                    decisions[k] = ["보류",why,""]
        for key, fingerprint, _ in source_rows:
            if archive and key not in opened:
                continue
            check(key in index, "unknown source row")
            check(re.fullmatch("[0-9a-f]{64}", fingerprint), "source fingerprint")
            path = root / "source-evidence" / (fingerprint + ".txt")
            if fingerprint not in lengths:
                check(path.is_file(), "preserve source evidence")
                body = path.read_bytes().decode("utf8")
                check(digest(body) == fingerprint and not blocked(body), "preserve source evidence")
                lengths[fingerprint] = set(range(0, len(evidence(body)), 4000))
                contents[fingerprint] = body
            check(identity_ok(index[key], contents[fingerprint]), "missing source identity")
            check(any(lengths[fingerprint] <= seen for _, seen in complete.get((key, fingerprint), [])),
                  "missing displayed source segments")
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
    current_rule = data.get("audit_rule", "coverage-2")
    check(current_rule in {"coverage-2", RULE}, "unknown audit rule")
    metrics = dict(rule=current_rule, response=[len(good), len(sources)],
                   coverage=[sum(not data["coverage"][s][0] for s in good), len(sources)],
                   decisions=[len(index)-unread, len(index)], unread=unread,
                   original=original, title_only=title_only,
                   inventory=[len(actual), sum(len(g["eligible"]) for g in card["edition_plan"].values())],
                   seal=digest([mark, decisions, logs, card["edition_plan"]]))
    bundle = None
    if current_rule == RULE:
        pending, expired = reconcile(root, index, decisions, opened, datetime.fromisoformat(data["cutoff"]),
                                     archive=archive, sources={k: h for k, h, _ in source_rows}, texts=contents)
        bundle = queue_bundle(index, decisions, pending, expired, actual)
        if archive:
            metrics["archive_only"] = True
            metrics["legacy_markers"] = legacy_count
            bundle["prior"], bundle["same"] = relations(index, original_decisions, actual)
        metrics["unverified"] = {label:sum(v[:2] == ["미검증",label] for v in decisions.values())
                                 for label in ("시간 부족", "구형 근거 부족")}
        metrics["unread"] -= sum(metrics["unverified"].values())
        if metrics["unverified"]["시간 부족"]:
            delayed = [index[k] for k, v in decisions.items() if v[:2] == ["미검증", "시간 부족"]]
            metrics["time_short"] = dict(
                harm=sum(signal(row["title"]) for row in delayed),
                high=sum(row.get("urgent", [None])[0] in {"High", "Critical"} for row in delayed))
        metrics.update(queue=summary(bundle),
                       seal=digest([metrics["seal"], pending, expired, source_rows,
                                    [read(root / name) if (root / name).exists() else {} for name in ("changes.json", "shared-changes.json")]]))
    data["quality"] = metrics
    if unread and unread * 2 >= len(index):
        print("audit: at least half of candidates unread")
    if bundle is not None:
        print("audit queue", {k: len(bundle[k]) for k in ("pending", "isolated", "expired")})
    if repeated >= 5:
        print("audit: repeated decision reason")
    print(footer(metrics))
    return bundle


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


def check_advisory(root, item, *, preserve=False):
    url = item["identity"]["source"].split("](")[-1].rstrip(")")
    path = root / "advisory.jsonl"
    check(path.is_file() and item.get("mitigation", {}).get("opened") is True, "record advisory before publication")
    target = digest(url)
    found = False
    with path.open(encoding="utf8") as stream:
        for line in stream:
            link, content, stamp = json.loads(line)
            if link == target and re.fullmatch("[0-9a-f]{64}", content) and datetime.fromisoformat(stamp).tzinfo:
                if not preserve:
                    return
                body = root / "source-evidence" / (content + ".txt")
                check(body.is_file() and digest(body.read_bytes().decode("utf8")) == content,
                      "preserve advisory evidence")
                found = True
    check(found, "missing advisory source record")


def reader_checks(root, run, card, report):
    from src.editorial import LINK
    body = report.replace("\r\n", "\n").split("**📡 수집 현황**")[0]
    sections = re.split(r"(?m)^#### \d+\. ", body)
    intro = sections.pop(0)
    if len(sections) >= 10:
        contents = body if run.get("collection", {}).get("audit_rule") == RULE else intro
        toc = contents.partition("**목차**")[2].split("\n## ")[0]
        expected = [f"- {i}. {section.splitlines()[0]}" for i, section in enumerate(sections, 1)]
        if run.get("collection", {}).get("audit_rule") == RULE:
            check(body.count("**목차**") == 1 and [line for line in toc.splitlines() if re.match(r"^- \d+\. ", line)] == expected
                  and (body.index("**목차**") < body.index("#### 1. ") or
                       body.index("**목차**") > body.rindex("#### ")), "incomplete contents")
        else:
            check(all(line in toc.splitlines() for line in expected), "incomplete contents")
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
            check_advisory(root, item, preserve=run.get("collection", {}).get("audit_rule") == RULE)


def verify(root, card, report):
    import copy
    from src.mobile import metadata
    check(not card["collection"].get("quality", {}).get("archive_only"), "archive cannot publish")
    rebuilt = copy.deepcopy(card)
    index, decisions = read(root / "index.json"), read(root / "decisions.json")
    bundle = _compile(root, rebuilt, index, decisions)
    check(card == rebuilt, "modified decisions or timestamps")
    run = read(root / "run.json")
    check(card["collection"]["audit"] == run["collection"]["audit"], "wrong slot")
    check(card["collection"].get("audit_rule") == run["collection"].get("audit_rule"), "audit rule changed")
    if "alert_recap" in run or run.get("collection", {}).get("manual"):
        reader_checks(root, run, card, report)
        check(card["collection"]["patch_reviews"] == run["collection"]["patch_reviews"], "patch inventory changed")
        tracked = {notice["url"] for notice in card["collection"]["patch_reviews"].values()}
        check(all(row["url"] in tracked for row in index.values()
                  if row["source"] == "kisa" and row.get("url") and row["window"] not in ("recheck", "daily_review")),
              "missing KISA decision")
    inventory = {row["url"]: row["event"].lower() for group in card["edition_plan"].values()
                 for row in group["eligible"]}
    for key, row in index.items():
        if row["url"] in inventory:
            choice, _, event = decisions[key]
            check(choice in ("채택", "중복") and event.lower() in {
                x["event"].lower() for g in card["edition_plan"].values()
                for x in g["eligible"] if x["url"] == row["url"]}, "source decision")
    q = card["collection"]["quality"]
    footer_lines = metadata(report).split("**📡 수집 현황**")[-1].splitlines()
    check(footer(q) in footer_lines, "missing processing footer")
    if "time_short" in q:
        check(sum(line.startswith("- 후보 판단 ") for line in footer_lines) == 1, "duplicate processing footer")
    sections = re.split(r"(?m)^#### \d+\. ", report)[1:]
    tables = {}
    for item, section in zip([x for x in card["events"] if x.get("mode") != "digest"], sections):
        if "identity" in item:
            mitigation(item, section.split("\n---")[0], tables)
    return bundle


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
    rules = {e["rule"] for e in entries}
    check(len(entries) == 5 and len(rules) == 1 and rules <= {"coverage-2", RULE}, "five with same rules")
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
    parser.add_argument("--failed", choices=["403", "404", "429", "4xx", "5xx", "timeout", "dns", "reset", "empty", "blocked"])
    parser.add_argument("--advisory", help="Public official advisory URL for the supplied text")
    parser.add_argument("--row", help="Candidate row to record as opened")
    parser.add_argument("--offset", type=int, help="Character position for continuing a source")
    parser.add_argument("root", type=Path)
    parser.add_argument("args", nargs="*")
    opt = parser.parse_args()
    root, args = opt.root, opt.args
    if opt.action != "source":
        check(not opt.failed and opt.row is None and opt.offset is None and opt.advisory is None, "source options")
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
                index = read(root / "index.json")
                keys = opt.row.split(",")
                check(all(k.isdigit() and k in index for k in keys) and len(keys) == len(set(keys)), "source row")
        body = input_text(opt.file, sys.stdin)
        failure = failure_kind(body)
        if opt.failed:
            check(opt.row and len(keys) == 1 and opt.failed == failure and not offset and not opt.advisory,
                  "failure record mismatch")
            check(failure != "timeout" or body.strip().lower() != "timeout", "missing failure detail")
            row = index[opt.row]
            with (root / "unavailable.jsonl").open("a", encoding="utf8") as log:
                print(json.dumps([opt.row, row["url"], datetime.now(UTC).isoformat(), failure, digest(body)]), file=log)
            raise AuditError("audit: source unavailable")
        if failure:
            if opt.action == "search":
                record_search(root, args[0], "실패", body or "empty")
            raise AuditError("audit: source unavailable")
        if opt.action == "source" and opt.row:
            check(all(identity_ok(index[k], body) for k in keys), "missing source identity")
        if opt.action == "source":
            if opt.row and len(keys) > 1:
                check(opt.advisory and re.fullmatch(r"https://api\.msrc\.microsoft\.com/cvrf/v3\.0/cvrf/\d{4}-[A-Za-z]{3}", opt.advisory)
                      and all(index[k]["source"] == "msrc" for k in keys),
                      "shared revision evidence")
            folder = root / "source-evidence"
            folder.mkdir(exist_ok=True)
            fingerprint = digest(body)
            saved = folder / (fingerprint + ".txt")
            if saved.exists():
                check(saved.read_bytes().decode("utf8") == body, "source evidence changed")
            else:
                saved.write_bytes(body.encode("utf8"))
        if opt.action == "search":
            record_search(root, args[0], args[1], body)
        if opt.advisory:
            check(public(opt.advisory), "public advisory required")
        content = evidence(body) if opt.action == "source" else body
        offset = offset if opt.action == "source" else 0
        print(content[offset:offset+4000], flush=True)
        complete = True
        if opt.action == "source" and (opt.row is not None or opt.advisory):
            progress = root / "source-progress.jsonl"
            identity = [opt.row, opt.advisory, fingerprint]
            with progress.open("a", encoding="utf8") as stream:
                stream.write(json.dumps([identity, offset]) + "\n")
            if offset or len(content) > 4000:
                seen = {row[1] for line in progress.read_text(encoding="utf8").splitlines()
                        if (row := json.loads(line))[0] == identity}
                complete = set(range(0, len(content), 4000)) <= seen
        if opt.advisory and complete:
            with (root / "advisory.jsonl").open("a", encoding="utf8") as stream:
                stream.write(json.dumps([digest(opt.advisory), fingerprint, datetime.now(UTC).isoformat()]) + "\n")
        if opt.row is not None and complete:
            timing(root, "source")
            with (root / "source.jsonl").open("a", encoding="utf8") as stream:
                for key in keys:
                    stream.write(json.dumps([key, fingerprint, datetime.now(UTC).isoformat()]) + "\n")
        if len(content) > offset+4000:
            row = " --row " + opt.row if opt.row is not None else ""
            file = " --file " + json.dumps(str(opt.file), ensure_ascii=False) if opt.file else ""
            advisory = " --advisory " + json.dumps(opt.advisory) if opt.advisory else ""
            print(f"잘림, python -B -X utf8 -m src.audit source {json.dumps(str(root), ensure_ascii=False)}{row}{advisory} --offset {offset+4000}{file}")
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
