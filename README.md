# 时令选品 Agent · 永联实业新零售

一张能筛选的**选品表**，帮选品同事做第一步：从一大堆单品和产区里，把范围缩小到值得细看的那几个。最后选哪个由人定。

| 部分 | 谁在做 | 做什么 |
|---|---|---|
| 选品表 | 代码 | 一行是一个「单品 × 产区」。按月份、节气找当季的，或者按单品找产区；用八个条件筛；点开一行，看每张证是谁的、哪一年、来源在哪 |
| 今日提醒 | 代码 | 每天早上按选品表算：谁快下市、谁能接档、谁刚上市、谁正赶上最佳赏味、产区天气、临近的节日 |
| 时令选品 Agent | 模型 | 表里没有的单品交给它：先查名录，再派研究员并行上网查，一个产区填一行，附来源，等人核对；也补查背书、看口碑、按时令配组合 |

为什么不全交给 agent：日期、名录、满足几条，用代码算又快又稳、不花钱、每次结果一样；要上网找、要判断真假的，才值得让 agent 去做。

- 框架：Claude Agent SDK（Python），内置 Claude Code 运行框架
- 模型：DeepSeek，通过官方 Anthropic 兼容端点 `https://api.deepseek.com/anthropic` 接入，联网搜索由 DeepSeek 原生支持
- 黑客松 Demo 项目，开发中

## 快速开始

```bash
uv sync
cp .env.example .env        # 填入 DEEPSEEK_API_KEY
uv run python -m xuanpin.server
```

打开 http://127.0.0.1:8765 。不填 API Key 也能看选品表和今日提醒。左边「调研记录」只列你自己跑过的调研，每次新调研都会自动存进去。

不开页面，直接在终端里跑：

```bash
uv run python -m xuanpin "菜心有哪些核心产区？填进选品表"
```

## 页面

**选品表**（左上角）

- **按时令找**：点月份或节气，看那段时间产地正常采收的有哪些。**按单品找**：先选大类和单品，看它有几个产区、各自什么时候上市。
- **必须满足**：八个条件随便勾。去掉一条能多看到几个，直接写在按钮上；不满足的行不藏起来，排在后面并标出差哪一条——没查到不代表东西不好。
- **点开一行**：上市期、八个条件各自的依据、口味、看点、风险、来源。没查的条件可以一键让 agent 去补。
- **核对**：agent 填的都标着「agent 查的」，同事点「核对无误」才去掉标记；不对就「丢掉」，丢掉的存在 `output/trash/products.jsonl`。
- **导出 Excel**：导出当前筛出来的这几行，每张表第一行写明品类、时段、筛选条件和导出日期，第二行是怎么看，第三行是列名；列名和顺序与选品部自己的《水果分级》一致，后面加上八个条件和来源。

**新调研**

- **研究小队**：每位研究员一行，实时显示谁在搜索、谁在读网页、谁交了报告。点一段色条，右边会打开那一步。
- **右栏**：「结果」是这次填进表的行，「研究员」是每个人的过程和报告，「来源」是看过的全部网页。
- **回放**：跑完的每一轮都能按 5、10、30 倍速重看，拖红色滑块可以跳到任意时刻。
- **上传内部数据**：输入框左边的回形针（或者直接把文件拖进来），收 CSV、Excel（.xlsx）、PDF 和文本，单个 10 MB 以内、一次 5 个，存在 `output/uploads/`。DeepSeek 看不了图片，Word 请另存为 PDF。
- **设置**（左下角）：填 TikHub API Key。填了以后，调研能直接搜小红书、抖音，读笔记和视频的评论区；评论带 IP 属地，江浙沪的有几条、说了什么由代码数出来。TikHub 按次计费，一轮最多调 `XUANPIN_TIKHUB_CALLS`（默认 30）次。Key 存在 `output/keys.json`，页面上只显示末尾 4 位。没填就照旧用网页搜索。
- **选品规矩**：同事交代的长期标准（「单价 200 元以上的先不考虑」）记在这里，每次调研都会照着做；在对话里说「以后都……，记住这条」，agent 也会自己记。

## 八个条件怎么判断

满足几条由代码数，agent 只负责把事实查准、附上来源。满足 5 条以上值得细看；只在同一个品类里比。

| 条件 | 什么算满足 |
|---|---|
| 产地应季 | 选的那段时间，产地正常采收。大棚、温室抢早的不算，全年都有的也不算 |
| 国家地标 | 名录里有这个产品，写明申请人、公告号和年份。没写年份的，多半是 2005 年以前批的，或者走商标注册的 |
| 熊猫指南 | 2026 年榜单上有这个产区的产品，写明哪家、几星。只是同省别处的上榜，算线索 |
| 非遗 | 种植或制作技艺列入各级名录，写明批次和保护单位 |
| 有机或获奖 | 有证书或评比结果的来源 |
| 高端渠道供过 | 供过高端餐厅、山姆、盒马等，要有报道或渠道自己的页面；供应商自己说的只算线索 |
| 有供应商线索 | 获准使用地标的企业、熊猫指南上榜的企业，或者 agent 查到的企业。每家有没有国家地标的授权，由代码拿全部名单核对 |
| 合江浙沪口味 | 水果看糖酸比，其余看口碑里江浙沪的人怎么说 |

- 写「有」必须带来源网址，没有的程序会自动降成「线索」；地标和熊猫指南还要和名录里的正式名字对得上。
- 口味标准在 [`config/taste.json`](config/taste.json)，现在是**暂定**的，等选品部定。

## 数据从哪来

| 数据 | 来源 | 存在哪 | 怎么更新 |
|---|---|---|---|
| 水果底表，120 行 | 选品部的《水果分级》 | `data/products.json` | `uv run python -m xuanpin.sheets import 水果分级.xlsx` |
| 国家地理标志，7825 个，带全部获准使用的企业 | 国家知识产权局、原质检总局的公告和专用标志企业名单；农业农村部登记的农产品地理标志 | `data/geo.json` | `uv run python -m xuanpin.credentials refresh-geo`（要半小时以上，一年一两次就够） |
| 熊猫指南 2026 榜单，477 个产品 | 熊猫指南官网 | `data/panda.json` | `uv run python -m xuanpin.credentials refresh-panda`（每年 3 月发布） |
| 底表每一行的背书 | 拿上面两份名录一行行对出来的 | `data/evidence.json` | 随底表手工维护 |
| agent 填的行、补的背书 | 全网搜索、直接读公开网页的正文：地方政府、农业部门、融媒体优先，媒体其次，社媒只当线索 | `output/products.json` | 调研时自动写 |
| 产区天气 | Open-Meteo，未来 16 天 | 不存 | 每天算提醒时取 |
| 小红书、抖音的笔记和评论区 | TikHub（第三方付费接口，填了 Key 才用） | 只在调研轨迹里 | 调研时实时取 |

名录也能在终端里查：`uv run python -m xuanpin.credentials geo 菜心`、`… panda 菜心`。

不登录任何平台账号。社媒只接了 TikHub 一家第三方接口（要在设置里填 Key）。拿不到的：抖音、淘宝、拼多多的销量，盒马、山姆、叮咚 App 里的实时价格，公司内部的销售数据。没填 TikHub Key 时，小红书、抖音多半只有搜索摘要，正文要登录。

## 每日时令提醒

上市期直接读选品表，表里多一行、改一行，提醒跟着变。同一大类的并成一条，免得一天几十条没人看。

| 提醒 | 什么时候出 |
|---|---|
| 产区天气 | 盯着的产区未来 10 天最低温、日降水或最高温超过设定 |
| 节日 | 离节日不到设定的天数；列出那天当季、满足 4 条以上的 |
| 快下市 | 14 天内下市；顺带列出同类里能接档的 |
| 刚上市 | 上市 21 天内，适合做返场 |
| 正赶上最佳赏味 | 今天在最佳赏味窗里 |
| 快上市 | 21 天内 |

- 要盯天气的产区（坐标、多冷多大雨算风险）和节日表在 [`config/watchlist.json`](config/watchlist.json)，改完不用重启。
- 服务开着时每天 `XUANPIN_PATROL_AT`（默认 08:00）跑一次；开机时今天还没跑过就补跑。页面上「重新算」随时跑。
- 命令行：`uv run python -m xuanpin.patrol`，看别的日期加 `--date 2027-01-20`。结果存在 `output/patrol/<日期>.json`。

## 结构

```
xuanpin/
  server.py        页面的服务端（HTTP 接口和实时推送）
  products.py      选品表：底表、背书、agent 填的行合成一张，判断八个条件
  season.py        上市期：读懂「10月下旬–次年3月」这类写法，月份和节气
  sheets.py        《水果分级》导入、选品表导出 Excel
  credentials.py   背书名录：查国家地标、熊猫指南；更新命令
  geo_register.py  国家地理标志名录怎么整理出来的；geo_query.py 是其中 2018 年以前的老地标和企业名单
  patrol.py        每日时令提醒（规则，不用模型）
  sessions.py      会话：运行、追问、停止、读历史、改名、删除、成本上限
  rules.py         选品规矩（同事交代的长期标准）
  agent.py         组装 ClaudeAgentOptions；命令行入口也在这里
  prompts.py       主 agent 系统提示词
  subagents.py     4 个研究员：产区、背书与供应商、口碑、上市窗口
  recorder.py      把 SDK 消息记成轨迹；events.py 把轨迹变成页面事件
  guard.py         访问控制：Host 白名单、访问口令、安全响应头
  doctor.py        演示前检查；smoke.py 冒烟测试；sample.py 把一次调研存成示例
  keys.py          设置里填的第三方密钥（TikHub）
  tools/           agent 的工具；social.py 是 TikHub：搜小红书、抖音，读评论区
    table.py       查选品表、查背书名录、填表
    pages.py       读网页；weather.py 产区天气；attachments.py 上传的内部数据
config/            口味标准、提醒设置（选品同事可以改）
data/              底表、背书、两份名录
web/               前端，原生 JS，不用构建，改完刷新就生效
samples/           示例会话，和示例里 agent 填过的行
tests/             自动测试
deploy/            服务器部署配置（nginx、systemd）
.claude/skills/    4 个剧本
  product-table        按单品出表：一个产区一行
  season-picks         按时令配组合、排接档
  credential-check     补查背书和供应商
  sentiment-analysis   口碑和口味
```

## 测试和示例

```bash
uv run pytest
```

测试不联网，也不花 token。

把跑得好的一次调研存成示例（会话 id 在页面网址 `#` 后面）：

```bash
uv run python -m xuanpin.sample trace_20261217_133832 caixin
```

它会去掉本机路径和会话编号，别人网页的正文只留开头一小段；还有残留就不保存。`samples/products.json` 是这些示例填过的行，第一次启动时放进选品表，都标着「agent 查的」。

## 演示前检查

```bash
uv run python -m xuanpin.doctor     # 不花钱，一分钟内跑完：模型 Key、网络和代理、天气接口、选品表、端口、离线示例
uv run python -m xuanpin.smoke      # 真跑一轮很短的调研（约 2 万 token、十几秒），确认从模型到工具整条链路是通的
```

- **网络**：代理如果全局走国外出口，浙江、宁波等地的政府网站会打不开（doctor 会报出来）。演示前把代理切到规则模式，或者先关掉。
- **备份**：现场断网时，选品表照样能用；调研过程打开示例点「回放」。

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
- `permission_mode="dontAsk"`，只放行搜索、子 agent 和本项目的 MCP 工具，没有 Bash 和写文件权限。
- 服务端默认只监听 127.0.0.1。要让别人访问（`XUANPIN_HOST=0.0.0.0`，或者用域名经 nginx 转发），必须在 `.env` 设 `XUANPIN_ACCESS_KEY`，否则不启动：新建调研要花 API 的钱。页面输一次口令，12 小时内有效。
- 只接受用本机地址、`XUANPIN_ALLOWED_HOSTS` 里的域名访问（监听本机以外的地址时也接受 IP），挡住 DNS 重绑定：恶意网站把自己的域名解析到 127.0.0.1 也调不动接口。
- 每个响应都带 `X-Frame-Options: DENY` 等头，别的网站不能把页面嵌进去骗人点按钮。代码在 `xuanpin/guard.py`。
- 读网页用自己的 `read_page`，不用内置的 WebFetch：后者强制 https、只认 UTF-8、连不上要等 30 秒，很多地方政府和批发市场的网站读不了。它会拒绝本机和内网的网址。
- API Key 无效时 6 秒内退出，不会等 CLI 重试十次。
