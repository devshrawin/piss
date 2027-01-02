"""One file per Pakistan-time date: what was counted that day and what happened to every article."""
import json
import re
from datetime import date, timedelta

from .common import config, pkt_date, write_atomic
from .links import is_google_news
from .overrides import load
from .resolve import sentence

DAY_FILE = re.compile(r"\d{4}-\d{2}-\d{2}\.json")
RULES = {"seed": "it is the article that opened the incident", "district": "same district and matching dates",
         "province": "same province and matching dates",
         "figure_only": "no location is given, but the figure and date point to this incident only",
         "combined_total": "its combined figure adds up to these incidents",
         "late_match": "it was matched later, when more articles were available", "manual": "placed by manual correction"}


def _nice(day):
    d = date.fromisoformat(day)
    return f"{d.day} {d:%b %Y}"


def _place(i):
    where = i["district"] or i["province"]
    return f"the incident on {_nice(i['date'])}" + (f" in {where}" if where else "")


def decide(r, attached, held, rejected, start):
    """(outcome, why, rule) for one stored report. attached = [(incident, its entry in that incident)]."""
    toll = r.get("toll")
    if r.get("superseded"):
        return "superseded", "Superseded: " + r["superseded"], None
    if r["id"] in rejected:
        return "rejected", sentence("rejected by manual correction: " + rejected[r["id"]]), None
    if attached:
        rule = attached[0][1]["rule"]
        where = " and ".join(_place(i) for i, _ in attached)
        if attached[0][1]["kind"] == "rollup":
            return "combined", f"A combined total of {toll}, linked to {where}; it adds no deaths of its own.", rule
        inc = attached[0][0]
        how = RULES.get(rule, rule)
        if inc["status"] == "excluded":
            return "excluded", sentence(f"not counted: it belongs to {where}. {inc['basis']}"), rule
        if inc["status"] == "pending":
            return ("pending", f"Not yet counted: it belongs to {where}, which is pending. {sentence(inc['basis'])}",
                    rule)
        if toll and toll == inc["toll"]:
            return "counted", f"Used for the count: reports {toll} {'death' if toll == 1 else 'deaths'}, matching {where}; {how}.", rule
        later = [x for x in inc["reports"] if x["publisher"] == r["publisher"] and x["toll"] and x["kind"] != "rollup"
                 and x["published"] > r["published"]]
        newest = max(later, key=lambda x: (x["published"], x["id"]), default=None)
        if toll and newest and newest["toll"] != toll:
            return ("superseded", f"Superseded: {r['publisher']} later reported {newest['toll']} instead of {toll} "
                                  f"for {where}.", rule)
        figure = f"it reports {toll} where the count is {inc['toll']}" if toll else "it gives no figure"
        return "supports", f"Supports {where}, but {figure}; {how}.", rule
    if r.get("kind") == "claim":
        return "claim", sentence("not counted: " + r.get("why", "")), None
    if r.get("kind") in (None, "none"):
        return "ignored", "Not counted: no security-force death was identified in this article.", None
    if pkt_date(r["published"]).isoformat() < start or r["date"] < start:
        return "ignored", f"Not counted: it is about events before tracking began on {_nice(start)}.", None
    if r["kind"] in ("recap", "opinion"):
        return "ignored", sentence("not counted: " + r.get("why", "")), None
    return "held", sentence("held for review, not counted: " + (held.get(r["id"]) or r.get("why", ""))), None


def _day(value):
    try:
        return pkt_date(str(value)).isoformat()
    except (ValueError, TypeError):
        return None


def public_reason(text):
    """A correction's reason without the address of the project's own repository, which the site never shows."""
    own = re.escape(config()["repo"])
    text = re.sub(rf"(?:https?://)?github\.com/{own}/issues/(\d+)\S*?(?=[.,;)]?(?:\s|$))", r"reader report #\1", str(text or ""), flags=re.I)
    return re.sub(rf"(?:https?://)?github\.com/{own}\S*", "the project's records", text, flags=re.I)


def _changes(incidents, overrides):
    """[(day made, day of the incident, entry)]. An entry from a public report carries its issue number."""
    out = []
    for i in incidents:
        for h in i["history"]:
            if h["from"] is not None:
                entry = {"at": h["at"], "incident_id": i["id"], "type": "revised",
                         "text": f"Count revised from {h['from']} to {h['to']}: {sentence(h['why'])}"}
                out.append((_day(h["at"]), i["date"], entry))
        for o in i["overrides"]:
            value = "" if o["value"] is None else f" {o['value']}"
            entry = {"at": str(o["at"] or ""), "incident_id": i["id"], "type": "manual",
                     "text": sentence(f"manual correction ({o['action']}{value}): {o['reason']}")}
            if o.get("issue"):
                entry["issue"] = o["issue"]
            out.append((_day(o["at"]), i["date"], entry))
    for o in overrides:  # a rejected report belongs to no incident
        if o["action"] == "reject_report":
            entry = {"at": str(o.get("at") or ""), "incident_id": None, "type": "manual",
                     "text": sentence(f"manual correction: article {o['id']} was rejected: {public_reason(o.get('reason'))}")}
            if isinstance(o.get("issue"), int) and o["issue"] > 0:
                entry["issue"] = o["issue"]
            out.append((_day(o.get("at")), None, entry))
    return sorted(out, key=lambda c: (c[2]["at"], str(c[2]["incident_id"]), c[2]["text"]))


def headline_report(incident):
    """The article that stands for an incident: newest stating its own figure, funeral coverage passed over.
    The same rule as headlineReport() in docs/incidents.js."""
    reports = incident["reports"]
    pool = [r for r in reports if not r.get("funeral")] or reports
    return next((r for r in pool if r.get("kind") == "incident" and r.get("toll") == incident["toll"]),
                pool[0] if pool else None)


def lead(incident):
    """The fields needed to show the headline article."""
    r = headline_report(incident)
    return r and {k: r.get(k) for k in ("title", "publisher", "url", "via_google", "published")}


def icons_for(register, articles):
    """{publisher: icon path} for the outlets of these articles that have an icon."""
    return {n: register[n]["icon"] for n in sorted({a["publisher"] for a in articles if a})
            if register.get(n, {}).get("icon")}


def day_records(data, reports, overrides=(), discarded=()):
    """{date: record}, one for every date from data["days"]["first"] to ["last"]."""
    start = data["tracking_start"]
    overrides = load(list(overrides), reports)[0]
    attached = {}
    for i in sorted(data["incidents"], key=lambda i: (i["date"], i["id"])):
        for x in i["reports"]:
            attached.setdefault(x["id"], []).append((i, x))
    held = {x["report_id"]: x["why"] for x in data["review"] if x["report_id"]}
    rejected = {o["id"]: o.get("reason", "") for o in overrides if o["action"] == "reject_report"}
    changes = _changes(data["incidents"], overrides)

    first, last = (date.fromisoformat(data["days"][k]) for k in ("first", "last"))
    records = {}
    for n in range((last - first).days + 1):
        day = (first + timedelta(days=n)).isoformat()
        dated = [i for i in data["incidents"] if i["date"] == day]
        records[day] = {
            "date": day, "counted": sum(i["toll"] for i in dated if i["status"] == "confirmed"),
            "incident_ids": sorted(i["id"] for i in dated), "articles": [],
            "changes": [entry for made, about, entry in changes if day in (made, about)], "discarded": []}

    stored = []
    for r in sorted(reports, key=lambda r: (r["published"], r["id"])):
        found = attached.get(r["id"], [])
        outcome, why, rule = decide(r, found, held, rejected, start)
        records[pkt_date(r["published"]).isoformat()]["articles"].append({
            "id": r["id"], "title": r["title"], "publisher": r["publisher"],
            "url": r.get("direct_url") or r["url"], "via_google": via_google(r), "published": r["published"],
            "kind": r.get("kind"), "toll": r.get("toll"), "why": why, "outcome": outcome,
            "incidents": [{"id": i["id"], "date": i["date"]} for i, _ in found], "rule": rule})
        stored.append(r["id"])
    for d in sorted(discarded, key=lambda d: (d["published"], d["url"])):
        record = records.get(pkt_date(d["published"]).isoformat())
        if record:
            record["discarded"].append({k: d[k] for k in ("title", "publisher", "url", "published", "why")})

    # what a day view needs beyond the light index: each incident's headline article and the outlet icons
    by_id = {i["id"]: i for i in data["incidents"]}
    for record in records.values():
        record["leads"] = {k: lead(by_id[k]) for k in record["incident_ids"]}
        record["publishers"] = icons_for(data.get("publishers", {}), [
            *record["articles"], *record["discarded"], *record["leads"].values()])

    listed = [a["id"] for record in records.values() for a in record["articles"]]
    assert sorted(listed) == sorted(stored) and len(set(listed)) == len(listed), "a report is not in exactly one day"
    counted = data["totals"]["confirmed"] + (data["earlier"] or {}).get("confirmed", 0)
    assert sum(r["counted"] for r in records.values()) == counted, "day counts differ from total"
    return records


def via_google(r):
    return not r.get("direct_url") and is_google_news(r["url"])


def write_days(records, folder):
    """Write changed day files and remove those for dates that no longer exist; other files are left alone."""
    folder.mkdir(parents=True, exist_ok=True)
    for day, record in records.items():
        path = folder / f"{day}.json"
        text = json.dumps(record, ensure_ascii=False, indent=1) + "\n"
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            write_atomic(path, text)
    for path in folder.iterdir():
        if path.is_file() and DAY_FILE.fullmatch(path.name) and path.stem not in records:
            path.unlink()
