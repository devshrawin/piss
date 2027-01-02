"""Turn the resolved dataset into the files under docs/.

data.json     light index: totals, series, breakdowns and one summary per incident, without article lists
records/      one file per incident with its articles, figures, history and corrections
days/         one file per date (see days.py)
review.json   review queue, revisions and corrections
search.json   text behind the search box
summary.json  the few figures the embeds show
download/     complete JSON and CSV, one pair per year
The static pages are written by pages.py."""
import csv
import io
import json
import re
from collections import Counter
from datetime import date, timedelta

from .common import config, iso, pkt_date, read_json, write_atomic
from . import pages
from .days import day_records, icons_for, lead, public_reason, write_days
from .overrides import load
from .resolve import resolve

IGNORED_KINDS = ("recap", "opinion", "claim", "ambiguous")
CSV_COLUMNS = ["id", "date", "district", "province", "branch", "toll", "low", "high", "status", "flags",
               "independent_sources", "publishers", "urls", "record"]


def issue_number(entry, repo):
    """The issue a correction came from: its integer `issue` field, or a link to one in its reason."""
    number = entry.get("issue")
    if isinstance(number, int) and not isinstance(number, bool) and number > 0:
        return number
    found = re.search(rf"github\.com/{re.escape(repo)}/issues/([1-9]\d*)", str(entry.get("reason") or ""), re.I)
    return int(found[1]) if found else None


def link_reports(incidents, entries):
    """Put the issue number on each correction shown with an incident."""
    key = lambda o: (str(o.get("action")), str(o.get("reason")), str(o.get("at") or ""))
    numbers = {key(o): n for o in entries if (n := issue_number(o, config()["repo"]))}
    for i in incidents:
        for o in i["overrides"]:
            number = numbers.get(key(o)) or issue_number(o, config()["repo"])
            if number:
                o["issue"] = number


def public_override(entry):
    """A correction as published: its report number kept, the repository's address taken out of the reason."""
    if not isinstance(entry, dict) or not isinstance(entry.get("reason"), str):
        return entry
    number = issue_number(entry, config()["repo"])
    return {**entry, "reason": public_reason(entry["reason"]), **({"issue": number} if number else {})}


def build(reports, overrides, runs, now, publishers=None, discarded=()):
    overrides = [public_override(o) for o in overrides]  # before any text is made from them
    start = date.fromisoformat(str(config()["tracking_start"]))
    # days before this were collected afterwards and are incomplete: kept on record, apart from the headline total
    complete = max(start, date.fromisoformat(str(config().get("complete_from") or start)))
    incidents, review = resolve(reports, overrides)
    link_reports(incidents, load(list(overrides), reports)[0])
    swept = [r for r in runs if r["ok"] and not r.get("backfill")]
    last_sweep = swept[-1]["at"] if swept else None
    today = pkt_date(last_sweep or iso(now))
    of = lambda status: [i for i in incidents if i["status"] == status]
    recent = lambda found: [i for i in found if i["date"] >= complete.isoformat()]
    older = lambda found: [i for i in found if i["date"] < complete.isoformat()]
    counted = of("confirmed")
    confirmed, pending = recent(counted), recent(of("pending"))
    total = sum(i["toll"] for i in confirmed)

    by_day, count = Counter(), Counter()
    for i in counted:
        by_day[i["date"]] += i["toll"]
        count[i["date"]] += 1
    end = max([today, *(date.fromisoformat(d) for d in by_day)])
    daily, running = [], 0
    for n in range((end - start).days + 1):
        day = (start + timedelta(days=n)).isoformat()
        whole = day >= complete.isoformat()
        running += by_day[day] if whole else 0
        daily.append({"date": day, "deaths": by_day[day], "cumulative": running if whole else None,
                      "incidents": count[day]})

    def since(days):
        first = (today - timedelta(days=days - 1)).isoformat()
        return sum(i["toll"] for i in confirmed if i["date"] >= first)

    by_branch = {b: 0 for b in ("military", "paramilitary", "police", "unspecified")}
    by_province = Counter()
    for i in confirmed:
        by_branch[i["branch"]] += i["toll"]
        by_province[i["province"] or "Unknown"] += i["toll"]
    early = sum(i["toll"] for i in older(counted))
    assert total + early == sum(d["deaths"] for d in daily)
    assert total == (daily[-1]["cumulative"] if daily else 0)
    assert total == sum(by_branch.values()) == sum(by_province.values())
    known = [date.fromisoformat(i["date"]) for i in incidents] + [pkt_date(r["published"]) for r in reports]
    names = {r["publisher"] for r in reports} | {d["publisher"] for d in discarded}
    register = publishers or {}
    return {
        "publishers": {n: {k: register.get(n, {}).get(k) for k in ("domain", "icon")} for n in sorted(names)},
        "days": {"first": min([start, *known]).isoformat(), "last": max([end, *known]).isoformat()},
        "discard_log_since": min((pkt_date(d["published"]).isoformat() for d in discarded), default=None),
        "generated_at": iso(now), "last_sweep_at": last_sweep, "tracking_start": start.isoformat(),
        "complete_from": complete.isoformat(),
        "earlier": {"first": start.isoformat(), "last": (complete - timedelta(days=1)).isoformat(), "confirmed": early,
                    "incidents": len(older(counted)), "pending_deaths": sum(i["toll"] for i in older(of("pending"))),
                    "pending_incidents": len(older(of("pending")))} if complete > start else None,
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


def to_csv(data, incidents=None):
    out = io.StringIO()
    writer = csv.writer(out, lineterminator="\n")
    writer.writerow(CSV_COLUMNS)
    for i in data["incidents"] if incidents is None else incidents:
        row = {**i, "flags": " ".join(i["flags"]),
               "record": "complete" if i["date"] >= data["complete_from"] else "incomplete period",
               "publishers": "; ".join(sorted({r["publisher"] for r in i["reports"]})),
               "urls": " ".join(r["url"] for r in i["reports"])}
        writer.writerow([_cell(row[c]) for c in CSV_COLUMNS])
    return out.getvalue()


def _compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _lines(obj):
    """Compact JSON with one list item or mapping entry per line, so that a commit's diff stays small."""
    def block(value):
        if isinstance(value, list) and value:
            return "[\n" + ",\n".join(map(_compact, value)) + "\n]"
        if isinstance(value, dict) and value:
            return "{\n" + ",\n".join(f"{_compact(k)}:{_compact(v)}" for k, v in value.items()) + "\n}"
        return _compact(value)
    return "{\n" + ",\n".join(f"{_compact(k)}:{block(v)}" for k, v in obj.items()) + "\n}\n"


def load_aliases(path, current):
    """{old id: current id} from data/id_aliases.json. A missing or unreadable file means no aliases."""
    try:
        raw = read_json(path, {})
        items = raw.items()
    except (ValueError, AttributeError, OSError):
        return {}
    raw = {str(k): str(v) for k, v in items}
    out = {}
    for old, new in sorted(raw.items()):
        seen = {old}
        while new not in current and new in raw and new not in seen:
            seen.add(new)
            new = raw[new]
        if new in current and old not in current and pages.INCIDENT_ID.fullmatch(old):
            out[old] = new
    return out


def years(data, records):
    found = {i["date"][:4] for i in data["incidents"]}
    found |= {day[:4] for day, record in records.items() if record["articles"]}
    return sorted(found)


def index(data, records, aliases):
    """The light file the front page loads."""
    incidents = data["incidents"]
    recent = sorted((i for i in incidents if i["status"] != "excluded"),
                    key=lambda i: (i["date"], i["id"]), reverse=True)[:4]
    leads = {i["id"]: lead(i) for i in recent}
    skip = ("incidents", "review", "publishers")
    return {
        "version": 2, **{k: v for k, v in data.items() if k not in skip},
        "years": years(data, records),
        "review_counts": dict(sorted(Counter(r["type"] for r in data["review"]).items())),
        "publishers": icons_for(data["publishers"], leads.values()),
        "recent": leads, "aliases": aliases,
        "incidents": [{**{k: i[k] for k in ("id", "date", "district", "province", "branch", "toll", "low", "high",
                                            "status", "flags")},
                       "headline": (lead(i) or {}).get("title", ""), "articles": len(i["reports"])}
                      for i in incidents],
    }


def record(incident, publishers):
    return {**incident, "publishers": icons_for(publishers, incident["reports"])}


def review_file(data):
    changes, seen = [], set()
    for i in data["incidents"]:
        for h in i["history"]:
            if h["from"] is not None:
                changes.append({"kind": "Revised", "at": h["at"], "incident_id": i["id"], "from": h["from"],
                                "to": h["to"], "why": h["why"]})
        for o in i["overrides"]:
            key = _compact([o.get(k) for k in ("action", "id", "value", "reason", "at")])
            if key not in seen:
                seen.add(key)
                changes.append({"kind": "Manual", "at": o["at"], "incident_id": i["id"], "action": o["action"],
                                "value": o["value"], "reason": o["reason"], "issue": o.get("issue")})
    changes.sort(key=lambda c: str(c["at"]), reverse=True)
    return {"publishers": icons_for(data["publishers"], data["review"]), "review": data["review"],
            "changes": changes}


def search_file(data):
    """{incident id: everything searchable that the index does not carry}."""
    return {i["id"]: "\n".join(dict.fromkeys(
        [i["basis"], *(x for r in i["reports"] for x in (r["title"], r["publisher"], r["id"]))])) for i in data["incidents"]}


def summary(data):
    good = [r["at"] for r in data["runs"] if r["ok"] and not r.get("backfill")]
    return {"tracking_start": data["complete_from"],
            "updated": max([t for t in (data["last_sweep_at"], *good) if t], default=None),
            "failed": bool(data["runs"]) and not data["runs"][-1]["ok"],
            "totals": data["totals"], "daily": [[d["date"], d["deaths"]] for d in data["daily"]
                                                  if d["date"] >= data["complete_from"]]}


def downloads(data, records):
    """{name: text}: everything on record, split by the year of the incident or, for other articles, of
    publication."""
    out = {}
    for year in years(data, records):
        incidents = [i for i in data["incidents"] if i["date"].startswith(year)]
        others = [a for day, r in records.items() if day.startswith(year) for a in r["articles"] if not a["incidents"]]
        out[f"download/piss-{year}.json"] = _lines({
            "note": "Reported deaths, not an official count.", "year": int(year),
            "tracking_start": data["tracking_start"], "complete_from": data["complete_from"],
            "incidents": incidents, "other_articles": others,
            "review": [r for r in data["review"] if pkt_date(r["published"]).isoformat().startswith(year)]})
        out[f"download/incidents-{year}.csv"] = to_csv(data, incidents)
    return out


def write(data, docs, records):
    aliases = load_aliases(docs.parent / "data/id_aliases.json", {i["id"] for i in data["incidents"]})
    light = index(data, records, aliases)
    # a rebuild that changes nothing but the build time leaves the file alone, so nothing is committed
    path = docs / "data.json"
    old = read_json(path, None)
    if not old or {**old, "generated_at": None} != {**json.loads(json.dumps(light)), "generated_at": None}:
        write_atomic(path, _lines(light))
    files = {"incidents.csv": to_csv(data), "review.json": _lines(review_file(data)),
             "search.json": _lines(search_file(data)), "summary.json": _compact(summary(data)) + "\n",
             **downloads(data, records)}
    for i in data["incidents"]:
        assert pages.INCIDENT_ID.fullmatch(i["id"]), "unsafe incident id"
        files[f"records/{i['id']}.json"] = _lines(record(i, data["publishers"]))
    write_days(records, docs / "days")
    files.update(pages.site(data, records, docs, aliases))
    pages.sync(docs, files)
