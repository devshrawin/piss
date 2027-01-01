"""Turn the resolved dataset into docs/data.json, docs/incidents.csv and docs/days/."""
import csv
import io
import json
import re
from collections import Counter
from datetime import date, timedelta

from .common import config, iso, pkt_date, read_json, write_atomic
from .days import day_records, write_days
from .overrides import load
from .resolve import resolve

IGNORED_KINDS = ("recap", "opinion", "claim", "ambiguous")
CSV_COLUMNS = ["id", "date", "district", "province", "branch", "toll", "low", "high", "status", "flags",
               "independent_sources", "publishers", "urls"]


def build(reports, overrides, runs, now, publishers=None, discarded=()):
    start = date.fromisoformat(str(config()["tracking_start"]))
    incidents, review = resolve(reports, overrides)
    swept = [r for r in runs if r["ok"]]
    last_sweep = swept[-1]["at"] if swept else None
    today = pkt_date(last_sweep or iso(now))
    confirmed = [i for i in incidents if i["status"] == "confirmed"]
    pending = [i for i in incidents if i["status"] == "pending"]
    total = sum(i["toll"] for i in confirmed)

    by_day, count = Counter(), Counter()
    for i in confirmed:
        by_day[i["date"]] += i["toll"]
        count[i["date"]] += 1
    end = max([today, *(date.fromisoformat(d) for d in by_day)])
    daily, running = [], 0
    for n in range((end - start).days + 1):
        day = (start + timedelta(days=n)).isoformat()
        running += by_day[day]
        daily.append({"date": day, "deaths": by_day[day], "cumulative": running, "incidents": count[day]})

    def since(days):
        first = (today - timedelta(days=days - 1)).isoformat()
        return sum(i["toll"] for i in confirmed if i["date"] >= first)

    by_branch = {b: 0 for b in ("military", "paramilitary", "police", "unspecified")}
    by_province = Counter()
    for i in confirmed:
        by_branch[i["branch"]] += i["toll"]
        by_province[i["province"] or "Unknown"] += i["toll"]
    assert total == sum(d["deaths"] for d in daily) == (daily[-1]["cumulative"] if daily else 0)
    assert total == sum(by_branch.values()) == sum(by_province.values())
    known = [date.fromisoformat(i["date"]) for i in incidents] + [pkt_date(r["published"]) for r in reports]
    names = {r["publisher"] for r in reports} | {d["publisher"] for d in discarded}
    register = publishers or {}
    return {
        "publishers": {n: {k: register.get(n, {}).get(k) for k in ("domain", "icon")} for n in sorted(names)},
        "days": {"first": min([start, *known]).isoformat(), "last": max([end, *known]).isoformat()},
        "discard_log_since": min((pkt_date(d["published"]).isoformat() for d in discarded), default=None),
        "generated_at": iso(now), "last_sweep_at": last_sweep, "tracking_start": start.isoformat(),
        "repo": config()["repo"],
        "totals": {"confirmed": total, "today": since(1), "last_7d": since(7), "last_30d": since(30),
                   "incidents": len(confirmed), "pending_deaths": sum(i["toll"] for i in pending),
                   "pending_incidents": len(pending), "low": sum(i["low"] for i in confirmed),
                   "high": sum(i["high"] for i in confirmed)},
        "by_branch": by_branch, "by_province": dict(sorted(by_province.items())), "daily": daily,
        "incidents": incidents, "review": review,
        "ignored": {k: sum(r.get("kind") == k for r in reports) for k in IGNORED_KINDS},
        "runs": [dict(sorted(r.items())) for r in runs[-20:]],  # same order after sweep or rebuild
    }


# the same guard as the day CSV on the site: a spreadsheet must not read a cell as a formula
_FORMULA = re.compile(r"^\s*[=+\-@\uff1d\uff0b\uff0d\uff20]|^[\t\r\n]")


def _cell(value):
    text = "" if value is None else str(value)
    return "'" + text if _FORMULA.search(text) else text


def to_csv(data):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for i in data["incidents"]:
        row = {**i, "flags": " ".join(i["flags"]),
               "publishers": "; ".join(sorted({r["publisher"] for r in i["reports"]})),
               "urls": " ".join(r["url"] for r in i["reports"])}
        writer.writerow([_cell(row[c]) for c in CSV_COLUMNS])
    return out.getvalue()


def write(data, docs, records):
    # a rebuild that changes nothing but the build time leaves the file alone, so nothing is committed
    path = docs / "data.json"
    old = read_json(path, None)
    if not old or {**old, "generated_at": None} != {**json.loads(json.dumps(data)), "generated_at": None}:
        write_atomic(path, json.dumps(data, ensure_ascii=False, indent=1) + "\n")
    write_atomic(docs / "incidents.csv", to_csv(data))
    write_days(records, docs / "days")
