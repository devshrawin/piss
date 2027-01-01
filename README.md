# PISS: Pakistan Security Forces Casualty Monitor

PISS, the "Pakistan Institute of Security Studies", is an independent, automated project. The name is a joke. It is not a real institute and is not affiliated with any government.

The Casualty Monitor is a public web page counting line-of-duty deaths of Pakistani security forces (military, paramilitary, police) **as reported in English-language news**. It shows a running total, a daily timeline, a breakdown by branch and province, an evidence record for each incident linked to its source reports, and a Research Desk listing what was held back or revised.

Every date also has a **day record** (`#day-YYYY-MM-DD`): the count, a sentence explaining it, the incidents dated that day, every stored article published that day with the decision made about it and why, changes, discarded articles, and a CSV of the day. It is reached from the charts, the daily table, a date picker and the dates in the incident list. Each article is shown with its outlet's icon and name, its headline linking to the source, and the destination domain (or "via Google News"). Outlet names and icons identify sources, belong to their owners and imply no endorsement. Here "casualty" means deaths only.

It is a count of reported deaths, **not an official toll**. Civilians, militants and injured people are not counted. The full rules are in [METHODOLOGY.md](METHODOLOGY.md).

Once set up it runs by itself: about every 12 hours it reads recent news, updates the data and refreshes the site.

Site address after setup: <https://devshrawin.github.io/piss/>

## One-time setup

1. Merge this work into `main`. Schedules and the manual workflow buttons only work from the default branch.
2. **Settings > Pages > Build and deployment**: choose **Deploy from a branch**, branch `main`, folder `/docs`.
3. Only if your organisation restricts Actions: **Settings > Actions > General > Workflow permissions**, allow **Read and write permissions**.
4. **Actions > Sweep > Run workflow** once, to fill the data straight away.

No API keys or secrets are needed.

## How it works

1. The **Sweep** workflow fetches Google News searches and direct news feeds.
2. Rules read each article and decide whether it states security-force deaths, and how many, where and when.
3. Reports about the same event are grouped into one incident. Conflicting figures are resolved by the documented rules.
4. The result is committed to `data/` and `docs/`. GitHub Pages publishes `docs/`.

| Path | Contents |
|---|---|
| `pipeline/` | Fetch, extract, resolve, build |
| `data/reports.jsonl` | Every report kept, with the decision made about it |
| `data/overrides.yaml` | Every human correction |
| `data/runs.jsonl` | Recent sweep results |
| `config.yaml`, `gazetteer.yaml` | Start date, sources, place names |
| `docs/` | The website, `data.json`, `incidents.csv`, one file per day in `days/` and outlet icons in `icons/` |

## Correcting mistakes

Nothing is edited in place. The dataset is recomputed from the stored reports plus your corrections on every run, so a correction survives later updates. Each one needs a reason, which is shown on the site.

**Using the form** (easiest): **Actions > Correct data > Run workflow**. Copy the incident id (`inc-...`) or report id (`r-...`) from the site.

| Action | Value to give |
|---|---|
| `set_toll` | the correct number |
| `exclude` | none; removes the incident from the count |
| `include` | none; counts a pending incident |
| `merge` | id of the incident to merge into |
| `set_date` | `YYYY-MM-DD` |
| `set_location` | `District, Province` |
| `reject_report` | none; the id is a report id |
| `assign_report` | an incident id, or `new` to split it off; the id is a report id |
| `note` | none needed |

**Editing the file:** open `data/overrides.yaml` on GitHub, click the pencil, and add or delete entries (`action`, `id`, `value`, `reason`, `at`). Committing to `main` rebuilds the site. Deleting an entry undoes it.

**Reports from readers:** every incident has a **Flag an error** link that opens a prefilled GitHub issue. Issues change nothing by themselves.

Check the **review queue** on the site's Research Desk now and then: unclear reports, militant claims and disputed figures wait there.

## Costs

Nothing, for a public repository: GitHub Actions and Pages are free for it, and no paid service is used. A private repository would use your Actions minutes and may need a paid plan for Pages.

## Running locally

Needs Python 3.12 or newer.

```sh
pip install -r requirements.txt -r requirements-dev.txt
python -m pytest                      # offline tests
python -m pipeline.cli sweep          # fetch news and rebuild
python -m pipeline.cli rebuild        # rebuild from stored data, no network
python -m pipeline.cli reclassify     # re-apply rules to stored text, then rebuild
python -m http.server -d docs 8000    # then open http://localhost:8000
```

To backfill a period: `python -m pipeline.cli sweep --since 2026-12-01 --until 2026-12-31`, or give the same dates to the Sweep workflow (always both dates). How far back this reaches depends on what the sources still return.

The site is plain HTML, CSS and JavaScript (ES modules) with no build step, no CDN, no third-party scripts and no trackers. It needs to be served over HTTP; opening `index.html` from disk does not work.

## Third-party material

- **IBM Plex Sans and IBM Plex Mono** (latin subsets, via [Fontsource](https://fontsource.org)), copyright IBM Corp., under the SIL Open Font License 1.1: [docs/fonts/LICENSE-IBM-Plex.txt](docs/fonts/LICENSE-IBM-Plex.txt).
- **Map outlines** in `docs/map-data.js` are simplified from [Natural Earth](https://www.naturalearthdata.com) 1:10m admin-1 boundaries (public domain), with the former F.A.T.A. merged into Khyber Pakhtunkhwa. Boundaries are approximate and imply no position on disputed territory.

## Key decisions

- **Rules, not an AI model.** The same input gives the same result, mistakes can be traced to a rule, and there is no API key or bill. GitHub Models, the obvious free option, was retired on 30 July 2026.
- **Git as the database.** The data is small text files. History, backups and an audit trail come free.
- **Wake every 3 hours, sweep every 12.** GitHub sometimes skips scheduled runs. A run does nothing unless the data is at least 11 hours old, so one missed tick is caught by the next.
- **Pages from a branch.** No deploy step: a push to `main` that changes `docs/` publishes the site, including pushes made by the workflows.

## Limits

- English-language reporting only. Expect delays and gaps; press restrictions and reliance on ISPR (military) statements apply.
- Rules misread some wording. Unclear cases are held back, so an undercount is the likelier error.
- A sweep can be late. The site shows a warning if the last one was over 26 hours ago.
- A failed workflow run triggers GitHub's failure email (check your notification settings). A schedule that stops firing altogether does not, and only the site's warning will show it.
- GitHub disables schedules in public repositories after 60 days without repository activity. If that happens, re-enable the workflow in the Actions tab.
- **Google News RSS:** Google's terms for these feeds allow personal, non-commercial use in a feed reader. Using them for a public site may fall outside that. Decide whether this is acceptable for you; the alternative is to rely on publishers' own feeds, with lower coverage.
- Headlines and linked articles belong to their publishers.
