// 右栏：结果（填进表的行，旧会话是品类卡）、研究员明细、来源。没点过标签时自动跟着进展切换。

import { cardView, writingRow } from './card.js';
import { h, icon, reconcile, setText } from './dom.js';
import { compact, duration, host, mmss, splitVariety, urlKey } from './format.js';
import { TOOL_VERB, agentLabel, statusIcon, stepTitle } from './labels.js';
import { markdown } from './markdown.js';
import { parsePartial } from './partial-json.js';
import { resultDraft, resultView } from './result.js';
import { agentStatus, cur, focusTurn, turnStatus } from './session.js';
import { KINDS, collectSources } from './sources.js';
import { avatar } from './sprites.js';
import { cardScore, isTool, mainCard } from './store.js';
import { actions, toggleOpen, ui } from './ui.js';

const link = (url, text) => h('a', { href: url, target: '_blank', rel: 'noopener noreferrer' }, text || url);

/** 内容没变就不动，变了整块重画但保住滚动位置。 */
function mount(el, key, render) {
  if (el._key === key) return;
  const { scrollTop } = el;
  const same = el._key && el._key.split('¦')[0] === key.split('¦')[0];
  el._key = key;
  el.replaceChildren(...[render()].flat(Infinity).filter(Boolean));
  el.scrollTop = same ? scrollTop : 0;
}

/** 主研究员正在写的那一份：填表，或者旧会话里的品类卡。 */
function writingResult() {
  const { tool } = cur.state.draft;
  return tool && ['save_rows', 'save_card'].includes(tool.tool) ? tool : null;
}

function autoTab(state) {
  const turn = state.turns[state.turns.length - 1];
  if (!turn) return 'result';
  const done = [...state.fills, ...state.cards];
  if (writingResult() || done.some((x) => x.turn === turn.n)) return 'result';
  if (turn.agentIds.length && turnStatus(turn) === 'running') return 'agent';
  return !done.length && state.agents.size ? 'agent' : 'result';
}

export const currentTab = () => ui.tab || autoTab(cur.state);

/** 右栏正在看的研究员。 */
export function currentAgent() {
  if (currentTab() !== 'agent') return null;
  if (ui.agent && cur.state.agents.has(ui.agent)) return ui.agent;
  const turn = focusTurn();
  return (turn && turn.agentIds[0]) || null;
}

// ---------- 结果 ----------

function drawResult(panel) {
  const { fills, cards } = cur.state;
  const writing = writingResult();
  if (writing && writing.tool === 'save_rows') {
    const near = panel._key && panel._key.startsWith('fill¦') && panel.scrollHeight - panel.scrollTop - panel.clientHeight > 60;
    mount(panel, `fill¦${writing.json.length}`, () => resultDraft(parsePartial(writing.json) || {}, writing.json.length));
    if (!near) panel.scrollTop = panel.scrollHeight;      // 跟着写到的地方走；往回翻了就不跟
    return;
  }
  if (writing) {
    mount(panel, `draft¦${writing.json.length}`, () => [writingRow(writing.json.length), cardView(parsePartial(writing.json) || {}, { draft: true })]);
    return;
  }
  if (fills.length) {
    mount(panel, `${cur.id}/fills¦${fills.length}`, () => resultView(fills));
    return;
  }
  if (!cards.length) {
    const running = cur.state.turns.some((t) => turnStatus(t) === 'running');
    mount(panel, `empty¦${running}|${cur.state.turns.length}`, () => h('div', { class: 'empty' }, h('strong', null, running ? '还没填表' : cur.state.turns.length ? '这次没有填表' : '查到的会列在这里'),
      running ? '研究员的报告汇总之后，查到的产区会一行行填进选品表，也列在这里。' : '问一个单品有哪些产区，或者让它给表里的行补查背书：查到一个产区就填一行，同时进选品表。'));
    return;
  }
  const index = ui.card !== null && cards[ui.card] ? ui.card : mainCard(cards);
  const it = cards[index];
  mount(panel, `${cur.id}/${it.id}¦${cards.length}|${it.feishu || ''}`, () => [
    cards.length > 1 && h('div', { class: 'picker' }, cards.map((c, i) => h('button', { type: 'button', 'aria-pressed': String(i === index), onclick: () => actions.showCard(i) },
      splitVariety(c.card.variety || c.card.category)[0], cardScore(c.card) > 0 && h('b', null, `${cardScore(c.card)}/5`)))),
    cardView(it.card, { ts: it.ts, paths: it.paths, feishu: it.feishu }),
  ]);
}

// ---------- 研究员 ----------

function weather(data) {
  if (!data || !Array.isArray(data.daily)) return null;
  const s = data.summary || {};
  const frost = data.daily.some((d) => d.t_min <= 0);
  return h('div', null,
    h('p', null, `${data.resolved_to || data.place}：最低 ${s.min_temp}℃，最高 ${s.max_temp}℃，累计降水 ${s.total_rain_mm} mm${s.frost_days ? `，${s.frost_days} 天低于 0℃` : ''}`),
    h('div', { class: 'wx' }, data.daily.map((d) => h('div', { class: d.t_min <= 0 ? 'frost' : '' }, h('span', null, d.date.slice(5).replace('-', '/')), h('br'), `${Math.round(d.t_max)}°`, h('br'), `${Math.round(d.t_min)}°`))),
    frost && h('p', { class: 'muted' }, '底色较深的日子最低气温在 0℃ 及以下'));
}

function stepBody(step) {
  if (!isTool(step)) return step.kind === 'text' ? markdown(step.text) : h('div', { class: 'plain' }, step.text);
  if (step.endTs === null) return h('p', null, '还没返回');
  const out = [];
  if (step.detail) out.push(h('p', { class: 'ask' }, step.detail));
  if (step.kind === 'fetch') out.push(h('p', null, link(step.label)));
  if (step.links) {
    out.push(step.links.length
      ? h('ul', { class: 'hits' }, step.links.map((l) => h('li', null, link(l.url, l.title), h('small', null, host(l.url)))))
      : h('p', null, '没有搜到结果'));
  }
  if (step.data) out.push(weather(step.data));
  if (step.text) out.push(step.ok === false ? h('p', null, step.text) : markdown(step.text));
  return out;
}

function stepRow(step, t0) {
  const tool = isTool(step);
  const open = ui.open.has(step.id);
  const what = tool ? stepTitle(cur.state, step) : step.text.replace(/\s+/g, ' ').slice(0, 120);
  const kind = ['search', 'fetch', 'weather', 'text', 'thinking'].includes(step.kind) ? step.kind : 'tool';
  const took = !tool ? '' : step.endTs === null ? h('i', { class: 'dot live' }) : step.ok === false ? '失败' : `${((step.endTs - step.ts) / 1000).toFixed(1)} 秒`;
  return h('div', { class: `step ${kind}${tool ? '' : ' quiet'}${step.ok === false ? ' failed' : ''}${ui.step === step.id ? ' target' : ''}`, dataset: { step: step.id } },
    h('button', { type: 'button', 'aria-expanded': String(open), title: tool ? `${TOOL_VERB[step.kind] || step.name}：${step.label}` : undefined, onclick: () => toggleOpen(step.id) },
      h('span', { class: 'at' }, mmss(step.ts - t0)), icon(step.kind, 14), h('span', { class: 'what' }, what), h('span', { class: 'took' }, took)),
    open && h('div', { class: 'step-body' }, stepBody(step)));
}

function createAgentPanel(panel) {
  const who = h('div', { class: 'who', role: 'group', 'aria-label': '选择研究员' });
  const title = h('h3');
  const task = h('p');
  const face = h('div', { class: 'agent-head' }, title, task);
  const figures = h('div', { class: 'figures num' });
  const TABS = [['steps', '过程'], ['report', '报告'], ['brief', '任务书']];
  const seg = h('div', { class: 'seg', role: 'tablist' }, TABS.map(([id, text]) => h('button', { type: 'button', role: 'tab', dataset: { tab: id }, onclick: () => actions.setAgentTab(id) }, text)));
  const steps = h('div', { class: 'steps' });
  const doc = h('div');
  const scroller = h('div', { class: 'agent-scroll', tabindex: '0' }, steps, doc);
  const top = h('div', { class: 'agent-top' }, who, face, figures, seg);
  const none = h('div', { class: 'empty' }, h('strong', null, '还没有派出研究员'), '派发之后，这里能看到每位研究员搜了什么、读了什么、交回了什么。');
  panel.classList.add('split');
  panel.append(none, top, scroller);
  let shown = null;
  let follow = true;   // 正在调研时，过程列表跟到最新一步；往回翻就不跟了
  scroller.addEventListener('scroll', () => { follow = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 30; }, { passive: true });

  return () => {
    const { state } = cur;
    const id = currentAgent();
    none.hidden = Boolean(id);
    top.hidden = scroller.hidden = !id;
    if (!id) return;
    const a = state.agents.get(id);
    const status = agentStatus(a);
    const turn = state.turns.find((t) => t.n === a.turn);
    reconcile(who, turn.agentIds.map((x) => state.agents.get(x)), {
      key: (x) => x.id, version: (x) => `${agentStatus(x)}|${x.id === id}|${x.short}`,
      render: (x) => h('button', { type: 'button', title: x.title, 'aria-pressed': String(x.id === id), onclick: () => actions.selectAgent(x.id) }, statusIcon(agentStatus(x)), x.short),
    });
    if (face._role !== a.role) {
      face._role = a.role;
      face.replaceChildren(avatar(a.role, 36), title, task);
    }
    setText(title, a.label);
    setText(task, a.title);
    const took = (a.endTs ?? state.lastTs) - a.ts;
    const key = [id, status, a.v, a.p, status === 'running' ? 0 : took].join('|');
    if (figures._key !== key) {
      figures._key = key;
      const fig = (n, text, bad) => h('div', bad ? { class: 'bad' } : null, h('b', null, n), h('span', null, text));
      figures.replaceChildren(...[
        status === 'running' ? null : fig(duration(took), agentLabel(status)),
        fig(a.counts.search, '次搜索'), fig(a.counts.fetch, '个网页'), a.counts.tool > 0 && fig(a.counts.tool, '次其他工具'),
        a.counts.failed > 0 && fig(a.counts.failed, '次失败', true), a.tokens > 0 && fig(compact(a.tokens), 'token'),
      ].filter(Boolean));
    }
    const tab = ui.agentTab || 'steps';
    for (const b of seg.children) b.setAttribute('aria-selected', String(b.dataset.tab === tab));
    steps.hidden = tab !== 'steps';
    doc.hidden = tab === 'steps';
    if (tab === 'steps') {
      reconcile(steps, a.steps, {
        key: (s) => s.id, version: (s) => `${s.v}|${ui.open.has(s.id)}|${ui.step === s.id}|${s.kind === 'fetch' ? state.titles.has(urlKey(s.label)) : ''}`,
        render: (s) => stepRow(s, turn.ts),
      });
    } else if (tab === 'report') {
      mount(doc, `report-${id}¦${a.report.length}|${status}`, () => (a.report && status !== 'running' ? markdown(a.report)
        : h('p', { class: 'empty' }, status === 'running' ? '还在调研，交回报告后显示在这里。' : '这位研究员没有交回报告。')));
    } else mount(doc, `brief-${id}¦`, () => markdown(a.brief || '没有任务书'));

    if (shown !== `${id}|${tab}`) {
      shown = `${id}|${tab}`;
      follow = true;
      scroller.scrollTop = 0;
    }
    const target = ui.scrollTo && steps.querySelector(`[data-step="${CSS.escape(ui.scrollTo)}"]`);
    ui.scrollTo = null;
    if (target) {  // 从时间轴点过来：滚到那一步。不用 scrollIntoView，它会连外层容器一起滚
      follow = false;
      scroller.scrollTop += target.getBoundingClientRect().top - scroller.getBoundingClientRect().top - scroller.clientHeight / 3;
    } else if (tab === 'steps' && status === 'running' && follow) scroller.scrollTop = scroller.scrollHeight;
  };
}

// ---------- 来源 ----------

function drawSources(panel) {
  const { state } = cur;
  let version = state.cards.length + state.fills.length;
  for (const a of state.agents.values()) version += a.counts.fetch * 1000 + (a.endTs ? 1 : 0);
  const done = [...state.steps.values()].filter((s) => s.endTs !== null).length;
  mount(panel, `${cur.id}/sources¦${version}|${done}`, () => {
    const rows = collectSources(state);
    if (!rows.length) return h('div', { class: 'empty' }, h('strong', null, '还没有来源'), '研究员读过的网页、填进表里的出处会列在这里。');
    const count = (kind) => rows.filter((r) => r.kind === kind).length;
    const row = (r) => {
      const { label } = KINDS.find((k) => k.id === r.kind);
      const notes = [host(r.url), label, r.agents.size && `${[...r.agents].join('、')}读过`].filter(Boolean).join('　');
      return h('div', { class: 'src' }, h('i', { class: `k-${r.kind}`, title: label }),
        h('div', null, link(r.url, r.title || r.url), h('small', null, notes, r.ok === false && h('span', { class: 'bad' }, '　没打开'))));
    };
    const group = (title, part) => part.length && [h('h3', { class: 'src-group' }, `${title}（${part.length}）`), part.map(row)];
    const order = (r) => KINDS.findIndex((k) => k.id === r.kind);
    const sorted = [...rows].sort((a, b) => order(a) - order(b));
    return [
      h('div', { class: 'mix' },
        h('div', { class: 'mix-bar', 'aria-hidden': 'true' }, KINDS.filter((k) => count(k.id)).map((k) => h('i', { class: `k-${k.id}`, style: { 'flex-grow': count(k.id) } }))),
        h('div', { class: 'mix-key num' }, KINDS.map((k) => h('span', null, h('i', { class: `k-${k.id}` }), `${k.label} ${count(k.id)}`))),
        h('p', { class: 'muted' }, '按域名粗分，只帮你判断先看哪条。')),
      group(state.fills.length ? '填进了选品表' : '品类卡引用', sorted.filter((r) => r.cited)),
      group('研究员读过、没有引用', sorted.filter((r) => !r.cited)),
    ];
  });
}

// ---------- 标签栏 ----------

export function createInspector(root) {
  const TABS = [['result', '结果'], ['agent', '研究员'], ['sources', '来源']];
  const tabs = h('div', { class: 'tabs', role: 'tablist', 'aria-label': '调研产出' }, TABS.map(([id, text]) => h('button', {
    type: 'button', role: 'tab', id: `tab-${id}`, 'aria-controls': `panel-${id}`, dataset: { tab: id }, onclick: () => actions.setTab(id),
  }, text, h('span', { class: 'count' }))));
  tabs.addEventListener('keydown', (e) => {
    const move = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!move) return;
    const i = TABS.findIndex(([id]) => id === currentTab());
    const [next] = TABS[(i + move + TABS.length) % TABS.length];
    actions.setTab(next);
    tabs.querySelector(`[data-tab="${next}"]`).focus();
  });
  const panels = Object.fromEntries(TABS.map(([id]) => [id, h('div', { class: 'panel', role: 'tabpanel', id: `panel-${id}`, 'aria-labelledby': `tab-${id}`, tabindex: '0' })]));
  root.append(tabs, ...Object.values(panels));
  const drawAgent = createAgentPanel(panels.agent);
  const drawers = { result: () => drawResult(panels.result), agent: drawAgent, sources: () => drawSources(panels.sources) };

  return {
    draw() {
      const tab = currentTab();
      const { state } = cur;
      const filled = new Set(state.fills.flatMap((f) => f.rows.map((r) => r.id))).size;
      const counts = { result: filled || (state.cards.length > 1 ? state.cards.length : ''), agent: state.agents.size || '', sources: collectSources(state).length || '' };
      for (const b of tabs.children) {
        const on = b.dataset.tab === tab;
        b.setAttribute('aria-selected', String(on));
        b.tabIndex = on ? 0 : -1;
        setText(b.lastChild, String(counts[b.dataset.tab]));
      }
      for (const [id, panel] of Object.entries(panels)) panel.hidden = id !== tab;
      drawers[tab]();
    },
  };
}
