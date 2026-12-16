// 界面状态（选中了谁、开着哪个标签）和重画调度。视图只读 ui、只调 actions，互相不依赖。
// 值为 null 的选择项表示「自动」：跟着调研进展走，用户点过之后才固定下来。

export const ui = {
  meta: null,             // /api/meta
  sessions: [],           // 会话列表
  turn: null,             // 时间轴上看第几轮
  tab: null,              // 右栏：card / agent / sources
  agent: null,            // 选中的子 agent
  agentTab: null,         // steps / report / brief
  step: null,             // 点中的那一步
  card: null,             // 多张品类卡时选中的序号
  open: new Set(),        // 展开的思考、步骤
  pane: 'stage',          // 窄屏只显示一栏：stage / inspector
  rail: false,            // 窄屏时会话列表抽屉是否打开
  error: '',              // 顶部的错误条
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
