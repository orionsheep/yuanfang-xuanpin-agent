// 右栏「结果」：这次调研往选品表里填了哪些行。写到一半也能画，一行行长出来。

import { h, icon } from './dom.js';
import { host } from './format.js';
import { mark, scoreBox } from './row.js';
import { filledRows } from './store.js';
import { actions, ui } from './ui.js';

const TONE = { 有: 'yes', 线索: 'hint', 没查到: 'none' };

function credential(c) {
  const about = [c.holder, c.year && `${c.year} 年`].filter(Boolean).join(' · ');
  return h('li', { class: TONE[c.status] || 'hint' },
    h('span', { class: 'fl-type' }, c.type),
    h('div', null, h('b', null, c.status === '没查到' && !c.name ? '查过，没有' : c.name || c.note || '…'), about && h('small', null, about),
      c.name && c.note && h('small', null, c.note),
      c.url && /^https?:\/\//.test(c.url) && h('a', { href: c.url, target: '_blank', rel: 'noopener noreferrer' }, host(c.url), icon('out', 11))),
    c.status === '线索' && h('span', { class: 'tag todo', title: '没有来源网址、只是沾边，或者供应商自己说的' }, '线索'));
}

/** 先说满足的，再说线索，没有的并成一句。 */
function credentials(all) {
  const none = all.filter((c) => c.status === '没查到');
  const rest = all.filter((c) => c.status !== '没查到').sort((a, b) => (a.status === '线索') - (b.status === '线索'));
  return [rest.length > 0 && h('ul', { class: 'fl-facts' }, rest.map(credential)),
    none.length > 0 && h('p', { class: 'muted' }, `查过没有：${[...new Set(none.map((c) => c.type))].join('、')}`)];
}

function rowView(r, draft) {
  const conds = (ui.meta && ui.meta.conditions) || [];
  const taste = r.taste || {};
  const flavor = [taste.style, taste.texture].filter(Boolean).join('；');
  return h('section', { class: 'fl' },
    h('header', null,
      h('div', null, h('h3', null, r.name || (r.id && draft ? `表里的 ${r.id}` : '…')), h('p', null, [r.origin, r.season].filter(Boolean).join(' · '))),
      r.score !== undefined && scoreBox(r)),
    r.checks && h('div', { class: 'fl-marks' }, conds.map((c) => h('span', null, mark(c, { status: r.checks[c.key] || 'todo', facts: [] }), h('small', null, c.short.replace(' ', ''))))),
    credentials(r.credentials || []),
    flavor && h('p', null, h('b', null, '口味　'), flavor), r.points && h('p', null, h('b', null, '看点　'), r.points), r.risk && h('p', null, h('b', null, '风险　'), r.risk),
    !draft && h('button', { class: 'more', type: 'button', onclick: () => actions.showRow(r.id) }, '在选品表里打开'));
}

export function resultView(fills) {
  const rows = filledRows(fills).sort((a, b) => (b.score || 0) - (a.score || 0));
  const fresh = rows.filter((r) => r.new).length;
  const failed = (fills[fills.length - 1].failed || []);
  return h('article', { class: 'fills', 'aria-label': '填进选品表的内容' },
    h('div', { class: 'fl-top' }, h('p', { class: 'kicker' }, `填进选品表 ${rows.length} 行`),
      h('p', { class: 'muted' }, [fresh && `新增 ${fresh} 行`, rows.length > fresh && `给 ${rows.length - fresh} 行补了背书`].filter(Boolean).join('，'), '。都标着「待核对」，核对过才算数。')),
    rows.map((r) => rowView(r, false)),
    failed.length > 0 && h('section', { class: 'fl' }, h('p', { class: 'sub' }, `${failed.length} 行没存进去`), h('ul', null, failed.map((f) => h('li', null, `${f.name || '没写名字'}：${f.error}`)))));
}

/** 正在写的那几行。chars 是已经写了多少字。 */
export function resultDraft(args, chars) {
  const rows = Array.isArray(args.rows) ? args.rows.filter((r) => r && typeof r === 'object') : [];
  return [h('p', { class: 'writing', role: 'status' }, icon('save_rows', 15), `正在填选品表，写到第 ${rows.length || 1} 行，已写 ${chars} 字`),
    h('article', { class: 'fills' }, rows.map((r) => rowView({ ...r, credentials: (Array.isArray(r.credentials) ? r.credentials : []).filter((c) => c && c.type) }, true)),
      h('section', { class: 'fl' }, h('div', { class: 'ghost' }), h('div', { class: 'ghost' })))];
}
