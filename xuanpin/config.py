"""运行配置：DeepSeek 端点、模型、输出目录、成本上限。

TikHub 的 API Key 不在这里：页面「设置」里填，见 keys.py。

所有值都从项目根目录的 .env 读取（模板见 .env.example）。
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")

DEEPSEEK_ANTHROPIC_BASE_URL = "https://api.deepseek.com/anthropic"


# 成本上限的默认值（照 AgentLand 的 AGENT_MAX_STEPS 和模型积分）
MAX_STEPS = 300       # 一轮最多走多少步：主 agent 和研究员的每次搜索、读网页、派人都算一步。云南蓝莓那轮约 170 步
MAX_RUNNING = 2       # 同时最多几个调研在跑
DAILY_RUNS = 0        # 每天最多开始几轮调研（新调研和追问都算），0 = 不限
TIKHUB_CALLS = 30     # 一轮最多调几次 TikHub（社媒搜索、读评论区，每次都计费）


def _int(name: str, default: int, low: int, high: int) -> int:
    raw = os.getenv(name, "").strip().split("#")[0].strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        value = low - 1
    if low <= value <= high:
        return value
    print(f"[配置] {name}={raw} 不是 {low}～{high} 之间的整数，按默认值 {default} 处理")
    return default


@dataclass(frozen=True)
class Settings:
    deepseek_api_key: str
    main_model: str
    sub_model: str
    effort: str
    output_dir: Path
    agent_home: Path
    max_budget_usd: float | None
    api_base_url: str = DEEPSEEK_ANTHROPIC_BASE_URL
    max_steps: int = MAX_STEPS
    max_running: int = MAX_RUNNING
    daily_runs: int = DAILY_RUNS
    tikhub_calls: int = TIKHUB_CALLS
    watchlist: Path = PROJECT_ROOT / "config" / "watchlist.json"   # 每日提醒：要盯天气的产区和节日表
    patrol_at: str = "08:00"                                         # 每天几点算提醒；off = 只手动跑


def load_settings() -> Settings:
    budget = os.getenv("XUANPIN_MAX_BUDGET_USD", "").strip()
    return Settings(
        # 换别家的 Anthropic 兼容端点（Kimi、智谱、Claude 等）作备用时，填 XUANPIN_BASE_URL 和 XUANPIN_API_KEY
        deepseek_api_key=(os.getenv("XUANPIN_API_KEY") or os.getenv("DEEPSEEK_API_KEY") or "").strip(),
        api_base_url=(os.getenv("XUANPIN_BASE_URL") or DEEPSEEK_ANTHROPIC_BASE_URL).strip().rstrip("/"),
        max_steps=_int("XUANPIN_MAX_STEPS", MAX_STEPS, 20, 5000),
        max_running=_int("XUANPIN_MAX_RUNNING", MAX_RUNNING, 1, 20),
        daily_runs=_int("XUANPIN_DAILY_RUNS", DAILY_RUNS, 0, 100000),
        tikhub_calls=_int("XUANPIN_TIKHUB_CALLS", TIKHUB_CALLS, 0, 1000),
        main_model=os.getenv("XUANPIN_MAIN_MODEL", "deepseek-flash[1m]"),
        sub_model=os.getenv("XUANPIN_SUB_MODEL", "deepseek-flash"),
        effort=os.getenv("XUANPIN_EFFORT", "high"),
        output_dir=PROJECT_ROOT / os.getenv("XUANPIN_OUTPUT_DIR", "output"),
        # 独立的 Claude Code 配置目录：不读用户自己的 ~/.claude（设置、登录态、全局记忆）
        agent_home=PROJECT_ROOT / ".agent-home",
        max_budget_usd=float(budget) if budget else None,
        watchlist=PROJECT_ROOT / os.getenv("XUANPIN_WATCHLIST", "config/watchlist.json"),
        patrol_at=os.getenv("XUANPIN_PATROL_AT", "08:00").strip(),
    )


def agent_env(s: Settings) -> dict[str, str]:
    """传给内置 Claude Code 子进程的环境变量（按 DeepSeek 官方接入文档配置）。"""
    return {
        "ANTHROPIC_BASE_URL": s.api_base_url,
        "ANTHROPIC_AUTH_TOKEN": s.deepseek_api_key,
        "ANTHROPIC_MODEL": s.main_model,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": s.main_model,
        "ANTHROPIC_DEFAULT_SONNET_MODEL": s.main_model,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": s.sub_model,
        "CLAUDE_CODE_SUBAGENT_MODEL": s.sub_model,
        "CLAUDE_CODE_EFFORT_LEVEL": s.effort,
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "786432",
        "CLAUDE_CONFIG_DIR": str(s.agent_home),
        # 网络断了或者模型服务卡住时，没动静就断开重来，不干等（默认要等 5～10 分钟）。
        # 前一个管等响应头，DeepSeek 一两秒就给；后一个管写到一半不动了，最短只能设 10 秒
        "API_TIMEOUT_MS": "60000",
        "CLAUDE_BYTE_STREAM_IDLE_TIMEOUT_MS": "30000",
        # 子 agent 一律在前台跑：放到后台的话，主 agent 不等报告就结束这一轮，调研结果会丢
        "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
        # 去掉内置的 general-purpose、Explore 等角色，只留 subagents.py 里的四位研究员
        "CLAUDE_AGENT_SDK_DISABLE_BUILTIN_AGENTS": "1",
        # 不向 Anthropic 发送遥测等非必要请求
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_TELEMETRY": "1",
    }
