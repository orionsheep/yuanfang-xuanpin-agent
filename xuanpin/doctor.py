"""演示前检查：uv run python -m xuanpin.doctor

不花钱（只向模型发一个 8 个 token 的请求），一分钟内跑完。逐项打印 ✓ / ! / ✗，有 ✗ 时退出码是 1。
查的是现场最容易出问题的地方：模型 Key、网络和代理、天气接口、选品表、端口、离线示例、磁盘、对外开放的设置。
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
import socket
import sys
import time
from dataclasses import dataclass

import httpx

from .config import PROJECT_ROOT, Settings, load_settings
from .credentials import GEO_PATH, PANDA_PATH, _load
from .guard import Access
from .patrol import WatchlistError, load_watchlist, parse_at
from .products import Products
from .tools.pages import PageError, _fetch

SITES = [  # (名字, 网址, 打不开时的提示)
    ("产地政府网站（丹东）", "https://www.dandong.gov.cn/", ""),
    ("浙江政府网站", "https://www.zj.gov.cn/", "代理如果全局走国外出口，浙江、宁波的政府网站会打不开：把代理切到规则模式，或者先关掉。"),
    ("农业农村部", "https://www.moa.gov.cn/", ""),
    ("天气接口（Open-Meteo）", "https://api.open-meteo.com/v1/forecast?latitude=40.13&longitude=124.39&daily=temperature_2m_max&forecast_days=1", "产区天气查不了，窗口判断会少一项依据。"),
    ("地名查询（Open-Meteo）", "https://geocoding-api.open-meteo.com/v1/search?name=Dandong&count=1&language=zh", ""),
]


@dataclass
class Check:
    level: str      # ok / warn / fail
    name: str
    detail: str
    fix: str = ""

    def line(self) -> str:
        mark = {"ok": "\033[32m✓\033[0m", "warn": "\033[33m!\033[0m", "fail": "\033[31m✗\033[0m"}[self.level]
        return f"{mark} {self.name}：{self.detail}" + (f"\n    → {self.fix}" if self.fix else "")


async def check_model(s: Settings) -> Check:
    if not s.deepseek_api_key:
        return Check("fail", "模型 Key", "没有配置", "复制 .env.example 为 .env，填 DEEPSEEK_API_KEY。")
    model = s.sub_model.split("[")[0]
    started = time.monotonic()
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            r = await client.post(f"{s.api_base_url}/v1/messages", headers={
                "x-api-key": s.deepseek_api_key, "authorization": f"Bearer {s.deepseek_api_key}",
                "anthropic-version": "2023-06-01", "content-type": "application/json",
            }, json={"model": model, "max_tokens": 8, "messages": [{"role": "user", "content": "回一个字：好"}]})
    except httpx.HTTPError as exc:
        return Check("fail", "模型接口", f"连不上 {s.api_base_url}（{type(exc).__name__}）", "看看网络和代理；DeepSeek 在国内直连就能用。")
    took = time.monotonic() - started
    if r.status_code == 200:
        return Check("ok" if took < 8 else "warn", "模型接口", f"{model} 回复正常，用了 {took:.1f} 秒",
                     "" if took < 8 else "回复偏慢，现场演示可以先放示例回放。")
    said = r.text[:160].replace("\n", " ")
    fixes = {401: "Key 无效或被吊销，换一个。", 402: "账户余额不足，先充值。", 429: "被限流了，过一会儿再试。"}
    return Check("fail", "模型接口", f"返回 {r.status_code}：{said}", fixes.get(r.status_code, ""))


async def check_site(name: str, url: str, hint: str) -> Check:
    started = time.monotonic()
    try:
        resp, _ = await asyncio.wait_for(_fetch(url), 25)
    except (PageError, httpx.HTTPError, asyncio.TimeoutError, OSError) as exc:
        return Check("fail" if hint else "warn", name, f"打不开（{str(exc)[:60] or type(exc).__name__}）", hint)
    took = time.monotonic() - started
    if resp.status_code >= 400:
        return Check("warn", name, f"返回 {resp.status_code}，用了 {took:.1f} 秒", hint)
    return Check("ok", name, f"能打开，用了 {took:.1f} 秒")


def check_table(s: Settings) -> Check:
    """选品表和两份背书名录都在本地，缺了页面就是空的。"""
    rows = Products(s.output_dir).rows()
    geo, panda = (len(_load(path)["items"]) for path in (GEO_PATH, PANDA_PATH))
    if not rows or not geo or not panda:
        return Check("fail", "选品表和名录", f"选品表 {len(rows)} 行，国家地标 {geo} 个，熊猫指南 {panda} 个", "data/ 里的文件缺了，用 git checkout data 找回来。")
    waiting = sum(not r["confirmed"] for r in rows)
    return Check("ok", "选品表和名录", f"选品表 {len(rows)} 行" + (f"（{waiting} 行待核对）" if waiting else "") + f"，国家地标 {geo} 个，熊猫指南 {panda} 个")


def check_port() -> Check:
    host, port = os.getenv("XUANPIN_HOST", "127.0.0.1"), int(os.getenv("XUANPIN_PORT", "8765"))
    shown = "127.0.0.1" if host in ("0.0.0.0", "::") else host
    with socket.socket() as sock:
        sock.settimeout(1)
        busy = sock.connect_ex((shown, port)) == 0
    if not busy:
        return Check("ok", "端口", f"{port} 空着，可以启动：uv run python -m xuanpin.server")
    try:
        meta = httpx.get(f"http://{shown}:{port}/api/meta", timeout=3).json()
        if "main_agent" in meta:
            return Check("ok", "端口", f"研究台已经在 http://{shown}:{port} 运行")
    except (httpx.HTTPError, ValueError):
        pass
    if httpx.get(f"http://{shown}:{port}/api/meta", timeout=3).status_code == 401:
        return Check("ok", "端口", f"研究台已经在 http://{shown}:{port} 运行（设了访问口令）")
    return Check("fail", "端口", f"{port} 被别的程序占了", "在 .env 里换一个 XUANPIN_PORT。")


def check_local(s: Settings) -> list[Check]:
    out = []
    samples = sorted((PROJECT_ROOT / "samples").glob("*.jsonl"))
    out.append(Check("ok", "离线示例", f"{len(samples)} 个，断网时打开「示例」点回放") if samples
               else Check("warn", "离线示例", "一个都没有", "现场断网就没有备份可放。"))
    s.output_dir.mkdir(parents=True, exist_ok=True)
    free = shutil.disk_usage(s.output_dir).free / 1e9
    out.append(Check("ok" if free > 2 else "warn", "磁盘", f"还剩 {free:.0f} GB", "" if free > 2 else "空间不多了，清一清。"))
    access = Access.from_env(os.getenv("XUANPIN_HOST", "127.0.0.1"))
    problem = access.problem()
    if problem:
        out.append(Check("fail", "对外开放", problem))
    else:
        who = "只有本机能打开" if not access.public else "别人也能打开，需要访问口令"
        out.append(Check("ok", "对外开放", who + ("（设了访问口令）" if access.key and not access.public else "")))
    try:
        spots, events, problems = load_watchlist(s.watchlist)
        at = parse_at(s.patrol_at)
        when = f"每天 {at[0]:02d}:{at[1]:02d} 自动跑" if at else "没开定时（XUANPIN_PATROL_AT=off），只能手动跑"
        out.append(Check("warn" if problems else "ok", "时令提醒", f"盯 {len(spots)} 个产区的天气、{len(events)} 个节日，{when}",
                         "；".join(problems)))
    except WatchlistError as exc:
        out.append(Check("fail", "时令提醒", str(exc), "改 config/watchlist.json，格式见文件开头的说明。"))
    daily = f"每天最多 {s.daily_runs} 轮" if s.daily_runs else "每天不限次数"
    out.append(Check("ok", "成本上限", f"一轮最多 {s.max_steps} 步，同时最多 {s.max_running} 个调研，{daily}"))
    return out


async def main() -> int:
    s = load_settings()
    print(f"时令选品 Agent · 演示前检查（模型 {s.main_model}，端点 {s.api_base_url}）\n")
    checks = await asyncio.gather(check_model(s), *(check_site(*site) for site in SITES))
    checks = [*checks, check_table(s), check_port(), *check_local(s)]
    for c in checks:
        print(c.line())
    fails = sum(c.level == "fail" for c in checks)
    warns = sum(c.level == "warn" for c in checks)
    print(f"\n{len(checks)} 项：{fails} 项不通过，{warns} 项要留意。" + ("" if fails else "可以开始演示。"))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
