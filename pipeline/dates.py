"""When was an article really published? Google News sometimes lists an old story under a new date, which would
count old deaths again. The publisher's own address or page metadata says when it was written."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit

from .common import PKT, pkt_date
from .extract import event_date

LIMIT = 3       # days by which the two dates may differ
BUDGET = 60     # article pages per sweep
WORKERS = 4
_MON = "jan feb mar apr may jun jul aug sep oct nov dec".split()
_URL_DATES = (
    r"/(20\d\d)[/-](0?[1-9]|1[0-2]|[a-z]{3})[/-](0?[1-9]|[12]\d|3[01])(?=[/_.-]|$)",
    r"[/_-](20\d\d)(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])(?=[/_.-]|$|\d{4,6}(?!\d))",
)
_META = ("article:published_time", "datepublished", "parsely-pub-date", "sailthru.date", "publishdate", "pubdate",
         "publish-date", "article.published", "dc.date.issued", "date")


def _make(year, month, day):
    try:
        month = _MON.index(month) + 1 if month.isalpha() else int(month)
        return date(int(year), month, int(day))
    except ValueError:
        return None


def url_date(url):
    """The date written into an article's address, or None."""
    path = urlsplit(url or "").path.lower()
    for pattern in _URL_DATES:
        m = re.search(pattern, path)
        if m and (found := _make(*m.groups())):
            return found
    return None


def _parse(value):
    value = str(value or "").strip()
    try:
        stamp = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        m = re.match(r"(20\d\d)-(\d\d)-(\d\d)", value)
        return _make(*m.groups()) if m else None
    found = (stamp.astimezone(PKT) if stamp.tzinfo else stamp).date()
    return found if 2000 <= found.year <= 2100 else None


def page_date(content):
    """The publication date a page states about itself (meta tags or JSON-LD), or None. Modification dates and
    dates merely shown on the page are not used."""
    text = content.decode("utf-8", "replace") if isinstance(content, bytes) else content
    metas = {}
    for tag in re.findall(r"(?is)<meta\b[^>]{0,500}>", text):
        attrs = {k.lower(): v1 or v2 for k, v1, v2 in re.findall(r"""([\w:.-]+)\s*=\s*(?:"([^"]*)"|'([^']*)')""", tag)}
        name = (attrs.get("property") or attrs.get("itemprop") or attrs.get("name") or "").lower()
        if name in _META:
            metas.setdefault(name, attrs.get("content"))
    for name in _META[:2]:
        if found := _parse(metas.get(name)):
            return found
    m = re.search(r'"datePublished"\s*:\s*("(?:[^"\\]|\\.)*")', text)
    if m and (found := _parse(json.loads(m[1]))):
        return found
    for name in _META[2:]:
        if found := _parse(metas.get(name)):
            return found
    return None


def judge(listed, from_url, from_page):
    """(article date or None, doubt or ""): what to believe when the feed listed the article on `listed`.
    Only an older date matters; a later one is an edit or republication of a page already seen on `listed`."""
    old = lambda d: d is not None and (listed - d).days > LIMIT
    if from_url and from_page and abs((from_url - from_page).days) > LIMIT:
        if old(from_url) or old(from_page):
            return None, "the article's address and page give different dates, so when it happened is unclear"
        return None, ""
    own = from_page or from_url
    return (own, "") if old(own) else (None, "")


def apply(claim, report):
    """Date a claim from the article's own publication date where the feed's date was wrong."""
    own = report.get("article_date")
    if own:
        when, basis = event_date(f"{claim.get('excerpt') or ''} {report['title']}", f"{own}T07:00:00Z")
        claim["date"], claim["date_basis"] = when, "stated"
    return claim


def check(reports, get, budget=BUDGET, workers=WORKERS):
    """Check reports that have a direct link and were never checked. Sets `date_checked`, and `article_date` or
    `date_doubt` where the listed date is wrong or unclear. A page that cannot be fetched is not retried; the date
    in its address still counts. Returns the number of reports changed."""
    todo = [r for r in reports if r.get("direct_url") and not r.get("date_checked")][:budget]

    def one(r):
        from_page = None
        try:
            from_page = page_date(get(r["direct_url"]))
        except Exception:  # refused, paywalled or gone: nothing is worked around
            pass
        return from_page

    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(one, todo))
    changed = 0
    for r, from_page in zip(todo, results):
        own, doubt = judge(pkt_date(r["published"]), url_date(r["direct_url"]), from_page)
        r["date_checked"] = True
        if own:
            r["article_date"] = own.isoformat()
            apply(r, r)
        if doubt:
            r["date_doubt"] = doubt
        changed += bool(own or doubt)
    return changed
