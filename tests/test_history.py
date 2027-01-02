"""Backfilling a long period: old stories under new dates, renamed incidents, a bounded log and resumable
downloads. All offline."""
from datetime import date

import pytest
import requests

from pipeline import aliases, backfill, cli, common, dates
from pipeline.resolve import resolve

from test_pipeline import article, project, report  # noqa: F401  (project is a fixture)


@pytest.mark.parametrize("url,expected", [
    ("https://www.yenisafak.com/en/news/four-pakistani-troops-killed-2021/2021/07/24/story", date(2021, 7, 24)),
    ("https://www.aa.com.tr/en/asia-pacific/2026-07-24/12-soldiers", date(2026, 7, 24)),
    ("https://example.com/2026/jul/24/soldiers", date(2026, 7, 24)),
    ("https://www.nacionale.com/en/world/20260724-12-soldiers", date(2026, 7, 24)),
    ("https://www.dawn.com/news/1961234/two-soldiers-martyred", None),
    ("https://example.com/a?ref=2021/07/24", None),
])
def test_date_in_an_address(url, expected):
    assert dates.url_date(url) == expected


@pytest.mark.parametrize("markup,expected", [
    ('<meta property="article:published_time" content="2026-07-24T21:00:00Z">', date(2026, 7, 25)),  # Pakistan time
    ('<script type="application/ld+json">{"datePublished":"2021-07-24T09:00:00+05:00"}</script>', date(2021, 7, 24)),
    ("<meta name='pubdate' content='2026-07-24'>", date(2026, 7, 24)),
    ('<meta property="article:modified_time" content="2026-12-27T00:00:00Z"><time datetime="2026-12-27">', None),
])
def test_date_stated_by_a_page(markup, expected):
    assert dates.page_date(markup.encode()) == expected


@pytest.mark.parametrize("url_day,page_day,expected", [
    (None, date(2026, 7, 24), (date(2026, 7, 24), False)),   # an old story listed as new
    (None, date(2026, 12, 25), (None, False)),               # within three days
    (None, date(2027, 2, 1), (None, False)),                 # a later edit
    (date(2026, 7, 24), date(2026, 7, 24), (date(2026, 7, 24), False)),
    (date(2021, 7, 24), date(2026, 12, 27), (None, True)),   # the two disagree
])
def test_which_date_is_believed(url_day, page_day, expected):
    own, doubt = dates.judge(date(2026, 12, 27), url_day, page_day)
    assert (own, bool(doubt)) == expected


def test_an_old_story_listed_as_new_joins_the_old_event_instead_of_adding_to_the_count():
    july = report(1, 12, title="12 soldiers martyred in Bannu") | {
        "published": "2026-12-05T06:00:00Z", "date": "2026-12-05"}
    again = report(2, 12, publisher="Reuters", title="12 soldiers killed in Bannu", day=27,
                   direct_url="https://example.com/2026/12/05/x")
    assert dates.check([again], lambda url: b"") == 1
    assert (again["article_date"], again["date"], again["date_checked"]) == ("2026-12-05", "2026-12-05", True)
    (only,), _ = resolve([july, again])
    assert (only["date"], only["toll"]) == ("2026-12-05", 12)
    assert dates.check([again], lambda url: pytest.fail("checked twice")) == 0


def test_a_page_that_refuses_is_left_alone_and_a_doubtful_date_goes_to_review():
    def refuse(url):
        raise requests.HTTPError("403")

    plain = report(1, 2, direct_url="https://example.com/story")
    assert dates.check([plain], refuse) == 0 and plain["date_checked"]
    doubtful = report(2, 4, direct_url="https://example.com/2021/07/24/story")
    dates.check([doubtful], lambda url: b'<meta property="article:published_time" content="2026-12-10">')
    found, review = resolve([doubtful])
    assert not found and "unclear" in review[0]["why"]


def incident(ident, *reports):
    return {"id": ident, "reports": [{"id": r} for r in reports]}


def test_renamed_incidents_keep_an_alias_and_chains_are_followed():
    al, members = aliases.update({}, {}, [incident("inc-a", "r1", "r2"), incident("inc-b", "r3")])
    assert al == {}
    al, members = aliases.update(members, al, [incident("inc-c", "r0", "r1", "r2"), incident("inc-b", "r3")])
    assert al == {"inc-a": "inc-c"}
    al, members = aliases.update(members, al, [incident("inc-d", "r0", "r1", "r2", "r3")])
    assert al == {"inc-a": "inc-d", "inc-b": "inc-d", "inc-c": "inc-d"}
    al, _ = aliases.update(members, al, [incident("inc-a", "r1"), incident("inc-d", "r3")])
    assert "inc-a" not in al  # a live id is never mapped


def test_rebuild_writes_the_aliases(project):
    cli.rebuild([report(1, 5)], [])
    old = next(iter(common.read_json(project / "data/ids.json", {})))
    cli.rebuild([report(1, 5), report(0, 5, publisher="BBC", day=9)], [])
    (new,) = common.read_json(project / "data/ids.json", {})
    assert new != old and common.read_json(project / "data/id_aliases.json", {}) == {old: new}


def test_the_discard_log_is_capped_per_day():
    rows = [{"url": f"u{n}", "published": "2026-12-10T08:00:00Z", "why": cli.NEVER_PROMOTE[0] if n < 5 else "x"}
            for n in range(10)]
    kept = cli.cap_discarded(rows, per_day=6)
    assert [d["url"] for d in kept] == ["u0", "u5", "u6", "u7", "u8", "u9"]


def test_backfill_downloads_split_full_windows_and_resume(tmp_path, monkeypatch):
    monkeypatch.setitem(common.config(), "google_queries", ["q"])
    asked = []

    def get(url):
        asked.append(url)
        size = 100 if "before%3A2026-01-05" in url and "after%3A2026-01-01" in url else 1
        return [{"url": f"{url}#{n}", "title": "t", "publisher": "p", "published": "2026-01-01T00:00:00Z"}
                for n in range(size)]

    args = tmp_path, date(2026, 1, 1), date(2026, 1, 4), lambda m: None, get, 0
    assert backfill.fetch_windows(*args) and len(asked) == 3  # four days, then its two halves
    assert backfill.fetch_windows(*args) and len(asked) == 3  # nothing is fetched twice
    assert backfill.coverage_gaps(tmp_path, date(2026, 1, 1), date(2026, 1, 5)) == ["2026-01-05: 1 searches missing"]


def test_backfill_stops_when_the_source_keeps_refusing(tmp_path, monkeypatch):
    monkeypatch.setattr(backfill, "BACKOFF", ())
    monkeypatch.setattr(backfill, "GIVE_UP", 3)

    def get(url):
        raise requests.HTTPError("429")

    assert not backfill.fetch_windows(tmp_path, date(2026, 1, 1), date(2026, 1, 20), lambda m: None, get, 0)


def test_a_backfill_run_never_counts_as_a_fresh_update(project):
    common.write_jsonl(project / "data/runs.jsonl", [{"at": "2026-12-09T00:00:00Z", "ok": True, "fetched": 5}])
    backfill.record_run(10, 2, date(2026, 1, 1), date(2026, 11, 30), [])
    runs = common.read_jsonl(project / "data/runs.jsonl")
    assert runs[-1]["at"] == "2026-12-09T00:00:00Z" and runs[0]["backfill"]
