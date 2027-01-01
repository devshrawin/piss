"""Publisher domains and small self-hosted icons. Best effort: a missing icon is never an error."""
import hashlib
import io
import ipaddress
import re
import socket
import time
import unicodedata
import warnings
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

import requests
from PIL import Image

from .common import config, digest
from .links import AGENT, external, host

SIZE = 64
MAX_BYTES = 500_000       # icon download
MAX_PAGE = 1_500_000      # homepage download; the rest is ignored
MAX_PIXELS = 2048 * 2048  # decompression-bomb limit
RETRY_DAYS = 30
WORKERS = 8
SHORTENERS = {"t.co", "bit.ly", "ow.ly", "tinyurl.com", "buff.ly", "lnkd.in", "dlvr.it", "trib.al", "is.gd",
              "ift.tt", "shorturl.at", "rb.gy", "cutt.ly", "fb.me", "youtu.be"}
# default icons of hosting platforms and site builders, by address
GENERIC_URL = re.compile(r"w-logo|/wp-includes/images/|//s[0-9]\.wp\.com/i/(?!.*site_icon)|default[-_]?favicon|"
                         r"favicon[-_]default|//(www\.)?blogger\.com/favicon|parastorage\.com/client/pfavico", re.I)
# pixel hashes (see pixel_hash) of default icons found by looking at what was downloaded
GENERIC_HASHES = {"6ba9d9e7f5f59473",  # a stock Windows/IIS document icon
                  "ff95b7985c4c6f6f",  # the default globe of Google's favicon service
                  "9130ad24054cf92c"}  # the default arrow of DuckDuckGo's
# public favicon services, asked only when the outlet's own site gives nothing; they are told the domain only
SERVICES = ("https://www.google.com/s2/favicons?domain={}&sz=64", "https://icons.duckduckgo.com/ip3/{}.ico")


# ---------------------------------------------------------------- domains

def domain_of(url):
    return re.sub(r"^(www|m|amp)\.(?=.+\.)", "", host(url))


def publisher_hosts(reports):
    """{publisher: host its articles are most often on}; a configured feed is the fallback."""
    seen = {}
    for r in reports:
        url = r.get("direct_url") or r.get("url") or ""
        if external(url) and domain_of(url) not in SHORTENERS:
            seen.setdefault(r["publisher"], Counter())[host(url)] += 1
    for feed in config()["feeds"]:
        seen.setdefault(feed["publisher"], Counter({host(feed["url"]): 0}))
    out = {}
    for publisher, hosts in seen.items():
        domains = Counter()
        for name, n in hosts.items():
            domains[domain_of("//" + name)] += n
        domain = min(domains, key=lambda d: (-domains[d], d))
        out[publisher] = min((h for h in hosts if domain_of("//" + h) == domain), key=lambda h: (-hosts[h], h))
    return out


def _owner(domain):
    """The name part of a domain, so that ca.news.yahoo.com and yahoo.com count as one outlet."""
    labels = domain.split(".")
    if len(labels) > 2 and len(labels[-1]) == 2 and len(labels[-2]) <= 3:
        labels = labels[:-1]
    return labels[-2] if len(labels) > 1 else domain


# ---------------------------------------------------------------- safe downloading

def public_address(name):
    """True only if every address the name resolves to is on the public internet."""
    try:
        found = socket.getaddrinfo(name, 443, type=socket.SOCK_STREAM)
        return bool(found) and all(ipaddress.ip_address(a[4][0].split("%")[0]).is_global for a in found)
    except (OSError, ValueError):
        return False


def fetch(url, limit, truncate=False, deadline=20):
    """(final url, bytes). https only, no private addresses at any redirect step, size and time capped."""
    end = time.monotonic() + deadline
    for _ in range(5):
        parts = urlsplit(url)
        if parts.scheme != "https" or not external_or_google(url) or not public_address(parts.hostname):
            raise ValueError("refused address")
        with requests.get(url, headers={"User-Agent": AGENT}, timeout=(8, 10), stream=True,
                          allow_redirects=False) as response:
            if response.status_code in (301, 302, 303, 307, 308):
                url = urljoin(url, response.headers.get("location", ""))
                continue
            response.raise_for_status()
            body = bytearray()
            for chunk in response.iter_content(16384):
                body += chunk
                if len(body) > limit:
                    if truncate:
                        break
                    raise ValueError("too large")
                if time.monotonic() > end:
                    raise ValueError("too slow")
            return url, bytes(body[:limit])
    raise ValueError("too many redirects")


def external_or_google(url):
    """Icons may sit on Google's static hosts; articles may not."""
    parts = urlsplit(url)
    return (external(url) or url.startswith(tuple(s.split("{}")[0] for s in SERVICES))
            or bool(re.search(r"(^|\.)(googleusercontent|gstatic)\.com$", parts.hostname or "")))


# ---------------------------------------------------------------- choosing and checking an icon

class _Links(HTMLParser):
    def __init__(self):
        super().__init__()
        self.found = []

    def handle_starttag(self, tag, attrs):
        a = {k: v or "" for k, v in attrs}
        rel = a.get("rel", "").lower().split()
        if tag == "link" and a.get("href") and {"icon", "apple-touch-icon", "apple-touch-icon-precomposed"} & set(rel):
            size = max((int(n) for n in re.findall(r"(\d+)x\d+", a.get("sizes", ""))), default=0)
            self.found.append((a["href"].strip(), size or (180 if "apple" in " ".join(rel) else 0),
                               a.get("type", "").lower()))


def candidates(page, base):
    """Icon URLs to try, best first: PNGs of at least 32px, then the other declared ones, then /favicon.ico."""
    parser = _Links()
    parser.feed(page)

    def rank(item):
        href, size, kind = item
        png = kind == "image/png" or urlsplit(href).path.lower().endswith(".png")
        return (not (png and size >= 32), 0 if size >= SIZE else 1, abs(size - 180))

    urls = []
    for href, _, kind in sorted(parser.found, key=rank):
        url = urljoin(base, href)
        url = re.sub(r"^http:", "https:", url)
        if "svg" in kind or urlsplit(url).path.lower().endswith(".svg") or not url.startswith("https://"):
            continue
        urls.append(url)
    return list(dict.fromkeys(urls[:4] + [urljoin(base, "/favicon.ico")]))


def blank(img):
    """Nothing to see: a single colour on a light page and on a dark one."""
    flat = []
    for colour in (255, 0):
        under = Image.new("RGBA", img.size, (colour, colour, colour, 255))
        extrema = Image.alpha_composite(under, img).convert("RGB").getextrema()
        flat.append(all(high - low < 24 for low, high in extrema))
    return all(flat)


def normalise(content):
    """Downloaded bytes -> a fresh 64x64 RGBA image, or None."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            source = Image.open(io.BytesIO(content), formats=["PNG", "ICO", "JPEG", "GIF", "WEBP", "BMP"])
            if source.width * source.height > MAX_PIXELS or max(source.size) < 16:
                return None
            img = source.convert("RGBA")
        if max(img.size) > 8 * min(img.size):
            return None
        scale = SIZE / max(img.size)
        img = img.resize((max(1, round(img.width * scale)), max(1, round(img.height * scale))),
                         Image.Resampling.LANCZOS)
        out = Image.new("RGBA", (SIZE, SIZE), (0, 0, 0, 0))
        out.paste(img, ((SIZE - img.width) // 2, (SIZE - img.height) // 2))
        return None if blank(out) else out
    except Exception:  # hostile or broken image
        return None


def pixel_hash(img):
    return hashlib.sha1(img.convert("RGBA").tobytes()).hexdigest()[:16]


def find_icon(hostname):
    """The outlet's icon as a 64x64 image, or None."""
    names = list(dict.fromkeys([hostname, domain_of("//" + hostname), "www." + domain_of("//" + hostname)]))
    base, page = f"https://{hostname}/", ""
    for name in names:
        try:
            base, body = fetch(f"https://{name}/", MAX_PAGE, truncate=True)
            page = body.decode("utf-8", "replace")
            break
        except Exception:
            continue
    try:
        urls = candidates(page, base)
    except Exception:
        urls = [urljoin(base, "/favicon.ico")]
    for url in urls + [s.format(domain_of("//" + hostname)) for s in SERVICES]:
        try:
            if GENERIC_URL.search(url):
                continue
            final, content = fetch(url, MAX_BYTES)
            img = normalise(content)
            if img and not GENERIC_URL.search(final) and pixel_hash(img) not in GENERIC_HASHES:
                return img
        except Exception:
            continue
    return None


# ---------------------------------------------------------------- the register

def slug(publisher, domain, taken):
    text = unicodedata.normalize("NFKD", publisher).encode("ascii", "ignore").decode().lower()
    name = re.sub(r"[^a-z0-9]+", "-", text).strip("-")[:40] or re.sub(r"[^a-z0-9]+", "-", domain).strip("-")[:40]
    name = name or "pub"
    return f"{name}-{digest(publisher, 6)}" if name in taken else name


def _due(entry, docs, today):
    if entry is None:
        return True
    if entry["icon"]:
        return not (docs / entry["icon"]).is_file()
    return (date.fromisoformat(today) - date.fromisoformat(entry["checked"])).days >= RETRY_DAYS


def _drop_shared(publishers, docs):
    """One icon on the sites of unrelated outlets is a platform's default, not a logo."""
    users = {}
    for name, entry in publishers.items():
        if entry["icon"] and (docs / entry["icon"]).is_file():
            with Image.open(docs / entry["icon"]) as img:
                users.setdefault(pixel_hash(img), []).append(name)
    for names in users.values():
        if len({_owner(publishers[n]["domain"]) for n in names}) > 1:
            for n in names:
                (docs / publishers[n]["icon"]).unlink(missing_ok=True)
                publishers[n]["icon"] = None


def update_publishers(publishers, reports, docs, today, find=None):
    """Add new publishers (and retry old misses) to `publishers`, writing icons under docs/icons."""
    find = find or find_icon
    hosts = publisher_hosts(reports)
    todo = sorted(name for name in hosts if _due(publishers.get(name), docs, today))

    def one(name):
        try:
            return name, find(hosts[name])
        except Exception:
            return name, None

    with ThreadPoolExecutor(WORKERS) as pool:
        results = list(pool.map(one, todo))
    taken = {e["icon"][len("icons/"):-len(".png")] for e in publishers.values() if e["icon"]}
    for name, img in results:
        domain = domain_of("//" + hosts[name])
        icon = None
        if img:
            old = (publishers.get(name) or {}).get("icon")
            stem = old[len("icons/"):-len(".png")] if old else slug(name, domain, taken)
            taken.add(stem)
            icon = f"icons/{stem}.png"
            (docs / "icons").mkdir(parents=True, exist_ok=True)
            img.save(docs / icon, "PNG", optimize=True)
        publishers[name] = {"domain": domain, "icon": icon, "checked": today}
    if todo:
        _drop_shared(publishers, docs)
    return publishers
