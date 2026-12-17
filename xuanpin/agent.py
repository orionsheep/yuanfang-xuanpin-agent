"""选品主 Agent：组装 Claude Agent SDK 的配置；命令行下运行一次调研并实时打印过程。"""

from __future__ import annotations

from pathlib import Path

from claude_agent_sdk import ClaudeAgentOptions, ClaudeSDKClient

from .config import PROJECT_ROOT, Settings, agent_env, load_settings
from .products import taste_section
from .prompts import MAIN_SYSTEM_PROMPT, SOCIAL_SECTION
from .recorder import ConsolePrinter, Recorder, dump, new_trace_path, now
from .rules import Rules
from .subagents import subagents
from .keys import Keys
from .tools import SOCIAL_TOOLS, TOOL_NAMES, build_tool_server

SKILLS = ["product-table", "season-picks", "credential-check", "sentiment-analysis"]
BUILTIN_TOOLS = ["WebSearch", "Agent"]   # 读网页用自己的 read_page，不用内置的 WebFetch（原因见 tools/pages.py）
# 可用的内置工具全集。Skill 必须在这里，否则模型只能看到剧本名字、读不到剧本内容；
# 哪些剧本能加载由 skills=SKILLS 控制（SDK 会自动放行 Skill(剧本名)）。
AVAILABLE_TOOLS = BUILTIN_TOOLS + ["Skill"]


def build_options(
    settings: Settings,
    stderr=None,
    resume: str | None = None,
    partial: bool = False,
    trace: str = "",
) -> ClaudeAgentOptions:
    """resume：接着某个 SDK 会话继续聊；partial：把主 agent 的流式增量也发出来（前端打字效果）；
    trace：这次调研的编号，填表时记在行上，页面能从那一行跳回来看是怎么查的。"""
    settings.agent_home.mkdir(parents=True, exist_ok=True)
    # 页面「设置」里填了 TikHub API Key（或 .env 里有），才能搜小红书、抖音和读评论区；每轮开始时看一次
    social_on = bool(Keys(settings.output_dir / "keys.json").tikhub()) and settings.tikhub_calls > 0
    tool_names = [name for name in TOOL_NAMES.values() if social_on or name not in SOCIAL_TOOLS]
    return ClaudeAgentOptions(
        system_prompt=MAIN_SYSTEM_PROMPT + (SOCIAL_SECTION if social_on else "") + taste_section()
        + Rules(settings.output_dir / "rules.json").prompt_section(),
        model=settings.main_model,
        cwd=str(PROJECT_ROOT),
        env=agent_env(settings),
        # 只加载项目内的 .claude（剧本 Skills），不读用户自己的全局设置
        setting_sources=["project"],
        skills=SKILLS,
        tools=AVAILABLE_TOOLS,
        mcp_servers={"xuanpin": build_tool_server(trace, social_on)},
        strict_mcp_config=True,
        # 派发子 agent 的工具新版叫 Agent、旧版叫 Task，两个都放行
        allowed_tools=BUILTIN_TOOLS + ["Task"] + tool_names,
        # 没有预先放行的工具一律拒绝，不弹确认
        permission_mode="dontAsk",
        agents=subagents(social_on),
        forward_subagent_text=True,
        include_partial_messages=partial,
        resume=resume,
        max_budget_usd=settings.max_budget_usd,
        stderr=stderr,
    )


async def run(prompt: str, settings: Settings | None = None) -> Path:
    """命令行入口：跑一轮，过程打印到终端，轨迹写进 output/traces/。"""
    settings = settings or load_settings()
    if not settings.deepseek_api_key:
        raise SystemExit("缺少 DEEPSEEK_API_KEY：复制 .env.example 为 .env 并填入 DeepSeek 的 API Key。")

    recorder, printer = Recorder(), ConsolePrinter()
    path = new_trace_path(settings.output_dir)
    stderr_lines: list[str] = []
    options = build_options(settings, stderr=stderr_lines.append, trace=path.stem)
    with path.open("a", encoding="utf-8") as fp:
        def write(rec: dict) -> None:
            fp.write(dump(rec))
            fp.flush()
            printer.show(rec)

        write({"t": now(), "kind": "prompt", "text": prompt})
        try:
            async with ClaudeSDKClient(options=options) as client:
                await client.query(prompt)
                async for msg in client.receive_response():
                    for rec in recorder.handle(msg):
                        write(rec)
                        if rec.get("fatal"):
                            raise SystemExit(1)
        except Exception:
            if stderr_lines:
                print("\n".join(stderr_lines[-20:]))
            raise
    print(f"\033[2m轨迹已保存：{path}\033[0m")
    return path
