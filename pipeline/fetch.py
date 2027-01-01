"""Download Google News RSS, direct publisher feeds and (a few) article pages."""
import calendar
import html
import re
import threading
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote_plus, urljoin, urlsplit

import feedparser
import requests

from .common import canonical_publisher, config, iso, norm_title
from .icons import public_address

AGENT = "Mozilla/5.0 (compatible; fatality-tracker/1.0; RSS reader)"
_hosts = defaultdict(lambda: threading.Semaphore(4))


MAX_BYTES = 5_000_000  # a feed or an article page


def _download(url):
    """One guarded request: public addresses only, at every redirect step, and a size limit."""
    for _ in range(5):
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https") or not public_address(parts.hostname):
            raise ValueError("refused address")
        with _hosts[parts.netloc], requests.get(url, headers={"User-Agent": AGENT}, timeout=(10, 25), stream=True,
                                                allow_redirects=False) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                url = urljoin(url, response.headers.get("location", ""))
                continue
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_content(16384):
                body += chunk
                if len(body) > MAX_BYTES:
                    raise ValueError("too large")
            return bytes(body)
    raise ValueError("too many redirects")


def get(url, tries=3):
    for attempt in range(tries):
        try:
            return _download(url)
        except requests.RequestException:
            if attempt == tries - 1:
                raise
            time.sleep(2 ** (attempt + 1))


def _text(markup):
    markup = re.sub(r"(?is)<(script|style).*?</\1>", " ", markup or "")
    markup = re.sub(r"(?i)</p>|<br ?/?>", ". ", markup)
    text = html.unescape(re.sub(r"<[^>]+>", " ", markup))
    return " ".join(re.sub(r"([.!?][\"”']?)\s*\.", r"\1", text).split())


def parse_feed(content, publisher=None):
    """Articles from RSS bytes. publisher=None means Google News, which names the source per item."""
    feed = feedparser.parse(content)
    if not feed.entries and (feed.bozo or not feed.get("version")):
        raise ValueError("not a feed")
    articles = []
    for e in feed.entries:
        url, title = e.get("link", ""), _text(e.get("title"))
        stamp = e.get("published_parsed") or e.get("updated_parsed")
        if urlsplit(url).scheme not in ("http", "https") or not title or not stamp:
            continue
        name, body = publisher, ""
        if publisher is None:
            name = (e.get("source") or {}).get("title", "")
            if name and title.endswith(" - " + name):
                title = title[: -len(name) - 3]
            name = name or title.rsplit(" - ", 1)[-1]
        else:
            contents = [c.get("value", "") for c in e.get("content", [])]
            body = max([_text(c) for c in [*contents, e.get("summary", "")]], key=len)
        published = datetime.fromtimestamp(calendar.timegm(stamp), timezone.utc)
        articles.append({"url": url, "title": title, "publisher": canonical_publisher(name), "body": body,
                         "published": iso(published), "source": "google" if publisher is None else "feed"})
    return articles


def google_urls(since=None, until=None, days=None):
    base = "https://news.google.com/rss/search?hl=en-PK&gl=PK&ceid=PK:en&q="
    queries = config()["google_queries"]
    if not since:
        return [base + quote_plus(f"{q} when:{days or config()['lookback_days']}d") for q in queries]
    urls, day = [], date.fromisoformat(since)
    while day <= date.fromisoformat(until):
        window = f"after:{day - timedelta(days=1)} before:{day + timedelta(days=2)}"
        urls += [base + quote_plus(f"{q} {window}") for q in queries]
        day += timedelta(days=2)
    return urls


def dedupe(articles):
    """One article per address, publisher and headline; the direct publisher link wins over Google's."""
    kept, urls = {}, set()
    for a in sorted(articles, key=lambda a: (a["source"] != "feed", -len(a["body"]), a["published"], a["url"])):
        if a["url"] not in urls:  # two feeds may word one page differently; one version per update
            urls.add(a["url"])
            kept.setdefault((a["publisher"], norm_title(a["title"]), a["published"][:7]), a)
    return sorted(kept.values(), key=lambda a: (a["published"], a["url"]))


def sweep_sources(since=None, until=None, days=None):
    """(articles, names of failed sources, whether the response is usable). It is not when implausibly few
    items came back or most of the Google searches failed."""
    jobs = [(f["url"], f["publisher"]) for f in config()["feeds"]]
    searches = google_urls(since, until, days)
    jobs += [(u, None) for u in searches]

    def one(job):
        try:
            return parse_feed(get(job[0]), job[1]), None
        except Exception as e:  # a bad source must never stop the sweep
            return [], f"{job[1] or 'Google News'}: {job[0][:150]} ({type(e).__name__})"

    with ThreadPoolExecutor(12) as pool:
        results = list(pool.map(one, jobs))
    articles = [a for found, _ in results for a in found]
    failed = [err for _, err in results if err]
    searches_failed = sum(err is not None for (_, publisher), (_, err) in zip(jobs, results) if publisher is None)
    usable = len(articles) >= config()["min_items"] and searches_failed * 2 <= len(searches)
    return dedupe(articles), failed, usable


def fetch_bodies(articles):
    """Replace short feed summaries with the article text (best effort)."""
    import trafilatura

    def one(a):
        try:
            text = trafilatura.extract(get(a["url"], tries=2), include_comments=False, include_tables=False)
            if text:
                a["body"] = " ".join(line if line[-1:] in ".!?\"”" else line + "." for line in text.split("\n") if line)
        except Exception:
            pass

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(one, articles))
