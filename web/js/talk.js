// 和主 agent 的对话：提问、思考、派发、交回报告、填表、最终回答，以及正在生成的草稿。

import { agentAvatar } from './avatar.js';
import { scoreTile } from './card.js';
import { h, icon, reconcile } from './dom.js';
import { compact, duration, sizeLabel, splitVariety } from './format.js';
import { TOOL_VERB, agentLabel, statusText, stepTitle, turnLabel } from './labels.js';
import { markdown } from './markdown.js';
import { patrolBox, patrolVersion } from './patrol.js';
import { scoreBox } from './row.js';
import { agentStatus, cur, isRunning, nowTs, turnStatus } from './session.js';
import { avatar, skillArt } from './sprites.js';
import { mainActivity, stallNote } from './store.js';
import { actions, invalidate, toggleOpen, ui } from './ui.js';

/** Agent 的一段回复：左边小头像，右边气泡。 */
const sayRow = (body, state = 'idle') => h('div', { class: 'say-row' }, agentAvatar(30, state, '时令选品 Agent'), h('div', { class: 'say' }, body));

const busyDots = () => h('span', { class: 'busy', 'aria-hidden': 'true' }, h('i'), h('i'), h('i'));

function fold(id, title, body) {
  const open = ui.open.has(id);
  return h('div', { class: `fold${open ? ' open' : ''}` },
    h('button', { type: 'button', 'aria-expanded': String(open), onclick: () => toggleOpen(id) }, icon('chevron', 13), title),
    open && h('div', { class: 'fold-body' }, body));
}

const agentTime = (a) => (a.endTs === null ? '' : `，用时 ${duration(a.endTs - a.ts)}`);

const RENDER = {
  user: (item) => h('div', { class: 'you' }, item.text, item.files && item.files.length > 0
    && h('div', { class: 'you-files' }, item.files.map((f) => h('span', { class: 'chip' }, icon('fetch', 13), h('span', null, f.name), h('small', null, sizeLabel(f.bytes || 0)))))),
  thinking: (item) => fold(item.id, `思考过程，${compact(item.text.length)} 字`, item.text),
  text: (item) => sayRow(markdown(item.text)),
  skill: (item) => h('div', { class: 'act' }, icon('skill'), h('span', null, '按剧本 ', h('b', null, item.label), ' 开展工作')),

  dispatch: (item) => h('div', { class: 'crew' },
    h('div', { class: 'crew-head' }, icon('team'), `派出 ${item.agents.length} 位研究员`),
    item.agents.map((id) => {
      const a = cur.state.agents.get(id);
      return h('button', { class: 'crew-row', type: 'button', onclick: () => actions.selectAgent(id) },
        avatar(a.role, 18), h('b', null, a.label), h('span', { class: 'grow' }, a.title), statusText(agentStatus(a)));
    })),

  report: (item) => {
    const a = cur.state.agents.get(item.agent);
    const status = agentStatus(a);
    const ok = status === 'completed';
    return h('button', { class: `act${status === 'failed' ? ' bad' : ''}`, type: 'button', onclick: () => actions.selectAgent(item.agent, 'report') },
      avatar(a.role, 12), icon(ok ? 'check' : status === 'stopped' ? 'stopped' : 'warn', 14),
      h('span', { class: 'grow' }, h('b', null, a.short), ok ? ` 交回报告${agentTime(a)}` : ` ${agentLabel(status)}${agentTime(a)}`),
      ok && h('span', { class: 'link-ish' }, '看报告'));
  },

  tool: (item) => {
    const s = item.step;
    const id = `tool-${s.id}`;
    const open = ui.open.has(id);
    const note = s.kind === 'feishu' && s.text ? s.text : stepTitle(cur.state, s);
    return h('div', null,
      h('button', { class: `act${s.ok === false ? ' bad' : ''}`, type: 'button', 'aria-expanded': String(open), onclick: () => toggleOpen(id) },
        icon(s.ok === false ? 'warn' : s.kind), h('b', null, TOOL_VERB[s.kind] || s.name),
        h('span', { class: 'grow' }, note), s.endTs === null ? busyDots() : s.ok === false && '失败'),
      open && h('div', { class: 'fold-body' }, s.links && s.links.length
        ? h('ul', { class: 'hits' }, s.links.map((l) => h('li', null, h('a', { href: l.url, target: '_blank', rel: 'noopener noreferrer' }, l.title || l.url))))
        : s.text || (s.data ? JSON.stringify(s.data.summary || s.data) : '没有返回内容')));
  },

  fill: (item) => {
    const { rows, failed } = cur.state.fills[item.index];
    const fresh = rows.filter((r) => r.new).length;
    return h('div', { class: 'crew' },
      h('div', { class: 'crew-head' }, icon('save_rows'), `填进选品表 ${rows.length} 行`,
        h('small', null, [fresh && `新增 ${fresh} 行`, rows.length > fresh && `补背书 ${rows.length - fresh} 行`].filter(Boolean).join('，'))),
      [...rows].sort((a, b) => (b.score || 0) - (a.score || 0)).map((r) => h('button', { class: 'crew-row filled', type: 'button', title: '在选品表里打开这一行', onclick: () => actions.showRow(r.id) },
        scoreBox(r), h('b', null, r.name), h('span', { class: 'grow' }, [r.origin, r.season].filter(Boolean).join(' · ')), h('span', { class: 'link-ish' }, '在表里看'))),
      failed.length > 0 && h('p', { class: 'crew-note' }, `${failed.length} 行没存进去：${failed.map((f) => f.error).join('；')}`));
  },

  card: (item) => {
    const { card } = cur.state.cards[item.index];
    const [name, alias] = splitVariety(card.variety || card.category);
    const score = card.recommendation && card.recommendation.score;
    return h('button', { class: 'cardlet', type: 'button', onclick: () => actions.showCard(item.index) },
      score && scoreTile(score, 'mini'),
      h('span', null, h('strong', null, name), h('small', null, [card.category, alias].filter(Boolean).join('　'))),
      h('span', { class: 'link-ish' }, '看品类卡'));
  },

  notice: (item) => h('div', { class: `act${item.level === 'error' ? ' bad' : ''}` }, icon('warn'), h('span', null, item.text)),

  end: (item, turn) => {
    const { status } = item;
    const took = turn.endTs - turn.ts;
    const facts = [status === 'success' ? `用时 ${duration(took)}` : `${turnLabel(status)}，用时 ${duration(took)}`];
    if (turn.usage) facts.push(`${turn.usage.main_only ? 'Agent' : '全部'}用量 ${compact(turn.usage.input + turn.usage.output)} token`);
    return h('div', null,
      item.error && h('div', { class: 'act bad' }, icon('warn'), h('span', null, item.error)),
      h('div', { class: 'turn-end' }, facts.join('，')));
  },
};

function versionOf(item) {
  const open = ui.open.has(item.id) || (item.step && ui.open.has(`tool-${item.step.id}`));
  const agents = (item.agents || (item.agent ? [item.agent] : [])).map((id) => cur.state.agents.get(id)).map((a) => agentStatus(a) + a.short);
  return [item.v, open, agents.join(), item.step ? item.step.v : ''].join('|');
}

function stall() {
  const turn = cur.state.turns[cur.state.turns.length - 1];
  return turn && turnStatus(turn) === 'running' ? stallNote(cur.state, turn, nowTs()) : '';
}

/** 正在生成、还没成为正式条目的内容。 */
function draftRows() {
  const { state } = cur;
  const turn = state.turns[state.turns.length - 1];
  const rows = [];
  if (cur.pending) {
    rows.push({ id: 'pending', v: cur.pending, render: () => h('div', { class: 'you' }, cur.pending) });
    rows.push({ id: 'wait', v: 'boot', render: () => h('div', { class: 'act' }, busyDots(), '正在启动') });
    return rows;
  }
  if (!turn || turnStatus(turn) !== 'running') return rows;
  const { draft } = state;
  const note = stall();
  if (draft.text) {
    rows.push({
      id: 'draft-text', v: draft.text.length,
      render: (prev) => {
        const body = markdown(draft.text);
        (body.lastElementChild || body).classList.add('caret');
        if (!prev) return sayRow(body, 'think');
        prev.querySelector('.say').replaceChildren(body);
        return prev;
      },
    });
    if (!note) return rows;
  }
  const text = [mainActivity(state, turn), note].filter(Boolean).join('。');
  const tail = draft.tool || turn.stopping ? '' : draft.thinking.slice(-220);
  rows.push({
    id: 'wait', v: `${text}|${tail}`,
    render: () => h('div', null, h('div', { class: 'act', role: 'status' }, busyDots(), text), tail && h('div', { class: 'fold-body tail' }, tail)),
  });
  return rows;
}

function hello() {
  const skills = ui.meta ? ui.meta.skills : [];
  return h('div', { class: 'hello' },
    h('div', { class: 'hero' },
      h('div', { class: 'hello-fugu' }, agentAvatar(104, 'happy', '时令选品 Agent')),
      h('h2', null, '今天想找', h('em', null, '哪个单品？')),
      h('p', { class: 'hero-sub' }, '说一个单品或时令，Agent 带研究员同时去查，查到的一行行填进选品表，由你核对。'),
      h('div', { class: 'composer-slot' }),
      skills.length > 0 && h('div', { class: 'plays' }, skills.map((s) => h('button', { class: 'play-chip', type: 'button', title: `试试：${s.example}`, onclick: () => actions.fillPrompt(s.example) },
        skillArt(s.name), h('span', null, s.label))))),
    patrolBox(3));
}

export function createTalk(scroller, list, latestBtn) {
  let pinned = true;
  let opened = null;        // 已经定位过的会话，'new' 表示欢迎页
  latestBtn.prepend(icon('down', 13));

  const toBottom = () => { scroller.scrollTop = scroller.scrollHeight; };
  const track = () => {
    pinned = scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 40;
    latestBtn.hidden = pinned || cur.id === null;
  };
  scroller.addEventListener('scroll', track, { passive: true });
  latestBtn.addEventListener('click', () => { pinned = true; toBottom(); });
  // 内容变高（图片、字体、展开）时如果本来就贴着底部，继续贴着
  new ResizeObserver(() => { if (pinned && cur.id !== null) toBottom(); }).observe(scroller);

  let noted = '';

  function draw() {
    const { state } = cur;
    const rows = [];
    noted = stall();
    if (cur.id === null && !cur.pending) rows.push({ id: `hello-${ui.meta ? 1 : 0}`, v: patrolVersion(), render: hello });
    for (const turn of state.turns) {
      for (const item of turn.items) {
        if (item.type === 'tool' && ['save_rows', 'save_card'].includes(item.step.kind) && item.step.ok) continue;  // 后面紧跟着填了哪几行
        rows.push({ id: item.id, v: versionOf(item), render: () => RENDER[item.type](item, turn) });
      }
    }
    rows.push(...draftRows());
    const keep = pinned;
    reconcile(list, rows, { key: (r) => `${cur.id}/${r.id}`, version: (r) => r.v, render: (r, prev) => r.render(prev) });

    if (cur.id === null) {
      if (opened !== 'new') scroller.scrollTop = 0;
      opened = 'new';
    } else if (!cur.replay && opened !== cur.id && state.turns.length) {
      // 打开一个结束了的会话，或者回放放完：停在最后一段回答的开头，而不是它的末尾。还在跑的就跟着最新内容走
      opened = cur.id;
      const last = isRunning() ? null : [...list.querySelectorAll('.say')].pop();
      if (last) scroller.scrollTop = Math.max(0, last.offsetTop - 16);
      else toBottom();
    } else {
      if (cur.replay) opened = null;
      if (keep) toBottom();
    }
    track();   // 换到内容更短的会话时不会触发滚动事件，这里补一次
  }

  /** 没有新事件时也会被叫到：卡住的提示要跟着秒数走。 */
  function tick() {
    if (cur.id !== null && stall() !== noted) invalidate();
  }

  return { draw, tick, pin() { pinned = true; toBottom(); } };
}
