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

const $ = (id) => document.getElementById(id);
const app = $('app');
const narrow = window.matchMedia('(max-width: 859px)');

const squad = createSquad($('squad'));
const talk = createTalk($('talk-scroll'), $('talk-list'), $('to-latest'));
const inspector = createInspector($('inspector'));
const drawTable = createTable($('sheet-main'), $('sheet-side'));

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
  Object.assign(ui, { rail: false, pane: 'stage', view: id === 'table' ? 'table' : 'talk' });
  invalidate();
  if (id === 'table') return loadTable();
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

window.addEventListener('popstate', () => show(route() || 'table'));

// ---------- 会话列表 ----------

function drawRail() {
  const now = ui.view === 'talk' ? cur.id : null;
  $('nav-table').setAttribute('aria-current', String(ui.view === 'table'));
  const rows = [];
  const samples = ui.sessions.filter((s) => s.sample);
  rows.push(...ui.sessions.filter((s) => !s.sample));
  if (samples.length) rows.push({ id: 'samples', group: '示例' }, ...samples);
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
        h('span', { class: 'session-title' }, s.title || '未命名'),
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
  const key = can ? String(ui.confirmDelete) : '';
  if (box._key === key) return;
  box._key = key;
  box.replaceChildren(...(can ? [
    h('button', { class: 'top-act', type: 'button', title: '改名', onclick: () => { ui.renaming = true; invalidate(); } },
      icon('edit', 15), h('span', null, '改名')),
    h('button', { class: `top-act${ui.confirmDelete ? ' danger' : ''}`, type: 'button', title: '删除：移到 output/trash，可以找回', onclick: removeSession },
      icon('trash', 15), h('span', null, ui.confirmDelete ? '确认删除' : '删除')),
  ] : []));
}

function drawTop() {
  const onTable = ui.view === 'table';
  const first = cur.full.turns[0];
  const asked = first ? first.prompt : cur.pending || (cur.id === null ? '新调研' : '');
  const title = onTable ? '选品表' : cur.summary && cur.summary.renamed ? cur.summary.title : asked;
  drawTitle(title);
  drawActions();
  document.title = title && (onTable || cur.id) ? `${title}｜选品研究台` : '选品研究台';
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
  $('rail-toggle').setAttribute('aria-expanded', String(ui.rail));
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
  if (!ui.meta.has_key) return { button: '发送', icon: 'send', off: true, locked: true, hint: '还没配置 DEEPSEEK_API_KEY，目前只能看已有的会话' };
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

$('nav-table').prepend(icon('table', 17));
$('nav-table').addEventListener('click', () => go('table'));
$('new-session').prepend(icon('plus'));
$('new-session').addEventListener('click', () => go(null));
$('rail-toggle').append(icon('menu', 18));
$('rail-toggle').addEventListener('click', () => { ui.rail = !ui.rail; invalidate(); });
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
    if (ui.rail) { ui.rail = false; invalidate(); } else if (ui.view === 'table') { if (sheet.row) actions.pickRow(null); } else if (cur.replay) exitReplay();
    return;
  }
  if (ui.view === 'table' || e.key !== ' ' || e.target.closest('button, a, input, textarea, [role="slider"]')) return;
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

// ---------- 启动 ----------

onDraw(() => {
  drawGate();
  drawTop();
  drawRail();
  drawRules();
  drawUsage();
  if (ui.view === 'table') { drawTable(); return; }
  squad.draw();
  talk.draw();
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
  Object.assign(ui, { meta, sessions, limits, rules: rules || [] });
  loadPatrol();
  const want = route();
  if (want === 'new' || sessions.some((s) => s.id === want)) await show(want);
  else {
    history.replaceState(null, '', '#table');
    await show('table');
  }
});
