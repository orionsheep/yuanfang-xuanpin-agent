// 来源：按域名粗分成官方、媒体、社媒，对应主 agent「官方 > 媒体 > 社媒」的取信顺序。

import { urlKey } from './format.js';
import { isTool } from './store.js';

const under = (hostname, domain) => hostname === domain || hostname.endsWith(`.${domain}`);

const OFFICIAL = ['gov.cn', 'agri.cn', 'cnipa.gov.cn', 'cma.cn', 'weather.com.cn', 'nmc.cn', 'ttbz.org.cn',
  'cnfin.com', 'news.cn', 'xinhuanet.com', 'people.com.cn', 'cctv.com', 'cctv.cn', 'cnr.cn', 'edu.cn', 'ac.cn', 'ntv.cn'];
const SOCIAL = ['xiaohongshu.com', 'xhslink.com', 'rednote.com', 'douyin.com', 'iesdouyin.com', 'weibo.com', 'weibo.cn', 'zhihu.com', 'bilibili.com',
  'kuaishou.com', 'smzdm.com', 'douban.com', 'tieba.baidu.com', 'zhidao.baidu.com', 'mp.weixin.qq.com', 'toutiao.com',
  'baijiahao.baidu.com', 'mbd.baidu.com', 'k.sina.cn', 'post.m.smzdm.com', 'dongchedi.com'];
const SHOP = ['taobao.com', 'tmall.com', 'jd.com', 'pinduoduo.com', 'yangkeduo.com', '1688.com', 'cnhnb.com', 'ymt.com', 'freshhema.com', 'samsclub.cn'];
const REFERENCE = ['baike.baidu.com', 'wapbaike.baidu.com', 'wikipedia.org', 'baike.sogou.com'];
const MEDIA = ['sina.com.cn', 'sina.cn', 'sohu.com', 'qq.com', '163.com', 'ifeng.com', 'thepaper.cn', 'yicai.com', 'caixin.com',
  'stcn.com', 'jiemian.com', 'guancha.cn', 'chinanews.com.cn', 'chinanews.com', 'ce.cn', 'gmw.cn', 'youth.cn', 'huanqiu.com',
  'eastmoney.com', '36kr.com', 'freshplaza.cn', 'guojiguoshu.com', 'shobserver.com', 'jfdaily.com', 'bjnews.com.cn',
  '21jingji.com', 'nbd.com.cn', 'cls.cn', 'guandian.cn', 'dzwww.com', 'hangzhou.com.cn', 'zjol.com.cn', 'lnd.com.cn', '51ldb.com',
  'nen.com.cn', 'ourjiangsu.com', 'jstv.com', 'iqilu.com', 'cztv.com', 'cztv.tv', 'shaoxing.com.cn', 'stockstar.com', 'dahecube.com'];

export const KINDS = [
  { id: 'official', label: '官方与央媒' },
  { id: 'media', label: '媒体' },
  { id: 'social', label: '社媒' },
  { id: 'other', label: '其他' },
];

export function sourceKind(url) {
  let hostname;
  try { hostname = new URL(url).hostname.toLowerCase(); } catch { return 'other'; }
  if (SOCIAL.some((d) => under(hostname, d))) return 'social';
  if (REFERENCE.some((d) => under(hostname, d)) || SHOP.some((d) => under(hostname, d))) return 'other';
  if (OFFICIAL.some((d) => under(hostname, d))) return 'official';
  if (MEDIA.some((d) => under(hostname, d)) || /news|daily|epaper|wbw?\.cn$|ribao|wanbao/.test(hostname)) return 'media';
  return 'other';
}

/** 品类卡引用的来源 + 研究员读过的网页，按网址合并。 */
export function collectSources(state) {
  const all = new Map();
  for (const { card } of state.cards) {
    for (const src of card.sources || []) {
      if (!src.url) continue;
      const key = urlKey(src.url);
      if (!all.has(key)) all.set(key, { url: src.url, title: src.title || '', kind: sourceKind(src.url), cited: true, agents: new Set(), ok: null });
    }
  }
  for (const agent of state.agents.values()) {
    for (const step of agent.steps) {
      if (!isTool(step) || step.kind !== 'fetch' || !step.label) continue;
      const key = urlKey(step.label);
      const row = all.get(key) || { url: step.label, title: '', kind: sourceKind(step.label), cited: false, agents: new Set(), ok: null };
      row.agents.add(agent.short);
      if (step.ok !== null) row.ok = row.ok || step.ok;
      all.set(key, row);
    }
  }
  for (const [key, row] of all) if (!row.title) row.title = state.titles.get(key) || '';
  return [...all.values()];
}
