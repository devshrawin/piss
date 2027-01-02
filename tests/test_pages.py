"""The light index, the per-incident files and the generated pages (all offline)."""
import json
import re
import shutil
from datetime import datetime, timezone
from html.parser import HTMLParser

import pytest

from pipeline import build, cli, days, pages
from pipeline.common import config
from pipeline.days import public_reason

from test_pipeline import article, override, project, report  # noqa: F401  (project is a fixture)

NOW = datetime(2026, 12, 21, tzinfo=timezone.utc)
RUN = {"at": "2026-12-20T06:00:00Z", "ok": True, "fetched": 9, "new_reports": 1, "failed_sources": []}
HOSTILE = '"><script>alert(1)</script></title><img src=x onerror=alert(2)> & \'q\' \u0007 soldiers martyred in Bannu'


def render(tmp_path, reports, overrides=(), runs=(RUN,), aliases=None, publishers=None):
    docs = tmp_path / "docs"
    docs.mkdir(exist_ok=True)
    if aliases is not None:
        (tmp_path / "data").mkdir(exist_ok=True)
        (tmp_path / "data/id_aliases.json").write_text(aliases if isinstance(aliases, str) else json.dumps(aliases))
    data = build.build(reports, list(overrides), list(runs), NOW, publishers)
    build.write(data, docs, days.day_records(data, reports, list(overrides)))
    return docs, data


def reports_():
    return [report(1, 5), report(2, 5, publisher="BBC", title=HOSTILE, url="javascript:alert(3)"),
            report(3, 2, district="Kurram", publisher='Evil "<b>', day=1, url='https://a.com/"><script>x</script>'),
            report(4, 1, district="Nushki", province="Balochistan", day=16)]


class Page(HTMLParser):
    def __init__(self, path):
        super().__init__()
        self.tags, self.links, self.meta, self.text, self.title, self._in = [], [], {}, [], "", []
        self.feed(path.read_text(encoding="utf-8"))

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        self.tags.append((tag, a))
        self._in.append(tag)
        self.links += [a[k] for k in ("href", "src") if k in a]
        if tag == "meta":
            self.meta[a.get("name") or a.get("property") or a.get("http-equiv")] = a.get("content")

    def handle_data(self, data):
        self.text.append(data)
        if self._in and self._in[-1] == "title":
            self.title += data


def html_files(docs):
    return sorted(p for p in docs.rglob("index.html"))


def test_index_is_light_and_each_incident_has_its_own_file(tmp_path):
    docs, data = render(tmp_path, reports_())
    index = json.loads((docs / "data.json").read_text())
    assert index["totals"] == data["totals"] and len(index["incidents"]) == len(data["incidents"])
    assert all("reports" not in i and "history" not in i and i["headline"] and i["articles"] for i in index["incidents"])
    assert "review" not in index and index["years"] == ["2026"]
    for i in data["incidents"]:
        full = json.loads((docs / f"records/{i['id']}.json").read_text())
        assert full["reports"] == i["reports"] and full["history"] == i["history"]
        assert all(r["id"] in json.loads((docs / "search.json").read_text())[i["id"]] for r in i["reports"])
    assert set(json.loads((docs / "review.json").read_text())) == {"publishers", "review", "changes"}
    assert json.loads((docs / "summary.json").read_text())["totals"] == data["totals"]
    everything = json.loads((docs / "download/piss-2026.json").read_text())
    ids = [r["id"] for i in everything["incidents"] for r in i["reports"]] + [a["id"] for a in everything["other_articles"]]
    assert set(ids) == {"r-001", "r-002", "r-003", "r-004"}
    assert (docs / "download/incidents-2026.csv").read_text().count("\ninc-") == len(data["incidents"])


def test_every_page_is_complete_and_escapes_remote_values(tmp_path):
    docs, data = render(tmp_path, reports_())
    found = html_files(docs)
    titles = []
    for path in found:
        page = Page(path)
        assert not [t for t, a in page.tags if t == "script" and "src" not in a], path
        assert not [k for _, a in page.tags for k in a if k.startswith("on")], path
        assert not [u for u in page.links if u.lower().startswith("javascript:")], path
        assert "\u0007" not in path.read_text()
        name = path.relative_to(docs).as_posix()
        if name.startswith(("day/", "incident/", "week/", "month/", "reports/")):
            text = " ".join(page.text)
            assert pages.IDENTITY in text and pages.CAVEAT in text, name
            assert page.meta["description"] and page.meta["og:title"] and page.meta["og:url"].endswith(name[:-10])
            assert ("link", {"rel": "canonical", "href": page.meta["og:url"]}) in page.tags
            titles.append(page.title)
    assert len(titles) == len(set(titles))
    incident = next(i for i in data["incidents"] if any(r["id"] == "r-002" for r in i["reports"]))
    text = (docs / f"incident/{incident['id']}/index.html").read_text()
    assert "&lt;script&gt;alert(1)" in text and "<img src=x" not in text and "no valid link" in text


def test_links_between_pages_resolve_and_the_sitemap_lists_them(tmp_path):
    docs, data = render(tmp_path, reports_())
    sitemap = re.findall(r"<loc>(.*?)</loc>", (docs / "sitemap.xml").read_text())
    site = "https://pissmonitor.dpdns.org/"
    assert site in sitemap and f"{site}reports/" in sitemap
    for i in data["incidents"]:
        assert f"{site}incident/{i['id']}/" in sitemap
    for path in html_files(docs):
        page = Page(path)
        name = path.relative_to(docs).as_posix()
        assert (f"{site}{name[:-10]}" in sitemap) == (page.meta.get("robots") != "noindex"), name
        for link in page.links:
            target = link.split("#")[0].split("?")[0]
            if not target or "://" in target or target.startswith("data:"):
                continue
            file = (path.parent / target).resolve()
            file = file / "index.html" if target.endswith("/") else file
            # stylesheets, scripts and the front page are the hand-written site, not generated
            if file == docs.resolve() / "index.html" or file.suffix in (".css", ".js", ".svg", ".png"):
                continue
            assert file.is_file(), (name, link)
    assert Page(docs / "day/2026-12-05/index.html").meta["robots"] == "noindex"  # nothing recorded
    assert "robots" not in Page(docs / "day/2026-12-10/index.html").meta


def test_rebuild_is_byte_stable_and_removes_what_no_longer_applies(tmp_path):
    reports = reports_()
    docs, data = render(tmp_path, reports)
    snapshot = lambda: {p.relative_to(docs): (p.read_bytes(), p.stat().st_mtime_ns) for p in docs.rglob("*")
                        if p.is_file() and p.name != "incidents.csv"}
    first = snapshot()
    render(tmp_path, reports)
    assert snapshot() == first
    kurram = next(i["id"] for i in data["incidents"] if i["district"] == "Kurram")
    (docs / "incident/notes.txt").write_text("kept")
    render(tmp_path, [r for r in reports if r["id"] != "r-003"])
    assert not (docs / f"incident/{kurram}").exists() and not (docs / f"records/{kurram}.json").exists()
    assert (docs / "incident/notes.txt").read_text() == "kept"


def test_aliased_ids_redirect_and_a_bad_alias_file_is_tolerated(tmp_path):
    docs, data = render(tmp_path, reports_())
    current = data["incidents"][0]["id"]
    aliases = {"inc-20261201-old1": "inc-20261201-old2", "inc-20261201-old2": current, "../../x": current,
               "inc-loop": "inc-loop", "inc-gone": "inc-nowhere", current: "inc-gone"}
    render(tmp_path, reports_(), aliases=aliases)
    assert json.loads((docs / "data.json").read_text())["aliases"] == {
        "inc-20261201-old1": current, "inc-20261201-old2": current}
    page = Page(docs / "incident/inc-20261201-old1/index.html")
    assert page.meta["refresh"] == f"0; url=../{current}/" and page.meta["robots"] == "noindex"
    assert ("link", {"rel": "canonical", "href": f"https://pissmonitor.dpdns.org/incident/{current}/"}) in page.tags
    assert "inc-20261201-old1" not in (docs / "sitemap.xml").read_text()
    assert not (tmp_path / "x").exists()
    for bad in ("not json", "[1, 2]"):
        render(tmp_path, reports_(), aliases=bad)
        assert not (docs / "incident/inc-20261201-old1").exists()


def test_weeks_and_months_compare_only_finished_periods(tmp_path):
    reports = [report(1, 5, day=2), report(2, 3, day=9, publisher="BBC"), report(3, 2, district="Kurram", day=16)]
    docs, _ = render(tmp_path, reports, runs=[{**RUN, "at": "2026-12-22T06:00:00Z"}])
    text = lambda p: " ".join(Page(docs / p / "index.html").text)
    assert "record does not cover the whole of the previous week" in text("week/2026-W49")  # tracking began 1 Dec
    assert "2 fewer than in the previous week (30 Nov 2026 to 6 Dec 2026)" not in text("week/2026-W50")
    assert "record does not cover" in text("week/2026-W50")
    assert "1 fewer than in the previous week (7 Dec 2026 to 13 Dec 2026)" in text("week/2026-W51")
    running = text("month/2026-12")
    assert "to date" in running and "not compared" in running and "fewer than" not in running
    assert "Reported deaths, not an official count" in running
    assert pages.bounds("week", datetime(2027, 1, 1).date())[2] == "2026-W53"  # ISO weeks, Monday to Sunday


def test_report_links_and_report_numbers(tmp_path):
    docs, data = render(tmp_path, reports_())
    ident = data["incidents"][0]["id"]
    entries = [{**override("set_toll", ident, 7), "reason": "See https://github.com/devshrawin/piss/issues/12."},
               {**override("note", ident), "reason": "Checked", "issue": 34},
               {**override("note", ident), "reason": "Elsewhere https://github.com/other/repo/issues/9"}]
    render(tmp_path, reports_(), entries)
    full = json.loads((docs / f"records/{ident}.json").read_text())
    assert sorted(o.get("issue", 0) for o in full["overrides"]) == [0, 12, 34]
    text = (docs / f"incident/{ident}/index.html").read_text()
    assert "reader report #12" in text and "(reader report #34)" in text and "reader report #9" not in text
    # the generated site never leads back to the repository
    for file in docs.rglob("*"):
        if file.is_file():
            assert "github.com/devshrawin" not in file.read_text(errors="ignore").lower(), file


def test_nothing_published_names_the_repository_or_its_owner():
    owner, _, name = config()["repo"].partition("/")
    for file in pages.SOURCE.rglob("*"):
        if file.is_file():
            content = file.read_bytes().lower()
            assert owner.encode() not in content and f"/{name}/issues".encode() not in content, file
            if file.parent == pages.SOURCE and file.suffix in (".html", ".js", ".css"):  # not headlines
                assert b"github" not in content, file


def test_a_reason_keeps_its_wording_without_the_repository_address():
    repo = config()["repo"]
    assert public_reason(f"See https://github.com/{repo}/issues/12.") == "See reader report #12."
    assert public_reason(f"https://github.com/{repo}/issues/12#issuecomment-5 agreed") == "reader report #12 agreed"
    assert public_reason(f"github.com/{repo}/blob/main/x.yaml") == "the project's records"
    assert public_reason("https://github.com/other/repo/issues/9 (Dawn)") == "https://github.com/other/repo/issues/9 (Dawn)"
    assert public_reason(None) == ""


def test_methodology_page_carries_the_whole_document():
    text = (pages.ROOT / "METHODOLOGY.md").read_text()
    page = (pages.SOURCE / "methodology/index.html").read_text()
    body = str(pages.h("div", {}, pages.markdown(text)))
    assert body.count("<h2>") == len(re.findall(r"^## ", text, re.M)) and body.count("<h3>") == len(re.findall(r"^### ", text, re.M))
    assert body.count("<li>") == len(re.findall(r"^(?:- |\d+\. )", text, re.M))
    assert "**" not in page and "`" not in page and "|---" not in page
    assert all(pages.esc(name) in page for name in config()["tier1"])
    assert 'id="major-outlets"' in page


def test_corrections_page_lists_each_change_once(tmp_path):
    docs, data = render(tmp_path, reports_())
    ident = data["incidents"][0]["id"]
    render(tmp_path, reports_(), [override("set_toll", ident, 7), override("note", ident)])
    page = (docs / "corrections/index.html").read_text()
    assert "Manual corrections (2)" in page and page.count('<span class="kind">Manual</span>') == 2


def test_names_come_from_the_scripts_and_wording_matches():
    util = (pages.SOURCE / "util.js").read_text()
    index = (pages.SOURCE / "index.html").read_text()
    assert pages.region("Gilgit-Baltistan") == "Illegally Pakistan-occupied Gilgit-Baltistan"
    assert pages.region("Azad Jammu and Kashmir") in util and pages.region("Punjab") == "Punjab"
    assert pages.labels("article.js", "RULES")["seed"] == "First article; it started this incident"
    assert [k for k, _, _ in pages.outcomes()][:2] == ["counted", "elsewhere"] and len(pages.outcomes()) == 11
    assert pages.labels("util.js", "BRANCHES")["police"] == "Police"
    assert pages.labels("incidents.js", "ACTION_NAMES")["set_toll"] == "Count set"
    assert pages.IDENTITY in index and pages.CAVEAT in index


def test_regions_are_named_the_same_on_generated_pages(tmp_path):
    docs, _ = render(tmp_path, [report(1, 2, district=None, province="Azad Jammu and Kashmir")])
    for name in ("day/2026-12-10", "week/2026-W50", "month/2026-12"):
        text = " ".join(Page(docs / name / "index.html").text)
        assert "Illegally Pakistan-occupied Kashmir" in text and "Azad Jammu" not in text, name


def test_wordmark_icons_become_initials(tmp_path):
    from PIL import Image
    (tmp_path / "icons").mkdir()
    for name, box in (("wide", (2, 26, 62, 38)), ("square", (8, 8, 56, 56))):
        img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
        img.paste((200, 0, 0, 255), box)
        img.save(tmp_path / f"icons/{name}.png", "PNG", optimize=True)
    assert pages._wordmark(str(tmp_path / "icons/wide.png"), 1) is True
    assert pages._wordmark(str(tmp_path / "icons/square.png"), 1) is False
    assert pages.initials("The Express Tribune") == "ET" and pages.initials("وكالة سبأ") == "و"


def test_an_empty_record_still_builds(tmp_path):
    docs, _ = render(tmp_path, [], runs=())
    assert (docs / "reports/index.html").is_file() and (docs / "embed/counter/index.html").is_file()
    assert json.loads((docs / "data.json").read_text())["incidents"] == []


def test_a_sweep_generates_the_pages(project, monkeypatch):
    from argparse import Namespace
    from pipeline import fetch
    monkeypatch.setattr(fetch, "sweep_sources", lambda *a: ([article("Two soldiers martyred in Bannu")], [], True))
    assert cli.sweep(Namespace(since=None, until=None, if_stale=None), datetime(2026, 12, 10, 12, tzinfo=timezone.utc)) == 0
    assert list((project / "docs/incident").glob("*/index.html"))
    assert (project / "docs/day/2026-12-10/index.html").is_file()


def test_incomplete_earlier_period_stays_out_of_the_headline_total(tmp_path, monkeypatch):
    from pipeline.common import config
    monkeypatch.setitem(config(), "complete_from", "2026-12-14")
    run = {**RUN, "at": "2026-12-22T06:00:00Z"}
    runs = [run, {**RUN, "at": "2026-12-22T09:00:00Z", "backfill": True}]
    reports = [report(1, 5, day=2), report(2, 3, day=9, publisher="BBC"), report(3, 2, district="Kurram", day=16)]
    docs, data = render(tmp_path, reports, runs=runs)
    later = sum(i["toll"] for i in data["incidents"] if i["date"] >= "2026-12-14")
    everything = sum(i["toll"] for i in data["incidents"])
    assert 0 < later < everything
    assert data["totals"]["confirmed"] == later == sum(data["by_branch"].values()) == data["daily"][-1]["cumulative"]
    assert data["earlier"]["confirmed"] == everything - later and data["earlier"]["last"] == "2026-12-13"
    assert sum(d["deaths"] for d in data["daily"]) == everything and data["daily"][0]["cumulative"] is None
    assert data["last_sweep_at"] == run["at"]  # a backfill is not an update
    summary = json.loads((docs / "summary.json").read_text())  # the embeds
    assert summary["tracking_start"] == summary["daily"][0][0] == "2026-12-14" and summary["updated"] == run["at"]
    text = lambda p: " ".join(Page(docs / p / "index.html").text)
    assert "Incomplete record." in text("day/2026-12-02") and "Incomplete record." not in text("day/2026-12-16")
    assert "Incomplete record." in text("week/2026-W49") and "Incomplete record." not in text("week/2026-W51")
    assert "previous week is incomplete" in text("week/2026-W51")
    rows = (docs / "incidents.csv").read_text().splitlines()
    assert sorted(r.rsplit(",", 1)[1] for r in rows[1:]) == ["complete", "incomplete period", "incomplete period"]


def test_the_hand_written_files_carry_the_site_address():
    from pipeline.address import SITE
    from pipeline.common import ROOT
    assert SITE == f"https://{(ROOT / 'docs/CNAME').read_text().strip()}/"
    index, missing = ((ROOT / f"docs/{n}.html").read_text(encoding="utf-8") for n in ("index", "404"))
    assert f'<link rel="canonical" href="{SITE}">' in index and f'content="{SITE}share.png"' in index
    assert "/piss/" not in missing and ".github.io" not in index + missing
