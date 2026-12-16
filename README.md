# 选品 Agent · 永联实业新零售时令选品

面向永联实业新零售事业部「市场行情舆情分析，时令选品与商品窗口」场景的全能选品 Agent：
遇到固定任务按剧本（Skills）执行，遇到开放问题自己规划；多个子 agent 并行调研，产出结构化品类卡，写入飞书多维表格「待确认」表，由选品同事审核。

- 框架：Claude Agent SDK（Python），内置 Claude Code 运行框架
- 模型：DeepSeek，通过官方 Anthropic 兼容端点 `https://api.deepseek.com/anthropic` 接入，WebSearch 由 DeepSeek 原生支持
- 黑客松 Demo 项目，开发中

## 快速开始

```bash
uv sync
cp .env.example .env        # 填入 DEEPSEEK_API_KEY
uv run python -m xuanpin "调研一下丹东 99 草莓"
```

终端会实时显示主 agent 加载了哪个剧本、派发了哪些子 agent、调用了哪些工具。
品类卡保存在 `output/cards/`（JSON 和 Markdown），完整轨迹保存在 `output/traces/*.jsonl`，供之后的演示前端回放。

## 结构

```
xuanpin/
  config.py      DeepSeek 端点、模型、飞书配置（读 .env）
  prompts.py     主 agent 系统提示词（业务背景和工作原则）
  subagents.py   4 个子 agent：产区地标、社媒口碑、行情、上新窗口
  agent.py       组装 ClaudeAgentOptions，运行并打印过程、记录轨迹
  tools/         进程内 MCP 工具
    weather.py   产区天气（Open-Meteo，免费）
    cards.py     品类卡 schema、保存、飞书字段映射
.claude/skills/  4 个剧本
  new-product-research   新品调研 → 品类卡
  season-window-patrol   时令窗口巡检（上市、下市、返场）
  sentiment-analysis     口碑舆情分析
  market-watch           行情监测
```

## 隔离与安全

- `CLAUDE_CONFIG_DIR` 指向项目内的 `.agent-home/`，不读取开发者本机的 `~/.claude`（设置、登录态、全局记忆）。
- `setting_sources=["project"]`，只加载本项目的剧本。
- `permission_mode="dontAsk"`，只放行 WebSearch、子 agent 和本项目的 4 个 MCP 工具，没有 Bash 和写文件权限。
- 读网页用自己的 `read_page`（`xuanpin/tools/pages.py`），不用内置的 WebFetch：后者强制 https、只认 UTF-8、连不上要等 30 秒，很多地方政府和批发市场的网站读不了。
- API Key 无效时 6 秒内退出，不会等 CLI 重试十次。

## 飞书多维表格（可选）

在 `.env` 里填 `FEISHU_BASE_TOKEN` 和 `FEISHU_TABLE`，并在表里建以下字段：
品种、大品类、核心产区、上市期、盛产期、下市期、口碑、推荐理由、待核实、调研卡（文本），推荐指数（数字）。
写入通过 `lark-cli --profile yuanfang base +record-upsert` 完成；不配置时只保存本地品类卡。
