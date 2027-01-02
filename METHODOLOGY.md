# Methodology

An independent, automated research project. Not an official institute, and not affiliated with any government or institution.

This document specifies the rules the software implements. Please report any discrepancy.

Terms: an **article** is one news item; an **outlet** is who published it; an **incident** is one event or operation; a **figure** is a number of deaths stated in an article; the **count** is the number shown by this project.

## What is counted

A **reported death of a member of Pakistan's security forces**, in Pakistan or on deployment, on or after the start date (`tracking_start` in `config.yaml`). Deaths with signs of being unrelated to duty are held for review.

| Branch | Includes |
|---|---|
| `military` | Army, Navy, Air Force, peacekeepers; "soldiers", "troops", sailors, airmen, officers by rank |
| `paramilitary` | Frontier Corps / FC, Frontier or Federal Constabulary, Rangers, Levies, Khasadar, Coast Guards, Anti-Narcotics Force (ANF) |
| `police` | Police of every kind, including CTD, Elite and Dolphin forces, excise, traffic and railway police |
| `unspecified` | "security personnel", "security forces", or several branches together |

An incident takes the specific branch named by most of the articles supporting its figure; articles that only say "security personnel" or similar do not count against it. It is `unspecified` only if none names a specific branch or the top branches tie.

Never counted: civilians, militants, private guards, peace-committee and other volunteer militia, foreign forces, retired or former members, injured, missing or abducted people. A member found dead after being abducted is counted.

## From article to claim

Each article is stored once in `data/reports.jsonl`, with the decision made about it:

| Kind | Meaning | Effect on the count |
|---|---|---|
| `incident` | States a number of security-force deaths in one event or operation | Yes |
| `rollup` | Adds up several events ("separate attacks", two places or provinces) | Supports existing incidents, never adds deaths. A headline with one security death and several places is read as an incident with no district |
| `claim` | The figure comes from, or rests only on, a militant group or foreign government | None; shown as an attributed claim |
| `recap` | Historical, periodic or statistical ("this year", think-tank reports, anniversaries) | None |
| `opinion` | Opinion, editorial, explainer, fact-check, interview | None |
| `ambiguous` | Deaths are mentioned but victims, number or duty cannot be read reliably; also denials | None; goes to review |

Articles with no relevant deaths are not stored.

### Who says so

Figures attributed only to militant groups or foreign governments never enter the count. Statements by Pakistani authorities are counted when outlets report them.

- Any attribution is a claim, wherever it appears: "says the Taliban", "Kabul:", "BLA claims", a militant spokesperson.
- A named group stated as the killer ("BLA kills 17 soldiers") is a claim unless a major outlet carries it or a Pakistani official source is cited.
- A foreign state's or the Afghan Taliban's action ("Afghan forces kill 15 soldiers") is a claim unless a Pakistani official source is cited, whoever carries it.
- Several outlets repeating a claim never turn it into a report.
- A denial ("ISPR denies reports of 10 soldiers killed") is not a report of deaths.

### Other reading rules

- A figure is also a claim when a Baloch or militant group is said to claim it, when an Afghan ministry is the source, when an Afghan or separatist outlet reports border or battle losses without a Pakistani source, or when a toll of 15 or more stands beside a group's name with neither a Pakistani official source nor a major or Pakistani outlet.
- A total covering several days ("this week", "in recent attacks") or a long operation (150 or more dead in all) is a round-up, and the same figure repeated elsewhere without a district is held for review.
- A figure that mixes security personnel and civilians is `ambiguous`.
- A retired or former member, an accident (aircraft or helicopter crash, ravine or gorge crash, being hit by a vehicle, avalanche), a shooting by a colleague, or a death in a private dispute or robbery with no sign of duty is `ambiguous`.
- A place name shared with somewhere abroad (Poonch, Hyderabad, Punjab, Mirpur, Khar, Tank, Dasht, Bagh, Kotli) does not by itself show that a story is about Pakistan.
- "Northwest Pakistan" is read as Khyber Pakhtunkhwa and "southwest Pakistan" as Balochistan. "Dera" alone could mean several places, so the article is held for review.
- Where the dead were buried is not where they died. A weekday naming a coming event is not the date of the death.
- "Suspects in a constable's killing arrested", or a militant "behind" an earlier attack being killed, refers to an earlier death: it goes to review and counts nothing.

## Same incident or a new one?

Articles are processed **by the day they were published**, never by when an update fetched them, so the result does not depend on how often updates run. Within a day, those naming a district go first, then province only, then no location. Each day looks only at what had been published by then.

An incident covers a **span** of dates: those its articles state, up to three days apart (if none states a date, the first publication date and at most the next day). Matching uses the whole span. An article cannot join an event dated after it was published. Police deaths are not merged with army or paramilitary deaths, unless district and figure are the same and the dates are at most a day apart.

1. **Same district**, within 2 days of the span (5 days if the figure is equal and at least 3): same incident. Exception: both dates are stated explicitly, differ by 2 days or more, and the figures differ: new incident. A single death up to 7 days later joins an earlier single death only if both name the same victim or, naming nobody, the same post.
2. **District named on one side only**, same province, within 1 day (2 days for an equal figure in an article that states no date): same incident if the figure is equal, or if it is the only candidate and the figure does not exceed it. An article naming a district never joins an incident without one if its figure is smaller. A slightly higher figure for a province-only incident (by 1, or up to a quarter) goes to review. A single death with no district on either side goes to review unless the headlines are near-identical.
3. **No location**: matched only when the figure equals exactly one incident within a day, or the sum of the incidents within a day (`rollup`). Otherwise it goes to review.
4. Otherwise a new incident is created.

**Two single deaths are not assumed to be one.** Where a single death would join another in the same district: if both name victims and no name agrees, they are separate incidents; if they differ in post or rank, one is a soldier and the other a policeman, or the article speaks of "another" officer, the article goes to review.

**A later large attack is not a rising toll.** A figure of five or more, at least four times the district's incident and dated after it, starts a new incident unless the article says the toll rose.

**A large event reported with and without its district is counted once.** For tolls of five or more, an incident without a district joins one in the same province and force whose date is within a day (two for an equal figure) and whose figure is within a third.

**Smaller later events are never absorbed.** A figure that no article gave for the incident, lower than its count and dated after its span, goes to review as a possibly separate event. So does a single death with no district next to an incident of three or more.

If more than one incident matches equally well, the article goes to review.

A `rollup` is attached to the incidents it adds up (a subset only if its headline names the places). "Separate attacks in Dera Ismail Khan" adds up only incidents in that district. A province-wide figure that equals the sum of the district incidents around it is treated as their total, whichever was published first. Funeral, condolence and family-visit stories can support an incident but never create one or change its figure.

## Which figure is used when articles differ?

1. Keep each outlet's latest figure, by publication time. A later **lower** figure replaces a higher one from the same outlet only if it says it is a correction.
2. Near-identical headlines with the same figure are treated as **one separately worded article**, however many sites carry them.
3. A figure is **corroborated** if it is carried by two separately worded articles or one major outlet (`tier1` in `config.yaml`), and has at least 20% of the support of the best-supported figure.
4. A later rise is not outvoted: a higher figure carried by two separately worded articles or a major outlet, published after most of the coverage, counts without the 20% test if it comes from a major outlet or says the toll rose ("rises to six", "another succumbs").
5. The count is the **highest corroborated figure**. Death tolls normally rise as wounded people die.
6. Every other published figure is kept and shown as the low-high range.

**Corroborated does not mean independently verified.** It means several newsrooms, or one major outlet, carried the figure; most repeat one official statement. (The data files call the status `confirmed` and the number of separately worded articles `independent_sources`.)

An incident with no corroborated figure is **pending**: listed, but not counted. An incident is also held as pending (flag `possible_duplicate`) if it repeats another's figure, date and province under a different district and rests on a single article.

## Corrections

`data/overrides.yaml` holds all manual corrections, which take precedence. Each has a reason and is shown on the site. Nothing is edited in place: the count is recomputed from articles plus corrections on every run, so a correction survives updates and can be undone by deleting its entry. Each entry remembers its article ids, so it still applies when an incident's ID changes.

| Action | `id` | `value` |
|---|---|---|
| `set_toll` | incident | the count |
| `exclude`, `include`, `note` | incident | none |
| `merge` | incident | the incident to merge into |
| `set_date` | incident | `YYYY-MM-DD`, not in the future; a date before tracking began takes the incident out of the count |
| `set_location` | incident | `District, Province` or `Province`, spelled as in `gazetteer.yaml` |
| `set_branch` | incident | `military`, `paramilitary`, `police` or `unspecified` |
| `reject_report` | article | none |
| `assign_report` | article | an incident ID, or `new` |
| `set_report` | article | the figure the article gives, where the software could not read it |
| `create` | article | `N` or `N, District, Province`: opens an incident from the article. One article naming several deaths can be used more than once |

The correction command checks an entry against the data it would produce before writing it. An entry that cannot be applied (hand-edited mistakes, unknown ID) is skipped, listed on the site as "Correction not applied", and fails `python -m pipeline.cli check`.

### Reader reports

Anyone can report a wrong figure through a public form. An automatic check opens the source links it can, reads them with the same rules as an update, and states whether each supports or contradicts the reported value, or that it cannot tell. This is not verification, and it changes nothing. Only a maintainer can accept a report. An accepted correction is recorded like any other, with the report number and a reason built from a fixed template. For a missing death, the checked article is added to the stored articles and the usual counting rules decide whether it is counted or pending.

## Article dates

Google News sometimes lists an old story under a new date. Once the publisher's link is known, the date in the article's address and the publication date stated by the page (meta tags or structured data) are compared with the listed date, where the page is openly readable. If the article is older by more than three days, its own date is used; if address and page disagree by more than that, the article goes to review. Later dates are treated as edits. A page that refuses the request is not retried. At most 60 pages are checked per update.

## Backfilled period

Tracking starts on 1 January 2026. January to November 2026 was collected afterwards, in January 2027, from Google News searches limited to past date windows (four days, then single days for the searches that gained from it, plus the `backfill_queries` listed in `config.yaml`, which routine updates do not run); direct feeds do not reach back. It is marked as a backfill in `data/runs.jsonl` and does not count as an update. Coverage of past dates is thinner than of current news: a search for a past window returns only part of what was published, many articles are known by headline alone, and links to publishers were looked up for the articles that incidents rest on, not for all. Set against published monthly totals for the same period, the record holds roughly half of the deaths, and much less in March, August and October.

For that reason the headline total, the regional and branch breakdowns, the cumulative chart and the embeds start on `complete_from` in `config.yaml` (1 December 2026). Earlier incidents are listed, searchable and downloadable, and every page and chart that shows them says that the record is incomplete and the count a minimum. In the CSV files the `record` column says which period an incident falls in.

## Updates

An update is **failed** if fewer than `min_items` items come back or most Google News searches fail: the previous data is kept. It is **degraded** if more than a third of sources fail or far fewer articles than usual arrive: new data is published. Either is recorded with a reason, does not move the "last update" time, and ends in an error. The next update reaches back to the last successful one, up to 30 days.

If a publisher changes the article at an address, the newer version **supersedes** the older, including when it no longer reports a death. The older version stays on record.

## Audit trail

Count -> incident -> figure -> article -> outlet link. Every incident also carries a history of each change and the article that caused it. Git history of `data/` keeps every earlier published state. Each article under an incident records `rule`, the step that attached it (`seed` started the incident, `district`, `province`, `figure_only`, `combined_total`, `late_match` after first being held, `manual` by correction), and `group`, its cluster of near-identical same-figure headlines (groups below `independent_sources` are the counted ones; combined totals and articles without a figure have none).

## Direct links and outlet icons

Google News hides the publisher's address behind its own link. Each update looks up the publisher's link (at most 500 lookups, three tries per report, stopping early if Google starts refusing) and stores it as `direct_url`, with tracking parameters removed. The stored `url` never changes, because report ids derive from it. Where no direct link is known the site says "via Google News".

`data/publishers.json` records each outlet's domain and, when one can be fetched safely from its own site, a small re-encoded copy of its icon (`docs/icons/`). Where the outlet's own site gives none, a public favicon service (Google's, then DuckDuckGo's) is asked, and is told only the outlet's domain. Blank icons, platform defaults and the services' placeholder images are rejected. Names and icons identify sources, belong to their owners and imply no endorsement.

## Day records

`docs/days/YYYY-MM-DD.json` exists for every Pakistan-time date since tracking began. It lists the incidents **dated** that day and their counted deaths, every stored article **published** that day (so an article about a 7 December attack published on the 9th is under the 9th) with its outcome and reason, the count changes and corrections that touch the day, and the discarded articles published that day. Outcomes: `counted` (its figure is the count of a corroborated incident), `supports` (attached, with another or no figure), `superseded` (the outlet later gave a different figure or changed the article), `pending`, `excluded`, `combined`, `claim`, `held`, `ignored`, `rejected`. The build fails if a stored report is not in exactly one day file, or the days do not add up to the total.

## Discarded log

Fetched articles that are not stored, although the headline has both a death word and a security-force word, are appended to `data/discarded.jsonl` with the reason, once per address. Copies of an already stored article are not logged. Headlines rejected as not about Pakistan are never promoted from the log. Each update re-reads the logged headlines with the current rules; any that can now be read becomes a report and leaves the log. At most 40 entries are kept for each publication day, keeping first those a better rule could still read. The log covers what updates and backfills have fetched; rejections before it was kept are only there if a backfill fetched them again.

## Known limits

- English-language reporting only. Delays, press restrictions and under-reporting are likely; the number is a **count of reported deaths, not an official count**.
- A death reported by one outlet only, unless that outlet is major, is pending and not counted.
- Much reporting relies on statements by ISPR (the military's media wing) that cannot be independently verified.
- Extraction is rule-based and will misread some wording. Unclear cases are held back, which may cause undercounting.
- Two separate attacks in one district within two days may be merged until corrected, especially when headlines give no names.
- One event reported under two districts by several outlets each may be counted twice until corrected.
- A story re-dated by Google News long after the event cannot always be recognised.
- An incident's ID can change if an earlier article about it is found later. Corrections follow it, and `data/id_aliases.json` maps each retired ID to the incident that now holds most of its articles.
- Google News supplies headlines only for many publishers, so those articles carry less location and date detail.
- January to November 2026 were collected after the fact and are incomplete. Their monthly counts should be read as minimums of what was reported, not as totals for the period.
