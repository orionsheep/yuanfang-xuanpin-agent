// 选品表页：先按时令或按单品缩小范围，再看背书。每个条件满不满足由服务端判断，筛选和计数在浏览器里做。
// 不满足的行不藏起来，排在后面：没查到不代表东西不好。

import { h, icon, reconcile, setText } from './dom.js';
import { patrolLine, patrolVersion } from './patrol.js';
import { axisOf, detail, mark, scoreBox, strip, tagsOf } from './row.js';
import { api } from './session.js';
import { actions, invalidate, ui } from './ui.js';

export const sheet = {
  data: null,             // /api/products
  stamp: 0,               // 第几份数据，变了就重画
  mode: 'season',         // season 按时令找 / item 按单品找
  month: null, term: null,   // 都不选就是本月
  category: '水果', query: '', group: null, variety: null,
  need: new Set(['season']),   // 必须满足的条件
  row: null,              // 点开的那一行
  wide: false,            // 显示原表的全部列
  zoom: false,            // 放大看表：字大一号，上面的筛选收成一行，表占满
  rest: new Set(),        // 展开了的后排分组
  sure: false,            // 「丢掉」点了一下，等第二下
};

let ticket = 0;

export async function loadTable() {
  const mine = ++ticket;
  const query = sheet.term ? `?term=${encodeURIComponent(sheet.term)}` : sheet.month ? `?month=${sheet.month}` : '';
  try {
    const data = await api(`/api/products${query}`);
    if (mine !== ticket) return;      // 等的时候又换了月份
    Object.assign(sheet, { data, stamp: mine });
  } catch (err) {
    if (!err.quiet) ui.error = err.message;
  }
  invalidate();
}

// ---------- 筛选 ----------

const list = (text) => text.trim().split(/[\s,，、]+/).filter(Boolean);
const hit = (r, words) => words.every((w) => `${r.name} ${r.variety} ${r.group} ${r.origin}`.includes(w));
const meets = (r, keys) => keys.every((k) => r.checks[k].status === 'yes');
const count = (rows, key) => rows.reduce((m, r) => m.set(r[key], (m.get(r[key]) || 0) + 1), new Map());

function scope() {
  const words = list(sheet.query);
  const item = sheet.mode === 'item';
  return sheet.data.rows.filter((r) => r.category === sheet.category && hit(r, words)
    && (!item || ((!sheet.group || r.group === sheet.group) && (!sheet.variety || r.variety === sheet.variety))));
}

/** 上市的先后：从本月排起，正在季的最前，全年的最后。 */
function startOrder(r, ax) {
  if (!r.season.start) return 99;
  if (!['off', 'coming'].includes(r.state.status)) return -1;
  const [m, d] = r.season.start.split('-').map(Number);
  return ax.months.indexOf(m) + d / 31;
}

/** 分组：[{id, title, rows, back 默认收起}] */
function groupsOf(rows, ax) {
  const need = [...sheet.need];
  const score = (a, b) => b.score - a.score || (b.checks.panda.facts[0]?.stars || 0) - (a.checks.panda.facts[0]?.stars || 0);
  if (!need.length && sheet.mode === 'item') {
    const sorted = [...rows].sort((a, b) => startOrder(a, ax) - startOrder(b, ax));
    return [...count(rows, 'variety')].sort((a, b) => b[1] - a[1])
      .map(([v, n]) => ({ id: `v-${v}`, title: v, note: `${n} 个产区`, rows: sorted.filter((r) => r.variety === v) }));
  }
  const sorted = [...rows].sort(score);
  if (!need.length) {
    return [
      { id: 'top', title: '满足 5 条以上', note: '先看这些', rows: sorted.filter((r) => r.score >= 5) },
      { id: 'mid', title: '满足 3～4 条', rows: sorted.filter((r) => r.score >= 3 && r.score < 5) },
      { id: 'low', title: '满足 2 条以下', note: '多半是还没查到，不代表不好', rows: sorted.filter((r) => r.score < 3) },
    ];
  }
  const miss = (r) => need.filter((k) => r.checks[k].status !== 'yes').length;
  const season = need.length === 1 && need[0] === 'season';
  return [
    { id: 'hit', title: season ? `${sheet.data.period.label}产地应季` : need.length > 1 ? `${need.length} 条都满足` : '满足的', note: '按满足几条排', rows: sorted.filter((r) => !miss(r)) },
    { id: 'near', title: '只差 1 条', note: '红框是差的那条', rows: need.length > 1 ? sorted.filter((r) => miss(r) === 1) : [] },
    { id: 'far', title: season ? '现在不当季' : need.length > 1 ? '差 2 条以上' : '没满足的', note: '没查到不代表不好', back: true, rows: sorted.filter((r) => miss(r) > (need.length > 1 ? 1 : 0)) },
  ];
}

// ---------- 动作 ----------

function set(patch, reload = false) {
  Object.assign(sheet, patch);
  if (reload) loadTable();
  invalidate();
}

function setMode(mode) {
  if (mode === 'item') sheet.need.delete('season'); else sheet.need.add('season');
  set({ mode, group: null, variety: null });
}

function toggleNeed(key) {
  if (sheet.need.has(key)) sheet.need.delete(key); else sheet.need.add(key);
  invalidate();
}

/** 搜的东西不在当前品类、在别的品类里时，跟过去。 */
function search(query) {
  set({ query, group: null, variety: null });
  if (!sheet.data || !query.trim()) return;
  const found = count(sheet.data.rows.filter((r) => hit(r, list(query))), 'category');
  if (found.size && !found.has(sheet.category)) sheet.category = [...found].sort((a, b) => b[1] - a[1])[0][0];
}

Object.assign(actions, {
  /** 调研填了新的行：表已经打开过就重取，正看着表的人马上能看到。 */
  rowsSaved() { if (sheet.data) loadTable(); },
  pickRow(id) { set({ row: sheet.row === id ? null : id, sure: false }); },
  /** 从调研结果跳过来：直接打开那一行。 */
  async showRow(id) {
    actions.go('table');
    await loadTable();
    const row = sheet.data && sheet.data.rows.find((r) => r.id === id);
    if (!row) return;
    sheet.need.clear();
    set({ mode: 'item', category: row.category, query: '', group: row.group, variety: row.variety, row: id, sure: false });
  },
});

let sureTimer = 0;
export async function review(act) {
  const id = sheet.row;
  if (act === 'discard' && !sheet.sure) {      // 第一下只变成「确认丢掉」
    set({ sure: true });
    clearTimeout(sureTimer);
    sureTimer = setTimeout(() => set({ sure: false }), 4000);
    return;
  }
  sheet.sure = false;
  try {
    await api(`/api/products/${encodeURIComponent(id)}/${act}`, {});
    ui.error = '';
  } catch (err) {
    ui.error = err.message;
  }
  await loadTable();
}

// ---------- 画 ----------

/** 内容变了才重画。 */
function mount(el, key, render) {
  if (el._key === key) return;
  el._key = key;
  el.replaceChildren(...[render()].flat(Infinity).filter(Boolean));
}

/** 月份一行：1～12 月按顺序排，本月带个点；节气放进下拉框，不再和月份挤在一起。 */
function monthRow(data, ax) {
  const rows = data.rows.filter((r) => r.category === sheet.category);
  const per = (m) => rows.filter((r) => r.months.includes(m)).length;
  const now = ax.months[0];
  const active = sheet.term ? null : sheet.month || now;
  const months = h('div', { class: 'months' }, Array.from({ length: 12 }, (_, k) => k + 1).map((m) => h('button', {
    type: 'button', class: m === now ? 'now' : '', 'aria-pressed': String(m === active),
    title: `${m} 月产地应季的${sheet.category}有 ${per(m)} 个${m === now ? '（本月）' : ''}`, onclick: () => set({ month: m, term: null }, true),
  }, h('b', null, `${m}月`), h('small', null, per(m)))));
  const seen = new Set();
  const terms = data.terms.filter((t) => !seen.has(t.name) && seen.add(t.name));
  const pick = h('select', { class: 'term-pick', 'aria-label': '按节气看', title: '按节气看：那个节气前后产地应季的',
    onchange: (e) => set({ term: e.target.value || null, month: null }, true) },
  h('option', { value: '' }, '按节气…'),
  terms.map((t) => h('option', { value: t.name, selected: sheet.term === t.name }, `${t.name} · ${t.label}${t.now ? '（现在）' : ''}`)));
  return [h('span', { class: 'row-label' }, '月份'), months, pick];
}

function itemPicker(data) {
  const rows = data.rows.filter((r) => r.category === sheet.category && hit(r, list(sheet.query)));
  const kinds = [...count(rows, 'group')].sort((a, b) => b[1] - a[1]);
  const inKind = rows.filter((r) => !sheet.group || r.group === sheet.group);
  const pick = (text, n, on, onclick) => h('button', { type: 'button', 'aria-pressed': String(on), onclick }, text, h('small', null, n));
  return [
    h('div', { class: 'ip' }, h('span', null, '大类'), h('div', null, pick('全部', rows.length, !sheet.group, () => set({ group: null, variety: null })),
      kinds.map(([g, n]) => pick(g, n, sheet.group === g, () => set({ group: sheet.group === g ? null : g, variety: null }))))),
    h('div', { class: 'ip' }, h('span', null, '单品'), h('div', null,
      [...count(inKind, 'variety')].sort((a, b) => b[1] - a[1]).map(([v, n]) => pick(v, n, sheet.variety === v, () => set({ variety: sheet.variety === v ? null : v }))))),
  ];
}

function chips(data, rows) {
  const need = [...sheet.need];
  const all = rows.filter((r) => meets(r, need)).length;
  return data.conditions.map((c) => {
    const on = sheet.need.has(c.key);
    const n = on ? rows.filter((r) => meets(r, need.filter((k) => k !== c.key))).length - all : rows.filter((r) => meets(r, [...need, c.key])).length;
    const label = c.key === 'season' ? `${data.period.label}${c.label}` : c.label;
    return h('button', { class: 'cond', type: 'button', 'aria-pressed': String(on), title: `${c.hint}\n${on ? `去掉这条能多看到 ${n} 个` : `加上这条剩 ${n} 个`}`, onclick: () => toggleNeed(c.key) },
      on && icon('check', 12), label, !on && h('small', null, n));
  });
}

const MORE = [['sugar', '糖度 °Bx'], ['acid', '酸度 %'], ['ratio', '糖酸比'], ['aroma', '香气'], ['juice', '汁水'], ['crisp', '脆度'], ['soft', '软糯'], ['melt', '化渣'], ['flesh', '果肉'], ['seed', '籽']];

function columns(data, ax) {
  const { wide } = sheet;
  const fruit = sheet.category === '水果';
  const taste = (r) => r.taste || {};
  const flavor = (r) => [taste(r).style, taste(r).texture].filter(Boolean).join('；');
  return [
    { cls: 'c-score', head: '满足', cell: scoreBox },
    { cls: 'c-name', head: wide ? '单品' : '单品和核心产区', cell: (r) => [h('button', { class: 'row-open', type: 'button', 'aria-expanded': String(sheet.row === r.id) }, r.name),
      h('small', null, wide ? r.variety : `${r.variety} · ${r.origin}`), h('div', { class: 'tagline' }, tagsOf(r))] },
    wide && { cls: 'c-origin', head: '核心产区', cell: (r) => r.origin },
    { cls: 'c-season', head: h('span', { class: 'strip-axis' }, ax.months.map((m) => h('span', null, m))), title: '上市期，从本月起往后 12 个月；深色是最佳赏味或盛产期，红线是今天',
      cell: (r) => [strip(r, ax, data.period), h('p', null, h('span', { class: `st ${r.state.status}` }, r.state.label), r.season.text)] },
    ...data.conditions.map((c) => ({ cls: 'c-cond', head: c.short, title: `${c.label}：${c.hint}`,
      cell: (r) => [mark(c, r.checks[c.key])], miss: (r) => sheet.need.has(c.key) && r.checks[c.key].status !== 'yes' })),
    ...(wide ? [
      { cls: 'c-text', head: '风味', cell: (r) => flavor(r) },
      ...(fruit ? MORE.map(([k, head]) => ({ cls: 'c-more', head, cell: (r) => taste(r)[k] || '' })) : []),
      ...[['points', '看点'], ['risk', '风险'], ['relay', '接档']].map(([k, head]) => ({ cls: 'c-text', head, cell: (r) => r[k] })),
    ] : sheet.zoom ? [{ cls: 'c-text', head: '风味和看点', cell: (r) => [
      flavor(r) && h('p', null, flavor(r), taste(r).ratio && `，糖酸比 ${taste(r).ratio}`), h('small', { class: 'two', title: r.points }, r.points)] }] : []),
  ].filter(Boolean);
}

function emptyNote(data) {
  const word = sheet.query.trim();
  const any = data.rows.some((r) => r.category === sheet.category);
  const ask = (what) => h('button', { class: 'ask-btn', type: 'button', onclick: () => actions.askAgent(`${what}有哪些核心产区？各自什么时候上市、有什么背书？填进选品表。`) }, icon('search', 14), `让 agent 去查${what}`);
  if (word) return h('div', { class: 'sheet-empty' }, h('strong', null, `表里还没有「${word}」`), h('p', null, '让 agent 把它的每个产区都查一遍：什么时候上市、有没有地标和奖项、谁在供，查完直接填进这张表。'), ask(word));
  if (any) return h('div', { class: 'sheet-empty' }, h('strong', null, '这里没有对得上的'), h('p', null, '去掉一两个条件，或者换个月份再看。'));
  const eg = { 蔬菜: ['菜心', '荠菜'], 肉: ['土鸡', '黑猪肉'], 海鲜: ['大黄鱼', '大闸蟹'], 粮油: ['醋', '大米'] }[sheet.category] || ['草莓'];
  return h('div', { class: 'sheet-empty' }, h('strong', null, `${sheet.category}还没有内容`), h('p', null, '选品部的底表目前只有水果。其他品类说一个单品，agent 把它的产区一个个查出来填进表里。'), eg.map(ask));
}

/** 单品名去掉括号里的别名：「红美人（爱媛28）」→「红美人」。 */
const bare = (name) => name.replace(/[（(].*/, '');

function moreNote(variety, n) {
  return h('div', { class: 'sheet-more' }, h('span', null, `表里有 ${bare(variety)} 的 ${n} 个产区。`),
    h('button', { class: 'ask-btn', type: 'button', onclick: () => actions.askAgent(`${bare(variety)}还有哪些产区？各自什么时候上市、有什么背书？把表里没有的填进选品表。`) }, icon('search', 14), '让 agent 找别的产区'));
}

export function createTable(root, side) {
  const modes = h('div', { class: 'seg', role: 'tablist', 'aria-label': '从哪里找起' }, [['season', '按时令找'], ['item', '按单品找']].map(([id, text]) => h('button', {
    type: 'button', role: 'tab', dataset: { mode: id }, onclick: () => setMode(id) }, text)));
  const kinds = h('div', { class: 'kinds', role: 'tablist', 'aria-label': '品类' });
  const filters = h('p', { class: 'filters' });       // 放大时，上面的筛选收成这一行
  const field = h('input', { type: 'search', placeholder: '搜单品或产区，比如 红美人、菜心', 'aria-label': '搜单品或产区', oninput: () => search(field.value) });
  const picker = h('div', { class: 'picker-box' });
  const conds = h('div', { class: 'conds', role: 'group', 'aria-label': '必须满足的条件' });
  const sum = h('p', { class: 'sum', role: 'status' });
  const tools = h('div', { class: 'sheet-tools' });
  const head = h('thead');
  const body = h('tbody');
  const table = h('table', null, head, body);
  const note = h('div');
  const scroller = h('div', { class: 'sheet-scroll', tabindex: '0' }, table, note);
  const key = h('p', { class: 'sheet-key' }, h('span', { class: 'mk yes' }, icon('check', 13)), '满足', h('span', { class: 'mk hint' }, '线索'), '有线索，不算数',
    h('span', { class: 'mk none' }, '—'), '查过，没有', h('span', { class: 'mk todo' }, '·'), '还没查');
  const nudge = h('div');
  root.append(h('div', { class: 'sheet-top' }, nudge,
    h('div', { class: 'sheet-bar' }, h('span', { class: 'row-label' }, '品类'), kinds, h('label', { class: 'find' }, icon('search', 15), field)),
    h('div', { class: 'sheet-bar' }, h('span', { class: 'row-label' }, '找法'), modes),
    picker, conds, filters, h('div', { class: 'sheet-sum' }, sum, tools)),
    h('div', { class: 'sheet-box' }, scroller, key));
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && sheet.zoom && root.offsetParent) set({ zoom: false }); });

  function drawRows(data, ax, rows) {
    const cols = columns(data, ax);
    mount(head, `${sheet.stamp}|${sheet.wide}|${sheet.zoom}|${sheet.category}`, () => h('tr', null, cols.map((c) => h('th', { class: c.cls, scope: 'col', title: c.title }, c.head))));
    const items = [];
    for (const g of groupsOf(rows, ax)) {
      if (!g.rows.length) continue;
      const shut = g.back && !sheet.rest.has(g.id);
      items.push({ group: g, shut });
      if (!shut) items.push(...g.rows.map((row) => ({ row })));
    }
    const need = [...sheet.need].join();
    reconcile(body, items, {
      key: (it) => (it.group ? `g-${it.group.id}` : it.row.id),
      version: (it) => (it.group ? `${it.group.title}|${it.group.rows.length}|${it.shut}|${cols.length}` : `${sheet.stamp}|${sheet.row === it.row.id}|${sheet.wide}|${sheet.zoom}|${need}`),
      render: (it) => {
        if (it.group) {
          const { id, title, note: say, rows: inside, back } = it.group;
          return h('tr', { class: 'g' }, h('td', { colspan: cols.length }, h('div', null, h('b', null, title), h('span', null, `${inside.length} 个`), say && h('small', null, say),
            back && h('button', { type: 'button', 'aria-expanded': String(!it.shut), onclick: () => { if (it.shut) sheet.rest.add(id); else sheet.rest.delete(id); invalidate(); } }, it.shut ? '展开看' : '收起'))));
        }
        return h('tr', { class: sheet.row === it.row.id ? 'picked' : '', onclick: () => actions.pickRow(it.row.id) },
          cols.map((c) => h('td', { class: `${c.cls}${c.miss && c.miss(it.row) ? ' miss' : ''}` }, c.cell(it.row))));
      },
    });
    return items;
  }

  return () => {
    const { data } = sheet;
    for (const b of modes.children) b.setAttribute('aria-selected', String(b.dataset.mode === sheet.mode));
    if (field.value !== sheet.query) field.value = sheet.query;
    mount(nudge, patrolVersion(), patrolLine);
    if (!data) { setText(sum, '正在取选品表…'); return; }
    const ax = axisOf(data.today);
    const found = count(data.rows.filter((r) => hit(r, list(sheet.query))), 'category');
    mount(kinds, `${sheet.stamp}|${sheet.category}|${sheet.query}`, () => data.categories.map((c) => h('button', { type: 'button', role: 'tab', 'aria-selected': String(c === sheet.category),
      onclick: () => set({ category: c, group: null, variety: null, row: null }) }, c, h('small', null, found.get(c) || 0))));
    picker.className = `picker-box ${sheet.mode}`;
    mount(picker, [sheet.mode, sheet.stamp, sheet.category, sheet.month, sheet.term, sheet.group, sheet.variety, sheet.mode === 'item' && sheet.query].join('|'),
      () => (sheet.mode === 'season' ? monthRow(data, ax) : itemPicker(data)));
    root.classList.toggle('zoom', sheet.zoom);
    const rows = scope();
    const need = [...sheet.need];
    const ids = (need.length ? rows.filter((r) => meets(r, need)) : rows).map((r) => r.id);
    const filter = [sheet.stamp, sheet.category, sheet.query, sheet.group, sheet.variety, sheet.mode, need.join()].join('|');
    mount(conds, filter, () => [h('span', { class: 'row-label' }, '必须满足'), chips(data, rows)]);
    const picked = data.conditions.filter((c) => sheet.need.has(c.key)).map((c) => c.label);
    const scopeText = [sheet.category, sheet.mode === 'season' ? data.period.label : [sheet.group, sheet.variety].filter(Boolean).join(' · ') || '全部单品',
      sheet.query.trim() && `搜「${sheet.query.trim()}」`, picked.length && `必须满足：${picked.join('、')}`].filter(Boolean).join(' · ');
    mount(filters, `${filter}|${data.period.label}`, () => [h('b', null, '当前筛选'), scopeText]);
    const exportNote = [sheet.mode === 'item' && [sheet.group, sheet.variety].filter(Boolean).join(' · '), sheet.query.trim() && `搜「${sheet.query.trim()}」`,
      picked.length && `必须满足：${picked.join('、')}`].filter(Boolean).join(' · ');
    const near = need.length > 1 ? rows.filter((r) => need.filter((k) => r.checks[k].status !== 'yes').length === 1).length : 0;
    mount(sum, filter, () => (need.length ? [`${rows.length} 个里，`, h('b', null, `${ids.length} 个`), need.length > 1 ? `满足这 ${need.length} 条` : '满足', near > 0 && `，${near} 个只差 1 条`]
      : [h('b', null, `${rows.length} 个`), '单品产区，', sheet.mode === 'item' ? '按上市先后排' : '按满足几条排']));
    const when = sheet.term ? `term=${encodeURIComponent(sheet.term)}` : `month=${sheet.month || ax.months[0]}`;
    mount(tools, `${filter}|${sheet.wide}|${sheet.zoom}|${when}`, () => [
      need.length > 0 && ids.length > 3 && h('button', { class: 'text-btn', type: 'button', onclick: () => actions.askAgent(
        `从选品表里满足「${data.conditions.filter((c) => sheet.need.has(c.key)).map((c) => c.label).join('、')}」的${sheet.category}里，给${data.period.label}搭一组 4～6 个的组合，说说每个为什么选、后面谁来接档。`) }, '让 agent 搭一组'),
      h('button', { class: 'text-btn', type: 'button', 'aria-pressed': String(sheet.wide), onclick: () => set({ wide: !sheet.wide }) }, sheet.wide ? '只看主要列' : '看全部列'),
      h('button', { class: 'zoom-btn', type: 'button', 'aria-pressed': String(sheet.zoom), title: sheet.zoom ? '回到小字，筛选条件展开（Esc）' : '字放大，表占满页面',
        onclick: () => set({ zoom: !sheet.zoom }) }, icon(sheet.zoom ? 'shrink' : 'expand', 14), sheet.zoom ? '缩小' : '放大看表'),
      ids.length > 0 && h('a', { class: 'export', href: `/api/products/export?${when}&ids=${ids.join(',')}&note=${encodeURIComponent(exportNote)}`, download: '' }, icon('down', 14), `导出 Excel（${ids.length} 行）`),
    ]);
    const items = drawRows(data, ax, rows);
    table.hidden = !items.length;
    const only = new Set(rows.map((r) => r.variety));      // 只看一个单品时，顺手问一句还有没有别的产区
    mount(note, `${filter}|${items.length > 0}`, () => (!items.length ? emptyNote(data) : only.size === 1 ? moreNote([...only][0], rows.length) : []));

    const row = sheet.row && data.rows.find((r) => r.id === sheet.row);
    side.hidden = !row;
    if (row) {
      const changed = side._row !== row.id;
      side._row = row.id;
      mount(side, `${sheet.stamp}|${row.id}|${sheet.sure}`, () => detail(row, data, ax, { review, sure: sheet.sure }));
      if (changed) side.scrollTop = 0;
    }
  };
}
