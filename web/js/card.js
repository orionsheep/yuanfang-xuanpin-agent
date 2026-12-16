// 品类卡：调研的交付物。写到一半的卡片也能画（缺的部分留空位）。

import { h, icon } from './dom.js';
import { dateLabel, splitVariety } from './format.js';
import { actions, ui } from './ui.js';

const MAX_LINES_TEXT = 110;   // 比这长的段落先收起来
const MAX_ITEMS = 4;

const list = (v) => (Array.isArray(v) ? v.filter((x) => x !== null && x !== undefined && x !== '') : v ? [v] : []);

function moreButton(closedText, onToggle) {
  let open = false;
  const btn = h('button', { class: 'more', type: 'button', 'aria-expanded': 'false', onclick: () => {
    open = !open;
    btn.textContent = open ? '收起' : closedText;
    btn.setAttribute('aria-expanded', String(open));
    onToggle(open);
  } }, closedText);
  return btn;
}

/** 长段落先显示几行。 */
function para(text, cls = '') {
  const el = h('p', { class: cls }, text);
  if (String(text).length <= MAX_LINES_TEXT) return el;
  el.classList.add('clamp');
  return [el, moreButton('展开全文', (open) => el.classList.toggle('clamp', !open))];
}

/** 长列表先显示前几条。 */
function items(values, cls, render = (v) => v) {
  const rows = values.map((v) => h('li', null, render(v)));
  const extra = rows.slice(MAX_ITEMS);
  if (extra.length < 2) return h('ul', { class: cls }, rows);
  extra.forEach((r) => { r.hidden = true; });
  return [h('ul', { class: cls }, rows), moreButton(`展开其余 ${extra.length} 条`, (open) => extra.forEach((r) => { r.hidden = !open; }))];
}

function field(label, cls, ...body) {
  return h('div', { class: cls }, h('h4', null, label), h('div', null, body));
}

// ---------- 上市窗口 ----------

const month = (n) => ((Number(n) - 1 + 12) % 12) + 1;
const validMonth = (n) => Number.isInteger(n) && n >= 1 && n <= 12;

function seasonBar(m) {
  if (!m || !validMonth(m.listing_month) || !validMonth(m.delisting_month)) return null;
  const first = month(m.listing_month - 1);            // 从上市前一个月画起
  const axis = Array.from({ length: 12 }, (_, i) => month(first + i));
  const last = axis.indexOf(m.delisting_month);
  const peaks = new Set(list(m.peak_months));
  const today = new Date(`${ui.meta ? ui.meta.today : new Date().toISOString().slice(0, 10)}T00:00:00`);
  const nowMonth = today.getMonth() + 1;
  const days = new Date(today.getFullYear(), nowMonth, 0).getDate();
  const at = (axis.indexOf(nowMonth) + (today.getDate() - 0.5) / days) / 12;
  const key = (cls, text) => h('span', { class: cls }, h('i'), text);
  return h('div', { class: 'season', role: 'img', 'aria-label': `${m.listing_month} 月上市，${m.delisting_month} 月下市，盛产期 ${[...peaks].join('、')} 月，现在是 ${nowMonth} 月` },
    h('div', { class: 'season-bar' },
      axis.map((n, i) => h('i', { class: i >= 1 && i <= last ? (peaks.has(n) ? 'peak' : 'on') : '' })),
      h('b', { class: 'season-now', style: { left: `${at * 100}%` } })),
    h('div', { class: 'season-months' }, axis.map((n) => h('span', { class: n === nowMonth ? 'now' : '' }, n))),
    h('div', { class: 'season-key' }, key('peak', '盛产'), key('', '在售'), key('today', '今天')));
}

function season(sw) {
  const rows = [['上市', sw.listing], ['盛产', sw.peak], ['下市', sw.delisting]].filter(([, v]) => v);
  return [
    seasonBar(sw.months),
    h('dl', { class: 'when' }, rows.map(([k, v]) => [h('dt', null, k), h('dd', null, v)])),
    sw.this_year && [h('p', { class: 'sub' }, '今年'), para(sw.this_year)],
  ];
}

// ---------- 其他字段 ----------

function origin(o) {
  const gi = String(o.gi_certification || '');
  const none = !gi || /^(无|没有|未查到|暂无)/.test(gi);
  return h('div', { class: 'origin' }, h('p', { class: 'lead' }, o.region),
    gi && h('p', { class: `gi${none ? ' none' : ''}` }, none && /^无$/.test(gi) ? '' : gi),
    o.notes && para(o.notes, 'muted'));
}

/** 推荐指数色块：4 分以上朱红，3 分金色，再低是白底。 */
export function scoreTile(value, cls = '') {
  const n = Number(value) || 0;
  return h('div', { class: `score ${n >= 4 ? 'high' : n === 3 ? 'mid' : ''} ${cls}` }, h('b', null, n, h('small', null, '/5')), h('span', null, '推荐指数'));
}

const MOOD = { 好: 'good', 中: 'fair', 差: 'poor' };

const ghost = () => [h('div', { class: 'ghost' }), h('div', { class: 'ghost' })];

/** meta：{ts, paths, feishu, draft} */
export function cardView(card, meta = {}) {
  const rec = card.recommendation || {};
  const rep = card.reputation || {};
  const [name, alias] = splitVariety(card.variety);
  const sources = list(card.sources).filter((s) => s.url);
  const { draft } = meta;
  const facts = [];
  const add = (label, has, body, cls = '') => { if (has) facts.push(field(label, cls, body())); };

  add('建议', rec.reason, () => [para(rec.reason), rec.suggested_action && [h('p', { class: 'sub' }, '下一步'), para(rec.suggested_action)]]);
  add('窗口', card.season_window, () => season(card.season_window));
  add('产区', list(card.origins).length, () => list(card.origins).map(origin));
  add('口味', list(card.taste_profile).length, () => h('div', { class: 'tags' }, list(card.taste_profile).map((t) => h('span', null, t))));
  add('口碑', rep.overall, () => [
    h('p', { class: `mood ${MOOD[rep.overall] || ''}` }, rep.overall),
    list(rep.positives).length > 0 && items(list(rep.positives), 'plus'),
    list(rep.negatives).length > 0 && h('div', { class: 'minus-wrap' }, items(list(rep.negatives), 'minus')),
    rep.jzh_users && [h('p', { class: 'sub' }, '江浙沪用户'), para(rep.jzh_users)],
  ]);
  add('行情', card.price_reference, () => para(card.price_reference));
  add('故事', card.culture_story, () => para(card.culture_story));
  add('风险', list(card.risks).length, () => items(list(card.risks), 'dash'));
  add('待核实', list(card.to_verify).length, () => [h('p', { class: 'verify-head' }, `${list(card.to_verify).length} 项需要人工确认`), items(list(card.to_verify), '')], 'verify');
  add('来源', sources.length, () => [
    h('ul', { class: 'hits' }, sources.slice(0, 3).map((s) => h('li', null, h('a', { href: s.url, target: '_blank', rel: 'noopener noreferrer' }, s.title || s.url)))),
    !draft && h('button', { class: 'more', type: 'button', onclick: () => actions.setTab('sources') }, `看全部 ${sources.length} 条`),
  ]);
  if (draft) facts.push(field('', 'pending', ghost()));

  const feishu = meta.feishu && { pushed: '已写入飞书「待确认」表', skipped: '飞书未配置，只存在本地', failed: '写入飞书失败' }[meta.feishu.status];
  return h('article', { class: 'card', 'aria-label': `品类卡：${card.variety || ''}` },
    h('header', { class: 'card-head' },
      h('div', { class: 'card-kind' }, h('span', { class: 'kicker' }, ['品类卡', card.category].filter(Boolean).join(' · ')), meta.ts && dateLabel(meta.ts)),
      h('div', { class: 'card-name' }, h('h3', null, name || '…'), alias && h('p', { class: 'card-alias' }, alias)),
      rec.score ? scoreTile(rec.score) : null),
    h('div', { class: 'facts' }, facts),
    !draft && h('footer', { class: 'card-foot' }, meta.paths && meta.paths.markdown && h('code', null, meta.paths.markdown), feishu && h('span', null, feishu)));
}

export function writingRow(chars) {
  return h('p', { class: 'writing', role: 'status' }, icon('save_card', 15), `正在撰写，已写 ${chars} 字`);
}
