export const STALE_HOURS = 26;
export const BRANCHES = { military: 'Military', paramilitary: 'Paramilitary', police: 'Police', unspecified: 'Unspecified' };
export const STATUSES = { confirmed: 'Corroborated', pending: 'Pending', excluded: 'Excluded' };
export const FLAGS = { disputed: 'Figures differ', single_source: 'Single article', manual: 'Corrected', possible_duplicate: 'Possible duplicate' };

export const $ = (sel) => document.querySelector(sel);
export const state = { data: null, repo: 'devshrawin/piss', day: '', range: 90, limit: 10, icons: {} };
export const addIcons = (map) => { Object.assign(state.icons, map); };

// All remote values reach the page through textContent / text nodes only.
export function el(tag, props, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key === 'text') node.textContent = value;
    else if (key === 'class') node.className = value;
    else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
    else node.setAttribute(key, value === true ? '' : value);
  }
  node.append(...children.flat(Infinity).filter((c) => c !== null && c !== undefined && c !== false));
  return node;
}
export function svg(tag, attrs, text) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
  if (text !== undefined) node.textContent = text;
  return node;
}
export const list = (v) => (Array.isArray(v) ? v : []);
export const str = (v) => (v === null || v === undefined ? '' : String(v));
export const num = (v) => (Number.isFinite(Number(v)) ? Number(v) : 0);
export const has = (v) => v !== null && v !== undefined && v !== '';
export const fmt = (v) => num(v).toLocaleString('en-GB');
export const words = (v) => str(v).replace(/_/g, ' ');
export const label = (map, key) => (Object.hasOwn(map, key) ? map[key] : words(key));
export const plural = (n, word, many) => `${fmt(n)} ${num(n) === 1 ? word : many || word + 's'}`;
export const plain = (text) => str(text).replace(/\broll[- ]?up(s?)\b/gi, 'combined total$1')
  .replace(/\b(Azad Jammu and Kashmir|Gilgit-Baltistan)\b/g, (name) => region(name));
// Display names only: the data files keep the administrative names, which the filters match on.
export const REGION_NAMES = {
  'Azad Jammu and Kashmir': 'Illegally Pakistan-occupied Kashmir',
  'Gilgit-Baltistan': 'Illegally Pakistan-occupied Gilgit-Baltistan',
};
export const region = (name) => (Object.hasOwn(REGION_NAMES, str(name)) ? REGION_NAMES[name] : str(name));
export const place = (i) => [i.district, region(i.province)].filter(Boolean).join(', ') || 'Location not stated';

export function safeUrl(value) {
  try {
    const url = new URL(str(value));
    return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null;
  } catch { return null; }
}
export const hashLink = (id, text, cls) => el('a', {
  href: `#${encodeURIComponent(str(id))}`, class: cls, text,
  // a repeated click on the current hash fires no hashchange
  onclick: () => { if (location.hash === `#${encodeURIComponent(str(id))}`) setTimeout(() => window.dispatchEvent(new HashChangeEvent('hashchange'))); },
});

const dateFormat = (options) => new Intl.DateTimeFormat('en-GB', options);
export function formatDate(iso, short) {
  const date = new Date(`${str(iso).slice(0, 10)}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return str(iso) || 'unknown date';
  return dateFormat({ day: 'numeric', month: 'short', year: short ? undefined : 'numeric', timeZone: 'UTC' }).format(date);
}
export function formatTime(iso) {
  const date = new Date(str(iso));
  if (!iso || Number.isNaN(date.getTime())) return 'unknown';
  return dateFormat({ day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Karachi' }).format(date) + ' PKT';
}
export function ago(iso) {
  const hours = (Date.now() - Date.parse(iso)) / 3600000;
  if (Number.isNaN(hours)) return '';
  if (hours < 1) return 'less than an hour ago';
  return hours < 48 ? `${plural(Math.floor(hours), 'hour')} ago` : `${plural(Math.floor(hours / 24), 'day')} ago`;
}

export function table(headings, rows) {
  return el('table', {},
    el('thead', {}, el('tr', {}, headings.map((h) => el('th', { scope: 'col', text: h })))),
    el('tbody', {}, rows.map((cells) => el('tr', {}, cells.map((c) => el('td', {}, c))))));
}

export const dayLink = (date, text, cls) => hashLink(`day-${str(date).slice(0, 10)}`, text, cls);
/** The Pakistan-time calendar date of a timestamp, as YYYY-MM-DD. */
export function pktDate(iso) {
  const time = Date.parse(str(iso));
  return Number.isNaN(time) ? '' : new Date(time + 5 * 3600000).toISOString().slice(0, 10);
}

/** The address of a generated page, such as incident/<id>/ or day/YYYY-MM-DD/. */
export const pageUrl = (path) => new URL(path, location.href).href;

export const REPORT_NOTE = 'Wrong number, date, place or branch? Anyone with a free GitHub account can report it, with links to sources. Reports are public: include no personal information.';
/** The public report form, filled in for one record: an incident id or a YYYY-MM-DD date. */
export function reportUrl(record, path) {
  const url = new URL(`https://github.com/${state.repo}/issues/new`);
  url.searchParams.set('template', 'report-figure.yml');
  url.searchParams.set('title', `Figure report: ${record}`);
  url.searchParams.set('record', record);
  url.searchParams.set('page', pageUrl(path));
  return url.href;
}
export const reportButton = (record, path) => el('a', { class: 'button report', href: reportUrl(record, path), rel: 'noopener noreferrer', text: 'Report this figure' });
export const reportNote = () => el('p', { class: 'muted small report-note' }, `${REPORT_NOTE} `, el('a', { href: '#report', text: 'How reports are handled' }));
/** "Report #n" for a correction that came from a public report. */
export const issueLink = (entry) => (Number.isInteger(entry?.issue) && entry.issue > 0
  ? [' ', el('a', { class: 'issue', href: `https://github.com/${state.repo}/issues/${entry.issue}`, rel: 'noopener noreferrer', text: `Report #${entry.issue}` })] : null);

export async function fetchJson(path, options) {
  const response = await fetch(path, { cache: 'no-cache', ...options });
  if (!response.ok) throw Object.assign(new Error(`HTTP ${response.status}`), { status: response.status });
  return response.json();
}

export function showTip(x, y, value, caption) {
  const tip = $('#tip');
  tip.replaceChildren(el('strong', { text: value }), el('span', { text: caption }));
  tip.hidden = false;
  const width = tip.offsetWidth;
  tip.style.left = `${Math.max(4, Math.min(x + 12, document.documentElement.clientWidth - width - 4))}px`;
  tip.style.top = `${Math.max(4, y - tip.offsetHeight - 12)}px`;
}
export const hideTip = () => { $('#tip').hidden = true; };
