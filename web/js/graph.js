// 星图：把选品的分级摊成一张能点开的网，用来回答三件事——
//   1. 选的这个月，哪些品类 / 分类 / 品种有货（节点外圈的弧 = 这一支里应季的占比，单品不应季就变淡）
//   2. 哪里还没调研、背书不够（空心虚线圈 = 还没有单品；红点 = 这一支没有一个满足 5 条以上的）
//   3. 供应商挂在哪、同一个省还有谁（悬停单品或供应商，同省的会用虚线连出来）
// 骨架是层级：时令选品 → 一级品类 → 二级分类 → 三级品种 → 单品 × 产区；非遗供应商挂在一级品类下面。
// 两种摆法：星图（放射，一圈一级）和导图（往右展开，像思维导图）。点一个节点展开 / 收起下一级，右边出详情。

import { h, icon } from './dom.js';
import { agentAvatar } from './avatar.js';
import { askBar, axisFor, cv, loadCanvas, supplierDetail } from './canvas.js';
import { detail } from './row.js';
import { review, sheet } from './table.js';
import { actions, invalidate, prefs } from './ui.js';

export const gv = {
  mode: 'tree',           // radial 星图 / tree 导图
  open: null,             // 展开着的节点
  focus: null,            // 选中的节点
  hover: null,
  month: null,            // 看哪个月有货，默认本月
  strong: false,          // 只亮满足 5 条以上的
  showSup: true,
  cam: { x: 0, y: 0, k: 1 },
};

export const loadGraph = loadCanvas;     // 同一份数据：选品表 + 非遗目录

const CAT_HUE = { 水果: 28, 蔬菜: 140, 肉: 4, 海鲜: 205, 粮油: 45, 茶饮: 168, 其他: 268 };
const LEVEL = { root: '全部', cat: '一级品类', group: '二级分类', variety: '三级品种', row: '单品 × 产区', supset: '非遗供应商', sup: '非遗供应商' };
const PROVS = ['内蒙古', '黑龙江', '马来西亚', '新西兰', '厄瓜多尔', '墨西哥', '北京', '天津', '上海', '重庆', '河北', '山西', '辽宁', '吉林', '江苏', '浙江', '安徽', '福建', '江西', '山东',
  '河南', '湖北', '湖南', '广东', '广西', '海南', '四川', '贵州', '云南', '西藏', '陕西', '甘肃', '青海', '宁夏', '新疆', '台湾', '香港', '澳门', '智利', '秘鲁', '美国', '泰国', '越南', '非洲'];
export function provOf(text) {
  const t = String(text || '');
  if (t.startsWith('大理')) return '云南';
  return PROVS.find((p) => t.startsWith(p)) || null;
}
const inMonth = (r, m) => r.season.all_year || r.months.includes(m);

// ---------- 建树 ----------

function build(data, heritage) {
  const byId = new Map();
  const node = (id, kind, label, parent, extra = {}) => {
    const n = { id, kind, label, parent, children: [], rows: [], sups: [], hue: parent ? parent.hue : 217, depth: parent ? parent.depth + 1 : 0, ...extra };
    if (parent) parent.children.push(n);
    byId.set(id, n);
    return n;
  };
  const root = node('root', 'root', '时令选品', null);
  const cats = [...new Set([...data.rows.map((r) => r.category), ...heritage.map((x) => x.category)])];
  const order = ['水果', '蔬菜', '肉', '海鲜', '粮油', '茶饮', '其他'];
  cats.sort((a, b) => (order.indexOf(a) + 99) % 99 - (order.indexOf(b) + 99) % 99);
  for (const c of cats) node(`c:${c}`, 'cat', c, root, { hue: CAT_HUE[c] ?? 220, cat: c });
  for (const r of data.rows) {
    const c = byId.get(`c:${r.category}`);
    const g = byId.get(`g:${r.category}/${r.group}`) || node(`g:${r.category}/${r.group}`, 'group', r.group, c);
    const v = byId.get(`v:${r.category}/${r.group}/${r.variety}`) || node(`v:${r.category}/${r.group}/${r.variety}`, 'variety', r.variety, g);
    node(`r:${r.id}`, 'row', r.name, v, { row: r, prov: provOf(r.origin) });
    for (let p = v; p; p = p.parent) p.rows.push(r);
  }
  for (const s of heritage) {
    const c = byId.get(`c:${s.category}`);
    const set = byId.get(`ss:${s.category}`) || node(`ss:${s.category}`, 'supset', '非遗', c);
    node(`s:${s.id}`, 'sup', s.supplier, set, { sup: s, prov: provOf(s.region) });
    set.sups.push(s); c.sups.push(s); root.sups.push(s);
  }
  for (const n of byId.values()) if (n.kind === 'supset') n.label = `非遗 ${n.children.length} 家`;
  // 每一级按单品数从多到少，供应商那一支放最后
  const sortKids = (n) => {
    n.children.sort((a, b) => (a.kind === 'supset') - (b.kind === 'supset') || (b.kind === 'row' ? b.row.score - a.row.score : b.rows.length - a.rows.length));
    n.children.forEach(sortKids);
  };
  sortKids(root);
  return { root, byId };
}

// ---------- 摆放 ----------

function visibleTree(root, open, showSup) {
  const out = [];
  const walk = (n) => {
    out.push(n);
    if (!open.has(n.id)) return;
    for (const c of n.children) if (showSup || (c.kind !== 'supset' && c.kind !== 'sup')) walk(c);
  };
  walk(root);
  return out;
}
const kidsShown = (n, open, showSup) => (open.has(n.id) ? n.children.filter((c) => showSup || (c.kind !== 'supset' && c.kind !== 'sup')) : []);

function weight(n, open, showSup) {
  const kids = kidsShown(n, open, showSup);
  n.w = kids.length ? kids.reduce((s, c) => s + weight(c, open, showSup), 0) : 1;
  if (n.kind === 'cat') n.w = Math.max(n.w, 3);         // 还空着的品类也占一块地方，字不挤在一起
  return n.w;
}

function radius(n) {
  if (n.kind === 'root') return 30;
  if (n.kind === 'cat') return 20;
  if (n.kind === 'group' || n.kind === 'supset') return 12;
  if (n.kind === 'variety') return 8;
  if (n.kind === 'sup') return 4.5 + (n.sup.rank || 1);
  return 3.2 + n.row.score * 0.55;
}

function layoutRadial(root, open, showSup) {
  const leaves = weight(root, open, showSup);
  const maxDepth = Math.max(...visibleTree(root, open, showSup).map((n) => n.depth));
  const base = [0, 210, 360, 500, 630];
  const need = (leaves * 26) / (2 * Math.PI);           // 最外一圈每个点至少隔 26px
  const s = Math.max(1, need / base[Math.max(1, maxDepth)]);
  const place = (n, a0, a1) => {
    const a = (a0 + a1) / 2;
    const r = n.depth === 0 ? 0 : base[n.depth] * (n.depth >= 3 ? s : Math.max(1, s * 0.75));
    n.tx = Math.cos(a) * r; n.ty = Math.sin(a) * r; n.angle = a;
    let t = a0;
    for (const c of kidsShown(n, open, showSup)) {
      const span = ((a1 - a0) * c.w) / n.w;
      place(c, t, t + span);
      t += span;
    }
  };
  place(root, -Math.PI / 2, Math.PI * 1.5);
}

function layoutTree(root, open, showSup) {
  weight(root, open, showSup);
  const COLS = [0, 230, 430, 620, 800];
  const ROW = 30;
  let y = 0;
  const place = (n) => {
    const kids = kidsShown(n, open, showSup);
    n.tx = COLS[n.depth] ?? n.depth * 190;
    if (!kids.length) { n.ty = y; y += n.kind === 'row' || n.kind === 'sup' ? ROW * 0.82 : ROW * 1.25; return; }
    kids.forEach(place);
    n.ty = (kids[0].ty + kids[kids.length - 1].ty) / 2;
    y += ROW * 0.4;                                     // 分支之间空一点
  };
  place(root);
  const mid = root.ty;
  for (const n of visibleTree(root, open, showSup)) n.ty -= mid;
}

// ---------- 视图 ----------

export function createGraph(root) {
  const cvs = h('canvas', { class: 'gv-canvas', tabindex: '0', 'aria-label': '选品星图：点节点展开下一级，拖动平移，滚轮缩放' });
  const ctx = cvs.getContext('2d');
  const search = h('input', { type: 'search', placeholder: '找品类、品种、单品、供应商', 'aria-label': '在星图里找' });
  const modeSeg = h('div', { class: 'gv-seg', role: 'tablist', 'aria-label': '摆法' });
  const chips = h('div', { class: 'gv-chips' });
  const months = h('div', { class: 'gv-months', role: 'group', 'aria-label': '看哪个月有货' });
  const legend = h('div', { class: 'gv-legend' });
  const zoomTxt = h('span', null, '100%');
  const mascot = agentAvatar(52, 'idle', '时令选品 Agent');
  const say = h('p', null, '');
  const sayActs = h('div', { class: 'cv-acts' });
  const dock = h('div', { class: 'cv-dock gv-dock' }, mascot, h('div', { class: 'cv-bubble' }, say, sayActs, askBar('让 Agent 帮你筛、补调研…')));
  const legendBtn = h('button', { type: 'button', class: 'gv-legend-btn', 'aria-expanded': 'false', onclick: () => {
    const on = legend.hidden; legend.hidden = !on; legendBtn.setAttribute('aria-expanded', String(on));
  } }, '怎么看');
  legend.hidden = true;
  const side = h('aside', { class: 'sheet-side cv-side gv-side', 'aria-label': '详情', hidden: true });
  const tip = h('div', { class: 'gv-tip', hidden: true });
  const zoomBox = h('div', { class: 'cv-zoom' },
    h('button', { type: 'button', 'aria-label': '缩小', onclick: () => zoomBy(1 / 1.25) }, icon('minus', 16)), zoomTxt,
    h('button', { type: 'button', 'aria-label': '放大', onclick: () => zoomBy(1.25) }, icon('plus', 16)),
    h('button', { type: 'button', 'aria-label': '看全部', title: '看全部', onclick: () => fit(true) }, icon('fit', 16)));
  root.append(cvs,
    h('div', { class: 'gv-head' }, modeSeg, h('label', { class: 'cv-find gv-search' }, icon('search', 15), search), chips),
    months, legend, zoomBox, dock, tip, side);

  gv.mode = prefs.get('graph-mode') === 'radial' ? 'radial' : 'tree';   // 默认导图，用户切过星图才记住星图
  let t = null;           // 树
  let shown = [];
  let key = '';
  let raf = 0;
  let W = 0;
  let H = 0;
  let data = null;
  let palette = null;

  const month = () => gv.month || (data ? new Date(`${data.today}T00:00:00`).getMonth() + 1 : 1);
  const lit = (r) => inMonth(r, month()) && (!gv.strong || r.score >= 5);
  const share = (n) => (n.rows.length ? n.rows.filter((r) => lit(r)).length / n.rows.length : 0);
  const weak = (n) => (n.kind === 'variety' || n.kind === 'group') && n.rows.length > 0 && !n.rows.some((r) => r.score >= 5);
  const empty = (n) => n.kind === 'cat' && n.rows.length === 0;

  // ----- 相机 -----
  const toWorld = (sx, sy) => ({ x: (sx - W / 2 - gv.cam.x) / gv.cam.k, y: (sy - H / 2 - gv.cam.y) / gv.cam.k });
  function zoomAt(f, sx, sy) {
    const k = Math.min(3.5, Math.max(0.12, gv.cam.k * f));
    const w = toWorld(sx, sy);
    gv.cam.k = k;
    gv.cam.x = sx - W / 2 - w.x * k;
    gv.cam.y = sy - H / 2 - w.y * k;
    kick();
  }
  const zoomBy = (f) => zoomAt(f, W / 2, H / 2);
  let flight = 0;
  function fly(to, ms = 650) {
    cancelAnimationFrame(flight);
    const from = { ...gv.cam };
    const t0 = performance.now();
    const step = (now) => {
      const p = Math.min(1, (now - t0) / ms);
      const e = 1 - Math.pow(1 - p, 3);
      gv.cam = { x: from.x + (to.x - from.x) * e, y: from.y + (to.y - from.y) * e, k: from.k + (to.k - from.k) * e };
      kick();
      if (p < 1) flight = requestAnimationFrame(step);
    };
    flight = requestAnimationFrame(step);
  }
  const sideW = () => (side.hidden ? 0 : Math.min(440, W * 0.42));
  function fit(animate) {
    const xs = shown.map((n) => n.tx);
    const ys = shown.map((n) => n.ty);
    const pad = gv.mode === 'tree' ? 180 : 90;
    const [x0, x1, y0, y1] = [Math.min(...xs) - 40, Math.max(...xs) + pad, Math.min(...ys) - 40, Math.max(...ys) + 40];
    const w = W - sideW() - 80;
    const k = Math.min(1.3, Math.max(0.12, Math.min(w / (x1 - x0), (H - 290) / (y1 - y0))));
    const to = { k, x: -((x0 + x1) / 2) * k - sideW() / 2, y: -((y0 + y1) / 2) * k - 10 };
    if (animate) fly(to); else { gv.cam = to; kick(); }
  }

  // ----- 摆放和动画 -----
  function relayout(anchor = null) {
    const before = anchor ? { x: anchor.x, y: anchor.y } : null;
    shown = visibleTree(t.root, gv.open, gv.showSup);
    (gv.mode === 'tree' ? layoutTree : layoutRadial)(t.root, gv.open, gv.showSup);
    for (const n of shown) {
      n.r = radius(n);
      if (n.x === undefined) { const p = n.parent || n; n.x = p.x ?? p.tx; n.y = p.y ?? p.ty; n.fade = 0; }
    }
    // 展开或收起时，点的那个节点在屏幕上不跳
    if (before) { gv.cam.x += (before.x - anchor.tx) * gv.cam.k; gv.cam.y += (before.y - anchor.ty) * gv.cam.k; for (const n of shown) { n.x += anchor.tx - before.x; n.y += anchor.ty - before.y; } }
    kick();
  }

  function css() {
    if (palette) return palette;
    const s = getComputedStyle(root);
    const dark = document.documentElement.dataset.theme === 'dark';
    palette = { dark, ink: s.getPropertyValue('--ink').trim() || '#1f1f1f', ink2: s.getPropertyValue('--ink-2').trim() || '#444', ink3: s.getPropertyValue('--ink-3').trim() || '#777', bg: s.getPropertyValue('--surface').trim() || '#fff', red: dark ? '#F2B8B5' : '#D93025' };
    return palette;
  }
  const col = (n, a = 1, l = null) => {
    const c = css();
    if (n.kind === 'root') return `hsla(217, 89%, ${c.dark ? 68 : 50}%, ${a})`;
    const L = l ?? ({ cat: 50, group: 54, supset: 40, variety: 58, row: 56, sup: 42 }[n.kind]);
    const S = n.kind === 'sup' || n.kind === 'supset' ? 30 : 80;
    return `hsla(${n.hue}, ${S}%, ${c.dark ? L + 12 : L}%, ${a})`;
  };

  function draw() {
    const c = css();
    const dpr = window.devicePixelRatio || 1;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    const { k } = gv.cam;
    ctx.translate(W / 2 + gv.cam.x, H / 2 + gv.cam.y);
    ctx.scale(k, k);
    const px = (v) => v / k;
    const hot = gv.hover ? t.byId.get(gv.hover) : null;
    const sel = gv.focus ? t.byId.get(gv.focus) : null;
    const lead = hot || sel;
    // 亮的那一支：它到根的路径 + 它下面的
    let path = null;
    if (lead) {
      path = new Set();
      for (let p = lead; p; p = p.parent) path.add(p);
      const down = (n) => { path.add(n); if (gv.open.has(n.id)) n.children.forEach(down); };
      down(lead);
    }
    const dimNode = (n) => (path ? !path.has(n) : n.kind === 'row' && !lit(n.row));

    // 圈：星图里每一级一圈淡淡的轨道
    if (gv.mode === 'radial') {
      const radii = new Map();
      for (const n of shown) if (n.depth) radii.set(n.depth, Math.hypot(n.tx, n.ty));
      ctx.lineWidth = px(1);
      for (const [d, r] of radii) {
        ctx.strokeStyle = c.dark ? 'rgba(255,255,255,.05)' : 'rgba(60,64,67,.06)';
        ctx.beginPath(); ctx.arc(0, 0, r, 0, Math.PI * 2); ctx.stroke();
      }
    }

    // 连线
    for (const n of shown) {
      const p = n.parent;
      if (!p) continue;
      const on = path && path.has(n) && path.has(p);
      let a = n.kind === 'sup' || n.kind === 'supset' ? 0.22 : 0.34;
      if (path) a = on ? 0.9 : 0.06; else if (n.kind === 'row' && !lit(n.row)) a = 0.12;
      ctx.strokeStyle = on ? col(n, a, 50) : (c.dark ? `rgba(210,220,235,${a})` : `rgba(60,64,67,${a})`);
      ctx.lineWidth = px(on ? 2 : n.depth <= 2 ? 1.4 : 1) * Math.min(1, Math.max(0.6, k));
      ctx.setLineDash(n.kind === 'supset' || n.kind === 'sup' ? [px(4), px(4)] : []);
      ctx.beginPath();
      if (gv.mode === 'tree') {           // 导图：横向 S 形，像思维导图的分支
        const x0 = p.x + p.r;
        const x1 = n.x - n.r;
        const mx = x0 + (x1 - x0) * 0.5;
        ctx.moveTo(x0, p.y);
        ctx.bezierCurveTo(mx, p.y, mx, n.y, x1, n.y);
      } else {                             // 星图：沿半径弯一点
        const mr = (Math.hypot(p.x, p.y) + Math.hypot(n.x, n.y)) / 2;
        const a1 = Math.atan2(n.y, n.x);
        ctx.moveTo(p.x, p.y);
        if (p.depth === 0) ctx.lineTo(n.x, n.y);
        else ctx.quadraticCurveTo(Math.cos(a1) * mr, Math.sin(a1) * mr, n.x, n.y);
      }
      ctx.stroke();
    }
    ctx.setLineDash([]);

    // 同省：悬停单品或供应商时，把同一个省的连出来
    if (lead && lead.prov) {
      ctx.setLineDash([px(2), px(5)]);
      ctx.strokeStyle = c.dark ? 'rgba(200,200,255,.55)' : 'rgba(66,133,244,.55)';
      ctx.lineWidth = px(1.2);
      for (const n of shown) {
        if (n === lead || n.prov !== lead.prov) continue;
        ctx.beginPath(); ctx.moveTo(lead.x, lead.y); ctx.lineTo(n.x, n.y); ctx.stroke();
      }
      ctx.setLineDash([]);
    }

    // 节点
    for (const n of shown) {
      const fade = n.fade ?? 1;
      const dim = dimNode(n);
      const a = (dim ? 0.18 : 1) * fade;
      const agg = ['root', 'cat', 'group', 'variety', 'supset'].includes(n.kind);
      if (n === sel) { ctx.fillStyle = col(n, 0.18 * fade); ctx.beginPath(); ctx.arc(n.x, n.y, n.r + px(9), 0, Math.PI * 2); ctx.fill(); }
      if (empty(n)) {                      // 还没调研：空心虚线圈
        ctx.setLineDash([px(3), px(3)]);
        ctx.strokeStyle = col(n, a); ctx.lineWidth = px(2);
        ctx.fillStyle = c.bg;
        ctx.beginPath(); ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
        ctx.setLineDash([]);
      } else if (n.kind === 'sup') {
        const s = n.r * 1.2;
        ctx.fillStyle = col(n, a);
        ctx.beginPath(); ctx.moveTo(n.x, n.y - s); ctx.lineTo(n.x + s, n.y); ctx.lineTo(n.x, n.y + s); ctx.lineTo(n.x - s, n.y); ctx.closePath(); ctx.fill();
      } else if (n.kind === 'row') {
        const on = lit(n.row);
        ctx.fillStyle = on ? col(n, a) : c.bg;
        ctx.strokeStyle = col(n, on ? a : a * 0.7);
        ctx.lineWidth = px(1.3);
        ctx.beginPath(); ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2); ctx.fill(); ctx.stroke();
      } else {
        ctx.fillStyle = col(n, a);
        ctx.beginPath(); ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2); ctx.fill();
      }
      // 汇总节点：外圈一道弧 = 这一支这个月有货的占比
      if (agg && n.kind !== 'supset' && n.rows.length) {
        const ringR = n.r + px(3.5) + 1.5;
        ctx.lineWidth = Math.max(px(2.5), 2.5);
        ctx.strokeStyle = c.dark ? `rgba(255,255,255,${0.12 * fade})` : `rgba(60,64,67,${0.1 * fade})`;
        ctx.beginPath(); ctx.arc(n.x, n.y, ringR, 0, Math.PI * 2); ctx.stroke();
        const f = share(n);
        if (f > 0) {
          ctx.strokeStyle = col(n, (dim ? 0.3 : 1) * fade, 42);
          ctx.lineCap = 'round';
          ctx.beginPath(); ctx.arc(n.x, n.y, ringR, -Math.PI / 2, -Math.PI / 2 + Math.PI * 2 * f); ctx.stroke();
          ctx.lineCap = 'butt';
        }
      }
      // 背书不够：右上角一个红点
      if (weak(n)) {
        ctx.fillStyle = c.red;
        ctx.beginPath(); ctx.arc(n.x + n.r * 0.8, n.y - n.r * 0.8, Math.max(px(2.6), 2.6), 0, Math.PI * 2); ctx.fill();
      }
      // 收着的节点：中间写下一级有几个
      if (agg && n.children.length && !gv.open.has(n.id) && n.r * k > 9) {
        ctx.fillStyle = '#fff';
        ctx.font = `600 ${Math.min(n.r * 0.9, px(12))}px "Google Sans", sans-serif`;
        ctx.textAlign = 'center'; ctx.textBaseline = 'middle';
        ctx.fillText(`+${n.children.length}`, n.x, n.y + 0.5);
      }
    }

    // 字：一律正着横写。星图里写在节点朝外的一侧；挤在一起的先让给层级高的、悬停和选中的那一支，其余放大了再显示
    ctx.textBaseline = 'middle';
    const boxes = [];
    const hit = (bx) => boxes.some((o) => bx.x0 < o.x1 && bx.x1 > o.x0 && bx.y0 < o.y1 && bx.y1 > o.y0);
    const order = [...shown].sort((p1, p2) => ((path && path.has(p2)) - (path && path.has(p1))) || p1.depth - p2.depth);
    for (const n of order) {
      const fade = n.fade ?? 1;
      const forced = path && path.has(n);
      const need = { root: 0, cat: 0, group: 0.3, supset: 0.4, variety: 0.5, row: 0.75, sup: 0.75 }[n.kind];
      if (!forced && k < need) continue;
      const size = { root: 15, cat: 14.5, group: 12.5, supset: 12, variety: 12, row: 11.5, sup: 11 }[n.kind];
      const fs = px(Math.max(size, 10));
      ctx.font = `${n.depth <= 1 ? 600 : 500} ${fs}px "Google Sans", "PingFang SC", system-ui, sans-serif`;
      let text = n.label.length > 14 ? `${n.label.slice(0, 13)}…` : n.label;
      if (n.kind !== 'row' && n.kind !== 'sup' && n.kind !== 'root' && n.rows.length) text += `  ${n.rows.length}`;
      if (empty(n)) text += ' · 待调研';
      const w = ctx.measureText(text).width;
      const gap = n.r + px(7);
      let x = n.x;
      let y = n.y;
      let align = 'left';
      const inner = gv.open.has(n.id) && n.children.length;
      if (gv.mode === 'tree') {
        if (n.depth === 0 || inner) { align = 'right'; x = n.x - gap; }   // 导图：展开的节点字写在左边，右边留给分支
        else x = n.x + gap;
      } else if (n.depth === 0 || inner) {
        align = 'center'; y = n.y + gap + fs * 0.45;                       // 中心和展开的节点：字放正下方
      } else {
        const cx = Math.cos(n.angle);
        const sy = Math.sin(n.angle);
        if (Math.abs(cx) < 0.35) { align = 'center'; y = n.y + (sy > 0 ? 1 : -1) * (gap + fs * 0.45); }   // 正上、正下：字居中放在外侧
        else if (cx > 0) x = n.x + gap;
        else { align = 'right'; x = n.x - gap; }
      }
      const x0 = align === 'left' ? x : align === 'right' ? x - w : x - w / 2;
      const box = { x0: x0 - px(2), x1: x0 + w + px(2), y0: y - fs * 0.62, y1: y + fs * 0.62 };
      if (n.depth > 1 && !forced && hit(box)) continue;
      boxes.push(box);
      const dim = dimNode(n);
      ctx.globalAlpha = (dim ? 0.35 : 1) * fade;
      ctx.lineWidth = px(4);
      ctx.lineJoin = 'round';
      ctx.strokeStyle = c.bg;
      ctx.fillStyle = n.depth <= 1 ? col(n, 1, 38) : n.kind === 'row' && !lit(n.row) ? c.ink3 : c.ink;
      ctx.textAlign = align;
      ctx.strokeText(text, x, y); ctx.fillText(text, x, y);
      ctx.globalAlpha = 1;
    }
  }

  function frame() {
    raf = 0;
    if (!t) return;
    let moving = false;
    for (const n of shown) {
      const dx = n.tx - n.x;
      const dy = n.ty - n.y;
      if (Math.abs(dx) > 0.2 || Math.abs(dy) > 0.2) { n.x += dx * 0.16; n.y += dy * 0.16; moving = true; } else { n.x = n.tx; n.y = n.ty; }
      if ((n.fade ?? 1) < 1) { n.fade = Math.min(1, (n.fade || 0) + 0.08); moving = true; }
    }
    draw();
    zoomTxt.textContent = `${Math.round(gv.cam.k * 100)}%`;
    if (moving) raf = requestAnimationFrame(frame);
  }
  function kick() { if (!raf) raf = requestAnimationFrame(frame); }

  // ----- 选中、展开 -----
  function nodeAt(sx, sy) {
    const p = toWorld(sx, sy);
    let best = null;
    let bd = Infinity;
    for (const n of shown) {
      const d = Math.hypot(n.x - p.x, n.y - p.y);
      if (d < n.r + 7 / gv.cam.k && d < bd) { best = n; bd = d; }
    }
    return best;
  }
  function choose(n, { toggle = false } = {}) {
    if (!n) { gv.focus = null; sheet.row = null; invalidate(); kick(); return; }
    if (toggle && n.children.length) {
      if (gv.open.has(n.id)) { gv.open.delete(n.id); const shut = (x) => { gv.open.delete(x.id); x.children.forEach(shut); }; n.children.forEach(shut); }
      else gv.open.add(n.id);
      relayout(n);
    }
    // 收起的节点里也能找到：一路展开到它
    for (let p = n.parent; p; p = p.parent) if (!gv.open.has(p.id)) { gv.open.add(p.id); relayout(); }
    gv.focus = n.id;
    sheet.row = n.kind === 'row' ? n.row.id : null;
    sheet.sure = false;
    invalidate();
    if (!toggle) requestAnimationFrame(() => { const k = Math.max(gv.cam.k, 0.9); fly({ k, x: -n.tx * k - sideW() / 2, y: -n.ty * k }); });
    else requestAnimationFrame(() => {    // 点开后详情面板盖住了它：镜头往左挪，让它露在面板左边
      const sx = W / 2 + gv.cam.x + n.tx * gv.cam.k;
      const edge = W - sideW() - 120;
      if (sx > edge) fly({ k: gv.cam.k, x: gv.cam.x - (sx - edge) - 60, y: gv.cam.y });
    });
  }
  function expandAll(on) {
    gv.open = new Set(['root']);
    const walk = (n) => { if (n.children.length && (on || n.depth < 1)) { gv.open.add(n.id); n.children.forEach(walk); } };
    walk(t.root);
    if (!on) for (const c of t.root.children) gv.open.add(c.id);
    relayout();
    requestAnimationFrame(() => fit(true));
  }

  // ----- 指针 -----
  const pts = new Map();
  let drag = null;
  let pinch = null;
  cvs.addEventListener('pointerdown', (e) => {
    cvs.setPointerCapture(e.pointerId);
    pts.set(e.pointerId, { x: e.offsetX, y: e.offsetY });
    if (pts.size === 2) { const [a, b] = [...pts.values()]; pinch = { d: Math.hypot(a.x - b.x, a.y - b.y), k: gv.cam.k }; drag = null; return; }
    drag = { sx: e.offsetX, sy: e.offsetY, cx: gv.cam.x, cy: gv.cam.y, moved: false };
    cancelAnimationFrame(flight);
  });
  cvs.addEventListener('pointermove', (e) => {
    if (pts.has(e.pointerId)) pts.set(e.pointerId, { x: e.offsetX, y: e.offsetY });
    if (pinch && pts.size === 2) {
      const [a, b] = [...pts.values()];
      zoomAt((Math.hypot(a.x - b.x, a.y - b.y) / pinch.d) * pinch.k / gv.cam.k, (a.x + b.x) / 2, (a.y + b.y) / 2);
      return;
    }
    if (drag) {
      const dx = e.offsetX - drag.sx;
      const dy = e.offsetY - drag.sy;
      if (Math.abs(dx) + Math.abs(dy) > 4) drag.moved = true;
      if (drag.moved) { gv.cam.x = drag.cx + dx; gv.cam.y = drag.cy + dy; cvs.style.cursor = 'grabbing'; tip.hidden = true; kick(); return; }
    }
    const n = nodeAt(e.offsetX, e.offsetY);
    cvs.style.cursor = n ? 'pointer' : 'grab';
    const id = n ? n.id : null;
    if (id !== gv.hover) { gv.hover = id; kick(); }
    if (n) {
      tip.hidden = false;
      tip.replaceChildren(h('small', null, LEVEL[n.kind]), h('b', null, n.label), ...tipLines(n).map((x) => h('span', null, x)));
      tip.style.transform = `translate(${Math.min(W - 260, e.offsetX + 16)}px, ${Math.min(H - 120, e.offsetY + 16)}px)`;
    } else tip.hidden = true;
  });
  const up = (e) => {
    pts.delete(e.pointerId);
    if (pts.size < 2) pinch = null;
    if (!drag) return;
    if (!drag.moved) { const n = nodeAt(e.offsetX, e.offsetY); choose(n, { toggle: Boolean(n) }); }
    drag = null;
    cvs.style.cursor = 'grab';
  };
  cvs.addEventListener('pointerup', up);
  cvs.addEventListener('pointercancel', up);
  cvs.addEventListener('pointerleave', () => { if (gv.hover) { gv.hover = null; kick(); } tip.hidden = true; });
  cvs.addEventListener('wheel', (e) => {
    e.preventDefault();
    if (e.ctrlKey || e.metaKey || (!e.shiftKey && Math.abs(e.deltaX) < 1 && Math.abs(e.deltaY) >= 40)) zoomAt(Math.exp(-e.deltaY * (e.ctrlKey ? 0.01 : 0.0018)), e.offsetX, e.offsetY);
    else { gv.cam.x -= e.deltaX; gv.cam.y -= e.deltaY; kick(); }
  }, { passive: false });
  cvs.addEventListener('keydown', (e) => {
    if (e.key === '+' || e.key === '=') zoomBy(1.2);
    else if (e.key === '-') zoomBy(1 / 1.2);
    else if (e.key === '0') fit(true);
  });
  search.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' || e.isComposing || e.keyCode === 229 || !t) return;
    const q = search.value.trim();
    if (!q) return;
    const all = [...t.byId.values()];
    const n = all.find((x) => x.label === q) || all.find((x) => x.label.includes(q)) || all.find((x) => x.kind === 'row' && x.row.origin.includes(q));
    if (n) choose(n);
  });

  new ResizeObserver(() => {
    const r = root.getBoundingClientRect();
    if (!r.width) return;
    const dpr = window.devicePixelRatio || 1;
    const first = !W;
    W = r.width; H = r.height;
    cvs.width = Math.round(W * dpr); cvs.height = Math.round(H * dpr);
    cvs.style.width = `${W}px`; cvs.style.height = `${H}px`;
    palette = null;
    if (first && t) fit(false);
    kick();
  }).observe(root);
  new MutationObserver(() => { palette = null; kick(); }).observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });

  function tipLines(n) {
    const m = month();
    if (n.kind === 'row') {
      const r = n.row;
      return [`${r.origin}`, `${r.season.text}`, `${inMonth(r, m) ? `${m} 月有货` : `${m} 月不在季`} · 8 条满足 ${r.score} 条`];
    }
    if (n.kind === 'sup') return [`${n.sup.region} · 非遗「${n.sup.product}」`, n.sup.level];
    if (n.kind === 'supset') return [`${n.children.length} 家`];
    const on = n.rows.filter((r) => inMonth(r, m)).length;
    const good = n.rows.filter((r) => r.score >= 5).length;
    if (!n.rows.length) return ['还没有单品进选品表', n.sups.length ? `有 ${n.sups.length} 家非遗供应商可以先查` : '点一下让 Agent 去查'];
    return [`${n.rows.length} 个单品产区 · ${m} 月有货 ${on} 个`, `满足 5 条以上 ${good} 个${weak(n) ? '，背书不够' : ''}`, n.children.length && !gv.open.has(n.id) ? '点一下展开下一级' : ''].filter(Boolean);
  }

  // ----- 详情 -----
  function clusterDetail(n) {
    const m = month();
    const rows = [...n.rows].sort((a, b) => lit(b) - lit(a) || b.score - a.score);
    const on = rows.filter((r) => inMonth(r, m));
    const good = rows.filter((r) => r.score >= 5);
    const kids = n.children.filter((c) => c.kind !== 'row' && c.kind !== 'sup');
    const crumbs = [];
    for (let p = n.parent; p && p.kind !== 'root'; p = p.parent) crumbs.unshift(p);
    // 一年 12 个月各有几个有货，看出这一支的空档
    const per = Array.from({ length: 12 }, (_, i) => rows.filter((r) => inMonth(r, i + 1)).length);
    const top = Math.max(1, ...per);
    const gaps = per.map((v, i) => (v ? null : i + 1)).filter(Boolean);
    return [
      h('header', { class: 'dt-head gv-dt-head', style: { '--h': n.hue } },
        h('p', { class: 'kicker' }, crumbs.length ? crumbs.map((p, i) => [i > 0 && ' / ', h('button', { type: 'button', class: 'gv-crumb', onclick: () => choose(p) }, p.label)]) : LEVEL[n.kind]),
        h('button', { class: 'dt-close', type: 'button', 'aria-label': '关掉详情', onclick: () => choose(null) }, icon('cross', 16)),
        h('h3', null, n.label),
        h('div', { class: 'gv-stats' },
          h('span', null, h('b', null, String(rows.length)), '个单品产区'),
          h('span', null, h('b', null, String(on.length)), `${m} 月有货`),
          h('span', { class: good.length ? '' : 'bad' }, h('b', null, String(good.length)), '满足 5 条以上'),
          n.sups.length > 0 && h('span', null, h('b', null, String(n.sups.length)), '家非遗供应商'))),
      rows.length > 0 && h('section', { class: 'dt' }, h('h4', null, '一年里每个月有几个有货'),
        h('div', { class: 'gv-bars' }, per.map((v, i) => h('button', { type: 'button', class: i + 1 === m ? 'now' : '', title: `${i + 1} 月 ${v} 个`, 'aria-pressed': String(i + 1 === m), onclick: () => { gv.month = i + 1; invalidate(); kick(); } },
          h('i', { style: { height: `${(v / top) * 100}%` } }), h('small', null, String(i + 1))))),
        gaps.length > 0 && h('p', { class: 'gv-gap' }, `${gaps.join('、')} 月一个都没有，是空档。`)),
      kids.length > 0 && h('section', { class: 'dt' }, h('h4', null, `下一级 · ${LEVEL[kids[0].kind]}`),
        h('div', { class: 'gv-kids' }, kids.map((x) => h('button', { type: 'button', class: `gv-kid${weak(x) ? ' weak' : ''}`, style: { '--h': x.hue }, onclick: () => choose(x, { toggle: !gv.open.has(x.id) }) },
          h('i', { style: { '--p': `${Math.round(share(x) * 100)}%` } }), x.label, h('small', null, x.kind === 'supset' ? `${x.children.length} 家` : `${x.rows.filter((r) => inMonth(r, m)).length}/${x.rows.length}`))))),
      rows.length > 0 && h('section', { class: 'dt' }, h('h4', null, `单品 × 产区 · ${m} 月有货的排前面`),
        h('ul', { class: 'gv-rows' }, rows.slice(0, 30).map((r) => h('li', { class: lit(r) ? '' : 'off' },
          h('button', { type: 'button', onclick: () => choose(t.byId.get(`r:${r.id}`)) },
            h('b', { class: `gv-score s${Math.min(8, r.score)}` }, String(r.score)),
            h('span', null, h('strong', null, r.name), h('small', null, `${r.origin} · ${r.season.text}`)),
            h('em', { class: `gv-state ${r.state.status}` }, r.state.label))))),
        rows.length > 30 && h('p', { class: 'muted' }, `还有 ${rows.length - 30} 个，去选品表里看。`)),
      n.sups.length > 0 && n.kind === 'cat' && h('section', { class: 'dt' }, h('h4', null, '非遗供应商'),
        h('ul', { class: 'gv-rows' }, n.sups.slice(0, 20).map((s) => h('li', null,
          h('button', { type: 'button', onclick: () => choose(t.byId.get(`s:${s.id}`)) },
            h('b', { class: 'gv-score sup' }, s.level.includes('国家') ? '国' : s.level.includes('省') ? '省' : '市'),
            h('span', null, h('strong', null, s.supplier), h('small', null, `${s.region} · ${s.product}`))))))),
      n.kind !== 'root' && n.kind !== 'supset' && h('section', { class: 'dt gv-ask' },
        h('p', null, !rows.length ? '这一类还没调研。' : gaps.length ? `补上 ${gaps.slice(0, 3).join('、')} 月的空档？` : good.length < rows.length / 2 ? '一半以上的背书还不够。' : '想再找找别的产区？'),
        h('button', { type: 'button', class: 'cv-pill', onclick: () => actions.askAgent(askFor(n, gaps, rows)) }, !rows.length ? `让 Agent 调研「${n.label}」` : gaps.length ? '让 Agent 找空档月份的产区' : `让 Agent 补全「${n.label}」`)),
    ];
  }
  function askFor(n, gaps, rows) {
    if (!rows.length) return `${n.label}有哪些核心单品和产区？各自什么时候上市、有什么背书？${n.sups.length ? `先看非遗目录里的 ${n.sups.slice(0, 3).map((s) => s.product).join('、')}。` : ''}`;
    if (gaps.length) return `${n.label}在 ${gaps.join('、')} 月有哪些产区能供货？各自的上市期和背书是什么？`;
    return `${n.label}还有哪些核心产区没进选品表？各自什么时候上市、有什么背书？`;
  }

  function dockLine() {
    const f = gv.focus && t.byId.get(gv.focus);
    const m = month();
    if (!f) {
      const holes = t.root.children.filter((c) => !c.rows.length).map((c) => c.label);
      const on = data.rows.filter((r) => inMonth(r, m)).length;
      return { text: `${m} 月有货 ${on} 个${holes.length ? `，${holes.join('、')}还没调研` : ''}。`,
        acts: [holes.length && [`调研${holes[0]}`, `${holes[0]}有哪些核心单品和产区？各自什么时候上市、有什么背书？`],
          [`${m} 月搭一组`, `从选品表里 ${m} 月有货的单品中，搭一组 4～6 个的时令组合，说说每个为什么选、后面谁来接档。`]].filter(Boolean) };
    }
    if (f.kind === 'row') {
      const r = f.row;
      const todo = data.conditions.filter((c) => r.checks[c.key].status === 'todo').map((c) => c.label);
      return { text: `「${r.name}」满足 ${r.score}/8 条，${r.state.label}。${todo.length ? `还有 ${todo.length} 条没查。` : ''}`,
        acts: [['补背书', `把${r.name}（${r.origin}）没查的背书补上：${todo.join('、') || '非遗、有机或获奖、高端渠道'}。`], ['看真实口碑', `${r.name}（${r.origin}）的真实口碑怎么样？`]] };
    }
    if (f.kind === 'sup') return { text: `${f.sup.supplier}，${f.sup.level}非遗「${f.sup.product}」。电话没核实过，联系前先确认。`, acts: [['查查这家', `查一下${f.sup.supplier}（${f.sup.region}）的资质、供货能力和合作过的渠道。`]] };
    const on = f.rows.filter((r) => inMonth(r, m)).length;
    return { text: f.rows.length ? `「${f.label}」${f.rows.length} 个单品产区，${m} 月有货 ${on} 个。` : `「${f.label}」还没调研。`, acts: [] };
  }

  // ----- 每次重画 -----
  return function drawGraph() {
    data = sheet.data;
    if (!data || !cv.heritage) { mascot.dataset.state = 'think'; return; }
    const k = `${sheet.stamp}|${cv.heritage.length}`;
    if (k !== key) {
      const first = !t;
      key = k;
      const old = t;
      t = build(data, cv.heritage);
      if (old) for (const n of t.byId.values()) { const o = old.byId.get(n.id); if (o && o.x !== undefined) { n.x = o.x; n.y = o.y; } }
      if (!gv.open) { gv.open = new Set(['root', ...t.root.children.map((c) => c.id)]); }
      relayout();
      if (first) for (const n of shown) { n.x = 0; n.y = 0; n.fade = 0; }   // 第一次从中心炸开
      requestAnimationFrame(() => fit(!first));
    }
    const seg = `${gv.mode}`;
    if (modeSeg._key !== seg) {
      modeSeg._key = seg;
      modeSeg.replaceChildren(...[['radial', '星图'], ['tree', '导图']].map(([m, label]) => h('button', { type: 'button', role: 'tab', 'aria-selected': String(gv.mode === m), onclick: () => {
        if (gv.mode === m) return;
        gv.mode = m; prefs.set('graph-mode', m); relayout(); invalidate(); requestAnimationFrame(() => fit(true));
      } }, label)));
    }
    const ck = `${gv.showSup}|${gv.strong}`;
    if (chips._key !== ck) {
      chips._key = ck;
      chips.replaceChildren(
        h('button', { type: 'button', class: 'cv-chip', 'aria-pressed': String(gv.showSup), onclick: () => { gv.showSup = !gv.showSup; relayout(); invalidate(); } }, '非遗供应商'));
    }
    const m = month();
    const nowM = new Date(`${data.today}T00:00:00`).getMonth() + 1;
    if (months._key !== `${m}`) {
      months._key = `${m}`;
      months.replaceChildren(h('span', null, '看哪个月有货'), ...Array.from({ length: 12 }, (_, i) => i + 1).map((x) =>
        h('button', { type: 'button', class: x === nowM ? 'now' : '', 'aria-pressed': String(m === x), title: x === nowM ? '本月' : '', onclick: () => { gv.month = x; invalidate(); kick(); } }, `${x}`)), legendBtn);
    }
    if (!legend.childElementCount) {
      legend.append(
        h('span', { class: 'lg ring' }, h('i'), '外圈弧：这个月有货的占比'),
        h('span', { class: 'lg off' }, h('i'), '空心：这个月不在季'),
        h('span', { class: 'lg weak' }, h('i'), '红点：没有满足 5 条以上的'),
        h('span', { class: 'lg hole' }, h('i'), '虚线圈：还没调研'),
        h('span', { class: 'lg sup' }, h('i'), '菱形：非遗供应商'));
    }
    // 详情
    const f = gv.focus && t.byId.get(gv.focus);
    const row = sheet.row && data.rows.find((r) => r.id === sheet.row);
    const sk = row ? `r|${sheet.stamp}|${row.id}|${sheet.sure}` : f ? `n|${f.id}|${sheet.stamp}|${m}|${gv.strong}|${gv.open.has(f.id)}` : '';
    const wasHidden = side.hidden;
    side.hidden = !sk;
    if (side._key !== sk) {
      side._key = sk;
      const keep = side._node === (f && f.id) ? side.scrollTop : 0;
      side._node = f && f.id;
      if (row) side.replaceChildren(...[detail(row, data, axisFor(data), { review, sure: sheet.sure })].flat(Infinity).filter(Boolean));
      else if (f && f.kind === 'sup') side.replaceChildren(...[supplierDetail(f.sup, data, { close: () => choose(null), open: (id) => choose(t.byId.get(`r:${id}`)) })].flat(Infinity).filter(Boolean));
      else if (f) side.replaceChildren(...[clusterDetail(f)].flat(Infinity).filter(Boolean));
      side.scrollTop = keep;
    }
    if (wasHidden !== side.hidden) root.classList.toggle('side-open', !side.hidden);
    if (!row && f && f.kind === 'row') { gv.focus = null; kick(); }      // 详情里点了关掉
    const line = dockLine();
    if (say.textContent !== line.text) {
      say.textContent = line.text;
      sayActs.replaceChildren(...line.acts.map(([label, prompt]) => h('button', { type: 'button', class: 'cv-pill', onclick: () => actions.askAgent(prompt) }, label)));
      dock.classList.remove('says'); void dock.offsetWidth; dock.classList.add('says');
      mascot.dataset.state = f ? 'happy' : 'idle';
    }
    kick();
  };
}
