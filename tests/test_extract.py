"""Headline reading. Most cases are traps seen in real coverage."""
import pytest

from pipeline.extract import classify, places

PUB = "2026-12-20T05:00:00Z"  # a Sunday


def read(title, body="", publisher="Dawn", published=PUB):
    return classify(title, body, published, publisher)


@pytest.mark.parametrize("title,toll", [
    ("Five soldiers martyred, 22 terrorists including wanted commander killed in K-P operations", 5),
    ("18 security personnel martyred, 23 terrorists killed in Noshki operations", 18),
    ("23 terrorists killed, 18 soldiers martyred in Noshki operations: ISPR", 18),
    ("Pakistan says 18 soldiers killed in Balochistan, bringing toll to 23", 18),
    ("18 Security Personnel Martyred, 23 Militants Killed in Nushki Clashes", 18),
    ("Six ANF personnel martyred, 16 terrorists killed in Balochistan IBOs: ISPR", 6),
    ("Militants martyr five security personnel in KP", 5),
    ("Policeman guarding polio team martyred in Bajaur firing attack", 1),
    ("Militants attack Pakistani navy base, killing 10 civilians, soldier", 1),
    ("Police constable woman killed in separate attack in Bannu", 1),
    ("Police official among three killed in Peshawar attack", 1),
    ("Three Martyred in Gun Attack in Dera Ismail Khan, Including Police Driver", 1),
    ("Constable martyred in encounter with robbers in Karachi", 1),
    ("Cop martyred, 3 injured in terrorist attack on Lakki Marwat checkpost", 1),
    ("Police Constable Farooq martyred in Dera Ismail Khan", 1),
    ("Major Gohar Abbas martyred in Bajaur", 1),
    ("Major among 5 soldiers martyred in Kech IED blast", 5),
    ("Cop among three shot dead in Quetta", 1),
    ("10 dead including 3 soldiers in Pakistan blast", 3),
    ("Two soldiers among five killed in Tank", 2),
    ("Army Major, soldier martyred in Kurram", 2),
    ("Seven security personnel including five soldiers martyred in Mastung", 7),
    ("Gunmen kill two policemen in Bannu", 2),
    ("Attack on police post in Bannu kills cop", 1),
    ("At least eight Pakistani soldiers killed in militant attack", 8),
    ("Two cops, civilian killed in Hangu attack", 2),
    ("Death toll of soldiers in Pakistan attack rises to 8", 8),
    ("18 soldiers, 23 militants killed in Pakistan clashes", 18),
    ("Levies official shot dead in Mastung", 1),
    ("Soldier embraces martyrdom in Zhob", 1),
    ("Another soldier succumbs to injuries in North Waziristan", 1),
])
def test_counted(title, toll):
    claim = read(title)
    assert (claim["kind"], claim["toll"]) == ("incident", toll)


@pytest.mark.parametrize("title,kinds", [
    ("18 soldiers martyred in Noshki attack, 5 in KP operations; 45 terrorists killed: ISPR", {"rollup"}),
    ("Pakistan says 23 soldiers, 45 fighters killed in two border provinces", {"rollup"}),
    ("Afghanistan claims 24 Pakistani personnel killed or wounded in retaliatory strikes", {"claim"}),
    ("Afghanistan attacks Pakistan Army bases in Balochistan, kills 24 soldiers", {"claim"}),
    ("Over 23 Pakistani personnel killed in 20 attacks across Balochistan, says BLA", {"claim", "recap"}),
    ("Over 100 Pakistani personnel killed in Gwadar, claims Balochistan Liberation Front", {"claim"}),
    ("BLA claims responsibility for 19 attacks, says 35 Pakistani personnel killed", {"claim", "recap"}),
    ("Cop and son shot dead in Gilgit", {"ambiguous"}),
    ("Policeman shot dead over old dispute in Mardan", {"ambiguous"}),
    ("Police official among three killed in Dera attack", {"ambiguous"}),
    ("Three police officers killed across districts", {"rollup"}),
    ("TTP's Major Assault: 10 Police Personnel Abducted, 2 Killed", {"ambiguous"}),
    ("5 killed in attack on Pakistan police vehicle", {"ambiguous"}),
    ("Policeman dies as colleague's pistol goes off accidentally in Karachi", {"ambiguous"}),
    ("254 Pakistani police personnel killed, 552 injured in KP this year", {"recap"}),
    ("Fact Check: 10 soldiers killed in Bannu", {"opinion"}),
    ("100 Pakistani troops killed near Gwadar? Baloch strike raises stakes", {"opinion"}),
])
def test_not_counted_directly(title, kinds):
    assert read(title)["kind"] in kinds


@pytest.mark.parametrize("title", [
    "Four terrorists killed as police foil attack",
    "KP reports 130 terrorism cases in November",
    "Pakistan Says It Killed Record 4,813 Militants in 2026",
    "FIA, Sindh police chiefs asked to probe missing person's killing",
    "Soldiers kill 10 militants in North Waziristan",
    "Police shot dead two robbers in Karachi",
    "Suspect in cop's killing shot dead in Lahore",
    "Afghan soldiers killed in Pakistan strikes",
    "Three security personnel killed in Pakistani airstrike in Afghanistan's Nimroz",
    "Pakistan stikes Afghanistan's Nimroz province; 3 security personnel killed",
    "Indian soldiers killed in Kashmir clash",
    "Australian soldier killed in Pakistan mine attack",
    "6 soldiers killed in military helicopter crash in Indonesia",
    "Barnegat police officer killed in overnight shooting",
])
def test_irrelevant(title):
    claim = read(title)
    assert claim is None or claim["toll"] is None


def test_what_happened_explainer_is_not_counted():
    claim = read("Pakistan loses 23 soldiers in clashes: What happened?")
    assert claim is None or claim["kind"] == "opinion"


def test_place_branch_and_date():
    claim = read("Two FC men martyred in Panjgur on Friday")
    assert (claim["district"], claim["province"], claim["branch"]) == ("Panjgur", "Balochistan", "paramilitary")
    assert (claim["date"], claim["date_basis"]) == ("2026-12-18", "stated")
    assert read("Two FC men martyred in Panjgur", published="2026-12-19T20:00:00Z")["date"] == "2026-12-20"


def test_earlier_attack_in_headline_is_not_the_location():
    assert read("Eight soldiers killed in Balochistan ambush days after Reko Diq attack")["district"] is None


def test_body_supplies_figure_and_excerpt_is_enough_to_reclassify():
    body = "QUETTA: At least five soldiers, including a major, were martyred in Kech on Saturday. " + "More. " * 100
    claim = read("Soldiers martyred in Balochistan attack", body)
    assert (claim["toll"], claim["district"], claim["date"]) == (5, "Kech", "2026-12-19")
    assert len(claim["excerpt"]) <= 300
    assert read("Soldiers martyred in Balochistan attack", claim["excerpt"]) == claim


def test_headline_figure_beats_body_and_background_is_ignored():
    body = "Last week, 12 soldiers were killed in Kurram. A soldier was martyred in Bannu."
    assert read("Two soldiers martyred in Bannu", body)["toll"] == 2
    assert read("Attack on check post in Bannu", body)["toll"] == 1


def test_funeral_is_marked():
    assert read("Martyred constable laid to rest in Bannu")["funeral"]


def test_other_events_mentioned_in_the_body_are_not_this_article():
    body = "On the same day, the military said five security personnel were martyred elsewhere."
    assert read("Security forces kill two terrorists in Balochistan operation", body) is None


@pytest.mark.parametrize("phrase,province", [
    ("Pakistan's northwest", "Khyber Pakhtunkhwa"), ("northwestern Pakistan", "Khyber Pakhtunkhwa"),
    ("north-west Pakistan", "Khyber Pakhtunkhwa"), ("southwest Pakistan", "Balochistan"),
    ("Pakistan's southwest", "Balochistan"),
])
def test_regions_give_the_province(phrase, province):
    assert read(f"Four soldiers killed in {phrase}")["province"] == province


def test_police_official_among_the_dead_is_police():
    assert read("Police official among three killed in Peshawar attack")["branch"] == "police"


@pytest.mark.parametrize("title,kind,toll,branch", [
    ("Gunmen Ambush Police Van In Pakistan's Khyber Pakhtunkhwa, 5 Officers Dead", "incident", 5, "police"),
    ("5 members of security forces killed in militant attack in Pakistan", "incident", 5, "unspecified"),
    ("22 TTP Terrorists Killed and Five Pakistani Soldiers Die in Operations in Khyber Pakhtunkhwa",
     "incident", 5, "military"),
    ("Pakistan Says 45 Militants, 23 Soldiers Die in Balochistan, KP Clashes", "rollup", 23, "military"),
    ("Pakistan military operations kill 45 militants and 23 soldiers", "rollup", 23, "military"),
    ("68, including 23 soldiers, killed in Pakistan operations, clashes", "rollup", 23, "military"),
    ("18 Brave Sons of Pak Army embrace Martyrdom in Balochistan's Noshki Operation", "incident", 18, "military"),
    ("Kohat DPO visits family of police official killed confronting terrorists", "incident", 1, "police"),
    ("Gunmen kill six anti-narcotics personnel in southwestern Pakistan", "incident", 6, "paramilitary"),
    ("Military says 16 militants killed after six anti-narcotics officers slain in Balochistan",
     "incident", 6, "paramilitary"),
    ("Police officer killed 2 injured in attack in northwest Pakistan", "incident", 1, "police"),
    ("Attack on police post kills one officer, injures four others in Azad Kashmir", "incident", 1, "police"),
    ("Pakistan operation in Kurram kills eight TTP terrorists, three Army officers", "incident", 3, "military"),
])
def test_headlines_the_discard_log_showed_as_misread(title, kind, toll, branch):
    claim = classify(title, "", "2026-12-31T08:00:00Z", "UrduPoint")
    assert (claim["kind"], claim["toll"], claim["branch"]) == (kind, toll, branch)
    assert claim["funeral"] == ("family" in title)


@pytest.mark.parametrize("title", [
    "Two suspects in constable's killing killed in alleged police encounter in Vehari",
    "Suspect in killing of two policemen arrested in Peshawar",
    "Police kill killers of constable in Bannu encounter",
    "Militant, who had martyred Army colonel, killed in South Waziristan action",
    "Terrorist who killed two policemen arrested in Tank",
])
def test_an_earlier_killing_mentioned_in_passing_counts_nothing(title):
    claim = classify(title, "", "2026-12-31T08:00:00Z", "UrduPoint")
    assert (claim["kind"], claim["toll"], claim["why"]) == ("ambiguous", None, "refers to an earlier killing")


@pytest.mark.parametrize("title", [
    "Security forces kill 5 militants and arrest 2 soldiers impersonators in Bannu",
    "Army operation kills 5 terrorists, weapons recovered in Bannu",
    "Son of police constable killed in Peshawar",
])
def test_militant_and_relative_deaths_stay_uncounted(title):
    claim = classify(title, "", "2026-12-31T08:00:00Z", "Dawn")
    assert not claim or not claim["toll"]


@pytest.mark.parametrize("town,district,province", [
    ("Vehari", "Vehari", "Punjab"), ("Khanewal", "Khanewal", "Punjab"), ("Burewala", "Vehari", "Punjab"),
    ("Mirpur Khas", "Mirpur Khas", "Sindh"), ("Mirpur", "Mirpur", "Azad Jammu and Kashmir"),
    ("Thatta", "Thatta", "Sindh"),
])
def test_gazetteer_covers_punjab_and_sindh(town, district, province):
    assert places(f"Constable shot dead in {town}")[0] == {(district, province)}
