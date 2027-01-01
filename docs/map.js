import { $, el, svg, num, fmt, plural, label, BRANCHES, showTip, hideTip } from './util.js';
import { VIEWBOX, REGIONS } from './map-data.js';

// short names drawn on the larger regions; the others are named in the table beside the map
const ON_MAP = { 'Balochistan': 'Balochistan', 'Punjab': 'Punjab', 'Sindh': 'Sindh', 'Khyber Pakhtunkhwa': 'Khyber P.', 'Gilgit-Baltistan': 'Gilgit-Baltistan' };
const SHORT = { 'Khyber Pakhtunkhwa': 'KP', 'Gilgit-Baltistan': 'G-B' }; // used on narrow screens
const NO_PROVINCE = 'Unknown';

function scale(max) {
  const step = Math.max(1, [1, 2, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000, 2500, 5000].find((s) => s * 4 >= max) || Math.ceil(max / 4));
  const bins = Math.max(1, Math.ceil(max / step));
  return {
    // with fewer than four bins, use the darker end of the ramp so that contrast with zero stays clear
    of: (v) => (v > 0 ? 4 - bins + Math.min(bins, Math.ceil(v / step)) : 0),
    legend: Array.from({ length: bins }, (_, i) => ({
      level: 4 - bins + i + 1,
      text: step === 1 ? fmt(i + 1) : `${fmt(i * step + 1)}\u2013${fmt((i + 1) * step)}`,
    })),
  };
}

export function renderBreakdown(data, selectProvince) {
  const byProvince = data.by_province && typeof data.by_province === 'object' ? data.by_province : null;
  const known = byProvince !== null;
  const values = new Map(Object.entries(byProvince || {}).map(([k, v]) => [k, num(v)]));
  const names = REGIONS.map((r) => r.name);
  const all = [...new Set([...names, ...values.keys()])].filter((n) => n !== NO_PROVINCE)
    .sort((a, b) => (values.get(b) || 0) - (values.get(a) || 0) || a.localeCompare(b));
  const max = Math.max(1, ...values.values());
  const steps = scale(max);
  const describe = (name) => (known ? plural(values.get(name) || 0, 'confirmed reported death') : 'no data');

  const map = svg('svg', { viewBox: VIEWBOX, class: 'map', role: 'group', 'aria-label': 'Map of confirmed reported deaths by province or region. Each region is a button that filters the incident list.' });
  const pattern = svg('pattern', { id: 'nodata', width: 8, height: 8, patternUnits: 'userSpaceOnUse', patternTransform: 'rotate(45)' });
  pattern.append(svg('line', { class: 'hatch', x1: 0, y1: 0, x2: 0, y2: 8 }));
  const defs = svg('defs');
  defs.append(pattern);
  map.append(defs);
  const highlight = (name, on) => {
    for (const node of document.querySelectorAll('[data-region]')) node.classList.toggle('hover', on && node.dataset.region === name);
  };
  for (const region of REGIONS) {
    const level = known ? steps.of(values.get(region.name) || 0) : 'x';
    const path = svg('path', {
      d: region.d, class: `region level-${level}`, role: 'button', tabindex: '0', 'data-region': region.name,
      'aria-label': `${region.name}: ${describe(region.name)}. Show incidents.`,
    });
    const tipAt = (x, y) => { highlight(region.name, true); showTip(x, y, known ? fmt(values.get(region.name) || 0) : '\u2013', `${region.name}: ${known ? 'confirmed reported deaths' : 'no data'}`); };
    const leave = () => { highlight(region.name, false); hideTip(); };
    path.addEventListener('pointermove', (e) => tipAt(e.clientX, e.clientY));
    path.addEventListener('pointerleave', leave);
    path.addEventListener('focus', () => { const b = path.getBoundingClientRect(); tipAt(b.left + b.width / 2, b.top + b.height / 2); });
    path.addEventListener('blur', leave);
    path.addEventListener('click', () => { leave(); selectProvince(region.name); });
    path.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); leave(); selectProvince(region.name); }
    });
    map.append(path);
  }
  for (const region of REGIONS) {
    if (!Object.hasOwn(ON_MAP, region.name)) continue;
    const [x, y] = region.at;
    const level = known ? steps.of(values.get(region.name) || 0) : 'x';
    const text = svg('text', { x, y, 'text-anchor': 'middle', class: `maplabel on-${level}`, 'aria-hidden': 'true' });
    const name = (cls, content) => svg('tspan', { x, y, dy: '-0.2em', class: cls }, content);
    text.append(name('long', ON_MAP[region.name]), name('short', SHORT[region.name] || ON_MAP[region.name]),
      svg('tspan', { x, y, dy: '0.9em', class: 'n' }, known ? fmt(values.get(region.name) || 0) : 'no data'));
    map.append(text);
  }
  $('#map').replaceChildren(map);

  const swatch = (level) => el('span', { class: `swatch level-${level}`, 'aria-hidden': 'true' });
  $('#map-legend').replaceChildren(...(known
    ? [el('li', {}, swatch(0), 'None recorded'), ...steps.legend.map((s) => el('li', {}, swatch(s.level), s.text))]
    : [el('li', {}, swatch('x'), 'No data')]));

  const row = (key, name, value, note) => {
    const fill = el('span', { class: 'fill' });
    fill.style.width = `${(100 * num(value)) / max}%`;
    return el('li', {}, el('button', { type: 'button', class: 'barrow', 'data-region': key, onclick: () => selectProvince(key),
      onpointerenter: () => highlight(key, true), onpointerleave: () => highlight(key, false) },
    el('span', { class: 'name' }, name, note ? el('small', { text: note }) : null),
    el('span', { class: 'value', text: value === null ? 'no data' : fmt(value) }),
    el('span', { class: 'track', 'aria-hidden': 'true' }, fill)));
  };
  const rows = all.map((name) => row(name, name, known ? values.get(name) || 0 : null));
  const incidents = Array.isArray(data.incidents) ? data.incidents : [];
  if (values.has(NO_PROVINCE) || incidents.some((i) => !i.province)) {
    rows.push(row(NO_PROVINCE, 'No province stated', values.get(NO_PROVINCE) || 0, 'not shown on the map'));
  }
  $('#by-province').replaceChildren(...rows);

  const branches = Object.entries(data.by_branch || {}).sort((a, b) => num(b[1]) - num(a[1]));
  const top = Math.max(1, ...branches.map((e) => num(e[1])));
  $('#by-branch').replaceChildren(...(branches.length ? branches.map(([key, v]) => {
    const fill = el('span', { class: 'fill' });
    fill.style.width = `${(100 * num(v)) / top}%`;
    return el('li', {}, el('span', { class: 'name', text: label(BRANCHES, key) }), el('span', { class: 'value', text: fmt(v) }),
      el('span', { class: 'track', 'aria-hidden': 'true' }, fill));
  }) : [el('li', { class: 'muted', text: 'No data yet.' })]));
}
