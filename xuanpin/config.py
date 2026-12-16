"""运行配置：DeepSeek 端点、模型、输出目录、飞书多维表格。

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


@dataclass(frozen=True)
class Settings:
    deepseek_api_key: str
    main_model: str
    sub_model: str
    effort: str
    output_dir: Path
    agent_home: Path
    feishu_profile: str
    feishu_base_token: str
    feishu_table: str
    max_budget_usd: float | None

    @property
    def feishu_enabled(self) -> bool:
        return bool(self.feishu_base_token and self.feishu_table)


def load_settings() -> Settings:
    budget = os.getenv("XUANPIN_MAX_BUDGET_USD", "").strip()
    return Settings(
        deepseek_api_key=os.getenv("DEEPSEEK_API_KEY", "").strip(),
        main_model=os.getenv("XUANPIN_MAIN_MODEL", "deepseek-flash[1m]"),
        sub_model=os.getenv("XUANPIN_SUB_MODEL", "deepseek-flash"),
        effort=os.getenv("XUANPIN_EFFORT", "high"),
        output_dir=PROJECT_ROOT / os.getenv("XUANPIN_OUTPUT_DIR", "output"),
        # 独立的 Claude Code 配置目录：不读用户自己的 ~/.claude（设置、登录态、全局记忆）
        agent_home=PROJECT_ROOT / ".agent-home",
        feishu_profile=os.getenv("FEISHU_PROFILE", "yuanfang"),
        feishu_base_token=os.getenv("FEISHU_BASE_TOKEN", "").strip(),
        feishu_table=os.getenv("FEISHU_TABLE", "").strip(),
        max_budget_usd=float(budget) if budget else None,
    )


def agent_env(s: Settings) -> dict[str, str]:
    """传给内置 Claude Code 子进程的环境变量（按 DeepSeek 官方接入文档配置）。"""
    return {
        "ANTHROPIC_BASE_URL": DEEPSEEK_ANTHROPIC_BASE_URL,
        "ANTHROPIC_AUTH_TOKEN": s.deepseek_api_key,
        "ANTHROPIC_MODEL": s.main_model,
        "ANTHROPIC_DEFAULT_OPUS_MODEL": s.main_model,
        "ANTHROPIC_DEFAULT_SONNET_MODEL": s.main_model,
        "ANTHROPIC_DEFAULT_HAIKU_MODEL": s.sub_model,
        "CLAUDE_CODE_SUBAGENT_MODEL": s.sub_model,
        "CLAUDE_CODE_EFFORT_LEVEL": s.effort,
        "CLAUDE_CODE_AUTO_COMPACT_WINDOW": "786432",
        "CLAUDE_CONFIG_DIR": str(s.agent_home),
        # 子 agent 一律在前台跑：放到后台的话，主 agent 不等报告就结束这一轮，调研结果会丢
        "CLAUDE_CODE_DISABLE_BACKGROUND_TASKS": "1",
        # 去掉内置的 general-purpose、Explore 等角色，只留 subagents.py 里的四位研究员
        "CLAUDE_AGENT_SDK_DISABLE_BUILTIN_AGENTS": "1",
        # 不向 Anthropic 发送遥测等非必要请求
        "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC": "1",
        "DISABLE_TELEMETRY": "1",
    }
