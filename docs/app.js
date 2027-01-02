import { $, el, state, list, str, num, has, fmt, label, plural, place, ago, formatDate, formatTime, hashLink, dayLink, hideTip, addIcons, fetchJson, STALE_HOURS, BRANCHES } from './util.js?v=f92d620f';
import { renderCharts, renderDailyTable } from './charts.js?v=f92d620f';
import { renderBreakdown } from './map.js?v=f92d620f';
import { REGIONS } from './map-data.js?v=f92d620f';
import { renderLog, openIncident, setupFilters, filterBy, statusTag } from './incidents.js?v=f92d620f';
import { renderDesk, loadDesk } from './desk.js?v=f92d620f';
import { article } from './article.js?v=f92d620f';
import { openDay, closeDay, closeUnavailableDay, setupDayPicker } from './day.js?v=f92d620f';

const selectDay = (day) => {
  if (location.hash === `#day-${day}`) openDay(day);
  else location.hash = `day-${day}`;
};
const selectProvince = (province) => filterBy({ province, period: state.data.earlier ? 'complete' : '' });

const newestRun = (runs) => [...list(runs)].sort((a, b) => str(b.at).localeCompare(str(a.at)))[0];

function setHealth(kind, text) {
  const node = $('#health');
  node.className = `health ${kind}`;
  node.textContent = text;
}

function renderStatus(data) {
  const lastOk = newestRun(list(data.runs).filter((r) => r.ok && !r.backfill))?.at;
  const updated = [data.last_sweep_at, lastOk].filter((t) => !Number.isNaN(Date.parse(t))).sort((a, b) => Date.parse(b) - Date.parse(a))[0];
  const latest = newestRun(data.runs);
  const failed = Boolean(latest) && !latest.ok;
  const overdue = !updated || (Date.now() - Date.parse(updated)) / 3600000 > STALE_HOURS;
  if (failed) setHealth('failed', 'Last update failed');
  else if (overdue) setHealth('overdue', 'Update overdue');
  else setHealth('ok', 'Up to date');
  $('#updated').textContent = updated ? `Last updated ${formatTime(updated)} (${ago(updated)})` : 'No update has completed yet.';
  $('#sweep-time').textContent = updated ? formatTime(updated) : 'none recorded';
  $('#generated-time').textContent = formatTime(data.generated_at);
  const banner = $('#stale');
  banner.hidden = !overdue && !failed;
  banner.textContent = overdue
    ? (updated ? `This data may be out of date. The last update was ${ago(updated)}. Recent incidents may be missing.`
      : 'No update has been recorded. Figures may be missing or out of date.')
    : failed ? `The latest update attempt did not complete. Figures are from the update of ${formatTime(updated)}; recent incidents may be missing.` : '';
}

function renderOverview(data) {
  const t = data.totals || {};
  $('#since').textContent = formatDate(data.complete_from || data.tracking_start);
  $('#total').textContent = fmt(t.confirmed);
  $('#incident-total').textContent = fmt(t.incidents);
  $('#low').textContent = fmt(t.low);
  $('#high').textContent = fmt(t.high);
  $('#total-note').textContent = num(t.incidents) ? '' : 'No corroborated incidents are recorded yet.';
  $('#periods').replaceChildren(...[['Today', t.today], ['Last 7 days', t.last_7d], ['Last 30 days', t.last_30d]]
    .map(([name, value]) => el('div', {}, el('dt', { text: name }), el('dd', { text: fmt(value) }))));
  $('#pending').textContent = num(t.pending_incidents)
    ? `Not included in the total: ${plural(t.pending_deaths, 'reported death')} in ${plural(t.pending_incidents, 'incident')} awaiting corroboration.`
    : 'No reported deaths are pending corroboration.';

  const old = data.earlier;
  $('#earlier').hidden = !old;
  if (old) {
    $('#breakdown-since').textContent = ` since ${formatDate(data.complete_from)}`;
    $('#earlier').replaceChildren(el('p', {}, el('strong', { text: 'Earlier record, incomplete. ' }),
      `At least ${plural(old.confirmed, 'corroborated death')} in ${plural(old.incidents, 'incident')} from ${formatDate(old.first)} to ${formatDate(old.last)}. Collected afterwards, so many are missing, and not included in the total above. `,
      el('a', { href: 'reports/', text: 'Month by month' })));
  }

  const recent = list(data.incidents).filter((i) => i.status !== 'excluded')
    .sort((a, b) => str(b.date).localeCompare(str(a.date)) || str(b.id).localeCompare(str(a.id))).slice(0, 4);
  $('#recent').replaceChildren(...(recent.length ? recent.map((i) => el('li', {},
    el('span', { class: 'toll mono' }, has(i.toll) ? fmt(i.toll) : '\u2013'),
    el('div', {},
      el('div', { class: 'where' }, place(i), ' ', statusTag(i.status)),
      el('div', { class: 'byline' }, dayLink(i.date, formatDate(i.date)), ` \u00b7 ${label(BRANCHES, i.branch)}`),
      data.recent?.[i.id] ? article(data.recent[i.id]) : null,
      hashLink(i.id, 'View evidence', 'evidence'))))
    : [el('li', { class: 'muted', text: 'No incidents recorded yet.' })]));
}

function setRepoLinks() {
  for (const a of document.querySelectorAll('[data-repo-link]')) {
    a.href = `https://github.com/${state.repo}${a.dataset.repoLink ? `/${a.dataset.repoLink}` : ''}`;
    a.rel = 'noopener noreferrer';
  }
}

function renderDownloads(data) {
  $('#downloads-years').replaceChildren(...[...list(data.years)].reverse().filter((y) => /^\d{4}$/.test(y)).flatMap((y) => [
    el('a', { class: 'button', href: `download/piss-${y}.json`, download: true, text: `Everything for ${y} (JSON)` }),
    el('a', { class: 'button', href: `download/incidents-${y}.csv`, download: true, text: `Incidents of ${y} (CSV)` })]));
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

async function openFromHash() {
  let id;
  try { id = decodeURIComponent(location.hash.slice(1)); } catch { return; }
  if (!id) { if (state.data) closeDay(); return; }
  if (id.startsWith('inc-')) {
    if (!state.data) return;
    const aliases = state.data.aliases || {};
    if (Object.hasOwn(aliases, id)) { // an earlier id of an incident that is still on record
      id = str(aliases[id]);
      history.replaceState(null, '', `#${encodeURIComponent(id)}`);
    }
    closeUnavailableDay();
    openIncident(id);
    return;
  }
  if (id.startsWith('day-')) { if (state.data) openDay(id.slice(4)); return; }
  if (id === 'log') id = 'incidents';
  const target = document.getElementById(id);
  // a day panel saying "not available" belongs to the link that caused it; an unknown link closes any day
  if (!target) closeDay(); else closeUnavailableDay();
  target?.scrollIntoView();
  // sections from the review queue on move once it has loaded
  if (target && state.data && ($('#research') === target || $('#research').compareDocumentPosition(target) & Node.DOCUMENT_POSITION_FOLLOWING)) {
    await loadDesk();
    if (decodeURIComponent(location.hash.slice(1)) === id) target.scrollIntoView();
  }
}

function render(data) {
  state.data = data;
  addIcons(data.publishers);
  if (/^[A-Za-z0-9-]+\/[A-Za-z0-9._-]+$/.test(str(data.repo))) state.repo = data.repo;
  setRepoLinks();
  $('#loading').hidden = true;
  $('#content').hidden = false;
  renderStatus(data);
  renderOverview(data);
  renderDailyTable(data);
  setupDayPicker();
  renderBreakdown(data, selectProvince);
  setupFilters(REGIONS.map((r) => r.name));
  renderLog();
  renderDesk(data);
  renderDownloads(data);
  renderCharts(selectDay);
}

async function load() {
  setRepoLinks();
  try {
    const data = await fetchJson('data.json');
    if (!data || typeof data !== 'object' || !data.totals) throw new Error('unexpected format');
    render(data);
  } catch (error) {
    console.warn('Data could not be loaded:', error);
    $('#loading').hidden = true;
    $('#content').hidden = true;
    // the sections these point to have no content without the data
    for (const a of links) if (a.closest('li') && $('#content').querySelector(a.hash)) a.closest('li').hidden = true;
    setHealth('failed', 'Data unavailable');
    $('#updated').textContent = '';
    const box = $('#error');
    box.replaceChildren(el('span', { text: 'The data could not be loaded. Check your connection and try again. ' }),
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
$('#logo').addEventListener('click', (e) => e.currentTarget.setAttribute('aria-pressed', String(e.currentTarget.getAttribute('aria-pressed') !== 'true')));
window.addEventListener('hashchange', openFromHash);
new ResizeObserver(measureBar).observe(bar);
load();
