"""Public "report a wrong figure" issues: check them, and apply the ones a maintainer accepts.

Everything in an issue is untrusted. The workflows never put issue text into a shell or an expression; it is read
here from the event file or the REST API. Commands, each run by one workflow step:

  gate, check, post        .github/workflows/report-check.yml
  verify, apply, finish    .github/workflows/report-decide.yml

Only the standard library is imported at module level, so the steps that hold a token need nothing installed."""
import base64
import gzip
import hashlib
import http.client
import io
import ipaddress
import json
import os
import re
import shutil
import socket
import ssl
import sys
import tempfile
import time
import unicodedata
import urllib.error
import urllib.request
from collections import Counter
from contextlib import contextmanager, redirect_stdout
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urljoin, urlsplit, urlunsplit

ROOT = Path(__file__).resolve().parent.parent
BOT = "github-actions[bot]"
SITE = "https://devshrawin.github.io/piss/"
REPORT_LABEL, CHECKED, NEEDS, ACCEPTED, DECLINED = (
    "figure report", "sources checked", "needs information", "accepted", "declined")
MARKER = "<!-- figure-report:v1 "
DONE = "<!-- figure-report:done "
MAX_OPEN = 10             # open reports per author before checking stops
MAX_LINKS = 5
MAX_PAGE = 3_000_000
PAGE_SECONDS = 25
MAX_BODY = 65_536

# problem (the dropdown's text) -> key
PROBLEMS = {"number of deaths is wrong": "number", "date is wrong": "date", "place is wrong": "place",
            "service branch is wrong": "branch", "counted twice": "twice", "should not be counted": "exclude",
            "a death or attack is missing": "missing", "something else": "other"}
ACTION_FOR = {"number": "set_toll", "date": "set_date", "place": "set_location", "branch": "set_branch",
              "twice": "merge", "exclude": "exclude"}
NAMES = {key: text for text, key in PROBLEMS.items()}
# heading (the form's field label) -> field id
HEADINGS = {"Incident ID or date": "record", "What is wrong": "problem", "Correct value": "correct_value",
            "Sources": "sources", "Page": "page", "Details": "details", "Before you submit": "confirm"}
BRANCHES = ("military", "paramilitary", "police", "unspecified")
# sites that republish other outlets: never treated as that outlet, so never as a major one
AGGREGATORS = re.compile(r"(^|\.)(yahoo\.com|msn\.com|aol\.com|newsbreak\.com|inshorts\.com|dailyhunt\.in)$")
_INCIDENT = re.compile(r"\binc-\d{8}-[0-9a-f]{4,40}\b")
_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def sha256(body):
    return hashlib.sha256((body or "").replace("\r\n", "\n").encode("utf-8", "replace")).hexdigest()


# ---------------------------------------------------------------- the form

def parse_form(body):
    """({field: text}, [problems with the form]). An issue form renders as "### Label", a blank line, the value."""
    fields, current, errors = {}, None, []
    for line in (body or "")[:MAX_BODY].replace("\r\n", "\n").split("\n"):
        name = HEADINGS.get(line[4:].strip()) if line.startswith("### ") else None
        if name:
            if name in fields:
                errors.append("A heading of the form appears twice. Please do not type \"###\" headings in a field.")
                current = None
                continue
            current = name
            fields[name] = []
        elif current:
            fields[current].append(line)
    out = {k: "\n".join(v).strip() for k, v in fields.items()}
    return {k: "" if v == "_No response_" else v for k, v in out.items()}, errors


def source_links(text):
    """The first URL on each non-empty line, without duplicates."""
    found = []
    for line in (text or "").split("\n"):
        m = re.search(r"https?://[^\s<>\"'`)\]]+", line, re.I)
        url = m[0].rstrip(".,;") if m else line.strip()
        if url and url not in found:
            found.append(url)
    return found


# ---------------------------------------------------------------- which URLs may be opened

def _bare(url):
    """An address for comparing: no scheme, "www.", trailing slash or fragment."""
    try:
        parts = urlsplit(url)
        name = (parts.hostname or "").removeprefix("www.")
    except ValueError:
        return url
    return name + parts.path.rstrip("/") + ("?" + parts.query if parts.query else "")


def host_publishers(reports):
    """{host: publisher} for every outlet host already in the dataset, with and without "www."."""
    from .common import config
    from .icons import SHORTENERS
    from .links import external, host
    seen = {}
    for r in reports:
        url = r.get("direct_url")
        if url and external(url):
            seen.setdefault(host(url), Counter())[r["publisher"]] += 1
    for feed in config()["feeds"]:
        seen.setdefault(host(feed["url"]), Counter())[feed["publisher"]] += 1000  # a configured feed decides
    out = {}
    for name, names in sorted(seen.items()):
        if name in SHORTENERS or name.removeprefix("www.") in SHORTENERS or not name.isascii():
            continue
        publisher = min(names, key=lambda n: (-names[n], n))
        if AGGREGATORS.search(name):
            publisher = name
        for variant in (name, name.removeprefix("www."), "www." + name.removeprefix("www.")):
            out.setdefault(variant, publisher)
        out[name] = publisher
    return out


def refusal(url, hosts):
    """None if the URL may be opened, else why not."""
    if not isinstance(url, str) or len(url) > 2000 or not url.isascii() or re.search(r"[\x00-\x20\x7f\"'<>\\`]", url):
        return "the address has characters that are not accepted"
    try:
        parts = urlsplit(url)
        port = parts.port
        name = parts.hostname or ""
    except ValueError:
        return "the address cannot be read"
    if parts.scheme != "https":
        return "only https addresses are opened"
    if "@" in parts.netloc:
        return "the address contains a user name"
    if port not in (None, 443):
        return "the address uses an unusual port"
    if parts.netloc.lower() not in (name, name + ":443") or name not in hosts:
        return "not an outlet already in the dataset"
    return None


def public_ip(text):
    ip = ipaddress.ip_address(text.split("%")[0])
    if ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo or ip in _NAT64):
        return False
    return ip.is_global and not ip.is_multicast and not ip.is_reserved


class _Pinned(http.client.HTTPSConnection):
    """Connects to the address that was checked, so a second DNS answer cannot redirect the request.
    The certificate is still verified against the host name."""

    def __init__(self, name, address, timeout):
        super().__init__(name, 443, timeout=timeout, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        raw = socket.create_connection((self.address, 443), self.timeout)
        self.sock = self._context.wrap_socket(raw, server_hostname=self.host)


def https_get(url, limit=MAX_PAGE, seconds=PAGE_SECONDS):
    """(status, headers, body) for one request with no redirect following. No proxy, cookies or retries."""
    from .fetch import AGENT
    parts = urlsplit(url)
    found = [a[4][0] for a in socket.getaddrinfo(parts.hostname, 443, type=socket.SOCK_STREAM)]
    if not found or not all(public_ip(a) for a in found):
        raise ValueError("the host does not resolve to a public address")
    end = time.monotonic() + seconds
    connection = _Pinned(parts.hostname, found[0], 10)
    try:
        connection.request("GET", urlunsplit(("", "", parts.path or "/", parts.query, "")),
                           headers={"User-Agent": AGENT, "Accept": "text/html", "Accept-Encoding": "identity"})
        response = connection.getresponse()
        headers = {k.lower(): v for k, v in response.getheaders()}
        body = bytearray()
        while response.status == 200:
            chunk = response.read1(16384)
            if not chunk:
                break
            body += chunk
            if len(body) > limit:
                raise ValueError("the page is too large")
            if time.monotonic() > end:
                raise ValueError("the page took too long")
        if headers.get("content-encoding", "").lower() == "gzip" and body:
            body = gzip.GzipFile(fileobj=io.BytesIO(bytes(body))).read(limit + 1)
            if len(body) > limit:
                raise ValueError("the page is too large")
        return response.status, headers, bytes(body)
    finally:
        connection.close()


def open_page(url, hosts, get=None):
    """(final url, bytes). Every redirect step must pass the same rule as the first address."""
    get = get or https_get
    for _ in range(4):
        why = refusal(url, hosts)
        if why:
            raise ValueError(why)
        status, headers, body = get(url)
        if status in (301, 302, 303, 307, 308):
            url = urljoin(url, headers.get("location", ""))
            continue
        if status != 200:  # a block or paywall is respected: no retry, no other route
            raise ValueError(f"the outlet answered with status {int(status)}")
        return url, body
    raise ValueError("too many redirects")


class _Head(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta, self.title, self._in = {}, "", False

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        if tag == "meta":
            self.meta.setdefault((a.get("property") or a.get("name") or "").lower(), a.get("content", ""))
        self._in = tag == "title"

    def handle_data(self, data):
        if self._in:
            self.title += data

    def handle_endtag(self, tag):
        self._in = False


def read_page(body, publisher, now):
    """(title, text, published) from an article page; published is None if the page gives no usable date."""
    import trafilatura
    page = body.decode("utf-8", "replace")
    head = _Head()
    head.feed(page)
    meta = trafilatura.extract_metadata(page)
    title = head.meta.get("og:title") or (meta and meta.title) or head.title or ""
    title = " ".join(title.split())
    title = re.sub(rf"\s*[-|–—]\s*(?:{re.escape(publisher)}|DAWN\.COM|The Express Tribune)\s*$", "", title,
                   flags=re.I)[:300]
    text = trafilatura.extract(page, include_comments=False, include_tables=False) or ""
    text = " ".join(line if line[-1:] in ".!?\"”" else line + "." for line in text.split("\n") if line)
    ld = re.search(r'"datePublished"\s*:\s*"([^"]{10,40})"', page)
    published = None
    for raw in (head.meta.get("article:published_time"), ld and ld[1], meta and meta.date):
        try:
            stamp = datetime.fromisoformat(str(raw).strip().replace("Z", "+00:00"))
        except ValueError:
            continue
        if len(str(raw).strip()) == 10:
            stamp = stamp.replace(hour=7)  # a bare date: midday in Pakistan
        stamp = stamp.replace(tzinfo=stamp.tzinfo or timezone.utc)
        if stamp <= now + timedelta(days=1) and stamp.year >= 2000:
            published = stamp.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            break
    return title, text[:20_000], published


# ---------------------------------------------------------------- the stored data

@contextmanager
def _project(root):
    """Point the command line code at a copy of the project."""
    from . import cli
    old, cli.ROOT = cli.ROOT, Path(root)
    try:
        with redirect_stdout(sys.stderr):
            yield cli
    finally:
        cli.ROOT = old


def load(root, now):
    from .common import read_json, read_jsonl
    with _project(root) as cli:
        reports, runs = read_jsonl(cli.paths()["reports"]), read_jsonl(cli.paths()["runs"])
        overrides = cli.load_overrides()
        discarded = read_jsonl(cli.paths()["discarded"])
        from . import build, days
        data = build.build(reports, overrides, runs, now, {}, discarded)
        records = days.day_records(data, reports, overrides, discarded)
    aliases = read_json(Path(root) / "data/id_aliases.json", {})
    return {"reports": reports, "overrides": [o for o in overrides if isinstance(o, dict)], "data": data,
            "incidents": {i["id"]: i for i in data["incidents"]}, "aliases": aliases,
            "outcomes": {a["id"]: a["outcome"] for r in records.values() for a in r["articles"]}}


def _merges(state):
    return {str(o.get("id")): str(o.get("value")) for o in state["overrides"] if o.get("action") == "merge"}


def _alias(ident, state):
    seen = set()
    while ident in state["aliases"] and ident not in seen:
        seen.add(ident)
        ident = state["aliases"][ident]
    return ident


def find_incident(ident, state, members=()):
    """The current incident an id means: through renamed ids, earlier merges, then its articles."""
    incidents, merges, seen = state["incidents"], _merges(state), set()
    ident = _alias(str(ident), state)
    while ident not in incidents and ident in merges and ident not in seen:
        seen.add(ident)
        ident = _alias(merges[ident], state)
    if ident in incidents:
        return incidents[ident]
    members = set(members)
    overlap = {i: len(members & {r["id"] for r in inc["reports"]}) for i, inc in incidents.items()}
    best = max(overlap, key=lambda i: (overlap[i], i), default=None)
    return incidents[best] if best and overlap[best] else None


def view(inc):
    return inc and {k: inc.get(k) for k in ("id", "date", "district", "province", "branch", "toll", "status")}


def _where(inc):
    return ", ".join(x for x in (inc.get("district"), inc.get("province")) if x) or "unknown"


# ---------------------------------------------------------------- values

def normalise(problem, value, state):
    """The correct value in the form the correction takes. Raises ValueError with a readable reason."""
    from . import overrides as corrections
    from .common import pkt_date
    from .extract import gazetteer_names
    value = " ".join(str(value or "").split())
    if problem in ("exclude", "other"):
        return None
    if not value:
        if problem == "missing":
            return None
        raise ValueError("The correct value is missing.")
    if len(value) > 100:
        raise ValueError("The correct value is too long.")

    def place(text):
        known = gazetteer_names()
        names = {n.lower(): n for p, ds in known.items() for n in [p, *ds]}
        tidy = ", ".join(names.get(part.strip().lower(), part.strip()) for part in text.split(","))
        try:
            district, province = corrections.places(tidy)
        except ValueError:
            raise ValueError('Give the place as "District, Province" or "Province", spelled as on the site.') from None
        return ", ".join(x for x in (district, province) if x)

    if problem in ("number", "missing"):
        figure, _, where = value.partition(",")
        if problem == "number" and where or not re.fullmatch(r"[0-9]{1,3}", figure.strip()) \
                or not 0 < int(figure) <= 500:
            raise ValueError("Give the number of deaths as a whole number from 1 to 500, for example 4."
                             if problem == "number" else 'Give "N" or "N, District, Province", for example "2, Bannu, '
                             'Khyber Pakhtunkhwa".')
        return str(int(figure)) + (", " + place(where) if where.strip() else "")
    if problem == "date":
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
            raise ValueError("Give the date as YYYY-MM-DD.")
        try:
            checked = corrections.check({"action": "set_date", "id": "x", "value": value, "reason": "x"},
                                        pkt_date(datetime.now(timezone.utc).isoformat()))
        except ValueError as e:
            raise ValueError(f"The date cannot be used: {e}.") from None
        return checked["value"]
    if problem == "place":
        return place(value)
    if problem == "branch":
        if value.lower() not in BRANCHES:
            raise ValueError("Give one of: " + ", ".join(BRANCHES) + ".")
        return value.lower()
    if not _INCIDENT.fullmatch(value) or not find_incident(value, state):
        raise ValueError("Give the ID of the other incident (inc-...), copied from the site.")
    return find_incident(value, state)["id"]


# ---------------------------------------------------------------- reading the sources

def _reading(r):
    return r and {k: r.get(k) for k in ("kind", "toll", "branch", "district", "province", "date", "date_basis")}


def verdict(problem, value, reading, inc):
    """"supports", "contradicts" or "can't tell": what the rules read, never a judgement of truth."""
    unsure = "can't tell"
    if not reading:
        return unsure
    if problem == "exclude":
        return "supports" if reading["kind"] in ("claim", "ambiguous", "recap", "opinion") else unsure
    if problem in ("twice", "other") or reading["kind"] not in ("incident", "rollup"):
        return unsure
    if inc:  # an article about some other event says nothing about this one
        gap = abs((date.fromisoformat(reading["date"]) - date.fromisoformat(inc["date"])).days)
        elsewhere = reading["province"] and inc["province"] and reading["province"] != inc["province"]
        if (problem != "date" and gap > 3) or (problem != "place" and elsewhere):
            return unsure
    if reading["kind"] == "rollup" or value is None and problem != "missing":
        return unsure
    yes, no = "supports", "contradicts"
    if problem in ("number", "missing"):
        if not reading["toll"]:
            return unsure
        return yes if value is None or reading["toll"] == int(value.split(",")[0]) else no
    if problem == "date":
        return (yes if reading["date"] == value else no) if reading["date_basis"] == "stated" else unsure
    if problem == "branch":
        return unsure if reading["branch"] == "unspecified" else yes if reading["branch"] == value else no
    district, _, province = value.rpartition(", ")
    if not reading["province"]:
        return unsure
    if reading["province"] != province:
        return no
    if not district:
        return yes
    return unsure if not reading["district"] else yes if reading["district"] == district else no


def passage(problem, value, text):
    """The sentence of the page that bears most on the reported value, for a maintainer to read."""
    from .extract import clean, scan, sentences
    terms = []
    if value and problem == "place":
        terms = [value.split(",")[0]]
    elif value and problem in ("number", "missing"):
        terms = [value.split(",")[0]]
    deaths = re.compile(r"\b(?:kill\w*|martyr\w*|dead|died|deaths?|slain)\b", re.I)
    found = []
    for sentence in sentences(clean(text)[:20_000]):
        score = 2 * any(re.search(rf"(?<![\w,.]){re.escape(t)}(?![\w]|,\d)", sentence, re.I) for t in terms) + bool(deaths.search(sentence))
        if problem != "place" and scan(sentence).count:  # it states a toll of security personnel
            score += 2
        if score:
            found.append((-score, len(found), sentence))
    return min(found)[2][:280] if found else None


def read_source(url, state, hosts, now, get=None, decode=None, problem=None, value=None):
    """What one link leads to. status: "stored", "opened" or "manual" (not opened; check by hand)."""
    from . import links
    from .common import config
    from .extract import classify
    out = {"url": url[:500], "status": "manual", "note": "", "publisher": None, "major": False, "published": None,
           "stored": None, "reading": None, "article": None, "passage": None}

    def stored(address):
        bare = _bare(address)
        return next((r for r in state["reports"]
                     if bare in (_bare(r["url"]), _bare(r.get("direct_url") or r["url"]))), None)

    def from_store(r):
        link = r.get("direct_url") or r["url"]
        out.update(status="stored", stored=r["id"], publisher=r["publisher"], published=r["published"],
                   major=r["publisher"] in config()["tier1"], reading=_reading(r),
                   article={"url": link, "title": r["title"], "publisher": r["publisher"],
                            "published": r["published"], "body": r.get("excerpt", "")})
        # Only a headline and an excerpt are stored, so the page itself is read again for this check.
        try:
            final, body = open_page(link, hosts, get)
            _, text, _ = read_page(body, r["publisher"], now)
            full = classify(r["title"], text, r["published"], r["publisher"])
        except Exception as e:
            out["note"] = "only the stored headline and excerpt were read; the page could not be opened" + (
                f" ({e})" if isinstance(e, ValueError) else "")
            return out
        out["reading"] = _reading(full) or out["reading"]
        out["passage"] = passage(problem, value, text)
        return out

    try:
        if len(url) > 2000:
            raise ValueError("the address is too long")
        found = stored(url) if url.startswith(("https://", "http://")) else None
        if found:
            return from_store(found)
        if links.is_google_news(url) and url.startswith("https://news.google.com/") and "/articles/" in url:
            url = (decode or links.decode)(url) or ""
            if not url:
                raise ValueError("the Google News link could not be resolved")
            found = stored(url)
            if found:
                return from_store(found)
        final, body = open_page(url, hosts, get)
        final = links.clean_url(final).split("#")[0]
        found = stored(final)
        if found:
            return from_store(found)
        publisher = hosts[urlsplit(final).hostname]
        title, text, published = read_page(body, publisher, now)
        out.update(status="opened", publisher=publisher, major=publisher in config()["tier1"], published=published,
                   url=final[:500])
        if not title or not published:
            out["note"] = "the page gives no readable headline or publication date"
            return out
        out["passage"] = passage(problem, value, text)
        claim = classify(title, text, published, publisher)
        if claim:
            again = classify(title, claim["excerpt"], published, publisher)
            out["reading"] = _reading(again or claim)
            out["article"] = {"url": final, "title": title, "publisher": publisher, "published": published,
                              "body": claim["excerpt"] if again else text[:1500]}
        else:
            out["note"] = "the rules read no security-force death from this page"
    except ValueError as e:
        out["note"] = str(e)[:150]
    except Exception as e:  # a hostile or broken page is only a source that could not be read
        out["note"] = f"it could not be opened ({type(e).__name__})"
    return out


# ---------------------------------------------------------------- applying (also the dry run)

def _reason(number, what, source):
    return f"Reader report #{number}: {what}." + (f" {source}" if source else "")


def _source_note(sources):
    usable = [s for s in sources if s["status"] in ("stored", "opened") and s.get("article")]
    for s in sorted(usable, key=lambda s: s.get("verdict") != "supports"):
        label = "Source" if s.get("verdict") == "supports" else "Article checked"
        return f"{label}: {s['article']['url']}"
    return ""


def _correct(cli, number, action, ident, value, reason):
    args = ["correct", f"--action={action}", f"--id={ident}", f"--reason={reason}", f"--issue={number}"]
    if value is not None:
        args.append(f"--value={value}")
    try:
        cli.main(args)
    except SystemExit as e:
        raise ValueError(str(e.code).removeprefix("error: ")) from None
    return {"action": action, "id": ident, "value": value, "reason": reason, "issue": number}


def apply_plan(plan, root=None, now=None):
    """Apply an accepted report to the project at `root`, through the same `correct` path as the manual workflow.
    plan: number, problem, record, value, members, sources. Returns the outcome; nothing is published."""
    now = now or datetime.now(timezone.utc)
    root = Path(root or ROOT)
    number, problem = int(plan["number"]), plan["problem"]
    result = {"status": "error", "message": "", "corrections": [], "before": None, "after": None,
              "total": None, "articles": []}
    try:
        if problem not in NAMES:
            raise ValueError("the kind of problem is not known")
        if problem == "other":
            return {**result, "status": "thanks"}
        state = load(root, now)
        value = normalise(problem, plan.get("value"), state)
        total = _on_record(state["data"])
        runner = _missing if problem == "missing" else _single
        runner(result, plan, value, state, root, now)
        after = load(root, now)
        result["total"] = [total, _on_record(after["data"])]
    except ValueError as e:
        result.update(status="error", message=str(e)[:600])
    return result


def _on_record(data):
    """All corroborated deaths, the incomplete earlier period included, so that a change to either shows."""
    return data["totals"]["confirmed"] + (data.get("earlier") or {}).get("confirmed", 0)


def _single(result, plan, value, state, root, now):
    number, problem = int(plan["number"]), plan["problem"]
    action = ACTION_FOR[problem]
    record = str(plan.get("record") or "")
    if not _INCIDENT.fullmatch(record):
        raise ValueError("an incident ID (inc-...) is needed for this kind of correction")
    inc = find_incident(record, state, plan.get("members") or ())
    if not inc:
        raise ValueError(f"unknown incident id {record}")
    result["before"] = view(inc)
    target = find_incident(value, state) if action == "merge" else None
    done = {"set_toll": lambda: str(inc["toll"]) == value and inc["status"] == "confirmed",
            "set_date": lambda: inc["date"] == value,
            "set_location": lambda: _where(inc) == value,
            "set_branch": lambda: inc["branch"] == value,
            "exclude": lambda: inc["status"] == "excluded",
            "merge": lambda: _alias(record, state) != value and inc["id"] == target["id"]
                             and _alias(record, state) in _merges(state)}[action]()
    if done or any(o.get("issue") == number and o.get("action") == action
                   and str(o.get("value") or "") == str(value or "") for o in state["overrides"]):
        result.update(status="noop", after=view(inc))
        return
    if action == "merge" and inc["id"] == target["id"]:
        raise ValueError("value must be another incident id")
    what = {"set_toll": lambda: f"number of deaths corrected from {inc['toll']} to {value}",
            "set_date": lambda: f"date corrected from {inc['date']} to {value}",
            "set_location": lambda: f"place corrected from {_where(inc)} to {value}",
            "set_branch": lambda: f"service branch corrected from {inc['branch']} to {value}",
            "exclude": lambda: "removed from the count",
            "merge": lambda: f"counted twice, merged into {value}"}[action]()
    with _project(root) as cli:
        result["corrections"].append(_correct(cli, number, action, inc["id"], value,
                                              _reason(number, what, _source_note(plan["sources"]))))
    after = load(root, now)
    result.update(status="applied", after=view(find_incident(value if action == "merge" else inc["id"], after)))
    if action == "merge":
        result["before_other"] = view(target)


def _missing(result, plan, value, state, root, now):
    """Add the checked articles as the sweep would, and let the counting rules decide."""
    from . import links
    from .common import write_jsonl
    number = int(plan["number"])
    hosts = host_publishers(state["reports"])
    record = str(plan.get("record") or "")
    inc = find_incident(record, state, plan.get("members") or ()) if _INCIDENT.fullmatch(record) else None
    usable = [s for s in plan["sources"] if s.get("article") and s.get("status") in ("stored", "opened")]
    if not usable:
        raise ValueError("no source could be read, so there is no article to add; use the Correct data form")
    new, known = [], []
    for s in usable:
        if s["status"] == "stored":
            known.append((s.get("stored"), s))
            continue
        a = s["article"]
        why = refusal(a["url"], hosts)
        if why:
            raise ValueError(f"a source is not acceptable: {why}")
        new.append({"url": a["url"], "title": str(a["title"])[:300], "publisher": hosts[urlsplit(a["url"]).hostname],
                    "body": str(a["body"])[:1500], "published": a["published"], "source": "feed"})
    with _project(root) as cli:
        reports = state["reports"]
        added = cli.ingest(reports, sorted(new, key=lambda a: (a["published"], a["url"])), now)
        for r in added:
            r["direct_url"] = links.clean_url(r["url"])
        if added:
            write_jsonl(cli.paths()["reports"], reports)
            cli.rebuild(reports, _runs(cli), now)
    state = load(root, now)
    wanted = [r["id"] for r in added] + [i for i, _ in known]
    stored = {r["id"]: r for r in state["reports"]}
    holding = lambda rid: [i for i in state["incidents"].values() if any(x["id"] == rid for x in i["reports"])]
    source = _source_note(plan["sources"])

    # a stored article that no incident holds: link or open one, as a maintainer would with the form
    for rid, _ in known:
        r = stored.get(rid)
        if not r or holding(rid):
            continue
        if r.get("superseded") or r.get("kind") not in ("incident", "ambiguous"):
            continue
        with _project(root) as cli:
            if inc:
                result["corrections"].append(_correct(cli, number, "assign_report", rid, inc["id"], _reason(
                    number, "article linked to this incident", source)))
            else:
                figure = value or (str(r["toll"]) if r.get("toll") else None)
                if not figure:
                    raise ValueError("the stored article gives no figure; comment /value N and accept again")
                result["corrections"].append(_correct(cli, number, "create", rid, figure, _reason(
                    number, "a missing report counted from a stored article", source)))
        state = load(root, now)

    for r in added:  # record on the incident where the new article came from
        for i in holding(r["id"]):
            if not any(o.get("issue") == number and o.get("action") == "note" for o in i["overrides"]):
                with _project(root) as cli:
                    result["corrections"].append(_correct(cli, number, "note", i["id"], None, _reason(
                        number, "article added", f"Source: {r['direct_url']}")))
                state = load(root, now)
    if not wanted:
        raise ValueError("the articles could not be added (is the same headline already stored?)")
    result["articles"] = [{"id": rid, "outcome": state["outcomes"].get(rid, "ignored")} for rid in wanted]
    landed = next((i for rid in wanted for i in holding(rid)), None)
    result.update(status="applied" if added or result["corrections"] else "noop",
                  before=view(inc), after=view(landed))


def _runs(cli):
    from .common import read_jsonl
    return read_jsonl(cli.paths()["runs"])


def dry_run(plan, root, now):
    with tempfile.TemporaryDirectory() as tmp:
        shutil.copytree(Path(root) / "data", Path(tmp) / "data")
        (Path(tmp) / "docs").mkdir()
        return apply_plan(plan, tmp, now)


# ---------------------------------------------------------------- checking a report

def check_report(issue, root=None, now=None, get=None, decode=None):
    """The validated result of checking one issue: plain data, rendered later by the job that may write."""
    now = now or datetime.now(timezone.utc)
    root = Path(root or ROOT)
    body = issue.get("body") or ""
    number = int(issue["number"])
    fields, errors = parse_form(body)
    result = {"number": number, "sha": sha256(body), "problem": None, "record": None, "value": None,
              "errors": errors, "notes": [], "sources": [], "current": None, "members": [], "day": [], "dry": None}
    problem = result["problem"] = PROBLEMS.get(fields.get("problem", "").strip().lower())
    if not problem:
        errors.append("Choose what is wrong from the list.")
    if not re.search(r"(?im)^\s*- \[x\]", fields.get("confirm", "")):
        errors.append("Tick the box confirming the report is public and has no personal information.")
    urls = source_links(fields.get("sources", ""))
    if not urls:
        errors.append("Give at least one source link.")
    if len(urls) > MAX_LINKS:
        result["notes"].append(f"Only the first {MAX_LINKS} links were looked at.")

    state = load(root, now)
    raw = fields.get("record", "").strip()
    ids = sorted(set(_INCIDENT.findall(raw)))
    inc = None
    if len(ids) == 1:
        inc = find_incident(ids[0], state)
        result["record"] = ids[0]
        if not inc:
            errors.append("No incident has that ID. Copy it from the site.")
    elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", raw):
        result["record"] = raw
        result["day"] = [view(i) for i in state["data"]["incidents"] if i["date"] == raw][:20]
        if problem not in (None, "missing", "other"):
            errors.append("This kind of correction needs the incident ID (inc-...), not a date. "
                          + ("The incidents on that date are listed below." if result["day"]
                             else "There is no incident on that date."))
    elif problem != "other":
        errors.append("Give an incident ID (inc-...) or, for a missing death, a date as YYYY-MM-DD.")
    if inc:
        result["current"] = view(inc)
        result["members"] = sorted(r["id"] for r in inc["reports"])[:100]

    if problem:
        try:
            result["value"] = normalise(problem, fields.get("correct_value", ""), state)
        except ValueError as e:
            errors.append(str(e))

    hosts = host_publishers(state["reports"])
    for url in urls[:MAX_LINKS]:
        s = read_source(url, state, hosts, now, get, decode, problem, result["value"])
        s["verdict"] = verdict(problem, result["value"], s["reading"], inc) if problem else "can't tell"
        result["sources"].append(s)

    if problem and not errors and problem != "other":
        result["dry"] = dry_run(plan_from(result, number), root, now)
    return result


def plan_from(payload, number):
    return {"number": number, **{k: payload.get(k) for k in ("problem", "record", "value", "members", "sources")}}


# ---------------------------------------------------------------- comment text

def code(value, limit=200):
    """Untrusted text as inline code: no mention, link, HTML or Markdown can come out of it."""
    text = "" if value is None else str(value)
    text = "".join(" " if unicodedata.category(c)[0] in "CZ" else c for c in text[:limit * 4])
    text = " ".join(text.split()).replace("`", "'").replace("|", "¦").replace("<!--", "‹!--").replace("-->", "--›")
    if len(text) > limit:
        text = text[:limit] + "…"
    return f"`{text}`" if text else "(none)"


def _encode(payload):
    return base64.b64encode(json.dumps(payload, sort_keys=True, ensure_ascii=False).encode()).decode()


def marker_of(comment):
    """The payload of the checking comment, or None. Only the first line of a comment by the bot counts."""
    if (comment.get("user") or {}).get("login") != BOT:
        return None
    first = (comment.get("body") or "").split("\n")[0].strip()
    if not first.startswith(MARKER) or not first.endswith(" -->"):
        return None
    try:
        payload = json.loads(base64.b64decode(first[len(MARKER):-4], validate=True))
    except ValueError:
        return None
    return payload if isinstance(payload, dict) else None


def _record_rows(before, after):
    rows = ["| | Current | Proposed |", "|---|---|---|"]
    for label, key in (("Deaths", "toll"), ("Date", "date"), ("District", "district"), ("Province", "province"),
                       ("Branch", "branch"), ("Status", "status")):
        rows.append("| %s | %s | %s |" % (label, code(before.get(key)) if before else "-",
                                          code(after.get(key)) if after else "-"))
    return rows


def render(result):
    """The checking comment. `result` comes from the job that read untrusted pages, so every value is escaped."""
    problem = result["problem"] if result["problem"] in NAMES else None
    payload = {"sha": result["sha"], "problem": problem, "record": result["record"], "value": result["value"],
               "members": result["members"],
               "sources": [{k: s.get(k) for k in ("url", "status", "stored", "verdict", "article")}
                           for s in result["sources"]]}
    lines = [MARKER + _encode(payload) + " -->", "### Automatic check of this report", "",
             "This reads the sources with the project's rules. It does not decide whether a report is right: "
             "a maintainer does.", "",
             f"**Problem:** {NAMES.get(problem, '(not chosen)')} · **Record:** {code(result['record'], 40)} · "
             f"**Reported value:** {code(result['value'], 100)}"]
    if result["errors"]:
        lines += ["", "**More information is needed.** Please edit the issue:", ""]
        lines += [f"- {code(e, 300)}" for e in result["errors"][:8]]
    lines += ["", "#### Sources", ""]
    for n, s in enumerate(result["sources"][:MAX_LINKS], 1):
        lines.append(f"{n}. {code(s['url'], 300)}")
        if s["status"] == "manual":
            lines.append(f"   - Not opened automatically; please check by hand. {code(s['note'], 150)}")
            continue
        r = s["reading"] or {}
        where = ", ".join(x for x in (r.get("district"), r.get("province")) if x) or None
        lines.append(f"   - Outlet: {code(s['publisher'], 80)} ({'major' if s['major'] else 'not a major'} outlet) · "
                     f"published {code((s['published'] or '')[:10], 10)} · "
                     + (f"already stored as {code(s['stored'], 20)}" if s["stored"] else "not stored yet"))
        if r:
            lines.append(f"   - The rules read: kind {code(r.get('kind'), 20)}, deaths {code(r.get('toll'), 10)}, "
                         f"date {code(r.get('date'), 10)}, place {code(where, 80)}, branch {code(r.get('branch'), 20)}")
        if s.get("passage"):
            lines.append(f"   - From the page: {code(s['passage'], 280)}")
        if s.get("note"):
            lines.append(f"   - Note: {code(s['note'], 150)}")
        if s["verdict"] in ("supports", "contradicts"):
            lines.append(f"   - This article **{s['verdict']}** the reported value.")
        else:
            lines.append("   - The rules **can't tell** whether this article supports the reported value.")
            named = (result["value"] or "").split(",")[0]
            if problem == "place" and named and re.search(rf"\b{re.escape(named)}\b", s.get("passage") or "", re.I):
                lines.append("   - It does mention the reported place. Read the sentence above to judge.")
    if not result["sources"]:
        lines.append("No source link was found.")
    lines += [f"- {code(n)}" for n in result["notes"][:5]]

    dry = result.get("dry")
    if dry:
        lines += ["", "#### If accepted", ""]
        if dry["status"] == "error":
            lines.append(f"It could not be applied as reported: {code(dry['message'], 400)}")
        elif dry["status"] == "noop":
            lines.append("The record already shows this; accepting would change nothing.")
        else:
            lines += _record_rows(dry["before"], dry["after"])
            lines.append("")
            for c in dry["corrections"][:6]:
                lines.append(f"- Correction: action {code(c['action'], 20)}, id {code(c['id'], 40)}, value "
                             f"{code(c['value'], 100)}, issue {int(c['issue'])}, reason {code(c['reason'], 600)}")
            for a in dry["articles"][:5]:
                lines.append(f"- Article {code(a['id'], 20)} would be: {code(a['outcome'], 20)}")
            if dry["total"]:
                lines.append(f"- Confirmed total: {int(dry['total'][0])} → {int(dry['total'][1])} (dry run)")
    elif problem == "other":
        lines += ["", "No automatic action exists for this; a maintainer uses the Correct data form."]
    if result["current"] and not dry:
        lines += ["", "#### Current record", ""] + _record_rows(result["current"], None)
    if result["day"]:
        lines += ["", "#### Incidents on that date", ""]
        lines += [f"- {code(i['id'], 40)}: {code(i['toll'], 10)} deaths, {code(_where(i), 80)}, "
                  f"{code(i['branch'], 20)}, {code(i['status'], 20)}" for i in result["day"][:20]]
    lines += ["", "Maintainers: add the `accepted` or `declined` label. To use another value, first comment a line "
              "`/value …`."]
    return "\n".join(lines)[:60_000]


def label_for(result):
    read = any(s["status"] in ("stored", "opened") for s in result["sources"])
    return CHECKED if not result["errors"] and read else NEEDS


# ---------------------------------------------------------------- GitHub REST

class Api:
    def __init__(self, token, repo, base="https://api.github.com"):
        self.token, self.repo, self.base = token, repo, base.rstrip("/")

    def __call__(self, method, path, data=None):
        request = urllib.request.Request(
            f"{self.base}/repos/{self.repo}{path}", method=method,
            data=None if data is None else json.dumps(data).encode(),
            headers={"Authorization": "Bearer " + self.token, "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "figure-reports",
                     "Content-Type": "application/json"})
        with urllib.request.urlopen(request, timeout=30) as response:
            text = response.read()
        return json.loads(text) if text else None

    def pages(self, path):
        for page in range(1, 51):
            found = self("GET", f"{path}{'&' if '?' in path else '?'}per_page=100&page={page}")
            yield from found
            if len(found) < 100:
                return


def _labels(issue):
    return {x["name"] for x in issue.get("labels", [])}


def remove_label(api, number, name):
    try:
        api("DELETE", f"/issues/{number}/labels/{quote(name)}")
    except urllib.error.HTTPError as e:
        if e.code != 404:
            raise


def add_label(api, number, name):
    api("POST", f"/issues/{number}/labels", {"labels": [name]})


def bot_comment(api, number, prefix):
    found = [c for c in api.pages(f"/issues/{number}/comments")
             if (c.get("user") or {}).get("login") == BOT and (c.get("body") or "").startswith(prefix)]
    return found[-1] if found else None


def can_write(api, login):
    """True if this account has write, maintain or admin permission. Any other failure raises: fail closed."""
    if not re.fullmatch(r"[A-Za-z0-9-]{1,39}", str(login)):
        return False
    try:
        found = api("GET", f"/collaborators/{login}/permission")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return False
        raise
    return found.get("permission") in ("admin", "maintain", "write") or \
        found.get("role_name") in ("admin", "maintain", "write")


# ---------------------------------------------------------------- the checking workflow

def gate(event, api):
    """"check", "limit" or "skip", before anything is fetched."""
    issue = event["issue"]
    if REPORT_LABEL not in _labels(issue) or issue.get("state") != "open" or event["sender"]["login"] == BOT \
            or (event["action"] == "labeled" and event["label"]["name"] != REPORT_LABEL):
        return "skip"
    login = quote(issue["user"]["login"], safe="")
    mine = api("GET", f"/issues?state=open&labels={quote(REPORT_LABEL)}&creator={login}&per_page=100")
    if len(mine) > MAX_OPEN:
        return "limit"
    if event["action"] == "labeled":  # "opened" usually got there first
        done = bot_comment(api, issue["number"], MARKER)
        if done and (marker_of(done) or {}).get("sha") == sha256(issue.get("body")):
            return "skip"
    return "check"


def _upsert(api, number, body):
    old = bot_comment(api, number, MARKER)
    if old:
        api("PATCH", f"/issues/comments/{int(old['id'])}", {"body": body})
    else:
        api("POST", f"/issues/{number}/comments", {"body": body})


def post(event, api, mode, result=None):
    """Post or update the one checking comment and set the label. Reads no issue text but its hash."""
    number = int(event["issue"]["number"])
    if mode == "limit":
        _upsert(api, number, MARKER + _encode({"sha": None}) + " -->\n"
                f"Not checked automatically: this account has more than {MAX_OPEN} open reports. "
                "A maintainer will look at them.")
        return "limit"
    issue = api("GET", f"/issues/{number}")
    if result["number"] != number or result["sha"] != sha256(issue.get("body")):
        return "stale"  # edited since; the run for the edit posts
    _upsert(api, number, render(result))
    label = label_for(result)
    remove_label(api, number, NEEDS if label == CHECKED else CHECKED)
    add_label(api, number, label)
    return label


# ---------------------------------------------------------------- the deciding workflow

def _value_line(api, number, until):
    """(value or None, login). The latest comment by a maintainer, made before the label, may say "/value x".
    Raises if only an older one does, so that it is never dropped silently."""
    allowed, latest, earlier = {}, None, False
    for c in api.pages(f"/issues/{number}/comments"):
        user = c.get("user") or {}
        login = user.get("login")
        if user.get("type") == "Bot" or login == BOT or c.get("updated_at", "") > until:
            continue
        if login not in allowed:
            allowed[login] = can_write(api, login)
        if not allowed[login]:
            continue
        m = re.search(r"(?m)^/value[ \t]+(\S.*?)[ \t\r]*$", c.get("body") or "")
        latest = (m[1] if m else None, login)
        earlier = earlier or bool(m)
    if latest and latest[0] is not None:
        return latest
    if earlier:
        raise ValueError("A maintainer gave /value in an earlier comment but not in their latest one. "
                         "Comment the /value line again, then add the label.")
    return None, None


def verify(event, api):
    """What the deciding workflow may do: {"mode": "stop" | "decline" | "apply", ...}. Refusals are acted on
    here: the label is removed and, for a maintainer, the reason is commented."""
    label = (event.get("label") or {}).get("name")
    number = int(event["issue"]["number"])
    if event.get("action") != "labeled" or label not in (ACCEPTED, DECLINED) \
            or REPORT_LABEL not in _labels(event["issue"]):
        return {"mode": "stop", "why": "not a decision on a figure report"}
    if not can_write(api, event["sender"]["login"]):
        remove_label(api, number, label)
        return {"mode": "stop", "why": "permission"}
    issue = api("GET", f"/issues/{number}")
    if label not in _labels(issue) or issue.get("state") != "open":
        return {"mode": "stop", "why": "the label was removed or the issue is closed"}

    def refuse(why):
        api("POST", f"/issues/{number}/comments", {"body": f"Not applied. {why}"})
        remove_label(api, number, label)
        return {"mode": "stop", "why": why}

    if ACCEPTED in _labels(issue) and DECLINED in _labels(issue):
        return refuse("The issue has both `accepted` and `declined`. Keep one.")
    if label == DECLINED:
        return {"mode": "decline", "number": number}

    comment = bot_comment(api, number, MARKER)
    payload = comment and marker_of(comment)
    if not payload or not payload.get("sha"):
        return refuse("There is no automatic check of this issue yet. Edit the issue to run it, then add the label.")
    when = event["issue"]["updated_at"]  # when the label was added
    if not payload["sha"] == sha256(issue.get("body")) == sha256(event["issue"].get("body")) \
            or comment.get("updated_at", "") > when:
        return refuse("The issue or its check changed around the time the label was added. Read the check again, "
                      "then add `accepted`.")
    try:
        value, by = _value_line(api, number, when)
    except ValueError as e:
        return refuse(str(e))
    if not payload.get("problem"):
        return refuse("The check could not read what is wrong. The issue needs to be completed first.")
    plan = plan_from(payload, number)
    if value is not None:
        plan["value"] = value
    return {"mode": "apply", "number": number, "plan": plan, "value_by": by}


def apply_step(decision, root=None, now=None):
    """Run in the step without a token. With a /value, the sources are re-judged against the new value."""
    root = Path(root or ROOT)
    now = now or datetime.now(timezone.utc)
    plan = decision["plan"]
    try:
        if decision.get("value_by"):
            state = load(root, now)
            value = normalise(plan["problem"], plan["value"], state) if plan["problem"] in NAMES else None
            inc = find_incident(plan["record"], state) if _INCIDENT.fullmatch(str(plan["record"])) else None
            for s in plan["sources"]:
                a = s.get("article")
                reading = next((_reading(r) for r in state["reports"] if r["id"] == s.get("stored")), None)
                if a and not reading:
                    from .extract import classify
                    reading = _reading(classify(a["title"], a["body"], a["published"], a["publisher"]))
                s["verdict"] = verdict(plan["problem"], value, reading, inc)
        return apply_plan(plan, root, now)
    except (ValueError, KeyError, TypeError) as e:
        return {"status": "error", "message": str(e)[:600]}


def _link_to(inc):
    return f"{SITE}incident/{inc['id']}/" if inc and _INCIDENT.fullmatch(str(inc.get("id"))) else SITE


def result_comment(decision, result):
    before, after = result.get("before"), result.get("after")
    lines = [DONE + str(int(decision["number"])) + " -->"]
    if result["status"] == "thanks":
        lines.append("Thank you for the report. This kind of change is made by hand where needed.")
        return "\n".join(lines)
    lines.append("Accepted. The data has been updated." if result["status"] == "applied"
                 else "Accepted. The record already shows this, so nothing was changed.")
    if decision.get("value_by"):
        lines.append(f"The value {code(decision['plan']['value'], 100)} from a maintainer's `/value` comment was used.")
    lines.append("")
    if decision["plan"]["problem"] in ("date", "place", "branch"):
        key = {"date": "date", "place": "district", "branch": "branch"}[decision["plan"]["problem"]]
        if decision["plan"]["problem"] == "place":
            lines.append(f"- Old place: {code(before and _where(before))}; new place: {code(after and _where(after))}")
        else:
            lines.append(f"- Old {key}: {code(before and before.get(key))}; new {key}: {code(after and after.get(key))}")
    if result.get("before_other"):
        lines.append(f"- The other incident showed {code(result['before_other'].get('toll'), 10)} before.")
    status = f" ({code(after.get('status'), 20)})" if after else ""
    lines.append(f"- Old figure: {code(before and before.get('toll'), 10)}; new figure: "
                 f"{code(after and after.get('toll'), 10)}{status}")
    for a in (result.get("articles") or [])[:5]:
        lines.append(f"- Article {code(a['id'], 20)}: {code(a['outcome'], 20)}")
    if result.get("total"):
        lines.append(f"- Confirmed total: {int(result['total'][0])} → {int(result['total'][1])}")
    lines += ["", f"Incident page: {_link_to(after or before)}"]
    return "\n".join(lines)


def finish(decision, api, result, outcome="success"):
    """Comment and close, or hand the issue back. `outcome` is that of the publishing step."""
    number = int(decision["number"])

    def close(text, reason):
        if not bot_comment(api, number, text.split("\n")[0]):
            api("POST", f"/issues/{number}/comments", {"body": text})
        api("PATCH", f"/issues/{number}", {"state": "closed", "state_reason": reason})

    if decision["mode"] == "decline":
        close(DONE + f"{number} declined -->\nThank you. The figure is not being changed on the evidence given. "
              "If you have further published evidence, please add it in a new report.", "not_planned")
        return "declined"
    if outcome == "success" and result and result.get("status") in ("applied", "noop", "thanks"):
        close(result_comment(decision, result), "completed")
        return result["status"]
    message = (result or {}).get("message") if (result or {}).get("status") == "error" else None
    api("POST", f"/issues/{number}/comments", {"body": "Not applied. " + (
        f"The correction was refused: {code(message, 600)}" if message else
        "The workflow failed before the change was published; see the run in the Actions tab.")
        + " The issue stays open."})
    remove_label(api, number, ACCEPTED)
    return "failed"


# ---------------------------------------------------------------- command line

def _output(name, value):
    with open(os.environ.get("GITHUB_OUTPUT") or os.devnull, "a", encoding="utf-8") as f:
        f.write(f"{name}={value}\n")


def _json(path):
    return json.loads(Path(path).read_text(encoding="utf-8")) if path and Path(path).exists() else None


def _api():
    return Api(os.environ["GH_TOKEN"], os.environ["GITHUB_REPOSITORY"],
               os.environ.get("GITHUB_API_URL", "https://api.github.com"))


def main(argv=None):
    command, *args = argv or sys.argv[1:]
    event = _json(os.environ.get("GITHUB_EVENT_PATH"))
    if command == "gate":
        mode = gate(event, _api())
        _output("mode", mode)
        print(mode)
    elif command == "check":  # no token in this process
        result = check_report(event["issue"])
        _output("result", base64.b64encode(json.dumps(result, ensure_ascii=False).encode()).decode())
        print("checked; label:", label_for(result))
    elif command == "post":
        raw = os.environ.get("RESULT") or ""
        result = json.loads(base64.b64decode(raw)) if raw else None
        print(post(event, _api(), os.environ["MODE"], result))
    elif command == "verify":
        decision = verify(event, _api())
        Path(args[0]).write_text(json.dumps(decision), encoding="utf-8")
        _output("mode", decision["mode"])
        print(decision["mode"], decision.get("why", ""))
    elif command == "apply":  # no token in this process
        result = apply_step(_json(args[0]))
        Path(args[1]).write_text(json.dumps(result), encoding="utf-8")
        print(result["status"])
    elif command == "finish":
        print(finish(_json(args[0]), _api(), _json(args[1]), os.environ.get("APPLY_OUTCOME", "success")))
    else:
        sys.exit(f"unknown command {command}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
