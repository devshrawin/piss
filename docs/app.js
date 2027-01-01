import { $, el, state, list, str, num, has, fmt, label, plural, place, ago, formatDate, formatTime, hashLink, dayLink, hideTip, STALE_HOURS, BRANCHES } from './util.js';
import { renderCharts, renderDailyTable } from './charts.js';
import { renderBreakdown } from './map.js';
import { REGIONS } from './map-data.js';
import { renderLog, openIncident, setupFilters, filterBy, headlineReport, statusTag } from './incidents.js';
import { renderDesk } from './desk.js';
import { article } from './article.js';
import { openDay, closeDay, setupDayPicker } from './day.js';

const selectDay = (day) => {
  if (location.hash === `#day-${day}`) openDay(day);
  else location.hash = `day-${day}`;
};
const selectProvince = (province) => filterBy({ province });

const newestRun = (runs) => [...list(runs)].sort((a, b) => str(b.at).localeCompare(str(a.at)))[0];

function setHealth(kind, text) {
  const node = $('#health');
  node.className = `health ${kind}`;
  node.textContent = text;
}

function renderStatus(data) {
  const lastOk = newestRun(list(data.runs).filter((r) => r.ok))?.at;
  const sweep = [data.last_sweep_at, lastOk].filter((t) => !Number.isNaN(Date.parse(t))).sort((a, b) => Date.parse(b) - Date.parse(a))[0];
  const latest = newestRun(data.runs);
  const overdue = !sweep || (Date.now() - Date.parse(sweep)) / 3600000 > STALE_HOURS;
  if (latest && !latest.ok) setHealth('failed', 'Last sweep failed');
  else if (overdue) setHealth('overdue', 'Sweep overdue');
  else setHealth('ok', 'Sweeps on schedule');
  $('#updated').textContent = sweep ? `Last updated ${formatTime(sweep)} (${ago(sweep)})` : 'No news sweep has completed yet.';
  $('#sweep-time').textContent = sweep ? formatTime(sweep) : 'none recorded';
  $('#generated-time').textContent = formatTime(data.generated_at);
  const banner = $('#stale');
  banner.hidden = !overdue;
  banner.textContent = !overdue ? ''
    : sweep ? `Warning: this data is out of date. The last successful news sweep was ${ago(sweep)}. Recent incidents are missing.`
      : 'Warning: no completed news sweep is recorded. The figures may be empty or out of date.';
}

function renderOverview(data) {
  const t = data.totals || {};
  $('#since').textContent = formatDate(data.tracking_start);
  $('#total').textContent = fmt(t.confirmed);
  $('#incident-total').textContent = fmt(t.incidents);
  $('#low').textContent = fmt(t.low);
  $('#high').textContent = fmt(t.high);
  $('#total-note').textContent = num(t.incidents) ? '' : 'No confirmed incidents are recorded yet.';
  $('#periods').replaceChildren(...[['Today', t.today], ['Last 7 days', t.last_7d], ['Last 30 days', t.last_30d]]
    .map(([name, value]) => el('div', {}, el('dt', { text: name }), el('dd', { text: fmt(value) }))));
  $('#pending').textContent = num(t.pending_incidents)
    ? `Pending, NOT included above: ${plural(t.pending_deaths, 'reported death')} in ${plural(t.pending_incidents, 'incident')} awaiting corroboration.`
    : 'No reported deaths are pending corroboration.';

  const recent = list(data.incidents).filter((i) => i.status !== 'excluded')
    .sort((a, b) => str(b.date).localeCompare(str(a.date)) || str(b.id).localeCompare(str(a.id))).slice(0, 5);
  $('#recent').replaceChildren(...(recent.length ? recent.map((i) => el('li', {},
    el('span', { class: 'toll mono' }, has(i.toll) ? fmt(i.toll) : '\u2013'),
    el('div', {},
      el('div', { class: 'where' }, place(i), ' ', statusTag(i.status)),
      el('div', { class: 'byline' }, dayLink(i.date, formatDate(i.date)), ` \u00b7 ${label(BRANCHES, i.branch)}`),
      headlineReport(i) ? article(headlineReport(i)) : null,
      hashLink(i.id, 'View evidence', 'evidence'))))
    : [el('li', { class: 'muted', text: 'No incidents recorded yet.' })]));
}

function setRepoLinks() {
  for (const a of document.querySelectorAll('[data-repo-link]')) {
    a.href = `https://github.com/${state.repo}${a.dataset.repoLink ? `/${a.dataset.repoLink}` : ''}`;
    a.rel = 'noopener noreferrer';
  }
}

/* ---------- sticky navigation ---------- */

const bar = $('#bar');
const links = [...document.querySelectorAll('#bar a[href^="#"]')];
let spyQueued = false;

function spy() {
  spyQueued = false;
  const shown = links.map((a) => [a, document.getElementById(a.hash.slice(1))]).filter(([, s]) => s && s.offsetParent !== null);
  if (!shown.length) return;
  const line = bar.getBoundingClientRect().bottom + 90;
  let current = shown[0][0];
  for (const [a, section] of shown) if (section.getBoundingClientRect().top <= line) current = a;
  if (window.innerHeight + window.scrollY >= document.documentElement.scrollHeight - 2) current = shown.at(-1)[0];
  for (const a of links) {
    if (a === current) {
      if (a.getAttribute('aria-current')) continue;
      a.setAttribute('aria-current', 'location');
      const scroller = a.closest('ul');
      scroller.scrollLeft = a.offsetLeft - (scroller.clientWidth - a.offsetWidth) / 2;
    } else a.removeAttribute('aria-current');
  }
}
const queueSpy = () => { if (!spyQueued) { spyQueued = true; requestAnimationFrame(spy); } };
const measureBar = () => document.documentElement.style.setProperty('--bar-h', `${Math.ceil(bar.getBoundingClientRect().height)}px`);

/* ---------- start ---------- */

function openFromHash() {
  let id;
  try { id = decodeURIComponent(location.hash.slice(1)); } catch { return; }
  if (!id) { if (state.data) closeDay(); return; }
  if (id.startsWith('inc-')) { if (state.data) openIncident(id); return; }
  if (id.startsWith('day-')) { if (state.data) openDay(id.slice(4)); return; }
  if (id === 'log') id = 'incidents';
  document.getElementById(id)?.scrollIntoView();
}

function render(data) {
  state.data = data;
  if (/^[A-Za-z0-9-]+\/[A-Za-z0-9._-]+$/.test(str(data.repo))) state.repo = data.repo;
  setRepoLinks();
  $('#content').hidden = false;
  renderStatus(data);
  renderOverview(data);
  renderDailyTable(data);
  setupDayPicker();
  renderBreakdown(data, selectProvince);
  setupFilters(REGIONS.map((r) => r.name));
  renderLog();
  renderDesk(data);
  renderCharts(selectDay);
}

async function load() {
  setRepoLinks();
  try {
    const response = await fetch('data.json', { cache: 'no-cache' });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (!data || typeof data !== 'object' || !data.totals) throw new Error('unexpected format');
    render(data);
  } catch (error) {
    $('#content').hidden = true;
    setHealth('failed', 'Data unavailable');
    $('#updated').textContent = '';
    const box = $('#error');
    box.replaceChildren(el('span', { text: `The data could not be loaded (${error.message}). No figures are shown. ` }),
      el('button', { type: 'button', class: 'button', text: 'Try again', onclick: () => location.reload() }));
    box.hidden = false;
  }
  // section and incident anchors point at content that did not exist when the browser first looked
  await document.fonts?.ready;
  openFromHash();
  spy();
}

for (const b of document.querySelectorAll('[data-range]')) {
  b.addEventListener('click', () => { state.range = Number(b.dataset.range); renderCharts(selectDay); });
}
let lastWidth = window.innerWidth;
window.addEventListener('resize', () => {
  if (state.data && window.innerWidth !== lastWidth) { lastWidth = window.innerWidth; renderCharts(selectDay); }
  queueSpy();
});
window.addEventListener('scroll', () => { hideTip(); queueSpy(); }, { passive: true });
window.addEventListener('hashchange', openFromHash);
new ResizeObserver(measureBar).observe(bar);
load();
