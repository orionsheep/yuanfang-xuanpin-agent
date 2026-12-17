// Agent 的头像：永联的山水标（左边绿色的山、右边蓝色的水），放进一个圆形小头像里。
// 状态写在 data-state 上，动作全在 CSS 里：idle 静止、think / busy 外圈转、happy 轻轻跳一下。

import { h } from './dom.js';

const ART = '<circle class="av-bg" cx="50" cy="50" r="47"/>'
  + '<g class="av-mark">'
  + '<path class="av-hill" d="M9 64C22 62.5 31 55 37.5 42C40 37 42 33.5 44.5 33.5C47 33.5 49 37.5 51 43C53.5 50 56 57 60 63.5C44 61.5 26 62 9 64Z"/>'
  + '<path class="av-water" d="M55 63.5C63.5 62.5 69 56 72.5 48.5C74.5 44.5 76.5 42 79 42C81.5 42 83 44.5 85 49.5C87 55 89 60.5 93 65C87 62 80 61 72 61.5C66 62 60 63 55 63.5Z"/>'
  + '</g>'
  + '<circle class="av-ring" cx="50" cy="50" r="47"/>';

/** Agent 头像。size 是边长（像素），state：idle / think / busy / happy，label 给读屏用。 */
export function agentAvatar(size = 32, state = 'idle', label = '') {
  const el = h('i', { class: 'agent-av', dataset: { state }, style: { '--av': `${size}px` }, role: label ? 'img' : null, 'aria-label': label || null });
  el.innerHTML = `<svg viewBox="0 0 100 100" aria-hidden="true">${ART}</svg>`;   // 固定的图，不含页面数据
  return el;
}

export function setMood(el, state) {
  if (el && el.dataset.state !== state) el.dataset.state = state;
}
