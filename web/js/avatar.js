// Agent 的头像：永联的山水标（上面绿色的山、下面蓝色的水，原图 assets/agent-logo.png），放进一个圆形小头像里。
// 状态写在 data-state 上，动作全在 CSS 里：idle 静止、think / busy 外圈转、happy 轻轻跳一下。

import { h } from './dom.js';

const ART = '<circle class="av-bg" cx="50" cy="50" r="47"/>'
  + '<g class="av-mark"><image href="assets/agent-logo.png" x="16" y="16" width="68" height="68"/></g>'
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
