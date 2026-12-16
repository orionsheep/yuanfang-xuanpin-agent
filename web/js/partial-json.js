// 解析还没写完的 JSON：模型正在写品类卡时，把已经写出来的字段先画出来。
// 没写完的字符串值保留已有部分；没写完的键、数字前缀和尾巴丢掉。

const EOF_ = Symbol('eof');
const ESCAPES = { n: '\n', t: '\t', r: '\r', b: '\b', f: '\f', '/': '/', '\\': '\\', '"': '"' };

class Reader {
  constructor(src) { this.src = src; this.i = 0; this.cut = false; }

  ws() { while (this.i < this.src.length && ' \n\r\t'.includes(this.src[this.i])) this.i += 1; }

  value() {
    this.ws();
    const c = this.src[this.i];
    if (c === undefined) return EOF_;
    if (c === '{') return this.object();
    if (c === '[') return this.array();
    if (c === '"') return this.string();
    return this.literal();
  }

  object() {
    const out = {};
    this.i += 1;
    for (;;) {
      this.ws();
      const c = this.src[this.i];
      if (c === ',') { this.i += 1; continue; }
      if (c === '}') { this.i += 1; return out; }
      if (c !== '"') return out;
      const key = this.string();
      if (this.cut) return out;
      this.ws();
      if (this.src[this.i] !== ':') return out;
      this.i += 1;
      const value = this.value();
      if (value === EOF_) return out;
      out[key] = value;
    }
  }

  array() {
    const out = [];
    this.i += 1;
    for (;;) {
      this.ws();
      const c = this.src[this.i];
      if (c === ',') { this.i += 1; continue; }
      if (c === ']') { this.i += 1; return out; }
      const value = this.value();
      if (value === EOF_) return out;
      out.push(value);
    }
  }

  string() {
    let out = '';
    this.i += 1;
    while (this.i < this.src.length) {
      const c = this.src[this.i];
      this.i += 1;
      if (c === '"') return out;
      if (c !== '\\') { out += c; continue; }
      const e = this.src[this.i];
      if (e === undefined) break;
      this.i += 1;
      if (e === 'u') {
        const hex = this.src.slice(this.i, this.i + 4);
        if (hex.length < 4) break;
        out += String.fromCharCode(parseInt(hex, 16));
        this.i += 4;
      } else out += ESCAPES[e] ?? e;
    }
    this.cut = true;
    this.i = this.src.length;
    return out;
  }

  literal() {
    const m = /^(true|false|null|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?)/.exec(this.src.slice(this.i, this.i + 40));
    if (!m) { this.i = this.src.length; return EOF_; }
    this.i += m[0].length;
    return JSON.parse(m[0]);
  }
}

export function parsePartial(src) {
  const value = new Reader(src || '').value();
  return value === EOF_ ? undefined : value;
}
