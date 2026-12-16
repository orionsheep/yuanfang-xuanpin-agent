"""把 SDK 的消息流变成一行一条的「轨迹记录」。

记录是事实来源：命令行打印、前端实时推送和事后回放都从同一份记录出发（见 events.py）。
每条记录是一个 dict，写进 output/traces/*.jsonl：

    prompt       用户的一次提问
    system       SDK 的系统消息（只留前端用得到的字段）
    text         一段正文（parent 为空是主 agent，否则是派发它的 Agent 工具调用 id）
    thinking     一段思考
    delta        主 agent 正在生成的增量（正文、思考、工具参数），合并成小块后记录
    tool_use     工具调用
    tool_result  工具结果
    result       一轮结束
    error        运行失败（fatal=True 时调用方应立刻结束会话）
"""

from __future__ import annotations

import json
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ResultMessage,
    StreamEvent,
    SystemMessage,
    TextBlock,
    ThinkingBlock,
    ToolResultBlock,
    ToolUseBlock,
    UserMessage,
)

from .catalog import MAIN_AGENT_LABEL, agent_info, skill_info

# 派发子 agent 的工具：新版叫 Agent，旧版叫 Task，两个名字都认
SUBAGENT_TOOL_NAMES = {"Agent", "Task"}
RESULT_LIMIT = 8000       # 工具结果最多记录多少字
HANDBACK_LIMIT = 600      # 子 agent 交回的报告在它自己的 text 记录里有全文，这里只留开头
DELTA_INTERVAL = 0.12     # 秒：流式增量攒够这么久再记一条

_SYSTEM_KEYS: dict[str, tuple[str, ...]] = {
    "init": ("session_id", "model", "tools", "skills", "agents", "claude_code_version"),
    "task_started": ("task_id", "tool_use_id", "description", "subagent_type"),
    "task_progress": ("task_id", "tool_use_id", "description", "usage", "last_tool_name"),
    "task_updated": ("task_id", "patch"),
    "task_notification": ("task_id", "tool_use_id", "status", "summary"),
    "api_retry": ("attempt", "max_retries", "error_status", "error"),
}
_DELTA_BLOCKS = {"thinking": "thinking", "text": "text", "tool_use": "tool_input"}
_DELTA_FIELDS = {"thinking_delta": "thinking", "text_delta": "text", "input_json_delta": "partial_json"}


def now() -> str:
    return datetime.now().isoformat(timespec="milliseconds")


def new_trace_path(output_dir: Path) -> Path:
    """新会话的轨迹文件：output/traces/trace_年月日_时分秒.jsonl，文件名（去掉扩展名）就是会话 id。"""
    traces = output_dir / "traces"
    traces.mkdir(parents=True, exist_ok=True)
    stem = f"trace_{datetime.now():%Y%m%d_%H%M%S}"
    path, n = traces / f"{stem}.jsonl", 1
    while path.exists():
        n += 1
        path = traces / f"{stem}_{n}.jsonl"
    return path


def dump(rec: dict[str, Any]) -> str:
    return json.dumps(rec, ensure_ascii=False, default=str) + "\n"


def _result_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            b.get("text", "") if isinstance(b, dict) and b.get("type") == "text" else json.dumps(b, ensure_ascii=False)
            for b in content
        )
    return "" if content is None else json.dumps(content, ensure_ascii=False)


def _clip(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…（已截断）"


class Recorder:
    """SDK 消息 → 轨迹记录。有一点状态：流式增量的缓冲，和哪些工具调用是在派发子 agent。"""

    def __init__(self) -> None:
        self._buffers: dict[int, dict[str, Any]] = {}
        self._handback_ids: set[str] = set()

    def handle(self, msg: Any) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []

        def rec(kind: str, **data: Any) -> None:
            out.append({"t": now(), "kind": kind, **data})

        if isinstance(msg, StreamEvent):
            if not msg.parent_tool_use_id:
                self._stream(msg.event, rec)
            return out

        if isinstance(msg, SystemMessage):
            keys = _SYSTEM_KEYS.get(msg.subtype)
            if keys is None:  # thinking_tokens、status 等前端用不到的，不记录
                return out
            rec("system", subtype=msg.subtype, data={k: msg.data[k] for k in keys if k in msg.data})
            if msg.subtype == "api_retry" and msg.data.get("error_status") in (401, 403):
                rec("error", fatal=True,
                    message=f"DeepSeek 拒绝了 API Key（HTTP {msg.data.get('error_status')}），请检查 .env 里的 DEEPSEEK_API_KEY。")
            return out

        if isinstance(msg, AssistantMessage):
            parent = msg.parent_tool_use_id
            for block in msg.content:
                if isinstance(block, TextBlock) and block.text.strip():
                    self._drop_buffers(parent, block="text")
                    rec("text", parent=parent, text=block.text)
                elif isinstance(block, ThinkingBlock) and block.thinking.strip():
                    self._drop_buffers(parent, block="thinking")
                    rec("thinking", parent=parent, text=block.thinking)
                elif isinstance(block, ToolUseBlock):
                    self._drop_buffers(parent, tool_id=block.id)
                    if block.name in SUBAGENT_TOOL_NAMES:
                        self._handback_ids.add(block.id)
                    rec("tool_use", parent=parent, id=block.id, name=block.name, input=block.input)
            return out

        if isinstance(msg, UserMessage) and isinstance(msg.content, list):
            for block in msg.content:
                if isinstance(block, ToolResultBlock):
                    limit = HANDBACK_LIMIT if block.tool_use_id in self._handback_ids else RESULT_LIMIT
                    rec("tool_result", parent=msg.parent_tool_use_id, id=block.tool_use_id,
                        is_error=bool(block.is_error), content=_clip(_result_text(block.content), limit))
            return out

        if isinstance(msg, ResultMessage):
            self._buffers.clear()
            rec("result", subtype=msg.subtype, is_error=msg.is_error, turns=msg.num_turns,
                duration_ms=msg.duration_ms, usage=msg.usage, model_usage=msg.model_usage,
                result=msg.result, errors=msg.errors)
        return out

    # ----- 流式增量 -----

    def _stream(self, event: dict[str, Any], rec: Any) -> None:
        kind = event.get("type")
        index = event.get("index")
        if kind == "content_block_start":
            block = event.get("content_block") or {}
            name = _DELTA_BLOCKS.get(block.get("type"))
            if name:
                self._buffers[index] = {"block": name, "id": block.get("id"), "name": block.get("name"),
                                        "text": "", "flushed": time.monotonic()}
        elif kind == "content_block_delta":
            buf = self._buffers.get(index)
            delta = event.get("delta") or {}
            field = _DELTA_FIELDS.get(delta.get("type"))
            if buf is None or field is None:
                return
            buf["text"] += delta.get(field) or ""
            if time.monotonic() - buf["flushed"] >= DELTA_INTERVAL:
                self._flush(buf, rec)
        elif kind == "content_block_stop":
            buf = self._buffers.pop(index, None)
            if buf:
                self._flush(buf, rec)

    @staticmethod
    def _flush(buf: dict[str, Any], rec: Any) -> None:
        if buf["text"]:
            extra = {"id": buf["id"], "name": buf["name"]} if buf["block"] == "tool_input" else {}
            rec("delta", block=buf["block"], text=buf["text"], **extra)
        buf["text"] = ""
        buf["flushed"] = time.monotonic()

    def _drop_buffers(self, parent: str | None, block: str | None = None, tool_id: str | None = None) -> None:
        """完整的内容块已经到了，还没记下的增量尾巴就不要了（否则会在完整内容之后冒出来）。"""
        if parent:
            return
        for buf in self._buffers.values():
            if (block and buf["block"] == block) or (tool_id and buf["id"] == tool_id):
                buf["text"] = ""


# ---------- 命令行打印 ----------

C = {"dim": "\033[2m", "cyan": "\033[36m", "yellow": "\033[33m", "green": "\033[32m",
     "red": "\033[31m", "magenta": "\033[35m", "bold": "\033[1m", "reset": "\033[0m"}


def _short(value: Any, limit: int = 160) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
    text = " ".join(text.split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


class ConsolePrinter:
    """把轨迹记录打印成终端里的一行行过程。"""

    def __init__(self) -> None:
        self._agent_of: dict[str, str] = {}

    def _who(self, parent: str | None) -> str:
        if not parent:
            return f"{C['bold']}{MAIN_AGENT_LABEL}{C['reset']}"
        return f"{C['magenta']}└ {self._agent_of.get(parent, '子 agent')}{C['reset']}"

    def show(self, rec: dict[str, Any]) -> None:
        kind = rec["kind"]
        who = self._who(rec.get("parent"))
        if kind == "system":
            data = rec.get("data") or {}
            if rec["subtype"] == "init":
                print(f"{C['dim']}会话开始 · 模型 {data.get('model')}{C['reset']}")
            elif rec["subtype"] == "api_retry":
                print(f"{C['dim']}接口重试 {data.get('attempt')}/{data.get('max_retries')}："
                      f"{data.get('error_status')} {data.get('error')}{C['reset']}")
        elif kind == "text":
            print(f"{who} {rec['text'].strip()}")
        elif kind == "thinking":
            print(f"{who} {C['dim']}（思考）{_short(rec['text'], 120)}{C['reset']}")
        elif kind == "tool_use":
            name, args = rec["name"], rec.get("input") or {}
            if name in SUBAGENT_TOOL_NAMES:
                label = agent_info(args.get("subagent_type"))["label"]
                self._agent_of[rec["id"]] = label
                print(f"{who} {C['yellow']}→ 派发 [{label}]{C['reset']} {_short(args.get('description') or '', 100)}")
            elif name == "Skill":
                print(f"{who} {C['green']}加载剧本「{skill_info(args.get('skill'))['label']}」{C['reset']}")
            else:
                print(f"{who} {C['cyan']}{name}{C['reset']} {C['dim']}{_short(args)}{C['reset']}")
        elif kind == "tool_result" and rec.get("is_error"):
            print(f"{who} {C['red']}✗ 工具出错：{_short(rec.get('content') or '')}{C['reset']}")
        elif kind == "result":
            status = f"{C['red']}失败{C['reset']}" if rec.get("is_error") else f"{C['green']}完成{C['reset']}"
            print(f"\n{status} · {rec.get('turns')} 轮 · {(rec.get('duration_ms') or 0) / 1000:.0f} 秒")
            if rec.get("errors"):
                print(f"{C['red']}{rec['errors']}{C['reset']}")
        elif kind == "error":
            print(f"{C['red']}{rec.get('message')}{C['reset']}")
