import { $, el, svg, state, list, str, num, fmt, plural, formatDate, table, dayLink, showTip, hideTip } from './util.js?v=85d311e7';

function niceStep(max) {
  const raw = Math.max(1, max / 4);
  const power = 10 ** Math.floor(Math.log10(raw));
  return [1, 2, 5, 10].map((m) => m * power).find((s) => s >= raw);
}

function drawChart(host, days, kind, selectDay) {
  if (!days.length) {
    host.replaceChildren(el('p', { class: 'muted', text: 'No daily data yet.' }));
    return;
  }
  const value = (d) => num(kind === 'bar' ? d.deaths : d.cumulative);
  const width = Math.max(240, host.clientWidth);
  const height = kind === 'bar' ? 210 : 160;
  const pad = { left: 30, right: kind === 'bar' ? 22 : 34, top: 20, bottom: 24 };
  const plotW = width - pad.left - pad.right;
  const plotH = height - pad.top - pad.bottom;
  const step = niceStep(Math.max(...days.map(value), 1));
  const top = Math.ceil(Math.max(...days.map(value), 1) / step) * step;
  const slot = plotW / days.length;
  const cx = (i) => pad.left + slot * (i + 0.5);
  const cy = (v) => pad.top + plotH * (1 - v / top);
  const base = cy(0);
  const peak = days.reduce((a, d) => (value(d) > value(a) ? d : a), days[0]);
  const summary = kind === 'bar'
    ? `Bar chart of corroborated deaths per day, ${formatDate(days[0].date)} to ${formatDate(days.at(-1).date)}. Highest: ${fmt(value(peak))} on ${formatDate(peak.date)}.${days[0].date < str(state.data.complete_from) ? ` The record before ${formatDate(state.data.complete_from)} is incomplete.` : ''}`
    : `Line chart of cumulative corroborated deaths, reaching ${fmt(value(days.at(-1)))} on ${formatDate(days.at(-1).date)}.`;
  const chart = svg('svg', { viewBox: `0 0 ${width} ${height}`, height, role: 'application', tabindex: '0', 'aria-label': `${summary} Use left and right arrows to read days, Enter to open that day.` });

  for (let v = 0; v <= top; v += step) {
    chart.append(svg('line', { class: v ? 'grid' : 'axis', x1: pad.left, x2: width - pad.right, y1: cy(v), y2: cy(v) }));
    chart.append(svg('text', { x: pad.left - 8, y: cy(v) + 4, 'text-anchor': 'end' }, fmt(v)));
  }
  // a constant number of days between labels, counted back from the latest day
  const room = Math.max(2, Math.floor(plotW / 90));
  const every = Math.max(1, Math.ceil((days.length - 1) / (room - 1)));
  for (let i = days.length - 1; i >= 0; i -= every) {
    chart.append(svg('text', { x: cx(i), y: height - 6, 'text-anchor': 'middle' }, formatDate(days[i].date, true)));
  }

  // days collected afterwards are shaded, because their count is a minimum
  const partial = days.filter((d) => d.date < str(state.data.complete_from)).length;
  if (partial) {
    chart.prepend(svg('rect', { class: 'partial-range', x: pad.left, y: pad.top, width: slot * partial, height: plotH }));
  }

  if (kind === 'bar') {
    const barW = Math.max(1, Math.min(24, slot > 4 ? slot - 2 : slot * 0.8));
    days.forEach((d, i) => {
      if (!value(d)) return;
      const x = cx(i) - barW / 2;
      const y = cy(value(d));
      const r = Math.min(3, barW / 2, base - y);
      chart.append(svg('path', { class: 'bar', d: `M${x},${base}V${y + r}Q${x},${y} ${x + r},${y}H${x + barW - r}Q${x + barW},${y} ${x + barW},${y + r}V${base}Z` }));
    });
    if (value(peak)) chart.append(svg('text', { class: 'mark', x: cx(days.indexOf(peak)), y: cy(value(peak)) - 6, 'text-anchor': 'middle' }, fmt(value(peak))));
  } else {
    const line = days.map((d, i) => `${i ? 'L' : 'M'}${cx(i)},${cy(value(d))}`).join('');
    chart.append(svg('path', { class: 'area', d: `${line}L${cx(days.length - 1)},${base}L${cx(0)},${base}Z` }));
    chart.append(svg('path', { class: 'line', d: line }));
    const end = cy(value(days.at(-1)));
    chart.append(svg('circle', { class: 'dot', cx: cx(days.length - 1), cy: end, r: 4 }));
    chart.append(svg('text', { class: 'mark', x: cx(days.length - 1) + 8, y: end + 4 }, fmt(value(days.at(-1)))));
  }

  const cross = svg('line', { class: 'cross', y1: pad.top, y2: base, visibility: 'hidden' });
  chart.append(cross);
  let current = days.length - 1;
  const point = (i, x, y) => {
    current = Math.max(0, Math.min(days.length - 1, i));
    const d = days[current];
    cross.setAttribute('x1', cx(current));
    cross.setAttribute('x2', cx(current));
    cross.setAttribute('visibility', 'visible');
    const box = chart.getBoundingClientRect();
    const scale = box.width / width;
    showTip(x ?? box.left + cx(current) * scale, y ?? box.top + cy(value(d)),
      kind === 'bar' ? plural(d.deaths, 'death') : `${fmt(d.cumulative)} in total`,
      `${formatDate(d.date)}, ${plural(d.incidents, 'incident')}`);
  };
  const indexAt = (event) => {
    const box = chart.getBoundingClientRect();
    return Math.floor(((event.clientX - box.left) * (width / box.width) - pad.left) / slot);
  };
  const leave = () => { cross.setAttribute('visibility', 'hidden'); hideTip(); };
  chart.addEventListener('pointermove', (e) => point(indexAt(e), e.clientX, e.clientY));
  chart.addEventListener('pointerleave', leave);
  chart.addEventListener('blur', leave);
  chart.addEventListener('focus', () => point(current));
  chart.addEventListener('click', (e) => {
    if (e.detail === 0) return;
    const i = Math.max(0, Math.min(days.length - 1, indexAt(e)));
    leave();
    selectDay(days[i].date);
  });
  chart.addEventListener('keydown', (e) => {
    const moves = { ArrowLeft: current - 1, ArrowRight: current + 1, Home: 0, End: days.length - 1 };
    if (Object.hasOwn(moves, e.key)) { e.preventDefault(); point(moves[e.key]); }
    else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); leave(); selectDay(days[current].date); }
    else if (e.key === 'Escape') leave();
  });
  host.replaceChildren(chart);
}

export function renderCharts(selectDay) {
  const all = list(state.data.daily);
  const days = state.range ? all.slice(-state.range) : all;
  hideTip();
  drawChart($('#chart-daily'), days, 'bar', selectDay);
  const from = str(state.data.complete_from);
  drawChart($('#chart-cumulative'), days.filter((d) => d.date >= from), 'line', selectDay);
  $('#daily-note').textContent = days[0]?.date < from ? ` (shaded: incomplete before ${formatDate(from)})` : '';
  $('#cumulative-note').textContent = state.data.earlier ? ` since ${formatDate(from)}` : '';
  for (const b of document.querySelectorAll('[data-range]')) b.setAttribute('aria-pressed', String(Number(b.dataset.range) === state.range));
}

export function renderDailyTable(data) {
  const days = [...list(data.daily)].reverse();
  $('#daily-table').replaceChildren(days.length
    ? table(['Date', 'Deaths', 'Cumulative', 'Incidents'], days.map((d) => [
      dayLink(d.date, formatDate(d.date)),
      fmt(d.deaths), d.cumulative === null ? '\u2013' : fmt(d.cumulative), fmt(d.incidents)]))
    : el('p', { class: 'muted', text: 'No daily data yet.' }));
}
