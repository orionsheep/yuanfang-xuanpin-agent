// 今日提醒：上下市、返场、最佳赏味、节日、产区天气。数据来自 /api/patrol（按选品表用规则算的，不用模型）。

import { h, icon } from './dom.js';
import { api } from './session.js';
import { actions, invalidate, ui } from './ui.js';

const TONE = { warn: ['warn', '要注意'], good: ['check', '机会'], info: ['bell', '提前准备'] };
const SHOWN = 5;

export async function loadPatrol() {
  try {
    const data = await api('/api/patrol');
    Object.assign(ui, { patrol: data.patrol, patrolInfo: data });
  } catch { /* 提醒是附加的：拿不到就不显示 */ }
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
  return [`${p.date === (ui.meta && ui.meta.today) ? '今天' : p.date} ${p.ran_at.slice(11, 16)} 算的`, `看了选品表 ${p.watched} 行`,
    info && info.at ? `每天 ${info.at} 自动算` : '没开定时'].join(' · ');
}

function reminderRow(r) {
  const [name, tag] = TONE[r.tone] || TONE.info;
  return h('li', { class: `pr ${r.tone}` },
    h('span', { class: 'pr-icon', title: tag, 'aria-label': tag }, icon(name, 15)),
    h('div', { class: 'pr-main' },
      h('b', null, r.title),
      h('p', null, r.body),
      r.evidence.length > 0 && h('small', null, r.evidence.join(' · ')),
      (r.rows || []).length > 0 && h('div', { class: 'pr-rows' }, r.rows.map((x) => h('button', { type: 'button', title: '在选品表里打开这一行', onclick: () => actions.showRow(x.id) }, x.name)))),
    h('button', { class: 'pr-go', type: 'button', title: `把这个问题填进输入框：${r.action.prompt}`, onclick: () => actions.fillPrompt(r.action.prompt) },
      r.action.label, ' →'));
}

export function patrolBox(shown = SHOWN) {
  const p = ui.patrol;
  const head = h('div', { class: 'patrol-head' },
    h('h3', null, icon('bell', 16), '今日提醒'),
    h('span', { class: 'patrol-meta' }, p ? metaText(p, ui.patrolInfo) : '还没算过'),
    h('button', { class: 'patrol-run', type: 'button', disabled: ui.patrolBusy, onclick: runPatrol },
      icon('replay', 14), ui.patrolBusy ? '正在算…' : '重新算'));
  if (!p) {
    return h('section', { class: 'patrol', 'aria-label': '今日提醒' }, head,
      h('p', { class: 'patrol-note' }, '每天按选品表算谁要上市、谁要下市、哪个节日快到了、产区天气有没有风险。用规则算的，不花模型的钱。点「重新算」跑一次。'));
  }
  const all = p.reminders;
  const list = ui.patrolAll ? all : all.slice(0, shown);
  return h('section', { class: 'patrol', 'aria-label': '今日提醒' }, head,
    ui.meta && p.date !== ui.meta.today && h('p', { class: 'patrol-note stale' }, `这是 ${p.date} 的结果，今天的还没算。`),
    all.length ? h('ul', { class: 'patrol-list' }, list.map(reminderRow)) : h('p', { class: 'patrol-note' }, '今天没有要提醒的。'),
    all.length > shown && h('button', { class: 'patrol-more', type: 'button', onclick: () => { ui.patrolAll = !ui.patrolAll; invalidate(); } },
      ui.patrolAll ? '收起' : `还有 ${all.length - shown} 条`),
    p.problems.length > 0 && h('p', { class: 'patrol-note' }, p.problems.join('；')));
}

/** 选品表页顶上的一行：最要紧的两条，点了去看全部。 */
export function patrolLine() {
  const p = ui.patrol;
  if (!p || !p.reminders.length) return [];
  const first = p.reminders.slice(0, 2).map((r) => r.title).join('；');
  const more = p.reminders.length - 2;
  return h('button', { class: 'nudge', type: 'button', title: '看今天的全部提醒', onclick: () => actions.go(null) },
    icon('bell', 15), h('b', null, '今日提醒'), h('span', null, first), more > 0 && h('small', null, `还有 ${more} 条 →`));
}
