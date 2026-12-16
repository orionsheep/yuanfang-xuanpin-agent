# 选品 Agent · 永联实业新零售时令选品

面向永联实业新零售事业部「市场行情舆情分析，时令选品与商品窗口」场景的选品研究台，两部分：

- **每日时令巡检（工作流）**：每天早上按商品清单算上下市、返场、盛产、节日礼盒和产区天气，规则算的，不花模型的钱，几秒跑完。解决「上下市及返场依赖人工查看」。
- **选品 Agent**：要判断的事交给它——找新品、看口碑、看行情、核实巡检的提醒。遇到固定任务按剧本（Skills）执行，遇到开放问题自己规划；多个子 agent 并行调研，产出结构化品类卡，写入飞书多维表格「待确认」表，由选品同事审核。巡检每条提醒都带一个「深入调研」按钮，一键把问题交给它。

- 框架：Claude Agent SDK（Python），内置 Claude Code 运行框架
- 模型：DeepSeek，通过官方 Anthropic 兼容端点 `https://api.deepseek.com/anthropic` 接入，联网搜索由 DeepSeek 原生支持
- 黑客松 Demo 项目，开发中

## 快速开始

```bash
uv sync
cp .env.example .env        # 填入 DEEPSEEK_API_KEY
uv run python -m xuanpin.server
```

打开 http://127.0.0.1:8765 。左边「示例」里有两次真实调研，不填 API Key 也能看和回放。

不开页面，直接在终端里跑：

```bash
uv run python -m xuanpin "调研一下丹东 99 草莓"
```

品类卡保存在 `output/cards/`（JSON 和 Markdown），完整轨迹保存在 `output/traces/*.jsonl`，页面上的会话列表就是从这里读的。

## 页面

- **今日巡检**：新调研页最上面。提醒按要紧程度排（产区天气、快下市、节日 → 可以返场、正在盛产 → 快上市、快到盛产），下面是未来半年的商品窗口日历。详见「每日时令巡检」。
- **研究小队**：每位研究员一行，实时显示谁在搜索、谁在读网页、谁交了报告。点一段色条，右边会打开那一步；右上角可以收起。
- **对话**：可以追问，可以中途停止；关掉服务再打开也能接着问。
- **右栏**：品类卡、每位研究员的过程和报告、全部来源。
- **回放**：跑完的每一轮都能按 5、10、30 倍速重看，拖红色滑块可以跳到任意时刻。
- **上传内部数据**：输入框左边的回形针（或者直接把文件拖进来），收 CSV、Excel（.xlsx）、PDF 和文本，单个 10 MB 以内、一次 5 个。agent 用 `read_attachment` 按需分段读，文件存在 `output/uploads/`。DeepSeek 看不了图片，Word 请另存为 PDF。
- **改名、删除**：顶栏的两个按钮；删除要点两下，文件移到 `output/trash/`，放回去就找回来了。
- **选品规矩**：会话列表底下。同事交代的长期标准（「单价 200 元以上的先不考虑」「批发价优先看嘉兴水果市场」）记在这里，每次调研都写进系统提示词；在对话里说「以后都……，记住这条」，agent 也会自己记。存在 `output/rules.json`。

## 每日时令巡检

清单在 [`config/watchlist.json`](config/watchlist.json)：每个品写产区坐标、上市 / 盛产 / 下市日期（月-日）、以前卖没卖过、适不适合做礼盒、天气阈值；节日表写日期和提前几天提醒。改完不用重启。

规则（[`xuanpin/patrol.py`](xuanpin/patrol.py) 开头的常量可以调）：

| 提醒 | 什么时候出 |
|---|---|
| 产区天气 | 在季或 21 天内上市的品，产区未来 10 天最低温、日降水、最高温超过清单里写的阈值（Open-Meteo 预报） |
| 快下市 | 离下市不到 14 天；顺带列出同类里能接档的品 |
| 节日 | 离节日不到 lead_days 天；列出那天在季、适合做礼盒的品 |
| 可以返场 | 以前卖过的品，上市 30 天内 |
| 正在盛产 | 所有在盛产期的品合成一条，适合主推和组合促销 |
| 快上市、快到盛产 | 21 天内 |

- 服务开着时每天 `XUANPIN_PATROL_AT`（默认 08:00）跑一次；开机时今天还没跑过就补跑。页面上「重新巡检」随时跑。
- 命令行跑一次：`uv run python -m xuanpin.patrol`，看别的日期：`--date 2027-01-20`。结果存在 `output/patrol/<日期>.json`。
- 为什么不全交给 agent：上下市、返场、节日是日历和阈值的事，规则算又快又稳、零成本、每天结果一样；agent 一轮要几分钟、几十次搜索，同一个问题两次跑的路数也不一样。所以工作流做骨架，agent 只放在需要判断的地方（每条提醒的「深入调研」）。

## 数据从哪来

没有对接任何平台的专用接口，也不登录任何账号。数据来自三条路：全网搜索（标题、链接、摘要）、直接打开公开网页读正文、天气接口。

| 类别 | 主要来源 | 拿到什么 | 怎么拿到 |
|---|---|---|---|
| 官方 | 产地市县政府、农业农村局、农业农村部、国家知识产权局 | 核心产区、地标认证、面积产量、历史、开摘时间 | 读正文 |
| 行情 | 新华·丹东草莓价格指数、农业农村部批发市场价（证券之星转载）、惠农网、FreshPlaza | 产地价、批发价、分级价、涨跌 | 读正文 |
| 媒体 | 新浪、腾讯新闻、搜狐、澎湃、央广网、新华网、各地日报 | 上市进度、门店售价、打假新闻 | 读正文 |
| 投诉和社区 | 黑猫投诉、消费保、识货、股吧、雪球 | 差评、缺斤少两、行业讨论 | 读正文 |
| 社媒和电商 | 小红书、微信公众号、今日头条、抖音、什么值得买、京东评价、豆瓣 | 好评差评、口味关键词 | 多半只有搜索摘要，网页要登录或验证 |
| 天气 | Open-Meteo | 产区未来 1～16 天的气温和降水 | 接口 |

拿不到的：抖音、淘宝、拼多多的销量，盒马、山姆、叮咚 App 里的实时价格，公司内部的销售数据。

## 结构

```
xuanpin/
  server.py      页面的服务端（HTTP 接口和实时推送）
  sessions.py    会话：运行、追问、停止、读历史、改名、删除、成本上限
  patrol.py      每日时令巡检（规则，不用模型）；命令行 python -m xuanpin.patrol
  rules.py       选品规矩（同事交代的长期标准）
  guard.py       访问控制：Host 白名单、访问口令、安全响应头
  doctor.py      演示前检查；smoke.py 冒烟测试
  agent.py       组装 ClaudeAgentOptions；命令行入口也在这里
  prompts.py     主 agent 系统提示词（业务背景和工作原则）
  subagents.py   4 个子 agent：产区地标、社媒口碑、行情、上新窗口
  recorder.py    把 SDK 消息记成轨迹
  events.py      轨迹 → 前端事件，事件协议写在文件开头
  sample.py      把一次调研存成示例
  catalog.py     剧本和研究员的中文名
  config.py      DeepSeek 端点、模型、飞书配置（读 .env）
  tools/         进程内 MCP 工具
    pages.py     读网页
    weather.py   产区天气（Open-Meteo，免费）
    cards.py     品类卡 schema、保存、飞书字段映射
    attachments.py  上传的内部数据：存盘、转文本、分段读
config/watchlist.json  巡检清单：商品窗口、产区坐标、天气阈值、节日表
deploy/          服务器部署配置（nginx、systemd）
web/             前端，原生 JS，不用构建，改完刷新就生效
samples/         示例会话
tests/           自动测试
.claude/skills/  4 个剧本
  new-product-research   新品调研 → 品类卡
  season-window-patrol   时令窗口巡检（上市、下市、返场）
  sentiment-analysis     口碑舆情分析
  market-watch           行情监测
```

## 测试和示例

```bash
uv run pytest
```

测试不联网，也不花 token。

把跑得好的一次调研存成示例（会话 id 在页面网址 `#` 后面）：

```bash
uv run python -m xuanpin.sample trace_20261217_012246 yunnan-blueberry
```

它会去掉本机路径和会话编号，别人网页的正文只留开头一小段；还有残留就不保存。

## 演示前检查

```bash
uv run python -m xuanpin.doctor     # 不花钱，一分钟内跑完：模型 Key、网络和代理、天气接口、飞书、端口、离线示例
uv run python -m xuanpin.smoke      # 真跑一轮很短的调研（约 2 万 token、十几秒），确认从模型到工具整条链路是通的
```

- **网络**：代理如果全局走国外出口，浙江、宁波等地的政府网站会打不开（doctor 会报出来）。演示前把代理切到规则模式，或者先关掉。
- **备份**：现场断网时，打开示例点「回放」。

## 成本上限

照 AgentLand 的步数上限和模型积分，在 `.env` 里调：

| 设置 | 默认 | 作用 |
|---|---|---|
| `XUANPIN_MAX_STEPS` | 300 | 一轮最多走几步，主 agent 和研究员的每次搜索、读网页、派人都算一步。超了先停下并说明，说「继续」接着做 |
| `XUANPIN_MAX_RUNNING` | 2 | 同时最多几个调研在跑 |
| `XUANPIN_DAILY_RUNS` | 0（不限） | 每天最多开始几轮（新调研和追问都算），次数记在 `output/usage.json` |
| `XUANPIN_MAX_BUDGET_USD` | 不限 | 单次调研的预算，按 Claude 价格估算，对 DeepSeek 只是个粗略的上限 |
| `XUANPIN_BASE_URL`、`XUANPIN_API_KEY` | DeepSeek | DeepSeek 出问题时换成别家的 Anthropic 兼容端点 |

## 部署到服务器（可选）

默认只有本机能打开。要给评委或同事用手机打开：

- **同一个局域网**：`.env` 里设 `XUANPIN_HOST=0.0.0.0` 和 `XUANPIN_ACCESS_KEY`，手机打开 `http://电脑的IP:8765`，输一次口令。
- **服务器加域名**：照 `deploy/nginx-xuanpin.conf` 配 nginx（SSE 不能缓冲），照 `deploy/xuanpin.service` 配 systemd；
  `.env` 里 `XUANPIN_HOST` 保持 127.0.0.1，把域名写进 `XUANPIN_ALLOWED_HOSTS`，设 `XUANPIN_ACCESS_KEY`。
- 没设口令就允许别人访问时，服务不启动：新建调研要花 API 的钱。

## 隔离与安全

- `CLAUDE_CONFIG_DIR` 指向项目内的 `.agent-home/`，不读取开发者本机的 `~/.claude`（设置、登录态、全局记忆）。
- `setting_sources=["project"]`，只加载本项目的剧本。
- `permission_mode="dontAsk"`，只放行搜索、子 agent 和本项目的 4 个 MCP 工具，没有 Bash 和写文件权限。
- 服务端默认只监听 127.0.0.1。要让别人访问（`XUANPIN_HOST=0.0.0.0`，或者用域名经 nginx 转发），必须在 `.env` 设 `XUANPIN_ACCESS_KEY`，否则不启动：新建调研要花 API 的钱。页面输一次口令，12 小时内有效。
- 只接受用本机地址、`XUANPIN_ALLOWED_HOSTS` 里的域名访问（监听本机以外的地址时也接受 IP），挡住 DNS 重绑定：恶意网站把自己的域名解析到 127.0.0.1 也调不动接口。
- 每个响应都带 `X-Frame-Options: DENY` 等头，别的网站不能把页面嵌进去骗人点按钮。代码在 `xuanpin/guard.py`。
- 读网页用自己的 `read_page`，不用内置的 WebFetch：后者强制 https、只认 UTF-8、连不上要等 30 秒，很多地方政府和批发市场的网站读不了。它会拒绝本机和内网的网址。
- API Key 无效时 6 秒内退出，不会等 CLI 重试十次。

## 飞书多维表格（可选）

在 `.env` 里填 `FEISHU_BASE_TOKEN` 和 `FEISHU_TABLE`，并在表里建以下字段：
品种、大品类、核心产区、上市期、盛产期、下市期、口碑、推荐理由、待核实、调研卡（文本），推荐指数（数字）。
写入通过 `lark-cli --profile yuanfang base +record-upsert` 完成；不配置时只保存本地品类卡。
