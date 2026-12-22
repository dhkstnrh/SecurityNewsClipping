"""Discovery only. No linked page or repository is fetched here."""
import re
from html.parser import HTMLParser
from urllib.error import HTTPError
from xml.etree import ElementTree

import urgent_collector as feeds

GEEKNEWS = "https://news.hada.io/rss/news"
ATOM = "https://feeds.feedburner.com/geeknews-feed"
TRENDING = "https://github.com/trending"
DAILY = {"geeknews": GEEKNEWS, "github-trending": TRENDING}
WEEKLY = "github-trending-weekly"


class Trending(HTMLParser):
    def __init__(self):
        super().__init__()
        self.articles = 0
        self.heading = self.article = False
        self.repos = []

    def handle_starttag(self, tag, attrs):
        if tag == "article":
            self.articles += 1
            self.article = True
        elif self.article and tag == "h2":
            self.heading = True
        elif self.heading and tag == "a":
            href = dict(attrs).get("href") or ""
            if re.fullmatch(r"/[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}", href) and href.split("/")[-1] not in {".", ".."}:
                self.repos.append(href[1:])
                self.heading = False

    def handle_endtag(self, tag):
        if tag == "article":
            self.article = False
        if tag in ("h2", "article"):
            self.heading = False


def parse(source, body, now, stats, deadline):
    if source == "geeknews":
        root = ElementTree.fromstring(body)
        if root.tag.split("}")[-1] != "feed":
            raise ValueError("expected Atom feed")
        previous = None
        for row in feeds.limited_rows(root.findall("{*}entry"), stats, deadline):
            title = feeds.clean(row.findtext("{*}title"))
            link = row.findtext("{*}id") or ""
            published = feeds.timestamp(row.findtext("{*}published"))
            updated = feeds.timestamp(row.findtext("{*}updated"))
            if not (title and (published or updated) and re.fullmatch(r"https://news\.hada\.io/topic\?id=\d{1,12}", link)):
                stats["partial"] = stats.get("partial", 0) + 1
                continue
            stamp = published or updated
            if previous and stamp > previous:
                stats.update(limit="not_newest_first", partial=stats.get("partial", 0) + 1)
            previous = stamp
            feeds.record_entry(stats, title, published, updated)
            yield title, link, published, updated
    else:
        page = Trending()
        page.feed(body.decode("utf-8"))
        page.close()
        if not page.articles and "There aren’t any" not in body.decode("utf-8"):
            raise ValueError("unrecognized trending page")
        if page.articles != len(page.repos):
            stats["partial"] = abs(page.articles - len(page.repos))
        for repo in feeds.limited_rows(page.repos, stats, deadline):
            stats["parsed"] += 1
            yield repo, "https://github.com/" + repo.lower(), None, None


def fetch(source, url, now, deadline):
    stats = {"http": None, "parsed": 0, "latest": None}
    try:
        try:
            stats["http"], body = feeds.download(url, deadline)
        except HTTPError as error:
            # The public GeekNews endpoint delegates to this one fixed feed.
            if url != GEEKNEWS or error.code not in (301, 302, 307, 308) or error.headers.get("Location") != ATOM:
                raise
            error.close()
            stats["http"], body = feeds.download(ATOM, deadline)
        items = [{"source": source, "title": title[:350], "url": link, "category": "discovery",
                  "published": published.isoformat() if published else None,
                  "updated": updated.isoformat() if updated else None,
                  "observed": now.isoformat(), "verify_original": True}
                 for title, link, published, updated in parse(source, body, now, stats, deadline)]
        if not items and stats.get("partial"):
            raise ValueError("no usable discovery rows")
        return items, stats
    except Exception as error:
        stats.update(error=type(error).__name__, http=getattr(error, "code", stats["http"]))
        return None, stats
