import { $, el, state, list, str, num, has, fmt, label, words, plural, plain, formatTime, formatDate, hashLink, dayLink, place } from './util.js?v=da0d7598';
import { filterBy, overrideText } from './incidents.js?v=da0d7598';
import { article } from './article.js?v=da0d7598';

const PAGE = 5;
const STEP = 20;
const FEED = 4;
const TYPES = { claim: 'Attributed claim', ambiguous: 'Unclear', unmatched: 'Unmatched', disputed: 'Figures differ', override_problem: 'Correction not applied' };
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
    ['Attributed claims, not counted', of('claim'), 'Figures only from militants or foreign governments', () => showReview('claim')],
    ['Unclear or unmatched articles', of('ambiguous', 'unmatched'), 'Could not be read or matched reliably', () => showReview('unclear')],
    ['Ignored as recap or opinion', num(ignored.recap) + num(ignored.opinion), 'Summaries, anniversaries, editorials', null],
  ];
  $('#counts').replaceChildren(...counts.map(([name, value, note, action]) => el('li', {},
    el('span', { class: 'n mono', text: fmt(value) }), el('span', { class: 'name', text: name }), el('span', { class: 'note', text: note }),
    action ? el('button', { type: 'button', class: 'linklike', text: 'View', 'aria-label': `View ${name.toLowerCase()}`, onclick: action }) : null)));
}

/** Outlet names only; the pipeline records each failure as "Name: address (error)". */
function sourceNames(failed) {
  return [...new Set(failed.map((f) => str(f).split(': http')[0]))].join(', ');
}

function runText(r) {
  const counts = has(r.fetched) ? `${plural(r.fetched, 'article')} checked, ${fmt(r.new_reports)} added.` : '';
  if (r.ok) return `Update completed: ${counts || 'done.'}`;
  const reason = str(r.reason).trim().replace(/[.\s]+$/, '');
  return `Update did not complete${reason ? `: ${reason}` : ''}.${counts ? ` ${counts}` : ''}`;
}

function renderRuns(data) {
  const runs = [...list(data.runs)].sort((a, b) => str(b.at).localeCompare(str(a.at)));
  const item = (r) => {
    const failed = list(r.failed_sources);
    return el('li', { class: r.ok ? '' : 'failed' },
      el('time', { class: 'mono', text: formatTime(r.at) }),
      el('span', { text: runText(r) }),
      el('span', { class: 'note', text: failed.length ? `${plural(failed.length, 'source request')} unavailable: ${sourceNames(failed)}` : r.ok ? 'All sources responded.' : '' }));
  };
  $('#runs').replaceChildren(...(runs.length ? runs.slice(0, FEED).map(item) : [el('li', { class: 'muted', text: 'No updates recorded.' })]));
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
    article(r, [
      el('div', { class: 'why-line', text: plain(r.why) }),
      r.report_id || r.incident_id ? el('div', { class: 'byline' },
        r.report_id ? ['Article ID ', el('code', { text: str(r.report_id) })] : null,
        r.report_id && r.incident_id ? ' \u00b7 ' : '',
        r.incident_id ? hashLink(r.incident_id, 'View incident', 'standalone') : null) : null,
    ])))
    : [el('li', { class: 'empty', text: all.length ? 'Nothing of this type is waiting.' : 'Nothing is waiting for review.' })]));
  $('#review-more').hidden = items.length <= view.review;
}

function changes(data) {
  const found = [];
  const seen = new Set();
  for (const i of list(data.incidents)) {
    for (const h of list(i.history)) {
      if (has(h.from)) found.push({ at: h.at, i, text: `Count revised from ${fmt(h.from)} to ${fmt(h.to)}. ${plain(h.why)}`, kind: 'Revised' });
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
      el('div', { class: 'byline' }, c.at ? `${formatTime(c.at)} \u00b7 ` : '', `${place(c.i)}, `, dayLink(c.i.date, formatDate(c.i.date), 'standalone'), ' \u00b7 ', hashLink(c.i.id, 'View incident', 'standalone')))))
    : [el('li', { class: 'empty', text: 'No counts have been revised or corrected.' })]));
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
  $('#review-more').addEventListener('click', () => { view.review += STEP; renderQueue(); });
  $('#changes-more').addEventListener('click', () => { view.changes += STEP; renderChanges(); });
  renderQueue();
  renderChanges();
}
