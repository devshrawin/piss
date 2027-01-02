"""Turn Google News links into the publisher's own article links. Best effort: a failure never fails a sweep."""
import json
import re
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit, urlunsplit

import requests

AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/126 Safari/537.36"
PAGE = "https://news.google.com/rss/articles/"
EXECUTE = "https://news.google.com/_/DotsSplashUi/data/batchexecute"
BUDGET = 500        # lookups per sweep
MAX_TRIES = 3       # per report, across sweeps
WORKERS = 4
MAX_FAILURES = 8    # consecutive failures that end the lookups for this sweep
_GOOGLE = re.compile(r"(^|\.)(google\.[a-z]{2,3}(\.[a-z]{2})?|googleusercontent\.com|gstatic\.com|goo\.gl)$")
_TRACKING = re.compile(r"^(utm_\w+|at_(medium|campaign|custom\d)|fbclid|gclid|dclid|msclkid|yclid|igshid|mc_cid|mc_eid|"
                       r"ocid|cmpid|ncid|ito|_ga|_gl|ref_src|ref_url|traffic_source|__twitter_impression)$", re.I)


class Refused(Exception):
    """Google is rate limiting or failing."""


def host(url):
    try:
        return (urlsplit(url).hostname or "").rstrip(".")
    except ValueError:
        return ""


def is_google_news(url):
    return host(url) == "news.google.com"


def external(url):
    """An http(s) link to somewhere other than Google."""
    if not isinstance(url, str) or re.search(r"[\s\"'<>\\`]", url):
        return False
    try:
        parts = urlsplit(url)
        parts.port  # raises on a malformed port
    except ValueError:
        return False
    name = host(url)
    return (parts.scheme in ("http", "https") and "." in name and "@" not in parts.netloc
            and not _GOOGLE.search(name))


def clean_url(url):
    """Drop tracking parameters; everything else is kept byte for byte."""
    parts = urlsplit(url)
    query = "&".join(p for p in parts.query.split("&") if p and not _TRACKING.match(p.split("=")[0]))
    fragment = "" if re.match(r"(:~:|xtor|utm_)", parts.fragment) else parts.fragment
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, fragment))


_local = threading.local()


def _session():
    if not hasattr(_local, "session"):
        _local.session = requests.Session()
        _local.session.headers["User-Agent"] = AGENT
    return _local.session


def _check(response):
    if response.status_code == 429 or response.status_code >= 500:
        raise Refused(response.status_code)
    response.raise_for_status()
    return response.text


def _answer(text):
    """The URL inside a batchexecute response."""
    for line in text.splitlines():
        if not line.startswith("[["):
            continue
        for row in json.loads(line):
            if row[0] == "wrb.fr" and row[2]:
                found = json.loads(row[2])
                if found[0] == "garturlres":
                    return found[1]
    return None


def decode(url):
    """The publisher URL behind a Google News article link, or None."""
    article = url.split("/articles/")[1].split("?")[0]
    if not re.fullmatch(r"[\w-]+", article):
        return None
    page = _check(_session().get(PAGE + article, timeout=(10, 15)))
    signature = re.search(r'data-n-a-sg="([^"]+)"', page)
    stamp = re.search(r'data-n-a-ts="(\d+)"', page)
    if not (signature and stamp):
        return None
    request = ["garturlreq", [["X", "X", ["X", "X"], None, None, 1, 1, "US:en", None, 1, None, None, None, None, None,
                               0, 1], "X", "X", 1, [1, 1, 1], 1, 1, None, 0, 0, None, 0],
               article, int(stamp[1]), signature[1]]
    body = {"f.req": json.dumps([[["Fbv4je", json.dumps(request), None, "generic"]]])}
    return _answer(_check(_session().post(EXECUTE, data=body, timeout=(10, 15))))


def resolve_links(reports, budget=BUDGET, lookup=None, priority=()):
    """Fill `direct_url` and `link_tries` in place; returns (attempted, resolved). Report ids in `priority` (those
    the counted incidents rest on) are looked up first."""
    lookup = lookup or decode
    for r in reports:
        r.setdefault("direct_url", None)
        r.setdefault("link_tries", 0)
        if not r["direct_url"] and external(r["url"]):
            r["direct_url"] = clean_url(r["url"])
    todo = [r for r in reports if not r["direct_url"] and is_google_news(r["url"]) and r["link_tries"] < MAX_TRIES]
    todo.sort(key=lambda r: r["published"], reverse=True)
    todo.sort(key=lambda r: r["link_tries"])
    todo.sort(key=lambda r: r["id"] not in priority)
    stop, lock = threading.Event(), threading.Lock()
    count = {"tried": 0, "found": 0, "failures": 0}

    def one(report):
        if stop.is_set():
            return
        found, refused = None, False
        try:
            found = lookup(report["url"])
        except Refused:
            refused = True
        except Exception:  # a broken answer is a failed try, never a failed sweep
            pass
        with lock:
            if refused:  # not the report's fault, so it does not use up a try
                stop.set()
                return
            count["tried"] += 1
            report["link_tries"] += 1
            if external(found):
                report["direct_url"] = clean_url(found)
                count["found"] += 1
                count["failures"] = 0
            else:
                count["failures"] += 1
                if count["failures"] >= MAX_FAILURES:
                    stop.set()

    with ThreadPoolExecutor(WORKERS) as pool:
        list(pool.map(one, todo[:budget]))
    if stop.is_set():
        print("warning: link lookups stopped early; the rest are tried next sweep", file=sys.stderr)
    return count["tried"], count["found"]
