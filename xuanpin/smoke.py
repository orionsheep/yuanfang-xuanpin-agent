"""冒烟测试：真跑一轮很短的调研，确认从模型、工具到页面事件整条链路是通的。

    uv run python -m xuanpin.smoke

会花一点 API 的钱（几千 token），一两分钟跑完。照 AgentLand 的 stack/smoke：结果写在临时目录，
不进会话列表，不占每天的次数。检查的是：这一轮正常结束、天气工具和搜索都调用成功、主 agent 回了话。
"""

from __future__ import annotations

import asyncio
import shutil
import sys
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from .config import load_settings
from .sessions import SessionError, SessionManager

PROMPT = (
    "这是一次上线前的连通性检查，请照做，不要加载剧本、不要派研究员、不要保存品类卡：\n"
    "1) 用 get_weather_outlook 查丹东（place_pinyin=Dandong，province=辽宁）未来 3 天的天气；\n"
    "2) 用 WebSearch 搜一次「丹东草莓 上市」；\n"
    "3) 用两三句话回答：丹东草莓现在是不是上市季。"
)
TIMEOUT = 240


async def run() -> int:
    work = Path(tempfile.mkdtemp(prefix="xuanpin-smoke-"))
    settings = replace(load_settings(), output_dir=work, daily_runs=0)
    manager = SessionManager(settings)
    started = time.monotonic()
    try:
        sid = manager.create(PROMPT)
    except SessionError as exc:
        print(f"✗ 没能开始：{exc.message}")
        return 1
    print("已开始，等它跑完（最多 4 分钟）……")
    live = manager.live[sid]
    while live.state in ("starting", "running") and time.monotonic() - started < TIMEOUT:
        await asyncio.sleep(0.5)
    events = list(live.events)
    timed_out = live.state in ("starting", "running")
    await manager.shutdown()
    took = time.monotonic() - started

    calls = {e["id"]: e for e in events if e["type"] == "tool_call"}
    results = {e["id"]: e for e in events if e["type"] == "tool_result"}

    def used(tool: str) -> str:
        mine = [cid for cid, e in calls.items() if e["tool"] == tool]
        if not mine:
            return "没调用"
        return "成功" if any(results.get(cid, {}).get("ok") for cid in mine) else "调用了但失败"

    finished = next((e for e in reversed(events) if e["type"] == "turn_finished"), None)
    answer = "".join(e["text"] for e in events if e["type"] == "text" and e["agent"] == "main").strip()
    usage = (finished or {}).get("usage") or {}
    checks = [
        ("这一轮正常结束", bool(finished) and finished["status"] == "success" and not timed_out,
         "超时" if timed_out else (finished or {}).get("error") or (finished or {}).get("status") or "没有结束"),
        ("天气工具", used("weather") == "成功", used("weather")),
        ("搜索", used("search") == "成功", used("search")),
        ("主 agent 回了话", len(answer) >= 10, f"{len(answer)} 字"),
    ]
    for name, ok, detail in checks:
        print(f"{'✓' if ok else '✗'} {name}：{detail}")
    tokens = sum(int(usage.get(k) or 0) for k in ("input", "output"))
    print(f"\n用时 {took:.0f} 秒" + (f"，约 {tokens:,} token" if tokens else "") + f"。回答：{answer[:120]}")
    if all(ok for _, ok, _ in checks):
        shutil.rmtree(work, ignore_errors=True)
        print("冒烟测试通过。")
        return 0
    print(f"冒烟测试没通过，轨迹留在 {work} 方便排查。")
    return 1


if __name__ == "__main__":
    sys.exit(asyncio.run(run()))
