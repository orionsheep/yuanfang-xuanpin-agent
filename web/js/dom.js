// 建 DOM 的小工具。页面上的文字大多来自网页和模型，一律走 textContent，不用 innerHTML。

const SVG_NS = 'http://www.w3.org/2000/svg';

function append(el, children) {
  for (const child of children.flat(Infinity)) {
    if (child === null || child === undefined || child === false || child === '') continue;
    el.append(child instanceof Node ? child : String(child));
  }
  return el;
}

function setAttrs(el, attrs) {
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith('on')) el.addEventListener(key.slice(2), value);
    else if (key === 'dataset') Object.assign(el.dataset, value);
    else if (key === 'style' && typeof value === 'object') {
      for (const [prop, v] of Object.entries(value)) el.style.setProperty(prop, v);
    } else el.setAttribute(key, value === true ? '' : value);
  }
  return el;
}

/** h('div', {class: 'x', onclick: fn}, '文字', child) */
export function h(tag, attrs, ...children) {
  return append(setAttrs(document.createElement(tag), attrs), children);
}

export function svg(tag, attrs) {
  return setAttrs(document.createElementNS(SVG_NS, tag), attrs);
}

const ICONS = {
  search: ['M11 4a7 7 0 1 0 0 14 7 7 0 0 0 0-14z', 'M20 20l-4-4'],
  fetch: ['M6 3h8l4 4v14H6z', 'M14 3v4h4', 'M9 12h6M9 16h6'],
  weather: ['M12 3v2M4.9 5.9l1.4 1.4M3 13h2M19 13h2M17.7 7.3l1.4-1.4', 'M8 13a4 4 0 1 1 8 0', 'M4 17h16M7 21h10'],
  tool: ['M14.5 6a4 4 0 0 0-5 5L4 16.5V20h3.5L13 14.5a4 4 0 0 0 5-5l-2.5 2.5L13 11l-.5-2.5z'],
  save_card: ['M4 5h16v14H4z', 'M8 9h5M8 13h8M8 16h6'],
  table: ['M4 5h16v14H4z', 'M4 10h16M10 5v14'],
  products: ['M4 5h16v14H4z', 'M4 10h16M10 5v14'],
  feishu: ['M4 5h16v14H4z', 'M4 10h16M10 5v14'],
  save_rows: ['M20 12V5H4v14h8', 'M4 10h16M10 5v14', 'M18 15v6M15 18h6'],
  credential: ['M12 3a5.5 5.5 0 1 0 0 11 5.5 5.5 0 0 0 0-11z', 'M8.5 13.5L7 21l5-2.5 5 2.5-1.5-7.5'],
  skill: ['M5 4h11a3 3 0 0 1 3 3v13H8a3 3 0 0 1-3-3z', 'M5 17a3 3 0 0 1 3-3h11'],
  social: ['M10 3L8 21M16 3l-2 18', 'M4 8.5h16M3.5 15.5h16'],
  comments: ['M4 5h16v11H9l-5 4z', 'M8 9.5h8M8 12.5h5'],
  key: ['M8 11a4 4 0 1 0 0 8 4 4 0 0 0 0-8z', 'M10.8 12.2L20 3M16 7l3 3M14 9l2 2'],
  team: ['M12 4v5M12 9H6v4M12 9h6v4M12 9v4', 'M4 13h4v5H4zM10 13h4v5h-4zM16 13h4v5h-4z'],
  thinking: ['M4 12h.01M9 12h.01M14 12h.01M19 12h.01'],
  text: ['M5 7h14M5 12h14M5 17h8'],
  check: ['M5 12.5l4.5 4.5L19 7'],
  cross: ['M6 6l12 12M18 6L6 18'],
  stopped: ['M7 7h10v10H7z'],
  play: ['M8 5l11 7-11 7z'],
  pause: ['M8 5v14M16 5v14'],
  replay: ['M4 12a8 8 0 1 0 2.5-5.8', 'M4 4v4.5h4.5'],
  send: ['M12 19V6', 'M6 11.5L12 5.5l6 6'],
  plus: ['M12 5v14M5 12h14'],
  menu: ['M4 5h16v14H4z', 'M9 5v14'],
  theme: ['M12 4a8 8 0 1 0 0 16z', 'M12 4a8 8 0 1 1 0 16'],
  chevron: ['M9 6l6 6-6 6'],
  out: ['M9 6h9v9', 'M18 6L7 17'],
  warn: ['M12 4l9 16H3z', 'M12 10v4M12 17h.01'],
  down: ['M12 5v13', 'M6 12.5l6 6 6-6'],
  edit: ['M4 20h4L19 9l-4-4L4 16z', 'M13.5 6.5l4 4'],
  trash: ['M5 7h14', 'M10 7V4h4v3', 'M7 7l1 13h8l1-13'],
  clip: ['M8 12.5l6.5-6.5a3 3 0 0 1 4.2 4.2L10 19a5 5 0 0 1-7-7l8-8'],
  attachment: ['M8 12.5l6.5-6.5a3 3 0 0 1 4.2 4.2L10 19a5 5 0 0 1-7-7l8-8'],
  bell: ['M6 16V11a6 6 0 0 1 12 0v5l2 2H4z', 'M10 21h4'],
  rule: ['M6 4h12v17l-6-4-6 4z'],
  minus: ['M6 12h12'],
  expand: ['M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5'],
  shrink: ['M9 4v5H4M20 9h-5V4M15 20v-5h5M4 15h5v5'],
  fit: ['M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5'],
  graph: ['M12 4.5a2 2 0 1 0 0 .01M5 17.5a2 2 0 1 0 0 .01M19 17.5a2 2 0 1 0 0 .01M12 12.5a1.6 1.6 0 1 0 0 .01M12 6.5v4.4M10.6 13.4l-4.2 3M13.4 13.4l4.2 3'],
  canvas: ['M4 4h7v7H4zM13 4h7v4h-7zM13 10h7v10h-7zM4 13h7v7H4z'],
};

export function icon(name, size = 16) {
  const el = svg('svg', { viewBox: '0 0 24 24', width: size, height: size, class: `icon icon-${name}`, 'aria-hidden': 'true' });
  for (const d of ICONS[name] || ICONS.tool) el.append(svg('path', { d }));
  return el;
}

/** 按 key 复用节点：version 没变就原样留着（滚动位置、展开状态、选中的文字都不丢）。
 *  render(item, 旧节点) 可以就地改旧节点再返回它，也可以返回新节点。 */
export function reconcile(container, items, { key, version, render }) {
  const old = container._nodes || new Map();
  const next = new Map();
  const els = items.map((item) => {
    const k = key(item);
    const v = version(item);
    const prev = old.get(k);
    const el = prev && prev.v === v ? prev.el : render(item, prev ? prev.el : null);
    next.set(k, { v, el });
    return el;
  });
  els.forEach((el, i) => {
    if (container.children[i] !== el) container.insertBefore(el, container.children[i] || null);
  });
  while (container.children.length > els.length) container.lastElementChild.remove();
  container._nodes = next;
}

/** 内容变了才写，避免无谓的重排。 */
export function setText(el, text) {
  if (el.textContent !== text) el.textContent = text;
}

export function setStyle(el, prop, value) {
  if (el.style.getPropertyValue(prop) !== value) el.style.setProperty(prop, value);
}
