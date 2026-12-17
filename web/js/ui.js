// 界面状态（选中了谁、开着哪个标签）和重画调度。视图只读 ui、只调 actions，互相不依赖。
// 值为 null 的选择项表示「自动」：跟着调研进展走，用户点过之后才固定下来。

/** 记在浏览器里的偏好。隐私模式下读写会报错，当作没记过。 */
export const prefs = {
  get(key) { try { return localStorage.getItem(`xuanpin-${key}`); } catch { return null; } },
  set(key, value) { try { localStorage.setItem(`xuanpin-${key}`, value); } catch { /* 不记 */ } },
};

export const ui = {
  view: 'table',          // table 选品表 / talk 调研
  meta: null,             // /api/meta
  sessions: [],           // 会话列表
  limits: null,           // 今天开始了几轮、每天上限
  turn: null,             // 时间轴上看第几轮
  tab: null,              // 右栏：result / agent / sources
  agent: null,            // 选中的子 agent
  agentTab: null,         // steps / report / brief
  step: null,             // 点中的那一步
  card: null,             // 旧会话里有多张品类卡时选中的序号
  open: new Set(),        // 展开的思考、步骤
  pane: 'stage',          // 窄屏只显示一栏：stage / inspector
  rail: false,            // 窄屏时会话列表抽屉是否打开
  railHidden: (() => { try { return localStorage.getItem('xuanpin-rail') === 'hidden'; } catch { return false; } })(),   // 宽屏时把左边列表收起来，记在这台电脑上
  squadFolded: prefs.get('squad') === 'folded',   // 研究小队收起来了，只留一行标题
  error: '',              // 顶部的错误条
  gate: false,            // 设了访问口令、还没输：整页只显示口令框
  renaming: false,        // 顶栏的会话名正在编辑
  confirmDelete: false,   // 点了一下删除，等第二下确认
  files: [],              // 输入框里选好、还没发出去的附件（File 对象）
  rules: [],              // 选品规矩
  patrol: null,           // 最新一份时令巡检（/api/patrol）
  patrolInfo: null,       // 定时设置：{at, running, error}
  patrolBusy: false,
  patrolAll: false,       // 提醒全部展开
  rulesOpen: prefs.get('rules') === 'open',
  settingsOpen: false,    // 左下角「设置」展开了
  keys: null,             // 第三方密钥填没填：{tikhub: {set, tail, source}}，不含原文
  keyMsg: null,           // 设置里最近一次操作的结果：{ok, text}
  keyBusy: false,
};

export function resetSelection() {
  Object.assign(ui, { turn: null, tab: null, agent: null, agentTab: null, step: null, card: null });
}

/** 由 app.js 填充。 */
export const actions = {};

/** 下一帧执行。页面在后台时 requestAnimationFrame 不触发，用定时器兜底。 */
export function nextFrame(fn) {
  let done = false;
  const run = () => {
    if (done) return;
    done = true;
    fn();
  };
  requestAnimationFrame(run);
  setTimeout(run, 120);
}

let draw = () => {};
let pending = false;

export const onDraw = (fn) => { draw = fn; };

/** 请求重画，同一帧里的多次请求合并成一次。 */
export function invalidate() {
  if (pending) return;
  pending = true;
  nextFrame(() => {
    pending = false;
    draw();
  });
}

export function toggleOpen(id) {
  if (ui.open.has(id)) ui.open.delete(id);
  else ui.open.add(id);
  invalidate();
}
