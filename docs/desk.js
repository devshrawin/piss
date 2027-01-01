import { $, el, state, list, str, num, has, fmt, label, words, plural, plain, formatTime, formatDate, extLink, hashLink, place } from './util.js';
import { filterBy, overrideText } from './incidents.js';

const PAGE = 20;
const FEED = 6;
const TYPES = { claim: 'Unverified claim', ambiguous: 'Unclear', unmatched: 'Unmatched', disputed: 'Disputed figure', override_problem: 'Correction not applied' };
const view = { review: PAGE, changes: PAGE };

function showReview(types) {
  $('#review-type').value = types;
  view.review = PAGE;
  renderQueue();
  $('#h-queue').scrollIntoView();
  $('#review-type').focus({ preventScroll: true });
}

function renderCounts(data) {
  const review = list(data.review);
  const of = (...types) => review.filter((r) => types.includes(r.type)).length;
  const ignored = data.ignored || {};
  const counts = [
    ['Pending incidents', num(data.totals.pending_incidents), 'Awaiting corroboration; not in the total', () => filterBy({ status: 'pending' })],
    ['Unverified claims', of('claim'), 'Figures only from militants or foreign governments', () => showReview('claim')],
    ['Unclear or unmatched reports', of('ambiguous', 'unmatched'), 'Could not be safely read or matched', () => showReview('unclear')],
    ['Ignored as recap or opinion', num(ignored.recap) + num(ignored.opinion), 'Summaries, anniversaries, editorials', null],
  ];
  $('#counts').replaceChildren(...counts.map(([name, value, note, action]) => el('li', {},
    el('span', { class: 'n mono', text: fmt(value) }), el('span', { class: 'name', text: name }), el('span', { class: 'note', text: note }),
    action ? el('button', { type: 'button', class: 'linklike', text: 'View', 'aria-label': `View ${name.toLowerCase()}`, onclick: action }) : null)));
}

function renderRuns(data) {
  const runs = [...list(data.runs)].sort((a, b) => str(b.at).localeCompare(str(a.at)));
  const item = (r) => {
    const failed = list(r.failed_sources);
    return el('li', { class: r.ok ? '' : 'failed' },
      el('time', { class: 'mono', text: formatTime(r.at) }),
      el('span', { text: r.ok
        ? `Sweep completed: ${plural(r.fetched, 'article')} fetched, ${plural(r.new_reports, 'new report')}.`
        : `Sweep failed: ${plural(r.fetched, 'article')} fetched, ${plural(r.new_reports, 'new report')}.` }),
      el('span', { class: 'note', text: failed.length ? `Failed sources: ${failed.join(', ')}` : 'No source failures.' }));
  };
  $('#runs').replaceChildren(...(runs.length ? runs.slice(0, FEED).map(item) : [el('li', { class: 'muted', text: 'No sweeps recorded.' })]));
  $('#older-runs').hidden = runs.length <= FEED;
  $('#older-runs ol').replaceChildren(...runs.slice(FEED).map(item));
}

function renderQueue() {
  const type = $('#review-type').value;
  const wanted = type === 'unclear' ? ['ambiguous', 'unmatched'] : type ? [type] : null;
  const all = list(state.data.review);
  const items = wanted ? all.filter((r) => wanted.includes(r.type)) : all;
  $('#review-count').textContent = !all.length ? '' : `Showing ${fmt(Math.min(items.length, view.review))} of ${plural(items.length, 'item')}.`;
  $('#review-list').replaceChildren(...(items.length ? items.slice(0, view.review).map((r) => el('li', {},
    el('span', { class: 'kind', text: label(TYPES, r.type) }),
    el('div', {},
      r.url ? extLink(r.url, str(r.title) || 'Untitled report') : el('span', { text: str(r.title) }),
      el('div', { class: 'why', text: plain(r.why) }),
      el('div', { class: 'byline' },
        [str(r.publisher), r.published ? `Published ${formatTime(r.published)}` : ''].filter(Boolean).join(' \u00b7 '),
        r.report_id ? [' \u00b7 report ', el('code', { text: str(r.report_id) })] : null,
        r.incident_id ? [' \u00b7 incident ', hashLink(r.incident_id, str(r.incident_id))] : null))))
    : [el('li', { class: 'empty', text: all.length ? 'Nothing of this type is waiting.' : 'Nothing is waiting for review.' })]));
  $('#review-more').hidden = items.length <= view.review;
}

function changes(data) {
  const found = [];
  const seen = new Set();
  for (const i of list(data.incidents)) {
    for (const h of list(i.history)) {
      if (has(h.from)) found.push({ at: h.at, i, text: `Toll changed from ${fmt(h.from)} to ${fmt(h.to)}. ${plain(h.why)}`, kind: 'Revised' });
    }
    for (const o of list(i.overrides)) {
      const key = JSON.stringify([o.action, o.id, o.value, o.reason, o.at]);
      if (!seen.has(key)) { seen.add(key); found.push({ at: o.at, i, text: overrideText(o), kind: 'Manual' }); }
    }
  }
  return found.sort((a, b) => str(b.at).localeCompare(str(a.at)));
}

function renderChanges() {
  const items = changes(state.data);
  $('#changes').replaceChildren(...(items.length ? items.slice(0, view.changes).map((c) => el('li', {},
    el('span', { class: 'kind', text: c.kind }),
    el('div', {}, el('div', { text: c.text }),
      el('div', { class: 'byline' }, c.at ? `${formatTime(c.at)} \u00b7 ` : '', `${place(c.i)}, ${formatDate(c.i.date)} \u00b7 `, hashLink(c.i.id, str(c.i.id))))))
    : [el('li', { class: 'empty', text: 'No corrected figures yet: no toll has changed since it was first recorded, and no manual correction has been made.' })]));
  $('#changes-more').hidden = items.length <= view.changes;
}

export function renderDesk(data) {
  renderCounts(data);
  renderRuns(data);
  const present = [...new Set(list(data.review).map((r) => str(r.type)))].sort();
  $('#review-type').append(
    el('option', { value: 'unclear', text: 'Unclear or unmatched' }),
    ...present.map((t) => el('option', { value: t, text: label(TYPES, t) || words(t) })));
  $('#review-type').addEventListener('change', () => { view.review = PAGE; renderQueue(); });
  $('#review-more').addEventListener('click', () => { view.review += PAGE; renderQueue(); });
  $('#changes-more').addEventListener('click', () => { view.changes += PAGE; renderChanges(); });
  renderQueue();
  renderChanges();
}
