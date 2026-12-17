// 调研画布：把选品表摊在一张可以无限拖动、缩放的画布上。
// 横轴是月份（1–12 月，再接次年 1–3 月，跨年的上市期不用折断）；竖着一级品类一块区、二级分类一条泳道、三级品种一行，
// 每张卡片是一个「单品 × 产区」，左右位置和宽度就是它的上市期。右边是《全国非遗食材目录》的供应商，和同名单品连线。

import { h, icon, svg } from './dom.js';
import { agentAvatar, setMood } from './avatar.js';
import { detail, scoreBox, STATUS, tagsOf } from './row.js';
import { api } from './session.js';
import { loadTable, review, sheet } from './table.js';
import { actions, invalidate, ui } from './ui.js';

const COL = 196;              // 一个月多宽
const MONTHS = 15;            // 1–12 月 + 次年 1–3 月
const LEFT = 236;             // 左边写品种名的地方
const GRID_W = MONTHS * COL;
const SUP_X = LEFT + GRID_W + 140;
const SUP_W = 312;
const CARD_H = 86;
const CARD_GAP = 10;
const ZONE_HEAD = 132;
const LANE_HEAD = 52;
const WORLD_W = SUP_X + SUP_W + 80;
const HUES = { 柑橘类: 32, 浆果类: 345, 仁果类: 8, 核果类: 285, 热带水果: 48, 瓜果类: 128, 特色鲜果: 182 };
const FALLBACK_HUES = [212, 262, 160, 18, 300, 90];

export const cv = {
  heritage: null,
  month: null,            // 点了月份：不在季的卡片变淡
  strong: false,          // 只亮满足 5 条以上的
  supplier: null,         // 点开的供应商
  hover: null,
  cam: { x: 40, y: 20, k: 0.62 },
  fitted: false,
};

export async function loadCanvas() {
  if (!sheet.data) loadTable();
  if (!cv.heritage) {
    try { cv.heritage = (await api('/api/heritage')).items; } catch (err) { if (!err.quiet) ui.error = err.message; cv.heritage = []; }
    invalidate();
  }
}

// ---------- 摆放 ----------

const dim = (m) => new Date(2025, m, 0).getDate();
const mx = (md) => { const [m, d] = md.split('-').map(Number); return (m - 1 + (d - 1) / dim(m)) * COL; };
const mxEnd = (md) => { const [m, d] = md.split('-').map(Number); return (m - 1 + d / dim(m)) * COL; };

/** 上市期落在横轴上的 [左, 右]；跨年的右边接到次年。 */
function spanOf(s) {
  if (!s.start || s.all_year) return { a: 0, b: 12 * COL, year: true };
  const a = mx(s.start);
  let b = mxEnd(s.end);
  if (b <= a) b += 12 * COL;
  let peak = null;
  const best = s.peak || s.best;
  if (best && best[0] && best[1]) {
    let pa = mx(best[0]);
    let pb = mxEnd(best[1]);
    if (pa < a - COL) { pa += 12 * COL; }
    if (pb <= pa) pb += 12 * COL;
    peak = [Math.max(pa, a), Math.min(pb, b)];
  }
  return { a, b, peak };
}

const hueOf = (group, i) => HUES[group] ?? FALLBACK_HUES[i % FALLBACK_HUES.length];

function layout(data, heritage) {
  const cats = [...data.categories];
  for (const it of heritage) if (!cats.includes(it.category)) cats.push(it.category);
  const zones = [];
  const cards = [];
  const sups = [];
  let y = 0;
  cats.forEach((cat) => {
    const rows = data.rows.filter((r) => r.category === cat);
    const zone = { cat, y, rows: rows.length, lanes: [] };
    let cy = y + ZONE_HEAD;
    const groups = [...new Set(rows.map((r) => r.group))];
    groups.forEach((group, gi) => {
      const lane = { group, y: cy, hue: hueOf(group, gi), varieties: [] };
      cy += LANE_HEAD;
      const inLane = rows.filter((r) => r.group === group);
      for (const variety of [...new Set(inLane.map((r) => r.variety))]) {
        const items = inLane.filter((r) => r.variety === variety).map((r) => ({ row: r, ...spanOf(r.season) })).sort((p, q) => p.a - q.a);
        const ends = [];
        for (const it of items) {
          it.w = Math.max(it.b - it.a, 184);
          let t = ends.findIndex((e) => e + 12 <= it.a);
          if (t < 0) { t = ends.length; ends.push(0); }
          ends[t] = it.a + it.w;
          Object.assign(it, { x: LEFT + it.a, y: cy + t * (CARD_H + CARD_GAP), hue: lane.hue });
          cards.push(it);
        }
        const hgt = Math.max(1, ends.length) * (CARD_H + CARD_GAP);
        lane.varieties.push({ variety, y: cy, h: hgt, n: items.length });
        cy += hgt + 8;
      }
      lane.h = cy - lane.y;
      zone.lanes.push(lane);
      cy += 18;
    });
    if (!rows.length) cy += 150;                    // 空区：留地方放「让 Agent 去查」
    let sy = y + ZONE_HEAD;
    const mine = heritage.filter((it) => it.category === cat).sort((p, q) => q.rank - p.rank || p.region.localeCompare(q.region, 'zh'));
    for (const it of mine) {
      sups.push({ it, x: SUP_X, y: sy });
      sy += 146;
    }
    zone.h = Math.max(cy, sy) - y + 40;
    zone.sups = mine.length;
    zones.push(zone);
    y += zone.h + 60;
  });
  return { zones, cards, sups, height: y };
}

// ---------- 画 ----------

function cardEl(c, i, data) {
  const r = c.row;
  const level = r.score >= 5 ? 'many' : r.score >= 3 ? 'some' : 'few';
  const rail = h('div', { class: 'cv-rail' },
    h('i', { class: c.year ? 'on year' : 'on', style: { left: `${c.a - (c.x - LEFT)}px`, width: `${c.b - c.a}px` } }),
    c.peak && h('i', { class: 'best', style: { left: `${c.peak[0] - (c.x - LEFT)}px`, width: `${c.peak[1] - c.peak[0]}px` } }));
  const dots = h('span', { class: 'cv-dots', 'aria-hidden': 'true' }, data.conditions.map((cond) => h('i', { class: r.checks[cond.key].status, title: `${cond.label}：${STATUS[r.checks[cond.key].status]}` })));
  return h('button', {
    class: `cv-card ${level}`, type: 'button', dataset: { id: r.id },
    style: { left: `${c.x}px`, top: `${c.y}px`, width: `${c.w}px`, '--h': c.hue, '--i': Math.min(i, 40) },
    title: `${r.name}（${r.origin}）${r.season.text}`,
    onclick: (e) => { e.stopPropagation(); pick(r.id); },
    onpointerenter: () => hover(r.id), onpointerleave: () => hover(null),
  },
  h('span', { class: 'cv-top' }, h('b', null, r.name), scoreBox(r)),
  h('span', { class: 'cv-sub' }, r.origin),
  h('span', { class: 'cv-meta' }, dots, h('span', { class: `cv-st ${r.state.status}` }, r.state.label), tagsOf(r)),
  rail);
}

function supEl(s) {
  const it = s.it;
  return h('button', {
    class: `cv-sup r${it.rank}`, type: 'button', dataset: { sid: it.id }, style: { left: `${s.x}px`, top: `${s.y}px`, width: `${SUP_W}px` },
    onclick: (e) => { e.stopPropagation(); pickSupplier(it.id); }, onpointerenter: () => hover(`s:${it.id}`), onpointerleave: () => hover(null),
  },
  h('span', { class: 'cv-sup-top' }, h('b', null, it.product), h('em', null, it.level)),
  h('span', { class: 'cv-sup-name' }, it.supplier),
  h('span', { class: 'cv-sub' }, `${it.region} · ${it.kind}`),
  h('span', { class: 'cv-sup-scope' }, it.scope),
  it.rows.length > 0 && h('span', { class: 'cv-sup-link' }, icon('check', 12), `表里有 ${it.rows.length} 行`));
}

function zoneEl(z, data) {
  const parts = [
    h('div', { class: 'cv-zone-bg', style: { top: `${z.y}px`, height: `${z.h}px`, width: `${WORLD_W}px` } }),
    h('div', { class: 'cv-zone-head', style: { top: `${z.y + 28}px`, left: '40px' } },
      h('h2', null, z.cat),
      h('p', null, z.rows ? `${z.rows} 个单品产区 · ${z.lanes.length} 个二级分类` : '还没有单品', z.sups ? ` · 非遗供应商 ${z.sups} 家` : '')),
  ];
  if (z.sups) parts.push(h('div', { class: 'cv-sup-head', style: { top: `${z.y + 74}px`, left: `${SUP_X}px` } }, '非遗食材供应商'));
  if (!z.rows) {
    const eg = { 蔬菜: '菜心', 肉: '土鸡', 海鲜: '大黄鱼', 粮油: '香醋', 茶饮: '龙井' }[z.cat] || z.cat;
    parts.push(h('div', { class: 'cv-empty', style: { top: `${z.y + ZONE_HEAD}px`, left: `${LEFT}px` } },
      agentAvatar(56, 'idle'), h('div', null, h('b', null, `${z.cat}这块还空着`), h('p', null, `说一个单品，Agent 把它的产区一个个查出来，摆到画布上。`),
        h('button', { type: 'button', class: 'cv-pill', onclick: () => actions.askAgent(`${eg}有哪些核心产区？各自什么时候上市、有什么背书？填进选品表。`) }, icon('search', 14), `查查${eg}`))));
  }
  for (const lane of z.lanes) {
    parts.push(h('div', { class: 'cv-lane', style: { top: `${lane.y}px`, height: `${lane.h}px`, width: `${GRID_W + LEFT - 24}px`, '--h': lane.hue } },
      h('span', { class: 'cv-lane-name' }, lane.group, h('small', null, `${lane.varieties.reduce((n, v) => n + v.n, 0)}`))));
    for (const v of lane.varieties) {
      parts.push(h('div', { class: 'cv-var', style: { top: `${v.y}px`, height: `${v.h}px` } }, h('b', null, v.variety), h('small', null, `${v.n} 个产区`)));
    }
  }
  return parts;
}

function monthLines(height, today) {
  const t = new Date(`${today}T00:00:00`);
  const tx = LEFT + mx(`${t.getMonth() + 1}-${t.getDate()}`);
  return [
    ...Array.from({ length: MONTHS + 1 }, (_, i) => h('i', { class: `cv-col${i >= 12 ? ' next' : ''}${i === 12 ? ' wrap' : ''}`, style: { left: `${LEFT + i * COL}px`, height: `${height}px` } })),
    h('i', { class: 'cv-today', style: { left: `${tx}px`, height: `${height}px` } }),
  ];
}

// ---------- 镜头 ----------

let anim = 0;
function fly(to, ms = 560) {
  cancelAnimationFrame(anim);
  const from = { ...cv.cam };
  const t0 = performance.now();
  const reduce = document.hidden || window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const step = (now) => {
    const p = reduce ? 1 : Math.min(1, (now - t0) / ms);
    const e = 1 - (1 - p) ** 4;
    cv.cam = { x: from.x + (to.x - from.x) * e, y: from.y + (to.y - from.y) * e, k: from.k + (to.k - from.k) * e };
    applyCam();
    if (p < 1) anim = requestAnimationFrame(step);
  };
  anim = requestAnimationFrame(step);
}

let view = null;     // 由 createCanvas 填
let applyCam = () => {};

function zoomAt(f, sx, sy) {
  const k = Math.min(1.8, Math.max(0.12, cv.cam.k * f));
  const wx = (sx - cv.cam.x) / cv.cam.k;
  const wy = (sy - cv.cam.y) / cv.cam.k;
  cv.cam = { k, x: sx - wx * k, y: sy - wy * k };
  applyCam();
}

function focusBox(x, y, w, hgt, pad = 80) {
  const vw = view.clientWidth - (sideOpen() ? 440 : 0);
  const vh = view.clientHeight;
  const k = Math.min(1.25, Math.max(0.12, Math.min((vw - pad * 2) / w, (vh - pad * 2) / hgt)));
  fly({ k, x: (vw - w * k) / 2 - x * k, y: Math.max(76, (vh - hgt * k) / 2) - y * k });
}

const sideOpen = () => Boolean(sheet.row || cv.supplier);

// ---------- 选中 ----------

let board = null;
function pick(id) {
  cv.supplier = null;
  sheet.row = sheet.row === id ? null : id;
  sheet.sure = false;
  const c = board && board.cards.find((x) => x.row.id === id);
  if (c && sheet.row) focusBox(c.x - 120, c.y - 160, c.w + 240, CARD_H + 320, 40);
  invalidate();
}

function pickSupplier(id) {
  sheet.row = null;
  cv.supplier = cv.supplier === id ? null : id;
  invalidate();
}

function hover(id) {
  cv.hover = id;
  paintLinks();
}

let linkLayer = null;
function paintLinks() {
  if (!linkLayer || !board) return;
  const hot = new Set([sheet.row, cv.hover, cv.supplier && `s:${cv.supplier}`].filter(Boolean));
  linkLayer.replaceChildren();
  for (const s of board.sups) {
    for (const rid of s.it.rows) {
      const c = board.cards.find((x) => x.row.id === rid);
      if (!c) continue;
      const on = hot.has(rid) || hot.has(`s:${s.it.id}`);
      const x1 = c.x + c.w;
      const y1 = c.y + CARD_H / 2;
      const x2 = s.x;
      const y2 = s.y + 60;
      const mid = (x1 + x2) / 2;
      linkLayer.append(svg('path', { d: `M${x1} ${y1}C${mid} ${y1} ${mid} ${y2} ${x2} ${y2}`, class: on ? 'on' : '' }));
    }
  }
}

// ---------- Agent 说的话 ----------

/** 画布底部的问话框：筛选、搭组合、补调研这类事都交给 Agent，画布只负责看。 */
export function askBar(hint) {
  const input = h('input', { type: 'text', placeholder: hint, 'aria-label': '问 Agent', enterkeyhint: 'send' });
  const send = () => { const v = input.value.trim(); if (v) { input.value = ''; actions.askNow(v); } };
  input.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.isComposing) { e.preventDefault(); send(); } });
  return h('div', { class: 'cv-ask' }, input, h('button', { type: 'button', 'aria-label': '发给 Agent', onclick: send }, icon('send', 16)));
}

function dockSay(data) {
  const row = sheet.row && data.rows.find((r) => r.id === sheet.row);
  if (row) {
    const todo = data.conditions.filter((c) => row.checks[c.key].status === 'todo');
    return {
      mood: 'happy',
      text: `「${row.name}」满足 ${row.score}/8 条，${row.state.label}。${todo.length ? `还有 ${todo.length} 条没查。` : '八条都查过了。'}`,
      acts: [
        todo.length > 0 && ['补查背书', `补查「${row.name}」（${row.origin}）的背书：${todo.map((c) => c.label).join('、')}。查到的填进选品表。`],
        ['看真实口碑', `${row.name}的真实口碑怎么样？江浙沪的人爱不爱吃？`],
        ['找别的产区', `${row.variety.replace(/[（(].*/, '')}还有哪些产区？各自什么时候上市？把表里没有的产区填进选品表。`],
      ].filter(Boolean),
    };
  }
  const sup = cv.supplier && cv.heritage.find((x) => x.id === cv.supplier);
  if (sup) {
    return {
      mood: 'think',
      text: `${sup.supplier}，${sup.level}「${sup.product}」。目录里的电话和地址还没核实过。`,
      acts: [['帮我核实这家', `核实《全国非遗食材目录》里的供应商「${sup.supplier}」：非遗「${sup.product}」（${sup.level}）的保护单位是不是它，联系电话 ${sup.phone}、地址 ${sup.address} 对不对，有没有地标授权、供过哪些高端渠道。附来源。`],
        ['找同类单品', `${sup.product}的核心产区有哪些？各自什么时候上市？填进选品表。`]],
    };
  }
  if (cv.month) {
    const n = data.rows.filter((r) => r.months.includes(cv.month)).length;
    return { mood: 'idle', text: `${cv.month} 月产地正在采收的有 ${n} 个，其余的先淡下去了。再点一次月份恢复。`,
      acts: [['搭一组时令组合', `从选品表里 ${cv.month} 月产地应季的单品中，搭一组 4～6 个的组合，说说每个为什么选、后面谁来接档。`]] };
  }
  return { mood: 'idle', text: '', acts: [['只看满足 5 条以上的', '选品表里满足 5 条以上背书的有哪些？按上市时间排一下。'], ['下个月上什么', '下个月产地应季、能接档的有哪些？']] };
}

// ---------- 组装 ----------

export function createCanvas(root) {
  const world = h('div', { class: 'cv-world' });
  linkLayer = svg('svg', { class: 'cv-links', width: WORLD_W, height: 100 });
  const ruler = h('div', { class: 'cv-ruler', 'aria-label': '月份' });
  const tabs = h('div', { class: 'cv-tabs', role: 'tablist', 'aria-label': '一级品类' });
  const field = h('input', { type: 'search', placeholder: '找单品、产区或供应商', 'aria-label': '在画布上找' });
  const tools = h('div', { class: 'cv-tools' },
    h('label', { class: 'cv-find' }, icon('search', 15), field));
  const zoomTxt = h('span', { class: 'cv-zoom-n num' });
  const zoom = h('div', { class: 'cv-zoom' },
    h('button', { type: 'button', 'aria-label': '缩小', onclick: () => zoomAt(1 / 1.25, view.clientWidth / 2, view.clientHeight / 2) }, icon('minus', 16)),
    zoomTxt,
    h('button', { type: 'button', 'aria-label': '放大', onclick: () => zoomAt(1.25, view.clientWidth / 2, view.clientHeight / 2) }, icon('plus', 16)),
    h('button', { type: 'button', 'aria-label': '看全部', title: '看全部', onclick: () => fitAll() }, icon('fit', 16)));
  const mini = h('canvas', { class: 'cv-mini', width: 200, height: 132, 'aria-label': '小地图：点一下跳过去' });
  const mascot = agentAvatar(64, 'idle', '时令选品 Agent');
  const sayText = h('p', { class: 'cv-say', role: 'status' });
  const sayActs = h('div', { class: 'cv-say-acts' });
  const dock = h('div', { class: 'cv-dock' }, mascot, h('div', { class: 'cv-bubble' }, sayText, sayActs, askBar('让 Agent 帮你筛、搭组合、补调研…')));
  const side = h('aside', { class: 'sheet-side cv-side', 'aria-label': '详情', hidden: true });
  const pins = h('div', { class: 'cv-pins', 'aria-hidden': 'true' });       // 往右拖远了，品种名钉在左边
  view = h('div', { class: 'cv-view', tabindex: '0' }, world);
  world.append(linkLayer);
  root.append(view, pins, ruler, h('div', { class: 'cv-head' }, tabs, tools), zoom, dock, side);

  applyCam = () => {
    const { x, y, k } = cv.cam;
    world.style.transform = `translate(${x}px, ${y}px) scale(${k})`;
    view.classList.toggle('far', k < 0.42);
    zoomTxt.textContent = `${Math.round(k * 100)}%`;
    for (const el of ruler.children) el.style.transform = `translateX(${(LEFT + Number(el.dataset.i) * COL) * k + x}px)`;
    ruler.style.setProperty('--cw', `${COL * k}px`);
    pins.classList.toggle('show', x + LEFT * k < 40 && k >= 0.3);
    for (const el of pins.children) {
      el.style.transform = `translateY(${Number(el.dataset.y) * k + y}px)`;
      el.style.height = `${Number(el.dataset.h) * k}px`;
    }
    if (mini.isConnected) drawMini();
  };

  function drawMini() {
    if (!board) return;
    const ctx = mini.getContext('2d');
    const s = mini.width / WORLD_W;                       // 按宽度缩，竖着跟着视口滚
    const { x, y, k } = cv.cam;
    const vy = ((-y + view.clientHeight / 2) / k) * s;
    const oy = Math.max(0, Math.min(board.height * s - mini.height, vy - mini.height / 2));
    const css = getComputedStyle(root);
    ctx.clearRect(0, 0, mini.width, mini.height);
    ctx.save();
    ctx.translate(0, -oy);
    ctx.fillStyle = css.getPropertyValue('--mini-zone').trim() || '#e8eaed';
    for (const z of board.zones) ctx.fillRect(0, z.y * s, WORLD_W * s, z.h * s);
    for (const c of board.cards) { ctx.fillStyle = `hsl(${c.hue} 70% 55%)`; ctx.fillRect(c.x * s, c.y * s, Math.max(1, c.w * s), Math.max(1, CARD_H * s)); }
    ctx.fillStyle = css.getPropertyValue('--mini-sup').trim() || '#9aa0a6';
    for (const sp of board.sups) ctx.fillRect(sp.x * s, sp.y * s, SUP_W * s, 120 * s);
    ctx.strokeStyle = css.getPropertyValue('--primary').trim() || '#0b57d0';
    ctx.lineWidth = 2;
    ctx.strokeRect((-x / k) * s, (-y / k) * s, (view.clientWidth / k) * s, (view.clientHeight / k) * s);
    ctx.restore();
    mini._oy = oy;
    mini._s = s;
  }

  function fitAll() { if (board) focusBox(0, 0, WORLD_W, Math.min(board.height, 2600), 40); }

  mini.addEventListener('click', (e) => {
    if (!mini._s) return;
    const r = mini.getBoundingClientRect();
    const wx = ((e.clientX - r.left) * (mini.width / r.width)) / mini._s;
    const wy = ((e.clientY - r.top) * (mini.height / r.height) + (mini._oy || 0)) / mini._s;
    const k = cv.cam.k;
    fly({ k, x: view.clientWidth / 2 - wx * k, y: view.clientHeight / 2 - wy * k }, 420);
  });

  // 拖动、双指缩放、滚轮
  const pts = new Map();
  let last = null;
  view.addEventListener('pointerdown', (e) => {
    if (e.target.closest('button, a, input')) return;
    cancelAnimationFrame(anim);
    view.setPointerCapture(e.pointerId);
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    last = null;
    view.classList.add('grabbing');
  });
  view.addEventListener('pointermove', (e) => {
    if (!pts.has(e.pointerId)) return;
    const prev = pts.get(e.pointerId);
    pts.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pts.size === 2) {
      const [a, b] = [...pts.values()];
      const d = Math.hypot(a.x - b.x, a.y - b.y);
      const r = view.getBoundingClientRect();
      if (last) zoomAt(d / last, (a.x + b.x) / 2 - r.left, (a.y + b.y) / 2 - r.top);
      last = d;
      return;
    }
    cv.cam.x += e.clientX - prev.x;
    cv.cam.y += e.clientY - prev.y;
    applyCam();
  });
  const up = (e) => { pts.delete(e.pointerId); last = null; if (!pts.size) view.classList.remove('grabbing'); };
  view.addEventListener('pointerup', up);
  view.addEventListener('pointercancel', up);
  view.addEventListener('click', (e) => {
    if (e.target === view || e.target === world || e.target.classList.contains('cv-zone-bg')) {
      if (sheet.row || cv.supplier) { sheet.row = null; cv.supplier = null; invalidate(); }
    }
  });
  view.addEventListener('wheel', (e) => {
    e.preventDefault();
    cancelAnimationFrame(anim);
    const r = view.getBoundingClientRect();
    if (e.ctrlKey || e.metaKey) zoomAt(Math.exp(-e.deltaY * 0.0045), e.clientX - r.left, e.clientY - r.top);
    else { cv.cam.x -= e.shiftKey ? e.deltaY : e.deltaX; cv.cam.y -= e.shiftKey ? 0 : e.deltaY; applyCam(); }
  }, { passive: false });
  view.addEventListener('keydown', (e) => {
    const step = 80;
    const moves = { ArrowLeft: [step, 0], ArrowRight: [-step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] };
    if (moves[e.key]) { cv.cam.x += moves[e.key][0]; cv.cam.y += moves[e.key][1]; applyCam(); e.preventDefault(); }
    if (e.key === '+' || e.key === '=') zoomAt(1.2, view.clientWidth / 2, view.clientHeight / 2);
    if (e.key === '-') zoomAt(1 / 1.2, view.clientWidth / 2, view.clientHeight / 2);
    if (e.key === '0') fitAll();
  });
  new ResizeObserver(() => applyCam()).observe(view);

  field.addEventListener('keydown', (e) => {
    if (e.key !== 'Enter' || e.isComposing || !board) return;
    const q = field.value.trim();
    if (!q) return;
    const c = board.cards.find((x) => `${x.row.name}${x.row.origin}${x.row.variety}`.includes(q));
    if (c) { pick(c.row.id); return; }
    const s = board.sups.find((x) => `${x.it.product}${x.it.supplier}${x.it.region}`.includes(q));
    if (s) { pickSupplier(s.it.id); focusBox(s.x - 200, s.y - 120, SUP_W + 400, 400, 40); }
  });

  let built = '';
  return () => {
    const data = sheet.data;
    setMood(mascot, data && cv.heritage ? dockSay(data).mood : 'think');
    if (!data || !cv.heritage) { sayText.textContent = 'Agent 正在把选品表摊开…'; return; }
    const key = `${sheet.stamp}|${cv.heritage.length}`;
    if (built !== key) {
      built = key;
      board = layout(data, cv.heritage);
      linkLayer.setAttribute('height', board.height);
      world.style.width = `${WORLD_W}px`;
      world.style.height = `${board.height}px`;
      world.replaceChildren(
        ...board.zones.flatMap((z) => zoneEl(z, data)),
        ...monthLines(board.height, data.today),
        linkLayer,
        ...board.cards.map((c, i) => cardEl(c, i, data)),
        ...board.sups.map((s) => supEl(s)),
      );
      ruler.replaceChildren(...Array.from({ length: MONTHS }, (_, i) => h('button', {
        type: 'button', class: `cv-m${i >= 12 ? ' next' : ''}`, dataset: { i, m: (i % 12) + 1 },
        onclick: () => { if (i < 12) { cv.month = cv.month === i + 1 ? null : i + 1; invalidate(); } },
      }, i >= 12 ? `次年 ${i - 11} 月` : `${i + 1} 月`)));
      pins.replaceChildren(...board.zones.flatMap((z) => z.lanes.flatMap((lane) => [
        h('div', { class: 'cv-pin lane', dataset: { y: lane.y, h: LANE_HEAD }, style: { '--h': lane.hue } }, lane.group),
        ...lane.varieties.map((v) => h('div', { class: 'cv-pin', dataset: { y: v.y, h: v.h }, style: { '--h': lane.hue } }, v.variety)),
      ])));
      tabs.replaceChildren(...board.zones.map((z) => h('button', { type: 'button', role: 'tab', onclick: () => focusBox(0, z.y, WORLD_W, Math.min(z.h, 1800), 40) },
        z.cat, h('small', null, z.rows || z.sups || 0))));
      if (!cv.fitted) {
        cv.fitted = true;
        const z = board.zones[0];
        requestAnimationFrame(() => {
          // 先看今天前后几个月：今天落在画面四成的位置
          const w = view.clientWidth;
          const k = Math.max(0.45, Math.min(0.9, (w - 40) / (LEFT + 8 * COL)));
          const t = new Date(`${data.today}T00:00:00`);
          const tx = LEFT + (t.getMonth() + 0.5) * COL;
          const x = Math.min(24, w * 0.42 - tx * k);
          const y = 132 - (z.y + ZONE_HEAD - 20) * k;
          cv.cam = { k: k * 0.8, x, y };
          applyCam();
          fly({ k, x, y }, 800);
        });
      }
      applyCam();
    }
    // 状态：选中、变淡、悬停
    for (const el of world.querySelectorAll('.cv-card')) {
      const r = data.rows.find((x) => x.id === el.dataset.id);
      el.classList.toggle('picked', sheet.row === r.id);
      el.classList.toggle('dim', Boolean((cv.month && !r.months.includes(cv.month)) || (cv.strong && r.score < 5)));
    }
    for (const el of world.querySelectorAll('.cv-sup')) el.classList.toggle('picked', cv.supplier === el.dataset.sid);
    for (const el of ruler.children) el.setAttribute('aria-pressed', String(Number(el.dataset.m) === cv.month && Number(el.dataset.i) < 12));
    paintLinks();

    const say = dockSay(data);
    const sayKey = `${say.text}|${say.acts.map((a) => a[0]).join()}`;
    if (dock._key !== sayKey) {
      dock._key = sayKey;
      sayText.textContent = say.text;
      sayText.hidden = !say.text;
      sayActs.replaceChildren(...say.acts.map(([label, prompt]) => h('button', { type: 'button', class: 'cv-pill', onclick: () => actions.askAgent(prompt) }, label)));
      dock.classList.remove('says');
      void dock.offsetWidth;          // 重新触发冒泡动画
      dock.classList.add('says');
    }

    // 右边详情
    const row = sheet.row && data.rows.find((r) => r.id === sheet.row);
    const sup = cv.supplier && cv.heritage.find((x) => x.id === cv.supplier);
    side.hidden = !row && !sup;
    const sideKey = row ? `r|${sheet.stamp}|${row.id}|${sheet.sure}` : sup ? `s|${sup.id}` : '';
    if (side._key !== sideKey) {
      side._key = sideKey;
      if (row) side.replaceChildren(...[detail(row, data, axisFor(data), { review, sure: sheet.sure })].flat(Infinity).filter(Boolean));
      else if (sup) side.replaceChildren(...supplierDetail(sup, data));
      side.scrollTop = 0;
    }
  };
}

export function axisFor(data) {
  const now = new Date(`${data.today}T00:00:00`);
  const from = new Date(now.getFullYear(), now.getMonth(), 1);
  const to = new Date(now.getFullYear() + 1, now.getMonth(), 1);
  return { from, to, now, months: Array.from({ length: 12 }, (_, i) => ((now.getMonth() + i) % 12) + 1), x: (d) => Math.min(1, Math.max(0, (d - from) / (to - from))) };
}

export function supplierDetail(it, data, { close = () => { cv.supplier = null; invalidate(); }, open = pick } = {}) {
  const linked = data.rows.filter((r) => it.rows.includes(r.id));
  const line = (label, value) => value && h('div', null, h('dt', null, label), h('dd', null, value));
  return [
    h('header', { class: 'dt-head' },
      h('p', { class: 'kicker' }, `${it.region} · ${it.kind}`),
      h('button', { class: 'dt-close', type: 'button', 'aria-label': '关掉详情', onclick: close }, icon('cross', 16)),
      h('h3', null, it.supplier), h('p', null, `非遗「${it.product}」· ${it.level}`)),
    h('section', { class: 'dt' }, h('h4', null, '供货'), h('dl', { class: 'taste' }, line('供货范围', it.scope), line('适合渠道', it.channels))),
    h('section', { class: 'dt' }, h('h4', null, '联系方式'), h('dl', { class: 'taste' }, line('电话', it.phone), line('地址', it.address)),
      h('p', { class: 'muted' }, '来自选品部的《全国非遗食材目录》，没有核实过。')),
    linked.length > 0 && h('section', { class: 'dt' }, h('h4', null, '选品表里同名的单品'),
      h('div', { class: 'pr-rows' }, linked.map((r) => h('button', { type: 'button', onclick: () => open(r.id) }, `${r.name} · ${r.origin}`)))),
  ];
}
