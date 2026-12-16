// 今日巡检：欢迎页上的提醒列表和商品窗口日历。数据来自 /api/patrol（规则算出来的，不用模型）。

import { h, icon } from './dom.js';
import { api } from './session.js';
import { actions, invalidate, ui } from './ui.js';

const TONE = { warn: ['warn', '要注意'], good: ['check', '机会'], info: ['bell', '提前准备'] };
const SHOWN = 6;

export async function loadPatrol() {
  try {
    const data = await api('/api/patrol');
    Object.assign(ui, { patrol: data.patrol, patrolInfo: data });
  } catch { /* 巡检是附加的：拿不到就不显示 */ }
  invalidate();
}

async function runPatrol() {
  ui.patrolBusy = true;
  invalidate();
  try {
    const data = await api('/api/patrol/run', {});
    Object.assign(ui, { patrol: data.patrol, patrolInfo: data });
  } catch (err) {
    if (!err.quiet) ui.error = err.message;
  } finally {
    ui.patrolBusy = false;
    invalidate();
  }
}

export const patrolVersion = () => `${ui.patrol ? ui.patrol.ran_at : ''}|${ui.patrolBusy}|${ui.patrolAll}`;

function metaText(p, info) {
  const parts = [`${p.date === (ui.meta && ui.meta.today) ? '今天' : p.date} ${p.ran_at.slice(11, 16)} 巡检`,
    `盯着 ${p.watched} 个品`, `${p.reminders.length} 条提醒`];
  parts.push(info && info.at ? `每天 ${info.at} 自动跑` : '没开定时');
  return parts.join(' · ');
}

function reminderRow(r) {
  const [name, tag] = TONE[r.tone] || TONE.info;
  return h('li', { class: `pr ${r.tone}` },
    h('span', { class: 'pr-icon', title: tag, 'aria-label': tag }, icon(name, 15)),
    h('div', { class: 'pr-main' },
      h('b', null, r.title),
      h('p', null, r.body),
      r.evidence.length > 0 && h('small', null, r.evidence.join(' · '))),
    h('button', { class: 'pr-go', type: 'button', title: `把这个问题填进输入框：${r.action.prompt}`, onclick: () => actions.fillPrompt(r.action.prompt) },
      r.action.label, ' →'));
}

const pct = (n) => `${(n * 100).toFixed(2)}%`;
const day = (iso) => new Date(`${iso}T00:00:00`);

function windowCalendar(p) {
  const today = day(p.date);
  const from = new Date(today.getFullYear(), today.getMonth(), 1);
  const to = new Date(today.getFullYear(), today.getMonth() + 6, 1);
  const span = to - from;
  const x = (d) => Math.min(1, Math.max(0, (d - from) / span));
  const bar = (a, b, cls) => {
    const left = x(day(a));
    const right = x(new Date(day(b).getTime() + 864e5));
    return right > left && h('i', { class: cls, style: { left: pct(left), width: pct(right - left) } });
  };
  const months = Array.from({ length: 6 }, (_, i) => new Date(from.getFullYear(), from.getMonth() + i, 1));
  const ticks = () => months.slice(1).map((m) => h('i', { class: 'wc-tick', style: { left: pct(x(m)) } }));
  const now = pct(x(new Date(today.getTime() + 432e5)));
  const key = (cls, text) => h('span', { class: cls }, h('i'), text);
  return h('div', { class: 'wincal' },
    h('div', { class: 'wc-title' }, '商品窗口（未来半年）',
      h('span', { class: 'season-key' }, key('peak', '盛产'), key('', '在售'), key('today', '今天'))),
    p.items.map((it) => h('div', { class: `wc-row ${it.status}` },
      h('span', { class: 'wc-name', title: `${it.origin} · ${it.label}` }, it.name, h('small', null, it.label)),
      h('div', { class: 'wc-track', role: 'img', 'aria-label': `${it.name}：${it.start} 上市，${it.end} 下市${it.peak ? `，${it.peak[0]} 到 ${it.peak[1]} 盛产` : ''}，现在${it.label}` },
        bar(it.start, it.end, 'on'), it.peak && bar(it.peak[0], it.peak[1], 'peak'), ticks(), h('b', { class: 'wc-now', style: { left: now } })))),
    h('div', { class: 'wc-row wc-axis', 'aria-hidden': 'true' }, h('span'),
      h('div', { class: 'wc-months' }, months.map((m) => h('span', { style: { left: pct(x(m)) } }, `${m.getMonth() + 1} 月`)))));
}

export function patrolBox() {
  const p = ui.patrol;
  const head = h('div', { class: 'patrol-head' },
    h('h3', null, icon('bell', 16), '今日巡检'),
    h('span', { class: 'patrol-meta' }, p ? metaText(p, ui.patrolInfo) : '还没巡检过'),
    h('button', { class: 'patrol-run', type: 'button', disabled: ui.patrolBusy, onclick: runPatrol },
      icon('replay', 14), ui.patrolBusy ? '巡检中…' : '重新巡检'));
  if (!p) {
    return h('section', { class: 'patrol', 'aria-label': '今日巡检' }, head,
      h('p', { class: 'patrol-note' }, '每天按商品清单算上下市、返场、盛产、节日和产区天气，规则算的，不花模型的钱。点「重新巡检」跑一次。'));
  }
  const all = p.reminders;
  const list = ui.patrolAll ? all : all.slice(0, SHOWN);
  return h('section', { class: 'patrol', 'aria-label': '今日巡检' }, head,
    ui.meta && p.date !== ui.meta.today && h('p', { class: 'patrol-note stale' }, `这是 ${p.date} 的结果，今天的还没跑。`),
    all.length ? h('ul', { class: 'patrol-list' }, list.map(reminderRow)) : h('p', { class: 'patrol-note' }, '今天没有要提醒的。'),
    all.length > SHOWN && h('button', { class: 'patrol-more', type: 'button', onclick: () => { ui.patrolAll = !ui.patrolAll; invalidate(); } },
      ui.patrolAll ? '收起' : `还有 ${all.length - SHOWN} 条`),
    p.items.length > 0 && windowCalendar(p),
    p.problems.length > 0 && h('p', { class: 'patrol-note' }, p.problems.join('；')));
}
