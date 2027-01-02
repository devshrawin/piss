"""Pure, deterministic replay: reports + overrides -> incidents and a review queue.

Articles are replayed by the day they were published, never by when an update happened to fetch them, so the
result does not depend on how often updates run, and a later day cannot rearrange an earlier one."""
import re
from collections import Counter, defaultdict
from datetime import date
from difflib import SequenceMatcher
from functools import lru_cache
from itertools import groupby

from . import overrides as corrections
from .common import config, digest, norm_title, pkt_date
from .extract import combine_branches, gazetteer_names, places
from .links import is_google_news

SIMILAR = 0.8  # token overlap above which two headlines are one syndicated source
SPAN = 3       # an incident's reports may spread over this many days
# wording that marks a lower figure as a correction of an earlier one, and a higher one as a later rise
_CORRECTION = re.compile(r"\b(?:correct(?:s|ed|ion)|revis(?:es|ed)|retract\w*|clarifi\w+|earlier (?:reported|said|stated))\b",
                         re.I)
_RISE = re.compile(r"\b(?:ris(?:es?|en|ing)|rose|climb\w*|mount(?:s|ed)|increas(?:es|ed)|succumb\w*|"
                   r"(?:another|one more) [\w ]{0,30}?(?:dies|died)|die[sd] of (?:his |her |their )?(?:injuries|wounds))\b", re.I)
_NAMED = re.compile(r"\b(?:Constable|ASI|SHO|DSP|Inspector|Sepoy|Major|Captain|Naik|Havildar|Subedar|Lieutenant)\s+"
                    r"((?:(?:Muhammad|Mohammad)\s)?[A-Z][a-z]+)")
_POST = re.compile(r"\b([A-Z][a-z]+(?:\s[A-Z][a-z]+)?)\s+(?:[Pp]olice\s+)?(?:[Cc]heck\s?[Pp]ost|[Pp]olice [Ss]tation)\b")
_NOT_A_NAME = {"police", "attack", "on", "the", "in", "at", "a", "of", "armed", "terrorist", "martyred", "killed",
               "family", "head", "khan"}


def _order(r):
    return (r["published"], r["id"])


def _tier(r):
    return 0 if r.get("district") else 1 if r.get("province") else 2


def _replay(r):
    """Publication day, then the best-located reports first, so that they shape the day's incidents."""
    # a figure set by correction goes last on its day, so that it does not take over an incident's id
    return (pkt_date(r["published"]), bool(r.get("funeral")), bool(r.get("corrected")), _tier(r), r["published"], r["id"])


@lru_cache(maxsize=None)
def _ordinal(day):
    return date.fromisoformat(day).toordinal()


def _days(a, b):
    return abs(_ordinal(a) - _ordinal(b))


@lru_cache(maxsize=None)
def _tokens(title):
    return frozenset(norm_title(title).split())


def _similar(a, b):
    a, b = _tokens(a), _tokens(b)
    return bool(a | b) and len(a & b) / len(a | b) >= SIMILAR


def _wording(r):
    return f"{r['title']} {r.get('excerpt') or ''}"


def _names(pattern, reports):
    """Victim or post names, without place names and ordinary words."""
    skip = _NOT_A_NAME | {w.lower() for p, ds in gazetteer_names().items() for n in [p, *ds] for w in n.split()}
    found = set()
    for r in reports:
        for name in pattern.findall(_wording(r).replace("'s", "")):
            words = [w for w in name.lower().split() if w not in skip]
            if words:
                found.add(" ".join(words))
    return found


def _same_dead(r, inc):
    """A repeat of a single death days later names the same victim or, naming nobody, the same post."""
    mine, theirs = _names(_NAMED, [r]), _names(_NAMED, inc.reports)
    if mine and theirs:
        return bool(mine & theirs)
    return bool(_names(_POST, [r]) & _names(_POST, inc.reports))


_RANKS = re.compile(r"\b(constable|head constable|sepoy|asi|sho|dsp|inspector|sub-inspector|major|captain|naik|"
                    r"havildar|subedar|lieutenant|colonel)\b", re.I)


def _same_name(a, b):
    a, b = (re.sub(r"^(?:muhammad|mohammad)", "", x.replace(" ", "")) or x for x in (a, b))
    return a.startswith(b) or b.startswith(a) or SequenceMatcher(None, a, b).ratio() >= 0.7


def _other_death(r, inc):
    """Is a single death next to another single death a second person? "different" when both name victims and no
    name agrees; "unsure" when rank, post or force differ, or the wording says another one; else None."""
    mine, theirs = _names(_NAMED, [r]), _names(_NAMED, inc.reports)
    if mine and theirs:
        return None if any(_same_name(a, b) for a in mine for b in theirs) else "different"
    posts, other_posts = _names(_POST, [r]), _names(_POST, inc.reports)
    if posts and other_posts and not any(_same_name(a, b) for a in posts for b in other_posts):
        return "unsure"
    ranks = {x.lower() for x in _RANKS.findall(r["title"])}
    held = {x.lower() for i in inc.reports for x in _RANKS.findall(i["title"])}
    if ranks and held and not ranks & held:
        return "unsure"
    # police and Frontier Corps or Constabulary are often confused; a soldier and a policeman much less so
    if {r.get("branch"), inc.branch} == {"police", "military"}:
        return "unsure"
    if re.search(r"(?i)\b(?:another|second) (?:police(?:man)? )?(?:cop|policeman|constable|soldier|official|ASI)\b",
                 r["title"]) and r["date"] > inc.date:
        return "unsure"
    return None


def _latest_per_publisher(reports):
    """Each outlet's current figure. A later, lower figure replaces a higher one only if it says it corrects it:
    otherwise it may be a lagging story or a different, smaller event."""
    latest = {}
    for r in sorted(reports, key=_order):
        if r.get("toll") and r["kind"] != "rollup" and not r.get("funeral"):
            held = latest.get(r["publisher"])
            if not held or r["toll"] >= held["toll"] or _CORRECTION.search(_wording(r)):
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
        f = figures.setdefault(cluster[0]["toll"], {"sources": 0, "reports": [], "tier1": False})
        f["sources"] += 1
        f["reports"] += cluster
        f["tier1"] |= any(r["publisher"] in tier1 for r in cluster)
    best = max((f["sources"] for f in figures.values()), default=0)
    carried = [n for n, f in figures.items() if f["sources"] >= 2 or f["tier1"]]
    good = [n for n in carried if figures[n]["sources"] >= 0.2 * best]
    late = False
    if good:
        older = sorted(r["published"] for r in figures[max(good)]["reports"])
        middle = older[len(older) // 2]
        # a rise published after the bulk of the coverage is not outvoted by it
        for n in carried:
            f = figures[n]
            if n > max(good) and any(r["published"] > middle and (r["publisher"] in tier1
                                     or _RISE.search(_wording(r))) for r in f["reports"]):
                good.append(n)
                late = True
    total = sum(f["sources"] for f in figures.values())
    toll = max(good) if good else max(figures, default=0)
    if good:
        f = figures[toll]
        why = "%s %s: the %s figure %s" % (
            toll, "death" if toll == 1 else "deaths", "later, higher" if late else "highest",
            "carried by %d separately worded articles" % f["sources"] if f["sources"] > 1
            else "reported by a major outlet")
        if len(figures) > 1:
            why += "; lower or uncorroborated figures are shown as the range"
    else:
        why = "Awaiting a second separately worded article or a report from a major outlet"
    return {"toll": toll, "low": min(figures, default=0), "high": max(figures, default=0),
            "status": "confirmed" if good else "pending", "independent_sources": total, "basis": why + ".",
            "figures": [{"toll": n, "sources": f["sources"],
                         "publishers": sorted({r["publisher"] for r in f["reports"]})}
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
    def __init__(self, seed, ids, rule="seed", key=""):
        stamp = seed["date"].replace("-", "")
        h = digest(seed["id"] + key, 40)  # key separates the incidents one article was used to create
        n = 4
        while f"inc-{stamp}-{h[:n]}" in ids:
            n += 1
        self.id = f"inc-{stamp}-{h[:n]}"
        self.reports = []
        self.closed = False  # excluded by a correction: only repeats of the same story may still join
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
        # the days the incident's reports give for it; matching uses the whole span, not one date
        days = [_ordinal(d) for d in (stated or [x["date"] for x in core])]
        self.first = min(days)
        # a publication date only says "on or before", so on its own it stretches the span by a day at most
        self.last = min(max(days), self.first + (SPAN if stated else 1))
        self.published = min(pkt_date(x["published"]) for x in self.reports).isoformat()
        for field in ("district", "province"):
            seen = Counter(x[field] for x in core if x.get(field))
            setattr(self, field, min(seen, key=lambda v: (-seen[v], v)) if seen else None)
        self.figures = [x["toll"] for x in _latest_per_publisher(self.reports)]
        self.top = max(self.figures, default=0)
        self._toll = None
        self.branch = combine_branches(x["branch"] for x in self.reports if x["kind"] != "rollup")

    @property
    def toll(self):
        if self._toll is None:
            self._toll = decide(self.reports)["toll"]
        return self._toll

    def gap(self, day):
        """Days between a date and the incident's span."""
        n = _ordinal(day)
        return max(self.first - n, n - self.last, 0)


def _compatible(r, inc):
    """Police deaths and army/paramilitary deaths are different events, unless outlets merely differ on the
    force: same district, same figure, a day apart at most."""
    a, b = r.get("branch"), inc.branch
    if "unspecified" in (a, b) or (a == "police") == (b == "police"):
        return True
    return bool(r.get("district") and r["district"] == inc.district and r["toll"] in inc.figures
                and inc.gap(r["date"]) <= 1)


def _in_time(r, inc):
    """Nobody can report an event that has not happened yet."""
    if inc.date_basis == "stated" and inc.date > pkt_date(r["published"]).isoformat():
        return False
    return not (r["date_basis"] == "stated" and r["date"] > inc.published)


def _closest(r, found):
    """Best candidate, or None when two match equally well."""
    def rank(i):
        return (r["toll"] not in i.figures, i.gap(r["date"]), _days(r["date"], i.date))
    ranked = sorted(found, key=lambda i: (*rank(i), i.id))
    return None if len(ranked) > 1 and rank(ranked[0]) == rank(ranked[1]) else ranked[0]


def _smaller_event(r, inc):
    """A figure nobody gave for this incident, below it and dated after it: possibly a separate, smaller event.
    Without a district, a single death next to a much larger incident is doubtful whatever its date."""
    if not r["toll"] or r["toll"] >= inc.top or r["toll"] in inc.figures or r.get("funeral") or _CORRECTION.search(_wording(r)):
        return False
    return _ordinal(r["date"]) > inc.last or (r["toll"] == 1 and inc.top >= 3 and not r.get("district"))


def _attach(r, inc, rule):
    if _smaller_event(r, inc):
        return ("review", "a smaller figure than a recent incident in the same area; possibly a separate event")
    return ("add", inc, rule)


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
    n = _ordinal(r["date"])
    return inc.first - 1 <= n <= inc.last + (1 if r["date_basis"] == "stated" or r.get("district") else 2)


def match(r, incidents):
    """('add', incident, rule) | ('new', None) | ('review', why) | ('rollup', [incidents])."""
    n, toll = _ordinal(r["date"]), r["toll"]
    incidents = [i for i in incidents if i.first - 8 <= n <= i.last + 8 and _compatible(r, i) and _in_time(r, i)
                 and (not i.closed or (toll in i.figures and i.gap(r["date"]) <= 1))]
    if r.get("district"):
        here = [i for i in incidents if i.district == r["district"]]
        same = []
        for i in here:
            gap = i.gap(r["date"])
            if gap > (5 if toll in i.figures and toll >= 3 else 2):
                continue
            if r["date_basis"] == i.date_basis == "stated" and gap >= 2 and toll not in i.figures:
                continue
            # "11 soldiers killed" a day after "SHO martyred" in the district is a new attack, not a rising toll
            if gap and n > i.last and toll >= 5 and toll >= 4 * i.top and i.top and not _RISE.search(_wording(r)):
                continue
            same.append(i)
        if not same and toll == 1:
            same = [i for i in here if i.top == 1 and 0 < n - i.first <= 7 and _same_dead(r, i)]
        if toll == 1 and same and all(i.top == 1 for i in same):
            # two single deaths in one district are easily two people
            verdicts = {i.id: _other_death(r, i) for i in same}
            fits = [i for i in same if not verdicts[i.id]]
            if not fits:
                if all(v == "different" for v in verdicts.values()):
                    return ("new", None)
                return ("review", "another single death in this district; possibly a different person")
            same = fits
        if same:
            best = _closest(r, same)
            return (_attach(r, best, "district") if best
                    else ("review", "matches more than one incident in this district"))
    if r.get("province"):
        # the province is known on both sides but the district is missing on at least one. A report that names a
        # district never joins an incident without one if its figure is smaller.
        placed = [i for i in incidents if i.province == r["province"] and not (r.get("district") and i.district)
                  and not (r.get("district") and toll < i.top)]
        near = [i for i in placed if i.gap(r["date"]) <= 1]
        summed = [i for i in placed if _days(r["date"], i.date) <= 1]  # totals are checked against incident dates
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
        if not r.get("district") and _sum_matches(toll, summed):
            return ("rollup", summed)
        if len(near) == 1 and toll <= near[0].top:
            return _attach(r, near[0], "province")
        if not r.get("district") and any(
                not i.district and 0 < toll - i.top <= max(1, i.top // 4) for i in near):
            return ("review", "slightly higher than an incident in this province; possibly the same one")
        if len(near) > 1 and any(toll <= i.top for i in near):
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


def _absorb_totals(incidents):
    """A province-wide figure that is the sum of the district incidents around it is their total, not one more
    event, whichever of them was published first."""
    for total in sorted(incidents.values(), key=lambda i: i.id):
        if total.district or not total.province or total.toll < 3:
            continue
        parts = [i for i in incidents.values() if i.district and i.province == total.province
                 and abs(i.first - total.first) <= 1 and i.toll]
        if _sum_matches(total.toll, parts):
            for part in parts:
                for r in total.reports:
                    part.add({**r, "kind": "rollup"}, "combined_total")
            del incidents[total.id]


def _absorb_vague(incidents):
    """One large event is often reported with the district by some outlets and with the province only by others,
    with figures that differ a little; the two must not both be counted. An incident without a district joins the
    one it evidently repeats: same province and force, dates a day apart (two for an equal figure when one side
    states none), and a figure within a third. Only tolls of five or more, as small ones are common."""
    def twin(v, i):
        gap = max(i.first - v.last, v.first - i.last, 0)
        days = 2 if i.toll == v.toll and "published" in (i.date_basis, v.date_basis) else 1
        return (i.id != v.id and i.province == v.province and not i.closed and not v.closed and gap <= days
                and abs(i.toll - v.toll) <= max(1, round(max(i.toll, v.toll) / 3))
                and (i.district or i.toll > v.toll or (i.toll == v.toll and i.id < v.id))
                and ("unspecified" in (i.branch, v.branch) or (i.branch == "police") == (v.branch == "police"))
                and (i.date_basis != "stated" or i.date <= v.published))

    for v in sorted(incidents.values(), key=lambda i: i.id):
        if v.district or not v.province or v.toll < 5:
            continue
        found = [i for i in incidents.values() if i.toll >= 5 and twin(v, i)]
        if found:
            best = min(found, key=lambda i: (abs(i.toll - v.toll), abs(i.first - v.first), i.id))
            for r in v.reports:
                best.add(r, r["rule"] if r["rule"] != "seed" else "province")
            del incidents[v.id]


def _hold_duplicates(result):
    """The same figure, day and province under two district names is probably one event. If one version rests on
    a single source and the other on several, the weaker one is held until a person decides."""
    confirmed = sorted((i for i in result if i["status"] == "confirmed" and i["toll"] >= 3), key=lambda i: i["id"])
    for weak in confirmed:
        twin = next((i for i in confirmed if i["status"] == "confirmed" and i["district"] != weak["district"]
                     and (i["date"], i["province"], i["toll"]) == (weak["date"], weak["province"], weak["toll"])
                     and weak["district"] and i["district"]
                     and weak["independent_sources"] == 1 < i["independent_sources"]), None)
        if twin:
            weak["status"] = "pending"
            weak["flags"].append("possible_duplicate")
            weak["basis"] = (f"Held: the same figure, date and province as the incident in {twin['district']}, "
                             "and only one article for a different district.")


def resolve(reports, entries=()):
    start = str(config()["tracking_start"])
    used, problems = corrections.load(list(entries), reports)
    review, incidents = [], {}
    rejected = {o["id"] for o in used if o["action"] == "reject_report"}
    assigned = {o["id"]: o for o in used if o["action"] == "assign_report"}
    creates = defaultdict(list)  # one article may name several deaths, so it can open several incidents
    for o in used:
        if o["action"] == "create":
            creates[o["id"]].append(o)
    figures = {o["id"]: o["value"] for o in used if o["action"] == "set_report"}
    excluded = [o for o in used if o["action"] == "exclude"]
    closed_reports = {x for o in excluded for x in o.get("reports", [])}
    closed_ids = {o["id"] for o in excluded if not o.get("reports")}

    def flag(r, kind, why, incident_id=None):
        review.append({"type": kind, "report_id": r["id"], "incident_id": incident_id, "title": r["title"],
                       "publisher": r["publisher"], **_link(r), "published": r["published"], "why": why})

    def close(inc, r):
        inc.closed |= r["id"] in closed_reports or inc.id in closed_ids

    def seed(r, rule="seed", key=""):
        inc = Incident(r, incidents, rule, key)
        close(inc, r)
        incidents[inc.id] = inc

    def usable(r):
        if r["id"] in figures:  # a person read the article and gave its figure
            return {**r, "kind": "incident", "toll": figures[r["id"]], "why": "", "corrected": True}
        return r

    live = [usable(r) for r in reports if r["id"] not in rejected and not r.get("superseded")
            and (r["id"] in figures or r["id"] in creates or r.get("kind") not in (None, "none"))
            and pkt_date(r["published"]).isoformat() >= start and r["date"] >= start]
    live.sort(key=_replay)
    rollups, waiting, forced = [], [], []
    located, combined = [], []  # what is known so far about single events and about totals of several

    def place(r, held=False):
        """Attach a report to an incident or start one. False if it has to wait for more information."""
        action, arg, *rule = match(r, incidents.values())
        if action == "add":
            arg.add(r, "late_match" if held else rule[0])
            close(arg, r)
        elif action == "rollup":
            rollups.append(r)
        elif action == "new" and not r.get("funeral"):
            seed(r)
        else:
            return False
        return True

    # figures that an article gives as the total of several days ("42 killed in Balochistan this week")
    period_totals = [(r["date"], r["toll"], r.get("province")) for r in live
                     if r["kind"] == "recap" and (r.get("toll") or 0) >= 10]

    def a_period_total(r):
        return not r.get("district") and any(
            r["toll"] == toll and _days(r["date"], day) <= 2 and (not r.get("province") or r["province"] == province)
            for day, toll, province in period_totals)

    # one publication day at a time, looking only at what had been published by then
    for _, batch in groupby(live, key=lambda r: pkt_date(r["published"])):
        batch = list(batch)
        located += [(r["date"], r["toll"]) for r in batch
                    if r.get("toll") and r["kind"] == "incident" and r.get("district")]
        combined += [(r["date"], r["toll"], r.get("province")) for r in batch
                     if r.get("toll") and r["kind"] == "rollup"]
        # figures known to be totals of several events; the same figure without a district is that total again
        # (one or two deaths are too common for a matching figure to show that it is the same total)
        totals = [(day, toll, where) for day, toll, where in combined
                  if toll >= 3 and not any(toll == t and _days(day, d) <= 1 for d, t in located)]
        for r in batch:
            if r["id"] in creates:
                for o in creates[r["id"]]:
                    figure, district, province = corrections.created(o["value"])
                    seed({**r, "kind": "incident", "toll": figure, "why": "", "district": district or r["district"],
                          "province": province or r["province"]}, "manual", str(o["value"]))
            elif r["id"] in assigned:
                o = assigned[r["id"]]
                if o["value"] != "new":
                    forced.append(r)
                elif r.get("toll"):
                    seed(r, "manual")
                else:
                    problems.append((o, "the article has no figure; use set_report or create"))
                    flag(r, "unmatched", "assigned by correction but it has no figure")
            elif r["kind"] in ("claim", "ambiguous"):
                flag(r, r["kind"], r["why"])
            elif r.get("date_doubt") and not r.get("corrected"):
                flag(r, "ambiguous", r["date_doubt"])
            elif r["kind"] == "incident" and a_period_total(r):
                flag(r, "unmatched", "the same figure is reported elsewhere as a total of several days")
            elif r["kind"] == "rollup" or (r["kind"] == "incident" and not r.get("district") and any(
                    r["toll"] == toll and _days(r["date"], day) <= 1
                    and (not r.get("province") or not where or r["province"] == where) for day, toll, where in totals)):
                rollups.append(r)
            elif r["kind"] == "incident" and not place(r):
                waiting.append(r)
        # reports that could not be placed when published may fit now
        waiting = [r for r in waiting if not place(r, held=True)]

    merged = {}
    for r in forced:
        o = assigned[r["id"]]
        target = corrections.find(o["value"], o.get("target_reports"), incidents, merged)
        if target:
            target.add(r, "manual")
        else:
            problems.append((o, "unknown target incident"))
            flag(r, "unmatched", "assigned to an incident that does not exist")
    for r in waiting:
        action, arg, *_ = match(r, incidents.values())
        flag(r, "unmatched", "funeral coverage with no matching incident" if r.get("funeral")
             else arg if action == "review" else "no matching incident")
    for r in rollups:
        provinces = {r["province"]} if r.get("province") else None
        near = [i for i in incidents.values() if _days(r["date"], i.date) <= 1
                and (not provinces or i.province in provinces) and _compatible(r, i)]
        parts = None
        named, provinces_named = places(r["title"])
        # "separate attacks in KP's Dera Ismail Khan" can only add up deaths in that district
        inside = {d for d, _ in named if re.search(rf"\bin (?:[\w-]+'s )?{d}\b", r["title"])}
        if inside and len(inside) == len(named):
            near = [i for i in near if i.district in inside]
        if r["kind"] == "rollup" and provinces_named:
            parts = _adds_up(r["toll"], r["date"], near)
        elif _sum_matches(r["toll"], near):  # only a total that names its places justifies picking a subset
            parts = near
        # "18 killed in Noshki, 5 in KP": the headline figure is that of one listed incident
        parts = parts or [i for i in near if i.district and i.district == r.get("district") and r["toll"] in i.figures]
        if parts:
            for i in parts:
                i.add({**r, "kind": "rollup"}, "combined_total")
        else:
            flag(r, "unmatched", "combined figure that does not add up to the listed incidents")
    _absorb_totals(incidents)
    _absorb_vague(incidents)

    def find(o, ident="id", members="reports"):
        return corrections.find(o[ident], o.get(members), incidents, merged)

    for o in used:
        if o["action"] == "merge":
            source, target = find(o), find(o, "value", "target_reports")
            if not source or not target:
                problems.append((o, "unknown incident id"))
            elif source is not target:
                for r in source.reports:
                    target.add(r, "manual")
                merged[source.id] = target.id
                del incidents[source.id]

    result = {i.id: _finish(i) for i in incidents.values()}
    _hold_duplicates(result.values())
    for o in used:
        action = o["action"]
        if action == "reject_report":
            continue
        if action in ("assign_report", "set_report", "create"):
            holds = [i for i in result.values() if any(x["id"] == o["id"] for x in i["reports"])]
            for inc in holds:
                inc["overrides"].append(_public(o))
                if "manual" not in inc["flags"]:
                    inc["flags"].append("manual")
            continue
        target = find(o, "value", "target_reports") if action == "merge" else find(o)
        if not target:
            if action != "merge":
                problems.append((o, "unknown incident id"))
            continue
        inc = result[target.id]
        inc["overrides"].append(_public(o))
        if action == "merge":
            continue
        if action == "set_toll":
            inc.update(toll=o["value"], status="confirmed",
                       basis=f"Set to {o['value']} by manual correction: {o['reason']}")
            inc["low"], inc["high"] = min(inc["low"], inc["toll"]), max(inc["high"], inc["toll"])
        elif action == "exclude":
            inc.update(status="excluded", basis=f"Excluded by manual correction: {o['reason']}")
        elif action == "include":
            inc.update(status="confirmed", basis=f"Counted by manual correction: {o['reason']}")
        elif action == "set_date":
            inc.update(date=o["value"], date_basis="stated")
        elif action == "set_location":
            district, province = corrections.places(o["value"])
            inc.update(district=district, province=province)
        elif action == "set_branch":
            inc.update(branch=o["value"])
        if action != "note" and "manual" not in inc["flags"]:
            inc["flags"].append("manual")

    for inc in result.values():
        if inc["date"] < start:
            inc.update(status="excluded",
                       basis="Not counted: the event is dated before tracking began, by manual correction.")
        if inc["status"] != "excluded" and "disputed" in inc["flags"] and "manual" not in inc["flags"]:
            r = inc["reports"][0]
            review.append({"type": "disputed", "report_id": None, "incident_id": inc["id"], "title": r["title"],
                           "publisher": r["publisher"], "url": r["url"], "via_google": r["via_google"],
                           "published": r["published"],
                           "why": "articles give different figures: %d to %d" % (inc["low"], inc["high"])})
    for o, why in problems:
        review.append({"type": "override_problem", "report_id": None, "incident_id": o.get("id"),
                       "title": f"{o['action']} {o.get('id')}", "publisher": "", "url": "",
                       "via_google": False,
                       "published": str(o.get("at", "")), "why": why})
    for item in review:
        item["why"] = sentence(item["why"])
    review.sort(key=lambda x: (x["published"], x["report_id"] or x["incident_id"] or "", x["why"]), reverse=True)
    return sorted(result.values(), key=lambda i: (i["date"], i["id"]), reverse=True), review


def sentence(text):
    """Sentence case with a final full stop, for reasons shown to readers."""
    text = " ".join(str(text or "").split())
    if not text:
        return "No reason was recorded."
    return text[0].upper() + text[1:] + ("" if text[-1] in ".!?" else ".")


def _label(branches):
    """The incident's branch: the specific force most reports name; "unspecified" if none is named or on a tie.
    Only a label: matching uses Incident.branch."""
    top = Counter(b for b in branches if b not in (None, "unspecified")).most_common(2)
    if not top or (len(top) > 1 and top[0][1] == top[1][1]):
        return "unspecified"
    return top[0][0]


def _public(o):
    out = {k: o.get(k) for k in ("action", "value", "reason", "at")}
    return {**out, "issue": o["issue"]} if "issue" in o else out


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
