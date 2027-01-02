"""Counting faults found in review, each kept from coming back. All offline."""
import json
from argparse import Namespace
from datetime import datetime, timedelta, timezone

import pytest

from pipeline import build, cli, common, fetch, overrides as corrections
from pipeline.extract import classify, event_date
from pipeline.resolve import resolve

from test_pipeline import article, incidents, override, project, report  # noqa: F401  (project is a fixture)

PUB = "2026-12-28T08:00:00Z"
NOW = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
KP = "Khyber Pakhtunkhwa"


def read(title, publisher="Dawn"):
    return classify(title, "", PUB, publisher)


def total(found):
    return sum(i["toll"] for i in found if i["status"] == "confirmed")


# ---------------------------------------------------------------- who says so

@pytest.mark.parametrize("title,publisher", [
    ("58 Pakistani soldiers killed in Kurram border clashes, says Taliban spokesman", "AFP"),
    ("Kabul: 58 Pakistani soldiers killed in clashes", "Reuters"),
    ("Mujahid says 58 Pakistani soldiers killed", "AFP"),
    ("Baloch Liberation Army: 20 Pakistani soldiers killed in Kech", "ANI News"),
    ("Baloch group says 12 soldiers killed in Kech", "ANI News"),
    ("Jeeyand Baloch says 12 soldiers killed in Kech", "ANI News"),
    ("UBA claims eight soldiers killed in Kalat", "ANI News"),
    ("Ittehad-ul-Mujahideen claims 12 soldiers killed in Bannu", "Khaama Press"),
    ("BLA kills 17 Pakistani soldiers in Kech", "The Balochistan Post"),
    ("BLA fighters kill 17 Pakistani soldiers in Kech: spokesperson", "ANI News"),
    ("6 Pakistan Coast Guard personnel killed as BLF storms Pasni headquarters", "News18"),
    ("India kills 40 Pakistani soldiers in strikes on Muridke", "ANI News"),
    ("Afghan forces kill 15 Pakistani soldiers along Durand Line, Kabul says", "Tolo News"),
    ("Afghan forces kill 58 Pakistani soldiers in retaliatory attacks", "AFP"),
    ("BLF claims responsibility for killing nine soldiers in Awaran", "The Balochistan Post"),
    ("Taliban kill 58 Pakistani soldiers in border clashes", "AFP"),
])
def test_adversary_figures_are_claims(title, publisher):
    assert read(title, publisher)["kind"] == "claim"


@pytest.mark.parametrize("title,publisher,toll", [
    ("TTP kills abducted soldier in South Waziristan", "Dawn", 1),
    ("BLA attack kills five soldiers in Kech, police say", "Arab News", 5),
    ("Pakistani Taliban attack checkpoint in Bannu, killing 6 soldiers", "Bota Sot", 6),
    ("Five soldiers martyred in Bannu; TTP claims responsibility", "Dawn", 5),
    ("Two soldiers martyred in unprovoked Indian firing along LoC: ISPR", "Dawn", 2),
    ("Two soldiers martyred in operation against TTP, said ISPR", "Dawn", 2),
    ("Five soldiers martyred in attack claimed by TTP", "Dawn", 5),
    ("Pakistani Taliban kill 4 soldiers in northwest Pakistan", "AP", 4),
    ("Taliban kill five police in northwest Pakistan", "AP", 5),
    ("Afghan firing martyrs two soldiers in Chaman: ISPR", "Dawn", 2),
])
def test_a_reported_death_is_not_mistaken_for_a_claim(title, publisher, toll):
    claim = read(title, publisher)
    assert (claim["kind"], claim["toll"]) == ("incident", toll)


def test_a_denial_is_not_a_death_report():
    claim = read("ISPR denies reports of 10 soldiers killed in Kalat")
    assert (claim["kind"], claim["toll"]) == ("ambiguous", None)


# ---------------------------------------------------------------- what counts

@pytest.mark.parametrize("title", [
    "Retired army officer shot dead in Lahore", "Former policeman shot dead in Peshawar",
    "Two cops die as police van plunges into ravine in Kohistan",
    "Three soldiers martyred as army vehicle falls into gorge in Skardu",
    "Constable crushed to death by truck in Karachi", "Cop shoots two colleagues dead in Swabi police station",
    "Terrorist involved in martyrdom of DSP killed in Lakki Marwat",
    "Mastermind of attack that martyred seven soldiers killed in North Waziristan",
])
def test_not_line_of_duty_goes_to_review(title):
    assert read(title)["kind"] == "ambiguous"


@pytest.mark.parametrize("title,toll", [
    ("Two Pakistani peacekeepers martyred in Congo", 2), ("Navy sailor martyred in Gwadar attack", 1),
    ("PAF airman martyred in Mianwali base attack", 1), ("Brigadier martyred in South Waziristan clash", 1),
    ("Constable Bilal shaheed in Peshawar firing", 1), ("Abducted policeman found dead in Tank", 1),
    ("Bodies of three abducted FC personnel found in Khyber", 3), ("A dozen soldiers killed in northwest Pakistan", 12),
    ("DSP, two gunmen martyred in Bannu attack", 3), ("DSP martyred along with two guards in Lakki Marwat", 3),
    ("Lt Col, major among six martyred in Orakzai operation", 6), ("Hawaldar, two sepoys martyred in Spinwam", 3),
    ("Death toll in Bannu checkpost attack climbs to nine soldiers", 9),
    ("Army soldier on leave shot dead in Lakki Marwat", 1), ("Off-duty FC soldier kidnapped, killed in Karak", 1),
    ("Soldier martyred in Bannu laid to rest in Chakwal", 1),
    ("Militants kill soldier in third attack this month in Bannu", 1),
    ("Army foils record infiltration bid; soldier martyred in Kurram", 1),
    ("Three soldiers martyred in Bannu as Pakistan strikes Afghanistan", 3),
])
def test_wording_that_was_missed(title, toll):
    claim = read(title)
    assert (claim["kind"], claim["toll"]) == ("incident", toll)


@pytest.mark.parametrize("title", [
    "Two soldiers martyred in Bannu, cop shot dead in Karak", "Cop martyred in Bannu, soldier in Kurram",
])
def test_two_events_in_one_headline_add_nothing(title):
    assert read(title)["kind"] == "rollup"


@pytest.mark.parametrize("title,publisher", [
    ("Two soldiers killed in Poonch gunfight", "Reuters"),
    ("Constable killed in Hyderabad chain-snatching attack", "The Hindu"),
    ("Two Soldiers Killed as Tank Hits Mine in Gaza", "Reuters"),
    ("Punjab Police constable shot dead in Ludhiana", "The Tribune"),
    ("Two policemen killed in Khar firing in Mumbai", "NDTV"),
])
def test_places_abroad_that_share_a_name(title, publisher):
    assert read(title, publisher) is None


def test_a_coming_weekday_is_not_the_event_date():
    assert event_date("Cop killed ahead of Monday drive", PUB) == ("2026-12-28", "published")


# ---------------------------------------------------------------- matching

def test_sweep_timing_cannot_change_the_result():
    """The real reports, as if fetched all at once, daily, 12-hourly and hourly."""
    rows = common.read_jsonl(common.ROOT / "data/reports.jsonl")
    entries = cli.load_overrides()

    def fetched(every):
        def at(published):
            when = common.parse_iso(published).replace(minute=0, second=0)
            return common.iso(when + timedelta(hours=every - when.hour % every))
        return resolve([{**r, "first_seen": at(r["published"]) if every else "2027-01-02T00:00:00Z"} for r in rows],
                       entries)

    first = fetched(0)
    for every in (24, 12, 1):
        assert fetched(every) == first, every


def test_a_smaller_later_event_never_lowers_or_vanishes():
    found, review = resolve([report(1, 5), report(2, 1, day=11)])
    assert total(found) == 5 and [r["report_id"] for r in review] == ["r-002"]
    (only,) = incidents([report(1, 5), report(2, 1, publisher="Dawn")])  # same day: a lagging count
    assert only["toll"] == 5


def test_only_a_correction_lowers_an_outlets_figure():
    (only,) = incidents([report(1, 5), report(2, 4, title="Corrected: four soldiers killed in Bannu")])
    assert only["toll"] == 4


def test_a_district_report_with_a_smaller_figure_is_not_absorbed_by_a_province_one():
    found = incidents([report(1, 5, day=29, district=None), report(2, 2, day=30, district="Mohmand",
                                                                   publisher="Geo News")])
    assert sorted(i["toll"] for i in found) == [2, 5]


def test_a_late_rise_beats_an_older_majority():
    many = [report(n, 5, publisher=f"Outlet {n}") for n in range(1, 9)]
    (only,) = incidents(many + [report(9, 6, publisher="Reuters", day=11)])
    assert only["toll"] == 6
    rises = [report(n, 6, publisher=f"Late {n}", day=11, title=f"Toll rises to six says desk {n * 7}") for n in (1, 2)]
    assert incidents(many + rises)[0]["toll"] == 6
    assert incidents(many + [report(9, 9, publisher="Tiny Blog", day=11)])[0]["toll"] == 5


def test_a_total_published_first_is_not_counted_twice():
    parts = [report(2, 4, day=11, publisher="Geo News"), report(3, 3, day=11, district="Tank", publisher="BBC")]
    found = incidents([report(1, 7, district=None), *parts])
    assert total(found) == 7 and len(found) == 2


def test_one_event_under_two_districts_is_held():
    found = incidents([report(1, 5, district="South Waziristan"), report(2, 5, publisher="Geo News", district="South Waziristan"),
                       report(3, 5, publisher="The Nation", district="Tank")])
    assert total(found) == 5 and [i["flags"] for i in found if i["status"] == "pending"] == [
        ["single_source", "possible_duplicate"]]


def test_a_repeat_of_a_single_death_days_later_joins_it():
    first = report(1, 1, title="Constable Basit martyred in Kohat", district="Kohat")
    later = report(2, 1, day=15, publisher="Geo News", title="Kohat remembers Constable Basit shot at post",
                   district="Kohat")
    other = report(3, 1, day=15, publisher="BBC", title="Constable Arif martyred in Kohat", district="Kohat")
    assert len(incidents([first, later])) == 1 and len(incidents([first, other])) == 2


def test_an_excluded_incident_does_not_swallow_new_events():
    first = report(1, 2)
    ident = incidents([first])[0]["id"]
    entry = {**override("exclude", ident), "reports": [first["id"]]}
    found = incidents([first, report(2, 3, day=12, publisher="BBC")], [entry])
    assert sorted(i["status"] for i in found) == ["confirmed", "excluded"]


# ---------------------------------------------------------------- corrections

def test_overrides_follow_their_reports_when_the_id_changes():
    reports = [report(1, 5), report(2, 5, publisher="BBC")]
    ident = incidents(reports)[0]["id"]
    entries = [{**override("set_toll", ident, 7), "reports": ["r-001", "r-002"]}, override("reject_report", "r-001")]
    (only,) = incidents(reports, entries)
    assert only["id"] != ident and only["toll"] == 7


def test_merges_chain_and_carry_earlier_corrections():
    reports = [report(1, 5), report(2, 2, district="Kurram"), report(3, 3, district="Swat")]
    ids = {i["district"]: i["id"] for i in incidents(reports)}
    found, review = resolve(reports, [
        override("set_toll", ids["Swat"], 4), override("merge", ids["Swat"], ids["Kurram"]),
        override("merge", ids["Kurram"], ids["Bannu"]), override("note", ids["Swat"])])
    assert [i["id"] for i in found] == [ids["Bannu"]] and found[0]["toll"] == 4 and not review


@pytest.mark.parametrize("entry", [
    {"action": "set_date", "id": "inc-x", "value": "2036-01-01", "reason": "r"},
    {"action": "set_location", "id": "inc-x", "value": "zzz", "reason": "r"},
    {"action": "set_toll", "id": "inc-x", "value": "three", "reason": "r"},
    {"action": "remove", "id": "inc-x", "reason": "r"},
    {"action": "exclude", "id": "inc-x"},
    {"action": "exclude", "reason": "r"},
    "nonsense",
])
def test_a_bad_entry_is_skipped_and_reported(entry):
    found, review = resolve([report(1, 5)], [entry])
    assert total(found) == 5 and [r["type"] for r in review] == ["override_problem"]


def test_a_broken_file_keeps_its_good_entries_and_unquoted_dates_work():
    text = ("# comment\n- action: note\n  id: inc-a\n  reason: ok\n  at: 2026-12-20\n"
            "- action: note\n  id: inc-b\n   reason: badly indented\n")
    entries, _ = corrections.parse(text)
    good, problems = corrections.load(entries, [report(1, 5)])
    assert [o["id"] for o in good] == ["inc-a"] and good[0]["at"] == "2026-12-20" and len(problems) == 1


def test_a_date_before_tracking_takes_the_incident_out():
    data = build.build([report(1, 5)], [], [], NOW)
    entry = override("set_date", data["incidents"][0]["id"], "2026-11-30")
    after = build.build([report(1, 5)], [entry], [], NOW)
    assert after["totals"]["confirmed"] == 0 and after["incidents"][0]["status"] == "excluded"


def test_one_article_can_create_several_incidents():
    rollup = report(1, 3, district=None, province=None, kind="rollup")
    entries = [override("create", "r-001", f"1, {d}, {KP}") for d in ("Bannu", "Orakzai")]
    found = incidents([rollup], entries)
    assert sorted(i["district"] for i in found) == ["Bannu", "Orakzai"] and total(found) == 2
    assert len({i["id"] for i in found}) == 2


def swept(project, monkeypatch, feed, ok=True, failed=(), now=NOW):
    monkeypatch.setattr(fetch, "sweep_sources", lambda *a: (list(feed), list(failed), ok))
    return cli.sweep(Namespace(since=None, until=None, if_stale=None), now)


def published(project):
    return json.loads((project / "docs/data.json").read_text())


def test_correct_rejects_bad_input_without_touching_the_file(project, monkeypatch):
    swept(project, monkeypatch, [article("Two soldiers martyred in Bannu")])
    ident = published(project)["incidents"][0]["id"]
    path = project / "data/overrides.yaml"
    for action, value in (("set_date", "2036-01-01"), ("set_location", "Bannu, Balochisan"), ("merge", ident),
                          ("set_toll", "0")):
        with pytest.raises(SystemExit):
            cli.main(["correct", "--action", action, "--id", ident, "--value", value, "--reason", "x"])
    assert path.read_text() == "[]\n"
    args = ["correct", "--action", "set_date", "--id", ident, "--value", "2026-11-30", "--reason", "earlier"]
    assert cli.main(args) == 0
    once = path.read_text()
    assert cli.main(args) == 0 and path.read_text() == once  # a retried correction is recorded once
    assert published(project)["totals"]["confirmed"] == 0 and cli.main(["check"]) == 0


def test_a_newer_version_of_a_page_supersedes_the_older(project, monkeypatch):
    swept(project, monkeypatch, [article("Two soldiers martyred in Bannu")])
    swept(project, monkeypatch, [article("Two soldiers martyred in Lakki Marwat")])
    data = published(project)
    assert data["totals"]["confirmed"] == 2 and [i["district"] for i in data["incidents"]] == ["Lakki Marwat"]
    swept(project, monkeypatch, [article("Two soldiers injured in Lakki Marwat")])
    assert published(project)["totals"]["confirmed"] == 0
    rows = common.read_jsonl(project / "data/reports.jsonl")
    assert len(rows) == 2 and all(r["superseded"] for r in rows)  # kept on record
    day = json.loads((project / "docs/days/2026-12-10.json").read_text())
    assert [a["outcome"] for a in day["articles"]] == ["superseded", "superseded"]
    swept(project, monkeypatch, [article("Two soldiers martyred in Bannu")])
    assert published(project)["totals"]["confirmed"] == 2


def test_a_failed_update_is_recorded_and_does_not_reset_the_clock(project, monkeypatch):
    swept(project, monkeypatch, [article("Two soldiers martyred in Bannu")])
    before = published(project)
    later = NOW + timedelta(hours=12)
    assert swept(project, monkeypatch, [], ok=False, failed=["x"], now=later) == cli.RECORDED_FAILURE
    after = published(project)
    assert after["last_sweep_at"] == before["last_sweep_at"] and after["incidents"] == before["incidents"]
    assert after["runs"][-1]["ok"] is False and after["runs"][-1]["reason"]
    failed = [f"source {n}" for n in range(15)]
    assert swept(project, monkeypatch, [article("Two soldiers martyred in Bannu")], failed=failed,
                 now=later) == cli.RECORDED_FAILURE
    assert published(project)["last_sweep_at"] == before["last_sweep_at"]


def test_the_lookback_covers_the_gap_since_the_last_good_update():
    good = [{"at": common.iso(NOW - timedelta(days=10)), "ok": True}]
    assert cli.lookback_days(good, NOW) == 12
    assert cli.lookback_days([{"at": "2025-01-01T00:00:00Z", "ok": True}], NOW) == cli.MAX_LOOKBACK
    assert cli.lookback_days([], NOW) == common.config()["lookback_days"]


@pytest.mark.parametrize("items,searches_fail,usable", [(200, False, True), (3, False, False), (200, True, False)])
def test_too_few_items_or_failed_searches_are_unusable(monkeypatch, items, searches_fail, usable):
    def get(url):
        if searches_fail and "news.google" in url:
            raise OSError
        return url

    monkeypatch.setattr(fetch, "get", get)
    monkeypatch.setattr(fetch, "parse_feed", lambda content, publisher=None: [
        {"url": f"{content}{n}", "title": f"{content}{n}", "publisher": "x", "body": "", "source": "feed",
         "published": PUB} for n in range(items if publisher or items < 10 else 20)])
    assert fetch.sweep_sources()[2] is usable


def test_rejected_as_abroad_is_never_promoted(project):
    row = {"id": "d-1", "title": "Five soldiers killed in militant attack", "publisher": "Dawn",
           "url": "https://dawn.com/9", "published": "2026-12-10T05:00:00Z",
           "why": "The article does not appear to be about Pakistan."}
    common.write_jsonl(project / "data/discarded.jsonl", [row])
    assert cli.promote_discarded([], NOW) == []


def test_a_rebuild_that_changes_nothing_leaves_the_file_alone(tmp_path):
    for hour in (1, 2):
        data = build.build([report(1, 5)], [], [], NOW.replace(hour=hour))
        build.write(data, tmp_path, {})
    assert json.loads((tmp_path / "data.json").read_text())["generated_at"] == "2026-12-10T01:00:00Z"


def test_one_name_per_outlet_and_spreadsheet_guard():
    assert {common.canonical_publisher(n) for n in ("samaa tv", "Samaa TV", "SAMAA TV")} == {"SAMAA TV"}
    assert common.canonical_publisher("24NewsHD") == "24 News HD"
    assert build._cell("  =1+1").startswith("'") and build._cell("\uff1dx").startswith("'")


def test_private_addresses_are_not_fetched():
    with pytest.raises(ValueError):
        fetch.get("http://127.0.0.1/feed")


# ---------------------------------------------------------------- two single deaths in one district

@pytest.mark.parametrize("first,second,count,reviewed", [
    # different victims
    ("Constable Basit martyred in Bannu attack", "Constable Rahimullah martyred in Bannu attack", 2, 0),
    # the same victim under two spellings
    ("Constable Muhammad Saifullah martyred in Bannu", "Constable Saif Ullah martyred in Bannu", 1, 0),
    # different posts, no names: a person decides
    ("Policeman martyred in attack on Mazanga police station in Bannu",
     "Policeman martyred in attack on Fateh Khel checkpost in Bannu", 1, 1),
    # different ranks, and a soldier against a policeman
    ("Constable martyred in Bannu shooting", "ASI martyred in Bannu shooting", 1, 1),
    ("Policeman martyred in Bannu", "Soldier martyred in Bannu", 1, 1),
    # nothing tells them apart: the same death reported twice
    ("Policeman martyred in Bannu attack", "Policeman shot dead by militants in Bannu", 1, 0),
])
def test_two_single_deaths_in_a_district_are_not_silently_merged(first, second, count, reviewed):
    branch = lambda t: "military" if t.startswith("Soldier") else "police"
    found, review = resolve([report(1, 1, title=first, branch=branch(first)),
                             report(2, 1, title=second, branch=branch(second), publisher="BBC", day=11)])
    assert len(found) == count
    assert sum(x["type"] == "unmatched" for x in review) == reviewed


# ---------------------------------------------------------------- headlines misread in the 2026 backfill

@pytest.mark.parametrize("title,publisher,kind,toll", [
    ("'15 outposts captured, 40 Pak soldiers killed': Afghan Taliban launches big offensive",
     "The Times of India", "claim", None),
    ("Baloch rebels kill over 80 Pak troops, Afghan shells blast Pak border in Munir nightmare", "WION", "claim", None),
    ("Over 80 Pakistani Troops Killed, 18 Taken Hostage In Attack By Baloch Rebels", "NDTV", "claim", None),
    ("Baloch rebels unveil women combat unit, claim 9 Pak soldiers killed in attacks", "India Today", "claim", None),
    ("45 Pakistani soldiers killed in Balochistan in 4th attack this month; BLA claims responsibility",
     "ThePrint", "claim", None),
    ("14 Pakistani soldiers killed after military post falls along Durand line: MoD", "Ariana News", "claim", None),
    ("Six Pakistani soldiers killed in clashes with Afghan forces in Kandahar", "Ariana News", "claim", None),
    ("Pakistan says 42 security personnel killed in Balochistan attacks this week", "Reuters", "recap", None),
    ("38 security personnel martyred, 54 terrorists neutralised in recent Balochistan attacks: DG ISPR",
     "Dawn", "recap", None),
    ("22 military personnel killed in Pakistan Army Mi-17 chopper crash in Balochistan", "India Today",
     "ambiguous", None),
    ("Pilot, naval officer killed in Pakistan military aircraft crash", "Pajhwok Afghan News", "ambiguous", None),
    ("Pakistan bomb blast on army train in Quetta kills at least 24 soldiers and civilians",
     "The Economic Times", "ambiguous", None),
    ("Pakistan Army Major among two Martyred in Balochistan Drone Attack: ISPR", "Daily Pakistan", "incident", 2),
    ("Three Lahore cops embrace martyrdom in separate criminal firing incidents", "Pakistan Today", "incident", 3),
    ("DSP among 4 CTD, police personnel martyred in Karak attack", "The Express Tribune", "incident", 4),
    ("Two martyred policemen laid to rest with full state honours in DI Khan",
     "Associated Press of Pakistan", "incident", 2),
    ("Balochistan's First Female Police Officer Malik Naz Martyred Fighting Terrorists in Khuzdar",
     "The Balochistan Post", "incident", 1),
    ("Major Hafiz Ihsan Elahi martyred leading anti-terror operation in Waziristan: ISPR", "Islamabad Post",
     "incident", 1),
    ("44 Afghan Taliban operatives killed, 2 Pakistan security personnel martyred during ongoing border clashes: "
     "Attaullah Tarar", "Dawn", "incident", 2),
])
def test_backfill_headlines(title, publisher, kind, toll):
    claim = classify(title, "", "2026-08-10T08:00:00Z", publisher)
    assert claim["kind"] == kind, claim
    if toll:
        assert claim["toll"] == toll


def test_a_province_only_version_of_a_large_event_is_not_counted_twice():
    found = incidents([report(1, 6, district="Tank"), report(2, 6, district="Tank", publisher="Geo News"),
                       report(3, 7, district=None, publisher="Reuters"),
                       report(4, 7, district=None, publisher="BBC", title="7 police killed in KP blast")])
    assert [(i["district"], i["toll"]) for i in found] == [("Tank", 7)]


def test_a_police_site_in_a_rising_toll_is_not_the_dead():
    claim = read("Death toll from Kohat Police Lines blast rises to 22, over 100 injured")
    assert claim is None or claim["toll"] is None


@pytest.mark.parametrize("title,publisher,kind", [
    ("BLF Women's Unit Claims 9 Pakistani Personnel Killed in Balochistan", "Mathrubhumi", "claim"),
    ("Balochistan: 10 Pakistani Military Personnel and two BLA fighters Killed in Chagai Clash", "Balochwarna", "claim"),
    ("Widespread Clashes in Pakistan, 255 Killed Including 22 Soldiers", "Bd24live", "recap"),
])
def test_more_backfill_headlines(title, publisher, kind):
    assert read(title, publisher)["kind"] == kind


def test_the_government_is_not_a_district():
    assert read("270 Taliban, 12 Pak soldiers killed as Islamabad declares open war on Kabul", "Reuters")["district"] is None


def test_a_large_attack_after_a_single_death_in_the_district_is_a_new_event():
    found = incidents([report(1, 1, district="Bajaur"), report(2, 11, district="Bajaur", day=11, publisher="AP")])
    assert sorted(i["toll"] for i in found) == [1, 11]


def test_a_figure_given_elsewhere_as_a_total_of_several_days_is_not_an_event():
    week = report(1, 38, district=None, kind="recap", why="round-up")
    again = report(2, 38, district=None, publisher="Anadolu", day=11)
    found, review = resolve([week, again])
    assert not found and "several days" in review[0]["why"]


@pytest.mark.parametrize("title,toll", [
    ("Two policemen deployed with polio teams martyred in KP's Bajaur", 2),
    ("11 Policemen, Including DSP, Killed in Kohat Ambush; 18 Militants Eliminated", 11),
    ("Constable Kidnapped and Martyred by Armed Men in Bannu", 1),
    ("Rangers Officer Martyred, four JAAC members killed in Rawalakot Attack", 1),
    ("Ranger killed in Azad Kashmir road-clearing operation", 1),
    ("Constable injured in attack on checkpost succumbs to wounds in Charsadda", 1),
    ("Captain from Sialkot martyred during Ziarat recovery operation", 1),
    ("Terrorist attack on joint police checkpost in KP's Tank martyrs 15, including 14 security personnel: ISPR", 14),
])
def test_more_deaths_once_missed(title, toll):
    claim = read(title)
    assert (claim["kind"], claim["toll"]) == ("incident", toll)


def test_a_small_combined_total_does_not_swallow_other_reports_of_the_same_figure():
    total_ = report(1, 1, district=None, province="Sindh", kind="rollup")
    other = report(2, 1, district=None, publisher="BBC", province="Balochistan", title="Army major martyred")
    (only,) = incidents([total_, other])
    assert only["province"] == "Balochistan"


def test_deaths_over_a_period_of_unrest_are_a_round_up():
    title = "AJK information secretary says 7 law enforcement personnel martyred in recent unrest"
    assert read(title)["kind"] == "recap"


def test_officers_among_a_security_total_are_not_added_to_it():
    title = "Pakistan: In TTP attack, 2 Army officers among 10 security personnel killed in Ziarat area"
    assert read(title)["toll"] == 10


def test_ranks_named_among_a_total_are_not_added_to_it():
    assert read("DSP, inspector among 6 policemen martyred in Kohat terrorist attack")["toll"] == 6
