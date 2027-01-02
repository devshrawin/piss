import { $, el, state, list, str, num, has, fmt, label, words, plural, plain, formatTime, formatDate, hashLink, dayLink, place, addIcons, issueLink, fetchJson } from './util.js?v=85d311e7';
import { filterBy, overrideText } from './incidents.js?v=85d311e7';
import { article } from './article.js?v=85d311e7';

const PAGE = 5;
const STEP = 20;
const FEED = 4;
const TYPES = { claim: 'Attributed claim', ambiguous: 'Unclear', unmatched: 'Unmatched', disputed: 'Figures differ', override_problem: 'Correction not applied' };
const view = { review: PAGE, changes: PAGE };
let desk = null; // review.json, loaded as the section comes near
let loading = null;

async function showReview(types) {
  await loadDesk();
  $('#review-type').value = types;
  view.review = PAGE;
  renderQueue();
  $('#h-queue').scrollIntoView();
  $('#review-type').focus({ preventScroll: true });
}

function renderCounts(data) {
  const of = (...types) => types.reduce((sum, t) => sum + num(data.review_counts?.[t]), 0);
  const ignored = data.ignored || {};
  const counts = [
    ['Pending incidents', num(data.totals.pending_incidents) + num(data.earlier?.pending_incidents), 'Awaiting corroboration; not in any total', () => filterBy({ status: 'pending' })],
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
  if (r.backfill) return `Past news collected, ${formatDate(r.since)} to ${formatDate(r.until)}: ${counts}`;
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
  if (!desk) return;
  const all = list(desk.review);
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

function renderChanges() {
  if (!desk) return;
  const byId = new Map(list(state.data.incidents).map((i) => [i.id, i]));
  const items = list(desk.changes).filter((c) => byId.has(c.incident_id));
  const text = (c) => (c.kind === 'Manual' ? overrideText(c) : `Count revised from ${fmt(c.from)} to ${fmt(c.to)}. ${plain(c.why)}`);
  $('#changes').replaceChildren(...(items.length ? items.slice(0, view.changes).map((c) => {
    const i = byId.get(c.incident_id);
    return el('li', {},
      el('span', { class: 'kind', text: c.kind }),
      el('div', {}, el('div', {}, text(c), issueLink(c)),
        el('div', { class: 'byline' }, c.at ? `${formatTime(c.at)} \u00b7 ` : '', `${place(i)}, `, dayLink(i.date, formatDate(i.date), 'standalone'), ' \u00b7 ', hashLink(i.id, 'View incident', 'standalone'))));
  })
    : [el('li', { class: 'empty', text: 'No counts have been revised or corrected.' })]));
  $('#changes-more').hidden = items.length <= view.changes;
}

/** Fetch the review queue and revisions once; a failure leaves a way to try again. */
export function loadDesk() {
  if (desk) return Promise.resolve();
  loading ||= fetchJson('review.json').then((file) => {
    desk = file;
    addIcons(file.publishers);
    const present = [...new Set(list(desk.review).map((r) => str(r.type)))].sort();
    $('#review-type').append(
      el('option', { value: 'unclear', text: 'Unclear or unmatched' }),
      ...present.map((t) => el('option', { value: t, text: label(TYPES, t) || words(t) })));
    renderQueue();
    renderChanges();
  }).catch((error) => {
    console.warn('The review queue could not be loaded:', error);
    loading = null;
    for (const id of ['#review-list', '#changes']) {
      $(id).replaceChildren(el('li', { class: 'empty' }, 'Could not be loaded. ',
        el('button', { type: 'button', class: 'button', text: 'Try again', onclick: loadDesk })));
    }
  });
  return loading;
}

export function renderDesk(data) {
  renderCounts(data);
  renderRuns(data);
  for (const id of ['#review-list', '#changes']) $(id).replaceChildren(el('li', { class: 'empty', text: 'Loading\u2026' }));
  $('#review-type').addEventListener('change', () => { view.review = PAGE; renderQueue(); });
  $('#review-more').addEventListener('click', () => { view.review += STEP; renderQueue(); });
  $('#changes-more').addEventListener('click', () => { view.changes += STEP; renderChanges(); });
  const near = new IntersectionObserver((entries) => {
    if (entries.some((e) => e.isIntersecting)) { near.disconnect(); loadDesk(); }
  }, { rootMargin: '600px 0px' });
  near.observe($('#research'));
  window.addEventListener('beforeprint', loadDesk);
}
