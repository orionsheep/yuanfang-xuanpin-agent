// 当前会话：事件、归并出的状态、回放时钟，以及和服务端的连接。

import { apply, createState } from './store.js';
import { actions, invalidate, nextFrame, resetSelection, ui } from './ui.js';

export const SPEEDS = [5, 10, 30];

export const cur = {
  id: null,             // null 表示「新调研」
  summary: null,        // 服务端给的概要（状态、能不能追问等）
  events: [],
  full: createState(),  // 全部事件归并后的状态
  state: null,          // 画面上的状态：平时就是 full，回放时是时钟走到的那一刻
  replay: null,         // 回放：{n 第几轮, from, to, clock 毫秒时间戳, playing}
  speed: 10,
  pending: '',          // 已经发出、服务端还没记下的问题
  offline: false,
};
cur.state = cur.full;

let source = null;      // EventSource
let applied = 0;        // 回放时已经归并到第几条
let skew = 0;           // 浏览器时钟比服务端快多少毫秒

// ---------- 请求 ----------

export async function api(path, body) {
  let res;
  try {
    res = await fetch(path, body === undefined ? {} : {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    });
  } catch {
    throw new Error('连不上服务端，请确认 python -m xuanpin.server 还在运行。');
  }
  const data = await res.json().catch(() => ({}));
  if (res.status === 401 && data.login) {
    ui.gate = true;     // 设了访问口令：先输口令
    invalidate();
    throw Object.assign(new Error(data.error), { quiet: true });
  }
  if (!res.ok) throw new Error(data.error || `请求失败（${res.status}）`);
  return data;
}

export async function refreshSessions() {
  try {
    const data = await api('/api/sessions');
    ui.sessions = data.sessions;
    ui.limits = data.limits;
    ui.rules = data.rules || [];
    const mine = ui.sessions.find((row) => row.id === cur.id);
    if (mine) cur.summary = mine;
    invalidate();
  } catch { /* 列表刷新失败不打断正在看的内容，下次再试 */ }
}

// ---------- 打开、关闭 ----------

function reset(id) {
  if (source) source.close();
  source = null;
  const full = createState();
  Object.assign(cur, { id, summary: null, events: [], full, state: full, replay: null, pending: '', offline: false });
  resetSelection();
  ui.open.clear();
}

export function closeSession() {
  reset(null);
  invalidate();
}

export async function openSession(id, pending = '') {
  reset(id);
  cur.pending = pending;
  invalidate();
  const { events, ...summary } = await api(`/api/sessions/${id}`);
  if (cur.id !== id) return;  // 等待期间又切到了别的会话
  cur.summary = summary;
  events.forEach(receive);
  if (summary.live) connect();
  invalidate();
}

function receive(ev) {
  if (ev.seq !== cur.events.length + 1) return;  // 重连时可能重复
  cur.events.push(ev);
  apply(cur.full, ev);
  if (ev.type === 'turn_started') {
    cur.pending = '';
    if (cur.replay) exitReplay();
    resetSelection();
  }
}

function connect() {
  if (source) source.close();
  const id = cur.id;
  source = new EventSource(`/api/sessions/${id}/stream?from=${cur.events.length}`);
  source.onopen = () => { cur.offline = false; invalidate(); };
  source.onerror = () => { cur.offline = true; invalidate(); };  // 浏览器会自己重连
  source.onmessage = (msg) => {
    const ev = JSON.parse(msg.data);
    skew = Math.min(Date.now() - ev.ts, skew || Infinity);
    receive(ev);
    if (['turn_finished', 'rows_saved', 'turn_started'].includes(ev.type)) refreshSessions();
    if (ev.type === 'rows_saved') actions.rowsSaved();
    invalidate();
  };
  source.addEventListener('state', (msg) => {
    const { state } = JSON.parse(msg.data);
    if (cur.summary) Object.assign(cur.summary, { state, live: state !== 'closed', can_continue: state === 'idle' || cur.summary.can_continue });
    if (state === 'closed') { source.close(); source = null; cur.offline = false; cur.pending = ''; }
    refreshSessions();
    invalidate();
  });
}

// ---------- 提问、停止 ----------

/** 返回会话 id（新建时是新的）。 */
/** files：[{name, base64}]，随问题一起上传的附件。 */
export async function ask(prompt, files = []) {
  const body = files.length ? { prompt, files } : { prompt };
  if (cur.id === null) return (await api('/api/sessions', body)).id;
  if (cur.replay) exitReplay();
  const id = cur.id;
  const seen = cur.events.length;
  await api(`/api/sessions/${id}/messages`, body);
  // 推送连着的话，这一轮的 turn_started 可能比接口的返回先到：那时问题已经记下了，不能再当「待发」显示，否则会出现两条
  const started = cur.events.slice(seen).some((ev) => ev.type === 'turn_started');
  if (cur.id === id) {
    if (!started) cur.pending = prompt;
    cur.summary = { ...cur.summary, live: true, state: 'running' };
    if (!source) connect();
    invalidate();
  }
  return id;
}

export const stopTurn = () => api(`/api/sessions/${cur.id}/stop`, {});

// ---------- 查询 ----------

/** 服务端正在跑这一轮（包括刚发出、还没开始的时候）。 */
export const isRunning = () => Boolean(cur.pending || (cur.summary && cur.summary.live && ['starting', 'running'].includes(cur.summary.state)));

/** 时间轴看哪一轮：指定的那一轮，否则最近一个派过研究员或用过工具的。 */
export function focusTurn(state = cur.state) {
  const { turns } = state;
  const want = cur.replay ? cur.replay.n : ui.turn;
  return turns.find((t) => t.n === want)
    || turns.filter((t) => t.agentIds.length || t.main.steps.length).pop()
    || turns[turns.length - 1] || null;
}

/** 画面上的「现在」。 */
export function nowTs() {
  if (cur.replay) return cur.replay.clock;
  const last = cur.state.turns[cur.state.turns.length - 1];
  return last && last.status === 'running' && isRunning() ? Math.max(cur.state.lastTs, Date.now() - skew) : cur.state.lastTs;
}

/** 轨迹里没有结束标记、服务端又没在跑，说明这一轮中断了。 */
const settle = (status) => (status === 'running' && !cur.replay && !isRunning() ? 'interrupted' : status);
export const agentStatus = (agent) => settle(agent.status);
export const turnStatus = (turn) => settle(turn.status);

// ---------- 回放 ----------

export function seek(ts) {
  if (!cur.replay) {
    const turn = focusTurn(cur.full);
    if (!turn || isRunning()) return;
    cur.replay = { n: turn.n, from: turn.ts, to: turn.endTs ?? cur.full.lastTs, clock: -Infinity, playing: false };
    const keep = { turn: ui.turn };
    resetSelection();
    Object.assign(ui, keep);
    applied = Infinity;
  }
  const { replay } = cur;
  const target = Math.min(replay.to, Math.max(replay.from, ts));
  if (target < replay.clock || applied === Infinity) {  // 往回拖：从头归并到那一刻
    cur.state = createState();
    applied = 0;
  }
  replay.clock = target;
  while (applied < cur.events.length && cur.events[applied].ts <= target) apply(cur.state, cur.events[applied++]);
  invalidate();
}

export function exitReplay() {
  cur.replay = null;
  cur.state = cur.full;
  resetSelection();
  invalidate();
}

export function play() {
  const turn = cur.replay || focusTurn(cur.full);
  if (!turn) return;
  if (!cur.replay) seek(turn.ts);
  if (!cur.replay || cur.replay.playing) return;
  cur.replay.playing = true;
  const { replay } = cur;
  let last = performance.now();
  const step = () => {
    if (cur.replay !== replay || !replay.playing) return;
    const t = performance.now();
    seek(replay.clock + (t - last) * cur.speed);
    last = t;
    if (replay.clock >= replay.to) exitReplay();
    else nextFrame(step);
  };
  nextFrame(step);
  invalidate();
}

export function pause() {
  if (cur.replay) cur.replay.playing = false;
  invalidate();
}
