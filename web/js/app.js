// 入口：启动、路由（#table 选品表 / #new 新调研 / #会话id）、会话列表、顶栏、输入框，把各个视图接起来。

import { h, icon, reconcile, setText } from './dom.js';
import { dateLabel, duration, sizeLabel } from './format.js';
import { createInspector, currentAgent } from './inspector.js';
import { pill, statusIcon, turnLabel } from './labels.js';
import { api, ask, closeSession, cur, exitReplay, focusTurn, isRunning, openSession, pause, play, refreshSessions, stopTurn } from './session.js';
import { createSquad } from './squad.js';
import { createTable, loadTable, sheet } from './table.js';
import { createTalk } from './talk.js';
import { actions, invalidate, nextFrame, onDraw, prefs, ui } from './ui.js';
import { loadPatrol } from './patrol.js';
import { createCanvas, loadCanvas } from './canvas.js';
import { createGraph, loadGraph } from './graph.js';
import { bd, createBoard, loadBoard } from './board.js';
import { agentAvatar } from './avatar.js';

const wide = window.matchMedia('(min-width: 1240px)');   // 和 styles.css 里的断点一致

const $ = (id) => document.getElementById(id);
const app = $('app');
const narrow = window.matchMedia('(max-width: 859px)');

const squad = createSquad($('squad'));
const talk = createTalk($('talk-scroll'), $('talk-list'), $('to-latest'));
const inspector = createInspector($('inspector'));
const drawTable = createTable($('sheet-main'), $('sheet-side'));
const drawCanvas = createCanvas($('canvas'));
const drawGraph = createGraph($('graph'));
const drawBoard = createBoard($('board'));
const talkBox = document.querySelector('.talk');
const composerEl = $('composer');   // 新调研页会把它挪进欢迎块里；欢迎块被拆掉时它也离开页面，按 id 就找不到了，所以先记住

// ---------- 动作 ----------

/** 窄屏上点了某位研究员或结果，要切到右栏那一屏才看得见。 */
const reveal = () => { if (narrow.matches) ui.pane = 'inspector'; };

Object.assign(actions, {
  currentAgent,
  selectAgent(id, tab = null) {
    Object.assign(ui, { tab: 'agent', agent: id, agentTab: tab, step: null });
    reveal();
    invalidate();
  },
  selectStep(id) {
    const step = cur.state.steps.get(id);
    if (!step || step.agent === 'main') return;
    ui.open.add(id);
    Object.assign(ui, { tab: 'agent', agent: step.agent, agentTab: 'steps', step: id, scrollTo: id });
    reveal();
    invalidate();
  },
  showCard(index) { Object.assign(ui, { tab: 'result', card: index }); reveal(); invalidate(); },
  setTab(tab) { ui.tab = tab; invalidate(); },
  setAgentTab(tab) { Object.assign(ui, { agentTab: tab, tab: 'agent', agent: currentAgent() }); invalidate(); },
  showTurn(n) { Object.assign(ui, { turn: n, agent: null, step: null }); invalidate(); },
  togglePlay() {
    if (cur.replay && cur.replay.playing) pause();
    else { play(); talk.pin(); }
  },
  setSpeed(n) { cur.speed = n; invalidate(); },
  toggleSquad() {
    ui.squadFolded = !ui.squadFolded;
    prefs.set('squad', ui.squadFolded ? 'folded' : 'open');
    invalidate();
  },
  fillPrompt(text) { input.value = text; grow(); input.focus(); invalidate(); },
  go: (id) => go(id),
  /** 从选品表发起一次调研：开一个新会话，把问题填进输入框，人看过再发。 */
  askAgent(text) { go(null); nextFrame(() => actions.fillPrompt(text)); },
  /** 画布上直接问 Agent：开新会话并马上发出去。 */
  askNow(text) { go(null); nextFrame(() => { actions.fillPrompt(text); submit(); }); },
});

async function guard(work) {
  try {
    await work();
    ui.error = '';
  } catch (err) {
    ui.error = err.quiet ? '' : err.message;
  }
  invalidate();
}

// ---------- 路由 ----------

const route = () => decodeURIComponent(location.hash.slice(1));

/** 显示一页。看选品表时不关掉打开着的会话，回来还能接着看。 */
function show(id, pending = '') {
  const boardSid = id.startsWith('board/') ? id.slice(6) : '';      // 一次调研的无限画布
  const board = id === 'table' || id === 'canvas' || id === 'graph';
  const next = board ? id : boardSid ? 'board' : 'talk';
  const swap = () => { Object.assign(ui, { rail: false, pane: 'stage', view: next }); invalidate(); };
  // 换页时用浏览器的视图过渡淡入淡出；不支持或要求少动效的就直接换
  if (ui.view !== next && document.startViewTransition && !document.hidden && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
    document.startViewTransition(swap).ready.catch(() => {});
  }
  else swap();
  if (id === 'table') return loadTable();
  if (id === 'canvas') return loadCanvas();
  if (id === 'graph') return loadGraph();
  if (boardSid) return loadBoard(boardSid);
  if (id !== 'new') return id === cur.id ? undefined : guard(() => openSession(id, pending));
  closeSession();
  nextFrame(() => input.focus());
  return undefined;
}

function go(id, pending = '') {
  const hash = `#${id || 'new'}`;
  if (location.hash !== hash) history.pushState(null, '', hash);
  return show(id || 'new', pending);
}

window.addEventListener('popstate', () => show(route() || 'graph'));

// ---------- 会话列表 ----------

function drawRail() {
  const now = ui.view === 'talk' ? cur.id : null;
  $('nav-table').setAttribute('aria-current', String(ui.view === 'table'));
  $('nav-canvas').setAttribute('aria-current', String(ui.view === 'canvas'));
  $('nav-graph').setAttribute('aria-current', String(ui.view === 'graph'));
  const rows = [];
  rows.push(...ui.sessions.filter((s) => !s.sample));
  reconcile($('rail-list'), rows, {
    key: (s) => s.id,
    version: (s) => (s.group ? s.group : [s.title, s.status, s.duration_ms, s.cards.length, s.rows.length, s.id === now].join('|')),
    render: (s) => {
      if (s.group) return h('p', { class: 'rail-group' }, s.group);
      const bad = ['error', 'failed', 'interrupted'].includes(s.status);
      const meta = [
        h('span', null, dateLabel(s.started)),
        s.status === 'success' ? h('span', null, duration(s.duration_ms)) : h('span', { class: bad ? 'bad' : '' }, turnLabel(s.status)),
        s.rows.length > 0 ? h('span', { title: s.rows.join('、') }, `填表 ${s.rows.length} 行`) : s.cards.length > 0 && h('span', null, `品类卡 ${s.cards.length} 张`),
      ];
      return h('button', { class: 'session', type: 'button', 'aria-current': String(s.id === now), onclick: () => go(s.id) },
        h('span', { class: 'session-title', title: s.title || '' }, s.title || '未命名'),
        h('span', { class: 'session-meta' }, s.status === 'running' && statusIcon('running'), meta));
    },
  });
}

/** 列表底下一行：今天开始了几轮，每天的上限（照 AgentLand 的模型积分）。 */
function drawUsage() {
  const l = ui.limits;
  const text = !l ? '' : [l.today_runs ? `今天开始了 ${l.today_runs} 轮调研` : '今天还没开始调研',
    l.daily_runs ? `每天上限 ${l.daily_runs} 轮` : ''].filter(Boolean).join(' · ');
  setText($('rail-foot'), text);
}

// ---------- 选品规矩 ----------

function drawRules() {
  const head = $('rules-toggle');
  const key = `${ui.rulesOpen}|${ui.rules.length}`;
  if (head._key !== key) {
    head._key = key;
    head.replaceChildren(icon('rule', 15), h('span', null, '选品规矩'), h('b', null, String(ui.rules.length)), icon('chevron', 14));
    head.setAttribute('aria-expanded', String(ui.rulesOpen));
    $('rules-body').hidden = !ui.rulesOpen;
  }
  reconcile($('rules-list'), ui.rules, {
    key: (r) => r.id,
    version: (r) => r.text,
    render: (r) => h('li', null, h('span', null, r.text),
      h('button', { type: 'button', title: '删掉这条', 'aria-label': `删掉规矩：${r.text}`, onclick: () => guard(async () => {
        ui.rules = (await api(`/api/rules/${encodeURIComponent(r.id)}/delete`, {})).rules;
      }) }, icon('cross', 12))),
  });
}

$('rules-toggle').addEventListener('click', () => {
  ui.rulesOpen = !ui.rulesOpen;
  prefs.set('rules', ui.rulesOpen ? 'open' : 'folded');
  invalidate();
});
$('rules-input').addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.isComposing || e.keyCode === 229)) e.preventDefault(); });
$('rules-form').addEventListener('submit', (e) => {
  e.preventDefault();
  const field = $('rules-input');
  const text = field.value.trim();
  if (!text) return;
  guard(async () => {
    ui.rules = (await api('/api/rules', { text })).rules;
    field.value = '';
  });
});

// ---------- 设置：单独的弹窗（模型、TikHub、成本上限） ----------

const DEEPSEEK_URL = 'https://api.deepseek.com/anthropic';
const OPTS = ['main_model', 'sub_model', 'effort', 'tikhub_calls', 'max_steps', 'max_running', 'daily_runs'];
const dialog = $('settings-dialog');
const sd = { provider: 'deepseek', busy: false, msg: {} };
$('sd-close').append(icon('cross', 18));
$('sd-fugu').append(agentAvatar(64, 'happy', '时令选品 Agent'));

/** 打开时按服务端现在用的值把表填好；没保存就关掉，下次重新填。 */
function fillSettings() {
  const k = ui.keys || {};
  const o = k.options || {};
  sd.provider = o.api_base_url && o.api_base_url !== DEEPSEEK_URL ? 'custom' : 'deepseek';
  $('sd-base').value = sd.provider === 'custom' ? o.api_base_url : '';
  for (const name of OPTS) $(`sd-${name}`).value = o[name] ?? '';
  $('deepseek-input').value = '';
  $('tikhub-input').value = '';
  sd.msg = {};
}

function openSettings() {
  if (dialog.open) return;
  fillSettings();
  dialog.showModal();
  invalidate();
  const d = ui.keys?.deepseek;
  setTimeout(() => (d?.set ? $('sd-save') : $('deepseek-input')).focus(), 60);
}
actions.openSettings = openSettings;
const closeSettings = () => dialog.close();
$('sd-close').addEventListener('click', closeSettings);
$('sd-cancel').addEventListener('click', closeSettings);
dialog.addEventListener('click', (e) => { if (e.target === dialog) closeSettings(); });   // 点遮罩关掉
dialog.addEventListener('close', invalidate);
for (const b of dialog.querySelectorAll('[data-provider]')) b.addEventListener('click', () => {
  sd.provider = b.dataset.provider;
  if (sd.provider === 'custom') setTimeout(() => $('sd-base').focus(), 30);
  invalidate();
});

const keyState = (k) => (k?.set ? `已填 · 末尾 ${k.tail}${k.source === 'env' ? ' · 来自 .env' : ''}` : '没填');

function drawKey(name, k) {
  setText($(`${name}-state`), keyState(k));
  $(`${name}-state`).classList.toggle('on', Boolean(k?.set));
  $(`${name}-input`).placeholder = k?.set ? '已填好；换一个就粘贴新的' : name === 'deepseek' ? '粘贴 sk- 开头的 Key' : '粘贴 API Key';
  $(`${name}-test`).disabled = !k?.set || sd.busy;
  $(`${name}-clear`).hidden = k?.source !== 'page';
  const msg = $(`${name}-msg`);
  setText(msg, sd.msg[name]?.text || '');
  msg.classList.toggle('bad', sd.msg[name]?.ok === false);
}

function drawSettings() {
  const t = ui.keys?.tikhub || { set: false };
  const d = ui.keys?.deepseek || { set: Boolean(ui.meta?.has_key) };
  const head = $('settings-toggle');
  const key = `${t.set}|${d.set}`;
  if (head._key !== key) {
    head._key = key;
    head.replaceChildren(icon('key', 16), h('span', null, '设置'), !d.set ? h('em', { class: 'need' }, '缺模型 Key') : t.set ? '' : h('em', null, '社媒未开'));
    head.classList.toggle('need', !d.set);
  }
  if (!dialog.open) return;
  for (const b of dialog.querySelectorAll('[data-provider]')) b.setAttribute('aria-checked', String(b.dataset.provider === sd.provider));
  $('sd-base-row').hidden = sd.provider !== 'custom';
  $('sd-apply').hidden = sd.provider === 'custom';
  $('sd-model').classList.toggle('missing', !d.set);
  drawKey('deepseek', d);
  drawKey('tikhub', t);
  $('sd-save').disabled = sd.busy;
  $('sd-save').textContent = sd.busy ? '保存中…' : '保存';
  const m = $('sd-msg');
  setText(m, sd.msg.all?.text || '');
  m.classList.toggle('bad', sd.msg.all?.ok === false);
}

/** 弹窗里的操作：结果写在弹窗里，不弹到顶部的错误条。 */
async function keyWork(name, work) {
  sd.busy = true;
  invalidate();
  try {
    sd.msg = { ...sd.msg, [name]: await work() };
  } catch (err) {
    if (!err.quiet) sd.msg = { ...sd.msg, [name]: { ok: false, text: err.message } };
  } finally {
    sd.busy = false;
    invalidate();
  }
}

function balanceText(test) {
  const n = Number(test.balance);
  return test.balance === null || test.balance === undefined || test.balance === '' || Number.isNaN(n) ? '' : `，余额 $${n.toFixed(2)}`;
}

/** 模型 Key、选项换了：重新拿一次 meta，输入框和上限马上跟着变。 */
async function refreshMeta() {
  ui.meta = await api('/api/meta');
  ui.keys = ui.meta.keys || ui.keys;
  ui.limits = ui.meta.limits || ui.limits;
}

async function testModel() {
  const test = await api('/api/settings/model/test', {}).catch((err) => ({ error: err.message }));
  return test.error ? { ok: false, text: `测试没通过：${test.error}` } : { ok: true, text: `能用：${test.detail}。` };
}
async function testTikhub() {
  const test = await api('/api/settings/tikhub/test', {}).catch((err) => ({ error: err.message }));
  return test.error ? { ok: false, text: `测试没通过：${test.error}` } : { ok: true, text: `能用${balanceText(test)}。` };
}

$('sd-save').addEventListener('click', () => {
  const body = { options: { api_base_url: sd.provider === 'custom' ? $('sd-base').value.trim() : '' } };
  if (sd.provider === 'custom' && !body.options.api_base_url) { sd.msg = { all: { ok: false, text: '选了「自己的模型」，要填服务地址。' } }; invalidate(); return; }
  for (const name of OPTS) body.options[name] = $(`sd-${name}`).value.trim();
  const dk = $('deepseek-input').value.trim();
  const tk = $('tikhub-input').value.trim();
  if (dk) body.deepseek_key = dk;
  if (tk) body.tikhub_key = tk;
  keyWork('all', async () => {
    ui.keys = await api('/api/settings', body);
    $('deepseek-input').value = '';
    $('tikhub-input').value = '';
    await refreshMeta();
    if (ui.keys.deepseek.set) sd.msg.deepseek = await testModel();   // 只发 8 个 token，换了地址或模型也能马上知道通不通
    if (tk) sd.msg.tikhub = await testTikhub();
    const bad = sd.msg.deepseek?.ok === false || sd.msg.tikhub?.ok === false;
    if (!bad && ui.keys.deepseek.set) setTimeout(closeSettings, 900);
    return { ok: !bad, text: bad ? '存好了，但有一项没测通，看上面。' : ui.keys.deepseek.set ? '存好了，下一轮调研起生效。' : '存好了。还差模型 Key。' };
  });
});
$('sd-reset').addEventListener('click', () => {
  for (const name of OPTS) $(`sd-${name}`).value = ui.keys?.defaults?.[name] ?? '';
  sd.provider = (ui.keys?.defaults?.api_base_url || DEEPSEEK_URL) === DEEPSEEK_URL ? 'deepseek' : 'custom';
  $('sd-base').value = sd.provider === 'custom' ? ui.keys.defaults.api_base_url : '';
  sd.msg = { all: { ok: true, text: '已填回 .env 的值，点「保存」生效。' } };
  invalidate();
});
$('deepseek-test').addEventListener('click', () => keyWork('deepseek', testModel));
$('tikhub-test').addEventListener('click', () => keyWork('tikhub', testTikhub));
$('deepseek-clear').addEventListener('click', () => keyWork('deepseek', async () => {
  ui.keys = await api('/api/settings', { deepseek_key: '' });
  await refreshMeta();
  return { ok: true, text: ui.keys.deepseek.set ? '页面上填的清掉了，现在用的是 .env 里的。' : '清掉了，现在只能看已有的会话。' };
}));
$('tikhub-clear').addEventListener('click', () => keyWork('tikhub', async () => {
  ui.keys = await api('/api/settings', { tikhub_key: '' });
  return { ok: true, text: ui.keys.tikhub.set ? '页面上填的清掉了，现在用的是 .env 里的。' : '清掉了，调研不再搜社媒和评论区。' };
}));
$('settings-toggle').addEventListener('click', openSettings);

// ---------- 顶栏 ----------

/** 改名、删除只给自己的会话，而且不在跑、不在回放的时候。 */
const editable = () => Boolean(ui.view === 'talk' && cur.id && cur.summary && !cur.summary.sample && !isRunning() && !cur.replay);

async function saveTitle(text) {
  if (!ui.renaming) return;
  ui.renaming = false;
  const id = cur.id;
  await guard(async () => {
    await api(`/api/sessions/${encodeURIComponent(id)}/rename`, { title: text });
    await refreshSessions();
  });
}

let deleteTimer = 0;
async function removeSession() {
  if (!ui.confirmDelete) {          // 第一下只变成「确认删除」，4 秒内再点才删
    ui.confirmDelete = true;
    clearTimeout(deleteTimer);
    deleteTimer = setTimeout(() => { ui.confirmDelete = false; invalidate(); }, 4000);
    invalidate();
    return;
  }
  clearTimeout(deleteTimer);
  ui.confirmDelete = false;
  const id = cur.id;
  await guard(async () => {
    await api(`/api/sessions/${encodeURIComponent(id)}/delete`, {});
    await refreshSessions();
    const next = ui.sessions.find((row) => !row.sample && row.id !== id);
    await go(next ? next.id : null);
  });
}

function drawTitle(title) {
  const box = $('top-title');
  if (!ui.renaming || !editable()) {
    ui.renaming = false;
    setText(box, title);
    return;
  }
  if (box.querySelector('input')) return;
  const field = h('input', { class: 'rename', value: title, maxlength: '60', 'aria-label': '会话名称（清空就恢复成第一个问题）' });
  field.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.isComposing && e.keyCode !== 229) { e.preventDefault(); saveTitle(field.value); }
    if (e.key === 'Escape') { e.stopPropagation(); ui.renaming = false; invalidate(); }
  });
  field.addEventListener('blur', () => saveTitle(field.value));
  box.replaceChildren(field);
  field.focus();
  field.select();
}

function drawActions() {
  const box = $('top-actions');
  const can = editable() && !ui.renaming;
  const boardOf = ui.view === 'talk' && cur.id && !ui.renaming ? cur.id : '';     // 这次调研的无限画布：跑着的时候也能点进去看
  const key = `${can ? String(ui.confirmDelete) : ''}|${boardOf}`;
  if (box._key === key) return;
  box._key = key;
  box.replaceChildren(...(boardOf ? [
    h('button', { class: 'top-act board-act', type: 'button', title: '打开这次调研的无限画布：让 Agent「画到画布上」，可以拖动、导出图片', onclick: () => go(`board/${boardOf}`) },
      icon('canvas', 15), h('span', null, '无限画布')),
  ] : []), ...(can ? [
    h('button', { class: 'top-act', type: 'button', title: '改名', onclick: () => { ui.renaming = true; invalidate(); } },
      icon('edit', 15), h('span', null, '改名')),
    h('button', { class: `top-act${ui.confirmDelete ? ' danger' : ''}`, type: 'button', title: '删除：移到 output/trash，可以找回', onclick: removeSession },
      icon('trash', 15), h('span', null, ui.confirmDelete ? '确认删除' : '删除')),
  ] : []));
}

function drawTop() {
  const onTable = ui.view === 'table' || ui.view === 'canvas' || ui.view === 'graph' || ui.view === 'board';
  const first = cur.full.turns[0];
  const asked = first ? first.prompt : cur.pending || (cur.id === null ? '新调研' : '');
  const title = onTable ? ({ canvas: '时间画布', graph: '选品星图', board: '无限画布' }[ui.view] || '选品表') : cur.summary && cur.summary.renamed ? cur.summary.title : asked;
  drawTitle(title);
  drawActions();
  document.title = title && (onTable || cur.id) ? `${title}｜时令选品 Agent` : '时令选品 Agent';
  app.dataset.view = ui.view;
  let status = null;
  if (onTable) status = null;
  else if (cur.offline) status = pill('interrupted', '连接断开，正在重连');
  else if (cur.replay) status = h('span', { class: 'pill' }, icon('replay', 13), '回放中');
  else if (cur.id !== null) {
    const last = cur.full.turns[cur.full.turns.length - 1];
    const known = isRunning() ? 'running' : last && (last.status === 'running' ? 'interrupted' : last.status);
    if (known) status = pill(known);
  }
  const key = status ? status.textContent : '';
  const box = $('top-status');
  if (box._key !== key) {
    box._key = key;
    box.replaceChildren(...(status ? [status] : []));
  }
  app.classList.toggle('rail-open', ui.rail);
  app.classList.toggle('rail-hidden', ui.railHidden);
  const shown = wide.matches ? !ui.railHidden : ui.rail;
  $('rail-toggle').setAttribute('aria-expanded', String(shown));
  $('rail-toggle').title = shown ? '收起左边列表' : '展开左边列表';
  app.dataset.pane = ui.pane;
  for (const b of $('pane-switch').children) b.setAttribute('aria-selected', String(b.dataset.pane === ui.pane));
  const alert = $('alert');
  alert.hidden = !ui.error;
  if (ui.error && alert._text !== ui.error) {
    alert._text = ui.error;
    alert.replaceChildren(icon('warn'), ui.error, h('button', { type: 'button', onclick: () => { ui.error = ''; alert._text = ''; invalidate(); } }, '知道了'));
  }
}

// ---------- 输入框 ----------

const input = $('prompt');
const send = $('send');
let sending = false;

function grow() {
  input.style.height = 'auto';
  input.style.height = `${input.scrollHeight}px`;
}

/** 输入框现在能做什么。 */
function mode() {
  if (!ui.meta) return { button: '发送', icon: 'send', off: true, locked: true, hint: '' };
  if (isRunning()) {
    const turn = cur.full.turns[cur.full.turns.length - 1];
    const stopping = Boolean(turn && turn.stopping);
    return { button: stopping ? '正在停止' : '停止', icon: 'stopped', halt: true, off: stopping || Boolean(cur.pending), hint: '研究进行中，结束后可以接着追问' };
  }
  if (cur.id !== null && cur.summary && !cur.summary.can_continue) return { button: '新调研', icon: 'plus', locked: true, fresh: true, hint: cur.summary.sample ? '示例会话只能回放，点「新调研」提自己的问题' : '这个会话不能接着问，请新建一个调研' };
  if (!ui.meta.has_key) return { button: '去填 Key', icon: 'key', setup: true, locked: true, hint: '还没填模型 Key：点右边「去填 Key」，填好就能开始调研' };
  return { button: '发送', icon: 'send', off: sending || !input.value.trim(), hint: cur.id === null ? '想找哪个单品、哪个时令？比如：菜心有哪些核心产区？' : '接着追问，比如：再查查别的产区' };
}

// ---------- 附件 ----------

const ALLOWED = ['.csv', '.tsv', '.xlsx', '.txt', '.md', '.json', '.pdf'];
const MAX_FILES = 5;
const MAX_BYTES = 10e6;

function addFiles(list) {
  for (const f of list) {
    const ext = f.name.includes('.') ? f.name.slice(f.name.lastIndexOf('.')).toLowerCase() : '';
    if (!ALLOWED.includes(ext)) ui.error = `${f.name}：只收 CSV、Excel（.xlsx）、PDF 和文本文件。Word 请另存为 PDF，老版 Excel 请另存为 .xlsx。`;
    else if (f.size > MAX_BYTES) ui.error = `${f.name} 超过 10 MB。`;
    else if (ui.files.length >= MAX_FILES) ui.error = `一次最多传 ${MAX_FILES} 个文件。`;
    else if (!ui.files.some((x) => x.name === f.name)) ui.files.push(f);
  }
  invalidate();
}

function drawChips() {
  const box = $('chips');
  box.hidden = ui.files.length === 0;
  const key = ui.files.map((f) => f.name).join('|');
  if (box._key === key) return;
  box._key = key;
  box.replaceChildren(...ui.files.map((f) => h('span', { class: 'chip' }, icon('fetch', 13), h('span', null, f.name), h('small', null, sizeLabel(f.size)),
    h('button', { type: 'button', 'aria-label': `去掉 ${f.name}`, onclick: () => { ui.files = ui.files.filter((x) => x !== f); invalidate(); } }, icon('cross', 12)))));
}

const toBase64 = (file) => new Promise((resolve, reject) => {
  const reader = new FileReader();
  reader.onload = () => resolve(String(reader.result).split(',', 2)[1] || '');
  reader.onerror = () => reject(new Error(`${file.name} 读不出来。`));
  reader.readAsDataURL(file);
});

function drawComposer() {
  const m = mode();
  drawChips();
  $('attach').disabled = Boolean(m.locked || m.halt);
  input.disabled = Boolean(m.locked);
  input.placeholder = m.hint;
  send.disabled = Boolean(m.off);
  send.classList.toggle('halt', Boolean(m.halt));
  if (send.dataset.text !== m.button) {
    send.dataset.text = m.button;
    send.replaceChildren(icon(m.icon, 15), m.button);
  }
}

async function submit() {
  if (mode().setup) { openSettings(); return; }
  const text = input.value.trim();
  if (!text || sending || mode().off || mode().halt) return;
  sending = true;
  invalidate();
  await guard(async () => {
    const fresh = cur.id === null;
    const files = await Promise.all(ui.files.map(async (f) => ({ name: f.name, base64: await toBase64(f) })));
    const id = await ask(text, files);
    ui.files = [];
    input.value = '';
    grow();
    talk.pin();
    if (fresh) await go(id, text);
    refreshSessions();
  });
  sending = false;
  invalidate();
}

$('composer').addEventListener('submit', (e) => {
  e.preventDefault();
  const m = mode();
  if (m.halt) guard(stopTurn);
  else if (m.fresh) go(null);
  else submit();
});
input.addEventListener('input', () => { grow(); invalidate(); });
input.addEventListener('keydown', (e) => {
  // 中文输入法选词时的回车不能当成发送
  if (e.key !== 'Enter' || e.shiftKey || e.isComposing || e.keyCode === 229) return;
  e.preventDefault();
  submit();
});

// ---------- 其他按钮和快捷键 ----------

const picker = $('files');
$('attach').append(icon('clip', 17));
$('attach').addEventListener('click', () => picker.click());
picker.addEventListener('change', () => { addFiles([...picker.files]); picker.value = ''; });
$('composer').addEventListener('dragover', (e) => { if (!$('attach').disabled) e.preventDefault(); });
$('composer').addEventListener('drop', (e) => {
  if ($('attach').disabled || !e.dataTransfer.files.length) return;
  e.preventDefault();
  addFiles([...e.dataTransfer.files]);
});

$('nav-graph').prepend(icon('graph', 17));
$('nav-graph').addEventListener('click', () => go('graph'));
$('nav-canvas').prepend(icon('canvas', 17));
$('nav-canvas').addEventListener('click', () => go('canvas'));
$('nav-table').prepend(icon('table', 17));
$('nav-table').addEventListener('click', () => go('table'));
$('new-session').prepend(icon('plus'));
$('new-session').addEventListener('click', () => go(null));
$('rail-toggle').append(icon('menu', 18));
$('rail-toggle').addEventListener('click', () => {
  if (wide.matches) {        // 宽屏：列表收起或展开，表和对话跟着变宽
    ui.railHidden = !ui.railHidden;
    try { localStorage.setItem('xuanpin-rail', ui.railHidden ? 'hidden' : 'shown'); } catch { /* 无痕模式存不了，不影响这次 */ }
  } else ui.rail = !ui.rail;   // 窄屏：抽屉
  invalidate();
});
wide.addEventListener('change', invalidate);
$('scrim').addEventListener('click', () => { ui.rail = false; invalidate(); });
for (const b of $('pane-switch').children) b.addEventListener('click', () => { ui.pane = b.dataset.pane; invalidate(); });

$('theme').append(icon('theme', 18));
$('theme').addEventListener('click', () => {
  const root = document.documentElement;
  root.dataset.theme = root.dataset.theme === 'dark' ? 'light' : 'dark';
  prefs.set('theme', root.dataset.theme);
});

window.addEventListener('keydown', (e) => {
  if (e.key === 'Escape') {
    if (ui.rail) { ui.rail = false; invalidate(); } else if (ui.view === 'table' || ui.view === 'canvas' || ui.view === 'graph') { if (sheet.row) actions.pickRow(null); } else if (cur.replay) exitReplay();
    return;
  }
  if (ui.view !== 'talk' || e.key !== ' ' || e.target.closest('button, a, input, textarea, [role="slider"]')) return;
  const turn = focusTurn(cur.full);
  if (!turn || !turn.agentIds.length || isRunning()) return;
  e.preventDefault();
  actions.togglePlay();
});

// ---------- 访问口令 ----------

function drawGate() {
  const gate = $('gate');
  gate.hidden = !ui.gate;
  if (ui.gate && !gate._shown) {
    gate._shown = true;
    $('gate-key').focus();
  }
}

$('gate').addEventListener('submit', async (e) => {
  e.preventDefault();
  const key = $('gate-key').value;
  if (!key) return;
  try {
    await api('/api/login', { key });
    location.reload();
  } catch (err) {
    setText($('gate-error'), err.message);
    $('gate-key').select();
  }
});

// ---------- Agent 和水波纹 ----------

const mascot = agentAvatar(40, 'idle', '时令选品 Agent');
document.querySelector('.brand').prepend(mascot);
function drawMascot() {
  const busy = ui.view === 'talk' && isRunning();
  mascot.dataset.state = busy ? 'busy' : 'idle';
}

// Material 的水波纹：按钮按下时从指尖扩散一圈
const RIPPLE = '.new-btn, .send, .nav-btn, .session, .cv-pill, .cv-tabs button, .cv-chip, .cv-zoom button, .ask-btn, .export, .cond, .pr-go, .top-act, .icon-btn, .seg button';
document.addEventListener('pointerdown', (e) => {
  const host = e.target.closest(RIPPLE);
  if (!host || host.disabled || window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const r = host.getBoundingClientRect();
  const size = Math.hypot(r.width, r.height) * 2;
  host.classList.add('ripple-host');
  const dot = h('span', { class: 'ripple', style: { width: `${size}px`, height: `${size}px`, left: `${e.clientX - r.left - size / 2}px`, top: `${e.clientY - r.top - size / 2}px` } });
  host.append(dot);
  dot.addEventListener('animationend', () => dot.remove());
});

// ---------- 启动 ----------

onDraw(() => {
  drawGate();
  drawMascot();
  drawTop();
  drawRail();
  drawRules();
  drawSettings();
  drawUsage();
  if (ui.view === 'table') { drawTable(); return; }
  if (ui.view === 'canvas') { drawCanvas(); return; }
  if (ui.view === 'graph') { drawGraph(); return; }
  if (ui.view === 'board') { drawBoard(); return; }
  const fresh = cur.id === null && !cur.pending;          // 空的新调研：只留居中的输入框，小队和右栏等开问了再出来
  app.dataset.fresh = String(fresh);
  squad.draw();
  talk.draw();
  const slot = fresh && document.querySelector('.composer-slot');
  if (slot && composerEl.parentNode !== slot) slot.append(composerEl);
  else if (!slot && composerEl.parentNode !== talkBox) talkBox.append(composerEl);
  drawComposer();
  inspector.draw();
});

// 运行中或回放时，时钟在走但不一定有新事件：只更新播放头和计时
setInterval(() => {
  if (!isRunning()) return;
  squad.tick();
  talk.tick();
}, 250);

// 推送只管当前会话。别的会话在跑时隔几秒取一次列表，切回这个页面时也取一次，状态才不会停在「进行中」
setInterval(() => { if (!document.hidden && ui.sessions.some((s) => s.status === 'running' && s.id !== cur.id)) refreshSessions(); }, 4000);
document.addEventListener('visibilitychange', () => { if (!document.hidden) refreshSessions(); });

guard(async () => {
  const [meta, { sessions, limits, rules }] = await Promise.all([api('/api/meta'), api('/api/sessions')]);
  Object.assign(ui, { meta, sessions, limits, rules: rules || [], keys: meta.keys || null });
  loadPatrol();
  if (!meta.has_key && !sessionStorage.getItem('settings-shown')) {   // 还没填模型 Key：一打开就弹设置，同一个标签页只弹一次
    sessionStorage.setItem('settings-shown', '1');
    setTimeout(openSettings, 400);
  }
  const want = route();
  if (want === 'new' || want === 'table' || want === 'canvas' || want === 'graph' || /^board\/[\w-]+$/.test(want) || sessions.some((s) => s.id === want)) await show(want);
  else {
    history.replaceState(null, '', '#graph');
    await show('graph');
  }
});
