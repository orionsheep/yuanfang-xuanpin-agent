// 研究小队：主 agent 和每位研究员各占一条轨道，每次检索是轨道上的一小段，并行的错开排。
// 位置全部用 CSS 变量算（--s 开始、--e 结束、--now 现在、--d 总长，单位都是秒），
// 时钟走动时只改 --now，不用逐个更新色条。

import { h, icon, reconcile, setStyle, setText } from './dom.js';
import { mmss, niceStep } from './format.js';
import { TOOL_VERB, statusIcon, stepTitle, turnLabel } from './labels.js';
import { SPEEDS, agentStatus, cur, exitReplay, focusTurn, isRunning, nowTs, pause, seek, turnStatus } from './session.js';
import { avatar } from './sprites.js';
import { currentStep, filledRows, isTool, mainActivity, waitingSpans } from './store.js';
import { actions, ui } from './ui.js';

const DOMAINS = [60, 90, 120, 180, 240, 300, 420, 600, 900, 1200, 1800, 2700, 3600, 5400, 7200];

const sec = (ms) => (ms / 1000).toFixed(2);
const barClass = (step) => (step.kind === 'search' || step.kind === 'fetch' ? step.kind : 'tool');
const hasTimeline = (turn) => turn.agentIds.length > 0 || turn.main.steps.length > 0;

/** 时间轴总长（秒）。进行中按档位放大，免得每秒都在缩放；结束后正好是这一轮的用时。 */
function domainOf(turn) {
  const whole = cur.full.turns.find((t) => t.n === turn.n) || turn;
  if (whole.endTs !== null) return Math.max(5, (whole.endTs - whole.ts) / 1000);
  const elapsed = Math.max(5, (nowTs() - turn.ts) / 1000);
  if (cur.replay) return Math.max(5, (cur.replay.to - cur.replay.from) / 1000);
  return isRunning() ? DOMAINS.find((d) => d >= elapsed * 1.05) || elapsed * 1.05 : elapsed;
}

/** 同一时刻最多有几路检索在跑。 */
function peakParallel(steps) {
  const edges = steps.flatMap((s) => [[s.ts, 1], [s.endTs ?? Infinity, -1]]).sort((a, b) => a[0] - b[0] || a[1] - b[1]);
  let now = 0;
  let peak = 0;
  for (const [, d] of edges) { now += d; peak = Math.max(peak, now); }
  return peak;
}

function countsText({ search, fetch, tool, failed }) {
  return [search && `搜索 ${search} 次`, fetch && `读网页 ${fetch} 个`, tool && `其他工具 ${tool} 次`, failed && `失败 ${failed} 次`]
    .filter(Boolean).join('，') || '没有用到检索';
}

/** 相隔 3 秒内的派发合成一个点。 */
function mergeMarks(marks) {
  const out = [];
  for (const m of marks) {
    const last = out[out.length - 1];
    if (last && last.kind === 'spawn' && m.kind === 'spawn' && m.ts - last.until < 3000) {
      last.count += 1;
      last.until = m.ts;
      last.label = `派出 ${last.count} 位研究员`;
    } else out.push({ ...m, count: 1, until: m.ts });
  }
  return out;
}

export function createSquad(root) {
  const rounds = h('div', { class: 'speeds rounds', role: 'group', 'aria-label': '看第几轮' });
  const sum = h('span', { class: 'squad-sum' });
  const playBtn = h('button', { class: 'play', type: 'button', onclick: () => actions.togglePlay() });
  const exitBtn = h('button', { class: 'text-btn', type: 'button', onclick: exitReplay }, '看最终结果');
  const speeds = h('div', { class: 'speeds', role: 'group', 'aria-label': '回放速度' },
    SPEEDS.map((n) => h('button', { type: 'button', dataset: { speed: n }, onclick: () => actions.setSpeed(n) }, `${n}×`)));
  const time = h('span', { class: 'time' });
  const foldBtn = h('button', { class: 'squad-fold', type: 'button', 'aria-controls': 'squad-body', onclick: () => actions.toggleSquad() });
  const knob = h('i', { class: 'knob' });
  const ticks = h('div', { class: 'ticks' });
  const axis = h('div', { class: 'axis-track' }, ticks, knob);
  const axisRow = h('div', { class: 'axis' }, h('div'), axis);
  const grid = h('div', { class: 'plot grid', 'aria-hidden': 'true' });
  const lanes = h('div', { class: 'lanes' });
  const head = h('div', { class: 'playhead' });
  const roll = h('div', { class: 'roll-in' }, axisRow, grid, lanes, h('div', { class: 'plot over', 'aria-hidden': 'true' }, head));
  const legend = h('div', { class: 'legend' },
    [['search', '搜索'], ['fetch', '读网页'], ['tool', '其他工具'], ['failed', '失败'], ['waiting', 'Agent 在等'], ['skill', '加载剧本'], ['spawn', '派发'], ['save_rows', '填表']]
      .map(([cls, text]) => h('span', { class: cls }, h('i'), text)));
  const body = h('div', { class: 'squad-body', id: 'squad-body' }, h('div', { class: 'roll' }, roll), legend);
  root.append(h('div', { class: 'squad-head' }, h('h2', null, '研究小队'), rounds, sum,
    h('div', { class: 'transport' }, exitBtn, speeds, time, playBtn, foldBtn)), body);

  let shown = { turn: null, domain: 0 };

  // ---------- 轨道 ----------

  function laneShell({ id, pick, role }) {
    const name = h('span', { class: 'lane-name' });
    const state = h('span', { class: 'lane-state' });
    const marks = h('div', { class: 'layer' });
    const spans = h('div', { class: 'layer' });
    const bars = h('div', { class: 'layer' });
    const now = h('div', { class: 'lane-now' });
    const label = h(pick ? 'button' : 'div', { class: 'lane-label', ...(pick ? { type: 'button', onclick: pick } : {}) }, avatar(role), name, state);
    const el = h('div', { class: 'lane', dataset: { lane: id } }, label, h('div', { class: 'lane-body' }, h('div', { class: 'track' }, spans, bars, marks), now));
    el._p = { label, name, state, marks, spans, bars, now, t0: 0 };
    return el;
  }

  function fillLane(el, lane, t0) {
    const p = el._p;
    p.ts = lane.ts;
    setText(p.name, lane.label);
    if (lane.title) p.label.title = lane.title;
    p.state.replaceChildren(statusIcon(lane.status), lane.stateText, ...(lane.stateMore ? [h('span', { class: 'lane-steps' }, lane.stateMore)] : []));
    p.now.replaceChildren(...lane.now);
    el.style.setProperty('--rows', Math.max(4, lane.steps.reduce((n, s) => Math.max(n, (s.row || 0) + 1), 0)));
    const at = (item, from, to) => {
      item.style.setProperty('--s', sec(from - t0));
      if (to === null) item.style.removeProperty('--e');
      else item.style.setProperty('--e', sec(to - t0));
      return item;
    };
    reconcile(p.spans, lane.spans, {
      key: (s) => s.key, version: (s) => `${s.from}|${s.to}`,
      render: (s, prev) => at(prev || h('i', { class: s.cls, dataset: { tip: s.tip || '' } }), s.from, s.to),
    });
    reconcile(p.bars, lane.steps, {
      key: (s) => s.id, version: (s) => s.v,
      render: (s) => {
        const bar = at(h('i', { class: `bar ${barClass(s)}${s.endTs === null ? ' open' : ''}${s.ok === false ? ' failed' : ''}`, dataset: { step: s.id } }), s.ts, s.endTs);
        bar.style.setProperty('--row', s.row);
        return bar;
      },
    });
    reconcile(p.marks, lane.marks, {
      key: (m) => m.id, version: (m) => m.label,
      render: (m) => at(h('i', { class: `markpt ${m.kind}`, dataset: { tip: m.label, ts: m.ts } }), m.ts, null),
    });
    return el;
  }

  function mainLane(state, turn) {
    const status = turnStatus(turn);
    const spans = waitingSpans(state, turn).map(([from, to], i) => ({ key: i, cls: 'wait', from, to, tip: '等研究员交回报告' }));
    const marks = mergeMarks(turn.marks);
    const saved = turn.items.filter((i) => i.type === 'card').length;
    const filled = filledRows(state.fills.filter((f) => f.turn === turn.n)).length;
    const activity = status === 'running' ? mainActivity(state, turn)
      : [turn.agentIds.length && `派出 ${turn.agentIds.length} 位研究员`, filled && `填表 ${filled} 行`, saved && `存下 ${saved} 张品类卡`].filter(Boolean).join('，') || turnLabel(status);
    return {
      id: `main-${turn.n}`, role: 'main', label: ui.meta ? ui.meta.main_agent : 'Agent', status, ts: turn.ts, spans, marks,
      // 填表已经有标记，这几步只有失败了才画出来（后两个只在以前的会话里有）
      steps: turn.main.steps.filter((s) => !['save_rows', 'save_card', 'feishu'].includes(s.kind) || s.ok === false),
      stateText: status === 'running' ? '' : turnLabel(status), now: [activity],
      version: [turn.main.v, marks.map((m) => m.label).join(), spans.map((s) => `${s.from}-${s.to}`).join(), status, activity].join('|'),
    };
  }

  function agentLane(state, id) {
    const a = state.agents.get(id);
    const status = agentStatus(a);
    const step = status === 'running' ? currentStep(a) : null;
    const tools = a.steps.filter(isTool);
    let now = [countsText(a.counts)];
    if (step) now = [h('b', null, TOOL_VERB[step.kind] || step.name), stepTitle(state, step)];
    else if (status === 'running') now = [tools.length ? '正在看结果' : '正在读任务书'];
    return {
      id, role: a.role, label: a.short, title: a.title, status, ts: a.ts, steps: tools, marks: [],
      spans: [{ key: 'life', cls: 'span', from: a.ts, to: status === 'interrupted' ? cur.state.lastTs : a.endTs }],
      stateText: status === 'running' ? '' : mmss((a.endTs ?? cur.state.lastTs) - a.ts),
      stateMore: status === 'running' ? '' : `${tools.length} 步`,
      now, pick: () => actions.selectAgent(id), version: `${a.v}|${status}`,
    };
  }

  /** 还没派出去的研究员：没有任务时是一排待命的名片，主研究员正在想怎么派时是空轨道。 */
  function idleRow(info, card) {
    return { id: `${card ? 'mate' : 'idle'}-${info.name}`, idle: true, card, info, version: 0 };
  }

  const drawIdle = ({ card, info }) => (card
    ? h('div', { class: 'mate' }, avatar(info.name, 30), h('span', null, h('b', null, info.label), h('small', null, h('i', { class: 'dot' }), '待命')), h('p', null, info.description))
    : h('div', { class: 'lane idle' }, h('div', { class: 'lane-label' }, avatar(info.name, 18), h('span', { class: 'lane-name' }, info.short)),
      h('div', { class: 'lane-body' }, h('div', { class: 'lane-now' }, '待命'))));

  function drawLanes(state, turn) {
    const roster = ui.meta ? ui.meta.agents : [];
    let rows;
    if (!turn) rows = roster.map((a) => idleRow(a, true));
    else {
      rows = [mainLane(state, turn), ...turn.agentIds.map((id) => agentLane(state, id))];
      if (!turn.agentIds.length && turnStatus(turn) === 'running') rows.push(...roster.map((a) => idleRow(a, false)));
    }
    lanes.classList.toggle('roster', !turn);
    reconcile(lanes, rows, {
      key: (r) => r.id, version: (r) => r.version,
      render: (r, prev) => {
        if (r.idle) return drawIdle(r);
        return fillLane(prev || laneShell(r), r, turn.ts);
      },
    });
    const picked = actions.currentAgent();
    for (const row of lanes.children) {
      const on = Boolean(picked) && row.dataset.lane === picked;
      row.classList.toggle('picked', on);
      if (row._p && row._p.label.tagName === 'BUTTON') row._p.label.setAttribute('aria-pressed', on);
    }
    const old = lanes.querySelector('.bar.on');
    if (old && old.dataset.step !== ui.step) old.classList.remove('on');
    if (ui.step) lanes.querySelector(`.bar[data-step="${CSS.escape(ui.step)}"]`)?.classList.add('on');
  }

  // ---------- 刻度 ----------

  function drawAxis(d) {
    const step = niceStep(d * 1000, Math.min(7, Math.max(2, Math.floor(axis.clientWidth / 50)))) / 1000;  // 窄屏上少画几个，免得数字挤在一起
    const marks = [];
    for (let t = 0; t <= d; t += step) marks.push(t);
    ticks.replaceChildren(...marks.map((t) => h('span', { class: `tick${t > d * 0.96 ? ' last' : ''}`, style: { left: `${(t / d) * 100}%` } }, mmss(t * 1000))));
    grid.replaceChildren(...marks.slice(1).map((t) => h('i', { style: { left: `${(t / d) * 100}%` } })));
    roll.style.setProperty('--d', d);
  }

  // ---------- 整体 ----------

  function draw() {
    const { state, replay } = cur;
    const turn = focusTurn();
    const timeline = Boolean(turn && (hasTimeline(turn) || turnStatus(turn) === 'running' || replay));
    const full = turn && cur.full.turns.find((t) => t.n === turn.n);
    const canReplay = Boolean(full && hasTimeline(full) && !isRunning());

    axisRow.hidden = grid.hidden = legend.hidden = head.parentNode.hidden = !timeline;
    const many = cur.full.turns.filter(hasTimeline);
    rounds.hidden = many.length < 2;
    reconcile(rounds, many, {
      key: (t) => t.n, version: (t) => `${turn && t.n === turn.n}|${Boolean(replay)}`,
      render: (t, prev) => {
        const b = prev || h('button', { type: 'button', onclick: () => actions.showTurn(t.n) }, `第 ${t.n} 轮`);
        b.setAttribute('aria-pressed', Boolean(turn && t.n === turn.n));
        b.disabled = Boolean(replay);
        b.hidden = Boolean(replay) && !(turn && t.n === turn.n);   // 回放时按钮多，只留正在放的这一轮
        return b;
      },
    });

    if (!turn) setText(sum, ui.meta ? `${ui.meta.agents.length} 位研究员待命，收到任务后并行检索` : '');
    else if (!turn.agentIds.length) setText(sum, turnStatus(turn) === 'running' ? '' : '这一轮由主研究员直接完成，没有派出研究员');
    else {
      const agents = turn.agentIds.map((id) => state.agents.get(id));
      const steps = agents.flatMap((a) => a.steps.filter(isTool));
      const done = agents.filter((a) => a.endTs !== null).length;
      setText(sum, turnStatus(turn) === 'running'
        ? `${done}/${agents.length} 位已结束，检索 ${steps.length} 次`
        : `${agents.length} 位研究员，检索 ${steps.length} 次，最多 ${peakParallel(steps)} 路并行`);
    }

    const folded = ui.squadFolded;
    root.classList.toggle('folded', folded);
    root.classList.toggle('replaying', Boolean(replay));
    body.hidden = folded;
    if (foldBtn.dataset.folded !== String(folded)) {
      foldBtn.dataset.folded = folded;
      foldBtn.setAttribute('aria-expanded', String(!folded));
      foldBtn.replaceChildren(folded ? '展开' : '收起', icon('chevron', 12));
      roll.style.removeProperty('--d');   // 收着的时候量不到宽度，展开后重画刻度
    }

    playBtn.hidden = !canReplay;
    speeds.hidden = exitBtn.hidden = !replay;   // 速度只在回放时有用，平时把地方让给说明文字
    const mode = replay ? (replay.playing ? 'pause' : 'play') : 'replay';
    if (playBtn.dataset.mode !== mode) {
      playBtn.dataset.mode = mode;
      playBtn.replaceChildren(icon(mode, 13), { pause: '暂停', play: '继续', replay: '回放' }[mode]);
    }
    for (const b of speeds.children) b.setAttribute('aria-pressed', Number(b.dataset.speed) === cur.speed);
    axis.classList.toggle('seekable', canReplay);
    if (canReplay) {
      axis.setAttribute('role', 'slider');
      axis.setAttribute('aria-label', '回放进度');
      axis.tabIndex = 0;
    } else {
      axis.removeAttribute('role');
      axis.removeAttribute('tabindex');
    }

    drawLanes(state, turn);
    shown = { turn, domain: 0 };
    tick();
  }

  /** 只更新随时间走动的部分。 */
  function tick() {
    const { turn } = shown;
    time.hidden = !turn;
    if (!turn) return;
    const d = domainOf(turn);
    if (d !== shown.domain) {
      if (Number(roll.style.getPropertyValue('--d')) !== d) drawAxis(d);
      shown.domain = d;
    }
    const running = turnStatus(turn) === 'running';
    const now = running || cur.replay ? nowTs() : turn.endTs ?? cur.state.lastTs;
    const elapsed = now - turn.ts;
    setStyle(roll, '--now', sec(Math.min(elapsed, d * 1000)));
    const moving = running || Boolean(cur.replay);
    head.hidden = knob.hidden = !moving;
    setText(time, cur.replay ? `${mmss(elapsed)} / ${mmss(d * 1000)}` : mmss(elapsed));
    if (axis.hasAttribute('role')) {
      axis.setAttribute('aria-valuemin', 0);
      axis.setAttribute('aria-valuemax', Math.round(d));
      axis.setAttribute('aria-valuenow', Math.round(elapsed / 1000));
      axis.setAttribute('aria-valuetext', mmss(elapsed));
    }
    for (const row of lanes.children) {
      if (row._p && row._p.state.querySelector('.dot')) setText(row._p.state.lastChild, mmss(now - row._p.ts));
    }
  }

  new ResizeObserver(() => { if (shown.domain) drawAxis(shown.domain); }).observe(axis);

  // ---------- 拖动刻度条 ----------

  const seekTo = (x) => {
    const turn = focusTurn(cur.full);
    const box = axis.getBoundingClientRect();
    seek(turn.ts + Math.min(1, Math.max(0, (x - box.left) / box.width)) * domainOf(turn) * 1000);
  };
  axis.addEventListener('pointerdown', (e) => {
    if (!axis.classList.contains('seekable') || e.button) return;
    axis.setPointerCapture(e.pointerId);
    pause();
    seekTo(e.clientX);
  });
  axis.addEventListener('pointermove', (e) => { if (axis.hasPointerCapture(e.pointerId)) seekTo(e.clientX); });
  axis.addEventListener('keydown', (e) => {
    const turn = focusTurn(cur.full);
    if (!turn || !axis.classList.contains('seekable')) return;
    const at = cur.replay ? cur.replay.clock : turn.endTs;
    const to = { ArrowLeft: at - 5000, ArrowRight: at + 5000, Home: turn.ts, End: turn.endTs }[e.key];
    if (to === undefined) return;
    e.preventDefault();
    pause();
    seek(to);
  });

  // ---------- 悬停提示、点击 ----------

  const tip = document.getElementById('tip');
  function tipFor(target) {
    const { turn } = shown;
    const bar = target.closest('.bar');
    if (bar) {
      const s = cur.state.steps.get(bar.dataset.step);
      if (!s) return null;
      const took = s.endTs === null ? '还没返回' : `${((s.endTs - s.ts) / 1000).toFixed(1)} 秒`;
      return [h('strong', null, `${TOOL_VERB[s.kind] || s.name}　`), stepTitle(cur.state, s),
        h('small', null, `${mmss(s.ts - turn.ts)} 开始，${took}${s.ok === false ? '，失败' : ''}`)];
    }
    const other = target.closest('.markpt, .wait');
    if (!other) return null;
    return [other.dataset.tip, other.dataset.ts && h('small', null, mmss(Number(other.dataset.ts) - turn.ts))];
  }
  lanes.addEventListener('pointermove', (e) => {
    const content = e.pointerType === 'touch' ? null : tipFor(e.target);
    tip.hidden = !content;
    if (!content) return;
    tip.replaceChildren(...content.filter(Boolean));
    const { offsetWidth: w, offsetHeight: th } = tip;
    tip.style.left = `${Math.min(window.innerWidth - w - 8, Math.max(8, e.clientX - w / 2))}px`;
    tip.style.top = `${e.clientY + 18 + th > window.innerHeight ? e.clientY - th - 12 : e.clientY + 18}px`;
  });
  lanes.addEventListener('pointerleave', () => { tip.hidden = true; });
  lanes.addEventListener('click', (e) => {
    if (e.target.closest('.lane-label')) return;
    const bar = e.target.closest('.bar');
    const lane = e.target.closest('.lane');
    if (bar) actions.selectStep(bar.dataset.step);
    else if (lane && lane._p && lane._p.label.tagName === 'BUTTON') actions.selectAgent(lane.dataset.lane);
  });

  return { draw, tick };
}
