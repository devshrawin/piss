"""Backfill a past period from Google News date windows. Resumable and polite.

    python -m pipeline.backfill fetch  --state DIR --since 2026-01-01 --until 2026-11-30
    python -m pipeline.backfill ingest --state DIR
    python -m pipeline.backfill links  --state DIR
    python -m pipeline.backfill dates  --state DIR

Everything downloaded is kept in DIR (outside the repository), so a stopped run carries on where it left off and
the rules can be re-applied without fetching again. A source that refuses or rate limits is backed off from and,
if it keeps refusing, left alone: nothing here works around a block."""
import argparse
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote_plus

import requests

from . import dates, fetch, links
from .common import config, iso, parse_iso, pkt_date, read_jsonl, write_atomic, write_jsonl
from .resolve import resolve

BASE = "https://news.google.com/rss/search?hl=en-PK&gl=PK&ceid=PK:en&q="
CAP = 100          # Google returns at most this many items for one search
WINDOW = 4         # days; a window that reaches the cap is halved, down to one day
WORKERS = 3
PAUSE = 0.6        # seconds each worker waits between requests
BACKOFF = (30, 90, 240)
GIVE_UP = 10       # consecutive failed searches that end the run


def url_for(query, first, days):
    return BASE + quote_plus(f"{query} after:{first} before:{first + timedelta(days=days)}")


def _append(path, row):
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False, sort_keys=True) + "\n")


def windows(since, until, size=WINDOW):
    day = since
    while day <= until:
        yield day, min(size, (until - day).days + 1)
        day += timedelta(days=size)


def fetch_windows(state, since, until, log=print, get=None, pause=PAUSE, window=WINDOW, queries=None):
    """Download every query for every window into state/windows.jsonl. Returns False if it had to stop."""
    state.mkdir(parents=True, exist_ok=True)
    path = state / "windows.jsonl"
    done = {(r["query"], r["first"], r["days"]): r for r in read_jsonl(path)}
    todo = [(q, first, days) for first, days in windows(since, until, window)
            for q in queries or config()["google_queries"]]
    stop, lock = threading.Event(), threading.Lock()
    failures = [0]
    get = get or (lambda url: fetch.parse_feed(fetch.get(url, tries=1)))

    def one(job):
        query, first, days = job
        key = (query, first.isoformat(), days)
        row = done.get(key)
        if row is None:
            found = None
            for wait in (0, *BACKOFF):
                if stop.wait(wait):
                    return []
                try:
                    found = get(url_for(query, first, days))
                    break
                except (requests.RequestException, ValueError) as e:
                    code = getattr(getattr(e, "response", None), "status_code", None)
                    log(f"retry {key}: {code or type(e).__name__}")
            with lock:
                failures[0] = 0 if found is not None else failures[0] + 1
                if found is None:
                    log(f"FAILED {key}")
                    if failures[0] >= GIVE_UP:
                        stop.set()
                    return []
                row = {"query": query, "first": key[1], "days": days, "count": len(found),
                       "items": [{k: a[k] for k in ("url", "title", "publisher", "published")} for a in found]}
                _append(path, row)
                done[key] = row
            stop.wait(pause)
        if row["count"] >= CAP and days > 1:
            half = days // 2
            return [(query, first, half), (query, first + timedelta(days=half), days - half)]
        return []

    level = 0
    while todo and not stop.is_set():
        log(f"level {level}: {len(todo)} searches")
        with ThreadPoolExecutor(WORKERS) as pool:
            more = []
            for n, halves in enumerate(pool.map(one, todo), 1):
                more += halves
                if n % 100 == 0:
                    log(f"  {n}/{len(todo)}")
        todo, level = more, level + 1
    capped = sorted((r["first"], r["query"]) for r in done.values() if r["count"] >= CAP and r["days"] == 1)
    for first, query in capped:
        log(f"still capped at one day: {first} {query!r}")
    log("STOPPED: too many consecutive failures" if stop.is_set() else "fetch complete")
    return not stop.is_set()


# ---------------------------------------------------------------- from downloads to reports

def _load():
    from . import cli
    return cli, read_jsonl(cli.paths()["reports"])


def cached_articles(state, since, until):
    """Every article downloaded for the period, once each."""
    found = [{**item, "body": "", "source": "google"}
             for row in read_jsonl(state / "windows.jsonl") for item in row["items"]]
    return fetch.dedupe([a for a in found if since <= pkt_date(a["published"]) <= until])


def ingest(state, since, until, log=print, now=None):
    """Read the downloaded articles with the current rules. Running it again after a rule change rebuilds the
    backfilled reports from the downloads and keeps the links and dates already looked up."""
    cli, reports = _load()
    now = now or datetime.now(timezone.utc)
    mark = state / "first_seen.txt"
    if not mark.exists():
        write_atomic(mark, iso(now))
    stamp = mark.read_text(encoding="utf-8").strip()
    old = {r["id"]: r for r in reports if r["first_seen"] == stamp}
    reports = [r for r in reports if r["first_seen"] != stamp]
    articles = cached_articles(state, since, until)
    rejected = []
    added = cli.ingest(reports, articles, parse_iso(stamp), rejected)
    for r in added:
        for field in ("direct_url", "link_tries", "article_date", "date_doubt", "date_checked"):
            if field in old.get(r["id"], {}):
                r[field] = old[r["id"]][field]
        dates.apply(r, r)
    stored = {r["url"] for r in reports}
    period = lambda d: since <= pkt_date(d["published"]) <= until
    log_rows = [d for d in read_jsonl(cli.paths()["discarded"]) if not period(d)]
    write_jsonl(cli.paths()["discarded"], cli.cap_discarded(
        log_rows + [d for d in rejected if d["url"] not in stored]))
    write_jsonl(cli.paths()["reports"], reports)
    log(f"{len(articles)} articles, {len(added)} reports, {len(rejected)} rejected with a death and force word")
    return len(articles), len(added)


def wanted(reports, per_incident):
    """Report ids that incidents rest on: up to `per_incident` each (major outlets and the counted figure first),
    or all of them when None."""
    cli, _ = _load()
    incidents, _ = resolve(reports, cli.load_overrides())
    tier1 = set(config()["tier1"])
    ids = set()
    for inc in incidents:
        ranked = sorted(inc["reports"], key=lambda x: (x["toll"] != inc["toll"], x["publisher"] not in tier1,
                                                       x["published"], x["id"]))
        ids |= {x["id"] for x in ranked[:per_incident]}
    return ids


def resolve_batches(log=print, batch=60, per_incident=4, limit=None, pause=5, waits=(120, 300, 900)):
    """Publisher links for the articles incidents rest on, a batch at a time, saved after each one."""
    cli, reports = _load()
    ids = wanted(reports, per_incident)
    chosen = [r for r in reports if r["id"] in ids]
    stalled = done = 0
    while limit is None or done < limit:
        tried, found = links.resolve_links(chosen, budget=batch)
        write_jsonl(cli.paths()["reports"], reports)
        done += tried
        left = sum(not r["direct_url"] and r["link_tries"] < links.MAX_TRIES for r in chosen)
        log(f"tried {tried}, found {found}, still to do {left} of {len(chosen)}")
        if not left:
            break
        if found < max(1, tried // 4) or tried < min(batch, left):  # refused, or mostly failing
            if stalled >= len(waits):
                log("STOPPED: link lookups keep failing; the rest keep the Google link")
                return False
            log(f"backing off {waits[stalled]}s")
            time.sleep(waits[stalled])
            stalled += 1
        else:
            stalled = 0
            time.sleep(pause)
    return True


def check_dates(log=print, batch=80, per_incident=4):
    """Compare listed and real publication dates for the articles incidents rest on."""
    cli, reports = _load()
    while True:
        ids = wanted(reports, per_incident)
        todo = [r for r in reports if r["id"] in ids and r.get("direct_url") and not r.get("date_checked")]
        if not todo:
            return
        changed = dates.check(todo, lambda url: fetch.get(url, tries=1), budget=batch)
        write_jsonl(cli.paths()["reports"], reports)
        log(f"checked {min(batch, len(todo))}, corrected or doubtful {changed}, left {max(0, len(todo) - batch)}")


def record_run(fetched, added, since, until, failed):
    """One entry in runs.jsonl, marked as a backfill. It goes before the latest update so that it never counts
    as a fresh update."""
    cli, _ = _load()
    path = cli.paths()["runs"]
    runs = [r for r in read_jsonl(path) if not r.get("backfill")]
    run = {"at": iso(datetime.now(timezone.utc)), "ok": True, "backfill": True, "fetched": fetched,
           "new_reports": added, "failed_sources": failed, "since": since.isoformat(), "until": until.isoformat()}
    write_jsonl(path, [*runs[:-1], run, *runs[-1:]] if runs else [run])


def coverage_gaps(state, since, until):
    """Days for which a search never came back."""
    have = {}
    for row in read_jsonl(state / "windows.jsonl"):
        first = date.fromisoformat(row["first"])
        for n in range(row["days"]):
            have.setdefault(first + timedelta(days=n), set()).add(row["query"])
    every = set(config()["google_queries"])
    return [f"{day}: {len(every - have.get(day, set()))} searches missing"
            for n in range((until - since).days + 1)
            if every - have.get(day := since + timedelta(days=n), set())]


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pipeline.backfill")
    parser.add_argument("stage", choices=("fetch", "ingest", "links", "dates"))
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--since", type=date.fromisoformat)
    parser.add_argument("--until", type=date.fromisoformat)
    parser.add_argument("--window", type=int, default=WINDOW, help="fetch: days per search; searches for past "
                        "dates return far fewer than 100 items, so a second pass with 1 finds more")
    parser.add_argument("--extra", action="store_true", help="fetch: run config's backfill_queries instead")
    parser.add_argument("--limit", type=int, help="links: stop after about this many lookups")
    args = parser.parse_args(argv)
    log = lambda m: print(time.strftime("%H:%M:%S"), m, flush=True)
    if args.stage in ("fetch", "ingest") and not (args.since and args.until):
        parser.error("--since and --until are needed")
    if args.stage == "fetch":
        return 0 if fetch_windows(args.state, args.since, args.until, log,
                                  window=args.window,
                                  queries=config()["backfill_queries"] if args.extra else None) else 1
    if args.stage == "ingest":
        fetched, added = ingest(args.state, args.since, args.until, log)
        gaps = coverage_gaps(args.state, args.since, args.until)
        record_run(fetched, added, args.since, args.until, gaps[:20])
        return 0
    if args.stage == "links":
        return 0 if resolve_batches(log, limit=args.limit) else 1
    check_dates(log)
    return 0


if __name__ == "__main__":
    sys.exit(main())
