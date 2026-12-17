// 小型 Markdown 渲染器：标题、列表（可嵌套）、表格、引用、代码、分隔线、粗斜体、链接。
// 直接建 DOM 节点，链接只认 http/https，所以内容里带的 HTML 或脚本不会生效。

import { h, icon } from './dom.js';

const LIST = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/;
const TABLE_RULE = /^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$/;
const HR = /^\s*([-*_])(\s*\1){2,}\s*$/;
const INLINE = new RegExp([
  '(`[^`]+`)',
  '(\\*\\*(?=\\S)[\\s\\S]+?\\*\\*)',
  '(~~[^~]+~~)',
  '(!?\\[[^\\[\\]]*\\]\\((?:[^()\\s]|\\([^()\\s]*\\))+(?:\\s+"[^"]*")?\\))',
  '(https?:\\/\\/[^\\s<>"\'`|，。；、（）【】「」《》]+)',
  '(\\*(?=[^\\s*])[^*\\n]+\\*)',
].join('|'), 'g');

const unescape = (text) => text.replace(/\\([\\`*_{}[\]()#+\-.!|~>])/g, '$1');

/** Agent 导出的 Excel：站内的下载链接，显示成按钮。只认这一个地址，别的站内链接不放。 */
const EXPORT = /^\/api\/products\/export\?[\w%=&,.+\-]*$/;
const BOARD = /^#board\/[\w-]+$/;     // 这次调研的无限画布

function link(url, children) {
  if (EXPORT.test(url)) return h('a', { class: 'export talk-export', href: url, download: '' }, icon('down', 14), children);
  if (BOARD.test(url)) return h('a', { class: 'export talk-export', href: url }, icon('canvas', 14), children);
  if (!/^https?:\/\//i.test(url)) return children;
  return h('a', { href: url, target: '_blank', rel: 'noopener noreferrer' }, children);
}

export function inline(text) {
  const out = [];
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    if (m.index > last) out.push(unescape(text.slice(last, m.index)));
    last = m.index + m[0].length;
    const tok = m[0];
    if (m[1]) out.push(h('code', null, tok.slice(1, -1)));
    else if (m[2]) out.push(h('strong', null, inline(tok.slice(2, -2))));
    else if (m[3]) out.push(h('del', null, inline(tok.slice(2, -2))));
    else if (m[4]) {
      const split = tok.lastIndexOf('](');
      const label = tok.slice(tok.startsWith('!') ? 2 : 1, split);
      const url = tok.slice(split + 2, -1).split(/\s+"/)[0];
      out.push(link(url, label ? inline(label) : url));
    } else if (m[5]) {
      const url = tok.replace(/[.,;:!?)\]]+$/, '');
      out.push(link(url, url.replace(/^https?:\/\//, '')));
      last = m.index + url.length;
    } else if (m[6]) out.push(h('em', null, inline(tok.slice(1, -1))));
  }
  if (last < text.length) out.push(unescape(text.slice(last)));
  return out;
}

const withBreaks = (text) => text.split('\n').flatMap((line, i) => (i ? [h('br'), ...inline(line)] : inline(line)));

function cells(row) {
  const trimmed = row.trim().replace(/^\|/, '').replace(/(?<!\\)\|$/, '');
  return trimmed.split(/(?<!\\)\|/).map((c) => c.trim());
}

function startsBlock(line, next) {
  return /^\s*(#{1,6}\s|>|```|~~~)/.test(line) || HR.test(line) || LIST.test(line)
    || (line.includes('|') && next !== undefined && TABLE_RULE.test(next));
}

function blocks(lines, parent) {
  let i = 0;
  while (i < lines.length) {
    const line = lines[i];
    if (!line.trim()) { i += 1; continue; }

    const fence = /^\s*(```|~~~)/.exec(line);
    if (fence) {
      const body = [];
      i += 1;
      while (i < lines.length && !lines[i].trim().startsWith(fence[1])) body.push(lines[i++]);
      i += 1;
      parent.append(h('pre', null, h('code', null, body.join('\n'))));
      continue;
    }

    const heading = /^\s*(#{1,6})\s+(.*?)\s*#*\s*$/.exec(line);
    if (heading) {
      const level = heading[1].length;
      parent.append(h(`h${Math.min(level + 2, 6)}`, { class: `md-h${Math.min(level, 4)}` }, inline(heading[2])));
      i += 1;
      continue;
    }

    if (HR.test(line) && !LIST.test(line)) { parent.append(h('hr')); i += 1; continue; }

    if (line.includes('|') && lines[i + 1] !== undefined && TABLE_RULE.test(lines[i + 1])) {
      const head = cells(line);
      const align = cells(lines[i + 1]).map((c) => (/^:-+:$/.test(c) ? 'center' : /-:$/.test(c) ? 'right' : ''));
      const rows = [];
      i += 2;
      while (i < lines.length && lines[i].includes('|') && lines[i].trim()) rows.push(cells(lines[i++]));
      const cell = (tag, text, c) => h(tag, align[c] ? { class: `ta-${align[c]}` } : null, withBreaks((text || '').replace(/<br\s*\/?>/gi, '\n')));
      parent.append(h('div', { class: 'md-table', tabindex: '0' }, h('table', null,
        h('thead', null, h('tr', null, head.map((t, c) => cell('th', t, c)))),
        h('tbody', null, rows.map((r) => h('tr', null, head.map((_, c) => cell('td', r[c], c))))))));
      continue;
    }

    if (/^\s*>/.test(line)) {
      const body = [];
      while (i < lines.length && /^\s*>/.test(lines[i])) body.push(lines[i++].replace(/^\s*>\s?/, ''));
      const quote = h('blockquote');
      blocks(body, quote);
      parent.append(quote);
      continue;
    }

    const item = LIST.exec(line);
    if (item) { i = list(lines, i, parent); continue; }

    const para = [line.trim()];
    i += 1;
    while (i < lines.length && lines[i].trim() && !startsBlock(lines[i], lines[i + 1])) para.push(lines[i++].trim());
    parent.append(h('p', null, withBreaks(para.join('\n'))));
  }
}

function list(lines, start, parent) {
  const first = LIST.exec(lines[start]);
  const indent = first[1].length;
  const ordered = /\d/.test(first[2]);
  const root = h(ordered ? 'ol' : 'ul', ordered && parseInt(first[2], 10) !== 1 ? { start: parseInt(first[2], 10) } : null);
  let i = start;
  while (i < lines.length) {
    const m = LIST.exec(lines[i]);
    if (!m || m[1].length !== indent || /\d/.test(m[2]) !== ordered) break;
    const li = h('li');
    let text = m[3];
    const task = /^\[([ xX])\]\s+(.*)$/.exec(text);
    if (task) {
      li.className = 'task';
      li.append(h('span', { class: 'box', 'aria-label': task[1] === ' ' ? '未完成' : '已完成' }, task[1] === ' ' ? '' : '✓'));
      text = task[2];
    }
    const own = [text];
    const child = [];
    i += 1;
    while (i < lines.length) {
      const next = lines[i];
      if (!next.trim()) {
        // 空行后面还有缩进内容，算这一项的；否则这一项到此为止
        const after = lines.slice(i + 1).find((l) => l.trim());
        if (after === undefined || after.match(/^\s*/)[0].length <= indent) break;
        child.push('');
        i += 1;
        continue;
      }
      const depth = next.match(/^\s*/)[0].length;
      if (LIST.test(next) && depth <= indent) break;
      if (depth <= indent && startsBlock(next, lines[i + 1])) break;
      if (!child.length && !LIST.test(next) && !startsBlock(next, lines[i + 1])) own.push(next.trim());
      else child.push(next.slice(Math.min(depth, indent + 2)));
      i += 1;
    }
    li.append(...withBreaks(own.join('\n')).map((n) => (n instanceof Node ? n : document.createTextNode(n))));
    if (child.length) blocks(child, li);
    root.append(li);
    while (i < lines.length && !lines[i].trim() && LIST.test(lines[i + 1] || '') && LIST.exec(lines[i + 1])[1].length === indent) i += 1;
  }
  parent.append(root);
  return i;
}

export function markdown(src) {
  const root = h('div', { class: 'md' });
  blocks(String(src || '').replace(/\r\n?/g, '\n').split('\n'), root);
  return root;
}
