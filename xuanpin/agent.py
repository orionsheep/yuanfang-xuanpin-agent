"""选品主 Agent：组装 Claude Agent SDK 的配置，运行一次调研并实时打印过程。"""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from .config import PROJECT_ROOT, Settings, agent_env, load_settings
from .prompts import MAIN_SYSTEM_PROMPT
from .subagents import SUBAGENTS
from .tools import TOOL_NAMES, build_tool_server

SKILLS = ["new-product-research", "season-window-patrol", "sentiment-analysis", "market-watch"]
BUILTIN_TOOLS = ["WebSearch", "WebFetch", "Agent"]
# 可用的内置工具全集。Skill 必须在这里，否则模型只能看到剧本名字、读不到剧本内容；
# 哪些剧本能加载由 skills=SKILLS 控制（SDK 会自动放行 Skill(剧本名)）。
AVAILABLE_TOOLS = BUILTIN_TOOLS + ["Skill"]
# 派发子 agent 的工具：新版叫 Agent，当前内置 CLI 里叫 Task，两个名字都认
SUBAGENT_TOOL_NAMES = {"Agent", "Task"}


class AuthError(RuntimeError):
    """DeepSeek 拒绝了 API Key：不再等 CLI 重试十次，直接退出。"""


def build_options(settings: Settings, stderr=None) -> ClaudeAgentOptions:
    settings.agent_home.mkdir(parents=True, exist_ok=True)
    return ClaudeAgentOptions(
        system_prompt=MAIN_SYSTEM_PROMPT,
        model=settings.main_model,
        cwd=str(PROJECT_ROOT),
        env=agent_env(settings),
        # 只加载项目内的 .claude（剧本 Skills），不读用户自己的全局设置
        setting_sources=["project"],
        skills=SKILLS,
        tools=AVAILABLE_TOOLS,
        mcp_servers={"xuanpin": build_tool_server()},
        strict_mcp_config=True,
        allowed_tools=BUILTIN_TOOLS + ["Task"] + list(TOOL_NAMES.values()),
        # 没有预先放行的工具一律拒绝，不弹确认
        permission_mode="dontAsk",
        agents=SUBAGENTS,
        forward_subagent_text=True,
        max_budget_usd=settings.max_budget_usd,
        stderr=stderr,
    )


# ---------- 过程打印与轨迹记录 ----------

C = {"dim": "\033[2m", "cyan": "\033[36m", "yellow": "\033[33m", "green": "\033[32m",
     "red": "\033[31m", "magenta": "\033[35m", "bold": "\033[1m", "reset": "\033[0m"}


def _short(value: Any, limit: int = 160) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class Tracer:
    """把每条消息打印到终端，并写入 output/traces/*.jsonl，供之后的演示前端回放。"""

    def __init__(self, output_dir: Path):
        traces = output_dir / "traces"
        traces.mkdir(parents=True, exist_ok=True)
        self.path = traces / f"trace_{datetime.now():%Y%m%d_%H%M%S}.jsonl"
        self._fp = self.path.open("a", encoding="utf-8")
        self.subagent_of: dict[str, str] = {}  # Agent 工具调用 id → 子 agent 名

    def log(self, kind: str, **data: Any) -> None:
        self._fp.write(json.dumps({"t": datetime.now().isoformat(timespec="seconds"), "kind": kind, **data},
                                  ensure_ascii=False, default=str) + "\n")
        self._fp.flush()

    def _who(self, parent_id: str | None) -> str:
        if not parent_id:
            return f"{C['bold']}主 Agent{C['reset']}"
        return f"{C['magenta']}└ {self.subagent_of.get(parent_id, '子 agent')}{C['reset']}"

    def handle(self, msg: Any) -> None:
        if isinstance(msg, SystemMessage):
            if msg.subtype == "init":
                d = msg.data
                print(f"{C['dim']}会话开始 · 模型 {d.get('model')} · 剧本 {SKILLS} · "
                      f"子 agent {list(SUBAGENTS)}{C['reset']}")
            self.log("system", subtype=msg.subtype, data=msg.data)
            if msg.subtype == "api_retry":
                status = msg.data.get("error_status")
                if status in (401, 403):
                    raise AuthError(f"DeepSeek 拒绝了 API Key（HTTP {status}），请检查 .env 里的 DEEPSEEK_API_KEY。")
                print(f"{C['dim']}接口重试 {msg.data.get('attempt')}/{msg.data.get('max_retries')}："
                      f"{status} {msg.data.get('error')}{C['reset']}")
            return

        if isinstance(msg, AssistantMessage):
            who = self._who(msg.parent_tool_use_id)
            for block in msg.content:
                if isinstance(block, TextBlock) and block.text.strip():
                    print(f"{who} {block.text.strip()}")
                    self.log("text", parent=msg.parent_tool_use_id, text=block.text)
                elif isinstance(block, ThinkingBlock) and block.thinking.strip():
                    print(f"{who} {C['dim']}（思考）{_short(block.thinking, 120)}{C['reset']}")
                    self.log("thinking", parent=msg.parent_tool_use_id, text=block.thinking)
                elif isinstance(block, ToolUseBlock):
                    if block.name in SUBAGENT_TOOL_NAMES:
                        name = block.input.get("subagent_type", "子 agent")
                        self.subagent_of[block.id] = name
                        print(f"{who} {C['yellow']}→ 派发子 agent [{name}]{C['reset']} {_short(block.input.get('description') or block.input.get('prompt', ''), 100)}")
                    elif block.name == "Skill":
                        print(f"{who} {C['green']}📖 加载剧本 {block.input.get('skill') or block.input}{C['reset']}")
                    else:
                        print(f"{who} {C['cyan']}🔧 {block.name}{C['reset']} {C['dim']}{_short(block.input)}{C['reset']}")
                    self.log("tool_use", parent=msg.parent_tool_use_id, id=block.id, name=block.name, input=block.input)
            return

        if isinstance(msg, UserMessage) and isinstance(msg.content, list):
            for block in msg.content:
                if isinstance(block, ToolResultBlock):
                    self.log("tool_result", parent=msg.parent_tool_use_id, id=block.tool_use_id,
                             is_error=block.is_error, content=_short(block.content, 2000))
                    if block.is_error:
                        print(f"{self._who(msg.parent_tool_use_id)} {C['red']}✗ 工具出错：{_short(block.content)}{C['reset']}")
            return

        if isinstance(msg, ResultMessage):
            cost = f"${msg.total_cost_usd:.4f}" if msg.total_cost_usd is not None else "—"
            status = f"{C['red']}失败{C['reset']}" if msg.is_error else f"{C['green']}完成{C['reset']}"
            print(f"\n{status} · {msg.num_turns} 轮 · {msg.duration_ms / 1000:.0f} 秒 · 费用估算 {cost}"
                  f"（按 Claude 价格估算，DeepSeek 实际更低）")
            if msg.errors:
                print(f"{C['red']}{msg.errors}{C['reset']}")
            self.log("result", subtype=msg.subtype, is_error=msg.is_error, turns=msg.num_turns,
                     duration_ms=msg.duration_ms, usage=msg.usage, result=msg.result, errors=msg.errors)

    def close(self) -> None:
        self._fp.close()


async def run(prompt: str, settings: Settings | None = None) -> Path:
    settings = settings or load_settings()
    if not settings.deepseek_api_key:
        raise SystemExit("缺少 DEEPSEEK_API_KEY：复制 .env.example 为 .env 并填入 DeepSeek 的 API Key。")

    tracer = Tracer(settings.output_dir)
    tracer.log("prompt", text=prompt)
    stderr_lines: list[str] = []
    options = build_options(settings, stderr=stderr_lines.append)
    try:
        async with ClaudeSDKClient(options=options) as client:
            await client.query(prompt)
            async for msg in client.receive_response():
                tracer.handle(msg)
    except AuthError as exc:
        print(f"{C['red']}{exc}{C['reset']}")
        raise SystemExit(1) from None
    except Exception:
        if stderr_lines:
            print("\n".join(stderr_lines[-20:]))
        raise
    finally:
        tracer.close()
    print(f"{C['dim']}轨迹已保存：{tracer.path}{C['reset']}")
    return tracer.path
