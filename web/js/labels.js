// 状态和工具的说法、图标。红色只用来标问题，其余靠图标和文字区分。

import { h, icon } from './dom.js';
import { host, urlKey } from './format.js';

const TURN = {
  empty: ['启动中', ''],
  running: ['进行中', ''],
  success: ['已完成', 'check'],
  stopped: ['已停止', 'stopped'],
  interrupted: ['中断', 'warn'],
  error: ['出错', 'warn'],
  failed: ['失败', 'warn'],
};

const AGENT = {
  running: ['调研中', ''],
  completed: ['已交报告', 'check'],
  stopped: ['已停止', 'stopped'],
  interrupted: ['中断', 'warn'],
  failed: ['失败', 'warn'],
};

const isBad = (status) => ['interrupted', 'error', 'failed'].includes(status);

export const turnLabel = (status) => (TURN[status] || TURN.failed)[0];
export const agentLabel = (status) => (AGENT[status] || AGENT.failed)[0];

/** 状态图标：进行中是跳动的圆点，其余是图标。 */
export function statusIcon(status) {
  const name = (AGENT[status] || TURN[status] || TURN.failed)[1];
  if (!name) return h('i', { class: 'dot live' });
  const el = icon(name, 12);
  if (isBad(status)) el.classList.add('bad');
  return el;
}

/** 图标 + 文字。text 不给就用状态本身的说法。 */
export function statusText(status, text) {
  return h('span', { class: `state${isBad(status) ? ' bad' : ''}` }, statusIcon(status), text ?? agentLabel(status));
}

export function pill(status, text) {
  const tone = status === 'running' || status === 'empty' ? ' running' : isBad(status) ? ' bad' : '';
  return h('span', { class: `pill${tone}` }, statusIcon(status), text ?? turnLabel(status));
}

export const TOOL_VERB = { products: '查选品表', credential: '查背书名录', search: '搜索', fetch: '读网页', weather: '查天气', save_rows: '填选品表', export: '导出 Excel', board: '画到画布', attachment: '读附件', rule: '改选品规矩', social: '搜社媒', comments: '读评论区',
  save_card: '存品类卡', feishu: '写飞书' };     // 这一行的两个只在以前的会话里有

/** 一步操作的一行说明：网页优先用搜索结果里见过的标题，没有就用域名。 */
export function stepTitle(state, step) {
  if (step.kind === 'fetch') return state.titles.get(urlKey(step.label)) || host(step.label);
  return step.label;
}
