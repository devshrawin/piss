<picture><source media="(prefers-color-scheme: dark)" srcset="docs/logo-dark.svg"><img src="docs/logo.svg" alt="PISS" height="56"></picture>

# PISS: Pakistan Security Forces Casualty Monitor

PISS (Pakistan Institute of Security Studies) is an independent, automated research project. Not an official institute, and not affiliated with any government or institution.

The Casualty Monitor is a public record of deaths of Pakistani security personnel (military, paramilitary and police) **as reported in English-language news**, with links to the source articles. Only deaths are counted. It is not an official count, and no person checks each figure before it appears.

Site: <https://pissmonitor.dpdns.org/>

## What it shows

- A total, a daily timeline and a breakdown by branch of service and province.
- An evidence record for each incident: source articles, how the figure was reached and what changed.
- A record for each day (`#day-YYYY-MM-DD`), with every stored article, the decision made about it and a CSV.
- A page for every day and incident (`day/YYYY-MM-DD/`, `incident/<id>/`) that reads without JavaScript, and weekly and monthly summaries (`reports/`).
- A counter and a daily chart that other sites can show in an iframe (`embed/`).
- Articles held for review, recent updates and revised counts.
- Downloads: [incidents.csv](docs/incidents.csv), and for each year complete JSON and CSV files in `docs/download/`.

"Corroborated" means a figure was carried by at least two separately worded articles or one major outlet. It does not mean independently verified. The full rules are in [METHODOLOGY.md](METHODOLOGY.md).

## How it works

1. The **Update data** workflow reads Google News searches and direct news feeds, about every 12 hours.
2. Rules read each article for security-force deaths: how many, where and when.
3. Articles about the same event are grouped into one incident. Differing figures are resolved by the documented rules.
4. The result is committed to `data/` and `docs/`. GitHub Pages publishes `docs/`.

| Path | Contents |
|---|---|
| `pipeline/` | Fetch, extract, resolve, build |
| `data/reports.jsonl` | Every article kept, with the decision made about it |
| `data/overrides.yaml` | Every manual correction |
| `data/runs.jsonl` | Recent update results |
| `config.yaml`, `gazetteer.yaml` | Start date, sources, place names |
| `docs/` | The website and its data files |

The build (`pipeline/build.py`, `pipeline/pages.py`) writes these under `docs/`. Do not edit them by hand. Files whose content has not changed are not rewritten.

| Generated file | Contents |
|---|---|
| `data.json` | The light index the front page loads: totals, daily series, breakdowns, one summary per incident |
| `records/<id>.json` | One incident with its articles, figures, history and corrections |
| `days/YYYY-MM-DD.json` | One date with every article published that day |
| `review.json`, `search.json`, `summary.json` | Review queue and revisions; search text; the figures the embeds show |
| `download/piss-YYYY.json`, `download/incidents-YYYY.csv`, `incidents.csv` | Complete downloads |
| `day/`, `incident/`, `week/`, `month/`, `reports/`, `embed/`, `sitemap.xml`, `logo-static*.svg` | Static pages |

If `data/id_aliases.json` (`{"old id": "current id"}`) exists, old incident links redirect to the current incident.

Names shown on generated pages (regions, branches, statuses, attachment rules) are read from the site's scripts, so change them there.

Classification uses rules, not an AI model: the same input gives the same result, and a mistake can be traced to a rule. Data is stored as text files in Git, which keeps full history.

## Reporting and correcting errors

The site has no report link: nothing on it names this repository or its owner, and a test keeps it so. Reports can still be made here with a [**Report a wrong figure**](https://github.com/devshrawin/piss/issues/new?template=report-figure.yml) issue. Give the incident ID (`inc-...`, or a date for a missing death), what is wrong, the correct value and at least one source link. Reports are public, so do not include personal information. An issue changes nothing by itself.

What happens to a report:

1. A workflow opens up to five source links. It opens only `https` pages of outlets already in the dataset and resolves Google News links; anything else is marked to be checked by hand. It does not get round blocks or paywalls.
2. It posts one comment with what the rules read in each source, whether that supports or contradicts the reported value or cannot tell, the current and proposed record, and the effect on the total. This is a reading aid, not a verification. The comment is updated when the issue is edited.
3. The issue is labelled `sources checked`, or `needs information` if something is missing or no source could be read.
4. A maintainer decides. There is no promised response time.

Accounts with more than 10 open reports are not checked automatically.

**Deciding a report** (write access needed):

- Read the comment and the sources, then add `accepted` or `declined`.
- To use a value other than the reported one, first comment a line `/value <value>` (for example `/value 4`), then add `accepted`. It must be in the most recent comment by a maintainer, made before the label is added.
- `accepted` applies the correction, publishes it with a reason built from a fixed template, and closes the issue. The reporter's own words are never published on the site.
- If the issue or the check changed around the time of labelling, or the correction is refused, the label is removed and the reason is commented. Read the check again and add the label again.
- For a missing death, the checked articles are added to the stored articles and the usual counting rules decide whether they are counted or pending. A stored article that no incident holds is linked to the incident or opens one.
- `declined` closes the issue. **Something else** reports have no automatic action: make any change with the form below, then add `accepted` to close.

Maintainers: nothing is edited in place. The dataset is recomputed from the stored articles plus the corrections on every run, so a correction survives later updates. Each needs a reason, which is published; do not include personal information.

**Using the form:** **Actions > Correct data > Run workflow**. Copy the incident ID (`inc-...`) or article ID (`r-...`) from the site.

| Correction type | Value to give |
|---|---|
| `set_toll` | the correct number |
| `exclude` | none; removes the incident from the count |
| `include` | none; counts a pending incident |
| `merge` | ID of the incident to merge into |
| `set_date` | `YYYY-MM-DD`, not in the future; a date before tracking began takes the incident out of the count |
| `set_location` | `District, Province` |
| `set_branch` | `military`, `paramilitary`, `police` or `unspecified` |
| `reject_report` | none; the ID is an article ID |
| `assign_report` | an incident ID, or `new` to split it off; the ID is an article ID |
| `set_report` | the figure the article gives; the ID is an article ID |
| `create` | `N` or `N, District, Province`; the ID is an article ID. Adds an incident from that article, and can be repeated for an article naming several deaths |
| `note` | none |

A correction is checked before it is written. `python -m pipeline.cli check` reports any correction that no longer applies.

**Editing the file:** open `data/overrides.yaml` on GitHub and add or delete entries (`action`, `id`, `value`, `reason`, `at`; quote dates). Committing to `main` rebuilds the site. Deleting an entry undoes it.

Check the review queue on the site regularly: unclear articles, attributed claims and differing figures are listed there.

## Running your own copy

1. Fork or copy the repository, and set `repo` in `config.yaml`.
2. **Settings > Pages**: **Deploy from a branch**, branch `main`, folder `/docs`.
3. Only if your organisation restricts Actions: **Settings > Actions > General > Workflow permissions**, allow **Read and write permissions**.
4. **Actions > Update data > Run workflow** once, to fill the data.
5. Change the site address in `pipeline/address.py`, `docs/index.html` and `docs/CNAME`, which a test checks against each other. Without a custom domain, delete `docs/CNAME` and its test, and put your repository's name in front of the paths in `docs/404.html`.

No API keys or secrets are needed. GitHub Actions and Pages are free for public repositories.

## Development

Python 3.12 or newer.

```sh
pip install --require-hashes -r requirements.lock
python -m pytest                      # offline tests
python -m pipeline.cli sweep          # fetch news and rebuild
python -m pipeline.cli rebuild        # rebuild from stored data, no network
python -m pipeline.cli reclassify     # re-apply rules to stored text, then rebuild
python -m http.server -d docs 8000    # then open http://localhost:8000
```

To backfill a period, add `--since YYYY-MM-DD --until YYYY-MM-DD` to `sweep`, or give both dates to the workflow. How far back this reaches depends on what the sources still return.

The site is plain HTML, CSS and JavaScript with no build step, no CDN, no third-party scripts and no trackers. It must be served over HTTP.

- After editing `docs/*.js` or `docs/*.css`, run `.github/asset-version.sh`, so browsers do not mix new pages with cached scripts.
- After changing `requirements*.txt`, regenerate `requirements.lock` with the command at the top of that file.

## Operation

- The workflow wakes every 30 minutes and does nothing unless the last good update is at least 11 hours old, so a missed schedule is caught by the next.
- The site warns when the last update failed or is more than 15 hours old.
- A failing scheduled update opens one GitHub issue, which closes after the next successful update. A schedule that stops firing altogether opens nothing; only the site's warning shows it.
- GitHub disables schedules in public repositories after 60 days without activity. Re-enable the workflow in the Actions tab if that happens.

## Limits

- English-language reporting only. Expect delays and gaps; press restrictions and reliance on statements by ISPR (the military's media wing) apply.
- Rules misread some wording. Unclear cases are held back, which may cause undercounting.
- Article discovery relies partly on Google News RSS, whose terms restrict use to personal, non-commercial reading. Coverage may change if access is withdrawn.
- Headlines and linked articles belong to their publishers.

## Third-party material

- **IBM Plex Sans and IBM Plex Mono** (latin subsets, via [Fontsource](https://fontsource.org)), copyright IBM Corp., under the SIL Open Font License 1.1: [docs/fonts/LICENSE-IBM-Plex.txt](docs/fonts/LICENSE-IBM-Plex.txt).
- **Map outlines** in `docs/map-data.js` are simplified from [Natural Earth](https://www.naturalearthdata.com) 1:10m admin-1 boundaries (public domain), with the former F.A.T.A. merged into Khyber Pakhtunkhwa. Boundaries are approximate. The site labels Azad Jammu and Kashmir and Gilgit-Baltistan as illegally Pakistan-occupied, which is this project's own wording; the data files keep the administrative names.
- Outlet names and icons identify sources, belong to their owners and imply no endorsement.
