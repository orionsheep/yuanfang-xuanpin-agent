// 选品表的一行：上市期条、条件格、右边的详情。表格页和调研结果都用。

import { h, icon } from './dom.js';
import { host } from './format.js';
import { actions } from './ui.js';

export const STATUS = { yes: '满足', hint: '有线索', none: '没有', todo: '还没查' };

// ---------- 上市期条：从本月起往后 12 个月，左边缘就是现在 ----------

const day = (iso) => new Date(`${iso}T00:00:00`);
const pct = (n) => `${(n * 100).toFixed(2)}%`;

export function axisOf(today) {
  const now = day(today);
  const from = new Date(now.getFullYear(), now.getMonth(), 1);
  const to = new Date(now.getFullYear() + 1, now.getMonth(), 1);
  return {
    from, to, now, months: Array.from({ length: 12 }, (_, i) => ((now.getMonth() + i) % 12) + 1),
    x: (d) => Math.min(1, Math.max(0, (d - from) / (to - from))),
  };
}

const on = (year, md) => {
  const [m, d] = md.split('-').map(Number);
  return new Date(year, m - 1, Math.min(d, new Date(year, m, 0).getDate()));
};

/** 「月-日」的窗口落在这 12 个月里的几段，跨年的可能分成两段。 */
function spans(ax, start, end) {
  const out = [];
  for (let y = ax.from.getFullYear() - 1; y <= ax.to.getFullYear(); y += 1) {
    const a = on(y, start);
    const b = on(y, end) < a ? on(y + 1, end) : on(y, end);
    const left = ax.x(a);
    const right = ax.x(new Date(b.getTime() + 864e5));
    if (right > left) out.push([left, right]);
  }
  return out;
}

/** period 是正在看的那段日子，在条上垫一层底色。 */
export function strip(row, ax, period) {
  const s = row.season;
  const bar = (cls, range) => range && range[0] && range[1]
    && spans(ax, range[0], range[1]).map(([a, b]) => h('i', { class: cls, style: { left: pct(a), width: pct(b - a) } }));
  const best = s.peak || s.best;
  const look = period && [ax.x(day(period.first)), ax.x(new Date(day(period.last).getTime() + 864e5))];
  return h('div', { class: `strip${s.forced ? ' forced' : ''}`, role: 'img', 'aria-label': `${s.text}，${row.state.label}` },
    look && h('u', { style: { left: pct(look[0]), width: pct(look[1] - look[0]) } }),
    s.start ? bar('on', [s.start, s.end]) : h('i', { class: 'year', style: { left: 0, width: '100%' } }),
    bar('best', best), h('b', { style: { left: pct(ax.x(ax.now)) } }));
}

// ---------- 条件 ----------

export function mark(cond, check) {
  const first = check.facts[0];
  const title = `${cond.label}：${STATUS[check.status]}${first ? `。${first.text}` : ''}`;
  const body = check.status === 'yes' ? (cond.key === 'panda' && first && first.stars ? '★'.repeat(first.stars) : icon('check', 13))
    : { hint: '线索', none: '—', todo: '·' }[check.status];
  return h('span', { class: `mk ${check.status}`, title, 'aria-label': title }, body);
}

export function scoreBox(row) {
  return h('div', { class: `hits-n${row.score >= 5 ? ' many' : row.score >= 3 ? ' some' : ''}`, title: `8 条里满足 ${row.score} 条` },
    h('b', null, row.score), h('small', null, '/8'));
}

export function tagsOf(row) {
  const agent = row.by === 'agent';
  return [
    !row.confirmed && h('span', { class: 'tag todo', title: agent ? '这一行是 agent 查的，还没人核对' : 'agent 给这一行补了背书，还没人核对' }, agent ? 'agent 查的' : 'agent 补了背书'),
    row.notes.length > 0 && h('span', { class: 'tag todo', title: row.notes.join('\n') }, '表里有疑问'),
    row.imported && h('span', { class: 'tag' }, '进口'),
  ];
}

// ---------- 右边的详情 ----------

const link = (url, text) => h('a', { href: url, target: '_blank', rel: 'noopener noreferrer' }, text, icon('out', 11));

function fact(f) {
  const about = [f.holder, f.year && `${f.year} 年`, f.ref].filter(Boolean).join(' · ');
  return h('li', { class: f.status },
    h('b', null, f.text), about && h('span', null, about), f.note && h('small', null, f.note),
    (f.url || f.by) && h('small', null, f.url && link(f.url, host(f.url)), f.by === 'agent' && h('em', null, 'agent 查的')));
}

const TASTE = [['sugar', '糖度', ' °Bx'], ['acid', '酸度', '%'], ['ratio', '糖酸比', ''], ['aroma', '香气', ''], ['juice', '汁水', ''], ['crisp', '脆度', ''],
  ['soft', '软糯', ''], ['texture', '口感', ''], ['melt', '化渣', ''], ['flesh', '果肉', ''], ['seed', '籽', '']];

const part = (title, ...body) => h('section', { class: 'dt' }, h('h4', null, title), h('div', null, body));

export function detail(row, data, ax, { review, sure }) {
  const s = row.season;
  const t = row.taste || {};
  const todo = data.conditions.filter((c) => row.checks[c.key].status === 'todo');
  const place = `「${row.name}」（${row.origin}）`;
  const dates = [s.best_text && `最佳赏味 ${s.best_text}`, s.stored && '含冷库货', s.forced && '大棚、温室抢早'].filter(Boolean).join('；');
  return [
    h('header', { class: 'dt-head' },
      h('p', { class: 'kicker' }, `${row.category} · ${row.variety}`),
      h('button', { class: 'dt-close', type: 'button', title: '关掉（Esc）', 'aria-label': '关掉详情', onclick: () => actions.pickRow(null) }, icon('cross', 16)),
      h('h3', null, row.name), h('p', null, row.origin, row.imported && '（进口）'), scoreBox(row)),
    !row.confirmed && h('div', { class: 'dt-review' },
      h('p', null, row.by === 'agent' ? '这一行是 agent 查的，用之前请核对。' : 'agent 给这一行补了背书，用之前请核对。'),
      h('div', null,
        h('button', { type: 'button', onclick: () => review('confirm') }, icon('check', 13), '核对无误'),
        h('button', { type: 'button', class: sure ? 'danger' : '', onclick: () => review('discard') }, icon('trash', 13), sure ? '确认丢掉' : '丢掉'),
        row.trace && h('a', { href: `#${row.trace}` }, '看它怎么查的'))),
    part('上市期', h('p', { class: 'lead' }, s.text, h('span', { class: `st ${row.state.status}` }, row.state.label)),
      h('div', { class: 'dt-strip' }, strip(row, ax, data.period), h('div', { class: 'strip-axis', 'aria-hidden': 'true' }, ax.months.map((m) => h('span', null, m)))),
      dates && h('p', { class: 'muted' }, dates), row.relay && [h('p', { class: 'sub' }, '接档'), h('p', null, row.relay)]),
    part('八个条件', h('ul', { class: 'facts8' }, data.conditions.map((c) => {
      const check = row.checks[c.key];
      return h('li', { class: check.status }, h('div', { class: 'f8-head' }, mark(c, check), h('b', null, c.label), check.status === 'todo' && h('span', null, '还没查')),
        check.facts.length > 0 && h('ul', null, check.facts.map(fact)));
    })), todo.length > 0 && h('button', { class: 'ask-btn', type: 'button', onclick: () => actions.askAgent(`补查${place}的背书：${todo.map((c) => c.label).join('、')}。查到的填进选品表。`) },
      icon('search', 14), `让 agent 补查没查的 ${todo.length} 条`)),
    (t.style || t.ratio || t.texture) && part('口味', t.style && h('p', { class: 'lead' }, t.style),
      h('dl', { class: 'taste' }, TASTE.filter(([k]) => t[k]).map(([k, label, unit]) => h('div', null, h('dt', null, label), h('dd', null, `${t[k]}${unit}`))))),
    row.points && part('看点', h('p', null, row.points)),
    row.risk && part('风险', h('p', null, row.risk)),
    row.notes.length > 0 && h('div', { class: 'verify' }, part('待核对', h('ul', null, row.notes.map((n) => h('li', null, n))))),
    part('来源', h('p', null, row.source), (row.sources || []).length > 0 && h('ul', { class: 'hits' }, row.sources.map((u) => h('li', null, link(u, host(u)))))),
    h('footer', { class: 'dt-foot' },
      h('button', { class: 'ask-btn', type: 'button', onclick: () => actions.askAgent(`${row.variety.replace(/[（(].*/, '')}还有哪些产区？各自什么时候上市？把表里没有的产区填进选品表。`) }, icon('plus', 14), '找别的产区'),
      h('button', { class: 'ask-btn', type: 'button', onclick: () => actions.askAgent(`${row.name}的真实口碑怎么样？江浙沪的人爱不爱吃？`) }, icon('text', 14), '看真实口碑')),
  ];
}
