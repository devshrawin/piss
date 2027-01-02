"""Direct links, publisher icons, day records and the discarded log (all offline)."""
import io
import json
from argparse import Namespace
from datetime import datetime, timezone

import pytest
from PIL import Image

from pipeline import build, cli, common, days, fetch, icons, links
from pipeline.extract import classify, discard_reason
from pipeline.resolve import resolve

from test_pipeline import article, project, report  # noqa: F401  (project is a fixture)

GOOGLE = "https://news.google.com/rss/articles/CBMabc?oc=5"
NOW = datetime(2026, 12, 20, tzinfo=timezone.utc)


def google_report(n, **extra):
    return report(n, 2, **{**extra, "url": f"https://news.google.com/rss/articles/ID{n}?oc=5"})


def test_tracking_parameters_are_stripped_and_only_outside_links_accepted():
    assert (links.clean_url("https://a.com/x?id=1&utm_source=g&fbclid=2&p=a%20b#:~:text=q")
            == "https://a.com/x?id=1&p=a%20b")
    assert links.external("https://www.dawn.com/news/1")
    for bad in ("javascript:alert(1)", "https://news.google.com/x", "https://www.google.com.pk/url?q=1", "ftp://a.com/",
                "https://localhost/", "https://u@a.com/", "https://a.com/\"><script>", None):
        assert not links.external(bad), bad


def test_decode_reads_the_batch_answer(monkeypatch):
    class Reply:
        status_code = 200

        def __init__(self, text):
            self.text = text

        def raise_for_status(self):
            pass

    answer = json.dumps([["wrb.fr", "Fbv4je", json.dumps(["garturlres", "https://a.com/x?a=1&b=2", 1]), None]])

    class Session:
        def get(self, url, **kw):
            return Reply('<div data-n-a-sg="s" data-n-a-ts="12"></div>')

        def post(self, url, **kw):
            return Reply(")]}'\n\n" + answer)

    monkeypatch.setattr(links, "_session", Session)
    assert links.decode(GOOGLE) == "https://a.com/x?a=1&b=2"


def test_links_are_tried_at_most_three_times_within_the_budget():
    rows = [google_report(n) for n in range(5)] + [report(9, 1, url="https://a.com/s?utm_medium=x")]
    assert links.resolve_links(rows, budget=2, lookup=lambda u: "https://a.com/1?utm_id=3") == (2, 2)
    assert sum(r["direct_url"] == "https://a.com/1" for r in rows) == 2
    assert rows[-1]["direct_url"] == "https://a.com/s" and rows[-1]["url"].endswith("utm_medium=x")
    for _ in range(5):
        links.resolve_links(rows, lookup=lambda u: "https://news.google.com/consent")
    assert [r["link_tries"] for r in rows if not r["direct_url"]] == [3, 3, 3]


@pytest.mark.parametrize("error,limit", [(links.Refused(429), links.WORKERS), (ValueError(), 16)])
def test_lookups_stop_when_google_refuses(error, limit):
    calls = []

    def lookup(url):
        calls.append(url)
        raise error

    rows = [google_report(n) for n in range(60)]
    links.resolve_links(rows, lookup=lookup)
    assert len(calls) <= limit
    if isinstance(error, links.Refused):
        assert not any(r["link_tries"] for r in rows)


def png(image):
    out = io.BytesIO()
    image.save(out, "PNG")
    return out.getvalue()


def logo(colour=(200, 0, 0, 255), size=(48, 32)):
    img = Image.new("RGBA", size, (0, 0, 0, 0))
    img.paste(colour, (4, 4, 20, 20))
    return img


def test_icons_are_re_encoded_and_blank_or_huge_ones_rejected():
    assert icons.normalise(png(logo())).size == (64, 64)
    assert icons.normalise(png(logo((0, 0, 0, 255))))  # a black glyph on transparency is a logo
    assert not icons.normalise(png(Image.new("RGB", (64, 64), "red")))
    assert not icons.normalise(png(Image.new("RGBA", (64, 64))))
    assert not icons.normalise(png(Image.new("L", (3000, 3000))))
    assert not icons.normalise(b"<svg xmlns='http://www.w3.org/2000/svg'/>")


def test_icon_candidates_prefer_large_png_and_skip_svg():
    page = ('<link rel="icon" href="/a.svg"><link rel="shortcut icon" href="/s.ico">'
            '<link rel="icon" type="image/png" sizes="96x96" href="http://cdn.a.com/b.png">')
    assert icons.candidates(page, "https://a.com/") == [
        "https://cdn.a.com/b.png", "https://a.com/s.ico", "https://a.com/favicon.ico"]
    assert icons.GENERIC_URL.search("https://a.com/wp-includes/images/w-logo-blue-white-bg.png")


def test_private_addresses_are_never_fetched(monkeypatch):
    addresses = {"a.com": "93.184.216.34", "inside.com": "10.0.0.5", "loop.com": "127.0.0.1"}
    monkeypatch.setattr(icons.socket, "getaddrinfo", lambda h, *a, **k: [(0, 0, 0, "", (addresses[h], 443))])
    seen = []

    class Redirect:
        status_code, headers = 302, {"location": "https://inside.com/x"}

        def __enter__(self):
            return self

        def __exit__(self, *a):
            pass

    monkeypatch.setattr(icons.requests, "get", lambda url, **kw: seen.append(url) or Redirect())
    for url in ("https://loop.com/", "http://a.com/", "https://a.com/"):
        with pytest.raises(ValueError, match="refused"):
            icons.fetch(url, 100)
    assert seen == ["https://a.com/"]  # the redirect target was never requested


def test_publisher_register_retries_misses_and_drops_shared_defaults(tmp_path):
    rows = [report(1, 1, publisher="A", direct_url="https://www.a.com/1"),
            report(2, 1, publisher="A", direct_url="https://t.co/x"),
            report(3, 1, publisher="B", direct_url="https://b.com.pk/1"),
            report(4, 1, publisher="C", direct_url="https://c.com/1")]
    shared, own = icons.normalise(png(logo())), icons.normalise(png(logo((0, 0, 200, 255))))
    found = {"www.a.com": shared, "b.com.pk": shared, "c.com": own}
    register = icons.update_publishers({}, rows, tmp_path, "2026-12-01", find=found.get)
    assert (register["A"]["domain"], register["A"]["icon"], register["B"]["icon"]) == ("a.com", None, None)
    assert register["C"]["icon"] == "icons/c.png" and (tmp_path / "icons/c.png").is_file()
    asked = []
    icons.update_publishers(register, rows, tmp_path, "2026-12-30", find=lambda h: asked.append(h))
    assert "www.a.com" not in asked and "c.com" not in asked
    icons.update_publishers(register, rows, tmp_path, "2026-12-31", find=lambda h: asked.append(h))
    assert "www.a.com" in asked and "c.com" not in asked


def test_combined_total_takes_the_subset_closest_in_date():
    base = {"district": None, "province": None}
    reports = [report(1, 18, district="Nushki", province="Balochistan", day=11),
               report(2, 5, district="Dera Ismail Khan", day=10), report(3, 5, district="South Waziristan", day=11)]
    total = report(4, 23, day=11, kind="rollup", first_seen="2026-12-12T00:00:00Z",
                   title="23 security personnel martyred in KP, Balochistan operations", **base)
    for seeds in (reports, reports[::-1]):
        found = resolve(seeds + [total])[0]
        assert sorted(i["district"] for i in found if any(r["id"] == "r-004" for r in i["reports"])) == [
            "Nushki", "South Waziristan"]


def test_tribute_stories_are_funeral_coverage():
    claim = classify("PM pays tribute to 2 soldiers martyred in Bannu", "", "2026-12-10T05:00:00Z", "Dawn")
    assert claim["funeral"] is True
    (only,) = resolve([report(1, 2), report(2, 2, publisher="BBC", funeral=True)])[0]
    assert {r["id"]: r["funeral"] for r in only["reports"]} == {"r-001": False, "r-002": True}


def test_every_report_lands_in_one_day_with_an_outcome_and_a_reason():
    reports = [report(1, 5), report(2, 5, publisher="BBC", direct_url="https://bbc.com/1"), report(3, 3, publisher="AP"),
               report(4, 5, publisher="AP"), report(5, 2, district="Kurram", publisher="Tiny"),
               report(6, 9, kind="claim", why="figure attributed to a militant group"),
               report(7, 4, kind="recap", why="round-up", day=11), report(8, None, kind="none", day=11),
               report(9, 7, district=None, province=None, day=12), google_report(10, publisher="AFP", day=12)]
    discarded = [{"id": "d-1", "title": "t", "publisher": "X", "url": GOOGLE, "published": "2026-12-11T20:00:00Z",
                  "why": "No death."}]
    overrides = [{"action": "reject_report", "id": "r-010", "reason": "wrong", "at": "2026-12-13T00:00:00Z"}]
    data = build.build(reports, overrides, [], NOW, discarded=discarded)
    records = days.day_records(data, reports, overrides, discarded)
    assert list(records)[0] == "2026-12-01" and list(records)[-1] == data["days"]["last"] == "2026-12-20"
    articles = {a["id"]: a for r in records.values() for a in r["articles"]}
    assert {k: a["outcome"] for k, a in articles.items()} == {
        "r-001": "counted", "r-002": "counted", "r-003": "superseded", "r-004": "counted", "r-005": "pending",
        "r-006": "claim", "r-007": "ignored", "r-008": "ignored", "r-009": "held", "r-010": "rejected"}
    assert all(a["why"].endswith(".") for a in articles.values())
    assert records["2026-12-10"]["counted"] == 5 and len(records["2026-12-10"]["incident_ids"]) == 2
    assert records["2026-12-12"]["discarded"][0]["why"] == "No death."  # 20:00 UTC is the next day in Pakistan
    assert records["2026-12-13"]["changes"][0]["type"] == "manual"
    assert articles["r-002"]["url"] == "https://bbc.com/1" and articles["r-010"]["via_google"]
    assert data["discard_log_since"] == "2026-12-12"


def test_only_stale_day_files_are_removed(tmp_path):
    for name in ("2020-01-01.json", "notes.json", "2020-01-01.json.bak"):
        (tmp_path / name).write_text("{}")
    days.write_days({"2026-12-01": {"date": "2026-12-01"}}, tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["2020-01-01.json.bak", "2026-12-01.json", "notes.json"]


def test_rejected_articles_that_name_a_death_and_a_force_are_explained():
    when = "2026-12-10T05:00:00Z"
    assert discard_reason("Soldier dies in Ohio", "", when, "Some Paper") and discard_reason(
        "Police shot dead bandit in Lahore", "", when, "Dawn")
    assert discard_reason("Army chief visits Lahore", "", when, "Dawn") is None


def test_sweep_logs_discards_once_and_survives_link_and_icon_failures(project, monkeypatch):
    feed = [article("Two soldiers martyred in Bannu attack", GOOGLE), article("Police shot dead bandit", "https://a.com/2")]
    monkeypatch.setattr(fetch, "sweep_sources", lambda *a: (feed, [], True))

    def broken(*a, **kw):
        raise RuntimeError

    monkeypatch.setattr(links, "resolve_links", broken)
    monkeypatch.setattr(icons, "update_publishers", broken)
    args = Namespace(since=None, until=None, if_stale=None)
    now = datetime(2026, 12, 10, 12, tzinfo=timezone.utc)
    assert cli.sweep(args, now) == 0 and cli.sweep(args, now) == 0
    assert len((project / "data/discarded.jsonl").read_text().splitlines()) == 1
    data = json.loads((project / "docs/data.json").read_text())
    full = json.loads((project / f"docs/records/{data['incidents'][0]['id']}.json").read_text())
    assert full["reports"][0]["via_google"] is True
    day = json.loads((project / "docs/days/2026-12-10.json").read_text())
    assert (day["counted"], len(day["articles"]), len(day["discarded"])) == (data["totals"]["confirmed"], 1, 1)


def test_discarded_articles_are_promoted_once_readable(project):
    rows = [{"id": "d-1", "title": "5 members of security forces killed in militant attack in Pakistan", "why": "x",
             "publisher": "Dawn", "url": GOOGLE, "published": "2026-12-10T05:00:00Z"},
            {"id": "d-2", "title": "Police shot dead bandit", "publisher": "Dawn", "url": "https://a.com/2",
             "published": "2026-12-10T05:00:00Z", "why": "x"}]
    cli.record_discarded(rows)
    reports = []
    (added,) = cli.promote_discarded(reports, NOW)
    assert (added["toll"], added["source"], added["url"]) == (5, "google", GOOGLE)
    assert [d["id"] for d in common.read_jsonl(project / "data/discarded.jsonl")] == ["d-2"]


def test_favicon_services_are_the_last_resort_and_get_only_the_domain(monkeypatch):
    asked = []

    def fetch_(url, limit, **kw):
        asked.append(url)
        if "google.com/s2" in url:
            return url, png(logo())
        raise ValueError

    monkeypatch.setattr(icons, "fetch", fetch_)
    assert icons.find_icon("www.a.com")
    assert asked[-1] == "https://www.google.com/s2/favicons?domain=a.com&sz=64"
    assert all("a.com" in u for u in asked)
    assert icons.external_or_google(asked[-1]) and not icons.external_or_google("https://www.google.com/search?q=1")
