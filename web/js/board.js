// 无限画布：每次调研一张，Agent 用 draw_board 往上建节点和连线（#board/会话编号）。
// 节点按 parent 自动排成从左往右的树；同事可以拖动节点（连同下面挂的）、拖动画布、缩放，导出图片、SVG 或大纲。
// 整张画用 SVG 画，导出的就是看到的这张。颜色写死，不跟深浅主题走，导出的图在哪儿看都一样。

import { h, icon, svg } from './dom.js';
import { agentAvatar } from './avatar.js';
import { api } from './session.js';
import { actions, invalidate, nextFrame, ui } from './ui.js';

const W = 228;            // 节点宽
const GAP_X = 96;         // 一层到下一层
const GAP_Y = 14;         // 兄弟之间
const GAP_ROOT = 56;      // 两棵树之间
const PAD = 14;
const FONT = '"PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", "Noto Sans SC", -apple-system, "Segoe UI", sans-serif';
const COLORS = {
  gray: ['#F1F3F4', '#5F6368', '#202124'],
  red: ['#FCE8E6', '#D93025', '#5F1410'],
  orange: ['#FEEFE3', '#E8710A', '#5C2B00'],
  yellow: ['#FEF7E0', '#E3A300', '#4D3A00'],
  green: ['#E6F4EA', '#1E8E3E', '#0D3B1A'],
  blue: ['#E8F0FE', '#1A73E8', '#0B2A5C'],
  purple: ['#F3E8FD', '#9334E6', '#3A1060'],
};
const colorOf = (n) => COLORS[n.color] || COLORS.blue;

export const bd = {
  sid: null,
  data: null,          // {title, updated, nodes, links}
  error: '',
  picked: null,
  cam: { x: 40, y: 60, k: 1 },
  fitted: '',
};

export async function loadBoard(sid) {
  if (bd.sid !== sid) Object.assign(bd, { sid, data: null, error: '', picked: null, fitted: '' });
  try {
    const data = await api(`/api/sessions/${encodeURIComponent(sid)}/board`);
    if (bd.sid === sid && (!bd.data || data.updated !== bd.data.updated)) { bd.data = data; invalidate(); }
  } catch (err) {
    if (bd.sid === sid) { bd.error = err.message; invalidate(); }
  }
}

// ---------- 量字、排版 ----------

const charW = (c, size) => (/[\u0000-ÿ]/.test(c) ? size * 0.56 : size);

/** 按宽度折行；中文一个字一个字折，英文数字按字宽估。 */
function wrap(text, size, max, limit = 6) {
  const lines = [];
  let line = '';
  let w = 0;
  for (const c of String(text || '')) {
    if (c === '\n') { lines.push(line); line = ''; w = 0; continue; }
    const cw = charW(c, size);
    if (w + cw > max && line) { lines.push(line); line = ''; w = 0; }
    line += c;
    w += cw;
  }
  if (line || !lines.length) lines.push(line);
  if (lines.length > limit) { lines.length = limit; lines[limit - 1] = `${lines[limit - 1].slice(0, -1)}…`; }
  return lines;
}

function measure(n) {
  n.lines = wrap(n.text, 16, W - PAD * 2, 3);
  n.notes = n.note ? wrap(n.note, 12, W - PAD * 2, 5) : [];
  n.h = PAD + n.lines.length * 22 + (n.notes.length ? 4 + n.notes.length * 17 : 0) + PAD - 4;
}

/** 从左往右的树。拖过的节点用记下的位置，没拖过的按树排；拖过的节点下面没拖过的孩子跟着它排。 */
function layout(data) {
  const nodes = data.nodes.map((n) => ({ ...n }));
  const byId = new Map(nodes.map((n) => [n.id, n]));
  for (const n of nodes) { n.kids = []; measure(n); }
  const roots = [];
  for (const n of nodes) {
    const p = n.parent && byId.get(n.parent);
    if (p) p.kids.push(n); else roots.push(n);
  }
  const height = (n) => (n.sub = Math.max(n.h, n.kids.reduce((s, k) => s + height(k), 0) + GAP_Y * Math.max(0, n.kids.length - 1)));
  const place = (n, x, top) => {
    n.ax = x;
    n.ay = top + (n.sub - n.h) / 2;
    if (Number.isFinite(n.x) && Number.isFinite(n.y)) { n.ax = n.x; n.ay = n.y; }
    let y = n.ay + n.h / 2 - (n.kids.reduce((s, k) => s + k.sub, 0) + GAP_Y * Math.max(0, n.kids.length - 1)) / 2;   // 孩子们上下居中对着自己
    for (const k of n.kids) { place(k, n.ax + W + GAP_X, y); y += k.sub + GAP_Y; }
  };
  let top = 0;
  for (const r of roots) { height(r); place(r, 0, top); top += r.sub + GAP_ROOT; }
  const xs = nodes.flatMap((n) => [n.ax, n.ax + W]);
  const ys = nodes.flatMap((n) => [n.ay, n.ay + n.h]);
  const box = nodes.length ? { x: Math.min(...xs), y: Math.min(...ys), w: Math.max(...xs) - Math.min(...xs), h: Math.max(...ys) - Math.min(...ys) } : { x: 0, y: 0, w: 0, h: 0 };
  return { nodes, byId, roots, box, links: data.links.filter((l) => byId.has(l.from) && byId.has(l.to)) };
}

// ---------- 画 ----------

const curve = (x1, y1, x2, y2) => { const m = (x1 + x2) / 2; return `M${x1} ${y1}C${m} ${y1} ${m} ${y2} ${x2} ${y2}`; };

function nodeG(n, picked) {
  const [fill, edge, ink] = colorOf(n);
  const g = svg('g', { class: `bd-node${picked ? ' picked' : ''}`, transform: `translate(${n.ax} ${n.ay})`, 'data-id': n.id });
  g.append(svg('rect', { width: W, height: n.h, rx: 12, fill: '#FFFFFF', stroke: picked ? '#1A73E8' : edge, 'stroke-width': picked ? 3 : 1.5 }));
  g.append(svg('rect', { width: 6, height: n.h - 16, x: 0, y: 8, rx: 3, fill: edge }));
  g.append(svg('rect', { width: W - 10, height: n.h - 4, x: 8, y: 2, rx: 10, fill }));
  let y = PAD + 16;
  for (const line of n.lines) {
    const t = svg('text', { x: PAD + 6, y, fill: ink, 'font-size': 16, 'font-weight': 600, 'font-family': FONT });
    t.textContent = line;
    g.append(t);
    y += 22;
  }
  y += 2;
  for (const line of n.notes) {
    const t = svg('text', { x: PAD + 6, y, fill: '#5F6368', 'font-size': 12, 'font-family': FONT });
    t.textContent = line;
    g.append(t);
    y += 17;
  }
  if (n.kids.length) g.append(svg('circle', { cx: W, cy: n.h / 2, r: 4, fill: edge }));
  return g;
}

/** 整张画：页面上看的和导出的是同一个。 */
function paint(board, title, picked) {
  const g = svg('g', {});
  const edges = svg('g', { fill: 'none', 'stroke-width': 2 });
  for (const n of board.nodes) {
    for (const k of n.kids) edges.append(svg('path', { d: curve(n.ax + W, n.ay + n.h / 2, k.ax, k.ay + k.h / 2), stroke: colorOf(k)[1], 'stroke-opacity': 0.55 }));
  }
  const extra = svg('g', { fill: 'none' });
  for (const l of board.links) {
    const a = board.byId.get(l.from);
    const b = board.byId.get(l.to);
    const leftToRight = a.ax <= b.ax;
    const x1 = leftToRight ? a.ax + W : a.ax;
    const x2 = leftToRight ? b.ax : b.ax + W;
    const y1 = a.ay + a.h / 2;
    const y2 = b.ay + b.h / 2;
    extra.append(svg('path', { d: curve(x1, y1, x2, y2), stroke: '#9334E6', 'stroke-width': 2, 'stroke-dasharray': '6 5', 'marker-end': 'url(#bd-arrow)' }));
    if (l.text) {
      const t = svg('text', { x: (x1 + x2) / 2, y: (y1 + y2) / 2 - 6, 'text-anchor': 'middle', fill: '#6A1B9A', 'font-size': 12, 'font-family': FONT, stroke: '#FFFFFF', 'stroke-width': 4, 'paint-order': 'stroke' });
      t.textContent = l.text;
      extra.append(t);
    }
  }
  const defs = svg('defs', {});
  const marker = svg('marker', { id: 'bd-arrow', viewBox: '0 0 10 10', refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: 'auto-start-reverse' });
  marker.append(svg('path', { d: 'M0 0L10 5L0 10z', fill: '#9334E6' }));
  defs.append(marker);
  g.append(defs, edges, extra);
  if (title) {
    const t = svg('text', { x: board.box.x, y: board.box.y - 28, fill: '#202124', 'font-size': 26, 'font-weight': 700, 'font-family': FONT });
    t.textContent = title;
    g.append(t);
  }
  for (const n of board.nodes) g.append(nodeG(n, n.id === picked));
  return g;
}

// ---------- 导出 ----------

function exportSvg(board, title) {
  const pad = 40;
  const top = title ? 60 : 0;
  const { x, y, w, h: hh } = board.box;
  const vw = Math.ceil(w + pad * 2);
  const vh = Math.ceil(hh + pad * 2 + top);
  const root = svg('svg', { xmlns: 'http://www.w3.org/2000/svg', viewBox: `${x - pad} ${y - pad - top} ${vw} ${vh}`, width: vw, height: vh });
  root.append(svg('rect', { x: x - pad, y: y - pad - top, width: vw, height: vh, fill: '#FFFFFF' }));
  root.append(paint(board, title, null));
  return { text: new XMLSerializer().serializeToString(root), w: vw, h: vh };
}

function save(blob, name) {
  const a = h('a', { href: URL.createObjectURL(blob), download: name });
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
}

const fileName = (title, ext) => `${(title || '无限画布').replace(/[\\/:*?"<>|\s]+/g, '_')}_${new Date().toISOString().slice(0, 10)}.${ext}`;

async function downloadPng(board, title) {
  const { text, w, h: hh } = exportSvg(board, title);
  const scale = Math.max(1, Math.min(2, Math.sqrt(24e6 / (w * hh))));      // 太大的画布降分辨率，浏览器画布有上限
  const img = new Image();
  img.src = URL.createObjectURL(new Blob([text], { type: 'image/svg+xml' }));
  await img.decode();
  const c = document.createElement('canvas');
  c.width = Math.round(w * scale);
  c.height = Math.round(hh * scale);
  const ctx = c.getContext('2d');
  ctx.drawImage(img, 0, 0, c.width, c.height);
  URL.revokeObjectURL(img.src);
  c.toBlob((blob) => blob && save(blob, fileName(title, 'png')), 'image/png');
}

function outline(board, title) {
  const out = [`# ${title || '无限画布'}`, ''];
  const walk = (n, depth) => {
    out.push(`${'  '.repeat(depth)}- **${n.text}**${n.note ? `：${n.note}` : ''}`);
    for (const k of n.kids) walk(k, depth + 1);
  };
  for (const r of board.roots) walk(r, 0);
  if (board.links.length) {
    out.push('', '## 连线', '');
    for (const l of board.links) out.push(`- ${board.byId.get(l.from).text} → ${board.byId.get(l.to).text}${l.text ? `（${l.text}）` : ''}`);
  }
  return `${out.join('\n')}\n`;
}

// ---------- 组装 ----------

export function createBoard(root) {
  const world = svg('g', { class: 'bd-world' });
  const stage = svg('svg', { class: 'bd-svg', tabindex: '0', 'aria-label': '无限画布：拖动画布移动，按住 Ctrl 或 ⌘ 滚动缩放' });
  stage.append(world);
  const titleEl = h('h2', { class: 'bd-title' });
  const countEl = h('span', { class: 'bd-count' });
  const btn = (label, ic, onclick, title = label) => h('button', { type: 'button', class: 'bd-btn', title, onclick }, icon(ic, 15), h('span', null, label));
  const back = btn('回到调研', 'replay', () => actions.go(bd.sid), '回到这次调研的对话');
  const tools = h('div', { class: 'bd-tools' },
    btn('重新排版', 'team', () => relayout(), '把拖过的位置都还原，按树重新排'),
    btn('看全部', 'fit', () => fitAll()),
    btn('导出图片', 'down', () => bd.view && downloadPng(bd.view, bd.data.title).catch((e) => { ui.error = `导出图片失败：${e.message}`; invalidate(); }), '导出 PNG 图片'),
    btn('SVG', 'down', () => bd.view && save(new Blob([exportSvg(bd.view, bd.data.title).text], { type: 'image/svg+xml' }), fileName(bd.data.title, 'svg')), '导出 SVG：放大不糊，能用 Figma、Illustrator 打开'),
    btn('大纲', 'text', () => bd.view && save(new Blob([outline(bd.view, bd.data.title)], { type: 'text/markdown' }), fileName(bd.data.title, 'md')), '导出 Markdown 大纲：能贴进飞书、语雀'));
  const zoomTxt = h('span', { class: 'cv-zoom-n num' });
  const zoom = h('div', { class: 'cv-zoom bd-zoom' },
    h('button', { type: 'button', 'aria-label': '缩小', onclick: () => zoomAt(1 / 1.25) }, icon('minus', 16)),
    zoomTxt,
    h('button', { type: 'button', 'aria-label': '放大', onclick: () => zoomAt(1.25) }, icon('plus', 16)));
  const info = h('div', { class: 'bd-info', hidden: true });
  const empty = h('div', { class: 'bd-empty', hidden: true });
  root.append(stage, h('div', { class: 'bd-head' }, back, h('div', { class: 'bd-name' }, titleEl, countEl), tools), zoom, info, empty);

  const apply = () => {
    const { x, y, k } = bd.cam;
    world.setAttribute('transform', `translate(${x} ${y}) scale(${k})`);
    zoomTxt.textContent = `${Math.round(k * 100)}%`;
    stage.style.backgroundPosition = `${x}px ${y}px`;
    stage.style.backgroundSize = `${24 * k}px ${24 * k}px`;
  };
  function zoomAt(f, sx = stage.clientWidth / 2, sy = stage.clientHeight / 2) {
    const k = Math.min(2.5, Math.max(0.1, bd.cam.k * f));
    const wx = (sx - bd.cam.x) / bd.cam.k;
    const wy = (sy - bd.cam.y) / bd.cam.k;
    bd.cam = { k, x: sx - wx * k, y: sy - wy * k };
    apply();
  }
  function fitAll() {
    if (!bd.view || !bd.view.nodes.length) return;
    const { x, y, w, h: hh } = bd.view.box;
    const vw = stage.clientWidth;
    const vh = stage.clientHeight - 70;
    const k = Math.min(1.2, Math.max(0.1, Math.min((vw - 80) / w, (vh - 80) / (hh + 40))));
    bd.cam = { k, x: (vw - w * k) / 2 - x * k, y: 70 + (vh - (hh + 40) * k) / 2 - (y - 40) * k };
    apply();
  }
  async function relayout() {
    if (!bd.sid) return;
    try { bd.data = await api(`/api/sessions/${encodeURIComponent(bd.sid)}/board`, { positions: {}, reset: true }); bd.fitted = ''; invalidate(); } catch (err) { ui.error = err.message; invalidate(); }
  }

  // 拖画布、拖节点、缩放
  let drag = null;
  const toWorld = (e) => { const r = stage.getBoundingClientRect(); return { x: (e.clientX - r.left - bd.cam.x) / bd.cam.k, y: (e.clientY - r.top - bd.cam.y) / bd.cam.k }; };
  stage.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return;
    const g = e.target.closest('.bd-node');
    stage.setPointerCapture(e.pointerId);
    if (g && bd.view) {
      const n = bd.view.byId.get(g.dataset.id);
      const moving = [];
      const walk = (m) => { moving.push(m); m.kids.forEach(walk); };
      walk(n);
      drag = { node: n, moving, start: toWorld(e), orig: moving.map((m) => [m.ax, m.ay]), moved: false };
    } else drag = { pan: true, sx: e.clientX, sy: e.clientY, cam: { ...bd.cam }, moved: false };
    stage.classList.add('grabbing');
  });
  stage.addEventListener('pointermove', (e) => {
    if (!drag) return;
    if (drag.pan) {
      const dx = e.clientX - drag.sx;
      const dy = e.clientY - drag.sy;
      if (Math.abs(dx) + Math.abs(dy) > 3) drag.moved = true;
      bd.cam = { ...drag.cam, x: drag.cam.x + dx, y: drag.cam.y + dy };
      apply();
      return;
    }
    const p = toWorld(e);
    const dx = p.x - drag.start.x;
    const dy = p.y - drag.start.y;
    if (Math.abs(dx) + Math.abs(dy) > 3 / bd.cam.k) drag.moved = true;
    if (!drag.moved) return;
    drag.moving.forEach((m, i) => { m.ax = drag.orig[i][0] + dx; m.ay = drag.orig[i][1] + dy; });
    redraw();
  });
  const up = async () => {
    if (!drag) return;
    const d = drag;
    drag = null;
    stage.classList.remove('grabbing');
    if (d.pan) { if (!d.moved && bd.picked) { bd.picked = null; invalidate(); } return; }
    if (!d.moved) { bd.picked = bd.picked === d.node.id ? null : d.node.id; invalidate(); return; }
    const positions = Object.fromEntries(d.moving.map((m) => [m.id, [m.ax, m.ay]]));
    for (const n of bd.data.nodes) if (positions[n.id]) [n.x, n.y] = positions[n.id];        // 先记在本地，排版就不会跳回去
    try { bd.data = await api(`/api/sessions/${encodeURIComponent(bd.sid)}/board`, { positions }); } catch (err) { ui.error = `位置没存上：${err.message}`; }
    invalidate();
  };
  stage.addEventListener('pointerup', up);
  stage.addEventListener('pointercancel', up);
  stage.addEventListener('wheel', (e) => {
    e.preventDefault();
    const r = stage.getBoundingClientRect();
    if (e.ctrlKey || e.metaKey) zoomAt(Math.exp(-e.deltaY * 0.0045), e.clientX - r.left, e.clientY - r.top);
    else { bd.cam.x -= e.shiftKey ? e.deltaY : e.deltaX; bd.cam.y -= e.shiftKey ? 0 : e.deltaY; apply(); }
  }, { passive: false });
  stage.addEventListener('keydown', (e) => {
    const moves = { ArrowLeft: [80, 0], ArrowRight: [-80, 0], ArrowUp: [0, 80], ArrowDown: [0, -80] };
    if (moves[e.key]) { bd.cam.x += moves[e.key][0]; bd.cam.y += moves[e.key][1]; apply(); e.preventDefault(); }
    if (e.key === '+' || e.key === '=') zoomAt(1.2);
    if (e.key === '-') zoomAt(1 / 1.2);
    if (e.key === '0') fitAll();
  });
  new ResizeObserver(() => apply()).observe(stage);

  function redraw() {
    world.replaceChildren(paint(bd.view, bd.data.title, bd.picked));
  }

  // 调研还在跑时 Agent 可能正在画：隔几秒取一次
  setInterval(() => { if (ui.view === 'board' && bd.sid && !document.hidden && !drag) loadBoard(bd.sid); }, 3000);

  let built = '';
  return () => {
    const data = bd.data;
    titleEl.textContent = (data && data.title) || '无限画布';
    if (!data) {
      countEl.textContent = bd.error || '正在打开…';
      world.replaceChildren();
      empty.hidden = true;
      info.hidden = true;
      return;
    }
    countEl.textContent = data.nodes.length ? `${data.nodes.length} 个节点${data.links.length ? ` · ${data.links.length} 条连线` : ''}` : '';
    tools.hidden = !data.nodes.length;
    const key = `${bd.sid}|${data.updated}|${bd.picked}`;
    if (built !== key) {
      built = key;
      bd.view = layout(data);
      redraw();
      if (bd.fitted !== bd.sid && data.nodes.length) { bd.fitted = bd.sid; nextFrame(fitAll); }
      apply();
    }

    empty.hidden = data.nodes.length > 0;
    if (!data.nodes.length && !empty.firstChild) {
      const ask = (text) => { actions.go(bd.sid); nextFrame(() => actions.fillPrompt(text)); };
      empty.append(agentAvatar(72, 'idle'), h('b', null, '这张画布还空着'),
        h('p', null, '回到对话里跟 Agent 说「画到画布上」，它会把这次查到的品种、产区建在这里，同一个品种只出现一次。'),
        h('div', { class: 'bd-empty-acts' },
          h('button', { type: 'button', class: 'cv-pill', onclick: () => ask('把这次调研填进选品表的行画到无限画布上：按品种分好，每个品种下面列它的产区。') }, icon('canvas', 14), '把选品表画上去'),
          h('button', { type: 'button', class: 'cv-pill', onclick: () => ask('在无限画布上画一张接档图：按上市时间先后，把这次查到的产区连起来。') }, icon('canvas', 14), '画一张接档图')));
    }

    const n = bd.picked && bd.view.byId.get(bd.picked);
    info.hidden = !n;
    const infoKey = n ? `${n.id}|${data.updated}` : '';
    if (info._key !== infoKey) {
      info._key = infoKey;
      info.replaceChildren(...(n ? [
        h('b', null, n.text), n.note && h('p', null, n.note),
        n.kids.length > 0 && h('p', { class: 'muted' }, `下面挂着 ${n.kids.length} 个`),
        n.rid && h('button', { type: 'button', class: 'cv-pill', onclick: () => { actions.go('table'); nextFrame(() => actions.pickRow(n.rid)); } }, icon('table', 14), '在选品表里看'),
        h('button', { type: 'button', class: 'cv-pill', onclick: () => { actions.go(bd.sid); nextFrame(() => actions.fillPrompt(`在无限画布上，给「${n.text}」再补充：`)); } }, icon('edit', 14), '让 Agent 改这里'),
      ].filter(Boolean) : []));
    }
  };
}
