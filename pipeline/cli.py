"""python -m pipeline.cli sweep | rebuild | reclassify | correct"""
import argparse
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone

import yaml

from . import build, days, fetch, icons, links
from .common import (ROOT, config, digest, iso, norm_title, parse_iso, pkt_date, read_json, read_jsonl, write_atomic,
                     write_jsonl)
from .extract import classify, discard_reason

ACTIONS = ("set_toll", "exclude", "include", "merge", "set_date", "set_location", "reject_report",
           "assign_report", "note")
FIELDS = ("kind", "toll", "branch", "district", "province", "date", "date_basis", "funeral", "excerpt", "why")


def paths():
    return {"reports": ROOT / "data/reports.jsonl", "overrides": ROOT / "data/overrides.yaml",
            "runs": ROOT / "data/runs.jsonl", "docs": ROOT / "docs",
            "publishers": ROOT / "data/publishers.json", "discarded": ROOT / "data/discarded.jsonl"}


def load_overrides():
    path = paths()["overrides"]
    loaded = yaml.safe_load(path.read_text(encoding="utf-8")) if path.exists() else None
    return loaded or []


def rebuild(reports, runs, now=None):
    overrides, discarded = load_overrides(), read_jsonl(paths()["discarded"])
    data = build.build(reports, overrides, runs, now or datetime.now(timezone.utc),
                       read_json(paths()["publishers"], {}), discarded)
    records = days.day_records(data, reports, overrides, discarded)
    for item in data["review"]:
        if item["type"] == "override_problem":
            print(f"warning: override {item['title']}: {item['why']}", file=sys.stderr)
    build.write(data, paths()["docs"], records)
    return data


def read_claim(title, body, published, publisher):
    """Classify, then again from the stored excerpt so that reclassify reproduces the result."""
    first = classify(title, body, published, publisher)
    if not first:
        return None
    return classify(title, first["excerpt"], published, publisher) or first


def ingest(reports, articles, now, discarded=None):
    """Append reports for unseen articles and for articles whose headline or figure changed."""
    by_url, by_title, ids = {}, {}, {r["id"] for r in reports}
    for r in reports:
        by_url[r["url"]] = r
        by_title[(r["publisher"], norm_title(r["title"]))] = r
    added = []
    for a in articles:
        claim = read_claim(a["title"], a["body"], a["published"], a["publisher"])
        if not claim:
            why = discarded is not None and discard_reason(a["title"], a["body"], a["published"], a["publisher"])
            if why and a["url"] not in by_url:
                discarded.append({"id": "d-" + digest(a["url"], 10), **{k: a[k] for k in (
                    "title", "publisher", "url", "published")}, "why": why})
            continue
        key = (a["publisher"], norm_title(a["title"]))
        prior = by_url.get(a["url"])
        if prior:
            if norm_title(prior["title"]) == key[1] and claim["toll"] in (None, prior["toll"]):
                continue
        else:
            prior = by_title.get(key)
            # the same headline again within days is the same article; weeks later it is a new event
            if prior and abs(parse_iso(a["published"]) - parse_iso(prior["published"])) <= timedelta(days=3):
                if a["source"] == "google" or claim["toll"] in (None, prior["toll"]):
                    continue
        rid = "r-" + digest(f"{a['url']}|{key[1]}|{claim['toll']}", 10)
        if rid in ids:
            continue
        report = {"id": rid, "url": a["url"], "publisher": a["publisher"], "title": a["title"],
                  "published": a["published"], "first_seen": iso(now), "source": a["source"],
                  "direct_url": None, "link_tries": 0, **{f: claim[f] for f in FIELDS}}
        reports.append(report)
        added.append(report)
        ids.add(rid)
        by_url[a["url"]] = by_title[key] = report
    return added


def wants_body(a, known_urls):
    return (a["source"] == "feed" and len(a["body"]) < 300 and a["url"] not in known_urls
            and re.search(r"kill|dead|martyr|attack|blast|ambush|clash|funeral|shot", a["title"], re.I)
            and re.search(r"soldier|troop|police|cop\b|constable|security|army|FC\b|levies|rangers|major|captain|"
                          r"militant|terror", a["title"], re.I))


def record_discarded(found):
    """Append to the log of rejected articles, one entry per URL."""
    rows = read_jsonl(paths()["discarded"])
    seen = {d["url"] for d in rows}
    new = [d for d in found if not (d["url"] in seen or seen.add(d["url"]))]
    if new:
        write_jsonl(paths()["discarded"], rows + new)


def promote_discarded(reports, now):
    """Add logged articles the current rules can read, and drop them from the log. The log keeps no body text,
    so they are read from the headline alone."""
    rows = read_jsonl(paths()["discarded"])
    readable = [d for d in rows if read_claim(d["title"], "", d["published"], d["publisher"])]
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


def sweep(args, now=None):
    now = now or datetime.now(timezone.utc)
    reports, runs = read_jsonl(paths()["reports"]), read_jsonl(paths()["runs"])
    good = [r for r in runs if r["ok"]]
    if args.if_stale and good and now - parse_iso(good[-1]["at"]) < timedelta(hours=args.if_stale):
        print("data is fresh; nothing to do")
        return 0
    articles, failed, ok = fetch.sweep_sources(args.since, args.until)
    for f in failed:
        print("failed:", f, file=sys.stderr)
    if not ok:
        print("error: every source failed; no data written", file=sys.stderr)
        return 1
    first = args.since or (pkt_date(iso(now)) - timedelta(days=config()["lookback_days"])).isoformat()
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
    except Exception as e:  # links and icons are extras; they never stop the numbers being published
        print(f"warning: link lookups failed ({type(e).__name__})", file=sys.stderr)
    update_icons(reports, now)
    runs = (runs + [{"at": iso(now), "ok": True, "fetched": len(articles), "new_reports": len(added),
                     "failed_sources": failed}])[-200:]
    write_jsonl(paths()["reports"], reports)
    write_jsonl(paths()["runs"], runs)
    data = rebuild(reports, runs, now)
    print(f"fetched {len(articles)}, new reports {len(added)}, failed sources {len(failed)}, "
          f"confirmed {data['totals']['confirmed']}, pending {data['totals']['pending_deaths']}")
    return 0


def reclassify():
    reports = read_jsonl(paths()["reports"])
    changed = 0
    for r in reports:
        claim = classify(r["title"], r.get("excerpt", ""), r["published"], r["publisher"])
        new = {f: claim[f] for f in FIELDS} if claim else {"kind": "none", "toll": None}
        if claim:
            new["excerpt"] = r.get("excerpt", "")
        changed += any(r.get(k) != v for k, v in new.items())
        r.update(new)
    write_jsonl(paths()["reports"], reports)
    rebuild(reports, read_jsonl(paths()["runs"]))
    print(f"reclassified {len(reports)} reports, {changed} changed")
    return 0


def correct(args):
    reports, runs = read_jsonl(paths()["reports"]), read_jsonl(paths()["runs"])
    overrides = load_overrides()
    data = build.build(reports, overrides, runs, datetime.now(timezone.utc))
    incidents, report_ids = {i["id"] for i in data["incidents"]}, {r["id"] for r in reports}
    action, target, value = args.action, args.id.strip(), (args.value or "").strip()

    def need(ok, message):
        if not ok:
            sys.exit("error: " + message)

    need(args.reason.strip(), "a reason is required")
    if action in ("reject_report", "assign_report"):
        need(target in report_ids, f"unknown report id {target}")
    else:
        need(target in incidents, f"unknown incident id {target}")
    if action == "set_toll":
        need(value.isdigit() and 0 < int(value) <= 500, "value must be a whole number from 1 to 500")
        value = int(value)
    elif action == "merge":
        need(value in incidents and value != target, "value must be another incident id")
    elif action == "assign_report":
        need(value in incidents or value == "new", "value must be an incident id or 'new'")
    elif action == "set_date":
        try:
            value = date.fromisoformat(value).isoformat()
        except ValueError:
            need(False, "value must be YYYY-MM-DD")
    elif action == "set_location":
        need(value, 'value must be "District, Province"')
    entry = {"action": action, "id": target, "value": value if value != "" else None, "reason": args.reason.strip(),
             "at": iso(datetime.now(timezone.utc))}
    header = "# Human corrections. Each entry: {action, id, value, reason, at}. See METHODOLOGY.md.\n"
    write_atomic(paths()["overrides"], header + yaml.safe_dump(overrides + [entry], sort_keys=False,
                                                             allow_unicode=True))
    data = rebuild(reports, runs)
    print(f"recorded {action} on {target}; confirmed total is now {data['totals']['confirmed']}")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="pipeline.cli")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("sweep")
    p.add_argument("--if-stale", type=float, metavar="HOURS")
    p.add_argument("--since")
    p.add_argument("--until")
    sub.add_parser("rebuild")
    sub.add_parser("reclassify")
    p = sub.add_parser("correct")
    p.add_argument("--action", required=True, choices=ACTIONS)
    p.add_argument("--id", required=True)
    p.add_argument("--value")
    p.add_argument("--reason", required=True)
    args = parser.parse_args(argv)
    if args.command == "sweep":
        if bool(args.since) != bool(args.until):
            parser.error("--since and --until go together")
        return sweep(args)
    if args.command == "correct":
        return correct(args)
    if args.command == "reclassify":
        return reclassify()
    rebuild(read_jsonl(paths()["reports"]), read_jsonl(paths()["runs"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
