"""Pure, deterministic replay: reports + overrides -> incidents and a review queue."""
from collections import Counter
from datetime import date
from itertools import groupby

from .common import config, digest, norm_title, pkt_date
from .extract import combine_branches, places
from .links import is_google_news

SIMILAR = 0.8  # token overlap above which two headlines are one syndicated source


def _order(r):
    return (r["first_seen"], r["published"], r["id"])


def _tier(r):
    return 0 if r.get("district") else 1 if r.get("province") else 2


def _days(a, b):
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)


def _similar(a, b):
    a, b = set(norm_title(a).split()), set(norm_title(b).split())
    return bool(a | b) and len(a & b) / len(a | b) >= SIMILAR


def _latest_per_publisher(reports):
    latest = {}
    for r in sorted(reports, key=_order):
        if r.get("toll") and r["kind"] != "rollup" and not r.get("funeral"):
            latest[r["publisher"]] = r
    return sorted(latest.values(), key=_order)


def _sources(reports):
    """Latest figure per publisher, with syndicated copies collapsed into one source."""
    clusters = []
    for r in _latest_per_publisher(reports):
        for c in clusters:
            if c[0]["toll"] == r["toll"] and _similar(c[0]["title"], r["title"]):
                c.append(r)
                break
        else:
            clusters.append([r])
    return clusters


def decide(reports):
    """Toll and support for one incident (see METHODOLOGY.md)."""
    tier1 = set(config()["tier1"])
    figures = {}
    for cluster in _sources(reports):
        f = figures.setdefault(cluster[0]["toll"], {"sources": 0, "publishers": [], "tier1": False})
        f["sources"] += 1
        f["publishers"] += [r["publisher"] for r in cluster]
        f["tier1"] |= any(r["publisher"] in tier1 for r in cluster)
    best = max((f["sources"] for f in figures.values()), default=0)
    good = [n for n, f in figures.items() if (f["sources"] >= 2 or f["tier1"]) and f["sources"] >= 0.2 * best]
    total = sum(f["sources"] for f in figures.values())
    toll = max(good) if good else max(figures, default=0)
    if good:
        f = figures[toll]
        why = "%s killed: highest figure %s" % (toll, "carried by %d separately worded reports" % f["sources"]
                                                if f["sources"] > 1 else "from a tier-1 publisher")
        if len(figures) > 1:
            why += "; lower or uncorroborated figures are shown as the range"
    else:
        why = "Awaiting a second separately worded report or a tier-1 publisher"
    return {"toll": toll, "low": min(figures, default=0), "high": max(figures, default=0),
            "status": "confirmed" if good else "pending", "independent_sources": total, "basis": why + ".",
            "figures": [{"toll": n, "sources": f["sources"], "publishers": sorted(set(f["publishers"]))}
                        for n, f in sorted(figures.items(), reverse=True)]}


def _groups(reports, shown):
    """Report id -> cluster number, numbered in display order; combined totals and figure-less reports have none.

    The first `independent_sources` numbers are the clusters of _sources(). Reports outside them (a publisher's
    superseded figures, funeral stories) join a cluster with the same figure and a near-identical headline, or
    else get a later number of their own."""
    place = {r["id"]: n for n, r in enumerate(shown)}
    clusters = sorted(_sources(reports), key=lambda c: min(place[r["id"]] for r in c))
    groups = {r["id"]: n for n, c in enumerate(clusters) for r in c}
    heads = [c[0] for c in clusters]
    for r in shown:
        if r["id"] in groups or not r.get("toll") or r["kind"] == "rollup":
            continue
        n = next((n for n, h in enumerate(heads)
                  if h["toll"] == r["toll"] and _similar(h["title"], r["title"])), len(heads))
        if n == len(heads):
            heads.append(r)
        groups[r["id"]] = n
    return groups


class Incident:
    def __init__(self, seed, ids, rule="seed"):
        stamp = seed["date"].replace("-", "")
        h = digest(seed["id"], 40)
        n = 4
        while f"inc-{stamp}-{h[:n]}" in ids:
            n += 1
        self.id = f"inc-{stamp}-{h[:n]}"
        self.reports = []
        self.add(seed, rule)

    def add(self, r, rule):
        """`rule` records the branch that attached the report to this incident."""
        self.reports.append({**r, "rule": rule})
        core = [x for x in self.reports if x["kind"] != "rollup" and not x.get("funeral")] or self.reports
        stated = Counter(x["date"] for x in core if x["date_basis"] == "stated")
        if stated:
            self.date, self.date_basis = min(stated, key=lambda d: (-stated[d], d)), "stated"
        else:
            self.date, self.date_basis = min(x["date"] for x in core), "published"
        for field in ("district", "province"):
            seen = Counter(x[field] for x in core if x.get(field))
            setattr(self, field, min(seen, key=lambda v: (-seen[v], v)) if seen else None)

    @property
    def figures(self):
        return [x["toll"] for x in _latest_per_publisher(self.reports)]

    @property
    def toll(self):
        return decide(self.reports)["toll"]

    @property
    def branch(self):
        return combine_branches(x["branch"] for x in self.reports if x["kind"] != "rollup")


def _compatible(r, inc):
    """Police deaths and army/paramilitary deaths are different events, unless outlets merely differ on the
    force: same district, same figure, a day apart at most."""
    a, b = r.get("branch"), inc.branch
    if "unspecified" in (a, b) or (a == "police") == (b == "police"):
        return True
    return bool(r.get("district") and r["district"] == inc.district and r["toll"] in inc.figures
                and _days(r["date"], inc.date) <= 1)


def _in_time(r, inc):
    """Nobody can report an event that has not happened yet."""
    if inc.date_basis == "stated" and inc.date > pkt_date(r["published"]).isoformat():
        return False
    return not (r["date_basis"] == "stated"
                and r["date"] > min(pkt_date(x["published"]) for x in inc.reports).isoformat())


def _closest(r, found):
    """Best candidate, or None when two match equally well."""
    ranked = sorted(found, key=lambda i: (r["toll"] not in i.figures, _days(r["date"], i.date), i.id))
    if len(ranked) > 1:
        a, b = ranked[0], ranked[1]
        if (r["toll"] in a.figures, _days(r["date"], a.date)) == (r["toll"] in b.figures, _days(r["date"], b.date)):
            return None
    return ranked[0]


def _sum_matches(toll, incidents):
    return len(incidents) > 1 and sum(i.toll for i in incidents) == toll


def _adds_up(toll, day, incidents):
    """The largest set of two or more incidents whose tolls add up to the combined figure. Among equally large
    sets, the one closest in date to the report (summed over its incidents), then the lowest ids."""
    sums = {0: (0, 0, [], [])}  # total -> (-size, date distance, ids, incidents); the smallest tuple is preferred
    for inc in sorted(incidents, key=lambda i: i.id):
        for total, (size, distance, ids, parts) in list(sums.items()):
            n = total + inc.toll
            if inc.toll and n <= toll:
                option = (size - 1, distance + _days(day, inc.date), [*ids, inc.id], [*parts, inc])
                if n not in sums or option[:3] < sums[n][:3]:
                    sums[n] = option
    parts = sums[toll][3] if toll in sums else []
    return parts if len(parts) > 1 else None


def _near_enough(r, inc):
    """Dates a day apart match. A report that gives no event date may also be published two days after it;
    that allowance never runs backwards."""
    after = (date.fromisoformat(r["date"]) - date.fromisoformat(inc.date)).days
    return -1 <= after <= (1 if r["date_basis"] == "stated" or r.get("district") else 2)


def match(r, incidents):
    """('add', incident, rule) | ('new', None) | ('review', why) | ('rollup', [incidents])."""
    incidents = [i for i in incidents if _compatible(r, i) and _in_time(r, i)]
    toll = r["toll"]
    if r.get("district"):
        same = []
        for i in incidents:
            if i.district != r["district"]:
                continue
            gap = _days(r["date"], i.date)
            if gap > (5 if toll in i.figures and toll >= 3 else 2):
                continue
            if r["date_basis"] == i.date_basis == "stated" and gap >= 2 and toll not in i.figures:
                continue
            same.append(i)
        if same:
            best = _closest(r, same)
            return ("add", best, "district") if best else ("review", "matches more than one incident in this district")
    if r.get("province"):
        # the province is known on both sides but the district is missing on at least one
        placed = [i for i in incidents if i.province == r["province"] and not (r.get("district") and i.district)]
        near = [i for i in placed if _days(r["date"], i.date) <= 1]
        equal = [i for i in placed if toll in i.figures and _near_enough(r, i)]
        if toll == 1 and not r.get("district"):
            # single deaths are common, so one in the same province is no proof of the same event
            vague = [i for i in equal if not i.district
                     and not any(_similar(r["title"], x["title"]) for x in i.reports)]
            equal = [i for i in equal if i not in vague]
            if vague and not equal:
                return ("review", "single death with no district; could be a different event in this province")
        if equal:
            best = _closest(r, equal)
            return (("add", best, "province") if best
                    else ("review", "matches more than one incident in this province"))
        if not r.get("district") and _sum_matches(toll, near):
            return ("rollup", near)
        if len(near) == 1 and toll <= max(near[0].figures, default=0):
            return ("add", near[0], "province")
        if not r.get("district") and any(
                not i.district and 0 < toll - max(i.figures, default=0) <= max(1, max(i.figures, default=0) // 4)
                for i in near):
            return ("review", "slightly higher than an incident in this province; possibly the same one")
        if len(near) > 1 and any(toll <= max(i.figures, default=0) for i in near):
            return ("review", "could belong to any of several incidents in this province")
        return ("new", None)
    if r.get("district"):
        return ("new", None)
    near = [i for i in incidents if _days(r["date"], i.date) <= 1]
    equal = [i for i in incidents if toll in i.figures and _near_enough(r, i)]
    if len(equal) == 1:
        return ("add", equal[0], "figure_only")
    if not equal and _sum_matches(toll, near):
        return ("rollup", near)
    return ("review", "no location, and the figure does not single out one incident")


def _link(r):
    """The publisher's own address when known, else the stored one."""
    url = r.get("direct_url") or r["url"]
    return {"url": url, "via_google": is_google_news(url)}


def resolve(reports, overrides=()):
    start = str(config()["tracking_start"])
    problems, review, incidents = [], [], {}
    rejected = {o["id"] for o in overrides if o["action"] == "reject_report"}
    assigned = {o["id"]: o for o in overrides if o["action"] == "assign_report"}
    known_reports = {r["id"] for r in reports}
    for o in overrides:
        if o["action"] in ("reject_report", "assign_report") and o["id"] not in known_reports:
            problems.append((o, "unknown report id"))

    def flag(r, kind, why, incident_id=None):
        review.append({"type": kind, "report_id": r["id"], "incident_id": incident_id, "title": r["title"],
                       "publisher": r["publisher"], **_link(r), "published": r["published"], "why": why})

    def seed(r, rule="seed"):
        inc = Incident(r, incidents, rule)
        incidents[inc.id] = inc

    live = [r for r in reports if r["id"] not in rejected and r.get("kind") not in (None, "none")
            and pkt_date(r["published"]).isoformat() >= start and r["date"] >= start]
    # sweeps in the order they happened; inside one sweep, best-located reports first
    live.sort(key=lambda r: (r["first_seen"], bool(r.get("funeral")), _tier(r), r["published"], r["id"]))
    rollups, waiting, forced = [], [], []

    def place(r, held=False):
        """Attach a report to an incident or start one. False if it has to wait for more information."""
        action, arg, *rule = match(r, list(incidents.values()))
        if action == "add":
            arg.add(r, "late_match" if held else rule[0])
        elif action == "rollup":
            rollups.append(r)
        elif action == "new" and not r.get("funeral"):
            seed(r)
        else:
            return False
        return True

    # One sweep at a time, looking only at what was known by then, so later reports can never
    # dissolve an incident that an earlier state of the dataset contained.
    for seen, batch in groupby(live, key=lambda r: r["first_seen"]):
        known = [r for r in live if r["first_seen"] <= seen and r.get("toll")]
        located = [(r["date"], r["toll"]) for r in known if r["kind"] == "incident" and r.get("district")]
        # figures known to be totals of several events; the same figure without a district is that total again
        combined = [(r["date"], r["toll"]) for r in known if r["kind"] == "rollup"
                    and not any(r["toll"] == t and _days(r["date"], d) <= 1 for d, t in located)]
        for r in batch:
            if r["id"] in assigned:
                if assigned[r["id"]]["value"] == "new" and r.get("toll"):
                    seed(r, "manual")
                else:
                    forced.append(r)
            elif r["kind"] in ("claim", "ambiguous"):
                flag(r, r["kind"], r["why"])
            elif r["kind"] == "rollup" or (r["kind"] == "incident" and not r.get("district") and any(
                    r["toll"] == toll and _days(r["date"], day) <= 1 for day, toll in combined)):
                rollups.append(r)
            elif r["kind"] == "incident" and not place(r):
                waiting.append(r)
        # reports that could not be placed when first seen may fit now
        waiting = [r for r in waiting if not place(r, held=True)]

    for r in forced:
        target = incidents.get(assigned[r["id"]]["value"])
        if target:
            target.add(r, "manual")
        else:
            problems.append((assigned[r["id"]], "unknown target incident"))
            flag(r, "unmatched", "assigned to an incident that does not exist")
    for r in waiting:
        action, arg, *_ = match(r, list(incidents.values()))
        flag(r, "unmatched", "funeral coverage with no matching incident" if r.get("funeral")
             else arg if action == "review" else "no matching incident")
    for r in rollups:
        provinces = {r["province"]} if r.get("province") else None
        near = [i for i in incidents.values() if _days(r["date"], i.date) <= 1
                and (not provinces or i.province in provinces) and _compatible(r, i)]
        parts = None
        if r["kind"] == "rollup" and places(r["title"])[1]:
            parts = _adds_up(r["toll"], r["date"], near)
        elif _sum_matches(r["toll"], near):  # only a total that names its places justifies picking a subset
            parts = near
        # "18 killed in Noshki, 5 in KP": the headline figure is that of one listed incident
        parts = parts or [i for i in near if i.district and i.district == r.get("district") and i.toll == r["toll"]]
        if parts:
            for i in parts:
                i.add({**r, "kind": "rollup"}, "combined_total")
        else:
            flag(r, "unmatched", "combined figure that does not add up to the listed incidents")

    for o in overrides:
        if o["action"] == "merge":
            source, target = incidents.get(o["id"]), incidents.get(o["value"])
            if not source or not target or source is target:
                problems.append((o, "unknown incident id"))
                continue
            for r in source.reports:
                target.add(r, "manual")
            del incidents[source.id]

    result = {i.id: _finish(i) for i in incidents.values()}
    for o in overrides:
        action = o["action"]
        if action in ("reject_report", "assign_report", "merge"):
            targets = [o["value"]] if action != "reject_report" else []
            for t in targets:
                if t in result:
                    result[t]["overrides"].append(_public(o))
            continue
        inc = result.get(o["id"])
        if not inc:
            problems.append((o, "unknown incident id"))
            continue
        inc["overrides"].append(_public(o))
        if action == "set_toll":
            inc.update(toll=int(o["value"]), status="confirmed",
                       basis=f"Set to {int(o['value'])} by manual correction: {o['reason']}")
            inc["low"], inc["high"] = min(inc["low"], inc["toll"]), max(inc["high"], inc["toll"])
        elif action == "exclude":
            inc.update(status="excluded", basis=f"Excluded by manual correction: {o['reason']}")
        elif action == "include":
            inc.update(status="confirmed", basis=f"Counted by manual correction: {o['reason']}")
        elif action == "set_date":
            inc.update(date=str(o["value"]), date_basis="stated")
        elif action == "set_location":
            district, _, province = str(o["value"]).rpartition(",")
            inc.update(district=district.strip() or None, province=province.strip() or None)
        if action != "note" and "manual" not in inc["flags"]:
            inc["flags"].append("manual")

    for inc in result.values():
        if inc["status"] != "excluded" and "disputed" in inc["flags"] and "manual" not in inc["flags"]:
            r = inc["reports"][0]
            review.append({"type": "disputed", "report_id": None, "incident_id": inc["id"], "title": r["title"],
                           "publisher": r["publisher"], "url": r["url"], "via_google": r["via_google"],
                           "published": r["published"],
                           "why": "sources disagree: %d to %d" % (inc["low"], inc["high"])})
    for o, why in problems:
        review.append({"type": "override_problem", "report_id": None, "incident_id": o.get("id"),
                       "title": f"{o['action']} {o.get('id')}", "publisher": "", "url": "",
                       "via_google": False,
                       "published": str(o.get("at", "")), "why": why})
    review.sort(key=lambda x: (x["published"], x["report_id"] or x["incident_id"] or ""), reverse=True)
    return sorted(result.values(), key=lambda i: (i["date"], i["id"]), reverse=True), review


def _label(branches):
    """The incident's branch: the specific force most reports name; "unspecified" if none is named or on a tie.
    Only a label: matching uses Incident.branch."""
    top = Counter(b for b in branches if b not in (None, "unspecified")).most_common(2)
    if not top or (len(top) > 1 and top[0][1] == top[1][1]):
        return "unspecified"
    return top[0][0]


def _public(o):
    return {k: o.get(k) for k in ("action", "value", "reason", "at")}


def _finish(inc):
    ordered = sorted(inc.reports, key=_order)
    history, previous = [], None
    for n, r in enumerate(ordered, 1):
        toll = decide(ordered[:n])["toll"]
        if toll and toll != previous:
            history.append({"at": r["published"], "from": previous, "to": toll, "report_id": r["id"],
                            "why": f"{r['publisher']} reported {r['toll']}"})
            previous = toll
    d = decide(inc.reports)
    flags = (["disputed"] if len(d["figures"]) > 1 else []) + (["single_source"] if d["independent_sources"] == 1 else [])
    counted = [r for r in inc.reports if r["kind"] != "rollup" and r.get("toll") == d["toll"]]
    clusters = _sources(inc.reports)
    first = {c[0]["id"] for c in clusters}
    copies = {r["id"] for r in inc.reports
              if r["id"] not in first and any(_similar(r["title"], c[0]["title"]) for c in clusters)}
    shown = sorted(inc.reports, key=lambda r: (r["published"], r["id"]), reverse=True)
    groups = _groups(inc.reports, shown)
    return {"id": inc.id, "date": inc.date, "date_basis": inc.date_basis, "district": inc.district,
            "province": inc.province,
            "branch": _label(r["branch"] for r in counted or inc.reports if r["kind"] != "rollup"),
            **d, "flags": flags, "history": history, "overrides": [],
            "reports": [{"id": r["id"], "title": r["title"], "publisher": r["publisher"], **_link(r),
                         "published": r["published"], "toll": r.get("toll"), "kind": r["kind"],
                         "funeral": bool(r.get("funeral")), "syndicated": r["id"] in copies, "group": groups.get(r["id"]), "rule": r["rule"]}
                        for r in shown]}
