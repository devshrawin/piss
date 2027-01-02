"""python -m pipeline.cli sweep | rebuild | reclassify | correct | check"""
import argparse
import json
import re
import sys
from collections import Counter
from datetime import datetime, timedelta, timezone
from statistics import median

import yaml

from . import aliases, build, dates, days, fetch, icons, links, overrides as corrections
from .common import (ROOT, canonical_publisher, config, digest, iso, norm_title, parse_iso, pkt_date, read_json,
                     read_jsonl, write_atomic, write_jsonl)
from .extract import ABROAD, NOT_PAKISTAN, classify, discard_reason

ACTIONS = corrections.ACTIONS
# exit status of a sweep whose failed or degraded run was recorded: publish the files, then fail the job
RECORDED_FAILURE = 3
MAX_LOOKBACK = 30  # days
DISCARDED_PER_DAY = 40
# discard reasons that a headline read on its own must never overturn; older logs used the second pair
NEVER_PROMOTE = (NOT_PAKISTAN, ABROAD, "The story does not appear to be about Pakistan.",
                 "It is about strikes or attacks outside Pakistan.")
FIELDS = ("kind", "toll", "branch", "district", "province", "date", "date_basis", "funeral", "excerpt", "why")


def paths():
    return {"reports": ROOT / "data/reports.jsonl", "overrides": ROOT / "data/overrides.yaml",
            "runs": ROOT / "data/runs.jsonl", "docs": ROOT / "docs",
            "publishers": ROOT / "data/publishers.json", "discarded": ROOT / "data/discarded.jsonl"}


def read_overrides():
    path = paths()["overrides"]
    return path.read_text(encoding="utf-8") if path.exists() else ""


def load_overrides():
    """Every entry in the file, including bad ones: resolve() checks them and reports what it cannot apply."""
    entries, problems = corrections.parse(read_overrides())
    return entries + [o for o, _ in problems]


def rebuild(reports, runs, now=None):
    overrides, discarded = load_overrides(), read_jsonl(paths()["discarded"])
    data = build.build(reports, overrides, runs, now or datetime.now(timezone.utc),
                       read_json(paths()["publishers"], {}), discarded)
    records = days.day_records(data, reports, overrides, discarded)
    for item in data["review"]:
        if item["type"] == "override_problem":
            print(f"::error::Correction not applied: {item['title']}: {item['why']}", file=sys.stderr)
    build.write(data, paths()["docs"], records)
    aliases.record(paths()["reports"].parent, data["incidents"])
    return data


def read_claim(title, body, published, publisher):
    """Classify, then again from the stored excerpt so that reclassify reproduces the result."""
    first = classify(title, body, published, publisher)
    if not first:
        return None
    return classify(title, first["excerpt"], published, publisher) or first


def _supersede(report, now, new_title):
    report["superseded"] = (f"on {pkt_date(iso(now)):%d %b %Y} the publisher's article at this address changed; "
                            f"its headline now reads \u201c{new_title}\u201d.")


def ingest(reports, articles, now, discarded=None):
    """Append reports for unseen articles and for articles whose headline or figure changed. A newer version of
    an address supersedes the older one, even if it no longer reports a death; the old one stays on record."""
    by_url, by_title, ids = {}, {}, {r["id"]: r for r in reports}
    for r in reports:
        if not r.get("superseded"):
            by_url[r["url"]] = r
        by_title[(r["publisher"], norm_title(r["title"]))] = r
    added = []
    for a in articles:
        claim = read_claim(a["title"], a["body"], a["published"], a["publisher"])
        key = (a["publisher"], norm_title(a["title"]))
        prior = by_url.get(a["url"])
        changed = bool(prior) and norm_title(prior["title"]) != key[1]
        if not claim:
            why = discarded is not None and discard_reason(a["title"], a["body"], a["published"], a["publisher"])
            if why and a["url"] not in by_url:
                discarded.append({"id": "d-" + digest(a["url"], 10), **{k: a[k] for k in (
                    "title", "publisher", "url", "published")}, "why": why})
            if changed:
                _supersede(prior, now, a["title"])
                del by_url[a["url"]]
            continue
        rid = "r-" + digest(f"{a['url']}|{key[1]}|{claim['toll']}", 10)
        if rid in ids and ids[rid].get("superseded"):  # the page changed back
            del ids[rid]["superseded"]
            if prior:
                _supersede(prior, now, a["title"])
            by_url[a["url"]] = ids[rid]
            continue
        if prior:
            if not changed and claim["toll"] in (None, prior["toll"]):
                continue
        else:
            prior = by_title.get(key)
            # the same headline again within days is the same article; weeks later it is a new event
            if prior and abs(parse_iso(a["published"]) - parse_iso(prior["published"])) <= timedelta(days=3):
                if a["source"] == "google" or claim["toll"] in (None, prior["toll"]):
                    continue
            prior = None
        if rid in ids:
            continue
        published = a["published"]
        if prior:  # an edited page is still about the day it was first published
            published = prior["published"]
            claim = read_claim(a["title"], a["body"], published, a["publisher"]) or claim
            _supersede(prior, now, a["title"])
        report = {"id": rid, "url": a["url"], "publisher": a["publisher"], "title": a["title"],
                  "published": published, "first_seen": iso(now), "source": a["source"],
                  "direct_url": None, "link_tries": 0, **{f: claim[f] for f in FIELDS}}
        reports.append(report)
        added.append(report)
        ids[rid] = report
        by_url[a["url"]] = by_title[key] = report
    return added


def wants_body(a, known_urls):
    return (a["source"] == "feed" and len(a["body"]) < 300 and a["url"] not in known_urls
            and re.search(r"kill|dead|martyr|attack|blast|ambush|clash|funeral|shot", a["title"], re.I)
            and re.search(r"soldier|troop|police|cop\b|constable|security|army|FC\b|levies|rangers|major|captain|"
                          r"militant|terror", a["title"], re.I))


def cap_discarded(rows, per_day=DISCARDED_PER_DAY):
    """At most `per_day` entries for each publication day, so a year of news cannot swell the log. Entries that a
    better rule could still read are kept before those rejected as foreign; order is otherwise kept."""
    kept, count = set(), Counter()
    for d in sorted(rows, key=lambda d: (d["why"] in NEVER_PROMOTE, d["published"], d["url"])):
        day = pkt_date(d["published"])
        if count[day] < per_day:
            count[day] += 1
            kept.add(d["url"])
    return [d for d in rows if d["url"] in kept]


def record_discarded(found):
    """Append to the log of rejected articles, one entry per URL."""
    rows = read_jsonl(paths()["discarded"])
    seen = {d["url"] for d in rows}
    new = [d for d in found if not (d["url"] in seen or seen.add(d["url"]))]
    if new:
        write_jsonl(paths()["discarded"], cap_discarded(rows + new))


def promote_discarded(reports, now):
    """Add logged articles the current rules can read, and drop them from the log. The log keeps no body text,
    so they are read from the headline alone."""
    rows = read_jsonl(paths()["discarded"])
    readable = [d for d in rows if d["why"] not in NEVER_PROMOTE
                and read_claim(d["title"], "", d["published"], d["publisher"])]
    if not readable:
        return []
    added = ingest(reports, [{**{k: d[k] for k in ("title", "publisher", "url", "published")}, "body": "",
                              "source": "google" if links.is_google_news(d["url"]) else "feed"}
                             for d in sorted(readable, key=lambda d: (d["published"], d["url"]))], now)
    gone = {d["url"] for d in readable} | {r["url"] for r in reports}
    write_jsonl(paths()["discarded"], [d for d in rows if d["url"] not in gone])
    return added


def update_icons(reports, now):
    register = read_json(paths()["publishers"], {})
    try:
        icons.update_publishers(register, reports, paths()["docs"], pkt_date(iso(now)).isoformat())
        write_atomic(paths()["publishers"],
                     json.dumps(register, ensure_ascii=False, indent=1, sort_keys=True) + "\n")
    except Exception as e:
        print(f"warning: icon update failed ({type(e).__name__})", file=sys.stderr)


def lookback_days(good, now):
    """Reach back to the last successful update, with a margin, so that an outage leaves no gap."""
    if not good:
        return config()["lookback_days"]
    gap = (now - parse_iso(good[-1]["at"])) / timedelta(days=1)
    return min(MAX_LOOKBACK, max(config()["lookback_days"], int(gap) + 2))


def degraded(articles, failed, good, backfill):
    """Why an update that did return articles still cannot be called successful, or None."""
    sources = len(config()["feeds"]) + len(config()["google_queries"])
    if len(failed) * 3 > sources:
        return f"{len(failed)} of {sources} sources failed."
    recent = [r["fetched"] for r in good[-10:] if r.get("fetched")]
    if not backfill and len(recent) >= 3 and len(articles) < median(recent) / 4:
        return f"Only {len(articles)} articles arrived, far fewer than usual."
    return None


def record_run(runs, now, fetched, added, failed, reason=None):
    run = {"at": iso(now), "ok": reason is None, "fetched": fetched, "new_reports": added, "failed_sources": failed}
    if reason:
        run["reason"] = reason
    runs = (runs + [run])[-200:]
    write_jsonl(paths()["runs"], runs)
    return runs


def sweep(args, now=None):
    now = now or datetime.now(timezone.utc)
    reports, runs = read_jsonl(paths()["reports"]), read_jsonl(paths()["runs"])
    # failed, degraded and backfill runs never reset the freshness clock
    good = [r for r in runs if r["ok"] and not r.get("backfill")]
    if args.if_stale and good and now - parse_iso(good[-1]["at"]) < timedelta(hours=args.if_stale):
        print("data is fresh; nothing to do")
        return 0
    days_back = lookback_days(good, now)
    articles, failed, ok = fetch.sweep_sources(args.since, args.until, days_back)
    for f in failed:
        print("failed:", f, file=sys.stderr)
    if not ok:  # keep the previous data and record only that the update failed
        runs = record_run(runs, now, len(articles), 0, failed, "Too few articles arrived or most searches failed.")
        rebuild(reports, runs, now)
        print("error: the update failed; previous data kept", file=sys.stderr)
        return RECORDED_FAILURE
    reason = degraded(articles, failed, good, bool(args.since))
    fetched = len(articles)
    first = args.since or (pkt_date(iso(now)) - timedelta(days=days_back)).isoformat()
    first = max(first, str(config()["tracking_start"]))
    articles = [a for a in articles if first <= pkt_date(a["published"]).isoformat() <= (args.until or "9999")]
    known = {r["url"] for r in reports}
    thin = [a for a in articles if wants_body(a, known)]
    fetch.fetch_bodies(sorted(thin, key=lambda a: a["published"], reverse=True)[: config()["article_budget"]])
    rejected = []
    added = ingest(reports, articles, now, rejected)
    record_discarded([d for d in rejected if d["url"] not in {r["url"] for r in reports}])
    added += promote_discarded(reports, now)
    try:
        links.resolve_links(reports)
        dates.check(reports, lambda url: fetch.get(url, tries=1))
    except Exception as e:  # links and icons are extras; they never stop the numbers being published
        print(f"warning: link lookups failed ({type(e).__name__})", file=sys.stderr)
    update_icons(reports, now)
    write_jsonl(paths()["reports"], reports)
    runs = record_run(runs, now, fetched, len(added), failed, reason)
    data = rebuild(reports, runs, now)
    print(f"fetched {fetched}, new reports {len(added)}, failed sources {len(failed)}, "
          f"confirmed {data['totals']['confirmed']}, pending {data['totals']['pending_deaths']}")
    if reason:
        print("error: degraded update:", reason, file=sys.stderr)
        return RECORDED_FAILURE
    return 0


def reclassify():
    reports = read_jsonl(paths()["reports"])
    changed = 0
    for r in reports:
        name = canonical_publisher(r["publisher"])
        changed += name != r["publisher"]
        r["publisher"] = name
        claim = classify(r["title"], r.get("excerpt", ""), r["published"], r["publisher"])
        new = {f: dates.apply(claim, r)[f] for f in FIELDS} if claim else {"kind": "none", "toll": None}
        if claim:
            new["excerpt"] = r.get("excerpt", "")
        changed += any(r.get(k) != v for k, v in new.items())
        r.update(new)
    write_jsonl(paths()["reports"], reports)
    rebuild(reports, read_jsonl(paths()["runs"]))
    print(f"reclassified {len(reports)} reports, {changed} changed")
    return 0


def correct(args):
    """Check a correction against the data it would produce, and only then write it."""
    reports, runs = read_jsonl(paths()["reports"]), read_jsonl(paths()["runs"])
    text = read_overrides()
    existing = load_overrides()
    now = datetime.now(timezone.utc)
    before = build.build(reports, existing, runs, now)
    incidents = {i["id"]: i for i in before["incidents"]}
    by_report = {r["id"] for r in reports}
    action, target, value = args.action, args.id.strip(), (args.value or "").strip()

    def need(ok, message):
        if not ok:
            sys.exit("error: " + message)

    merges = {str(o.get("id")): str(o.get("value")) for o in existing
              if isinstance(o, dict) and o.get("action") == "merge"}

    def current(ident):
        """Follow earlier merges, so that A into B still works after B went into C."""
        seen = set()
        while ident not in incidents and ident in merges and ident not in seen:
            seen.add(ident)
            ident = merges[ident]
        return ident

    entry = {"action": action, "id": target, "value": value or None, "reason": args.reason.strip(), "at": iso(now)}
    if args.issue is not None:  # the reader report behind this correction
        entry["issue"] = args.issue
    same = ("action", "id", "value", "reason")
    if any(isinstance(o, dict) and all(str(o.get(k) or "") == str(entry[k] or "") for k in same) for o in existing):
        rebuild(reports, runs)
        print(f"already recorded: {action} on {target}")
        return 0
    try:
        checked = corrections.check(entry, pkt_date(iso(now)))
    except ValueError as e:
        need(False, str(e))
    entry["value"] = checked.get("value")
    members = lambda ident: sorted(r["id"] for r in incidents[ident]["reports"])
    if action in corrections.REPORT_ACTIONS:
        need(target in by_report, f"unknown article id {target}")
        if action == "assign_report" and value != "new":
            entry["value"] = current(value)
            need(entry["value"] in incidents, "value must be an incident id or 'new'")
            entry["target_reports"] = members(entry["value"])
    else:
        entry["id"] = current(target)
        need(entry["id"] in incidents, f"unknown incident id {target}")
        entry["reports"] = members(entry["id"])
        if action == "merge":
            entry["value"] = current(value)
            need(entry["value"] in incidents and entry["value"] != entry["id"], "value must be another incident id")
            entry["target_reports"] = members(entry["value"])

    try:
        after = build.build(reports, existing + [entry], runs, now)
        days.day_records(after, reports, existing + [entry])
    except AssertionError as e:
        need(False, f"the correction would leave inconsistent data ({e}); nothing was written")
    problems = lambda data: {(x["title"], x["why"]) for x in data["review"] if x["type"] == "override_problem"}
    new = problems(after) - problems(before)
    need(not new, "; ".join(f"{t}: {w}" for t, w in sorted(new)) + " Nothing was written.")
    if action in ("create", "assign_report"):
        holding = lambda data: {i["id"] for i in data["incidents"] if any(x["id"] == target for x in i["reports"])}
        need(holding(after) - holding(before) if action == "create" else holding(after),
             "the article would not belong to any incident (is it dated before tracking began, or rejected?)")

    # append, so that hand-written comments and entries stay exactly as they are
    body = yaml.safe_dump([entry], sort_keys=False, allow_unicode=True)
    kept = [line for line in text.splitlines() if line.strip() and not line.startswith("#")]
    if kept in ([], ["[]"]):
        text = corrections.HEADER + body
    else:
        text = text.rstrip("\n") + "\n" + body
    need(entry in corrections.parse(text)[0], "overrides.yaml is not a list of entries; fix the file first")
    write_atomic(paths()["overrides"], text)
    data = rebuild(reports, runs)
    print(f"recorded {action} on {entry['id']}; confirmed total is now {data['totals']['confirmed']}")
    if action == "create":
        new_ids = sorted({i["id"] for i in data["incidents"]} - set(incidents))
        print("new incident:", ", ".join(new_ids))
    return 0


def check():
    """Fail if any correction in overrides.yaml is not being applied. Writes nothing."""
    data = build.build(read_jsonl(paths()["reports"]), load_overrides(), read_jsonl(paths()["runs"]),
                       datetime.now(timezone.utc))
    bad = [x for x in data["review"] if x["type"] == "override_problem"]
    for x in bad:
        print(f"::error::Correction not applied: {x['title']}: {x['why']}")
    return 1 if bad else 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pipeline.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("sweep")
    p.add_argument("--if-stale", type=float, metavar="HOURS")
    p.add_argument("--since")
    p.add_argument("--until")
    sub.add_parser("rebuild")
    sub.add_parser("reclassify")
    sub.add_parser("check")
    p = sub.add_parser("correct")
    p.add_argument("--action", required=True, choices=ACTIONS)
    p.add_argument("--id", required=True)
    p.add_argument("--value")
    p.add_argument("--reason", required=True)
    p.add_argument("--issue", type=int)
    args = parser.parse_args(argv)
    if args.command == "sweep":
        if bool(args.since) != bool(args.until):
            parser.error("--since and --until go together")
        return sweep(args)
    if args.command == "correct":
        return correct(args)
    if args.command == "reclassify":
        return reclassify()
    if args.command == "check":
        return check()
    rebuild(read_jsonl(paths()["reports"]), read_jsonl(paths()["runs"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
