"""Static pages: a record for every day and incident, weekly and monthly summaries, embeds and the sitemap.

Every remote value reaches a page through h(), which escapes it; links go through safe_url(). Nothing here
depends on when it runs, so an unchanged dataset gives byte-identical files.
"""
import hashlib
import html
import re
import struct
import zlib
from collections import Counter
from datetime import date, timedelta
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlsplit

from .address import SITE
from .common import ROOT, config, parse_iso, pkt_date, write_atomic
from .days import headline_report

SOURCE = Path(__file__).resolve().parent.parent / "docs"  # the hand-written site files
INCIDENT_ID = re.compile(r"inc-[A-Za-z0-9-]{1,60}")
ICON_PATH = re.compile(r"icons/[A-Za-z0-9_-][A-Za-z0-9._-]*\.(png|svg|ico|webp|jpe?g|gif)", re.I)
IDENTITY = ("An independent, automated research project. Not an official institute, and not affiliated with any "
            "government or institution.")
CAVEAT = "Reported deaths, not an official count"
NAME = "Pakistan Security Forces Casualty Monitor"
CSP = "default-src 'none'; style-src 'self'; img-src 'self' data:; font-src 'self'; base-uri 'none'; form-action 'none'"
# only files with these names, in these folders, are ever removed
MANAGED = {"day": r"index\.html", "incident": r"index\.html", "week": r"index\.html", "month": r"index\.html",
           "reports": r"index\.html", "methodology": r"index\.html", "corrections": r"index\.html", "embed": r"index\.html", "records": r"inc-.*\.json",
           "download": r"(piss|incidents)-\d{4}\.(json|csv)"}


# ---------- one source of truth for names shown to readers: the site's own scripts ----------

@lru_cache
def labels(script, name):
    """The object literal `const NAME = {...}` of a docs script, as a dict."""
    text = (SOURCE / script).read_text(encoding="utf-8")
    body = re.search(rf"\b{name} = \{{(.*?)\}};", text, re.S).group(1)
    unescape = lambda s: re.sub(r"\\u([0-9a-fA-F]{4})|\\(.)", lambda m: chr(int(m[1], 16)) if m[1] else m[2], s)
    return {unescape(a or b): unescape(v) for a, b, v in
            re.findall(r"(?:'((?:[^'\\]|\\.)*)'|(\w+))\s*:\s*'((?:[^'\\]|\\.)*)'", body)}


@lru_cache
def outcomes():
    """[(key, name, note)] from the OUTCOMES table in day.js."""
    text = (SOURCE / "day.js").read_text(encoding="utf-8")
    body = re.search(r"const OUTCOMES = \[(.*?)\n\];", text, re.S).group(1)
    unescape = lambda s: re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m[1], 16)), s)
    return [tuple(map(unescape, row)) for row in re.findall(r"\['(\w+)', '([^']*)', '([^']*)'\]", body)]


def label(mapping, key):
    return mapping.get(key, str(key or "").replace("_", " "))


def region(name):
    return labels("util.js", "REGION_NAMES").get(name, name or "")


def place(i):
    return ", ".join(p for p in (i["district"], region(i["province"])) if p) or "Location not stated"


def plain(text):
    text = re.sub(r"\broll[- ]?up(s?)\b", r"combined total\1", str(text or ""), flags=re.I)
    return re.sub(r"\b(Azad Jammu and Kashmir|Gilgit-Baltistan)\b", lambda m: region(m[1]), text)


def fmt(n):
    return f"{int(n or 0):,}"


def plural(n, word, many=None):
    return f"{fmt(n)} {word if n == 1 else many or word + 's'}"


def month_name(d):
    return "Sept" if d.month == 9 else f"{d:%b}"


def nice(day):
    d = date.fromisoformat(str(day)[:10])
    return f"{d.day} {month_name(d)} {d.year}"


def long_date(day):
    d = date.fromisoformat(day)
    return f"{d.day} {d:%B} {d.year}"


def when(stamp):
    try:
        t = parse_iso(str(stamp)) + timedelta(hours=5)
    except ValueError:
        return "unknown"
    return f"{t.day} {month_name(t)} {t.year}, {t:%H:%M} PKT"


def day_of(stamp):
    try:
        return pkt_date(str(stamp)).isoformat()
    except (ValueError, TypeError):
        return ""


# ---------- escaping ----------

class Html(str):
    """Markup that is already escaped."""


_CONTROL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\x7f\ud800-\udfff\ufffe\uffff]")
_VOID = {"meta", "link", "img", "br", "input", "source"}


def esc(value):
    return html.escape(_CONTROL.sub("", str(value)), quote=True)


def _children(items):
    for c in items:
        if c is None or c is False:
            continue
        if isinstance(c, (list, tuple)):
            yield from _children(c)
        else:
            yield c if isinstance(c, Html) else esc(c)


def h(tag, attrs=None, *children):
    """An element. Text children and attribute values are escaped; cls becomes class, _ becomes -."""
    out = [tag]
    for key, value in (attrs or {}).items():
        if value is None or value is False:
            continue
        key = "class" if key == "cls" else key.replace("_", "-")
        out.append(key if value is True else f'{key}="{esc(value)}"')
    start = f"<{' '.join(out)}>"
    return Html(start if tag in _VOID else f"{start}{''.join(_children(children))}</{tag}>")


def join(*parts):
    return Html("".join(_children(parts)))


def safe_url(value):
    """The address if it is a plain http(s) link, otherwise None."""
    url = str(value or "").strip()
    if not url or re.search(r"[\x00-\x20\x7f\\]", url):
        return None
    try:
        parts = urlsplit(url)
        host = parts.hostname
    except ValueError:
        return None
    return url if parts.scheme.lower() in ("http", "https") and host else None


# ---------- articles ----------

@lru_cache(maxsize=None)
def _wordmark(path, stamp):
    """True when the drawn part of an icon is a wide strip of lettering, unreadable at 20px (the site's scripts
    apply the same rule). Reads the 8-bit RGBA PNGs that icons.py writes; anything else is taken as it is."""
    try:
        data = Path(path).read_bytes()
        width, height, depth, colour, _, _, interlace = struct.unpack(">IIBBBBB", data[16:29])
        if (depth, colour, interlace) != (8, 6, 0) or width > 256 or height > 256:
            return False
        at, packed = 8, b""
        while at < len(data):
            size = struct.unpack(">I", data[at:at + 4])[0]
            if data[at + 4:at + 8] == b"IDAT":
                packed += data[at + 8:at + 8 + size]
            at += size + 12
        raw = zlib.decompress(packed)
        stride = width * 4
        previous = bytearray(stride)
        left, right, top, bottom = width, -1, height, -1
        for y in range(height):
            mode = raw[y * (stride + 1)]
            row = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
            if mode:
                for x in range(stride):
                    a = row[x - 4] if x >= 4 else 0
                    b = previous[x]
                    c = previous[x - 4] if x >= 4 else 0
                    if mode == 1:
                        add = a
                    elif mode == 2:
                        add = b
                    elif mode == 3:
                        add = (a + b) // 2
                    else:
                        p = a + b - c
                        pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                        add = a if pa <= pb and pa <= pc else b if pb <= pc else c
                    row[x] = (row[x] + add) & 255
            previous = row
            for x in range(width):
                r, g, b, a = row[x * 4:x * 4 + 4]
                if a >= 24 and not (r > 232 and g > 232 and b > 232):
                    left, right, top, bottom = min(left, x), max(right, x), min(top, y), max(bottom, y)
        return right >= 0 and (right - left + 1) / (bottom - top + 1) > 2
    except (OSError, ValueError, struct.error, zlib.error, IndexError):
        return False


def initials(name):
    parts = re.findall(r"[^\W_]+", re.sub(r"^the\s+", "", name or "", flags=re.I))
    if not parts:
        return "?"
    first = parts[0][0]
    return (first + parts[1][0] if "a" <= first.lower() <= "\u024f" and len(parts) > 1 else first).upper()


class Site:
    def __init__(self, data, records, docs, aliases):
        self.data, self.records, self.docs, self.aliases = data, records, docs, aliases
        self.url = SITE
        self.incidents = sorted(data["incidents"], key=lambda i: (i["date"], i["id"]))
        self.by_id = {i["id"]: i for i in self.incidents}
        self.today = data["daily"][-1]["date"] if data["daily"] else data["tracking_start"]
        self.start = data["tracking_start"]
        self.complete = data["complete_from"]
        self.version = _version("styles.css", "pages.css")
        self.years = sorted({i["date"][:4] for i in self.incidents}
                            | {d[:4] for d, r in records.items() if r["articles"]})
        self.files = {}
        self.listed = []  # addresses for the sitemap
        self.icons = {}
        for name, entry in data["publishers"].items():
            path = str((entry or {}).get("icon") or "")
            if ICON_PATH.fullmatch(path):
                file = docs / path
                stamp = file.stat().st_size if file.is_file() else 0
                if not (path.endswith(".png") and _wordmark(str(file), stamp)):
                    self.icons[name] = path

    # ----- shared parts -----

    def article(self, a, up, decision=None):
        publisher, href = a.get("publisher") or "", safe_url(a.get("url"))
        icon = self.icons.get(publisher)
        logo = (h("img", {"cls": "logo", "alt": "", "width": 20, "height": 20, "loading": "lazy", "src": up + icon})
                if icon else h("span", {"cls": "logo tile", "aria_hidden": "true"}, initials(publisher)))
        title = a.get("title") or "Untitled article"
        if href:
            host = (urlsplit(href).hostname or "").removeprefix("www.")
            domain = "via Google News" if a.get("via_google") or host == "news.google.com" else host
            head = h("a", {"cls": "art-title", "dir": "auto", "href": href, "rel": "noopener noreferrer"}, title)
        else:
            domain, head = "no valid link", h("span", {"cls": "art-title", "dir": "auto"}, title)
        return h("div", {"cls": "art"}, logo, h(
            "div", {"cls": "art-body"},
            h("div", {"cls": "art-meta"}, h("bdi", {"cls": "outlet"}, publisher or "Outlet not recorded"),
              h("span", {"cls": "art-time"}, when(a["published"])) if a.get("published") else None),
            head, h("div", {"cls": "art-domain mono"}, domain),
            h("div", {"cls": "art-decision"}, decision) if decision else None))

    def status(self, i):
        name = label(labels("util.js", "STATUSES"), i["status"])
        return h("span", {"cls": f"status {i['status']}"}, name)

    def flags(self, i):
        return [h("span", {"cls": "flag"}, "One major outlet" if f == "single_source" and i["status"] == "confirmed"
                  else label(labels("util.js", "FLAGS"), f)) for f in i["flags"]]

    def branch(self, i):
        return label(labels("util.js", "BRANCHES"), i["branch"])

    def incident_row(self, i, up, date_too=False):
        """One incident in a list: count, place, status, headline article, link to its page."""
        top = headline_report(i)
        return h("li", {}, h("div", {"cls": "toll mono"}, fmt(i["toll"]),
                             h("small", {}, "killed" if i["status"] == "confirmed" else "not counted")),
                 h("div", {},
                   h("div", {"cls": "where"}, place(i), " ", self.status(i)),
                   h("div", {"cls": "byline"}, [nice(i["date"]), " \u00b7 "] if date_too else None, self.branch(i)),
                   self.article(top, up) if top else None,
                   h("a", {"cls": "evidence standalone", "href": f"{up}incident/{i['id']}/"},
                     f"Full record of this incident ({plural(len(i['reports']), 'article')})")))

    def stepper(self, before, after):
        def step(target, text, side):
            if not target:
                return h("span", {"cls": "button disabled", "aria_disabled": "true"}, text)
            return h("a", {"cls": "button", "href": target, "rel": side}, text)
        return h("nav", {"cls": "stepper", "aria_label": "Previous and next"},
                 step(before[0] if before else None, before[1] if before else "\u2190 Earlier", "prev"),
                 step(after[0] if after else None, after[1] if after else "Later \u2192", "next"))

    def page(self, path, title, description, body, crumbs=(), noindex=False, current=None, kind="article"):
        """Write docs/<path>index.html. crumbs: [(name, path or None)], without the front page."""
        up = "../" * path.count("/")
        url = self.url + path
        brand = h("a", {"cls": "wordmark", "href": up or "./", "aria_label": "PISS: front page"}, h(
            "picture", {},
            h("source", {"srcset": f"{up}logo-static-dark.svg", "media": "screen and (prefers-color-scheme: dark)"}),
            h("img", {"src": f"{up}logo-static.svg", "alt": "PISS", "width": 90, "height": 25})))
        nav = [("Overview", up, "home"), ("Incidents", f"{up}#incidents", "incidents"),
               ("Reports", f"{up}reports/", "reports"), ("Methodology", f"{up}methodology/", "method")]
        trail = [("Casualty Monitor", up), *[(n, None if p is None else up + p) for n, p in crumbs]]
        head = [
            h("meta", {"charset": "utf-8"}),
            h("meta", {"http-equiv": "Content-Security-Policy", "content": CSP}),
            h("meta", {"name": "viewport", "content": "width=device-width, initial-scale=1"}),
            h("meta", {"name": "referrer", "content": "strict-origin-when-cross-origin"}),
            h("meta", {"name": "color-scheme", "content": "light dark"}),
            h("title", {}, f"{title} | PISS"),
            h("meta", {"name": "description", "content": description}),
            h("meta", {"name": "robots", "content": "noindex"}) if noindex else None,
            h("link", {"rel": "canonical", "href": url}),
            *[h("meta", {"property": f"og:{k}", "content": v}) for k, v in (
                ("type", kind), ("site_name", "PISS, Pakistan Institute of Security Studies"), ("title", title),
                ("description", description), ("url", url), ("image", self.url + "share.png"))],
            h("meta", {"name": "twitter:card", "content": "summary_large_image"}),
            h("link", {"rel": "icon", "href": f"{up}favicon.svg", "type": "image/svg+xml"}),
            h("link", {"rel": "stylesheet", "href": f"{up}styles.css?v={self.version}"}),
            h("link", {"rel": "stylesheet", "href": f"{up}pages.css?v={self.version}"}),
        ]
        page = h("html", {"lang": "en"}, h("head", {}, head), h(
            "body", {"cls": "static"},
            h("a", {"cls": "skip", "href": "#main"}, "Skip to the record"),
            h("header", {}, h("div", {"cls": "masthead"}, h("div", {"cls": "wrap"}, h(
                "div", {"cls": "brand"}, brand,
                h("div", {}, h("p", {"cls": "expansion"}, "Pakistan Institute of Security Studies"),
                  h("p", {"cls": "independence"}, IDENTITY)))))),
            h("nav", {"cls": "bar", "aria_label": "Site"}, h("div", {"cls": "wrap"}, h(
                "ul", {}, [h("li", {}, h("a", {"href": href or "./", "aria_current": "page" if key == current else None},
                                       name)) for name, href, key in nav]),
                h("p", {"cls": "caveat"}, CAVEAT))),
            h("main", {"id": "main", "cls": "wrap page", "tabindex": "-1"},
              h("nav", {"cls": "crumbs", "aria_label": "Breadcrumb"}, h("ol", {}, [
                  h("li", {}, h("a", {"href": p or "./"}, n) if p is not None else h("span", {"aria_current": "page"}, n))
                  for n, p in trail])),
              body),
            h("footer", {}, h("div", {"cls": "wrap"},
                              h("p", {}, f"Pakistan Institute of Security Studies. {IDENTITY}"),
                              h("p", {}, f"{NAME}. {CAVEAT}. It can be late, incomplete or wrong; check the "
                                         "linked sources before relying on any entry."),
                              h("p", {}, "Outlet names and icons identify sources, belong to their owners and imply no "
                                         "endorsement. Headlines and linked articles belong to their publishers.")))))
        self.files[f"{path}index.html"] = f"<!doctype html>\n{page}\n"
        if not noindex:
            self.listed.append(url)

    # ----- days -----

    def month_crumb(self, day):
        month = day[:7]
        name = f"{date.fromisoformat(day):%B %Y}"
        return (name, f"month/{month}/" if f"month/{month}/index.html" in self.files else "reports/")

    def days(self):
        dates = list(self.records)
        swept = day_of(self.data["last_sweep_at"])
        since = self.data["discard_log_since"]
        for n, day in enumerate(dates):
            r = self.records[day]
            up = "../../"
            incidents = [self.by_id[k] for k in r["incident_ids"]]
            articles = r["articles"]
            counted = r["counted"]
            empty = not (incidents or articles or r["changes"])
            body = [
                h("p", {"cls": "kicker"}, "Day record"),
                h("h1", {}, long_date(day)),
                self.figure(counted, f"{plural(counted, 'death')} counted.",
                            self.day_sentence(day, articles)),
                h("p", {"cls": "why-zero"}, self.why_zero(incidents)) if not counted else None,
                self.partial_note() if day < self.complete else None,
                h("p", {"cls": "muted small"}, "Incidents are dated by when they happened, articles by when they were "
                  "published (Pakistan time), so an article from this day can belong to an earlier incident."),
                h("p", {"cls": "muted small"}, "This day may still be incomplete: the latest update ran during or "
                  "before it.") if swept and day >= swept else None,
                h("p", {"cls": "actions"},
                  h("a", {"cls": "button", "href": f"{up}#day-{day}"}, "Open in the interactive record"),
                  h("a", {"cls": "button", "href": f"{up}days/{day}.json"}, "Data for this day (JSON)")),
                h("h2", {}, "Incidents dated this day"),
                h("ol", {"cls": "recent day-incidents"}, [self.incident_row(i, up) for i in incidents]) if incidents
                else h("p", {"cls": "muted"}, f"No incident is dated {nice(day)}."),
                h("h2", {}, "Articles published this day"),
                self.article_groups(day, articles, up) if articles
                else h("p", {"cls": "muted"}, "No articles were published this day."),
                h("h2", {}, "Changes and corrections"),
                h("ul", {"cls": "queue"}, [self.change(c, up) for c in r["changes"]]) if r["changes"]
                else h("p", {"cls": "muted"}, "No figure was revised and no manual correction made for this day."),
                self.discarded(day, r["discarded"], since, up),
                self.stepper((f"../{dates[n - 1]}/", f"\u2190 {nice(dates[n - 1])}") if n else None,
                             (f"../{dates[n + 1]}/", f"{nice(dates[n + 1])} \u2192") if n + 1 < len(dates) else None),
            ]
            summary = f"{plural(counted, 'reported death')} of Pakistani security personnel counted for {long_date(day)}"
            detail = f"{plural(len(incidents), 'incident')}, {plural(len(articles), 'article')} published that day"
            self.page(f"day/{day}/", f"{long_date(day)}: {plural(counted, 'reported death')}",
                      f"{summary}; {detail}. {CAVEAT}.", body,
                      [("Reports", "reports/"), self.month_crumb(day), (nice(day), None)], noindex=empty)

    def partial_note(self, mixed=False):
        """Shown wherever a figure rests on days that were collected afterwards."""
        return h("p", {"cls": "pending-box partial"}, h("strong", {}, "Incomplete record. "),
                 f"{'Days' if mixed else 'News from'} before {nice(self.complete)} {'were' if mixed else 'was'} "
                 "collected months later, when much of it could no longer be found. Treat the count as a minimum; "
                 "the real number is probably much higher.")

    def figure(self, n, strong, rest=""):
        return h("div", {"cls": "day-figure"}, h("p", {"cls": "n mono"}, fmt(n)),
                 h("p", {"cls": "day-sentence"}, h("strong", {}, strong), " ", rest, " ",
                   h("span", {"cls": "notice"}, f"{CAVEAT}.")))

    def day_sentence(self, day, articles):
        if not articles:
            return "No articles were published this day."
        here = elsewhere = 0
        others = set()
        for a in articles:
            found = [i["date"] for i in a["incidents"]]
            if day in found:
                here += 1
            elif found:
                elsewhere += 1
                others.update(found)
        n, none = len(articles), len(articles) - here - elsewhere
        others = sorted(others)
        parts = []
        belong = lambda k: "belongs" if k == 1 else "belong"
        if here:
            parts.append(f"{fmt(here)} {belong(here)} to an incident dated this day")
        if elsewhere:
            dates = [nice(d) for d in others]
            where = (f"an incident on {dates[0]}" if len(dates) == 1
                     else f"incidents on {', '.join(dates[:-1])} and {dates[-1]}" if len(dates) <= 3
                     else f"incidents on {fmt(len(dates))} other dates")
            parts.append(f"{fmt(elsewhere)} {belong(elsewhere)} to {where}")
        if none:
            parts.append(f"{fmt(none)} {'was' if none == 1 else 'were'} not counted")
        return f"{plural(n, 'article')} {'was' if n == 1 else 'were'} published this day: {', '.join(parts)}."

    def why_zero(self, incidents):
        if not incidents:
            return "No incidents are recorded for this day. Reporting may be delayed or incomplete."
        waiting = [i for i in incidents if i["status"] == "pending"]
        if waiting:
            return (f"The count is zero because no incident dated this day is corroborated: "
                    f"{plural(sum(i['toll'] for i in waiting), 'reported death')} in "
                    f"{plural(len(waiting), 'pending incident')} {'was' if len(waiting) == 1 else 'were'} "
                    "not yet corroborated.")
        return "The count is zero because no incident dated this day is corroborated."

    def article_groups(self, day, articles, up):
        groups = {key: (name, note, []) for key, name, note in outcomes()}
        rules = labels("article.js", "RULES")
        for a in articles:
            here = any(i["date"] == day for i in a["incidents"])
            key = "elsewhere" if a["outcome"] == "counted" and not here else a["outcome"]
            groups.setdefault(key, (label({}, key), "", []))[2].append(a)
        out = []
        for name, note, items in groups.values():
            if not items:
                continue
            rows = []
            for a in items:
                detail = " \u00b7 ".join(x for x in (
                    "no figure" if a["toll"] is None else f"reports {plural(a['toll'], 'death')}",
                    label(rules, a["rule"]) if a["rule"] else "") if x)
                links = [[", " if k else " \u00b7 ",
                          h("a", {"href": f"{up}incident/{i['id']}/"}, f"Incident of {nice(i['date'])}")]
                         for k, i in enumerate(a["incidents"])]
                rows.append(h("li", {}, self.article(a, up, [
                    h("div", {"cls": "why-line"}, plain(a["why"]) or "No reason recorded."),
                    h("div", {"cls": "byline"}, detail, links)])))
            out.append(h("div", {"cls": "outcome"},
                         h("h3", {}, name, " ", h("span", {"cls": "n mono"}, fmt(len(items)))),
                         h("p", {"cls": "muted small"}, note) if note else None,
                         h("ul", {"cls": "sources"}, rows)))
        return out

    def issue_link(self, entry):
        n = entry.get("issue")
        return f" (reader report #{n})" if isinstance(n, int) else None

    def change(self, c, up):
        i = self.by_id.get(c["incident_id"])
        return h("li", {}, h("span", {"cls": "kind"}, "Manual" if c["type"] == "manual" else "Revised"), h(
            "div", {}, h("div", {}, plain(c["text"]), self.issue_link(c)), h(
                "div", {"cls": "byline"}, f"{when(c['at'])} \u00b7 " if c["at"] else "",
                [f"{place(i)}, {nice(i['date'])} \u00b7 ",
                 h("a", {"cls": "standalone", "href": f"{up}incident/{i['id']}/"}, "View incident")] if i
                else c["incident_id"])))

    def discarded(self, day, items, since, up):
        if not since:
            title, note = "not logged yet", "Articles that were fetched and not stored are not logged yet."
        elif day < since:
            title = f"logged only since {nice(since)}"
            note = (f"Articles that were fetched and not stored are logged only since {nice(since)}, so this list "
                    "cannot be complete for this day.")
        else:
            title = "none logged"
            note = "Headlines that mention a death and a security force but did not meet the criteria."
        return h("details", {"cls": "disclose"},
                 h("summary", {}, f"Discarded articles ({fmt(len(items)) if items else title})"),
                 h("p", {"cls": "muted small"}, note),
                 h("ul", {"cls": "sources"}, [h("li", {}, self.article(
                     d, up, h("div", {"cls": "why-line"}, plain(d["why"]) or "No reason recorded.")))
                     for d in items]) if items else None)

    # ----- incidents -----

    def incidents_(self):
        for n, i in enumerate(self.incidents):
            before = self.incidents[n - 1] if n else None
            after = self.incidents[n + 1] if n + 1 < len(self.incidents) else None
            self.incident(i, before, after)
        for old, new in self.aliases.items():
            self.redirect(old, new)

    def verdict(self, i, r):
        figure = f"reports {fmt(r['toll'])}" if r["toll"] is not None else "no figure given"
        if r["kind"] == "rollup":
            return "Combined total: not added to the count"
        if i["status"] == "pending":
            return f"Pending, not counted: {figure}"
        if i["status"] == "excluded":
            return f"Excluded from the count: {figure}"
        if r["toll"] == i["toll"]:
            return f"{figure[0].upper()}{figure[1:]} (figure used)"
        return f"Supports: {figure}; the figure used is {fmt(i['toll'])}"

    def sources(self, i, up):
        rules = labels("article.js", "RULES")
        kinds = labels("incidents.js", "KINDS")

        def line(r):
            extra = " \u00b7 syndicated copy" if r.get("syndicated") else ""
            if r["kind"] not in (None, "incident", "rollup"):
                extra += f" \u00b7 {label(kinds, r['kind'])}"
            return self.article(r, up, [
                h("div", {}, self.verdict(i, r), extra),
                h("div", {"cls": "byline"}, label(rules, r["rule"]) if r.get("rule") else "Attachment rule not recorded",
                  " \u00b7 ", h("code", {}, r["id"]))])

        totals = [r for r in i["reports"] if r["kind"] == "rollup"]
        clusters, loose = {}, []
        for r in i["reports"]:
            if r["kind"] == "rollup":
                continue
            if isinstance(r.get("group"), int):
                clusters.setdefault(r["group"], []).append(r)
            else:
                loose.append(r)
        groups = []
        for key in sorted(clusters):
            first, *copies = clusters[key]
            groups.append(h("li", {}, line(first), h(
                "details", {"cls": "copies"},
                h("summary", {}, plural(len(copies), "near-identical copy", "near-identical copies")),
                h("ul", {}, [h("li", {}, line(r)) for r in copies])) if copies else None))
        return [
            h("ul", {"cls": "sources"}, groups) if groups
            else h("p", {"cls": "muted"}, "No articles cover this incident alone."),
            [h("h3", {}, "Articles without a figure of their own"),
             h("ul", {"cls": "sources"}, [h("li", {}, line(r)) for r in loose])] if loose else None,
            [h("h3", {}, "Combined totals that include this incident"),
             h("p", {"cls": "muted small"}, "These add up several events. They support the incident but never add "
                                            "deaths to it."),
             h("ul", {"cls": "sources"}, [h("li", {}, line(r)) for r in totals])] if totals else None,
        ]

    def incident(self, i, before, after):
        up = "../../"
        reports = i["reports"]
        times = sorted(r["published"] for r in reports if r.get("published"))
        outlets = {r["publisher"] for r in reports if r.get("publisher")}
        status = label(labels("util.js", "STATUSES"), i["status"])
        counted = i["status"] == "confirmed"
        basis = {"stated": "stated in reporting",
                 "published": "inferred from publication date"}.get(i["date_basis"], "basis not recorded")
        facts = [("Branch", self.branch(i)), ("Status", status),
                 ("Incident date", [h("a", {"href": f"{up}day/{i['date']}/"}, nice(i["date"])), h("small", {}, basis)]),
                 ("Articles", fmt(len(reports))), ("Separately worded articles", fmt(i["independent_sources"])),
                 ("Outlets", fmt(len(outlets))),
                 ("Range reported", fmt(i["low"]) if i["low"] == i["high"] else f"{fmt(i['low'])} to {fmt(i['high'])}"),
                 ("First article published", when(times[0]) if times else "unknown"),
                 ("Latest article published", when(times[-1]) if times else "unknown")]
        figures = []
        for f in i["figures"]:
            names = [[", " if k else "", h("bdi", {}, p)] for k, p in enumerate(f["publishers"])]
            figures.append(h("li", {}, h("b", {"cls": "mono"}, fmt(f["toll"])),
                             h("div", {}, f"{plural(f['sources'], 'separately worded article')}: ", names)))
        history = []
        by_report = {r["id"]: r for r in reports}
        for x in i["history"]:
            text = (f"Changed from {fmt(x['from'])} to {fmt(x['to'])}. " if x["from"] is not None
                    else f"First recorded as {fmt(x['to'])}. ")
            source = by_report.get(x["report_id"])
            link = source and safe_url(source.get("url"))
            history.append(h("li", {}, h("time", {"cls": "mono", "datetime": x["at"]}, when(x["at"])), h(
                "div", {}, text, plain(x["why"]),
                h("div", {"cls": "byline"}, "Article: ", h("bdi", {}, source["publisher"]), ", ", h(
                    "a", {"href": link, "dir": "auto", "rel": "noopener noreferrer"}, source["title"]
                ) if link else source["title"]) if source else None)))
        actions = labels("incidents.js", "ACTION_NAMES")
        corrections = [h("li", {}, f"{label(actions, o['action'])}"
                                   f"{'' if o['value'] is None else ' (' + str(o['value']) + ')'}: {o['reason'] or ''}"
                                   f"{' (' + when(o['at']) + ')' if o['at'] else ''}", self.issue_link(o))
                       for o in i["overrides"]]
        heading = f"{place(i)}, {nice(i['date'])}"
        strong = (f"{plural(i['toll'], 'reported death')}, corroborated." if counted
                  else f"{plural(i['toll'], 'reported death')}, {status.lower()}: not counted in the total.")
        body = [
            h("p", {"cls": "kicker"}, "Incident record"),
            h("h1", {}, heading),
            h("p", {"cls": "tags"}, self.status(i), " ", self.flags(i)),
            self.figure(i["toll"], strong,
                        "Corroborated means carried by at least two separately worded articles or one major outlet; it "
                        "does not mean independently verified." if counted else ""),
            h("dl", {"cls": "facts"}, [h("div", {}, h("dt", {}, k), h("dd", {}, v)) for k, v in facts]),
            h("p", {"cls": "actions"},
              h("a", {"cls": "button", "href": f"{up}#{i['id']}"}, "Open in the interactive record"),
              h("a", {"cls": "button", "href": f"{up}records/{i['id']}.json"}, "Data for this incident (JSON)")),
            h("h2", {}, "How the count was reached"),
            h("p", {"cls": "why"}, plain(i["basis"]) or "No explanation recorded."),
            [h("h3", {}, "Figures published"), h("ul", {"cls": "figures"}, figures)] if figures else None,
            h("h2", {}, f"Articles ({fmt(len(reports))})"),
            self.sources(i, up),
            h("h2", {}, "History"),
            h("ol", {"cls": "history"}, history) if history else h("p", {"cls": "muted"}, "No figure history recorded."),
            h("h2", {}, "Manual corrections"),
            h("ul", {"cls": "corrections"}, corrections) if corrections
            else h("p", {"cls": "muted"}, "None. This record was assembled automatically."),
            h("p", {"cls": "muted small"}, "Incident ID ", h("code", {}, i["id"]), ". ",
              h("a", {"href": f"{up}#methodology"}, "How articles are matched (methodology)")),
            self.stepper((f"../{before['id']}/", "\u2190 Earlier incident") if before else None,
                         (f"../{after['id']}/", "Later incident \u2192") if after else None),
        ]
        short = i["id"].removeprefix("inc-")
        description = (f"{status}: {plural(i['toll'], 'reported death')} of security personnel ({self.branch(i)}), "
                       f"{place(i)}, {nice(i['date'])}. {plural(len(reports), 'source article')}. {CAVEAT}. "
                       f"Incident {short}.")
        self.page(f"incident/{i['id']}/", f"{heading}: {plural(i['toll'], 'reported death')} (incident {short})",
                  description, body, [("Reports", "reports/"), self.month_crumb(i["date"]),
                                      (nice(i["date"]), f"day/{i['date']}/"), ("Incident", None)])

    def redirect(self, old, new):
        url = f"{self.url}incident/{new}/"
        page = h("html", {"lang": "en"}, h(
            "head", {}, h("meta", {"charset": "utf-8"}),
            h("meta", {"http-equiv": "Content-Security-Policy", "content": CSP}),
            h("meta", {"http-equiv": "refresh", "content": f"0; url=../{new}/"}),
            h("meta", {"name": "viewport", "content": "width=device-width, initial-scale=1"}),
            h("meta", {"name": "robots", "content": "noindex"}),
            h("link", {"rel": "canonical", "href": url}),
            h("title", {}, "This incident has moved | PISS"),
            h("link", {"rel": "stylesheet", "href": f"../../styles.css?v={self.version}"}),
            h("link", {"rel": "stylesheet", "href": f"../../pages.css?v={self.version}"})),
            h("body", {}, h("main", {"cls": "wrap page"},
                            h("h1", {}, "This incident has a new address"),
                            h("p", {}, f"Incident {old} is now recorded as ",
                              h("a", {"href": f"../{new}/"}, new), "."),
                            h("p", {"cls": "muted small"}, f"{NAME}. {IDENTITY} {CAVEAT}."))))
        self.files[f"incident/{old}/index.html"] = f"<!doctype html>\n{page}\n"

    # ----- weekly and monthly summaries -----

    def periods(self, kind):
        """[(slug, first day, last day)] from the start of tracking to today."""
        out = []
        day = date.fromisoformat(self.start)
        today = date.fromisoformat(max(self.today, self.start))
        while True:
            first, last, slug = bounds(kind, day)
            out.append((slug, first.isoformat(), last.isoformat()))
            if last >= today:
                return out
            day = last + timedelta(days=1)

    def within(self, first, last):
        return [i for i in self.incidents if first <= i["date"] <= last]

    def period_name(self, kind, slug, first, last):
        if kind == "month":
            return f"{date.fromisoformat(first):%B %Y}"
        year, week = slug.split("-W")
        return f"Week {int(week)}, {year}"

    def reports(self):
        tables = {}
        for kind in ("month", "week"):
            periods = self.periods(kind)
            rows = []
            for n, (slug, first, last) in enumerate(periods):
                rows.append(self.report(kind, periods, n))
            tables[kind] = rows[::-1]
        self.report_index(tables)

    def report(self, kind, periods, n):
        slug, first, last = periods[n]
        up = "../../"
        name = self.period_name(kind, slug, first, last)
        running = last >= self.today
        covered = max(first, self.start)
        partial = covered < self.complete
        through = min(last, self.today)
        found = self.within(first, last)
        confirmed = [i for i in found if i["status"] == "confirmed"]
        pending = [i for i in found if i["status"] == "pending"]
        total = sum(i["toll"] for i in confirmed)
        span = f"{nice(covered)} to {nice(through)}"
        title = f"{name}{' to date' if running else ''}"

        previous_first, previous_last, _ = bounds(kind, date.fromisoformat(first) - timedelta(days=1))
        before = (previous_first.isoformat(), previous_last.isoformat())
        if running:
            comparison = (f"This {kind} is in progress, so it is not compared with the one before. Figures cover "
                          f"{span} and can change.")
        elif partial:
            comparison = f"Not compared with other {kind}s, because the record is incomplete."
        elif before[0] < self.start:
            comparison = f"No comparison: the record does not cover the whole of the previous {kind}."
        elif before[0] < self.complete:
            comparison = f"No comparison: the record of the previous {kind} is incomplete."
        else:
            was = sum(i["toll"] for i in self.within(*before) if i["status"] == "confirmed")
            difference = (f"{fmt(abs(total - was))} {'more' if total > was else 'fewer'} than" if total != was
                          else "the same number as")
            comparison = (f"This is {difference} in the previous {kind} ({nice(before[0])} to {nice(before[1])}), "
                          f"which recorded {plural(was, 'corroborated reported death')}.")

        def breakdown(heading, key, names):
            deaths, counts = Counter(), Counter()
            for i in confirmed:
                deaths[key(i)] += i["toll"]
                counts[key(i)] += 1
            rows = [h("tr", {}, h("th", {"scope": "row"}, names(k)), h("td", {}, fmt(deaths[k])),
                      h("td", {}, fmt(counts[k]))) for k in sorted(deaths, key=lambda k: (-deaths[k], names(k)))]
            return h("div", {}, h("h2", {}, heading), h("table", {}, h("thead", {}, h("tr", {}, [
                h("th", {"scope": "col"}, x) for x in (heading.removeprefix("By ").capitalize(), "Deaths", "Incidents")
            ])), h("tbody", {}, rows)) if rows else h("p", {"cls": "muted"}, "No corroborated deaths recorded."))

        main = sorted(confirmed, key=lambda i: (-i["toll"], i["date"], i["id"]))[:10]
        revisions = []
        for i in found:
            for x in i["history"]:
                if x["from"] is not None:
                    revisions.append((abs(x["to"] - x["from"]), x["at"], i,
                                      f"Count revised from {fmt(x['from'])} to {fmt(x['to'])}. {plain(x['why'])}", {}))
            actions = labels("incidents.js", "ACTION_NAMES")
            for o in i["overrides"]:
                value = "" if o["value"] is None else f" ({o['value']})"
                revisions.append((10 ** 6, str(o["at"] or ""), i,
                                  f"Manual correction. {label(actions, o['action'])}{value}: {o['reason'] or ''}", o))
        revisions.sort(key=lambda x: (-x[0], x[1], x[2]["id"]))

        def entry(i, text, override=None):
            return h("li", {}, h("a", {"href": f"{up}incident/{i['id']}/"}, f"{place(i)}, {nice(i['date'])}"), h(
                "div", {"cls": "byline"}, text, self.issue_link(override or {})))

        daily = [(d["date"], d["deaths"]) for d in self.data["daily"] if covered <= d["date"] <= through]
        address = f"{self.url}{kind}/{slug}/"
        published = max((day_of(r["published"]) for i in found for r in i["reports"]), default="")
        citation = (f"PISS, {NAME}, {title} ({span}): {plural(total, 'corroborated reported death')} of Pakistani "
                    f"security personnel in {plural(len(confirmed), 'incident')}. {CAVEAT}. "
                    f"{'Incomplete record: treat as a minimum. ' if partial else ''}"
                    f"{'Based on articles published up to ' + nice(published) + '. ' if published else ''}{address}")
        days = [d for d in self.records if first <= d <= last]
        others = []
        for p_slug, p_first, p_last in self.periods("week" if kind == "month" else "month"):
            if p_first <= last and p_last >= first:
                other = "week" if kind == "month" else "month"
                others.append(h("li", {}, h("a", {"href": f"{up}{other}/{p_slug}/"},
                                            self.period_name(other, p_slug, p_first, p_last))))
        neighbour = lambda k, arrow: (f"../{periods[k][0]}/", arrow.format(self.period_name(kind, *periods[k])))
        body = [
            h("p", {"cls": "kicker"}, "Monthly summary" if kind == "month" else "Weekly summary"),
            h("h1", {}, name, " ", h("span", {"cls": "todate"}, "to date") if running else None),
            h("p", {"cls": "standfirst"}, f"{span}, Pakistan time." if kind == "month"
              else f"Monday {nice(first)} to Sunday {nice(last)}, Pakistan time."
                   + (f" Figures cover {span}." if (covered, through) != (first, last) else "")),
            self.partial_note(last >= self.complete) if partial else None,
            self.figure(total, f"{plural(total, 'corroborated reported death')} in "
                               f"{plural(len(confirmed), 'incident')}.", comparison),
            h("p", {"cls": "pending-box"}, f"Not included in the total: "
              f"{plural(sum(i['toll'] for i in pending), 'reported death')} in "
              f"{plural(len(pending), 'incident')} awaiting corroboration." if pending
              else "No reported deaths for this period are pending corroboration."),
            h("figure", {}, h("figcaption", {}, "Corroborated deaths per day"), bar_chart(daily)) if daily else None,
            h("div", {"cls": "pair"},
              breakdown("By branch", lambda i: i["branch"],
                        lambda k: label(labels("util.js", "BRANCHES"), k)),
              breakdown("By region", lambda i: i["province"] or "",
                        lambda k: region(k) or "No province stated")),
            h("h2", {}, "Main incidents"),
            h("p", {"cls": "muted small"}, f"The {len(main)} corroborated incidents with the highest counts, of "
              f"{len(confirmed)}.") if len(confirmed) > len(main) else None,
            h("ol", {"cls": "recent day-incidents"}, [self.incident_row(i, up, True) for i in main]) if main
            else h("p", {"cls": "muted"}, "No corroborated incident is recorded for this period."),
            [h("h2", {}, "Revisions and corrections"),
             h("p", {"cls": "muted small"}, f"The largest 10 of {len(revisions)}.") if len(revisions) > 10 else None,
             h("ul", {"cls": "plain"}, [entry(i, text, o) for _, _, i, text, o in revisions[:10]])] if revisions
            else [h("h2", {}, "Revisions and corrections"),
                  h("p", {"cls": "muted"}, "No count for this period has been revised or corrected.")],
            h("h2", {}, "Pending"),
            h("ul", {"cls": "plain"}, [entry(i, f"{plural(i['toll'], 'reported death')}. {plain(i['basis'])}")
                                       for i in pending]) if pending
            else h("p", {"cls": "muted"}, "Nothing is pending for this period."),
            h("h2", {}, "Day records"),
            h("ul", {"cls": "chips"}, [h("li", {}, h("a", {"href": f"{up}day/{d}/"}, nice(d))) for d in days]),
            h("h2", {}, "Weeks in this month" if kind == "month" else "Month"),
            h("ul", {"cls": "chips"}, others),
            h("h2", {}, "Cite this summary"),
            h("p", {"cls": "cite"}, citation),
            h("p", {"cls": "muted small"}, "Select the line to copy it, and add the date you retrieved it."),
            self.stepper(neighbour(n - 1, "\u2190 {}") if n else None,
                         neighbour(n + 1, "{} \u2192") if n + 1 < len(periods) else None),
        ]
        description = (f"{title} ({span}): {plural(total, 'corroborated reported death')} of Pakistani security "
                       f"personnel in {plural(len(confirmed), 'incident')}. "
                       f"{'Incomplete record. ' if partial else ''}{CAVEAT}.")
        self.page(f"{kind}/{slug}/", f"{title}: {plural(total, 'reported death')}", description, body,
                  [("Reports", "reports/"), (name, None)])
        return (slug, name, span, running, total, len(confirmed), sum(i["toll"] for i in pending),
                partial)

    def report_index(self, tables):
        def table(kind, rows):
            return h("div", {"cls": "scroll-x"}, h("table", {}, h("thead", {}, h("tr", {}, [
                h("th", {"scope": "col"}, x) for x in (kind.capitalize(), "Deaths", "Incidents", "Pending deaths")])),
                h("tbody", {}, [h("tr", {}, h("th", {"scope": "row"},
                                              h("a", {"href": f"../{kind}/{slug}/"}, name),
                                              " (to date)" if running else "",
                                              h("small", {}, span, "; incomplete" if partial else "")),
                                  h("td", {}, f"{fmt(total)}+" if partial else fmt(total)), h("td", {}, fmt(count)), h("td", {}, fmt(pending)))
                                for slug, name, span, running, total, count, pending, partial in rows])))
        body = [
            h("p", {"cls": "kicker"}, "Reports"),
            h("h1", {}, "Weekly and monthly summaries"),
            h("p", {"cls": "standfirst"}, "Factual summaries generated from the record. Weeks run Monday to Sunday and "
              f"all dates are in Pakistan time. {CAVEAT}. Totals count corroborated incidents by the date they "
              "happened."),
            self.partial_note() if self.complete > self.start else None,
            h("h2", {}, "Months"), table("month", tables["month"]),
            h("h2", {}, "Weeks"), table("week", tables["week"]),
            h("h2", {}, "Download the data"),
            h("p", {"cls": "actions"},
              h("a", {"cls": "button", "href": "../incidents.csv", "download": True}, "All incidents (CSV)"),
              [[h("a", {"cls": "button", "href": f"../download/piss-{y}.json", "download": True},
                  f"Everything for {y} (JSON)"),
                h("a", {"cls": "button", "href": f"../download/incidents-{y}.csv", "download": True},
                  f"Incidents of {y} (CSV)")] for y in self.years[::-1]]),
            h("p", {"cls": "muted small"}, "If you reuse the data, state that it counts reported deaths and is not an "
              "official count."),
            h("h2", {}, "Embed"),
            h("p", {}, h("a", {"href": "../embed/"}, "Show the current count or chart on your own page")),
        ]
        self.page("reports/", "Weekly and monthly summaries",
                  f"Weekly and monthly summaries of reported deaths among Pakistan\u2019s security forces. {CAVEAT}.",
                  body, [("Reports", None)], current="reports", kind="website")

    # ----- embeds -----

    def embeds(self):
        version = _version("embed.css", "embed.js", "embed-page.js")
        csp = ("default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; font-src 'self'; "
               "base-uri 'none'; form-action 'none'")
        source = h("p", {"cls": "src"}, "Source: ", h("a", {"href": self.url, "target": "_blank", "rel": "noopener"},
                                                     f"PISS {NAME}"))
        for widget, title in (("counter", "Reported deaths counter"), ("chart", "Reported deaths per day")):
            page = h("html", {"lang": "en"}, h(
                "head", {}, h("meta", {"charset": "utf-8"}),
                h("meta", {"http-equiv": "Content-Security-Policy", "content": csp}),
                h("meta", {"name": "viewport", "content": "width=device-width, initial-scale=1"}),
                h("meta", {"name": "robots", "content": "noindex"}),
                h("meta", {"name": "color-scheme", "content": "light dark"}),
                h("title", {}, f"{title} | PISS"),
                h("link", {"rel": "stylesheet", "href": f"../../embed.css?v={version}"}),
                h("script", {"type": "module", "src": f"../../embed.js?v={version}"})),
                h("body", {"data-widget": widget}, h(
                    "main", {"cls": "card"},
                    h("h1", {"id": "title"}, "Corroborated reported deaths" if widget == "counter"
                      else "Corroborated reported deaths per day"),
                    h("div", {"id": "body", "cls": "body"},
                      h("noscript", {}, h("p", {"cls": "fail"}, "The figures need JavaScript. Open the source below.")),
                      h("p", {"id": "wait", "cls": "wait"}, "Loading\u2026")),
                    h("p", {"cls": "caveat"}, CAVEAT),
                    h("p", {"id": "updated", "cls": "updated"}),
                    source)))
            self.files[f"embed/{widget}/index.html"] = f"<!doctype html>\n{page}\n"

        def snippet(widget, width, height):
            return (f'<iframe src="{self.url}embed/{widget}/" title="PISS: reported deaths, not an official count" '
                    f'width="{width}" height="{height}" style="border:0;max-width:100%" loading="lazy"></iframe>')

        def select(name, text, options):
            return h("label", {}, text, h("select", {"id": name}, [h("option", {"value": v}, t) for v, t in options]))

        previews = []
        for widget, title, width, height in (("counter", "Counter", 360, 200), ("chart", "Daily chart", 600, 320)):
            previews.append(h("section", {"cls": "embed-item", "data-widget": widget},
                              h("h2", {}, title),
                              h("div", {"cls": "preview"}, h("iframe", {
                                  "src": f"{widget}/", "title": f"Preview: {title.lower()}", "width": width,
                                  "height": height})),
                              h("p", {"cls": "muted small"}, "Code to paste into your page:"),
                              h("pre", {"cls": "snippet", "tabindex": "0"}, h("code", {}, snippet(widget, width, height))),
                              h("button", {"type": "button", "cls": "button", "hidden": True}, "Copy code")))
        body = [
            h("p", {"cls": "kicker"}, "Embed"),
            h("h1", {}, "Show the figures on your page"),
            h("p", {"cls": "standfirst"}, "A counter and a chart for an iframe. Both always show the source, "
              f"\u201c{CAVEAT}\u201d and the time of the last update. Please keep them visible."),
            h("div", {"cls": "filters", "id": "options", "hidden": True},
              select("theme", "Theme", [("auto", "Follow the reader\u2019s setting"), ("light", "Light"),
                                        ("dark", "Dark")]),
              select("size", "Size", [("medium", "Medium"), ("small", "Small"), ("large", "Large")]),
              select("days", "Chart range", [("90", "Last 90 days"), ("30", "Last 30 days"), ("all", "All")])),
            previews,
            h("p", {"cls": "muted small"}, "Options go in the address: ", h("code", {}, "?theme=light|dark|auto"), ", ",
              h("code", {}, "size=small|medium|large"), " and, for the chart, ", h("code", {}, "days=30|90|all"),
              ". The frames load only this site\u2019s files and set no cookies."),
        ]
        self.page("embed/", "Embed the counter or chart",
                  f"Embed the count of reported deaths among Pakistan\u2019s security forces on your page. {CAVEAT}.",
                  body, [("Reports", "reports/"), ("Embed", None)], kind="website")
        page = self.files["embed/index.html"]
        page = page.replace(esc(CSP), esc(CSP + "; script-src 'self'; frame-src 'self'"))
        self.files["embed/index.html"] = page.replace(
            "</head>", f'<script type="module" src="../embed-page.js?v={version}"></script></head>')

    # ----- methodology and corrections -----

    def methodology(self):
        text = (ROOT / "METHODOLOGY.md").read_text(encoding="utf-8").partition("\n")[2]  # without its title
        body = [
            h("p", {"cls": "kicker"}, "Methodology"), h("h1", {}, "How this record is compiled"),
            markdown(text),
            h("h2", {"id": "major-outlets"}, "Major outlets"),
            h("p", {}, "One of these is enough to corroborate a figure; for any other outlet, two separately worded "
              "articles are needed."),
            h("ul", {"cls": "chips outlets"}, [h("li", {}, name) for name in sorted(config()["tier1"], key=str.lower)]),
        ]
        self.page("methodology/", "Methodology", f"The rules used to count reported deaths among Pakistan\u2019s "
                  f"security forces. {CAVEAT}.", body, [("Methodology", None)], current="method", kind="website")

    def corrections(self):
        """Every manual correction and every revised count, newest first."""
        found = {}
        for r in self.records.values():
            for c in r["changes"]:  # a change is listed on the day it was made and on the day it is about
                # an article that opened several incidents shows its corrections under each: keep the place it names
                manual = c["type"] == "manual"
                key = (c["at"], "" if manual else str(c["incident_id"]), c["text"])
                district = (self.by_id.get(c["incident_id"]) or {}).get("district")
                if key not in found or (manual and district and f", {district}," in c["text"]):
                    found[key] = c
        ordered = [found[k] for k in sorted(found, reverse=True)]
        listing = lambda kind: [self.change(c, "../") for c in ordered if (c["type"] == "manual") == kind]
        manual, revised = listing(True), listing(False)
        show = lambda items, none: h("ul", {"cls": "queue"}, items) if items else h("p", {"cls": "muted"}, none)
        body = [
            h("p", {"cls": "kicker"}, "Corrections"), h("h1", {}, "Corrections and revisions"),
            h("p", {"cls": "standfirst"}, "Every correction made by a person, with its reason, and every count that "
              "changed because reporting changed."),
            h("h2", {}, f"Manual corrections ({fmt(len(manual))})"), show(manual, "No manual correction has been made."),
            h("h2", {}, f"Revised counts ({fmt(len(revised))})"), show(revised, "No count has been revised."),
        ]
        self.page("corrections/", "Corrections and revisions", "Manual corrections and revised counts in the record of "
                  f"reported deaths among Pakistan\u2019s security forces. {CAVEAT}.", body, [("Corrections", None)],
                  kind="website")

    def sitemap(self):
        urls = [self.url, *sorted(self.listed)]
        return ('<?xml version="1.0" encoding="UTF-8"?>\n'
                '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
                + "".join(f"  <url><loc>{esc(u)}</loc></url>\n" for u in urls) + "</urlset>\n")


def _inline(text):
    """`code` and **bold** in a line of Markdown; everything else is plain text."""
    out = []
    for part in re.split(r"(`[^`]+`|\*\*.+?\*\*)", text):
        if part.startswith("`") and part.endswith("`") and len(part) > 2:
            out.append(h("code", {}, part[1:-1]))
        elif part.startswith("**") and part.endswith("**") and len(part) > 4:
            out.append(h("strong", {}, _inline(part[2:-2])))
        elif part:
            out.append(part)
    return out


def markdown(text):
    """The Markdown that METHODOLOGY.md uses: headings, paragraphs, lists and tables."""
    out = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.strip().splitlines()
        heading = re.fullmatch(r"(#{2,3}) (.+)", lines[0])
        if heading:
            out.append(h(f"h{len(heading[1])}", {}, _inline(heading[2])))
            lines = lines[1:]
        if not lines:
            continue
        if lines[0].startswith("|"):
            head, _, *rows = ([c.strip() for c in line.strip().strip("|").split("|")] for line in lines)
            out.append(h("div", {"cls": "scroll-x"}, h(
                "table", {"cls": "text"}, h("thead", {}, h("tr", {}, [h("th", {"scope": "col"}, _inline(c)) for c in head])),
                h("tbody", {}, [h("tr", {}, [h("td", {}, _inline(c)) for c in row]) for row in rows]))))
        elif all(line.startswith("- ") for line in lines):
            out.append(h("ul", {}, [h("li", {}, _inline(line[2:])) for line in lines]))
        elif all(re.match(r"\d+\. ", line) for line in lines):
            out.append(h("ol", {}, [h("li", {}, _inline(line.partition(". ")[2])) for line in lines]))
        else:
            out.append(h("p", {}, _inline(" ".join(lines))))
    return out


def bounds(kind, day):
    """(first day, last day, slug) of the ISO week or calendar month holding a date."""
    if kind == "week":
        first = day - timedelta(days=day.weekday())
        year, week, _ = day.isocalendar()
        return first, first + timedelta(days=6), f"{year}-W{week:02d}"
    first = day.replace(day=1)
    return first, (first + timedelta(days=32)).replace(day=1) - timedelta(days=1), f"{day:%Y-%m}"


def bar_chart(daily):
    """An inline SVG of deaths per day. daily: [(date, deaths)]."""
    width, height, left, bottom, top = 640, 190, 28, 22, 16
    peak = max((v for _, v in daily), default=0) or 1
    step = next(s for s in (1, 2, 5, 10, 20, 50, 100, 200, 500, 1000, 10 ** 9) if s * 4 >= peak)
    ceiling = -(-peak // step) * step
    plot = height - top - bottom
    # a short period keeps bars of a sensible width instead of stretching a few across the chart
    slot = min((width - left - 24) / len(daily), 60)  # room for the last date label
    y = lambda v: top + plot * (1 - v / ceiling)
    n = lambda v: f"{v:.1f}".removesuffix(".0")
    marks = []
    for v in range(0, ceiling + 1, step):
        marks += [h("line", {"cls": "grid" if v else "axis", "x1": left, "x2": width, "y1": n(y(v)), "y2": n(y(v))}),
                  h("text", {"x": left - 6, "y": n(y(v) + 4), "text-anchor": "end"}, v)]
    every = max(1, -(-len(daily) // 6))  if len(daily) > 7 else 1
    for k, (day, value) in enumerate(daily):
        x = left + slot * k
        if value:
            marks.append(h("rect", {"cls": "bar", "x": n(x + slot * .12), "y": n(y(value)), "width": n(slot * .76),
                                    "height": n(y(0) - y(value))}, h("title", {}, f"{nice(day)}: {value}")))
            if len(daily) <= 7:
                marks.append(h("text", {"cls": "mark", "x": n(x + slot / 2), "y": n(y(value) - 4),
                                        "text-anchor": "middle"}, value))
        if k % every == 0:
            d = date.fromisoformat(day)
            marks.append(h("text", {"x": n(x + slot / 2), "y": height - 6, "text-anchor": "middle"},
                           f"{d.day} {month_name(d)}"))
    described = "; ".join(f"{nice(d)}: {v}" for d, v in daily if v) or "no deaths counted"
    return h("svg", {"cls": "spark", "viewBox": f"0 0 {width} {height}", "role": "img",
                     "aria-label": f"Corroborated deaths per day. {described}."}, marks)


def _version(*names):
    digest = hashlib.sha256()
    for name in names:
        path = SOURCE / name
        if path.is_file():
            digest.update(re.sub(r"\?v=[0-9a-f]+", "", path.read_text(encoding="utf-8")).encode())
    return digest.hexdigest()[:8]


def static_logo(docs):
    """The wordmark without its animation, for the static pages."""
    out = {}
    source = SOURCE / "logo.svg"
    if source.is_file():
        still = re.sub(r"<style>.*?</style>", "", source.read_text(encoding="utf-8"), flags=re.S)
        out["logo-static.svg"] = still
        out["logo-static-dark.svg"] = still.replace('fill="#254e78"', 'fill="#8fbbe6"')
    return out


def site(data, records, docs, aliases):
    """{path under docs: text} for every generated page, the sitemap and the still logo."""
    s = Site(data, records, docs, aliases)
    s.reports()  # first, so that other pages know which months have a summary
    s.days()
    s.incidents_()
    s.embeds()
    s.methodology()
    s.corrections()
    return {**s.files, **static_logo(docs), "sitemap.xml": s.sitemap()}


def sync(docs, files):
    """Write the files whose content changed, and remove generated files that no longer apply."""
    for name, text in files.items():
        path = docs / name
        raw = text.encode("utf-8", "replace")
        if not path.exists() or path.read_bytes() != raw:
            write_atomic(path, raw.decode("utf-8"))
    for folder, pattern in MANAGED.items():
        root = docs / folder
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*"), key=lambda p: len(p.parts), reverse=True):
            if path.is_file() and re.fullmatch(pattern, path.name) and path.relative_to(docs).as_posix() not in files:
                path.unlink()
            elif path.is_dir() and not any(path.iterdir()):
                path.rmdir()
