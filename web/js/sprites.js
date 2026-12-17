// 像素图标：12×12 的字符画转成 SVG 色块。研究员头像、剧本图标都从这里取，同一个角色在哪里都长一样。

import { h, svg } from './dom.js';
import { agentAvatar } from './avatar.js';

const PAL = { K: '#14171A', W: '#FFFFFF', R: '#D2351B', T: '#0F6F68', Y: '#E9B949', y: '#B8872B' };

const ART = {
  // 草莓：主研究员
  berry: ['....TTTT....', '.TTTTTTTTTT.', '...TTRRTT...', '..RRRRRRRR..', '.RRYRRRRYRR.', '.RRRRYRRRRR.',
    '.RRRRRRRYRR.', '..RYRRRRRR..', '..RRRRYRRR..', '...RRRRRR...', '....RRRR....', '.....RR.....'],
  // 地图标记：核心产区
  pin: ['....RRRR....', '...RRRRRR...', '..RRRWWRRR..', '..RRWWWWRR..', '..RRWWWWRR..', '..RRRWWRRR..',
    '...RRRRRR...', '....RRRR....', '.KK..RR..KK.', 'K....RR....K', 'K..........K', '.KKKKKKKKKK.'],
  // 带心的气泡：口碑口味
  bubble: ['.KKKKKKKKKK.', 'KWWWWWWWWWWK', 'KWWRRWWRRWWK', 'KWRRRRRRRRWK', 'KWRRRRRRRRWK', 'KWWRRRRRRWWK',
    'KWWWRRRRWWWK', 'KWWWWRRWWWWK', 'KWWWWWWWWWWK', '.KKKWKKKKKK.', '...KWK......', '...KK.......'],
  // 柱状图：批发行情（旧）
  chart: ['K...........', 'K........RR.', 'K........RR.', 'K........RR.', 'K.....YY.RR.', 'K.....YY.RR.',
    'K.....YY.RR.', 'K..TT.YY.RR.', 'K..TT.YY.RR.', 'K..TT.YY.RR.', 'K..TT.YY.RR.', 'KKKKKKKKKKKK'],
  // 日历：上市窗口
  calendar: ['..K......K..', '.KKKKKKKKKK.', 'KRRRRRRRRRRK', 'KRRRRRRRRRRK', 'KKKKKKKKKKKK', 'KWWWWWWWWWWK',
    'KWKKWKKWKKWK', 'KWWWWWWWWWWK', 'KWKKWRRWKKWK', 'KWWWWRRWWWWK', 'KWWWWWWWWWWK', '.KKKKKKKKKK.'],
  // 放大镜：新品调研（旧）
  lens: ['..YYYYY.....', '.YWWWWWY....', 'YWWWWWWWY...', 'YWWWWWWWY...', 'YWWWWWWWY...', 'YWWWWWWWY...',
    '.YWWWWWY....', '..YYYYYYy...', '.......yyy..', '........yyy.', '.........yyy', '..........yy'],
  // 奖牌：背书和供应商
  medal: ['.RR......RR.', '.RRR....RRR.', '..RRR..RRR..', '...RRRRRR...', '....YYYY....', '..YYYYYYYY..',
    '..YYyyyyYY..', '.YYyyYYyyYY.', '.YYyyYYyyYY.', '..YYyyyyYY..', '..YYYYYYYY..', '....YYYY....'],
  // 表格：按单品出表
  grid: ['KKKKKKKKKKKK', 'KTTTTTTTTTTK', 'KTTTTTTTTTTK', 'KKKKKKKKKKKK', 'KRRWKWWWWWWK', 'KRRWKWWWWWWK',
    'KKKKKKKKKKKK', 'KYYWKWWWWWWK', 'KYYWKWWWWWWK', 'KKKKKKKKKKKK', 'KWWWKWWWWWWK', 'KKKKKKKKKKKK'],
  star: ['.....YY.....', '.....YY.....', '....YYYY....', 'YYYYYYYYYYYY', '.YYYYYYYYYY.', '..YYYYYYYY..',
    '...YYYYYY...', '...YYYYYY...', '..YYYYYYYY..', '..YYYyyYYY..', '.YYy....yYY.', '.y........y.'],
};

const ROLE_ART = { main: 'berry', 'origin-researcher': 'pin', 'credential-researcher': 'medal', 'sentiment-analyst': 'bubble', 'window-scout': 'calendar', 'fact-checker': 'lens', 'market-watcher': 'chart' };
const SKILL_ART = { 'product-table': 'grid', 'season-picks': 'calendar', 'credential-check': 'medal', 'sentiment-analysis': 'bubble',
  'new-product-research': 'lens', 'season-window-patrol': 'calendar', 'market-watch': 'chart' };

/** 每种颜色合成一条 path，一行里相邻的同色格子并成一段。size 最好是 12 或 6 的倍数，格子才不会发虚。 */
function sprite(name, size) {
  const paths = {};
  ART[name].forEach((row, y) => {
    for (const run of row.matchAll(/([A-Za-z])\1*/g)) {
      paths[run[1]] = `${paths[run[1]] || ''}M${run.index} ${y}h${run[0].length}v1H${run.index}z`;
    }
  });
  const el = svg('svg', { viewBox: '0 0 12 12', width: size, height: size, 'shape-rendering': 'crispEdges', 'aria-hidden': 'true' });
  for (const [c, d] of Object.entries(paths)) el.append(svg('path', { d, fill: PAL[c] }));
  return el;
}

const tile = (art, size, cls) => h('i', { class: `sprite ${cls}`, 'aria-hidden': 'true' }, sprite(art, size));

/** 研究员头像。role 是 agent 的角色名，主研究员传 'main'。 */
export const avatar = (role, size = 24) => (role === 'main' ? agentAvatar(size, 'idle', '时令选品 Agent') : tile(ROLE_ART[role] || 'star', size, ''));

/** 剧本图标。 */
export const skillArt = (name, size = 36) => tile(SKILL_ART[name] || 'star', size, `skill-${SKILL_ART[name] || 'star'}`);
