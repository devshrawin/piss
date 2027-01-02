// The counter and chart shown in other sites' iframes. ?theme=light|dark|auto, size=small|medium|large, days=30|90|all.
const STALE_HOURS = 26;
const params = new URLSearchParams(location.search);
const choice = (name, values) => (values.includes(params.get(name)) ? params.get(name) : values[0]);
document.documentElement.dataset.theme = choice('theme', ['auto', 'light', 'dark']);
document.documentElement.dataset.size = choice('size', ['medium', 'small', 'large']);
const days = choice('days', ['90', '30', 'all']);

const $ = (id) => document.getElementById(id);
const fmt = (n) => Number(n).toLocaleString('en-GB');
const plural = (n, word) => `${fmt(n)} ${Number(n) === 1 ? word : `${word}s`}`;
const day = (iso) => new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', timeZone: 'UTC' }).format(new Date(`${iso}T00:00:00Z`));
const time = (iso) => `${new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', year: 'numeric', hour: '2-digit', minute: '2-digit', timeZone: 'Asia/Karachi' }).format(new Date(iso))} PKT`;

function el(tag, cls, text) {
  const node = document.createElement(tag);
  node.className = cls;
  if (text !== undefined) node.textContent = text;
  return node;
}

function svg(tag, attrs, text) {
  const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
  if (text !== undefined) node.textContent = text;
  return node;
}

function counter(data) {
  const t = data.totals;
  $('body').replaceChildren(
    el('p', 'figure', fmt(t.confirmed)),
    el('p', 'since', `in ${plural(t.incidents, 'incident')} since ${day(data.tracking_start)}`),
    el('p', 'periods', `Last 7 days: ${fmt(t.last_7d)} \u00b7 Last 30 days: ${fmt(t.last_30d)}`));
}

function chart(data) {
  const shown = days === 'all' ? data.daily : data.daily.slice(-Number(days));
  const box = $('body');
  const total = shown.reduce((sum, d) => sum + d[1], 0);
  const draw = () => {
    const width = Math.max(200, box.clientWidth);
    const height = Math.max(40, box.clientHeight);
    const pad = { left: 26, top: 14, bottom: 16 };
    const plot = height - pad.top - pad.bottom;
    const peak = Math.max(1, ...shown.map((d) => d[1]));
    const slot = (width - pad.left) / shown.length;
    const y = (v) => pad.top + plot * (1 - v / peak);
    const node = svg('svg', { viewBox: `0 0 ${width} ${height}`, width, height, role: 'img',
      'aria-label': `Corroborated deaths per day, ${day(shown[0][0])} to ${day(shown.at(-1)[0])}: ${plural(total, 'death')} in all, highest in a day ${fmt(peak)}.` });
    for (const v of [0, peak]) {
      node.append(svg('line', { class: 'grid', x1: pad.left, x2: width, y1: y(v), y2: y(v) }),
        svg('text', { x: pad.left - 5, y: y(v) + 3, 'text-anchor': 'end' }, fmt(v)));
    }
    shown.forEach(([date, value], i) => {
      if (!value) return;
      const bar = svg('rect', { class: 'bar', x: pad.left + slot * i, y: y(value), width: Math.max(1, slot - (slot > 4 ? 2 : 0)), height: y(0) - y(value) });
      bar.append(svg('title', {}, `${day(date)}: ${plural(value, 'death')}`));
      node.append(bar);
    });
    node.append(svg('text', { x: pad.left, y: height - 3 }, day(shown[0][0])),
      svg('text', { x: width, y: height - 3, 'text-anchor': 'end' }, day(shown.at(-1)[0])));
    box.replaceChildren(node);
  };
  $('title').textContent = `Corroborated reported deaths per day \u00b7 ${plural(total, 'death')}${days === 'all' ? '' : ` in ${days} days`}`;
  draw();
  new ResizeObserver(draw).observe(box);
}

async function load() {
  try {
    const response = await fetch('../../summary.json', { cache: 'no-cache', signal: AbortSignal.timeout(15000) });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = await response.json();
    if (!data?.totals || !Array.isArray(data.daily) || !data.daily.length) throw new Error('unexpected format');
    (document.body.dataset.widget === 'chart' ? chart : counter)(data);
    const overdue = data.failed || !data.updated || (Date.now() - Date.parse(data.updated)) / 3600000 > STALE_HOURS;
    $('updated').textContent = data.updated ? `Last updated ${time(data.updated)}${overdue ? ' (may be out of date)' : ''}` : 'No update recorded yet';
  } catch (error) {
    console.warn('Figures could not be loaded:', error);
    $('body').replaceChildren(el('p', 'fail', 'Figures could not be loaded. See the source below.'));
    $('updated').textContent = 'Last update unknown';
  }
}
load();
