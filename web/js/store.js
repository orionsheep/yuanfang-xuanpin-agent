// 事件 → 界面状态。只做归并，不碰 DOM：实时推送时一条条喂，回放拖动时从头重算到某个时刻。
// 每个对象带一个版本号 v，视图据此判断要不要重画。

import { compact, urlKey } from './format.js';
import { TOOL_VERB } from './labels.js';

export function createState() {
  return {
    info: {},
    turns: [],            // 每一轮：{n, prompt, ts, endTs, status, items, agentIds, marks, main, ...}
    agents: new Map(),    // 子 agent：id → {label, status, steps, rows, ...}
    steps: new Map(),     // 工具调用：id → step
    titles: new Map(),    // 搜索结果里见过、或者读网页读到的标题：urlKey → 标题
    fills: [],            // 填进选品表的行，一次一条：{id, rows, failed, ts, turn}
    cards: [],            // 品类卡（旧版的产出，只在以前的会话里有）：{card, paths, ts, turn, id, feishu 写入结果}
    draft: emptyDraft(),  // 主 agent 正在写、还没写完的内容
    lastTs: 0,
  };
}

const emptyDraft = () => ({ text: '', thinking: '', tool: null, v: 0 });

/** 主研究员的一段写完了，草稿清空：它一段一段写，这时草稿里只会有这一段，或者断线重来之前的半截。 */
const dropDraft = (state) => { state.draft = { ...emptyDraft(), v: state.draft.v + 1 }; };

const lane = () => ({ steps: [], rows: [], counts: { search: 0, fetch: 0, tool: 0, failed: 0 }, v: 0 });

/** 并行的调用错开排到不同的行：放进第一条空着的行。 */
function takeRow(rows, step) {
  let row = rows.findIndex((busy) => !busy);
  if (row < 0) row = rows.length;
  rows[row] = step;
  return row;
}

/** 记下主 agent 的活动时间，相隔不到 3 秒的并成一段；段与段之间的空档就是它在等。 */
function touch(turn, ts) {
  const last = turn.busy[turn.busy.length - 1];
  if (ts - last[1] < 3000) last[1] = ts;
  else turn.busy.push([ts, ts]);
}

function push(turn, type, data) {
  const item = { id: `${turn.n}.${turn.items.length}`, type, v: 0, ...data };
  turn.items.push(item);
  return item;
}

export function apply(state, ev) {
  state.lastTs = ev.ts;
  const turn = state.turns[state.turns.length - 1];

  switch (ev.type) {
    case 'turn_started': {
      state.draft = emptyDraft();
      const next = {
        n: ev.turn, prompt: ev.prompt, ts: ev.ts, endTs: null, status: 'running', stopping: false,
        items: [], agentIds: [], marks: [], busy: [[ev.ts, ev.ts]], main: lane(),
      };
      state.turns.push(next);
      push(next, 'user', { text: ev.prompt, ts: ev.ts, files: ev.files || [] });
      return;
    }
    case 'session_info':
      state.info = { model: ev.model };
      return;
    default:
  }
  if (!turn) return;
  const agent = ev.agent && ev.agent !== 'main' ? state.agents.get(ev.agent) : null;
  if (ev.agent === 'main' || ev.type === 'skill_loaded' || ev.type === 'agent_spawned') touch(turn, ev.ts);

  switch (ev.type) {
    case 'skill_loaded':
      push(turn, 'skill', { skill: ev.skill, label: ev.label });
      turn.marks.push({ id: `skill-${ev.seq}`, kind: 'skill', ts: ev.ts, label: `加载剧本：${ev.label}` });
      break;

    case 'agent_spawned': {
      state.draft = emptyDraft();
      // 同一种研究员派了好几位时编上号，不然分不清谁是谁
      const twins = turn.agentIds.map((id) => state.agents.get(id)).filter((a) => a.role === ev.role);
      if (twins.length === 1) { twins[0].short = `${ev.short} 1`; twins[0].v += 1; }
      state.agents.set(ev.agent, {
        ...lane(), id: ev.agent, turn: turn.n, role: ev.role, label: ev.label, short: twins.length ? `${ev.short} ${twins.length + 1}` : ev.short,
        title: ev.title, brief: ev.brief, status: 'running', ts: ev.ts, endTs: null,
        tokens: 0, report: '', p: 0,
      });
      turn.agentIds.push(ev.agent);
      const last = turn.items[turn.items.length - 1];
      if (last && last.type === 'dispatch') { last.agents.push(ev.agent); last.v += 1; } else push(turn, 'dispatch', { agents: [ev.agent] });
      turn.marks.push({ id: ev.agent, kind: 'spawn', ts: ev.ts, label: `派发：${ev.label}` });
      break;
    }

    case 'agent_progress':
      if (agent && ev.tokens) { agent.tokens = ev.tokens; agent.p += 1; }
      break;

    case 'agent_finished':
      if (!agent) break;
      if (ev.report) agent.report = ev.report;
      if (ev.status) {
        const first = agent.status === 'running';
        agent.status = ev.status;
        agent.endTs = agent.endTs || ev.ts;
        for (const step of agent.steps) if (step.endTs === null) { step.endTs = ev.ts; step.v += 1; }
        agent.rows = [];
        if (first) push(turn, 'report', { agent: ev.agent });
      }
      agent.v += 1;
      break;

    case 'thinking':
    case 'text':
      if (agent) {
        // 子 agent 的最后一段长文字就是它交回的报告
        if (ev.type === 'text' && ev.text.length >= 200) agent.report = ev.text;
        agent.steps.push({ id: `${ev.type}-${ev.seq}`, kind: ev.type, text: ev.text, ts: ev.ts, endTs: ev.ts, ok: true, v: 0 });
        agent.v += 1;
      } else {
        push(turn, ev.type, { text: ev.text });
        dropDraft(state);
      }
      break;

    case 'delta': {
      const draft = { ...state.draft, v: state.draft.v + 1 };
      if (ev.block === 'tool_input') {
        const same = draft.tool && draft.tool.id === ev.id;
        draft.tool = { id: ev.id, tool: ev.tool, json: (same ? draft.tool.json : '') + ev.text };
      } else draft[ev.block] += ev.text;
      state.draft = draft;
      break;
    }

    case 'tool_call': {
      const owner = agent || turn.main;
      const step = {
        id: ev.id, kind: ev.tool, name: ev.name, label: ev.label, detail: ev.detail || '',
        ts: ev.ts, endTs: null, ok: null, text: '', links: null, data: null, agent: agent ? agent.id : 'main', v: 0,
      };
      step.row = takeRow(owner.rows, step);
      owner.steps.push(step);
      owner.counts[ev.tool === 'search' || ev.tool === 'fetch' ? ev.tool : 'tool'] += 1;
      owner.v += 1;
      state.steps.set(ev.id, step);
      if (!agent) {
        dropDraft(state);
        push(turn, 'tool', { step });
      }
      break;
    }

    case 'tool_result': {
      const step = state.steps.get(ev.id);
      if (!step) break;
      const owner = agent || turn.main;
      Object.assign(step, { endTs: ev.ts, ok: ev.ok, text: ev.text || '', links: ev.links || null, data: ev.data || null });
      step.v += 1;
      for (const link of step.links || []) state.titles.set(urlKey(link.url), link.title);
      if (ev.title && !state.titles.get(urlKey(step.label))) state.titles.set(urlKey(step.label), ev.title);
      owner.rows[step.row] = null;
      if (!ev.ok) owner.counts.failed += 1;
      owner.v += 1;
      if (!agent) {
        const item = turn.items.find((i) => i.step === step);
        if (item) item.v += 1;
      }
      break;
    }

    case 'rows_saved':
      state.fills.push({ id: `fill-${ev.seq}`, rows: ev.rows, failed: ev.failed || [], ts: ev.ts, turn: turn.n });
      push(turn, 'fill', { index: state.fills.length - 1 });
      turn.marks.push({ id: `fill-${ev.seq}`, kind: 'save_rows', ts: ev.ts, label: `填进选品表 ${ev.rows.length} 行：${ev.rows.slice(0, 4).map((r) => r.name).join('、')}${ev.rows.length > 4 ? '等' : ''}` });
      break;

    case 'card_saved':
      state.cards.push({ id: `card-${ev.seq}`, card: ev.card, paths: ev.paths || {}, ts: ev.ts, turn: turn.n });
      push(turn, 'card', { index: state.cards.length - 1 });
      turn.marks.push({ id: `card-${ev.seq}`, kind: 'save_card', ts: ev.ts, label: `存下品类卡：${ev.card.variety || ev.card.category || ''}` });
      break;

    case 'feishu': {
      const it = state.cards.find((c) => ev.card && c.paths.json === ev.card) || state.cards[state.cards.length - 1];
      if (it) it.feishu = ev.status;
      break;
    }

    case 'notice':
      push(turn, 'notice', { level: ev.level, text: ev.text });
      break;

    case 'stopping':
      turn.stopping = true;
      break;

    case 'turn_finished':
      Object.assign(turn, { status: ev.status, endTs: ev.ts, durationMs: ev.duration_ms, usage: ev.usage, error: ev.error || '' });
      for (const step of turn.main.steps) if (step.endTs === null) { step.endTs = ev.ts; step.v += 1; }
      turn.main.rows = [];
      turn.main.v += 1;
      state.draft = emptyDraft();
      push(turn, 'end', { status: ev.status, error: ev.error || '' });
      break;

    default:
  }
}

/** 一次调研里同一行可能补好几次：按编号合并，同一类背书以后写的为准。 */
export function filledRows(fills) {
  const rows = new Map();
  for (const r of fills.flatMap((f) => f.rows)) {
    const old = rows.get(r.id);
    const types = new Set(r.credentials.map((c) => c.type));
    rows.set(r.id, old ? { ...old, ...r, new: old.new || r.new, credentials: [...old.credentials.filter((c) => !types.has(c.type)), ...r.credentials] } : r);
  }
  return [...rows.values()];
}

export const cardScore = (card) => Number(card.recommendation && card.recommendation.score) || 0;

/** 默认打开哪张品类卡：最近一轮里推荐指数最高的，一样高就选先存的。 */
export function mainCard(cards) {
  const { turn } = cards[cards.length - 1];
  return cards.reduce((best, c, i) => (c.turn === turn && (best < 0 || cardScore(c.card) > cardScore(cards[best].card)) ? i : best), -1);
}

export const isTool = (step) => step.kind !== 'thinking' && step.kind !== 'text';

/** 一个子 agent 现在在干什么：优先取还没返回的调用。 */
export function currentStep(agent) {
  for (let i = agent.steps.length - 1; i >= 0; i -= 1) {
    if (isTool(agent.steps[i]) && agent.steps[i].endTs === null) return agent.steps[i];
  }
  return null;
}

/** 主 agent 的等待区间 [开始, 结束]：有子 agent 在跑、自己没有动静。结束为 null 表示还在等。 */
export function waitingSpans(state, turn) {
  const agents = turn.agentIds.map((id) => state.agents.get(id));
  const spans = [];
  turn.busy.forEach(([, from], i) => {
    const next = turn.busy[i + 1];
    const until = next ? next[0] : turn.endTs;
    const running = agents.filter((a) => a.ts <= from && (a.endTs === null || a.endTs > from));
    if (!running.length) return;
    const ends = running.map((a) => a.endTs);
    if (until !== null) ends.push(until);
    spans.push([from, until === null && ends.includes(null) ? null : Math.min(until ?? Infinity, Math.max(...ends.filter(Boolean)))]);
  });
  return spans;
}

const QUIET = 12;       // 主研究员这么多秒没写出新内容，就说一声
const RETRY = 30;       // 满这么多秒自动断开重来，和 config.py 的 CLAUDE_BYTE_STREAM_IDLE_TIMEOUT_MS 一致

/** 模型卡住时给人看的一句话。工具在跑、研究员在干活的时候没有新内容是正常的。 */
export function stallNote(state, turn, now) {
  if (turn.stopping || turn.main.steps.some((s) => s.endTs === null) || turn.agentIds.some((id) => state.agents.get(id).status === 'running')) return '';
  const quiet = Math.floor((now - state.lastTs) / 1000);
  if (quiet < QUIET) return '';
  return quiet < RETRY ? `模型 ${quiet} 秒没动静了，满 ${RETRY} 秒会自动重来` : '刚才断了，正在重新生成，写完会一起出来';
}

/** 主 agent 此刻在做什么，时间轴和对话末尾的等待行共用。 */
export function mainActivity(state, turn) {
  const { draft } = state;
  if (turn.stopping) return '正在停止';
  if (draft.tool) {
    if (draft.tool.tool === 'save_rows') return `正在填选品表，已写 ${compact(draft.tool.json.length)} 字`;
    if (draft.tool.tool === 'save_card') return `正在撰写品类卡，已写 ${compact(draft.tool.json.length)} 字`;
    if (draft.tool.tool === 'agent') return '正在写任务书，准备派发研究员';
    return '正在准备下一步';
  }
  if (draft.text) return '正在写回答';
  if (draft.thinking) return '正在思考';
  const busy = turn.main.steps.filter((step) => step.endTs === null).pop();
  if (busy) return `正在${TOOL_VERB[busy.kind] || `调用 ${busy.name}`}`;
  const left = turn.agentIds.filter((id) => state.agents.get(id).status === 'running').length;
  return left ? `等 ${left} 位研究员交回报告` : '正在思考';
}
