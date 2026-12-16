"""读网页：取代内置的 WebFetch。

内置工具会把 http 强制改成 https、只按 UTF-8 解码、没有响应时要等满 30 秒；而不少地方政府和批发市场的
网站只有 http、用 GBK 编码，结果就是读不到、读出乱码，还拖慢整轮调研。这里按原来的协议访问，自己认编码，
连接失败马上换一条路重试，总共 9 秒还读不到就放弃。
"""

from __future__ import annotations

import asyncio
import html as html_lib
import ipaddress
import json
import re
import time
import warnings
from urllib.parse import urlsplit

import httpx

with warnings.catch_warnings():
    warnings.simplefilter("ignore")   # 它顺带引入的 urllib3 会提示没装 SOCKS 支持，这里用不到
    import trafilatura

PART_CHARS = 7000           # 一次给模型的正文长度，更长的分段
MIN_CHARS = 60              # 比这短的基本是登录页、验证页或空壳
MAX_BYTES = 4_000_000
TOTAL_SECONDS = 9           # 实测能读到的都在 5 秒内返回，再等也没用
DEAD_AFTER = 3              # 同一个网站连续这么多次连不上，就先跳过它
DEAD_SECONDS = 300

HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; page-reader/1.0)",
    "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
    "Accept-Language": "zh-CN,zh;q=0.9",
}
_CHARSET = re.compile(rb"""<meta[^>]+charset\s*=\s*["']?\s*([\w-]+)""", re.I)
_WALL = re.compile(r"环境异常|完成验证后|安全验证|滑动验证|访问过于频繁|请先登录|登录后查看|enable javascript", re.I)
_TITLE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_SCRIPT = re.compile(r"<script[^>]*>(.*?)</script>", re.I | re.S)
_STRING = re.compile(r'"((?:[^"\\]|\\.)*)"')
_failures: dict[str, tuple[int, float]] = {}   # 网站 → (连续失败次数, 最后一次的时间)


class PageError(RuntimeError):
    """读不到网页时给模型看的说明。"""


async def _guard(request: httpx.Request) -> None:
    """网址来自模型和网页，只许访问公网（跳转后的地址也会走到这里）。"""
    host = request.url.host
    try:
        local = not ipaddress.ip_address(host).is_global
    except ValueError:
        local = "." not in host or host.endswith((".local", ".localhost", ".internal"))
    if local:
        raise PageError("只能读公开网页，不能访问本机或内网地址。")


async def _get(url: str, trust_env: bool) -> tuple[httpx.Response, bytes]:
    async with httpx.AsyncClient(headers=HEADERS, follow_redirects=True, trust_env=trust_env,
                                 timeout=httpx.Timeout(8, connect=5), event_hooks={"request": [_guard]}) as client:
        async with client.stream("GET", url) as resp:
            body = bytearray()
            async for chunk in resp.aiter_bytes():
                body += chunk
                if len(body) > MAX_BYTES:
                    break
            return resp, bytes(body)


async def _fetch(url: str) -> tuple[httpx.Response, bytes]:
    """依次试：原样、绕开系统代理、换另一种协议。网络时好时坏，快速失败的值得马上再试；总时间有上限。"""
    host = urlsplit(url).netloc
    count, last = _failures.get(host, (0, 0.0))
    if count >= DEAD_AFTER and time.monotonic() - last < DEAD_SECONDS:
        raise PageError(f"{host} 连续几次都连不上，先不重试，请换一个来源。")
    other = "http" + url[5:] if url.startswith("https") else "https" + url[4:]
    reason = "超时"
    try:
        async with asyncio.timeout(TOTAL_SECONDS):
            for target, trust_env in ((url, True), (url, False), (other, True)):
                try:
                    resp, body = await _get(target, trust_env)
                except httpx.TransportError as exc:
                    reason = type(exc).__name__
                    continue
                if resp.status_code in (502, 503, 504):  # 本机代理连不上对方时也是回 502
                    reason = f"HTTP {resp.status_code}"
                    continue
                _failures.pop(host, None)
                return resp, body
    except TimeoutError:
        pass
    except httpx.HTTPError as exc:
        raise PageError(f"{host} 访问出错：{type(exc).__name__} {exc}") from exc
    _failures[host] = (count + 1, time.monotonic())
    raise PageError(f"{host} 连不上（{reason}），请换一个来源。")


def decode(body: bytes, content_type: str = "") -> str:
    """响应头和网页自己声明的编码都可能写错，所以逐个严格解码，第一个能通过的算数。"""
    declared = re.search(r"charset=([\w-]+)", content_type, re.I)
    meta = _CHARSET.search(body[:4096])
    names = [declared and declared[1], meta and meta[1].decode("ascii"), "utf-8", "gb18030"]
    for name in filter(None, names):
        # gb2312、gbk 都是 gb18030 的子集，网页常常声明得比实际用的小
        codec = "gb18030" if name.lower() in {"gb2312", "gbk", "x-gbk"} else name
        try:
            return body.decode(codec)
        except (UnicodeDecodeError, LookupError):
            continue
    return body.decode("gb18030" if meta and meta[1].lower().startswith(b"gb") else "utf-8", "replace")


def _embedded(html: str) -> str:
    """正文存在脚本数据里、由脚本画出来的网页（如腾讯新闻手机版）：取其中最长的一段 HTML。"""
    strings = [s for script in _SCRIPT.findall(html) for s in _STRING.findall(script) if len(s) > 300]
    for raw in sorted(strings, key=len, reverse=True)[:3]:
        try:
            body = json.loads(f'"{raw}"', strict=False)
        except ValueError:
            continue
        if "<p" in body:
            return trafilatura.html2txt(f"<html><body>{body}</body></html>")
    return ""


def extract(html: str, url: str = "") -> dict[str, str]:
    """提取标题、日期和正文。正文保留表格；提取得太少时退回整页文字。"""
    doc = trafilatura.bare_extraction(html, url=url or None, with_metadata=True, include_comments=True, include_tables=True)
    text = (doc.text or "") if doc else ""
    if doc and doc.comments:
        text += f"\n\n评论：\n{doc.comments}"
    if len(text) < 300:
        whole = trafilatura.html2txt(html)
        text = whole if len(whole) > len(text) * 2 else text
    if len(text) < MIN_CHARS:
        text = _embedded(html) or text
    text = re.sub(r"[ \t　]+", " ", text)
    text = re.sub(r"\s*\n\s*", "\n", text).strip()
    title = (doc.title or "") if doc else ""
    if not title and (found := _TITLE.search(html)):
        title = html_lib.unescape(found[1])
    return {"title": " ".join(title.split()), "date": (doc.date or "") if doc else "", "text": text}


async def read_page(url: str, part: int = 1) -> str:
    """返回给模型看的文字：标题、网址、日期、正文（太长时分段）。"""
    url = url.strip()
    if not re.match(r"https?://[^/\s]+", url):
        raise PageError("url 要写完整，以 http:// 或 https:// 开头。")
    resp, body = await _fetch(url)
    if resp.status_code >= 400:
        raise PageError(f"网站返回 HTTP {resp.status_code}，请换一个来源。")
    kind = resp.headers.get("content-type", "")
    if kind and not re.search(r"html|text|xml|json", kind, re.I):
        raise PageError(f"这个网址不是网页（{kind.split(';')[0]}），读不了。")

    page = await asyncio.to_thread(extract, decode(body, kind), str(resp.url))
    text = page["text"]
    if len(text) < MIN_CHARS or (len(text) < 400 and _WALL.search(text)):
        raise PageError("打开了，但没有正文：可能要登录或验证，或者内容由脚本加载。请换一个来源。")

    parts = max(1, -(-len(text) // PART_CHARS))
    part = min(max(1, part), parts)
    head = [f"标题：{page['title'] or '（无）'}", f"网址：{resp.url}"]
    if page["date"]:
        head.append(f"日期：{page['date']}（自动识别，以正文为准）")
    more = f"（第 {part}/{parts} 段" + ("，还要往后看就传 " + f"part={part + 1}" if part < parts else "") + "）" if parts > 1 else ""
    return "\n".join(head) + f"\n正文{more}：\n" + text[(part - 1) * PART_CHARS:part * PART_CHARS]
