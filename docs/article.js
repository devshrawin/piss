// The one way an article is shown, wherever it is listed.
import { el, state, str, fmt, plural, formatTime, safeUrl } from './util.js';

export const FIRST = 5;
export const RULES = {
  seed: 'First report; it started this incident',
  district: 'Same district and a nearby date',
  province: 'Same province and a nearby date',
  figure_only: 'Matched on figure and date; no location to narrow it',
  combined_total: 'A combined total that includes this incident',
  late_match: 'Held at first, matched once more was known',
  manual: 'Attached by a manual correction',
};
const ICON_PATH = /^icons\/[A-Za-z0-9_-][A-Za-z0-9._-]*\.(png|svg|ico|webp|jpe?g|gif)$/i;

function initials(name) {
  const parts = str(name).replace(/^the\s+/i, '').match(/[\p{L}\p{N}]+/gu) || [];
  if (!parts.length) return '?';
  const first = [...parts[0]][0];
  // two letters only for Latin names: joined scripts would run them together
  return (/\p{Script=Latin}/u.test(first) && parts[1] ? first + [...parts[1]][0] : first).toUpperCase();
}

function logo(publisher) {
  const tile = () => el('span', { class: 'logo tile', 'aria-hidden': 'true', text: initials(publisher) });
  const all = state.data?.publishers;
  const icon = all && Object.hasOwn(all, publisher) ? str(all[publisher]?.icon) : '';
  if (!ICON_PATH.test(icon)) return tile();
  const img = el('img', { class: 'logo', alt: '', width: 20, height: 20, loading: 'lazy', decoding: 'async', src: icon });
  img.addEventListener('error', () => img.replaceWith(tile()));
  return img;
}

function destination(a) {
  const href = safeUrl(a.url);
  if (!href) return null;
  const host = new URL(href).hostname.replace(/^www\./, '');
  return { href, shown: a.via_google === true || host === 'news.google.com' ? 'via Google News' : host };
}

/** a: {title, publisher, url, via_google, published}; decision: nodes shown under the title. */
export function article(a, decision) {
  const to = destination(a);
  const title = str(a.title) || 'Untitled report';
  const publisher = str(a.publisher);
  return el('div', { class: 'art' },
    logo(publisher),
    el('div', { class: 'art-body' },
      el('div', { class: 'art-meta' },
        el('bdi', { class: 'outlet', text: publisher || 'Publisher not recorded' }),
        a.published ? el('span', { class: 'art-time', text: formatTime(a.published) }) : null),
      to ? el('a', { class: 'art-title', dir: 'auto', href: to.href, target: '_blank', rel: 'noopener noreferrer', text: title })
        : el('span', { class: 'art-title', dir: 'auto', text: title }),
      el('div', { class: 'art-domain mono', text: to ? to.shown : 'no valid link' }),
      decision ? el('div', { class: 'art-decision' }, decision) : null));
}

/** Publisher names, each isolated so that right-to-left names cannot reorder the line. */
export const names = (values) => values.flatMap((n, k) => [k ? ', ' : '', el('bdi', { text: str(n) })]);

/** A list that shows the first five items and offers the rest. */
export function firstFew(items, what, cls = 'sources', tag = 'ul') {
  const ul = el(tag, { class: cls }, items.slice(0, FIRST));
  if (items.length <= FIRST) return ul;
  const more = el('button', { type: 'button', class: 'button show-all', text: `Show all ${fmt(items.length)} ${what}`, onclick: () => {
    const next = items[FIRST];
    ul.append(...items.slice(FIRST));
    more.remove();
    const target = next.querySelector('a, summary') || next;
    if (target === next) next.tabIndex = -1;
    target.focus();
  } });
  return [ul, more];
}

export function copyButton(hash, what) {
  const url = `${location.href.split('#')[0]}#${encodeURIComponent(hash)}`;
  const said = el('span', { class: 'copied small', role: 'status' });
  const field = el('input', { class: 'permalink mono', readonly: true, value: url, 'aria-label': `Permanent link to this ${what}`, hidden: true });
  const button = el('button', { type: 'button', class: 'button copy', text: 'Copy link', onclick: async () => {
    try {
      await navigator.clipboard.writeText(url);
      said.textContent = 'Link copied.';
    } catch {
      field.hidden = false;
      field.select();
      said.textContent = 'Copy the selected link.';
    }
  } });
  return [button, said, field];
}

export const figureText = (toll) => (toll === null || toll === undefined || toll === '' ? 'no figure' : `states ${plural(toll, 'death')}`);
