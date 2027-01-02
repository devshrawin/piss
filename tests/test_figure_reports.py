"""Reader reports: the form, the fetch rules, each correction end to end, and the two workflows' decisions."""
import base64
import json
import re
import urllib.error
from datetime import datetime, timezone

import pytest
import yaml

from pipeline import build, cli, common, figure_reports as fr, links, overrides as corrections

NOW = datetime(2026, 12, 20, 12, tzinfo=timezone.utc)
FORM = yaml.safe_load((common.ROOT / ".github/ISSUE_TEMPLATE/report-figure.yml").read_text(encoding="utf-8"))


def form(record, problem="number of deaths is wrong", value="4", sources="https://www.dawn.com/news/900",
         details="", checked=True, page=""):
    """The markdown GitHub writes for this form, built from the template's own labels."""
    answers = {"record": record, "problem": problem, "correct_value": value, "sources": sources, "page": page,
               "details": details}
    out = []
    for field in FORM["body"][1:]:
        label = field["attributes"]["label"]
        if field["id"] == "confirm":
            box = field["attributes"]["options"][0]["label"]
            out.append(f"### {label}\n\n- [{'X' if checked else ' '}] {box}")
        else:
            out.append(f"### {label}\n\n{answers[field['id']] or '_No response_'}")
    return "\n\n".join(out)


def story(n, title, publisher="Dawn", district="Bannu", day=10, toll=2, kind="incident", **extra):
    host = {"Dawn": "www.dawn.com", "Geo News": "www.geo.tv"}[publisher]
    stamp = f"2026-12-{day:02d}T05:0{n}:00Z"
    return {"id": f"r-{n:03d}", "url": f"https://{host}/news/{n}", "direct_url": f"https://{host}/news/{n}",
            "publisher": publisher, "title": title, "published": stamp, "first_seen": stamp, "kind": kind,
            "toll": toll, "branch": "military", "district": district, "province": "Khyber Pakhtunkhwa",
            "date": f"2026-12-{day:02d}", "date_basis": "published", "funeral": False, "why": "", "excerpt": "",
            "source": "feed", "link_tries": 0, **extra}


@pytest.fixture
def project(tmp_path, monkeypatch):
    (tmp_path / "data").mkdir()
    (tmp_path / "data/overrides.yaml").write_text("[]\n")
    common.write_jsonl(tmp_path / "data/reports.jsonl", [
        story(1, "Two soldiers martyred in Bannu attack"),
        story(2, "Three soldiers martyred in Kurram ambush", district="Kurram", day=14, toll=3),
        story(3, "Soldiers dead in Karak, says source", district="Karak", day=16, toll=None, kind="ambiguous")])
    monkeypatch.setattr(cli, "ROOT", tmp_path)
    monkeypatch.setattr(fr, "ROOT", tmp_path)
    cli.main(["rebuild"])
    return tmp_path


def state(project):
    return fr.load(project, NOW)


def incident(project, district):
    return next((i for i in state(project)["incidents"].values() if i["district"] == district), None)


def page(title, published="2026-12-10T06:00:00Z", text=None):
    text = text or f"{title}. Officials said on Thursday that the attack is being investigated by the authorities."
    return (f'<html><head><meta property="og:title" content="{title}">'
            f'<meta property="article:published_time" content="{published}"></head>'
            f"<body><article><p>{text}</p></article></body></html>").encode()


def web(pages):
    def get(url):
        found = pages.get(url)
        if found is None:
            return 404, {}, b""
        return found if isinstance(found, tuple) else (200, {}, found)
    return get


def issue(body, number=7, **extra):
    return {"number": number, "body": body, "state": "open", "user": {"login": "reader"},
            "labels": [{"name": fr.REPORT_LABEL}], "updated_at": "2026-12-20T10:00:00Z", **extra}


def check(body, pages=None, **kwargs):
    default = {"https://www.dawn.com/news/900": page("Four soldiers martyred in Bannu attack")}
    return fr.check_report(issue(body, **kwargs), now=NOW, get=web(default if pages is None else pages))


class Hub:
    """The REST calls the scripts make, on one issue."""

    def __init__(self, body, labels=(), writers=("maint",), number=7):
        self.issue = issue(body, number, labels=[{"name": n} for n in (fr.REPORT_LABEL, *labels)])
        self.comments, self.writers, self.calls, self.mine, self.clock = [], set(writers), [], 1, 0

    def say(self, login, body, at="2026-12-20T09:00:00Z", bot=False):
        self.clock += 1
        self.comments.append({"id": self.clock, "body": body, "updated_at": at,
                              "user": {"login": login, "type": "Bot" if bot else "User"}})

    def labels(self):
        return [x["name"] for x in self.issue["labels"]]

    def pages(self, path):
        return list(self.comments)

    def __call__(self, method, path, data=None):
        self.calls.append((method, path, data))
        if path.startswith("/collaborators/"):
            login = path.split("/")[2]
            if login not in self.writers:
                raise urllib.error.HTTPError(path, 404, "no", {}, None)
            return {"permission": "write"}
        if method == "GET" and path.startswith("/issues?"):
            return [{}] * self.mine
        if method == "GET":
            return json.loads(json.dumps(self.issue))
        if method == "DELETE":
            name = urllib.request.unquote(path.rsplit("/", 1)[1])
            self.issue["labels"] = [x for x in self.issue["labels"] if x["name"] != name]
        elif path.endswith("/labels"):
            self.issue["labels"] += [{"name": n} for n in data["labels"] if n not in self.labels()]
        elif method == "POST":
            self.say(fr.BOT, data["body"], bot=True)
        elif "/comments/" in path:
            next(c for c in self.comments if c["id"] == int(path.rsplit("/", 1)[1]))["body"] = data["body"]
        else:
            self.issue.update(data)


def label_event(hub, name, sender="maint", body=None):
    hub.issue["labels"].append({"name": name})
    snapshot = json.loads(json.dumps(hub.issue))
    if body is not None:
        snapshot["body"] = body
    return {"action": "labeled", "label": {"name": name}, "sender": {"login": sender}, "issue": snapshot}


def checked(body, pages=None, **kwargs):
    result = check(body, pages)
    hub = Hub(body, **kwargs)
    fr.post({"issue": hub.issue}, hub, "check", json.loads(json.dumps(result)))
    return hub, result


def accept(hub, project, sender="maint"):
    decision = fr.verify(label_event(hub, fr.ACCEPTED, sender), hub)
    if decision["mode"] != "apply":
        return decision, None
    decision = json.loads(json.dumps(decision))  # as the file between the steps
    result = fr.apply_step(decision, project, NOW)
    fr.finish(decision, hub, result)
    return decision, result


def entries(project):
    return corrections.parse((project / "data/overrides.yaml").read_text())[0]


# ---------------------------------------------------------------- the form

def test_the_template_has_the_fields_the_parser_and_links_use():
    ids = [f.get("id") for f in FORM["body"][1:]]
    labels = {f["attributes"]["label"]: f["id"] for f in FORM["body"][1:]}
    assert FORM["name"] == "Report a wrong figure" and FORM["labels"] == [fr.REPORT_LABEL]
    assert {"record", "page", "problem", "correct_value", "sources", "details"} <= set(ids)
    assert labels == fr.HEADINGS
    assert next(f for f in FORM["body"] if f.get("id") == "problem")["attributes"]["options"] == list(fr.PROBLEMS)


def test_parsing_issue_form_output():
    fields, errors = fr.parse_form(form("inc-20261210-abcd", details="line one\n\nline two").replace("\n", "\r\n"))
    assert not errors
    assert fields["record"] == "inc-20261210-abcd" and fields["page"] == "" and fields["details"] == "line one\n\nline two"
    assert fr.source_links("- https://a.example/x.\n<https://b.example/y>\n[z](https://c.example/z)\nnot a link\n") == [
        "https://a.example/x", "https://b.example/y", "https://c.example/z", "not a link"]
    assert fr.parse_form(form("x", details="### Sources\n\nhttps://evil.example"))[1]


@pytest.mark.parametrize("kwargs, needle", [
    (dict(value="four"), "whole number"), (dict(value=""), "missing"), (dict(value="0"), "whole number"),
    (dict(sources=""), "source link"), (dict(checked=False), "Tick the box"),
    (dict(problem="the moon"), "Choose what is wrong"), (dict(record="nonsense"), "incident ID"),
    (dict(record="inc-20261210-ffff"), "No incident"),
    (dict(problem="date is wrong", value="2027-05-01"), "future"),
    (dict(problem="place is wrong", value="Atlantis"), "District, Province"),
    (dict(problem="service branch is wrong", value="navy seals"), "Give one of"),
    (dict(problem="counted twice", value="inc-20261210-ffff"), "other incident")])
def test_incomplete_reports_need_information(project, kwargs, needle):
    record = kwargs.pop("record", incident(project, "Bannu")["id"])
    result = check(form(record, **kwargs))
    assert needle in " ".join(result["errors"]) and fr.label_for(result) == fr.NEEDS and result["dry"] is None


def test_a_date_lists_the_incidents_of_the_day(project):
    result = check(form("2026-12-10"))
    assert "incident ID" in result["errors"][0] and [i["district"] for i in result["day"]] == ["Bannu"]
    assert incident(project, "Bannu")["id"] in fr.render(result)


# ---------------------------------------------------------------- checking

def test_check_reads_compares_and_dry_runs_without_writing(project):
    ident = incident(project, "Bannu")["id"]
    before = {p: p.read_bytes() for p in (project / "data").iterdir()}
    result = check(form(ident))
    (source,) = result["sources"]
    assert (source["status"], source["publisher"], source["major"], source["verdict"]) == ("opened", "Dawn", True,
                                                                                          "supports")
    assert source["reading"]["toll"] == 4 and result["dry"]["total"] == [5, 7]
    assert result["dry"]["after"]["toll"] == 4 and fr.label_for(result) == fr.CHECKED
    assert {p: p.read_bytes() for p in (project / "data").iterdir()} == before
    text = fr.render(result)
    assert "supports" in text and "verified" not in text and "proves" not in text and "set_toll" in text


def test_stored_and_contradicting_and_unreadable_sources(project):
    ident = incident(project, "Bannu")["id"]
    result = check(form(ident, sources="https://www.dawn.com/news/1\nhttps://www.dawn.com/news/901\n"
                                       "https://www.dawn.com/news/902"),
                   {"https://www.dawn.com/news/901": page("One soldier martyred in Bannu attack"),
                    "https://www.dawn.com/news/902": (403, {}, b"pay")})
    assert [(s["status"], s["verdict"]) for s in result["sources"]] == [
        ("stored", "contradicts"), ("opened", "contradicts"), ("manual", "can't tell")]
    assert "403" in result["sources"][2]["note"] and result["sources"][0]["stored"] == "r-001"


def test_google_news_links_use_the_existing_helper(project):
    hosts = fr.host_publishers(state(project)["reports"])
    url = "https://news.google.com/rss/articles/abc?oc=5"
    got = fr.read_source(url, state(project), hosts, NOW, web({}), decode=lambda u: "https://www.dawn.com/news/2")
    assert got["status"] == "stored" and got["stored"] == "r-002"
    got = fr.read_source(url, state(project), hosts, NOW, web({}), decode=lambda u: "https://127.0.0.1/x")
    assert got["status"] == "manual"


# ---------------------------------------------------------------- SSRF

HOSTS = {"www.dawn.com": "Dawn", "dawn.com": "Dawn"}


@pytest.mark.parametrize("url", [
    "http://www.dawn.com/a", "ftp://www.dawn.com/a", "file:///etc/passwd", "https://localhost/a",
    "https://127.0.0.1/a", "https://10.0.0.1/a", "https://169.254.169.254/latest/meta-data", "https://[::1]/a",
    "https://[::ffff:127.0.0.1]/a", "https://2130706433/a", "https://user@www.dawn.com/a",
    "https://www.dawn.com:pw@evil.example/a", "https://evil.example@www.dawn.com/a", "https://www.dawn.com:8443/a",
    "https://www.dawn.com:80/a", "https://www.dawn.com.evil.example/a", "https://evildawn.com/a",
    "https://sub.www.dawn.com/a", "https://www.dawn.com./a", "https://www.dаwn.com/a", "https://www.dawn.com\\@x/a",
    "https://www.dawn.com/a b", "https://www.dawn.com%2eevil.example/a", "https://www.dawn.com:abc/a",
    "//www.dawn.com/a", "javascript:alert(1)"])
def test_addresses_that_are_never_opened(url):
    assert fr.refusal(url, HOSTS)
    with pytest.raises(ValueError):
        fr.open_page(url, HOSTS, lambda u: pytest.fail("requested " + u))


@pytest.mark.parametrize("target", ["https://127.0.0.1/", "http://www.dawn.com/x", "https://evil.example/",
                                    "//evil.example/x", "https://u:p@www.dawn.com/"])
def test_every_redirect_step_is_rechecked(target):
    asked = []

    def get(url):
        asked.append(url)
        return 302, {"location": target}, b""
    with pytest.raises(ValueError):
        fr.open_page("https://www.dawn.com/a", HOSTS, get)
    assert asked == ["https://www.dawn.com/a"]
    with pytest.raises(ValueError, match="too many"):
        fr.open_page("https://www.dawn.com/a", HOSTS, lambda u: (301, {"location": "/a"}, b""))


@pytest.mark.parametrize("address", ["127.0.0.1", "10.1.2.3", "192.168.0.1", "172.16.0.1", "169.254.169.254",
                                     "100.64.0.1", "0.0.0.0", "224.0.0.1", "::1", "fc00::1", "fe80::1",
                                     "::ffff:10.0.0.1", "64:ff9b::7f00:1", "2002:7f00:1::"])
def test_private_addresses_are_refused_after_resolving(monkeypatch, address):
    assert not fr.public_ip(address)
    monkeypatch.setattr(fr.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("93.184.216.34", 443)),
                                                                   (0, 0, 0, "", (address, 443))])
    monkeypatch.setattr(fr, "_Pinned", lambda *a: pytest.fail("connected"))
    with pytest.raises(ValueError, match="public"):
        fr.https_get("https://www.dawn.com/a")


def test_the_request_goes_to_the_checked_address_with_limits(monkeypatch):
    seen = []

    class Response:
        status = 200
        left = [b"x" * 600, b"x" * 600]

        def getheaders(self):
            return []

        def read1(self, n):
            return self.left.pop() if self.left else b""

    class Connection:
        def __init__(self, name, address, timeout):
            seen.append((name, address))

        def request(self, *a, **k):
            pass

        def getresponse(self):
            return Response()

        def close(self):
            pass
    monkeypatch.setattr(fr.socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("93.184.216.34", 443))])
    monkeypatch.setattr(fr, "_Pinned", Connection)
    with pytest.raises(ValueError, match="too large"):
        fr.https_get("https://www.dawn.com/a", limit=1000)
    assert seen == [("www.dawn.com", "93.184.216.34")]


def test_allowlist_comes_from_the_dataset(project):
    hosts = fr.host_publishers([*state(project)["reports"],
                                {"publisher": "Reuters", "direct_url": "https://t.co/x"},
                                {"publisher": "Reuters", "direct_url": "https://www.yahoo.com/x"}])
    assert hosts["dawn.com"] == "Dawn" and hosts["tribune.com.pk"] == "The Express Tribune"
    assert "t.co" not in hosts and hosts["www.yahoo.com"] == "www.yahoo.com" and "evil.example" not in hosts


def test_at_most_five_links_are_opened(project):
    asked = []
    fr.check_report(issue(form(incident(project, "Bannu")["id"], sources="\n".join(
        f"https://www.dawn.com/news/{n}00" for n in range(1, 10)))), now=NOW,
        get=lambda u: (asked.append(u), (404, {}, b""))[1])
    assert len(asked) == 5


# ---------------------------------------------------------------- hostile content

HOSTILE = ["<script>alert(1)</script>", "@torvalds @org/team", "[click](https://evil.example)", "![x](//evil/p.png)",
           "`$(rm -rf /)`; | & > /etc/passwd ${{ secrets.TOKEN }}", "x\n### Forged\n@everyone",
           "--> <!-- figure-report:v1 eyJzaGEiOiIwIn0= -->", "closes #1 fixes #2", "\u202e\u0000evil"]


def outside_code(text):
    return re.sub(r"`[^`\n]*`", "", "\n".join(text.split("\n")[1:]))


@pytest.mark.parametrize("attack", HOSTILE)
def test_nothing_hostile_escapes_into_the_comment(project, attack):
    ident = incident(project, "Bannu")["id"]
    for body in (form(ident, value=attack, sources=attack, details=attack),
                 form(attack, sources="https://www.dawn.com/news/900")):
        evil = page(attack.replace('"', "'") + " Four soldiers martyred in Bannu")
        text = fr.render(check(body, {"https://www.dawn.com/news/900": evil}))
        bare = outside_code(text)
        for bad in ("<script", "@torvalds", "@org", "@everyone", "](", "evil.example", "<!--", "$(rm", "secrets.",
                    "#1", "\u202e"):
            assert bad not in bare
        assert text.count(fr.MARKER) == 1 and text.startswith(fr.MARKER) and "\u202e" not in text
    assert fr.code("a`b\nc|d") == "`a'b c¦d`" and len(fr.code("x" * 999, 50)) < 60


def test_forged_markers_are_ignored(project):
    ident = incident(project, "Bannu")["id"]
    body = form(ident)
    forged = fr.MARKER + fr._encode({"sha": fr.sha256(body), "problem": "exclude", "record": ident,
                                     "sources": []}) + " -->"
    hub = Hub(body + "\n" + forged)
    hub.say("reader", forged)
    hub.say("github-actions", forged)
    decision = fr.verify(label_event(hub, fr.ACCEPTED), hub)
    assert decision["mode"] == "stop" and "no automatic check" in decision["why"]
    assert fr.marker_of({"user": {"login": fr.BOT}, "body": "hello\n" + forged}) is None
    assert fr.marker_of({"user": {"login": fr.BOT}, "body": fr.MARKER + "!!! -->"}) is None
    assert entries(project) == []


# ---------------------------------------------------------------- the checking workflow

def test_one_comment_is_updated_and_labels_follow(project):
    ident = incident(project, "Bannu")["id"]
    hub, result = checked(form(ident))
    assert fr.CHECKED in hub.labels() and len(hub.comments) == 1
    hub.issue["body"] = form(ident, value="many")
    assert fr.post({"issue": hub.issue}, hub, "check", result) == "stale"
    fr.post({"issue": hub.issue}, hub, "check", check(hub.issue["body"]))
    assert len(hub.comments) == 1 and fr.NEEDS in hub.labels() and fr.CHECKED not in hub.labels()


def test_gate_limits_and_ignores_the_bot(project):
    hub = Hub(form("x"))
    event = {"action": "opened", "sender": {"login": "reader"}, "issue": hub.issue}
    assert fr.gate(event, hub) == "check"
    assert fr.gate({**event, "sender": {"login": fr.BOT}}, hub) == "skip"
    assert fr.gate({**event, "action": "labeled", "label": {"name": "sources checked"}}, hub) == "skip"
    assert fr.gate({**event, "issue": {**hub.issue, "labels": []}}, hub) == "skip"
    added = {**event, "action": "labeled", "label": {"name": fr.REPORT_LABEL}}
    assert fr.gate(added, hub) == "check"
    hub.say(fr.BOT, fr.MARKER + fr._encode({"sha": fr.sha256(hub.issue["body"])}) + " -->", bot=True)
    assert fr.gate(added, hub) == "skip"
    hub.mine = 11
    assert fr.gate(event, hub) == "limit"
    fr.post(event, hub, "limit")
    assert len(hub.comments) == 1 and "more than 10" in hub.comments[0]["body"]
    assert fr.verify(label_event(hub, fr.ACCEPTED), hub)["mode"] == "stop"


# ---------------------------------------------------------------- deciding: every mapping

def published_total(project):
    return json.loads((project / "docs/data.json").read_text())["totals"]["confirmed"]


def test_accepting_a_number(project):
    ident = incident(project, "Bannu")["id"]
    hub, _ = checked(form(ident, details="Publish THIS sentence"))
    _, result = accept(hub, project)
    assert result["status"] == "applied" and published_total(project) == 7
    (entry,) = entries(project)
    assert (entry["action"], entry["value"], entry["issue"]) == ("set_toll", 4, 7)
    assert entry["reason"] == ("Reader report #7: number of deaths corrected from 2 to 4. "
                               "Source: https://www.dawn.com/news/900")
    assert incident(project, "Bannu")["overrides"][0]["issue"] == 7
    assert hub.issue["state"] == "closed" and hub.issue["state_reason"] == "completed"
    last = hub.comments[-1]["body"]
    assert f"{fr.SITE}incident/{ident}/" in last and "Old figure: `2`; new figure: `4`" in last


def test_rebuilding_and_repeating_an_acceptance_change_nothing(project):
    ident = incident(project, "Bannu")["id"]
    hub, _ = checked(form(ident))
    decision, _ = accept(hub, project)
    files = lambda: {p: p.read_bytes() for p in sorted(project.rglob("*")) if p.is_file()}
    first = files()
    cli.main(["rebuild"])
    assert fr.apply_step(decision, project, NOW)["status"] == "noop"
    assert files() == first
    assert fr.verify(label_event(hub, fr.ACCEPTED), hub)["mode"] == "stop"  # closed
    hub.issue["state"] = "open"
    _, again = accept(hub, project)
    assert again["status"] == "noop" and files() == first
    assert sum(c["body"].startswith(fr.DONE) for c in hub.comments) == 1


@pytest.mark.parametrize("problem, value, action, check_after", [
    ("date is wrong", "2026-12-09", "set_date", lambda i: i["date"] == "2026-12-09"),
    ("place is wrong", "lakki marwat, khyber pakhtunkhwa", "set_location",
     lambda i: i["district"] == "Lakki Marwat"),
    ("service branch is wrong", "Police", "set_branch", lambda i: i["branch"] == "police"),
    ("should not be counted", "", "exclude", lambda i: i["status"] == "excluded")])
def test_accepting_record_corrections(project, problem, value, action, check_after):
    ident = incident(project, "Bannu")["id"]
    hub, result = checked(form(ident, problem, value))
    assert result["dry"]["status"] == "applied", result
    _, applied = accept(hub, project)
    assert applied["status"] == "applied"
    assert [e["action"] for e in entries(project)] == [action] and entries(project)[0]["issue"] == 7
    assert check_after(state(project)["incidents"][ident]) and cli.check() == 0


def test_accepting_counted_twice(project):
    keep, drop = incident(project, "Bannu")["id"], incident(project, "Kurram")["id"]
    hub, result = checked(form(drop, "counted twice", keep))
    assert result["dry"]["total"] == [5, 3]
    _, applied = accept(hub, project)
    assert applied["status"] == "applied" and drop not in state(project)["incidents"]
    assert entries(project)[0]["action"] == "merge" and published_total(project) == 3


def test_ids_are_followed_through_aliases(project):
    ident = incident(project, "Bannu")["id"]
    (project / "data/id_aliases.json").write_text(json.dumps({"inc-20261210-0000": ident}))
    result = check(form("inc-20261210-0000"))
    assert not result["errors"] and result["dry"]["corrections"][0]["id"] == ident


def test_accepting_a_missing_death_adds_the_article_as_a_sweep_would(project):
    url = "https://www.dawn.com/news/950"
    pages = {url: page("Five soldiers martyred in Swat blast", "2026-12-12T06:00:00Z")}
    body = form("2026-12-12", "a death or attack is missing", "5", url)
    hub, result = checked(body, pages)
    assert result["dry"]["total"] == [5, 10] and result["dry"]["articles"][0]["outcome"] == "counted"
    _, applied = accept(hub, project)
    assert applied["status"] == "applied" and published_total(project) == 10
    added = common.read_jsonl(project / "data/reports.jsonl")[-1]
    swept = []
    cli.ingest(swept, [{"url": url, "title": added["title"], "publisher": "Dawn", "published": added["published"],
                        "body": added["excerpt"], "source": "feed"}], NOW)
    assert added == {**swept[0], "direct_url": url}
    assert [e["action"] for e in entries(project)] == ["note"] and entries(project)[0]["issue"] == 7
    assert "Source: " + url in entries(project)[0]["reason"]
    assert cli.reclassify() == 0 and published_total(project) == 10


def test_a_missing_death_on_one_minor_outlet_stays_pending(project, monkeypatch):
    url = "https://minor.example/1"
    monkeypatch.setitem(common.config(), "feeds", [*common.config()["feeds"],
                                                   {"publisher": "Minor Daily", "url": "https://minor.example/feed"}])
    pages = {url: page("Five soldiers martyred in Swat blast Pakistan", "2026-12-12T06:00:00Z")}
    hub, _ = checked(form("2026-12-12", "a death or attack is missing", "5", url), pages)
    _, applied = accept(hub, project)
    assert applied["articles"][0]["outcome"] == "pending" and published_total(project) == 5


def test_a_stored_uncounted_article_opens_an_incident(project):
    body = form("2026-12-16", "a death or attack is missing", "2", "https://www.dawn.com/news/3")
    hub, _ = checked(body, {})
    _, applied = accept(hub, project)
    assert applied["status"] == "applied" and published_total(project) == 7
    assert (entries(project)[0]["action"], entries(project)[0]["id"]) == ("create", "r-003")


def test_a_stored_uncounted_article_is_assigned_to_the_named_incident(project):
    ident = incident(project, "Bannu")["id"]
    hub, _ = checked(form(ident, "a death or attack is missing", "", "https://www.dawn.com/news/3"), {})
    _, applied = accept(hub, project)
    assert applied["status"] == "applied" and entries(project)[0]["action"] == "assign_report"
    assert "r-003" in [r["id"] for r in state(project)["incidents"][ident]["reports"]]


def test_missing_with_nothing_readable_fails_and_stays_open(project):
    hub, _ = checked(form("2026-12-12", "a death or attack is missing", "5", "https://evil.example/a"), {})
    _, result = accept(hub, project)
    assert result["status"] == "error" and hub.issue["state"] == "open" and fr.ACCEPTED not in hub.labels()
    assert entries(project) == []


def test_something_else_only_thanks(project):
    hub, _ = checked(form("", "something else", ""))
    before = (project / "data/overrides.yaml").read_text()
    _, result = accept(hub, project)
    assert result["status"] == "thanks" and hub.issue["state_reason"] == "completed"
    assert (project / "data/overrides.yaml").read_text() == before


# ---------------------------------------------------------------- deciding: refusals

def test_permission_is_checked(project):
    hub, _ = checked(form(incident(project, "Bannu")["id"]))
    decision, _ = accept(hub, project, sender="reader")
    assert decision["why"] == "permission" and fr.ACCEPTED not in hub.labels() and len(hub.comments) == 1

    def broken(method, path, data=None):
        raise urllib.error.HTTPError(path, 500, "down", {}, None)
    with pytest.raises(urllib.error.HTTPError):
        fr.can_write(broken, "maint")
    assert not fr.can_write(hub, "../x")
    for found, ok in (({"permission": "read"}, False), ({"permission": "admin"}, True),
                      ({"permission": "read", "role_name": "maintain"}, True)):
        assert fr.can_write(lambda *a, f=found: f, "x") is ok


@pytest.mark.parametrize("how", ["edited after the check", "edited after the label", "check rewritten after label"])
def test_an_edit_cannot_slip_through(project, how):
    ident = incident(project, "Bannu")["id"]
    hub, _ = checked(form(ident))
    if how == "edited after the check":
        hub.issue["body"] = form(ident, value="400")
        event = label_event(hub, fr.ACCEPTED)
    elif how == "edited after the label":
        event = label_event(hub, fr.ACCEPTED)
        hub.issue["body"] = form(ident, value="400")
    else:  # edited and re-checked just before the label landed
        hub.issue["body"] = form(ident, value="400")
        fr.post({"issue": hub.issue}, hub, "check", check(hub.issue["body"]))
        hub.comments[0]["updated_at"] = "2026-12-20T10:00:05Z"
        event = label_event(hub, fr.ACCEPTED)
    assert fr.verify(event, hub)["mode"] == "stop"
    assert fr.ACCEPTED not in hub.labels() and "Not applied" in hub.comments[-1]["body"] and entries(project) == []


def test_a_failed_publish_or_invalid_value_leaves_the_issue_open(project):
    ident = incident(project, "Bannu")["id"]
    hub, _ = checked(form(ident))
    decision = fr.verify(label_event(hub, fr.ACCEPTED), hub)
    assert fr.finish(decision, hub, {"status": "applied"}, "failure") == "failed"
    assert hub.issue["state"] == "open" and fr.ACCEPTED not in hub.labels()
    hub.say("maint", "/value <b>@x</b>")
    _, result = accept(hub, project)
    assert result["status"] == "error" and "whole number" in hub.comments[-1]["body"] and entries(project) == []


def test_maintainer_value(project):
    ident = incident(project, "Bannu")["id"]
    hub, _ = checked(form(ident))
    hub.say("reader", "/value 400")
    hub.say("maint", "Checked.\r\n/value 3\r\n")
    hub.say("passerby", "/value 99")
    _, result = accept(hub, project)
    assert entries(project)[0]["value"] == 3 and "`/value` comment" in hub.comments[-1]["body"]
    assert "Article checked: " in entries(project)[0]["reason"]  # the article says 4, not 3


def test_maintainer_value_is_not_dropped_silently_and_late_ones_are_ignored(project):
    ident = incident(project, "Bannu")["id"]
    hub, _ = checked(form(ident))
    hub.say("maint", "/value 3")
    hub.say("maint", "thanks")
    assert "/value" in accept(hub, project)[0]["why"]
    hub.comments = hub.comments[:1]
    hub.say("maint", "/value 3", at="2026-12-20T11:00:00Z")
    assert accept(hub, project)[1]["status"] == "applied" and entries(project)[0]["value"] == 4


def test_declining(project):
    hub, _ = checked(form(incident(project, "Bannu")["id"]))
    decision = fr.verify(label_event(hub, fr.DECLINED), hub)
    assert decision["mode"] == "decline"
    fr.finish(decision, hub, None, "skipped")
    assert hub.issue["state_reason"] == "not_planned" and "further published evidence" in hub.comments[-1]["body"]
    assert entries(project) == []


def test_commands_through_files(project, tmp_path, monkeypatch):
    ident = incident(project, "Bannu")["id"]
    event, output = tmp_path / "event.json", tmp_path / "out"
    event.write_text(json.dumps({"issue": issue(form(ident, sources="https://www.dawn.com/news/1", value="2"))}))
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    assert fr.main(["check"]) == 0
    result = json.loads(base64.b64decode(output.read_text().split("=", 1)[1]))
    assert result["sources"][0]["stored"] == "r-001" and result["dry"]["status"] == "noop"


def test_issue_must_be_a_number():
    entry = {"action": "note", "id": "x", "reason": "y", "issue": "1; rm"}
    with pytest.raises(ValueError):
        corrections.check(entry, NOW.date())
    assert "set_branch" in corrections.ACTIONS
    assert "set_branch" in (common.ROOT / ".github/workflows/correct.yml").read_text()


def test_the_marker_survives_the_largest_report(project):
    article = {"url": "https://www.dawn.com/" + "a" * 400, "title": "\u201c" * 300, "publisher": "Dawn",
               "published": "2026-12-10T05:00:00Z", "body": "\u201c" * 1500}
    result = check(form(incident(project, "Bannu")["id"]))
    result["sources"] = [{**result["sources"][0], "article": article}] * 5
    text = fr.render(result)
    assert len(text) < 60_000 and len(fr.marker_of({"user": {"login": fr.BOT}, "body": text})["sources"]) == 5


def test_a_stored_article_is_read_again_and_its_sentence_quoted(project):
    url = "https://www.dawn.com/news/1"
    body = page("Two soldiers martyred in Bannu attack",
                text="Two soldiers were martyred on Thursday. The attack took place in Lakki @Marwat near Bannu city.")
    result = check(form(incident(project, "Bannu")["id"], "place is wrong", "Bannu, Khyber Pakhtunkhwa", url),
                   {url: body})
    source = result["sources"][0]
    assert source["status"] == "stored" and "near Bannu city" in source["passage"]
    text = fr.render(result)
    assert "From the page: `" in text and "near Bannu city" in text


def test_a_stored_article_whose_page_is_blocked_still_counts(project):
    result = check(form(incident(project, "Bannu")["id"], sources="https://www.dawn.com/news/1"), {})
    source = result["sources"][0]
    assert source["status"] == "stored" and source["reading"] and source["passage"] is None
    assert "only the stored headline and excerpt" in source["note"]


def test_the_sentence_that_states_the_toll_is_quoted_for_a_number():
    text = ("Forces killed time evacuating over 1,000 people. Eight soldiers were killed in the ambush. "
            "The dead were buried on Sunday.")
    assert fr.passage("number", "1", text) == "Eight soldiers were killed in the ambush."


@pytest.mark.parametrize("site", ["https://devshrawin.github.io/piss/", fr.SITE])
def test_reports_sent_from_the_old_and_the_new_address_are_read(site):
    page = f"{site}incident/inc-20261210-abcd/"
    fields, problems = fr.parse_form(form("inc-20261210-abcd", page=page))
    assert not problems and fields["page"] == page and fields["record"] == "inc-20261210-abcd"
