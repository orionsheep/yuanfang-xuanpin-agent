// 数字、时间、网址的显示格式。

export const mmss = (ms) => {
  const sec = Math.max(0, Math.floor(ms / 1000));
  return `${Math.floor(sec / 60)}:${String(sec % 60).padStart(2, '0')}`;
};

export const duration = (ms) => {
  const sec = Math.max(0, Math.round(ms / 1000));
  if (sec < 60) return `${sec} 秒`;
  const rest = sec % 60;
  return `${Math.floor(sec / 60)} 分${rest ? ` ${rest} 秒` : ''}`;
};

export const sizeLabel = (bytes) => (bytes >= 1e6 ? `${(bytes / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1e3))} KB`);

export const compact = (n) => {
  if (!n) return '0';
  if (n < 10000) return n.toLocaleString('zh-CN');
  const wan = n / 10000;
  return `${wan >= 100 ? Math.round(wan) : wan.toFixed(1).replace(/\.0$/, '')} 万`;
};

export const host = (url) => {
  try { return new URL(url).hostname.replace(/^(www|m|wap)\./, ''); } catch { return url; }
};

/** 同一个网页的不同写法（http/https、www、锚点、末尾斜杠）归到一个键。 */
export const urlKey = (url) => url.replace(/#.*$/, '').replace(/\/$/, '').replace(/^https?:\/\/(www\.)?/, '');

const pad = (n) => String(n).padStart(2, '0');

export const clockTime = (ts) => {
  const d = new Date(ts);
  return `${pad(d.getHours())}:${pad(d.getMinutes())}`;
};

export const dateLabel = (ts) => {
  const d = new Date(ts);
  const today = new Date();
  const day = d.toDateString() === today.toDateString() ? '今天' : `${d.getMonth() + 1}/${d.getDate()}`;
  return `${day} ${clockTime(ts)}`;
};

/** 「丹东 99 草莓（红颜 / 红颜99）」→ ['丹东 99 草莓', '红颜 / 红颜99'] */
export const splitVariety = (name) => {
  const m = /^(.+?)\s*[（(](.+)[）)]\s*$/.exec(name || '');
  return m ? [m[1], m[2]] : [name || '', ''];
};

/** 时间轴的刻度间隔：整条轴上最多 most 段。 */
export const niceStep = (ms, most = 7) => {
  const steps = [5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600];
  const sec = ms / 1000;
  return (steps.find((st) => sec / st <= most) || 3600) * 1000;
};
