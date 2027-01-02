"""Human corrections: reading data/overrides.yaml, checking each entry, and following it when ids change.

A bad entry never stops an update. It is skipped and reported as a "correction not applied" review item."""
from datetime import date, datetime, timedelta

import yaml

from .common import config, iso, parse_iso, pkt_date

INCIDENT_ACTIONS = ("set_toll", "exclude", "include", "merge", "set_date", "set_location", "set_branch", "note")
REPORT_ACTIONS = ("reject_report", "assign_report", "set_report", "create")
ACTIONS = INCIDENT_ACTIONS + REPORT_ACTIONS
HEADER = "# Human corrections. Each entry: {action, id, value, reason, at}. See METHODOLOGY.md.\n"
BRANCHES = ("military", "paramilitary", "police", "unspecified")
EARLIEST = 31    # days before tracking_start that set_date may go, to take an event out of the count


def _text(value):
    """YAML turns unquoted dates and times into objects; everything downstream expects strings."""
    if isinstance(value, datetime):
        return iso(value) if value.tzinfo else value.isoformat() + "Z"
    return value.isoformat() if isinstance(value, date) else value


def parse(text):
    """(entries, problems). If the file is not valid YAML, each "- " block is read on its own."""
    try:
        loaded = yaml.safe_load(text) or []
    except yaml.YAMLError:
        loaded, blocks = [], []
        for line in text.splitlines():
            if line.startswith("- "):
                blocks.append([line])
            elif blocks and not line.startswith("#"):
                blocks[-1].append(line)
        for block in blocks:
            try:
                loaded += yaml.safe_load("\n".join(block))
            except (yaml.YAMLError, TypeError):
                loaded.append("\n".join(block))
        if not blocks:
            loaded = [text]
    return (loaded, []) if isinstance(loaded, list) else ([], [({"action": "?", "id": "overrides.yaml"},
                                                               "the file is not a list of entries")])


def places(value):
    """("District" or None, "Province") from "District, Province" or "Province", checked against the gazetteer."""
    from .extract import gazetteer_names
    district, _, province = str(value).rpartition(",")
    district, province = district.strip() or None, province.strip()
    known = gazetteer_names()
    if province not in known or (district and district not in known[province]):
        raise ValueError('value must be "District, Province" or "Province", spelled as in gazetteer.yaml')
    return district, province


def _figure(value):
    if not str(value).isdigit() or not 0 < int(str(value)) <= 500:
        raise ValueError("value must be a whole number from 1 to 500")
    return int(str(value))


def created(value):
    """(figure, district, province) from "N" or "N, District, Province"."""
    figure, _, where = str(value).partition(",")
    return (_figure(figure.strip()), *(places(where.strip()) if where.strip() else (None, None)))


def check(entry, latest):
    """The entry with its values normalised. Raises ValueError with a readable reason if it cannot be applied.
    `latest` is the newest date a correction without an `at` time may name."""
    if not isinstance(entry, dict):
        raise ValueError("the entry cannot be read")
    o = {k: ([_text(x) for x in v] if isinstance(v, list) else _text(v)) for k, v in entry.items()}
    action, value = o.get("action"), o.get("value")
    if action not in ACTIONS:
        raise ValueError(f"unknown action {action!r}")
    if not isinstance(o.get("id"), str) or not o["id"].strip():
        raise ValueError("the id is missing")
    if not str(o.get("reason") or "").strip():
        raise ValueError("the reason is missing")
    o["reason"], o["at"], o["id"] = str(o["reason"]).strip(), str(o.get("at") or ""), o["id"].strip()
    for key in ("reports", "target_reports"):
        if not isinstance(o.get(key, []), list):
            raise ValueError(f"{key} must be a list of article ids")
    if "issue" in o and (type(o["issue"]) is not int or o["issue"] < 1):
        raise ValueError("issue must be an issue number")
    if action in ("set_toll", "set_report"):
        o["value"] = _figure(value)
    elif action == "create":
        figure, district, _ = created(value)
        o["value"] = str(value).strip() if district or "," in str(value) else figure
    elif action in ("merge", "assign_report"):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("value must be an incident id" + (" or 'new'" if action == "assign_report" else ""))
        o["value"] = value.strip()
    elif action == "set_date":
        try:
            day = date.fromisoformat(str(value))
        except ValueError:
            raise ValueError("value must be a date, YYYY-MM-DD") from None
        try:
            until = pkt_date(o["at"])
        except ValueError:
            until = latest
        if day > until:
            raise ValueError("the date is in the future")
        if day < date.fromisoformat(str(config()["tracking_start"])) - timedelta(days=EARLIEST):
            raise ValueError("the date is too long before tracking began; use exclude instead")
        o["value"] = day.isoformat()
    elif action == "set_location":
        places(value)
    elif action == "set_branch" and value not in BRANCHES:
        raise ValueError("value must be one of " + ", ".join(BRANCHES))
    return o


def load(entries, reports):
    """(usable entries, [(entry, why)]). Entries already carrying a problem keep their order."""
    latest = max((pkt_date(r["published"]) for r in reports), default=date.today())
    known = {r["id"] for r in reports}
    good, problems = [], []
    for entry in entries:
        try:
            o = check(entry, latest)
            if o["action"] in REPORT_ACTIONS and o["id"] not in known:
                raise ValueError("unknown article id")
            good.append(o)
        except (ValueError, TypeError) as e:
            seen = entry if isinstance(entry, dict) else {}
            problems.append(({"action": str(seen.get("action") or "?"), "id": str(seen.get("id") or "?"),
                              "at": str(_text(seen.get("at")) or "")}, str(e)))
    return good, problems


def find(ident, members, incidents, merged):
    """The incident an entry means. Incident ids change when the article that opened an incident is rejected,
    moved or re-read, so entries remember their article ids and follow the incident holding most of them."""
    while ident in merged:
        ident = merged[ident]
    members = set(members or ())
    if members:
        overlap = {i.id: len(members & {r["id"] for r in i.reports}) for i in incidents.values()}
        best = max(overlap, key=lambda i: (overlap[i], i == ident, i), default=None)
        if best and overlap[best]:
            return incidents[best]
    return incidents.get(ident)
