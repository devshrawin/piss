// The day record: everything behind one Pakistan-time date, loaded from days/YYYY-MM-DD.json on demand.
import {
  $, el, state, list, str, num, has, fmt, label, plural, plain, place, formatDate, formatTime, pktDate, hashLink, dayLink,
  addIcons, issueLink, reportButton, reportNote, BRANCHES,
} from './util.js?v=85d311e7';
import { article, firstFew, copyButton, figureText, RULES } from './article.js?v=85d311e7';
import { statusTag, filterBy } from './incidents.js?v=85d311e7';

const OUTCOMES = [
  ['counted', 'Used for the count', 'Attached to a corroborated incident and reports the figure used.'],
  ['elsewhere', 'Used for another day\u2019s count', 'Reports the figure used for an incident that happened on a different date, so its deaths are in that day\u2019s count.'],
  ['supports', 'Supporting articles', 'Attached to a corroborated incident with a different figure or none.'],
  ['pending', 'Pending', 'Attached to an incident that still awaits corroboration. Not in the total.'],
  ['superseded', 'Superseded', 'Replaced by a later figure.'],
  ['combined', 'Combined totals', 'Add up several events. They never add deaths.'],
  ['excluded', 'Excluded', 'Attached to an incident removed from the count.'],
  ['claim', 'Attributed claims, not counted', 'Figures only from militants or foreign governments.'],
  ['held', 'Held for review', 'Could not be read or matched reliably.'],
  ['ignored', 'Not relevant to the count', 'Recaps, anniversaries, opinion and similar.'],
  ['rejected', 'Rejected', 'Removed by a manual correction.'],
];
const cache = new Map();
let ticket = 0;
let pending;
let unavailable = false;

const incidentsById = () => new Map(list(state.data.incidents).map((i) => [i.id, i]));

export function dayRange() {
  const d = state.data.days || {};
  const daily = list(state.data.daily);
  return { first: str(d.first || state.data.tracking_start || daily[0]?.date), last: str(d.last || daily.at(-1)?.date) };
}

/** A real calendar date written exactly YYYY-MM-DD. Only such a string ever becomes part of a path. */
export function validDate(value) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
  const time = Date.parse(`${value}T00:00:00Z`);
  return !Number.isNaN(time) && new Date(time).toISOString().slice(0, 10) === value;
}

const shift = (date, days) => new Date(Date.parse(`${date}T00:00:00Z`) + days * 86400000).toISOString().slice(0, 10);
const joined = (items) => (items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items.at(-1)}`);
const were = (n) => (n === 1 ? 'was' : 'were');
const belong = (n) => (n === 1 ? 'belongs' : 'belong');

/* ---------- parts ---------- */

function sentence(date, articles) {
  const n = articles.length;
  if (!n) return 'No articles were published this day.';
  const byId = incidentsById();
  let here = 0;
  let elsewhere = 0;
  const dates = new Set();
  for (const a of articles) {
    const found = list(a.incidents).map((i) => str(i.date || byId.get(i.id)?.date)).filter(Boolean);
    if (!found.length) continue;
    if (found.includes(date)) here += 1;
    else { elsewhere += 1; found.forEach((d) => dates.add(d)); }
  }
  const none = n - here - elsewhere;
  const others = [...dates].sort();
  const parts = [];
  if (here) parts.push(`${fmt(here)} ${belong(here)} to an incident dated this day`);
  if (elsewhere) {
    const where = others.length === 1 ? `an incident on ${formatDate(others[0])}`
      : others.length <= 3 ? `incidents on ${joined(others.map((d) => formatDate(d)))}` : `incidents on ${fmt(others.length)} other dates`;
    parts.push(`${fmt(elsewhere)} ${belong(elsewhere)} to ${where}`);
  }
  if (none) parts.push(`${fmt(none)} ${were(none)} not counted`);
  return `${plural(n, 'article')} ${were(n)} published this day: ${parts.join(', ')}.`;
}

function whyZero(incidents) {
  if (!incidents.length) return 'No incidents are recorded for this day. Reporting may be delayed or incomplete.';
  const waiting = incidents.filter((i) => i.status === 'pending');
  if (waiting.length) {
    const deaths = waiting.reduce((sum, i) => sum + num(i.toll), 0);
    return `The count is zero because no incident dated this day is corroborated: ${plural(deaths, 'reported death')} in ${plural(waiting.length, 'pending incident')} ${were(waiting.length)} not yet corroborated.`;
  }
  return 'The count is zero because no incident dated this day is corroborated.';
}

function incidentItem(i, lead) {
  return el('li', {},
    el('div', { class: 'toll mono' }, has(i.toll) ? fmt(i.toll) : '\u2013', el('small', { text: i.status === 'confirmed' ? 'killed' : 'not counted' })),
    el('div', {},
      el('div', { class: 'where' }, place(i), ' ', statusTag(i.status)),
      el('div', { class: 'byline', text: label(BRANCHES, i.branch) }),
      lead ? article(lead) : null,
      hashLink(i.id, 'View evidence', 'evidence')));
}

function articleItem(a) {
  const links = list(a.incidents);
  const byId = incidentsById();
  const linkTo = (ref) => {
    const id = str(ref.id);
    const when = formatDate(ref.date || byId.get(id)?.date);
    return byId.has(id) ? hashLink(id, `Incident of ${when}`) : el('span', { text: `Incident of ${when}` });
  };
  const detail = [figureText(a.toll), has(a.rule) ? label(RULES, a.rule) : ''].filter(Boolean).join(' \u00b7 ');
  return el('li', {}, article(a, [
    el('div', { class: 'why-line', text: plain(a.why) || 'No reason recorded.' }),
    el('div', { class: 'byline' }, detail,
      links.length ? [' \u00b7 ', links.flatMap((ref, k) => [k ? ', ' : '', linkTo(ref)])] : null),
  ]));
}

function articleGroups(articles, date) {
  const groups = new Map(OUTCOMES.map(([key, name, note]) => [key, { name, note, items: [] }]));
  for (const a of articles) {
    const here = list(a.incidents).some((ref) => ref.date === date);
    const key = a.outcome === 'counted' && !here ? 'elsewhere' : str(a.outcome);
    if (!groups.has(key)) groups.set(key, { name: label({}, key) || 'Other', note: '', items: [] });
    groups.get(key).items.push(a);
  }
  return [...groups.values()].filter((g) => g.items.length).map((g) => el('div', { class: 'outcome' },
    el('h4', {}, g.name, ' ', el('span', { class: 'n mono', text: fmt(g.items.length) })),
    g.note ? el('p', { class: 'muted small', text: g.note }) : null,
    firstFew(g.items.map(articleItem), `articles: ${g.name.toLowerCase()}`)));
}

function changeItem(c) {
  const id = str(c.incident_id);
  const known = incidentsById().get(id);
  return el('li', {},
    el('span', { class: 'kind', text: c.type === 'manual' ? 'Manual' : 'Revised' }),
    el('div', {}, el('div', {}, plain(c.text), issueLink(c)),
      el('div', { class: 'byline' }, c.at ? `${formatTime(c.at)} \u00b7 ` : '',
        known ? [`${place(known)}, ${formatDate(known.date)} \u00b7 `, hashLink(id, 'View incident', 'standalone')] : id)));
}

function discarded(date, items) {
  const since = str(state.data.discard_log_since);
  const note = !since ? 'Articles that were fetched and not stored are not logged yet.'
    : date < since ? `Articles that were fetched and not stored are logged only since ${formatDate(since)}, so this list cannot be complete for this day.`
      : 'Headlines that mention a death and a security force but did not meet the criteria.';
  return el('details', { class: 'disclose discarded' },
    el('summary', { text: items.length ? `Discarded articles (${fmt(items.length)})`
      : !since ? 'Discarded articles (not logged yet)' : date < since ? `Discarded articles (logged only since ${formatDate(since)})` : 'Discarded articles (none logged)' }),
    el('p', { class: 'muted small', text: note }),
    items.length ? firstFew(items.map((d) => el('li', {}, article(d, el('div', { class: 'why-line', text: plain(d.why) || 'No reason recorded.' })))), 'discarded articles') : null);
}

/* ---------- CSV ---------- */

// a leading =, +, -, @ or control character would make a spreadsheet run the cell as a formula
const cell = (value) => {
  let text = str(value);
  if (/^[\s]*[=+\-@\uff1d\uff0b\uff0d\uff20]|^[\t\r\n]/.test(text)) text = `'${text}`;
  return `"${text.replace(/"/g, '""')}"`;
};

export function dayCsv(day) {
  const rows = [['date', 'list', 'outcome', 'publisher', 'title', 'published', 'figure', 'why', 'rule', 'incident_ids', 'url', 'report_id']];
  for (const a of list(day.articles)) {
    rows.push([day.date, 'stored', a.outcome, a.publisher, a.title, a.published, a.toll, a.why, a.rule,
      list(a.incidents).map((i) => i.id).join(' '), a.url, a.id]);
  }
  for (const d of list(day.discarded)) rows.push([day.date, 'discarded', 'discarded', d.publisher, d.title, d.published, '', d.why, '', '', d.url, '']);
  return rows.map((r) => r.map(cell).join(',')).join('\r\n') + '\r\n';
}

function download(day) {
  const url = URL.createObjectURL(new Blob(['\ufeff', dayCsv(day)], { type: 'text/csv;charset=utf-8' }));
  const a = el('a', { href: url, download: `piss-day-${day.date}.csv` });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

/* ---------- view ---------- */

function stepper(date) {
  const { first, last } = dayRange();
  const step = (to, text, name) => (to >= first && to <= last
    ? el('a', { class: 'button', href: `#day-${to}`, text, 'aria-label': `${name} day, ${formatDate(to)}` })
    : el('span', { class: 'button disabled', 'aria-disabled': 'true', text }));
  return el('div', { class: 'stepper' }, step(shift(date, -1), '\u2190 Previous day', 'Previous'), step(shift(date, 1), 'Next day \u2192', 'Next'));
}

function body(date, result) {
  const day = result.day;
  const daily = list(state.data.daily).find((d) => d.date === date);
  const ids = new Set(list(day?.incident_ids));
  const incidents = list(state.data.incidents).filter((i) => i.date === date || ids.has(i.id));
  const counted = day && Number.isFinite(day.counted) ? day.counted : num(daily?.deaths);
  const articles = list(day?.articles);
  const sweptTo = pktDate(state.data.last_sweep_at);
  const out = [
    el('div', { class: 'day-figure' },
      el('p', { class: 'n mono', text: fmt(counted) }),
      el('p', { class: 'day-sentence' }, el('strong', { text: `${plural(counted, 'death')} counted. ` }), day ? sentence(date, articles) : '')),
    counted ? null : el('p', { class: 'why-zero', text: whyZero(incidents) }),
    el('p', { class: 'muted small', text: 'Incidents are dated by when they happened, articles by when they were published (Pakistan time), so an article from this day can belong to an earlier incident.' }),
    date < str(state.data.complete_from) ? el('p', { class: 'pending-box partial' }, el('strong', { text: 'Incomplete record. ' }),
      `News from before ${formatDate(state.data.complete_from)} was collected months later, when much of it could no longer be found. Treat the count as a minimum; the real number is probably much higher.`) : null,
    sweptTo && date >= sweptTo ? el('p', { class: 'muted small', text: 'This day may still be incomplete: the latest update ran during or before it.' }) : null,
  ];
  if (result.problem === 'missing') {
    out.push(el('p', { class: 'banner', text: 'The article list for this day is not available yet. Counts and incidents are shown below.' }));
  } else if (result.problem) {
    out.push(el('div', { class: 'banner error' },
      el('span', { text: 'The article list for this day could not be loaded. Check your connection and try again. ' }),
      el('button', { type: 'button', class: 'button', text: 'Try again', onclick: () => openDay(date) })));
  }
  out.push(
    el('div', { class: 'day-actions' },
      day ? el('button', { type: 'button', class: 'button day-csv', text: 'Download this day (CSV)', onclick: () => download(day) }) : null,
      incidents.length ? el('button', { type: 'button', class: 'button day-filter', text: 'Filter the incident list to this day', onclick: () => filterBy({ day: date }) }) : null,
      day ? el('a', { class: 'button permanent', href: `day/${date}/`, text: 'Permanent link' }) : null,
      copyButton(`day/${date}/`, 'day'),
      reportButton(date, `day/${date}/`)),
    reportNote(),
    el('h3', { text: 'Incidents dated this day' }),
    incidents.length ? firstFew(incidents.map((i) => incidentItem(i, day?.leads?.[i.id])), 'incidents', 'recent day-incidents')
      : el('p', { class: 'muted', text: `No incident is dated ${formatDate(date)}.` }));
  if (day) {
    const changes = list(day.changes);
    out.push(
      el('h3', { text: 'Articles published this day' }),
      articles.length ? articleGroups(articles, date) : el('p', { class: 'muted', text: 'No articles were published this day.' }),
      el('h3', { text: 'Changes and corrections' }),
      changes.length ? firstFew(changes.map(changeItem), 'changes', 'queue')
        : el('p', { class: 'muted', text: 'No figure was revised and no manual correction made for this day.' }),
      discarded(date, list(day.discarded)));
  }
  out.push(stepper(date));
  return out;
}

async function fetchDay(date, signal) {
  if (cache.has(date)) return { day: cache.get(date) };
  try {
    const response = await fetch(`days/${date}.json`, { cache: 'no-cache', signal });
    if (response.status === 404) return { problem: 'missing' };
    if (!response.ok) return { problem: `the server answered HTTP ${response.status}` };
    const day = await response.json();
    if (!day || day.date !== date || !Array.isArray(day.articles)) return { problem: 'the file is not in the expected format' };
    addIcons(day.publishers);
    cache.set(date, day);
    return { day };
  } catch (error) {
    return { problem: error instanceof SyntaxError ? 'the file is not in the expected format' : 'network error; check your connection' };
  }
}

function show(title) {
  const section = $('#day');
  section.hidden = false;
  $('#h-day').textContent = title;
  section.scrollIntoView();
  $('#h-day').focus({ preventScroll: true });
}

export function closeDay() {
  ticket += 1;
  unavailable = false;
  pending?.abort();
  $('#day').hidden = true;
  $('#day-body').replaceChildren();
}

export const closeUnavailableDay = () => { if (unavailable) closeDay(); };

/** Open the record for a date taken from the address bar, so nothing about it is trusted. */
export async function openDay(date) {
  const mine = ++ticket;
  pending?.abort();
  pending = new AbortController();
  const box = $('#day-body');
  const said = $('#day-status');
  const { first, last } = dayRange();
  const problem = !validDate(date) ? 'This link does not contain a valid date. A day link looks like #day-2026-12-09.'
    : date < first || date > last ? `${formatDate(date)} is outside the period on record, ${formatDate(first)} to ${formatDate(last)}.` : '';
  if (problem) {
    box.replaceChildren(el('p', { class: 'banner', text: problem }),
      validDate(first) && validDate(last) ? el('p', {}, dayLink(first, `First day on record, ${formatDate(first)}`, 'standalone'), ' \u00b7 ', dayLink(last, `Latest day, ${formatDate(last)}`, 'standalone')) : null);
    said.textContent = problem;
    unavailable = true;
    show('Day record not available');
    return;
  }
  unavailable = false;
  $('#day-date').value = date;
  box.setAttribute('aria-busy', 'true');
  box.replaceChildren(el('p', { class: 'muted loading', text: 'Loading the day record\u2026' }), stepper(date));
  said.textContent = 'Loading the day record.';
  show(formatDate(date));
  const result = await fetchDay(date, pending.signal);
  if (mine !== ticket) return; // another day was chosen while this one was loading
  box.replaceChildren(...body(date, result).flat(Infinity).filter(Boolean));
  box.removeAttribute('aria-busy');
  said.textContent = result.day ? `Day record for ${formatDate(date)} loaded.` : `Article list for ${formatDate(date)} is not available.`;
}

export function setupDayPicker() {
  const input = $('#day-date');
  const { first, last } = dayRange();
  input.min = first;
  input.max = last;
  input.value = last;
  const go = () => {
    if (!validDate(input.value)) { input.focus(); return; }
    const hash = `#day-${input.value}`;
    if (location.hash === hash) openDay(input.value);
    else location.hash = hash;
  };
  $('#day-open').addEventListener('click', go);
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter') { e.preventDefault(); go(); } });
  $('#day-close').addEventListener('click', () => {
    closeDay();
    history.pushState(null, '', '#timeline');
    $('#timeline').scrollIntoView();
    $('#day-date').focus({ preventScroll: true });
  });
}
