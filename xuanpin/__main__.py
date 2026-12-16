"""命令行入口：uv run python -m xuanpin "调研一下丹东 99 草莓" """

from __future__ import annotations

import asyncio
import sys

from .agent import run


def main() -> None:
    prompt = " ".join(sys.argv[1:]).strip()
    if not prompt:
        print('用法：uv run python -m xuanpin "调研一下丹东 99 草莓"')
        sys.exit(1)
    asyncio.run(run(prompt))


if __name__ == "__main__":
    main()
