"""把一次跑得好的调研存成示例，放进 samples/。打开页面就能看和回放，不联网、不花 token。

    uv run python -m xuanpin.sample trace_20261217_012246 yunnan-blueberry

示例会提交到仓库，所以去掉本机路径和会话编号，别人网页的正文只留开头一小段。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable, Iterator

from .config import PROJECT_ROOT, load_settings
from .events import MAX_LINKS, parse_search, tool_kind
from .recorder import dump
from .sessions import SAFE_ID, SAMPLE_DIR, read_records

QUOTE_CHARS = 300   # 搜索摘要和网页正文各留这么多字
PRIVATE = re.compile(r"/Users/|(?<![\w.])/(?:home|private|tmp)/|\bsk-\w{12,}")


def trim(records: Iterable[dict[str, Any]], project_root: str) -> Iterator[str]:
    tools: dict[str, str] = {}   # 工具调用 id → 类别
    for rec in records:
        kind = rec["kind"]
        if kind == "system" and rec.get("subtype") == "init":
            rec = {**rec, "data": {"session_id": "sample", "model": rec["data"].get("model")}}
        elif kind == "tool_use":
            tools[rec["id"]] = tool_kind(rec.get("name"))
        elif kind == "delta" and tool_kind(rec.get("name")) == "feishu":
            continue   # 参数只有本机路径，而且被切成几段，替换不掉
        elif kind == "tool_result" and isinstance(rec.get("content"), str):
            tool, text = tools.get(rec["id"]), rec["content"]
            if tool == "search":
                links, rest = parse_search(text)
                text = f"Links: {json.dumps(links[:MAX_LINKS], ensure_ascii=False)}\n\n{rest[:QUOTE_CHARS]}" if links else rest[:QUOTE_CHARS]
            elif tool == "fetch":
                text = text[:QUOTE_CHARS]
            rec = {**rec, "content": text}
        yield dump(rec).replace(project_root.rstrip("/") + "/", "")


def main() -> None:
    if len(sys.argv) != 3 or not all(SAFE_ID.match(arg) for arg in sys.argv[1:]):
        sys.exit("用法：python -m xuanpin.sample <会话 id> <示例名，只用字母、数字、- 和 _>")
    sid, name = sys.argv[1:]
    source = load_settings().output_dir / "traces" / f"{sid}.jsonl"
    if not source.is_file():
        sys.exit(f"找不到这个会话：{source}")
    text = "".join(trim(read_records(source), str(PROJECT_ROOT)))
    leak = PRIVATE.search(text)
    if leak:
        sys.exit(f"没有保存：里面还有本机路径或密钥（…{text[max(0, leak.start() - 40):leak.end()]}…）")
    target = Path(SAMPLE_DIR) / f"{name}.jsonl"
    target.parent.mkdir(exist_ok=True)
    target.write_text(text, encoding="utf-8")
    print(f"已保存 {target.relative_to(PROJECT_ROOT)}，{len(text.encode()) // 1024} KB")


if __name__ == "__main__":
    main()
