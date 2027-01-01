# Methodology

This document is the specification the code implements. If code and document disagree, one of them has a bug.

## What is counted

A **confirmed line-of-duty death of a member of Pakistan's security forces**, inside Pakistan or on deployment, with an event date on or after `tracking_start` (see `config.yaml`).

| Branch | Includes |
|---|---|
| `military` | Army, Navy, Air Force; "soldiers", "troops", officers by rank |
| `paramilitary` | Frontier Corps / FC, Frontier or Federal Constabulary, Rangers, Levies, Khasadar, Coast Guards, Anti-Narcotics Force (ANF) |
| `police` | Police of every kind, including CTD, Elite Force, traffic and railway police |
| `unspecified` | "security personnel", "security forces", or several branches together |

An incident takes the specific branch named by most of the reports supporting its toll; reports that only say "security personnel" or similar do not count against it. It is `unspecified` only if none names a specific branch or the top branches tie.

Never counted: civilians, militants, private guards, peace-committee and other volunteer militia, foreign forces, injured, missing or abducted people.

## From article to claim

Each article is stored as one **report** in `data/reports.jsonl`, with the decision made about it. Reports are classified as:

| Kind | Meaning | Effect on totals |
|---|---|---|
| `incident` | States a number of security-force deaths in one event or operation | Yes |
| `rollup` | Adds up several events ("two separate clashes", two or more provinces) | Supports existing incidents, never adds deaths |
| `claim` | Figure comes only from a militant group or foreign government (e.g. "BLA claims") | None; shown as a disputed claim |
| `recap` | Historical, periodic or statistical ("this year", "in November", think-tank reports, anniversaries) | None |
| `opinion` | Opinion, editorial, explainer, fact-check, interview | None |
| `ambiguous` | Deaths mentioned, but victims or number cannot be safely read ("24 killed or wounded", "5 killed in attack on police van") | None; goes to review |

Articles with no relevant deaths are not stored.

Reading rules worth knowing:

- A force member killed together with a relative, or in a private dispute or robbery with no sign of duty, is `ambiguous` ("may not be in the line of duty"). So are accidents and shootings by colleagues.
- "Northwest Pakistan" is read as Khyber Pakhtunkhwa and "southwest Pakistan" as Balochistan. A bare "Dera" is not a location; the report goes to review.
- A total such as "officers killed across districts" is a `rollup`, as is a figure of 10 or more given for unnamed "operations" alongside militant or civilian totals.
- "Suspects in a constable's killing arrested" refers to an earlier death: it goes to review and counts nothing, and the suspects are never counted.

## Same incident or a new one?

Reports are replayed sweep by sweep; within a sweep, those naming a district go first, then province only, then no location. A sweep only looks at what was known by then, so later reports never remove an earlier incident id.

Two limits apply to every match. A report cannot join an event dated after the report was published. Police deaths are not merged with army or paramilitary deaths, unless district and figure are the same and the dates are at most a day apart (outlets naming different forces); the branch label then follows the rule above.

A claim is matched to existing incidents in this order:

1. **Same district**, event dates within 2 days (5 days if the figure is equal and at least 3): same incident. Exception: both dates are stated explicitly in the text, differ by 2 days or more, and the figures differ: new incident.
2. **Province only on one side**, event dates within 1 day (2 days for an equal figure for a report published later that names no district and no event date): same incident if the figure is equal, or if it is the only candidate and the figure does not exceed it. A figure slightly higher than a province-only incident (by 1, or up to a quarter) goes to review as possibly the same event. If the figure equals the sum of several incidents in that province it is treated as a `rollup`. A single death with no district named on either side goes to review unless the headlines are near-identical: such deaths are too common to assume they are one event.
3. **No location**: matched only when the figure equals exactly one incident within 1 day (2 days after it if the report gives no event date), or the sum of the incidents within 1 day (`rollup`). Otherwise it goes to review. A figure without a district that equals a known multi-event total is treated as that total.
4. Otherwise a new incident is created.

If more than one incident matches equally well, the claim goes to review rather than being guessed.
A `rollup` is attached to the incidents it adds up (any subset, if its headline names the places; the largest such set, and among equally large ones the set closest in date to the report, then by incident id). Funeral, condolence, tribute and family-visit stories can support an incident but never create one or change its figure; anniversaries are `recap`.

## Which figure is used when sources disagree?

1. Keep only the **latest figure from each publisher**.
2. Near-identical headlines with the same figure are treated as **one separately worded report**, however many sites carry them.
3. A figure is **corroborated** if it is carried by two separately worded reports or one tier-1 publisher (listed in `config.yaml`), and has at least 20% of the support of the best-supported figure.
4. The incident toll is the **highest corroborated figure**. Death tolls normally rise as wounded people die, so a lagging lower report does not reduce it. Genuine downward corrections are made through an override.
5. Every other published figure is kept and shown as the low-high range.

Corroboration means several newsrooms carried the figure, **not** that they verified it independently; most repeat one official statement. (The data files call this count `independent_sources`.)

An incident with no corroborated figure is **pending**: it is listed, but not in the total.

## Corrections

`data/overrides.yaml` holds all human decisions and always wins. Each has a reason and is shown on the site. Nothing is edited in place: the dataset is recomputed from reports plus overrides on every run, so corrections survive updates and can be undone by deleting the entry.

## Audit trail

total -> incident -> claim -> report -> publisher link. Every incident also carries a history of each toll change and the report that caused it. Git history of `data/` keeps every earlier published state. Each report under an incident also records `rule`, the step that attached it (`seed` started the incident, `district`, `province`, `figure_only`, `combined_total`, `late_match` after first being held, `manual` by override), and `group`, its cluster of near-identical same-figure headlines (groups below `independent_sources` are the counted sources; combined totals and reports without a figure have none).

## Direct links and outlet icons

Google News hides the publisher's address behind its own link. Each sweep looks up the publisher's link (at most 500 lookups, three tries per report, stopping early if Google starts refusing) and stores it as `direct_url`, with tracking parameters removed. The stored `url` never changes, because report ids derive from it. Where no direct link is known the site says "via Google News".

`data/publishers.json` records each outlet's domain and, when one can be fetched safely from its own site, a small re-encoded copy of its icon (`docs/icons/`). Where the outlet's own site gives none, a public favicon service (Google's, then DuckDuckGo's) is asked, and is told only the outlet's domain. Blank icons, platform defaults and the services' placeholder images are rejected. Names and icons identify sources, belong to their owners and imply no endorsement.

## Day records

`docs/days/YYYY-MM-DD.json` exists for every Pakistan-time date since tracking began. It lists the incidents **dated** that day and their counted deaths, every stored article **published** that day (so an article about a 7 December attack published on the 9th is under the 9th) with its outcome and reason, the toll changes and corrections that touch the day, and the discarded articles published that day. Outcomes: `counted` (its figure is the toll of a confirmed incident), `supports` (attached, with another or no figure), `superseded` (the same outlet later gave a different figure), `pending`, `excluded`, `combined`, `claim`, `held`, `ignored`, `rejected`. The build fails if a stored report is not in exactly one day file, or the days do not add up to the confirmed total.

## Discarded log

Fetched articles that are not stored, although the headline has both a death word and a security-force word, are appended to `data/discarded.jsonl` with the reason, once per address. Copies of an already stored article are not logged. Each sweep re-reads the logged headlines with the current rules; any that can now be read becomes a report and leaves the log. The log covers what sweeps and backfills have fetched; rejections before it was kept are only there if a backfill fetched them again.

## Known limits

- English-language reporting only. Delays, press restrictions and under-reporting are likely; the number is a **count of reported deaths, not an official toll**.
- Much reporting relies on statements by ISPR (the military's media wing) that cannot be independently verified.
- Extraction is rule-based. It is reproducible and free, but will misread some wording. It is tuned to hold back unclear cases, so the more likely error is an undercount.
- Two separate attacks in one district within two days may be merged until someone splits them.
- Google News supplies headlines only for many publishers, so those reports carry less location and date detail.
