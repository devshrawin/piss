'use strict';
(() => {
  const STALE_HOURS = 26;
  const PAGE = 50;
  const BRANCHES = { military: 'Military', paramilitary: 'Paramilitary', police: 'Police', unspecified: 'Unspecified' };
  const STATUSES = { confirmed: 'Confirmed', pending: 'Pending', excluded: 'Excluded' };
  const FLAGS = { disputed: 'Disputed', single_source: 'Single report', manual: 'Manually corrected' };

  const $ = (sel) => document.querySelector(sel);
  const state = { data: null, repo: 'devshrawin/piss', day: '', range: 90, limit: PAGE };

  // All remote values reach the page through textContent / text nodes only.
  function el(tag, props, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props || {})) {
      if (value === null || value === undefined || value === false) continue;
      if (key === 'text') node.textContent = value;
      else if (key === 'class') node.className = value;
      else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? '' : value);
    }
    node.append(...children.flat().filter((c) => c !== null && c !== undefined && c !== false));
    return node;
  }
  function svg(tag, attrs, text) {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [key, value] of Object.entries(attrs || {})) node.setAttribute(key, value);
    if (text !== undefined) node.textContent = text;
    return node;
  }
  const list = (v) => (Array.isArray(v) ? v : []);
  const str = (v) => (v === null || v === undefined ? '' : String(v));
  const num = (v) => (Number.isFinite(Number(v)) ? Number(v) : 0);
  const fmt = (v) => num(v).toLocaleString('en-GB');
  const label = (map, key) => (Object.hasOwn(map, key) ? map[key] : str(key).replace(/_/g, ' '));
  const plural = (n, word, words) => `${fmt(n)} ${num(n) === 1 ? word : words || word + 's'}`;

  function safeUrl(value) {
    try {
      const url = new URL(str(value));
      return url.protocol === 'http:' || url.protocol === 'https:' ? url.href : null;
    } catch { return null; }
  }
  function extLink(url, text) {
    const href = safeUrl(url);
    return href ? el('a', { href, rel: 'noopener noreferrer', text }) : el('span', { text: `${text} (no valid link)` });
  }

  function formatDate(iso, short) {
    const date = new Date(`${str(iso).slice(0, 10)}T00:00:00Z`);
    if (Number.isNaN(date.getTime())) return str(iso) || 'unknown date';
    return new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: short ? undefined : 'numeric', timeZone: 'UTC' }).format(date);
  }
  function formatTime(iso) {
    const date = new Date(str(iso));
    if (!iso || Number.isNaN(date.getTime())) return 'unknown';
    return new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Karachi' }).format(date) + ' PKT';
  }

  /* ---------- header and hero ---------- */

  function renderStatus(data) {
    const time = Date.parse(data.last_sweep_at);
    const banner = $('#stale');
    if (Number.isNaN(time)) {
      $('#updated').textContent = 'No news sweep has completed yet.';
      banner.textContent = 'Warning: no completed news sweep is recorded. The figures may be empty or out of date.';
      banner.hidden = false;
      return;
    }
    const hours = (Date.now() - time) / 3600000;
    const ago = hours < 1 ? 'less than an hour ago' : hours < 48 ? `${plural(Math.floor(hours), 'hour')} ago` : `${plural(Math.floor(hours / 24), 'day')} ago`;
    $('#updated').textContent = `Last updated ${formatTime(data.last_sweep_at)} (${ago}).`;
    banner.hidden = hours <= STALE_HOURS;
    banner.textContent = hours > STALE_HOURS
      ? `Warning: this data is out of date. The last successful news sweep was ${ago}. Recent incidents are missing.`
      : '';
  }

  function renderHero(data) {
    const t = data.totals || {};
    $('#since').textContent = formatDate(data.tracking_start);
    $('#total').textContent = fmt(t.confirmed);
    const range = num(t.low) !== num(t.high) ? ` Published figures for these incidents range from ${fmt(t.low)} to ${fmt(t.high)}.` : '';
    $('#total-note').textContent = num(t.incidents)
      ? `Across ${plural(t.incidents, 'incident')}.${range}`
      : 'No confirmed incidents are recorded yet.';
    $('#periods').replaceChildren(...[['Today', t.today], ['Last 7 days', t.last_7d], ['Last 30 days', t.last_30d]]
      .map(([name, value]) => el('div', {}, el('dt', { text: name }), el('dd', { text: fmt(value) }))));
    $('#pending').textContent = num(t.pending_incidents)
      ? `Pending, NOT included above: ${plural(t.pending_deaths, 'reported death')} in ${plural(t.pending_incidents, 'incident')} awaiting corroboration.`
      : 'No reported deaths are pending corroboration.';
  }

  /* ---------- charts ---------- */

  function showTip(x, y, value, caption) {
    const tip = $('#tip');
    tip.replaceChildren(el('strong', { text: value }), el('span', { text: caption }));
    tip.hidden = false;
    const width = tip.offsetWidth;
    tip.style.left = `${Math.max(4, Math.min(x + 12, document.documentElement.clientWidth - width - 4))}px`;
    tip.style.top = `${Math.max(4, y - tip.offsetHeight - 12)}px`;
  }
  const hideTip = () => { $('#tip').hidden = true; };

  function niceStep(max) {
    const raw = Math.max(1, max / 4);
    const power = 10 ** Math.floor(Math.log10(raw));
    return [1, 2, 5, 10].map((m) => m * power).find((s) => s >= raw);
  }

  function drawChart(host, days, kind) {
    if (!days.length) {
      host.replaceChildren(el('p', { class: 'muted', text: 'No daily data yet.' }));
      return;
    }
    const value = (d) => num(kind === 'bar' ? d.deaths : d.cumulative);
    const width = Math.max(240, host.clientWidth);
    const height = 190;
    const pad = { left: 40, right: 8, top: 10, bottom: 24 };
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
      ? `Bar chart of confirmed deaths per day, ${formatDate(days[0].date)} to ${formatDate(days.at(-1).date)}. Highest: ${fmt(value(peak))} on ${formatDate(peak.date)}.`
      : `Line chart of cumulative confirmed deaths, reaching ${fmt(value(days.at(-1)))} on ${formatDate(days.at(-1).date)}.`;
    const chart = svg('svg', { viewBox: `0 0 ${width} ${height}`, height, role: 'application', tabindex: '0', 'aria-label': `${summary} Use left and right arrows to read days, Enter to list that day's incidents.` });

    for (let v = 0; v <= top; v += step) {
      chart.append(svg('line', { class: v ? 'grid' : 'axis', x1: pad.left, x2: width - pad.right, y1: cy(v), y2: cy(v) }));
      chart.append(svg('text', { x: pad.left - 6, y: cy(v) + 4, 'text-anchor': 'end' }, fmt(v)));
    }
    const ticks = Math.min(days.length, Math.max(2, Math.floor(plotW / 90)));
    const marks = new Set(Array.from({ length: ticks }, (_, i) => Math.round((i * (days.length - 1)) / Math.max(1, ticks - 1))));
    for (const i of marks) {
      const anchor = days.length > 1 && i === 0 ? 'start' : days.length > 1 && i === days.length - 1 ? 'end' : 'middle';
      const x = anchor === 'start' ? pad.left : anchor === 'end' ? width - pad.right : cx(i);
      chart.append(svg('text', { x, y: height - 6, 'text-anchor': anchor }, formatDate(days[i].date, true)));
    }

    if (kind === 'bar') {
      const barW = Math.max(1, Math.min(24, slot > 4 ? slot - 2 : slot * 0.8));
      days.forEach((d, i) => {
        if (!value(d)) return;
        const x = cx(i) - barW / 2;
        const y = cy(value(d));
        const r = Math.min(4, barW / 2, base - y);
        chart.append(svg('path', { class: 'bar', d: `M${x},${base}V${y + r}Q${x},${y} ${x + r},${y}H${x + barW - r}Q${x + barW},${y} ${x + barW},${y + r}V${base}Z` }));
      });
    } else {
      chart.append(svg('path', { class: 'line', d: days.map((d, i) => `${i ? 'L' : 'M'}${cx(i)},${cy(value(d))}`).join('') }));
      chart.append(svg('circle', { class: 'dot', cx: cx(days.length - 1), cy: cy(value(days.at(-1))), r: 4 }));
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
        kind === 'bar' ? `${fmt(d.deaths)} killed` : `${fmt(d.cumulative)} total`,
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

  function renderCharts() {
    const all = list(state.data.daily);
    const days = state.range ? all.slice(-state.range) : all;
    hideTip();
    drawChart($('#chart-daily'), days, 'bar');
    drawChart($('#chart-cumulative'), days, 'line');
    for (const b of document.querySelectorAll('[data-range]')) b.setAttribute('aria-pressed', String(Number(b.dataset.range) === state.range));
  }

  function table(headings, rows) {
    return el('table', {},
      el('thead', {}, el('tr', {}, headings.map((h) => el('th', { scope: 'col', text: h })))),
      el('tbody', {}, rows.map((cells) => el('tr', {}, cells.map((c) => el('td', {}, c))))));
  }

  function renderDailyTable(data) {
    const days = [...list(data.daily)].reverse();
    $('#daily-table').replaceChildren(days.length
      ? table(['Date', 'Killed', 'Cumulative', 'Incidents'], days.map((d) => [
        el('button', { type: 'button', class: 'linklike', text: formatDate(d.date), onclick: () => selectDay(d.date) }),
        fmt(d.deaths), fmt(d.cumulative), fmt(d.incidents)]))
      : el('p', { class: 'muted', text: 'No daily data yet.' }));
  }

  function renderBreakdown(host, values, names) {
    const entries = Object.entries(values || {}).sort((a, b) => num(b[1]) - num(a[1]));
    const max = Math.max(1, ...entries.map((e) => num(e[1])));
    host.replaceChildren(...(entries.length ? entries.map(([key, v]) => {
      const fill = el('div', { class: 'fill' });
      fill.style.width = `${(100 * num(v)) / max}%`;
      return el('li', {}, el('span', { text: label(names, key) }), el('span', { class: 'value', text: fmt(v) }),
        el('div', { class: 'track', 'aria-hidden': 'true' }, fill));
    }) : [el('li', { class: 'muted', text: 'No data yet.' })]));
  }

  /* ---------- incident log ---------- */

  const place = (i) => [i.district, i.province].filter(Boolean).join(', ') || 'Location not stated';

  function selectDay(date) {
    resetFilters();
    state.day = str(date);
    renderLog();
    $('#log').scrollIntoView();
    $('#log').focus({ preventScroll: true });
  }
  function resetFilters() {
    for (const id of ['#f-q', '#f-province', '#f-branch', '#f-status']) $(id).value = '';
    state.day = '';
    state.limit = PAGE;
  }

  function fillSelect(select, values, names) {
    for (const v of values) select.append(el('option', { value: v, text: label(names, v) }));
  }

  function sortedIncidents() {
    return [...list(state.data.incidents)].sort((a, b) => str(b.date).localeCompare(str(a.date)) || str(b.id).localeCompare(str(a.id)));
  }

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

  function issueUrl(incident) {
    const url = new URL(`https://github.com/${state.repo}/issues/new`);
    url.searchParams.set('title', `Data error: ${str(incident.id)}`);
    url.searchParams.set('body', [
      `Incident: ${str(incident.id)}`,
      `Date: ${str(incident.date)}`,
      `Location: ${place(incident)}`,
      `Current figure: ${num(incident.toll)} (${str(incident.status)})`,
      '', 'What is wrong:', '', 'Source link(s):', ''].join('\n'));
    return url.href;
  }

  function section(title, items, ordered) {
    return items.length ? [el('h3', { text: title }), el(ordered ? 'ol' : 'ul', {}, items)] : [];
  }

  function incidentBody(i) {
    const reports = list(i.reports);
    const byId = new Map(reports.map((r) => [r.id, r]));
    return el('div', { class: 'body' },
      el('p', {}, el('strong', { text: 'Why this figure: ' }), str(i.basis) || 'No explanation recorded.'),
      el('p', { class: 'muted', text: `Published range ${fmt(i.low)} to ${fmt(i.high)}. ${plural(i.independent_sources, 'separately worded report')}. Date ${i.date_basis === 'stated' ? 'as stated in reporting' : 'taken from publication date'}.` }),
      section('Figures by source', list(i.figures).map((f) => el('li', { text: `${fmt(f.toll)} killed: ${plural(f.sources, 'separately worded report')} (${list(f.publishers).join(', ')})` }))),
      section('Toll history', list(i.history).map((h) => el('li', {},
        `${formatTime(h.at)}: ${h.from === null || h.from === undefined ? 'first recorded as' : `changed from ${fmt(h.from)} to`} ${fmt(h.to)}. ${str(h.why)}`,
        byId.has(h.report_id) ? [' ', extLink(byId.get(h.report_id).url, `Report from ${str(byId.get(h.report_id).publisher)}`)] : null)), true),
      section('Manual corrections', list(i.overrides).map((o) => el('li', {
        text: `${str(o.action).replace(/_/g, ' ')}${o.value === null || o.value === undefined || o.value === '' ? '' : ` = ${o.value}`}: ${str(o.reason)}${o.at ? ` (${formatTime(o.at)})` : ''}` }))),
      section(`Source reports (${reports.length})`, reports.map((r) => el('li', {},
        extLink(r.url, str(r.title) || 'Untitled report'),
        el('div', { class: 'muted small' },
          [str(r.publisher), formatTime(r.published), r.toll === null || r.toll === undefined ? 'no figure' : `figure: ${fmt(r.toll)}`, str(r.kind), r.syndicated ? 'syndicated copy' : ''].filter(Boolean).join(' · '),
          ' · id ', el('code', { text: str(r.id) }))))),
      el('p', { class: 'small' }, 'Incident id ', el('code', { text: str(i.id) }), ' · ',
        el('a', { href: `#${encodeURIComponent(str(i.id))}`, text: 'Link to this incident' }), ' · ',
        el('a', { href: issueUrl(i), rel: 'noopener noreferrer', text: 'Flag an error' })));
  }

  function incidentRow(i, open) {
    // newest report that states this incident's own figure; round-ups and follow-ups only as a fallback
    const reports = list(i.reports);
    const headline = (reports.find((r) => r.kind === 'incident' && r.toll === i.toll) || reports[0])?.title;
    const note = i.status === 'confirmed' ? 'killed' : 'not counted';
    const details = el('details', {},
      el('summary', {},
        el('span', { class: 'where', text: place(i) }),
        el('span', { class: 'deaths' }, fmt(i.toll), el('small', { text: note })),
        el('span', { class: 'meta' }, `${formatDate(i.date)} · ${label(BRANCHES, i.branch)} `,
          el('span', { class: `tag ${i.status === 'pending' ? 'pending-tag' : i.status === 'excluded' ? 'excluded' : ''}`, text: label(STATUSES, i.status) }),
          list(i.flags).map((f) => el('span', { class: `tag ${f === 'disputed' ? 'disputed' : ''}`, text: label(FLAGS, f) }))),
        headline ? el('span', { class: 'headline', text: headline }) : null));
    const build = () => { if (!details.querySelector('.body')) details.append(incidentBody(i)); };
    details.addEventListener('toggle', () => { if (details.open) build(); });
    if (open) { build(); details.open = true; }
    return el('li', { id: str(i.id) }, details);
  }

  function renderLog() {
    const found = matching();
    const open = new Set([...document.querySelectorAll('#incidents details[open]')].map((d) => d.parentElement.id));
    const total = list(state.data.incidents).length;
    $('#incidents').replaceChildren(...found.slice(0, state.limit).map((i) => incidentRow(i, open.has(str(i.id)))));
    $('#count').textContent = !total ? 'No incidents have been recorded yet.'
      : !found.length ? 'No incidents match these filters.'
        : `Showing ${fmt(Math.min(found.length, state.limit))} of ${plural(found.length, 'incident')}.`;
    $('#more').hidden = found.length <= state.limit;
    $('#day-chip').hidden = !state.day;
    $('#day-chip span').textContent = state.day ? `Incidents on ${formatDate(state.day)} only.` : '';
  }

  function openFromHash() {
    let id;
    try { id = decodeURIComponent(location.hash.slice(1)); } catch { return; }
    if (!state.data || !id.startsWith('inc-')) return;
    let row = document.getElementById(id);
    if (!row) {
      const index = sortedIncidents().findIndex((i) => i.id === id);
      if (index < 0) { $('#count').textContent = `Incident ${id} was not found. It may have been merged or removed.`; $('#log').scrollIntoView(); return; }
      resetFilters();
      state.limit = Math.ceil((index + 1) / PAGE) * PAGE;
      renderLog();
      row = document.getElementById(id);
    }
    const details = row.querySelector('details');
    if (!details.querySelector('.body')) details.append(incidentBody(list(state.data.incidents).find((i) => i.id === id)));
    details.open = true;
    for (const other of document.querySelectorAll('.incidents > .target')) other.classList.remove('target');
    row.classList.add('target');
    row.scrollIntoView();
    details.querySelector('summary').focus({ preventScroll: true });
  }

  /* ---------- review and health ---------- */

  function renderReview(data) {
    const items = list(data.review);
    $('#review-count').textContent = fmt(items.length);
    $('#review-list').replaceChildren(...(items.length ? items.map((r) => el('li', {},
      el('span', { class: 'tag', text: str(r.type).replace(/_/g, ' ') }),
      r.url ? extLink(r.url, str(r.title) || 'Untitled report') : el('span', { text: str(r.title) }),
      el('div', { text: str(r.why) }),
      el('div', { class: 'muted small' },
        [str(r.publisher), r.published ? formatTime(r.published) : ''].filter(Boolean).join(' · '),
        r.report_id ? [' · report ', el('code', { text: str(r.report_id) })] : null,
        r.incident_id ? [' · incident ', el('a', { href: `#${encodeURIComponent(str(r.incident_id))}`, text: str(r.incident_id) })] : null)))
      : [el('li', { class: 'muted', text: 'Nothing is waiting for review.' })]));

    const ignored = Object.entries(data.ignored || {});
    $('#ignored').replaceChildren(...(ignored.length ? ignored.map(([k, v]) => el('li', { text: `${str(k).replace(/_/g, ' ')}: ${fmt(v)}` }))
      : [el('li', { class: 'muted', text: 'None recorded.' })]));

    const runs = [...list(data.runs)].sort((a, b) => str(b.at).localeCompare(str(a.at)));
    $('#runs').replaceChildren(runs.length
      ? table(['When', 'Result', 'Fetched', 'New', 'Failed sources'], runs.map((r) => [
        formatTime(r.at), r.ok ? 'OK' : 'Failed', fmt(r.fetched), fmt(r.new_reports), list(r.failed_sources).join(', ') || 'none']))
      : el('p', { class: 'muted', text: 'No sweeps recorded.' }));
  }

  /* ---------- start ---------- */

  function setRepoLinks() {
    for (const a of document.querySelectorAll('[data-repo-link]')) {
      a.href = `https://github.com/${state.repo}${a.dataset.repoLink ? `/${a.dataset.repoLink}` : ''}`;
      a.rel = 'noopener noreferrer';
    }
  }

  function render(data) {
    state.data = data;
    if (/^[A-Za-z0-9-]+\/[A-Za-z0-9._-]+$/.test(str(data.repo))) state.repo = data.repo;
    setRepoLinks();
    $('#content').hidden = false;
    renderStatus(data);
    renderHero(data);
    renderDailyTable(data);
    renderBreakdown($('#by-branch'), data.by_branch, BRANCHES);
    renderBreakdown($('#by-province'), data.by_province, {});
    const incidents = list(data.incidents);
    const unique = (values) => [...new Set(values.filter(Boolean))].sort();
    fillSelect($('#f-province'), unique(incidents.map((i) => i.province || 'Unknown')), {});
    fillSelect($('#f-branch'), unique(incidents.map((i) => i.branch)), BRANCHES);
    fillSelect($('#f-status'), unique(incidents.map((i) => i.status)), STATUSES);
    renderLog();
    renderReview(data);
    renderCharts();
    openFromHash();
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
      $('#updated').textContent = '';
      const box = $('#error');
      box.replaceChildren(el('span', { text: `The data could not be loaded (${error.message}). No figures are shown. ` }),
        el('button', { type: 'button', text: 'Try again', onclick: () => location.reload() }));
      box.hidden = false;
    }
  }

  for (const id of ['#f-q', '#f-province', '#f-branch', '#f-status']) {
    $(id).addEventListener('input', () => { state.limit = PAGE; renderLog(); });
  }
  $('#day-chip button').addEventListener('click', () => { state.day = ''; renderLog(); });
  $('#more').addEventListener('click', () => { state.limit += PAGE; renderLog(); });
  for (const b of document.querySelectorAll('[data-range]')) {
    b.addEventListener('click', () => { state.range = Number(b.dataset.range); renderCharts(); });
  }
  let lastWidth = window.innerWidth;
  window.addEventListener('resize', () => {
    if (state.data && window.innerWidth !== lastWidth) { lastWidth = window.innerWidth; renderCharts(); }
  });
  window.addEventListener('scroll', hideTip, { passive: true });
  window.addEventListener('hashchange', openFromHash);
  load();
})();
