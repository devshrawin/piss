"""Keep links to incidents working when their ids change.

An id comes from the article that opened the incident, so finding an earlier article can rename it.
data/ids.json records which articles each live incident holds; when an id disappears, data/id_aliases.json maps it
to the live incident that now holds most of those articles. Chains are followed and a live id is never mapped."""
import json

from .common import read_json, write_atomic


def update(old_members, old_aliases, incidents):
    """(aliases, members) after a rebuild. members = {incident id: sorted report ids}."""
    live = {i["id"]: sorted(r["id"] for r in i["reports"]) for i in incidents}
    holders = {}
    for ident, reports in sorted(live.items()):
        for r in reports:
            holders.setdefault(r, []).append(ident)
    aliases = dict(old_aliases)
    for ident, reports in sorted(old_members.items()):
        if ident in live:
            continue
        shared = {}
        for r in reports:
            for now in holders.get(r, []):
                shared[now] = shared.get(now, 0) + 1
        if shared:
            aliases[ident] = min(shared, key=lambda i: (-shared[i], len(live[i]), i))
    resolved = {}
    for ident, target in sorted(aliases.items()):
        seen = {ident}
        while target not in live and target in aliases and target not in seen:
            seen.add(target)
            target = aliases[target]
        if ident not in live and target in live:
            resolved[ident] = target
    return resolved, live


def _text(value):
    return json.dumps(value, ensure_ascii=False, indent=0, sort_keys=True) + "\n"


def record(data_dir, incidents):
    """Read, update and write the two files; a file that would not change is left alone."""
    members_path, aliases_path = data_dir / "ids.json", data_dir / "id_aliases.json"
    aliases, members = update(read_json(members_path, {}), read_json(aliases_path, {}), incidents)
    for path, value in ((aliases_path, aliases), (members_path, members)):
        text = _text(value)
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            write_atomic(path, text)
    return aliases
