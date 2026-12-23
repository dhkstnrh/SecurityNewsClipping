import argparse
import hashlib
import html
import json
import os
import re
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from time import monotonic
from urllib.parse import parse_qs, urlencode, urlsplit
from urllib.error import HTTPError, URLError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import uuid4
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parent
STATE = Path(os.environ.get("SECURITY_NEWS_STATE", ROOT / ".urgent-news" / "queue.sqlite3")).resolve()
KEV = "https://www.cisa.gov/known-exploited-vulnerabilities-catalog"
UTC = timezone.utc
KST = timezone(timedelta(hours=9))
BOARDS = {
    "kisa": ("https://www.boho.or.kr", "/kr/bbs/list.do", "/kr/bbs/view.do",
             "bbsId=B0000133&menuNo=205020"),
    "pipc": ("https://pipc.go.kr", "/np/cop/bbs/selectBoardList.do",
             "/np/cop/bbs/selectBoardArticle.do", "bbsId=BS074&mCode=C020010000"),
}
FEEDS = {
    "boannews": ("news", "https://www.boannews.com/rss/S1N2.xml"),
    "dailysecu": ("news", "https://www.dailysecu.com/rss/allArticle.xml"),
    "cisco": ("vendor", "https://sec.cloudapps.cisco.com/security/center/psirtrss20/CiscoSecurityAdvisory.xml"),
    "fortinet": ("vendor", "https://filestore.fortinet.com/fortiguard/rss/ir.xml"),
    "cisa-kev": ("kev", "https://www.cisa.gov/sites/default/files/feeds/known_exploited_vulnerabilities.json"),
    "msrc": ("vendor", "https://api.msrc.microsoft.com/update-guide/rss"),
    "cert-eu": ("vendor", "https://cert.europa.eu/publications/security-advisories-rss"),
    "github": ("github", "https://api.github.com/advisories?type=reviewed&severity=critical&sort=updated&direction=desc&per_page=50"),
    "bleepingcomputer": ("english-news", "https://www.bleepingcomputer.com/feed/"),
    **{source: ("official", origin + path + "?" + query)
       for source, (origin, path, _, query) in BOARDS.items()},
}
# Fixed editorial discovery endpoints. These never enter the urgent queue.
DAILY_FEEDS = {
    "php": ("security", "https://www.php.net/feed.atom"),
    "nodejs": ("security", "https://nodejs.org/en/feed/blog.xml"),
    "xint": ("security", "https://xint.io/blog/rss"),
    "theori": ("security", "https://theori.io/blog/rss"),
    "project-zero": ("security", "https://projectzero.google/feed.xml"),
    "talos": ("security", "https://blog.talosintelligence.com/rss/"),
    "unit42": ("security", "https://unit42.paloaltonetworks.com/feed/"),
    "wiz": ("security", "https://www.wiz.io/feed/rss.xml"),
    "oracle": ("security", "https://www.oracle.com/ocom/groups/public/@otn/documents/webcontent/rss-otn-sec.xml"),
    "apple-security": ("security", "https://security.apple.com/blog/feed.rss"),
    "kisa-reports": ("security", "https://www.boho.or.kr/kr/rss.do?bbsId=B0000127"),
    "asec": ("security", "https://asec.ahnlab.com/ko/feed/"),
    "et-security": ("security", "https://rss.etnews.com/04045.xml"),
    "jpcert": ("security", "https://www.jpcert.or.jp/rss/jpcert.rdf"),
    "google-security": ("security", "https://blog.google/security/rss/"),
    "securityweek": ("security", "https://www.securityweek.com/feed/"),
    "hacker-news": ("security", "https://feeds.feedburner.com/TheHackersNews"),
    "ms-security": ("security", "https://www.microsoft.com/en-us/security/blog/feed/"),
    "et-it": ("it", "https://rss.etnews.com/03.xml"),
    "et-ai": ("it", "https://rss.etnews.com/04046.xml"),
    "kakao-tech": ("it", "https://tech.kakao.com/feed"),
    "naver-d2": ("it", "https://d2.naver.com/d2.atom"),
    "woowa": ("it", "https://techblog.woowahan.com/feed/"),
    "ars": ("it", "https://feeds.arstechnica.com/arstechnica/index"),
    "github-blog": ("it", "https://blog.github.com/feed/"),
    "github-changelog": ("it", "https://blog.github.com/changelog/feed/"),
    "openai": ("it", "https://openai.com/news/rss.xml"),
    "google-ai": ("it", "https://blog.google/innovation-and-ai/technology/ai/rss/"),
    "dotnet": ("it", "https://devblogs.microsoft.com/dotnet/feed/"),
    "aws": ("it", "https://aws.amazon.com/about-aws/whats-new/recent/feed/"),
    "gcp": ("it", "https://docs.cloud.google.com/feeds/gcp-release-notes.xml"),
}
ARTICLE_HOSTS = {
    **{key: {urlsplit(url).hostname} for key, (_, url) in DAILY_FEEDS.items()},
    **{key: {"www.etnews.com"} for key in ("et-security", "et-it", "et-ai")},
    "google-security": {"blog.google", "security.googleblog.com"},
    "hacker-news": {"thehackernews.com"},
    "ms-security": {"www.microsoft.com", "techcommunity.microsoft.com"},
    "ars": {"arstechnica.com"},
    "msrc": {"msrc.microsoft.com"},
    "cert-eu": {"cert.europa.eu"},
    "github": {"github.com"},
    "bleepingcomputer": {"www.bleepingcomputer.com"},
    "boannews": {"boannews.com", "www.boannews.com"},
    "dailysecu": {"dailysecu.com", "www.dailysecu.com"},
    "cisco": {"sec.cloudapps.cisco.com", "www.cisco.com", "tools.cisco.com"},
    "fortinet": {"fortiguard.fortinet.com", "www.fortiguard.com"},
    "cisa-kev": {"www.cisa.gov"},
    "kisa": {"www.boho.or.kr"},
    "pipc": {"pipc.go.kr"},
}
CVE = re.compile(r"\bCVE-\d{4}-\d{4,}\b", re.I)
INCIDENT = re.compile(
    r"랜섬웨어|디도스|DDoS|해킹|침해|침투|뚫려|사이버\s*공격|개인\s*정보.{0,12}(유출|탈취|노출)|"
    r"(유출|탈취).{0,12}(정보|계정)|서비스\s*(장애|중단)|공급망\s*공격", re.I
)
SEVERE = re.compile(
    r"대규모|전국|최대\s*규모|확산|긴급|중대|마비|핵심\s*(시설|서비스)|병원|"
    r"공공기관|금융|통신사|국무부|국방부|사이버사령부|고객\s*정보|\d[\d,.]*\s*(만|억)\s*[명건]|"
    r"제로데이|zero[- ]day|실제\s*악용|악용\s*(확인|정황)|치명적|\bcritical\b|"
    r"actively exploited|active exploitation|exploited in the wild|exploitation in the wild", re.I
)
PRIVACY_IMPACT = re.compile(r"개인\s*정보|고객\s*정보|회원\s*정보")
IMPACT_COUNT = re.compile(r"(?<![\d,])(\d[\d,]{0,14})(?:\s*만\s*([\d,]{0,5}))?\s*(?:명|건|계정|개)")
LOOKBACK = timedelta(hours=36)
CLAIM_TIMEOUT = timedelta(minutes=30)
RETRY_HOURS = (4, 8, 16, 24)
MAX_BYTES = 4 * 1024 * 1024
DETAIL_BYTES = 512 * 1024
MAX_ROWS = 6000
MSRC_ROWS = 12000
MSRC_BYTES = 8 * 1024 * 1024
MAX_ITEMS = 150
MAX_DETAILS = 12
RETENTION_DAYS = 90
SCAN_SECONDS = 30
CLAIM_LIMIT = 25
BOARD_DATE = re.compile(r"\d{4}-\d{2}-\d{2}")
KISA_ADVISORY = re.compile(r"(?:보안\s*)?업데이트\s*권고|취약점|보안\s*패치")
KISA_INCIDENT = re.compile(
    r"침해사고\s*(?:발생|확인)|공급망\s*(?:공격|침해)|계정\s*탈취.*피싱|"
    r"랜섬웨어.*(?:확산|공격)|(?:유포|확산).*악성"
)
CRITICAL_ADVISORY = re.compile(
    r"제로\s*데이|zero[- ]day|치명적|\bcritical\b|"
    r"(?:실제|실전)\s*악용|악용\s*(?:사례|확인|정황)|"
    r"actively exploited|exploited in the wild|"
    r"인증\s*(?:없(?:이|는)|전).{0,40}원격\s*코드\s*실행|"
    r"CVSS[^0-9]{0,8}(?:v?\d(?:\.\d)?[^0-9]{0,16})?(?:9\.\d|10\.0)\b", re.I
)
PIPC_BREACH = re.compile(
    r"(?:개인\s*정보|고객\s*정보|회원\s*정보).{0,16}(?:유출|탈취|노출)|해킹|침해사고"
)
PIPC_RESPONSE = re.compile(r"조사|제재|과징금|과태료|확인|긴급|신고|수사|결과")
PIPC_ADMIN = re.compile(r"예방|모의\s*훈련|공모|안내서|가이드라인|교육|캠페인|설명회")


def clean(value):
    value = html.unescape(value or "")
    value = re.sub(r"<[^>]*>", " ", value)
    return " ".join(value.split())


def timestamp(value, fallback=None):
    if not value:
        return None
    try:
        try:
            value = value.strip()
            # Python 3.10 accepts only three or six fractional digits.
            value = re.sub(
                r"^(\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}\.)(\d{1,6})(?=Z?$|[+-]\d{2}:?\d{2}$)",
                lambda match: match[1] + match[2].ljust(6, "0"),
                value,
            )
            date = datetime.fromisoformat(value.removesuffix("Z") + "+00:00" if value.endswith("Z") else value)
        except ValueError:
            date = parsedate_to_datetime(value.strip())
        if date.tzinfo is None:
            if fallback is None:
                return None
            date = date.replace(tzinfo=fallback)
        return date.astimezone(UTC)
    except (TypeError, ValueError, OverflowError):
        return None


def make_item(source, source_id, kind, url, title, details, published, updated, now, material=None, *, daily=False):
    parsed = urlsplit(url)
    if (parsed.scheme not in {"https", "http"} or parsed.hostname not in ARTICLE_HOSTS[source]
            or parsed.username is not None or parsed.port not in {None, 443, 80}):
        return None
    allowed_query = {
        "kisa-reports": ("bbsId", "menuNo", "nttId"),
        "kisa": ("bbsId", "menuNo", "nttId"),
        "pipc": ("bbsId", "mCode", "nttId"),
        "cisa-kev": ("search",),
        "boannews": ("idx", "idxno"), "dailysecu": ("idxno",),
        "cisco": ("advisoryId",), "fortinet": ("id",),
    }.get(source, ())
    query = parse_qs(parsed.query)
    if source == "boannews" and parsed.path.lower().endswith("/articleview.html"):
        query = parse_qs(parsed.query, keep_blank_values=True)
        numbers = query.get("idx", []) + query.get("idxno", [])
        if len(numbers) != 1 or not re.fullmatch("[0-9]{1,20}", numbers[0]):
            return None
        source_id = url
    kept = [(key, values[0]) for key in allowed_query if len(values := query.get(key, [])) == 1
            and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", values[0])]
    if source == "kisa-reports" and (dict(kept).get("bbsId") != "B0000127" or not dict(kept).get("nttId")):
        return None
    fragment = parsed.fragment if source == "gcp" and re.fullmatch(r"[A-Za-z]+_\d{1,2}_\d{4}", parsed.fragment) else ""
    if source == "php" and re.fullmatch(r"/archive/\d{4}\.php", parsed.path):
        if not re.fullmatch(r"(?:id)?\d{4}-\d\d-\d\d-\d+", parsed.fragment):
            return None
        fragment = parsed.fragment
    if source == "jpcert" and parsed.path.startswith("/wr/") and re.fullmatch(r"\d{1,4}", parsed.fragment):
        fragment = parsed.fragment
    url = parsed._replace(scheme="https", netloc=parsed.hostname, query=urlencode(kept), fragment=fragment).geturl()
    if len(url) > 1024:
        return None
    title, details = clean(title), clean(details)
    if not title:
        return None
    cves = sorted(set(CVE.findall(f"{source_id} {title} {details}".upper())))
    text = title + " " + details
    large_privacy_incident = (PRIVACY_IMPACT.search(title) or "계정" in title) and re.search(
        r"유출|탈취|노출", title) and any(
        match[2] is not None or int(match[1].replace(",", "")) >= 10_000
        for match in IMPACT_COUNT.finditer(title)
    )
    if not daily and kind == "news" and not (
        (SEVERE.search(text) or large_privacy_incident)
        and (large_privacy_incident or INCIDENT.search(title) or CVE.search(title) or SEVERE.search(title))
    ):
        return None
    if not daily and kind == "english-news" and not re.search(
        r"exploited in attacks|(?:steal|stole)\b.{0,32}(?:data|records|accounts)|"
        r"ransomware|data breach|stolen data|actively exploited|zero.day|confirmed exploitation|critical.{0,30}CVE",
        text, re.I
    ):
        return None
    if not daily and kind == "vendor" and not (SEVERE.search(title + " " + details) or
                                 re.search(r"CVSSv?\d*(?:\.\d)?\s+Score:\s*(?:9\.\d|10\.0)\b", details, re.I)):
        return None
    stamps = [stamp for stamp in (published, updated) if stamp is not None]
    if not stamps or (not daily and max(stamps) > now + timedelta(minutes=10)):
        return None
    source_id = source_id.strip()
    if "://" in source_id or not source_id:
        source_id = url
    elif not re.fullmatch(r"[A-Za-z0-9._:-]{1,160}", source_id):
        source_id = hashlib.sha256(source_id.encode()).hexdigest()
    identity = f"{source}\n{source_id}"
    fingerprint = json.dumps([identity, title.casefold(), details.casefold()], ensure_ascii=False)
    if material is not None:
        fingerprint = json.dumps([identity, material], sort_keys=True, ensure_ascii=False)
    return {
        "id": hashlib.sha256(fingerprint.encode()).hexdigest(),
        "identity": identity,
        "source": source,
        "source_id": source_id,
        "category": kind,
        "url": url,
        "title": title if daily else title[:350],
        "cves": cves[:20],
        "published": published.isoformat() if published else None,
        "updated": updated.isoformat() if updated else None,
        "observed": now.isoformat(),
    }


def record_entry(stats, title, published, updated, source_id=None, url=None):
    if stats is None:
        return
    stats["parsed"] += 1
    latest = max(filter(None, (published, updated)), default=None)
    if latest:
        dated = {"title": clean(title)[:350], "utc": latest.isoformat()}
        if source_id:
            dated.update(source_id=source_id, url=url, date=latest.astimezone(KST).date().isoformat())
        if stats.get("source") == "msrc":
            previous = stats.get("last_seen")
            if previous:
                key = "asc" if dated["utc"] > previous else "desc" if dated["utc"] < previous else "ties"
                stats[key] = stats.get(key, 0) + 1
            stats["last_seen"] = dated["utc"]
        if stats["latest"] is None or dated["utc"] > stats["latest"]["utc"]:
            stats["latest"] = dated


class BoardList(HTMLParser):
    def __init__(self, source):
        super().__init__()
        self.origin, _, self.path, self.query = BOARDS[source]
        self.board_id = parse_qs(self.query)["bbsId"]
        self.rows = {}
        self.cells = None
        self.cell = None
        self.link_id = None
        self.title = None
        self.in_title = False
        self.badge = False

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.cells, self.cell, self.link_id, self.title = [], None, None, None
            self.in_title = self.badge = False
        if self.cells is None:
            return
        attrs = dict(attrs)
        if tag == "td":
            self.cell = []
        elif tag == "a" and self.cell is not None:
            url = urlsplit(attrs.get("href") or "")
            query = parse_qs(url.query)
            ids = query.get("nttId", [])
            if (not url.scheme and not url.netloc and url.path == self.path
                    and query.get("bbsId") == self.board_id and len(ids) == 1
                    and re.fullmatch(r"[0-9]+", ids[0])):
                self.link_id, self.title, self.in_title = ids[0], [], True
        elif tag == "span" and self.in_title and "new" in (attrs.get("class") or "").split():
            self.badge = True

    def handle_data(self, data):
        if self.cell is not None:
            self.cell.append(data)
        if self.in_title and not self.badge:
            self.title.append(data)

    def handle_endtag(self, tag):
        if tag == "span":
            self.badge = False
        elif tag == "a":
            self.in_title = False
        elif tag == "td" and self.cell is not None:
            self.cells.append("".join(self.cell).strip())
            self.cell = None
        elif tag == "tr" and self.cells is not None:
            date = next((cell for cell in self.cells if BOARD_DATE.fullmatch(cell)), "")
            published = timestamp(date, KST)
            title = clean("".join(self.title or ()))
            if self.link_id and title and published:
                url = f"{self.origin}{self.path}?{self.query}&nttId={self.link_id}"
                self.rows.setdefault(self.link_id, (url, title, published))
            self.cells = self.cell = None


def board_date_is_recent(published, now):
    # The board gives a KST calendar date. Include days overlapping the lookback.
    return published + timedelta(days=1) > now - LOOKBACK


class KisaArticle(HTMLParser):
    def __init__(self):
        super().__init__()
        self.depth = 0
        self.complete = False
        self.parts = []

    def handle_starttag(self, tag, attrs):
        if tag == "div" and not self.complete:
            if self.depth or "content_html" in (dict(attrs).get("class") or "").split():
                self.depth += 1

    def handle_endtag(self, tag):
        if tag == "div" and self.depth:
            self.depth -= 1
            self.complete = self.depth == 0

    def handle_data(self, data):
        if self.depth:
            self.parts.append(data)


def kisa_advisory_text(url, deadline=None, *, errors=None):
    failures = []
    for _ in range(2):
        try:
            _, body = download(url, deadline, max_bytes=DETAIL_BYTES) if deadline else download(url)
            article = KisaArticle()
            article.feed(body.decode("utf-8"))
            article.close()
            content = clean(" ".join(article.parts))
            if not article.complete or not content:
                raise ValueError("KISA advisory body missing")
            return content
        except HTTPError as exc:
            failures.append(f"HTTP {exc.code}")
            if exc.code in (401, 403, 404, 429):
                break
        except ValueError as exc:
            failures.append("bytes" if str(exc) == "feed exceeds limit" else "invalid_body")
            break
        except OSError as exc:
            failures.append(type(exc).__name__)
    if errors is not None:
        errors[url] = failures[-1]
    print(f"kisa advisory: {'/'.join(failures)}", file=sys.stderr)
    return None


def bounded_map(keys, work, deadline, workers):
    jobs, results = Queue(), Queue()
    for key in keys:
        jobs.put(key)

    def run():
        while monotonic() < deadline:
            try:
                key = jobs.get_nowait()
            except Empty:
                return
            results.put((key, work(key)))

    for _ in range(min(workers, len(keys))):
        Thread(target=run, daemon=True).start()
    completed = {}
    while len(completed) < len(keys):
        try:
            key, value = results.get(timeout=max(0, deadline - monotonic()))
        except Empty:
            break
        completed[key] = value
    return completed


def parse_board(source, body, now, stats, deadline=None, *, daily=False):
    board = BoardList(source)
    board.feed(body.decode("utf-8"))
    board.close()
    rows = list(limited_rows(board.rows.items(), stats, deadline))
    for source_id, (url, title, published) in rows:
        record_entry(stats, title, published, None, source_id, url)

    if daily:
        for source_id, (url, title, published) in rows:
            yield make_item(source, source_id, "official", url, title, "", published, None, now, daily=True)
        return

    advisories, errors = {}, {}
    if source == "kisa":
        urls = [url for url, title, published in board.rows.values()
                if KISA_ADVISORY.search(title) and now - timedelta(days=7) < published <= now]
        if urls:
            completed = bounded_map(urls[:MAX_DETAILS], lambda url: kisa_advisory_text(url, deadline, errors=errors), deadline or (monotonic() + 25), 8)
            advisories = {url: completed.get(url) for url in urls}
    if stats is not None and advisories:
        stats["detail_failures"] = {key: errors.get(url, "deadline_or_limit")
                                    for key, (url, _, _) in rows
                                    if url in advisories and not advisories[url]}
    for source_id, (url, title, published) in rows:
        details = advisories.get(url) or ""
        if source == "kisa":
            selected = KISA_INCIDENT.search(title) or (
                KISA_ADVISORY.search(title) and CRITICAL_ADVISORY.search(f"{title} {details}")
            )
        else:
            selected = (PIPC_BREACH.search(title) and PIPC_RESPONSE.search(title)
                        and not PIPC_ADMIN.search(title))
        if selected or (url in advisories and not details):
            item = make_item(source, source_id, "official", url, title, details, published, None, now)
            if item and url in advisories:
                item["detail_missing"] = not details
                if not details:
                    item["detail_error"] = errors.get(url, "deadline_or_limit")
            yield item


def limited_rows(rows, stats, deadline, source=None):
    limit = MSRC_ROWS if source == "msrc" else MAX_ROWS
    for index, row in enumerate(rows):
        if index >= limit or (deadline is not None and monotonic() >= deadline):
            if stats is not None:
                stats["partial"] = stats.get("partial", 0) + 1
                stats["limit"] = "rows" if index >= limit else "deadline"
            break
        yield row


def parse_feed(source, kind, body, now, stats=None, deadline=None, *, daily=False):
    if kind == "official":
        yield from parse_board(source, body, now, stats, deadline, daily=daily)
        return
    if kind == "github":
        rows = json.loads(body)
        if not isinstance(rows, list):
            raise ValueError("invalid GitHub advisory list")
        for row in limited_rows(rows, stats, deadline, source):
            published, updated = timestamp(row["published_at"]), timestamp(row["updated_at"])
            record_entry(stats, row["summary"], published, updated)
            packages = sorted(json.dumps({key: vulnerability.get(key) for key in
                                          ("package", "vulnerable_version_range", "first_patched_version",
                                           "vulnerable_functions")}, sort_keys=True)
                              for vulnerability in row.get("vulnerabilities", []))
            material = [row.get("cve_id"), row.get("withdrawn_at"), row.get("severity"), packages,
                        row.get("cvss_severities") or row.get("cvss"),
                        sorted(item.get("cwe_id", "") for item in row.get("cwes", []))]
            yield make_item(source, row["ghsa_id"], kind, row["html_url"], row["summary"],
                            row.get("cve_id") or "", published, updated, now, material, daily=daily)
        return
    if kind == "kev":
        rows = json.loads(body)["vulnerabilities"]
        if not isinstance(rows, list):
            raise ValueError("invalid KEV catalog")
        for row in limited_rows(rows, stats, deadline, source):
            cve = row["cveID"]
            if not CVE.fullmatch(cve):
                continue
            date = datetime.fromisoformat(row["dateAdded"]).replace(tzinfo=UTC)
            record_entry(stats, row["vulnerabilityName"], date, None)
            details = " ".join(str(row.get(key, "")) for key in (
                "shortDescription", "requiredAction", "dueDate", "knownRansomwareCampaignUse", "notes"
            ))
            yield make_item(source, cve, kind, f"{KEV}?search={cve}",
                            row["vulnerabilityName"], details, date, None, now, daily=daily)
        return

    if re.search(rb"<!\s*(DOCTYPE|ENTITY)", body, re.I) or b"\x00" in body[:16]:
        raise ValueError("unsupported feed XML")
    root = ElementTree.fromstring(body)
    if root.tag.rsplit("}", 1)[-1].lower() not in {"rss", "rdf", "feed"}:
        raise ValueError("not a feed")
    rows = (row for row in root.iter() if row.tag.rsplit("}", 1)[-1] in {"item", "entry"})
    for row in limited_rows(rows, stats, deadline, source):
        fields = {}
        for node in row:
            key = node.tag.rsplit("}", 1)[-1]
            if key == "link" and node.get("rel", "alternate") != "alternate":
                continue
            fields.setdefault(key, "".join(node.itertext()).strip() or node.get("href", ""))
        url = fields.get("link", "")
        if source == "php":
            if not any(n.get("term") == "security" for n in row.findall("{*}category")) and not re.search(
                    r"security", fields.get("title", "") + fields.get("content", ""), re.I):
                continue
            url = fields.get("id", url)
            if re.fullmatch(r"http://(?:www\.)?php\.net/archive/\d{4}\.php#id\d{4}-\d\d-\d\d-\d+", url):
                url = "https://www.php.net/" + url.split(".net/", 1)[1]
        if source == "nodejs" and "/blog/vulnerability/" not in url and not re.search(
                r"security|vulnerabilit", fields.get("title", ""), re.I):
            continue
        fallback = KST if kind == "news" or source == "kisa-reports" else UTC if source == "cisco" else None
        pubdate = fields.get("pubDate") or fields.get("published") or fields.get("date")
        if source == "cert-eu" and pubdate:
            pubdate = re.sub(r" (CEST|CET)$", lambda m: " +0200" if m[1] == "CEST" else " +0100", pubdate)
        published = timestamp(pubdate, fallback)
        updated = timestamp(fields.get("updated") or fields.get("modified"), fallback)
        # The Oracle archive maps this one obsolete feed link to the canonical advisory.
        # Never request the legacy host or grant it general permission.
        if (source == "oracle" and fields.get("guid") == "CPUApr2016"
                and fields.get("title") == "Oracle Critical Patch Update Advisory - April 2016"
                and published == datetime(2016, 4, 19, 19, 30, 54, tzinfo=UTC)
                and url == "http://www-content.oracle.com/technetwork/security-advisory/cpuapr2016v3-2985753.html"):
            url = "https://www.oracle.com/security-alerts/cpuapr2016v3.html"
            if stats is not None:
                stats["archive_rewrites"] = stats.get("archive_rewrites", 0) + 1
        record_entry(stats, fields.get("title"), published, updated)
        try:
            article = make_item(source, fields.get("guid") or fields.get("id") or url, kind, url,
                            fields.get("title"), fields.get("description") or fields.get("summary"),
                            published, updated, now, daily=daily)
            if source == "boannews" and stats is not None:
                parsed = urlsplit(url)
                q = parse_qs(parsed.query, keep_blank_values=True)
                ids = q.get("idx", []) + q.get("idxno", [])
                if parsed.path.lower().endswith("/articleview.html") and (
                        len(ids) != 1 or not re.fullmatch("[0-9]{1,20}", ids[0])):
                    if not daily:
                        stats["partial"] = stats.get("partial", 0) + 1
                    stats["unresolved_url"] = stats.get("unresolved_url", 0) + 1
            yield article
        except ValueError:
            continue


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def download(url, deadline=None, timeout=8, *, max_bytes=None, direct=False, trace=None):
    if max_bytes is None:
        max_bytes = MAX_BYTES
    deadline = deadline or (monotonic() + timeout)
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError("feed deadline")
    target = urlsplit(url)
    if (target.scheme != "https" or not target.hostname or target.username is not None
            or target.port not in {None, 443}):
        raise ValueError("invalid HTTPS destination")
    request = Request(url, headers={"User-Agent": "SecurityNewsClipping/1.0"})
    handlers = [NoRedirect()]
    if direct:
        handlers.append(ProxyHandler({}))
    if trace is not None:
        trace["phase"] = "open"
    with build_opener(*handlers).open(request, timeout=min(timeout, remaining)) as response:
        if trace is not None:
            trace.update(phase="read", http=response.status)
            if target.hostname == "api.github.com":
                trace["link"] = response.headers.get("Link", "")
        body = bytearray()
        while monotonic() < deadline:
            chunk = response.read1(min(65536, max_bytes + 1 - len(body)))
            if not chunk:
                return response.status, bytes(body)
            body.extend(chunk)
            if trace is not None:
                trace["bytes"] = len(body)
            if len(body) > max_bytes:
                raise ValueError("feed exceeds limit")
        raise TimeoutError("feed deadline")


def cert_download(url, deadline, stats):
    """One repeat for a transient GET, within the original scan deadline."""
    stop = deadline if deadline is not None else monotonic() + SCAN_SECONDS
    attempts = stats["attempts"] = []
    for timeout in (14, 8):
        start = monotonic()
        trace = {"phase": "open"}
        attempts.append(trace)
        try:
            result = download(url, min(stop, start + timeout), timeout, trace=trace)
            trace.update(phase="complete", http=result[0], bytes=len(result[1]))
            return result
        except (TimeoutError, URLError, ConnectionResetError) as exc:
            cause = getattr(exc, "reason", exc)
            trace["error"] = type(cause).__name__
            transient = isinstance(cause, (TimeoutError, ConnectionResetError))
            if isinstance(exc, HTTPError):
                trace["http"] = exc.code
                transient = exc.code in (502, 503, 504) and "Retry-After" not in (exc.headers or {})
                exc.close()
            if len(attempts) != 1 or not transient or stop - monotonic() < 3:
                raise
        finally:
            trace["elapsed_ms"] = round((monotonic() - start) * 1000)


def fetch(source, now, details=False, telemetry=None, deadline=None, *, daily=False, since=None):
    kind, url = DAILY_FEEDS[source] if daily and source in DAILY_FEEDS else FEEDS[source]
    if daily and kind == "github":
        url = url.replace("&severity=critical", "")
    stats = {"source": source, "http": None, "parsed": 0, "latest": None}
    try:
        if daily and kind == "github" and since:
            cursor = {}
            stats["http"], body = download(url, deadline, trace=cursor)
        elif source == "msrc":
            stats["http"], body = download(url, deadline, max_bytes=MSRC_BYTES)
        elif source == "cert-eu":
            stats["http"], body = cert_download(url, deadline, stats)
        else:
            stats["http"], body = download(url, deadline, 8) if deadline else download(url)
        stats["bytes"] = len(body)
        parse_deadline = deadline - 1 if deadline and kind == "official" else deadline
        parsed = parse_feed(source, kind, body, now, stats, parse_deadline, daily=daily)
        items = [item for item in parsed if item]
        if kind == "github" and daily and since and items:
            page = 1
            seen = set()
            cursors = set()
            while True:
                stats["pages"] = page
                dates = [datetime.fromisoformat(row["updated"]) for row in items if row["updated"]]
                if len(dates) != len(items) or dates != sorted(dates, reverse=True):
                    stats.update(partial=1, limit="order")
                    break
                if dates[-1] < since:
                    break
                if page >= 5 or (deadline and monotonic() >= deadline - 1):
                    stats.update(partial=1, limit="pages_or_deadline")
                    break
                link = cursor.get("link", "")
                if not link and len(items) < page * 50:
                    break
                match = re.search(r'<([^<>]+)>;\s*rel="next"', link)
                if not match:
                    if not link or 'rel="next"' in link or 'rel="prev"' not in link:
                        stats.update(partial=1, limit="missing_cursor")
                    break
                # Never request the header URL. Only reuse a bounded opaque cursor.
                token = parse_qs(match[1].partition("?")[2]).get("after", [])
                if (not match[1].startswith(url + "&after=") or len(token) != 1
                        or not re.fullmatch(r"[\w+/=-]{1,1024}", token[0], re.ASCII)
                        or token[0] in cursors):
                    stats.update(partial=1, limit="invalid_or_repeated_cursor")
                    break
                cursors.add(token[0])
                seen.update(row["url"] for row in items)
                page += 1
                try:
                    next_cursor = {}
                    next_url = url + "&" + urlencode({"after": token[0]})
                    if deadline:
                        # A slow later page must not keep the first page out of bounded_map.
                        response = Queue(maxsize=1)
                        def receive():
                            try:
                                response.put((download(next_url, deadline - 1, trace=next_cursor), None))
                            except Exception as error:
                                response.put((None, error))
                        Thread(target=receive, daemon=True).start()
                        try:
                            result, error = response.get(timeout=max(0, deadline - monotonic() - 0.5))
                        except Empty:
                            stats.update(partial=1, limit="pages_or_deadline")
                            break
                        if error:
                            raise error
                        _, data = result
                    else:
                        _, data = download(next_url, deadline, trace=next_cursor)
                    cursor = next_cursor
                    stats["bytes"] += len(data)
                    more = [row for row in parse_feed(source, kind, data, now, stats, deadline, daily=True) if row]
                    if not more:
                        stats.update(partial=1, limit="empty_cursor_page")
                        break
                    if all(row["url"] in seen for row in more):
                        stats.update(partial=1, limit="repeated_page")
                        break
                    items.extend(more)
                except Exception as exc:
                    stats.update(partial=1, error="NextPage:" + type(exc).__name__ +
                                 (":" + str(exc.code) if isinstance(exc, HTTPError) else ""))
                    break
        items.sort(key=lambda item: max(item["published"] or "", item["updated"] or ""), reverse=True)
        if not daily and kind != "kev" and len(items) > MAX_ITEMS:
            stats["limit"] = "matches"
            stats["partial"] = stats.get("partial", 0) + len(items) - MAX_ITEMS
            del items[MAX_ITEMS:]
        if daily and len(items) < stats["parsed"]:
            if items and not stats.get("partial"):
                stats["row_warning"] = True
            stats["partial"] = stats.get("partial", 0) + stats["parsed"] - len(items)
            if not items:
                raise ValueError("feed has no usable entries")
        if not stats["parsed"] or stats["latest"] is None:
            raise ValueError("feed has no dated entries")
        if source == "google-security" and datetime.fromisoformat(stats["latest"]["utc"]) < now - timedelta(days=30):
            stats.update(partial=1, error="StaleGoogleFeed")
        stats["matched_before_lookback"] = len(items)
        print(f"{source}: HTTP {stats['http']}, {len(body)} bytes, {len(items)} matched", file=sys.stderr)
        return items
    except Exception as exc:
        if str(exc) == "feed exceeds limit":
            stats["limit"] = "bytes"
        stats["http"] = getattr(exc, "code", stats["http"])
        stats["error"] = ("RateLimit:403" if source == "github" and isinstance(exc, HTTPError)
                          and exc.code == 403 else type(exc).__name__)
        print(f"{source}: {type(exc).__name__}", file=sys.stderr)
        return None
    finally:
        if source == "msrc" and (stats.get("limit") or stats["parsed"] >= MSRC_ROWS * .8
                                  or stats.get("bytes", 0) >= MSRC_BYTES * .8):
            print("msrc: capacity warning " + str(stats.get("limit", "80%")), file=sys.stderr)
        if telemetry is not None:
            if source == "msrc":
                stats["near_limit"] = stats["parsed"] >= MSRC_ROWS * .8 or stats.get("bytes", 0) >= MSRC_BYTES * .8 or bool(stats.get("limit"))
            telemetry[source] = stats
        if details or (source == "cert-eu" and (stats.get("error") or len(stats["attempts"]) > 1)):
            print(json.dumps({key: value for key, value in stats.items() if key != "latest"}), file=sys.stderr)


def connect(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=5)
    db.execute("""CREATE TABLE IF NOT EXISTS candidates (
        id TEXT PRIMARY KEY, identity TEXT NOT NULL, observed TEXT NOT NULL,
        content TEXT NOT NULL, disposition TEXT
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS candidates_identity ON candidates (identity)")
    db.execute("CREATE INDEX IF NOT EXISTS candidates_pending ON candidates (observed, id) WHERE disposition IS NULL")
    db.execute("""CREATE TABLE IF NOT EXISTS review_attempts (
        candidate_id TEXT PRIMARY KEY, attempts INTEGER NOT NULL,
        available_at TEXT NOT NULL, claim_token TEXT NOT NULL
    )""")
    return db


REVIEWABLE = """
    FROM candidates AS c LEFT JOIN review_attempts AS r ON c.id = r.candidate_id
    WHERE c.disposition IS NULL AND (r.available_at IS NULL OR r.available_at <= ?)
"""


def collect(db, batches, now, telemetry=None):
    floor = (now - LOOKBACK).isoformat()
    received = duplicates = 0
    with db:
        db.execute("BEGIN IMMEDIATE")
        for batch in batches:
            for item in batch or ():
                latest = max(item["published"] or "", item["updated"] or "")
                recent = (board_date_is_recent(datetime.fromisoformat(latest), now)
                          if item["category"] == "official" else latest >= floor)
                if item["source"] == "kisa" and KISA_ADVISORY.search(item["title"]):
                    recent = datetime.fromisoformat(latest) > now - timedelta(days=7)
                legacy = False
                if item["source"] == "boannews" and item["url"].split("?")[0].lower().endswith("/articleview.html"):
                    base = item["url"].split("?")[0]
                    if base == item["url"]:
                        continue
                    legacy = any(old["title"] == item["title"] and old["published"] == item["published"]
                                 for raw, in db.execute("SELECT content FROM candidates WHERE identity=?",
                                                       ("boannews\n" + base,)) for old in [json.loads(raw)])
                if not recent:
                    if not db.execute(
                        "SELECT 1 FROM candidates WHERE identity = ?", (item["identity"],)
                    ).fetchone():
                        continue
                received += 1
                if item.get("detail_missing"):
                    prior = db.execute("SELECT content FROM candidates WHERE identity=? ORDER BY observed DESC LIMIT 1",
                                       (item["identity"],)).fetchone()
                    if prior and json.loads(prior[0]).get("title") == item["title"]:
                        duplicates += 1
                        continue
                inserted = db.execute(
                    "INSERT OR IGNORE INTO candidates (id, identity, observed, content, disposition) VALUES (?, ?, ?, ?, ?)",
                    (item["id"], item["identity"], item["observed"], json.dumps(item, ensure_ascii=False),
                     "daily_review" if legacy else None),
                ).rowcount
                duplicates += 1 - inserted
        if telemetry is not None:
            db.execute("CREATE TABLE IF NOT EXISTS quality_scans "
                       "(at TEXT PRIMARY KEY, received INTEGER, duplicates INTEGER, sources TEXT)")
            sources = {source: not (stats.get("partial") or stats.get("error"))
                       for source, stats in telemetry.items()}
            db.execute("INSERT OR IGNORE INTO quality_scans VALUES (?, ?, ?, ?)",
                       (now.isoformat(), received, duplicates, json.dumps(sources)))
        count = db.execute("SELECT count(*) " + REVIEWABLE, (now.isoformat(),)).fetchone()[0]
    return count


def claim_reviews(db, now):
    token = uuid4().hex
    available_at = (now + CLAIM_TIMEOUT).isoformat()
    with db:
        db.execute("BEGIN IMMEDIATE")
        rows = db.execute("SELECT c.id, c.content " + REVIEWABLE +
                          " ORDER BY coalesce(r.attempts, 0), c.observed, c.id LIMIT ?",
                          (now.isoformat(), CLAIM_LIMIT)).fetchall()
        db.executemany("""INSERT INTO review_attempts VALUES (?, 1, ?, ?)
            ON CONFLICT(candidate_id) DO UPDATE SET attempts = attempts + 1,
            available_at = excluded.available_at, claim_token = excluded.claim_token""",
            [(candidate_id, available_at, token) for candidate_id, _ in rows])
    return {"claim": token if rows else None, "candidates": [json.loads(content) for _, content in rows]}


def apply_review(db, candidate_ids, disposition, claim, now, reason=None, evidence=None):
    with db:
        db.execute("BEGIN IMMEDIATE")
        if evidence is not None:
            from src.review import check, persist, review as verify
            check(set(evidence) == set(candidate_ids))
            for key, entry in evidence.items():
                verify(entry, now, now - timedelta(minutes=45))
                check(entry["decision"] in {"processed": ("채택", "제외"), "rejected": ("제외",),
                                            "deferred": ("보류",)}[disposition])
                persist(db, key, {disposition: entry})
        for candidate_id in set(candidate_ids):
            exists = db.execute("SELECT 1 FROM candidates WHERE id = ?", (candidate_id,)).fetchone()
            if not exists:
                raise ValueError("unknown candidate ID")
            review = db.execute("SELECT attempts, claim_token, available_at FROM review_attempts WHERE candidate_id = ?",
                                (candidate_id,)).fetchone()
            if claim is not None and (not claim or not review or review[1] != claim or review[2] <= now.isoformat()):
                raise ValueError("claim superseded")
            if claim is None and review and review[1]:
                raise ValueError("claim token required")
            if disposition == "deferred":
                delay = RETRY_HOURS[min(review[0], len(RETRY_HOURS)) - 1]
                db.execute("UPDATE review_attempts SET available_at = ?, claim_token = '' WHERE candidate_id = ?",
                           ((now + timedelta(hours=delay)).isoformat(), candidate_id))
                if reason == "original_unverified":
                    db.execute("CREATE TABLE IF NOT EXISTS quality_verification "
                               "(candidate TEXT, claim TEXT, at TEXT, PRIMARY KEY(candidate, claim))")
                    db.execute("INSERT OR IGNORE INTO quality_verification VALUES (?, ?, ?)",
                               (candidate_id, claim, now.isoformat()))
                    count = db.execute("SELECT count(*) FROM quality_verification WHERE candidate=?",
                                       (candidate_id,)).fetchone()[0]
                    if count >= 5:
                        db.execute("UPDATE candidates SET disposition='daily_review' WHERE id=? AND disposition IS NULL",
                                   (candidate_id,))
            else:
                db.execute("UPDATE candidates SET disposition = ? WHERE id = ? AND disposition IS NULL",
                           (disposition, candidate_id))


def source_health(db, telemetry, now):
    db.execute("""CREATE TABLE IF NOT EXISTS source_health (
        source TEXT PRIMARY KEY, checked TEXT NOT NULL, success TEXT, latest TEXT,
        streak INTEGER NOT NULL, status TEXT NOT NULL)""")
    changes = []
    with db:
        db.execute("BEGIN IMMEDIATE")
        for source, stats in telemetry.items():
            old = db.execute("SELECT success, latest, streak, status FROM source_health WHERE source = ?",
                             (source,)).fetchone()
            success, latest, streak, previous = old or (None, None, 0, None)
            if stats.get("limit") == "bytes":
                streak += 1
                status = "long_outage" if streak >= 6 else "byte_limit"
            elif stats.get("limit") in {"rows", "matches"}:
                status, streak = "limited", 0
            elif stats.get("error"):
                streak += 1
                status = "long_outage" if streak >= 6 else "failed"
            else:
                latest = stats["latest"]["utc"]
                if stats.get("partial"):
                    streak += 1
                    status = "long_outage" if streak >= 6 else "partial"
                else:
                    streak = 0
                    success = now.isoformat()
                    status = "quiet" if datetime.fromisoformat(latest) < now - timedelta(days=7) else "ok"
            db.execute("INSERT OR REPLACE INTO source_health VALUES (?, ?, ?, ?, ?, ?)",
                       (source, now.isoformat(), success, latest, streak, status))
            if status != previous and (previous or status != "ok"):
                changes.append({"source": source, "from": previous, "to": status})
    return changes


def scan_feeds(now, details=False, *, daily=False, weekly=False, github_since=None):
    deadline = monotonic() + SCAN_SECONDS
    extra = {}
    if daily:
        from src import trends
        extra.update(trends.DAILY)
        if weekly:
            extra[trends.WEEKLY] = trends.TRENDING + "?since=weekly"

    def read_source(source):
        if source in extra:
            return trends.fetch(source, extra[source], now, deadline)
        observed = {}
        batch = fetch(source, now, details, observed, deadline, daily=daily,
                      **({"since": github_since} if daily and source == "github" else {}))
        return batch, observed.get(source, {"error": "MissingTelemetry"})

    def fetch_with_stats(source):
        started = monotonic()
        batch, stats = read_source(source)
        if daily:
            stats["checked_at"] = datetime.now(UTC).isoformat()
            stats["elapsed_ms"] = round((monotonic() - started) * 1000)
        return batch, stats

    sources = [*FEEDS, *(DAILY_FEEDS if daily else ()), *extra]
    completed = bounded_map(sources, fetch_with_stats, deadline, 12 if daily else len(FEEDS))
    return {source: completed.get(source, (None, {"error": "ScanDeadline"})) for source in sources}


def cleanup_preview(path, now):
    cutoff = (now - timedelta(days=RETENTION_DAYS)).isoformat()
    counts = {"processed_candidates": 0, "review_attempts": 0, "scan_diagnostics": 0}
    if path.is_file():
        from contextlib import closing
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "candidates" in tables:
                predicate = " FROM candidates WHERE disposition IN ('processed','rejected') AND observed < ?"
                counts["processed_candidates"] = db.execute("SELECT count(*)" + predicate, (cutoff,)).fetchone()[0]
                if "review_attempts" in tables:
                    counts["review_attempts"] = db.execute(
                        "SELECT count(*) FROM review_attempts WHERE candidate_id IN (SELECT id" + predicate + ")",
                        (cutoff,),
                    ).fetchone()[0]
            if "quality_scans" in tables:
                counts["scan_diagnostics"] = db.execute(
                    "SELECT count(*) FROM quality_scans WHERE at < ?", (cutoff,),
                ).fetchone()[0]
    return {"mode": "preview", "before": cutoff, **counts}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--state", type=Path, default=STATE)
    commands = parser.add_subparsers(dest="command", required=True)
    scan = commands.add_parser("scan")
    scan.add_argument("--probe", action="store_true", help="Fetch feeds without reading or writing the queue")
    scan.add_argument("--details", action="store_true", help="Log source counts and status codes")
    commands.add_parser("pending")
    commands.add_parser("health")
    commands.add_parser("cleanup-preview", help="Count retention candidates without modifying SQLite")
    commands.add_parser("claim")
    ack = commands.add_parser("ack")
    ack.add_argument("disposition", choices=["processed", "rejected"])
    ack.add_argument("ids", nargs="+")
    ack.add_argument("--claim")
    ack.add_argument("--evidence", type=Path)
    defer = commands.add_parser("defer")
    defer.add_argument("--evidence", type=Path)
    defer.add_argument("ids", nargs="+")
    defer.add_argument("--claim", required=True)
    defer.add_argument("--reason", choices=["original_unverified", "delivery_uncertain", "time_limit"])
    args = parser.parse_args()
    if args.command == "cleanup-preview":
        print(json.dumps(cleanup_preview(args.state, datetime.now(UTC))))
        return 0
    if args.command == "scan":
        now = datetime.now(UTC)
        results = scan_feeds(now, args.details).values()
        batches = [batch for batch, _ in results]
        telemetry = dict(zip(FEEDS, (stats for _, stats in results)))
        if args.probe:
            return 0 if all(batch is not None and not stats.get("partial") for batch, stats in results) else 2
    else:
        batches = []
    db = connect(args.state)
    try:
        if args.command == "scan":
            count = collect(db, batches, now, telemetry)
            changes = source_health(db, telemetry, now)
            pending = db.execute("SELECT count(*) FROM candidates WHERE disposition IS NULL").fetchone()[0]
            failed = [source for source, batch in zip(FEEDS, batches) if batch is None]
            partial = [source for source, stats in telemetry.items() if stats.get("partial")]
            print(json.dumps({"reviewable": count, "pending": pending, "failed_sources": failed,
                              "partial_sources": partial, "health_changes": changes,
                              "detail_failures": telemetry.get("kisa", {}).get("detail_failures", {}),
                              "causes": {k: v.get("error") or v.get("limit") or "partial_rows"
                                         for k, v in telemetry.items() if k in failed or k in partial}}),
                  file=sys.stderr)
            if count:
                return 0
            if len(failed) == len(FEEDS):
                return 2
            return 3 if failed or any(stats.get("partial") for stats in telemetry.values()) else 1
        if args.command == "health":
            db.row_factory = sqlite3.Row
            has_health = db.execute("SELECT 1 FROM sqlite_master WHERE name = 'source_health'").fetchone()
            rows = [dict(row) for row in db.execute("SELECT * FROM source_health ORDER BY source")] if has_health else []
            print(json.dumps(rows))
        elif args.command == "pending":
            items = [json.loads(row[0]) for row in db.execute(
                "SELECT content FROM candidates WHERE disposition IS NULL ORDER BY observed, id LIMIT 200"
            )]
            # ASCII JSON is portable through the Windows scheduler and contains only untrusted metadata.
            print(json.dumps(items))
        elif args.command == "claim":
            print(json.dumps(claim_reviews(db, datetime.now(UTC))))
        else:
            disposition = args.disposition if args.command == "ack" else "deferred"
            if args.claim and not args.evidence:
                parser.error("claimed reviews require --evidence JSON")
            if args.evidence and args.evidence.stat().st_size > 256 * 1024:
                parser.error("review evidence too large")
            evidence = json.loads(args.evidence.read_bytes()) if args.evidence else None
            if args.claim and not isinstance(evidence, dict):
                parser.error("invalid review evidence")
            apply_review(db, args.ids, disposition, args.claim, datetime.now(UTC), getattr(args, "reason", None), evidence)
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, sqlite3.Error, ValueError, TypeError, KeyError, AttributeError) as error:
        print(f"collector error: {type(error).__name__}", file=sys.stderr)
        sys.exit(2)
