import {
  $, el, state, list, str, num, has, fmt, words, label, plural, plain, place, formatDate, formatTime,
  hashLink, dayLink, addIcons, fetchJson, reportButton, reportNote, issueLink, BRANCHES, STATUSES, FLAGS, REGION_NAMES,
} from './util.js?v=85d311e7';
import { article, names, firstFew, copyButton, RULES } from './article.js?v=85d311e7';

export const PAGE = 10;
const STEP = 20;
const FILTERS = ['#f-q', '#f-province', '#f-branch', '#f-status', '#f-period'];
const KINDS = { incident: 'incident article', rollup: 'combined total', claim: 'attributed claim', recap: 'recap', opinion: 'opinion', ambiguous: 'unclear' };
const rows = new Map(); // id -> <li>, so that open records survive filtering
const records = new Map(); // id -> promise of records/<id>.json
let searchText = null; // id -> headlines, outlets and article ids; loaded when somebody searches
let searchState = '';

function sortedIncidents() {
  return [...list(state.data.incidents)].sort((a, b) => str(b.date).localeCompare(str(a.date)) || str(b.id).localeCompare(str(a.id)));
}

export const statusTag = (status) => el('span', {
  class: `status ${Object.hasOwn(STATUSES, status) ? status : ''}`, text: label(STATUSES, status) });

function matching() {
  const q = $('#f-q').value.trim().toLowerCase();
  const province = $('#f-province').value;
  const branch = $('#f-branch').value;
  const status = $('#f-status').value;
  const period = $('#f-period').value;
  return sortedIncidents().filter((i) => {
    if (state.day && i.date !== state.day) return false;
    if (province && (i.province || 'Unknown') !== province) return false;
    if (branch && i.branch !== branch) return false;
    if (status && i.status !== status) return false;
    if (period && (i.date >= state.data.complete_from) !== (period === 'complete')) return false;
    if (!q) return true;
    return [i.id, i.date, formatDate(i.date), place(i), i.headline, searchText?.[i.id]]
      .join('\n').toLowerCase().includes(q);
  });
}

async function loadSearch() {
  if (searchText || searchState === 'loading') return;
  searchState = 'loading';
  try {
    searchText = await fetchJson('search.json');
    searchState = '';
  } catch (error) {
    console.warn('The search index could not be loaded:', error);
    searchState = 'failed';
  }
  renderLog();
}

function resetFilters() {
  for (const id of FILTERS) $(id).value = '';
  state.day = '';
  state.limit = PAGE;
}

/** Show the log with only one filter applied: {day}, {province} or {status}; a province can come with a {period}. */
export function filterBy({ day = '', province = '', status = '', period = '' }) {
  resetFilters();
  state.day = str(day);
  $('#f-province').value = province;
  $('#f-status').value = status;
  $('#f-period').value = period;
  renderLog();
  $('#incidents').scrollIntoView();
  $('#incidents').focus({ preventScroll: true });
}

/* ---------- evidence record ---------- */

const facts = (pairs) => el('dl', { class: 'facts' }, pairs.map(([k, v]) => el('div', {}, el('dt', { text: k }), el('dd', {}, v))));

function summaryPanel(i) {
  const reports = list(i.reports);
  const times = reports.map((r) => str(r.published)).filter((t) => !Number.isNaN(Date.parse(t))).sort();
  const publishers = new Set(reports.map((r) => r.publisher).filter(Boolean));
  const basis = { stated: 'stated in reporting', published: 'inferred from publication date' }[i.date_basis] || 'basis not recorded';
  return [
    el('p', { class: 'why' }, el('strong', { text: 'Why this figure. ' }), plain(i.basis) || 'No explanation recorded.'),
    facts([
      ['Articles', fmt(reports.length)],
      ['Separately worded articles', fmt(i.independent_sources)],
      ['Outlets', fmt(publishers.size)],
      ['Range reported', num(i.low) === num(i.high) ? fmt(i.low) : `${fmt(i.low)} to ${fmt(i.high)}`],
      ['Incident date', [dayLink(i.date, formatDate(i.date)), el('small', { text: basis })]],
      ['First article published', times.length ? formatTime(times[0]) : 'unknown'],
      ['Latest article published', times.length ? formatTime(times.at(-1)) : 'unknown'],
    ]),
    list(i.figures).length ? [el('h4', { text: 'Figures published' }), el('ul', { class: 'figures' }, list(i.figures).map((f) => {
      const outlets = list(f.publishers);
      const text = [`${plural(f.sources, 'separately worded article')}: `, names(outlets.slice(0, 6))];
      return el('li', {}, el('b', { class: 'mono', text: fmt(f.toll) }), el('div', {}, text,
        outlets.length > 6 ? el('details', {}, el('summary', { text: `and ${plural(outlets.length - 6, 'more outlet')}` }), el('p', {}, names(outlets.slice(6)))) : null));
    }))] : null,
  ];
}

function verdict(i, r) {
  if (r.kind === 'rollup') return 'Combined total: not added to the count';
  const figure = has(r.toll) ? `reports ${fmt(r.toll)}` : 'no figure given';
  if (i.status === 'pending') return `Pending, not counted: ${figure}`;
  if (i.status === 'excluded') return `Excluded from the count: ${figure}`;
  return r.toll === i.toll ? `${figure[0].toUpperCase()}${figure.slice(1)} (figure used)` : `Supports: ${figure}; the figure used is ${fmt(i.toll)}`;
}

function sourceLine(i, r) {
  return article(r, [verdict(i, r), r.syndicated ? ' \u00b7 syndicated copy' : '',
    r.kind && r.kind !== 'incident' && r.kind !== 'rollup' ? ` \u00b7 ${label(KINDS, r.kind)}` : '']);
}

function sourcesPanel(i) {
  const reports = list(i.reports);
  const totals = reports.filter((r) => r.kind === 'rollup');
  const clusters = new Map();
  const loose = [];
  reports.forEach((r, n) => {
    if (r.kind === 'rollup') return;
    if (Number.isInteger(r.group)) clusters.set(r.group, [...(clusters.get(r.group) || []), r]);
    else if (r.group === undefined) clusters.set(n, [r]); // data without grouping: every report on its own
    else loose.push(r);
  });
  const groups = [...clusters].sort((a, b) => a[0] - b[0]).map(([, members]) => {
    const [lead, ...copies] = members;
    return el('li', {}, sourceLine(i, lead), copies.length
      ? el('details', { class: 'copies' }, el('summary', { text: plural(copies.length, 'near-identical copy', 'near-identical copies') }),
        firstFew(copies.map((r) => el('li', {}, sourceLine(i, r))), 'copies')) : null);
  });
  return [
    groups.length ? firstFew(groups, 'article groups') : el('p', { class: 'muted', text: 'No articles cover this incident alone.' }),
    loose.length ? [el('h4', { text: 'Articles without a figure of their own' }), firstFew(loose.map((r) => el('li', {}, sourceLine(i, r))), 'articles without a figure')] : null,
    totals.length ? [el('h4', { text: 'Combined totals that include this incident' }),
      el('p', { class: 'muted small', text: 'These add up several events. They support the incident but never add deaths to it.' }),
      firstFew(totals.map((r) => el('li', {}, sourceLine(i, r))), 'combined totals')] : null,
  ];
}

function historyPanel(i) {
  const byId = new Map(list(i.reports).map((r) => [r.id, r]));
  const history = list(i.history);
  if (!history.length) return el('p', { class: 'muted', text: 'No figure history recorded.' });
  return firstFew(history.map((h) => el('li', {},
    el('time', { class: 'mono', text: formatTime(h.at) }),
    el('div', {}, has(h.from) ? `Changed from ${fmt(h.from)} to ${fmt(h.to)}. ` : `First recorded as ${fmt(h.to)}. `, plain(h.why),
      byId.has(h.report_id) ? article(byId.get(h.report_id)) : null))), 'changes', 'history', 'ol');
}

const ACTION_NAMES = {
  set_toll: 'Count set', exclude: 'Excluded from the count', include: 'Included in the count', merge: 'Merged',
  set_date: 'Date set', set_location: 'Location set', reject_report: 'Article rejected', assign_report: 'Article reassigned', note: 'Note', set_report: 'Article figure set', create: 'Incident added',
};
export const overrideText = (o) => `${label(ACTION_NAMES, o.action)}${has(o.value) ? ` (${o.value})` : ''}: ${str(o.reason)}`;

function auditPanel(i) {
  const overrides = list(i.overrides);
  return [
    el('h4', { text: 'Manual corrections' }),
    overrides.length
      ? el('ul', { class: 'corrections' }, overrides.map((o) => el('li', {}, `${overrideText(o)}${o.at ? ` (${formatTime(o.at)})` : ''}`, issueLink(o))))
      : el('p', { class: 'muted small', text: 'None. This record was assembled automatically.' }),
    el('h4', { text: `Why each article is attached (${fmt(list(i.reports).length)})` }),
    firstFew(list(i.reports).map((r) => el('li', {}, article(r, [
      el('div', { text: has(r.rule) ? label(RULES, r.rule) : 'Attachment rule not recorded' }),
      el('code', { text: str(r.id) }),
    ]))), 'articles'),
    el('p', { class: 'small' }, el('a', { class: 'standalone', href: '#methodology', text: 'How articles are matched (methodology)' })),
  ];
}

function tabs(id, panels) {
  const buttons = [];
  const bodies = [];
  const select = (n, focus) => {
    buttons.forEach((b, k) => { b.setAttribute('aria-selected', String(k === n)); b.tabIndex = k === n ? 0 : -1; bodies[k].hidden = k !== n; });
    if (focus) buttons[n].focus();
  };
  panels.forEach(([name, content], n) => {
    const key = `${id}-${name.toLowerCase()}`;
    buttons.push(el('button', { type: 'button', role: 'tab', id: `tab-${key}`, 'aria-controls': `panel-${key}`, text: name, onclick: () => select(n),
      onkeydown: (e) => {
        const moves = { ArrowLeft: n - 1, ArrowRight: n + 1, Home: 0, End: panels.length - 1 };
        if (!Object.hasOwn(moves, e.key)) return;
        e.preventDefault();
        select((moves[e.key] + panels.length) % panels.length, true);
      } }));
    bodies.push(el('div', { role: 'tabpanel', id: `panel-${key}`, 'aria-labelledby': `tab-${key}`, tabindex: '0' }, content));
  });
  select(0);
  return [el('div', { class: 'tabs', role: 'tablist', 'aria-label': 'Evidence' }, buttons), bodies];
}

function record(i) {
  const id = str(i.id);
  return [
    tabs(id, [['Summary', summaryPanel(i)], ['Sources', sourcesPanel(i)], ['History', historyPanel(i)], ['Audit', auditPanel(i)]]),
    el('div', { class: 'record-foot' },
      el('a', { class: 'button permanent', href: `incident/${encodeURIComponent(id)}/`, text: 'Permanent link' }),
      copyButton(`incident/${encodeURIComponent(id)}/`, 'incident'),
      reportButton(id, `incident/${encodeURIComponent(id)}/`),
      el('code', { text: id })),
    reportNote(),
  ].flat(Infinity);
}

function loadRecord(id) {
  if (!records.has(id)) {
    records.set(id, fetchJson(`records/${encodeURIComponent(id)}.json`).then((full) => {
      if (!full || full.id !== id || !Array.isArray(full.reports)) throw new Error('unexpected format');
      addIcons(full.publishers);
      return full;
    }).catch((error) => { records.delete(id); throw error; }));
  }
  return records.get(id);
}

async function fillRecord(box, id) {
  box.setAttribute('aria-busy', 'true');
  box.replaceChildren(el('p', { class: 'muted record-wait', role: 'status', text: 'Loading the evidence record\u2026' }));
  try {
    box.replaceChildren(...record(await loadRecord(id)));
  } catch (error) {
    console.warn('The evidence record could not be loaded:', error);
    box.replaceChildren(el('div', { class: 'banner error' },
      el('span', { text: 'The evidence record could not be loaded. Check your connection and try again. ' }),
      el('button', { type: 'button', class: 'button', text: 'Try again', onclick: () => fillRecord(box, id) }),
      ' ', el('a', { href: `incident/${encodeURIComponent(id)}/`, text: 'Open the permanent page' })));
  }
  box.removeAttribute('aria-busy');
}

/* ---------- list ---------- */

function row(i) {
  const id = str(i.id);
  if (rows.has(id)) return rows.get(id);
  const details = el('details', {},
    el('summary', {},
      el('span', { class: 'c-status' }, statusTag(i.status), list(i.flags).map((f) => el('span', { class: 'flag', text: f === 'single_source' && i.status === 'confirmed' ? 'One major outlet' : label(FLAGS, f) }))),
      el('span', { class: 'c-place', text: place(i) }),
      el('span', { class: 'c-branch', text: label(BRANCHES, i.branch) }),
      el('span', { class: 'c-toll mono' }, fmt(i.toll), el('small', { text: i.status === 'confirmed' ? 'killed' : 'not counted' })),
      el('span', { class: 'c-head', text: str(i.headline) }),
      el('span', { class: 'c-cue' }, el('span', { class: 'closed', text: 'View evidence' }), el('span', { class: 'opened', text: 'Hide evidence' }))));
  const build = () => {
    if (details.querySelector('.record')) return;
    const box = el('div', { class: 'record' });
    details.append(box);
    fillRecord(box, id);
  };
  details.addEventListener('toggle', () => { if (details.open) build(); });
  const li = el('li', { id }, details);
  li.build = () => { build(); details.open = true; };
  rows.set(id, li);
  return li;
}

export function renderLog() {
  const found = matching();
  const total = list(state.data.incidents).length;
  const searching = Boolean($('#f-q').value.trim());
  if (searching && !searchText && !searchState) loadSearch();
  // rows are grouped under their date, which links to the day record
  const items = [];
  let date;
  for (const i of found.slice(0, state.limit)) {
    if (i.date !== date) {
      date = i.date;
      items.push(el('li', { class: 'date-head' }, el('h3', {}, dayLink(date, formatDate(date))), el('span', { text: 'day record', 'aria-hidden': 'true' })));
    }
    items.push(row(i));
  }
  $('#incident-list').replaceChildren(...items);
  $('#count').textContent = !total ? 'No incidents have been recorded yet.'
    : !found.length ? 'No incidents match these filters.'
      : `Showing ${fmt(Math.min(found.length, state.limit))} of ${plural(found.length, 'incident')}.`;
  if (searching && searchState) {
    $('#count').textContent += searchState === 'loading' ? ' Searching headlines and outlets\u2026'
      : ' Headlines and outlets could not be searched; only place, date and ID were.';
  }
  $('#more').hidden = found.length <= state.limit;
  $('#clear').hidden = Boolean(found.length) || !total;
  $('#columns').hidden = !found.length;
  $('#day-chip').hidden = !state.day;
  $('#day-chip span').textContent = state.day ? `Incidents on ${formatDate(state.day)} only.` : '';
  const province = $('#f-province').value;
  for (const node of document.querySelectorAll('[data-region], [data-ring]')) {
    const on = (node.dataset.region || node.dataset.ring) === province;
    node.classList.toggle('selected', on);
    if (node.tagName === 'BUTTON') node.setAttribute('aria-pressed', String(on));
  }
}

export function openIncident(id) {
  let li = document.getElementById(id);
  if (!li) {
    const index = sortedIncidents().findIndex((i) => i.id === id);
    if (index < 0) { $('#count').textContent = `Incident ${id} was not found. It may have been merged or removed.`; $('#incidents').scrollIntoView(); return; }
    resetFilters();
    state.limit = Math.max(PAGE, PAGE + Math.ceil((index + 1 - PAGE) / STEP) * STEP);
    renderLog();
    li = document.getElementById(id);
  }
  li.build();
  for (const other of document.querySelectorAll('.incidents > .target')) other.classList.remove('target');
  li.classList.add('target');
  li.scrollIntoView();
  li.querySelector('summary').focus({ preventScroll: true });
}

export function setupFilters(regions) {
  const incidents = list(state.data.incidents);
  const unique = (values) => [...new Set(values.filter(Boolean))].sort();
  const fill = (sel, values, names) => $(sel).append(...values.map((v) => el('option', { value: v, text: names ? label(names, v) : str(v) })));
  const provinces = unique([...regions, ...incidents.map((i) => i.province)]);
  if (incidents.some((i) => !i.province)) provinces.push('Unknown');
  fill('#f-province', provinces, { ...REGION_NAMES, Unknown: 'No province stated' });
  fill('#f-branch', unique(incidents.map((i) => i.branch)), BRANCHES);
  fill('#f-status', unique([...incidents.map((i) => i.status), 'pending']), STATUSES);
  $('#period-label').hidden = !state.data.earlier;
  if (state.data.earlier) {
    const from = formatDate(state.data.complete_from);
    fill('#f-period', ['complete', 'earlier'], { complete: `Since ${from}`, earlier: `Before ${from} (incomplete)` });
  }
  for (const id of FILTERS) $(id).addEventListener('input', () => { state.limit = PAGE; renderLog(); });
  $('#day-chip button').addEventListener('click', () => { state.day = ''; renderLog(); });
  $('#more').addEventListener('click', () => { state.limit += STEP; renderLog(); });
  $('#clear').addEventListener('click', () => { resetFilters(); renderLog(); $('#f-q').focus(); });
}
