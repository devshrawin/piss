import {
  $, el, state, list, str, num, has, fmt, words, label, plural, plain, place, formatDate, formatTime,
  extLink, issueUrl, hashLink, BRANCHES, STATUSES, FLAGS,
} from './util.js';

export const PAGE = 50;
const FIRST_GROUPS = 5;
const FILTERS = ['#f-q', '#f-province', '#f-branch', '#f-status'];
const KINDS = { incident: 'incident report', rollup: 'combined total', claim: 'claim', recap: 'recap', opinion: 'opinion', ambiguous: 'unclear' };
const RULES = {
  seed: 'First report; it started this incident',
  district: 'Same district and a nearby date',
  province: 'Same province and a nearby date',
  figure_only: 'Matched on figure and date; no location to narrow it',
  combined_total: 'A combined total that includes this incident',
  late_match: 'Held at first, matched once more was known',
  manual: 'Attached by a manual correction',
};
const rows = new Map(); // id -> <li>, so that open records survive filtering

function sortedIncidents() {
  return [...list(state.data.incidents)].sort((a, b) => str(b.date).localeCompare(str(a.date)) || str(b.id).localeCompare(str(a.id)));
}

// newest report that states this incident's own figure; combined totals and follow-ups only as a fallback
export function headlineOf(i) {
  const reports = list(i.reports);
  return str((reports.find((r) => r.kind === 'incident' && r.toll === i.toll) || reports[0])?.title);
}

export const statusTag = (status) => el('span', {
  class: `status ${Object.hasOwn(STATUSES, status) ? status : ''}`, text: label(STATUSES, status) });

function matching() {
  const q = $('#f-q').value.trim().toLowerCase();
  const province = $('#f-province').value;
  const branch = $('#f-branch').value;
  const status = $('#f-status').value;
  return sortedIncidents().filter((i) => {
    if (state.day && i.date !== state.day) return false;
    if (province && (i.province || 'Unknown') !== province) return false;
    if (branch && i.branch !== branch) return false;
    if (status && i.status !== status) return false;
    if (!q) return true;
    return [i.id, i.date, formatDate(i.date), place(i), i.basis, ...list(i.reports).flatMap((r) => [r.title, r.publisher, r.id])]
      .join('\n').toLowerCase().includes(q);
  });
}

function resetFilters() {
  for (const id of FILTERS) $(id).value = '';
  state.day = '';
  state.limit = PAGE;
}

/** Show the log with only one filter applied: {day}, {province} or {status}. */
export function filterBy({ day = '', province = '', status = '' }) {
  resetFilters();
  state.day = str(day);
  $('#f-province').value = province;
  $('#f-status').value = status;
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
      ['Reports collected', fmt(reports.length)],
      ['Separately worded reports', fmt(i.independent_sources)],
      ['Distinct publishers', fmt(publishers.size)],
      ['Published range', num(i.low) === num(i.high) ? fmt(i.low) : `${fmt(i.low)} to ${fmt(i.high)}`],
      ['Incident date', [formatDate(i.date), el('small', { text: basis })]],
      ['First report published', times.length ? formatTime(times[0]) : 'unknown'],
      ['Latest report published', times.length ? formatTime(times.at(-1)) : 'unknown'],
    ]),
    list(i.figures).length ? [el('h4', { text: 'Figures published' }), el('ul', { class: 'figures' }, list(i.figures).map((f) => {
      const names = list(f.publishers);
      const text = `${plural(f.sources, 'separately worded report')}: ${names.slice(0, 6).join(', ')}`;
      return el('li', {}, el('b', { class: 'mono', text: fmt(f.toll) }), el('div', {}, text,
        names.length > 6 ? el('details', {}, el('summary', { text: `and ${plural(names.length - 6, 'more publisher')}` }), el('p', { text: names.slice(6).join(', ') })) : null));
    }))] : null,
  ];
}

function sourceLine(r) {
  return [
    extLink(r.url, str(r.title) || 'Untitled report'),
    el('div', { class: 'byline' }, [
      str(r.publisher), `Published ${formatTime(r.published)}`,
      has(r.toll) ? `figure: ${fmt(r.toll)}` : 'no figure',
      label(KINDS, r.kind), r.syndicated ? 'syndicated copy' : '',
    ].filter(Boolean).join(' \u00b7 ')),
  ];
}

function firstFew(items, what) {
  const ul = el('ul', { class: 'sources' }, items.slice(0, FIRST_GROUPS));
  if (items.length <= FIRST_GROUPS) return ul;
  const more = el('button', { type: 'button', class: 'button show-all', text: `Show all ${fmt(items.length)} ${what}`, onclick: () => {
    const next = items[FIRST_GROUPS];
    ul.append(...items.slice(FIRST_GROUPS));
    more.remove();
    next.querySelector('a')?.focus();
  } });
  return [ul, more];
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
    return el('li', {}, sourceLine(lead), copies.length
      ? el('details', { class: 'copies' }, el('summary', { text: plural(copies.length, 'near-identical copy', 'near-identical copies') }),
        el('ul', {}, copies.map((r) => el('li', {}, sourceLine(r))))) : null);
  });
  return [
    groups.length ? firstFew(groups, 'report groups') : el('p', { class: 'muted', text: 'No source reports of its own.' }),
    loose.length ? [el('h4', { text: 'Reports without a figure of their own' }), el('ul', { class: 'sources' }, loose.map((r) => el('li', {}, sourceLine(r))))] : null,
    totals.length ? [el('h4', { text: 'Combined totals that include this incident' }),
      el('p', { class: 'muted small', text: 'These add up several events. They support the incident but never add deaths to it.' }),
      firstFew(totals.map((r) => el('li', {}, sourceLine(r))), 'combined totals')] : null,
  ];
}

function historyPanel(i) {
  const byId = new Map(list(i.reports).map((r) => [r.id, r]));
  const history = list(i.history);
  if (!history.length) return el('p', { class: 'muted', text: 'No toll history recorded.' });
  return el('ol', { class: 'history' }, history.map((h) => el('li', {},
    el('time', { class: 'mono', text: formatTime(h.at) }),
    el('div', {}, has(h.from) ? `Changed from ${fmt(h.from)} to ${fmt(h.to)}. ` : `First recorded as ${fmt(h.to)}. `, plain(h.why),
      byId.has(h.report_id) ? [' ', extLink(byId.get(h.report_id).url, `Report from ${str(byId.get(h.report_id).publisher)}`)] : null))));
}

export const overrideText = (o) => `${words(o.action)}${has(o.value) ? ` = ${o.value}` : ''}: ${str(o.reason)}`;

function auditPanel(i) {
  const overrides = list(i.overrides);
  return [
    el('h4', { text: 'Manual corrections' }),
    overrides.length
      ? el('ul', { class: 'corrections' }, overrides.map((o) => el('li', { text: `${overrideText(o)}${o.at ? ` (${formatTime(o.at)})` : ''}` })))
      : el('p', { class: 'muted small', text: 'None. This record was assembled automatically.' }),
    el('h4', { text: `Why each report is attached (${list(i.reports).length}; scroll to see all)` }),
    el('div', { class: 'scroll', tabindex: '0', role: 'region', 'aria-label': 'Report audit' }, el('ul', { class: 'audit' }, list(i.reports).map((r) => el('li', {},
      el('code', { text: str(r.id) }),
      el('span', {}, has(r.rule) ? label(RULES, r.rule) : 'Attachment rule not recorded', el('small', { text: ` \u00b7 ${str(r.publisher)}` })))))),
    el('p', { class: 'small' }, el('a', { href: '#methodology', text: 'How reports are matched (methodology)' })),
  ];
}

function copyButton(id) {
  const url = `${location.href.split('#')[0]}#${encodeURIComponent(id)}`;
  const said = el('span', { class: 'copied small', role: 'status' });
  const field = el('input', { class: 'permalink mono', readonly: true, value: url, 'aria-label': 'Permanent link to this incident', hidden: true });
  const button = el('button', { type: 'button', class: 'button copy', text: 'Copy link', onclick: async () => {
    try {
      await navigator.clipboard.writeText(url);
      said.textContent = 'Link copied.';
    } catch {
      field.hidden = false;
      field.select();
      said.textContent = 'Copy the selected link.';
    }
  } });
  return [button, said, field];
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
  return el('div', { class: 'record' },
    tabs(id, [['Summary', summaryPanel(i)], ['Sources', sourcesPanel(i)], ['History', historyPanel(i)], ['Audit', auditPanel(i)]]),
    el('div', { class: 'record-foot' },
      copyButton(id),
      hashLink(id, 'Permanent link'),
      el('a', { href: issueUrl(i), rel: 'noopener noreferrer', text: 'Flag an error' }),
      el('code', { text: id })));
}

/* ---------- list ---------- */

function row(i) {
  const id = str(i.id);
  if (rows.has(id)) return rows.get(id);
  const details = el('details', {},
    el('summary', {},
      el('span', { class: 'c-status' }, statusTag(i.status), list(i.flags).map((f) => el('span', { class: 'flag', text: label(FLAGS, f) }))),
      el('span', { class: 'c-id mono', text: id }),
      el('span', { class: 'c-place', text: place(i) }),
      el('span', { class: 'c-when' },
        el('span', { class: 'c-date', text: formatDate(i.date) }),
        el('span', { class: 'c-branch', text: label(BRANCHES, i.branch) })),
      el('span', { class: 'c-toll mono' }, fmt(i.toll), el('small', { text: i.status === 'confirmed' ? 'killed' : 'not counted' })),
      el('span', { class: 'c-head', text: headlineOf(i) })));
  const build = () => { if (!details.querySelector('.record')) details.append(record(i)); };
  details.addEventListener('toggle', () => { if (details.open) build(); });
  const li = el('li', { id }, details);
  li.build = () => { build(); details.open = true; };
  rows.set(id, li);
  return li;
}

export function renderLog() {
  const found = matching();
  const total = list(state.data.incidents).length;
  $('#incident-list').replaceChildren(...found.slice(0, state.limit).map(row));
  $('#count').textContent = !total ? 'No incidents have been recorded yet.'
    : !found.length ? 'No incidents match these filters.'
      : `Showing ${fmt(Math.min(found.length, state.limit))} of ${plural(found.length, 'incident')}.`;
  $('#more').hidden = found.length <= state.limit;
  $('#columns').hidden = !found.length;
  $('#day-chip').hidden = !state.day;
  $('#day-chip span').textContent = state.day ? `Incidents on ${formatDate(state.day)} only.` : '';
  const province = $('#f-province').value;
  for (const node of document.querySelectorAll('[data-region]')) {
    node.classList.toggle('selected', node.dataset.region === province);
    node.setAttribute('aria-pressed', String(node.dataset.region === province));
  }
}

export function openIncident(id) {
  let li = document.getElementById(id);
  if (!li) {
    const index = sortedIncidents().findIndex((i) => i.id === id);
    if (index < 0) { $('#count').textContent = `Incident ${id} was not found. It may have been merged or removed.`; $('#incidents').scrollIntoView(); return; }
    resetFilters();
    state.limit = Math.ceil((index + 1) / PAGE) * PAGE;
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
  fill('#f-province', provinces, { Unknown: 'No province stated' });
  fill('#f-branch', unique(incidents.map((i) => i.branch)), BRANCHES);
  fill('#f-status', unique([...incidents.map((i) => i.status), 'pending']), STATUSES);
  for (const id of FILTERS) $(id).addEventListener('input', () => { state.limit = PAGE; renderLog(); });
  $('#day-chip button').addEventListener('click', () => { state.day = ''; renderLog(); });
  $('#more').addEventListener('click', () => { state.limit += PAGE; renderLog(); });
}
