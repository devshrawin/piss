"""Matching, figures, overrides, replay and an offline sweep."""
import json
import shutil
from argparse import Namespace
from datetime import datetime, timezone

import pytest

from pipeline import build, cli, common, fetch
from pipeline.resolve import resolve


def report(n, toll, publisher="Dawn", day=10, district="Bannu", province="Khyber Pakhtunkhwa", title=None,
           kind="incident", first_seen=None, **extra):
    stamp = f"2026-12-{day:02d}T0{n % 10}:00:00Z"
    return {"id": f"r-{n:03d}", "url": f"https://example.org/{n}", "publisher": publisher, "toll": toll,
            "title": title or f"headline {n} from {publisher}", "published": stamp, "first_seen": first_seen or stamp,
            "kind": kind, "branch": "military", "district": district, "province": province,
            "date": f"2026-12-{day:02d}", "date_basis": "published", "funeral": False, "why": "", **extra}


def incidents(reports, overrides=()):
    return resolve(reports, overrides)[0]


def override(action, target, value=None):
    return {"action": action, "id": target, "value": value, "reason": "checked", "at": "2026-12-20T00:00:00Z"}


def test_toll_rises_within_one_incident():
    found = incidents([report(1, 5), report(2, 8, day=11)])
    assert [i["toll"] for i in found] == [8]
    assert [(h["from"], h["to"]) for h in found[0]["history"]] == [(None, 5), (5, 8)]
    assert (found[0]["low"], found[0]["high"]) == (8, 8)  # latest per publisher


def test_thirty_syndicated_copies_are_one_source():
    copies = [report(n, 4, publisher=f"Outlet {n}", title="Four soldiers killed in Bannu attack") for n in range(30)]
    (only,) = incidents(copies)
    assert (only["independent_sources"], only["status"]) == (1, "pending")
    assert sum(r["syndicated"] for r in only["reports"]) == 29


def test_uncorroborated_high_figure_is_only_shown_as_range():
    (only,) = incidents([report(1, 5), report(2, 9, publisher="Tiny Blog")])
    assert (only["toll"], only["low"], only["high"], only["flags"]) == (5, 5, 9, ["disputed"])


def test_two_provinces_total_never_adds_deaths():
    reports = [report(1, 18, district="Nushki", province="Balochistan"), report(2, 5, publisher="Geo News"),
               report(3, 23, publisher="Reuters", district=None, province=None, kind="rollup"),
               report(4, 23, publisher="AFP", district=None, province="Balochistan")]
    assert sum(i["toll"] for i in incidents(reports)) == 23


def test_unlocated_report_attaches_or_waits_in_review():
    found, review = resolve([report(1, 3), report(2, 3, district=None, province=None, publisher="BBC"),
                             report(3, 7, district=None, province=None)])
    assert [len(i["reports"]) for i in found] == [2]
    assert [r["type"] for r in review] == ["unmatched"]


def test_slightly_higher_province_figure_is_held_back():
    base = {"district": None, "province": "Balochistan"}
    found, review = resolve([report(1, 8, **base), report(2, 9, publisher="BBC", **base)])
    assert [i["toll"] for i in found] == [8] and review[0]["type"] == "unmatched"


def test_police_and_army_in_one_district_are_separate():
    assert len(incidents([report(1, 2), report(2, 1, branch="police")])) == 2


def test_funeral_cannot_create_or_lower():
    assert incidents([report(1, 1, funeral=True)]) == []
    (only,) = incidents([report(1, 4), report(2, 1, day=11, funeral=True)])
    assert only["toll"] == 4


def test_overrides_take_precedence():
    reports = [report(1, 5), report(2, 2, district="Kurram")]
    ids = {i["district"]: i["id"] for i in incidents(reports)}
    after = {i["id"]: i for i in incidents(reports, [override("set_toll", ids["Bannu"], 7),
                                                     override("exclude", ids["Kurram"])])}
    assert (after[ids["Bannu"]]["toll"], after[ids["Bannu"]]["status"]) == (7, "confirmed")
    assert after[ids["Kurram"]]["status"] == "excluded"
    (merged,) = incidents(reports, [override("merge", ids["Kurram"], ids["Bannu"])])
    assert merged["id"] == ids["Bannu"] and len(merged["reports"]) == 2
    assert len(incidents(reports + [report(3, 5, publisher="BBC")], [override("assign_report", "r-003", "new")])) == 3
    assert len(incidents(reports, [override("reject_report", "r-002")])) == 1


def test_unknown_override_id_is_reported_not_fatal():
    _, review = resolve([report(1, 5)], [override("exclude", "inc-nope"), override("reject_report", "r-nope")])
    assert [r["type"] for r in review] == ["override_problem"] * 2


def test_ids_stay_stable_when_reports_are_appended():
    old = [report(1, 5), report(2, 2, district=None, province="Balochistan")]
    before = {i["id"] for i in incidents(old)}
    later = old + [report(3, 6, day=11, first_seen="2026-12-12T00:00:00Z"),
                   report(4, 2, district="Kech", province="Balochistan", first_seen="2026-12-12T00:00:00Z")]
    assert {i["id"] for i in incidents(later)} == before


def test_build_totals_are_consistent_and_csv_is_guarded():
    reports = [report(1, 5, title="=HYPERLINK(1) soldiers")]
    data = build.build(reports, [], [], datetime(2026, 12, 20, tzinfo=timezone.utc))
    assert data["totals"]["confirmed"] == data["daily"][-1]["cumulative"] == 5
    assert data["daily"][0] == {"date": "2026-12-01", "deaths": 0, "cumulative": 0, "incidents": 0}
    data["incidents"][0]["district"] = "=cmd"
    assert "'=cmd" in build.to_csv(data)


def rss(items, google=False):
    body = "".join(f"<item><title>{t}</title><link>{u}</link><pubDate>Thu, 10 Dec 2026 05:00:00 GMT</pubDate>"
                   + (f"<source url='https://dawn.com'>{p}</source>" if google else "") + "</item>"
                   for t, u, p in items)
    return f"<?xml version='1.0'?><rss version='2.0'><channel><title>x</title>{body}</channel></rss>".encode()


def test_google_and_direct_copy_are_one_article():
    title = "Two soldiers martyred in Bannu"
    google = fetch.parse_feed(rss([(title + " - Dawn.com", "https://news.google.com/x", "Dawn.com")], google=True))
    direct = fetch.parse_feed(rss([(title, "https://dawn.com/1", None), ("bad", "javascript:alert(1)", None)]), "Dawn")
    assert [(a["publisher"], a["url"]) for a in fetch.dedupe(google + direct)] == [("Dawn", "https://dawn.com/1")]
    reports = []
    now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    assert len(cli.ingest(reports, direct[:1], now)) == 1
    assert cli.ingest(reports, google, now) == []


@pytest.fixture
def project(tmp_path, monkeypatch):
    shutil.copytree(common.ROOT / "data", tmp_path / "data")
    (tmp_path / "data/overrides.yaml").write_text("[]\n")
    for name in ("reports.jsonl", "runs.jsonl", "publishers.json", "discarded.jsonl"):
        (tmp_path / "data" / name).unlink(missing_ok=True)
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    return tmp_path


def article(title, url="https://dawn.com/1"):
    return {"url": url, "title": title, "publisher": "Dawn", "body": "x" * 300, "source": "feed",
            "published": "2026-12-10T05:00:00Z"}


def test_sweep_is_idempotent_records_updates_and_survives_outage(project, monkeypatch):
    feed = [article("Two soldiers martyred in Bannu attack")]
    monkeypatch.setattr(fetch, "sweep_sources", lambda *a: (feed, [], True))
    args = Namespace(since=None, until=None, if_stale=None)
    now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    reports, data = project / "data/reports.jsonl", project / "docs/data.json"
    cli.sweep(args, now)
    first = (reports.read_text(), data.read_text())
    cli.sweep(args, now)
    assert reports.read_text() == first[0]
    assert json.loads(data.read_text())["incidents"] == json.loads(first[1])["incidents"]
    feed[0] = article("Three soldiers martyred in Bannu attack")  # same URL, page updated
    cli.sweep(args, now)
    assert len(reports.read_text().splitlines()) == 2
    assert json.loads(data.read_text())["totals"]["confirmed"] == 3
    assert cli.reclassify() == 0
    assert json.loads(data.read_text())["totals"]["confirmed"] == 3
    before = reports.read_text()
    monkeypatch.setattr(fetch, "sweep_sources", lambda *a: ([], ["all"], False))
    assert cli.sweep(args, now) == 1 and reports.read_text() == before


def test_correct_command(project, monkeypatch):
    monkeypatch.setattr(fetch, "sweep_sources", lambda *a: ([article("Two soldiers martyred in Bannu")], [], True))
    cli.sweep(Namespace(since=None, until=None, if_stale=None), datetime(2026, 12, 10, 12, tzinfo=timezone.utc))
    ident = json.loads((project / "docs/data.json").read_text())["incidents"][0]["id"]
    cli.main(["correct", "--action", "set_toll", "--id", ident, "--value", "4", "--reason", "ISPR statement"])
    assert json.loads((project / "docs/data.json").read_text())["totals"]["confirmed"] == 4
    with pytest.raises(SystemExit):
        cli.main(["correct", "--action", "exclude", "--id", "inc-nope", "--reason", "x"])


def test_replay_does_not_depend_on_input_order():
    reports = [report(1, 5), report(2, 8, day=11), report(3, 2, district="Kurram"),
               report(4, 2, district=None, province=None, publisher="BBC")]
    assert resolve(reports) == resolve(reports[::-1])


def test_a_later_total_cannot_dissolve_an_earlier_incident():
    base = {"district": None, "province": "Balochistan"}
    old = [report(1, 23, **base)]
    later = old + [report(2, 23, publisher="AFP", district=None, province=None, kind="rollup",
                          first_seen="2026-12-12T00:00:00Z")]
    assert [i["id"] for i in incidents(later)] == [i["id"] for i in incidents(old)]


def test_incidents_survive_every_later_sweep_of_the_real_data():
    rows = common.read_jsonl(common.ROOT / "data/reports.jsonl")
    for r in rows:
        r["first_seen"] = r["published"][:10] + "T23:59:59Z"
    known = set()
    for day in sorted({r["first_seen"] for r in rows}):
        ids = {i["id"] for i in incidents([r for r in rows if r["first_seen"] <= day])}
        assert known <= ids, day
        known = ids


@pytest.mark.parametrize("toll,kept", [(1, 2), (2, 2), (3, 1)])
def test_long_window_only_for_larger_tolls(toll, kept):
    assert len(incidents([report(1, toll), report(2, toll, day=15, publisher="BBC")])) == kept


def test_report_cannot_join_an_event_after_its_publication():
    later = report(1, 5, day=30, date_basis="stated")
    earlier = report(2, 5, day=29, district=None, publisher="Arab News")
    assert sorted(len(i["reports"]) for i in incidents([later, earlier])) == [1, 1]


def test_same_dead_named_as_police_and_fc_is_one_incident():
    (only,) = incidents([report(1, 1, branch="police"), report(2, 1, branch="police", publisher="Geo News"),
                         report(3, 1, day=11, branch="paramilitary", publisher="BBC")])
    assert (only["branch"], len(only["reports"])) == ("police", 3)


def test_unplaced_multi_district_total_goes_to_review():
    reports = [report(1, 2), report(2, 1, district="Kurram"), report(3, 1, district="Swat"),
               report(4, 3, district=None, province=None, kind="rollup", title="Three officers killed across districts")]
    found, review = resolve(reports)
    assert sum(i["toll"] for i in found) == 4 and [r["report_id"] for r in review] == ["r-004"]


def test_late_publication_allowance_does_not_run_backwards():
    base = {"district": None, "province": "Khyber Pakhtunkhwa"}
    soldiers = report(1, 5, day=31, district="South Waziristan")
    earlier = report(2, 5, day=29, publisher="Arab News", **base)
    follow = report(3, 5, day=31, publisher="Geo News", date_basis="stated", **base)
    found = incidents([{**r, "first_seen": "2027-01-01T00:00:00Z"} for r in (soldiers, earlier, follow)])
    assert {i["date"]: len(i["reports"]) for i in found} == {"2026-12-29": 1, "2026-12-31": 2}
    # the same holds if the earlier story was swept first
    found = incidents([earlier, soldiers, follow])
    assert {i["date"]: len(i["reports"]) for i in found} == {"2026-12-29": 1, "2026-12-31": 2}


@pytest.mark.parametrize("branches,label", [
    (["unspecified", "unspecified", "paramilitary"], "paramilitary"),
    (["military", "paramilitary", "paramilitary", "unspecified"], "paramilitary"),
    (["military", "paramilitary", "unspecified"], "unspecified"),
    (["unspecified", "unspecified"], "unspecified"),
])
def test_incident_branch_is_the_most_common_specific_one(branches, label):
    (only,) = incidents([report(n, 6, publisher=f"Outlet {n}", branch=b) for n, b in enumerate(branches, 1)])
    assert only["branch"] == label


def test_runs_have_the_same_key_order_after_sweep_and_rebuild():
    run = {"at": "2026-12-20T00:00:00Z", "ok": True, "fetched": 1, "new_reports": 0, "failed_sources": []}
    stored = json.loads(json.dumps(run, sort_keys=True))  # what write_jsonl leaves for rebuild to read
    now = datetime(2026, 12, 20, tzinfo=timezone.utc)
    swept, rebuilt = (build.build([], [], [r], now) for r in (run, stored))
    assert json.dumps(swept) == json.dumps(rebuilt)


def rules(found):
    return {r["id"]: r["rule"] for i in found for r in i["reports"]}


def test_each_report_records_the_branch_that_attached_it():
    reports = [report(1, 3), report(2, 3, publisher="BBC"),
               report(3, 3, publisher="AFP", district=None), report(4, 3, publisher="AP", district=None, province=None),
               report(5, 4, district="Nushki", province="Balochistan"),
               report(6, 7, publisher="Reuters", district=None, province=None, kind="rollup"),
               report(7, 9, publisher="Geo", day=20, district=None, province=None),
               report(8, 9, publisher="ARY", day=20, district="Kech", province="Balochistan",
                      first_seen="2026-12-20T12:00:00Z")]
    assert rules(incidents(reports)) == {
        "r-001": "seed", "r-002": "district", "r-003": "province", "r-004": "figure_only", "r-005": "seed",
        "r-006": "combined_total", "r-007": "late_match", "r-008": "seed"}


def test_overridden_placements_are_manual():
    reports = [report(1, 5), report(2, 2, district="Nushki", province="Balochistan"), report(3, 5, publisher="BBC")]
    ids = {i["district"]: i["id"] for i in incidents(reports)}
    assigned = incidents(reports, [override("assign_report", "r-003", ids["Nushki"])])
    assert rules(assigned)["r-003"] == "manual"
    assert rules(incidents(reports, [override("assign_report", "r-003", "new")]))["r-003"] == "manual"
    merged = incidents(reports, [override("merge", ids["Nushki"], ids["Bannu"])])
    assert rules(merged) == {"r-001": "seed", "r-002": "manual", "r-003": "district"}


def test_groups_follow_the_independent_source_clusters():
    same = "Four soldiers killed in Bannu attack"
    reports = [report(1, 3), report(2, 4, title=same), report(3, 4, publisher="BBC", title=same),
               report(4, 4, publisher="AFP"), report(5, 4, publisher="AP", title=same, funeral=True),
               report(6, 4, publisher="Geo", kind="rollup"), report(7, None, publisher="ARY", funeral=True)]
    (only,) = incidents(reports)
    group = {r["id"]: r["group"] for r in only["reports"]}
    latest = ["r-002", "r-003", "r-004"]
    assert only["independent_sources"] == len({group[i] for i in latest}) == 2
    assert group == {"r-001": 2, "r-002": 1, "r-003": 1, "r-004": 0, "r-005": 1, "r-006": None, "r-007": None}


def test_single_deaths_without_a_district_do_not_corroborate_each_other():
    first = report(1, 1, "Daily Excelsior", district=None, title="Police constable shot dead inside his home in northwest Pakistan")
    other = report(2, 1, "The Week", district=None, title="Police officer killed 2 injured in attack in northwest Pakistan")
    copy = report(3, 1, "Some Copy", district=None, title="Police constable shot dead inside his home in northwest Pakistan")
    incidents, review = resolve([first, other, copy])
    assert len(incidents) == 1 and incidents[0]["status"] == "pending"
    assert [x["report_id"] for x in review] == [other["id"]]
