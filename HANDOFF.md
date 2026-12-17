# 项目交接文档 · 时令选品 Agent

> 写于 2026-12-17，交给后续接手的 Codex（或其他开发者）。
> 详细的用法、数据来源、部署说明都在 [README.md](README.md)，本文只讲**现状、约定、没做完的事和坑**，不重复 README。

---

## 1. 一句话说清楚

给永联实业新零售选品部做的黑客松 Demo：一张能筛选的**选品表**（一行 = 「单品 × 产区」，按八个条件判断），加一个**每日时令提醒**（纯代码规则），加一个**调研 Agent**（表里没有的单品，派研究员上网查、填表、附来源、等人核对）。

核心设计原则（改代码时请守住）：
- **能用代码算的不交给模型**：日期、名录比对、满足几条，全部代码算，稳定、免费、可复现。模型只负责上网找事实和判断真假。
- **写「有」必须带来源网址**，否则程序自动降为「线索」；地标、熊猫指南的名字必须和名录里正式名字对得上。
- **agent 填的行都标「agent 查的」**，人点「核对无误」才去掉；选品部自己写的底表行，agent 改不了。

## 2. 技术栈与运行

| 项 | 内容 |
|---|---|
| 语言 | Python ≥ 3.12，用 `uv` 管理（`uv.lock` 已提交） |
| Agent 框架 | `claude-agent-sdk`（Python，内置 Claude Code CLI 运行框架） |
| 模型 | DeepSeek，经 Anthropic 兼容端点 `https://api.deepseek.com/anthropic`；主 `deepseek-flash[1m]`，子 `deepseek-flash` |
| 服务端 | Starlette + Uvicorn，SSE 实时推送，默认 `127.0.0.1:8765` |
| 前端 | `web/` 原生 JS（ES modules）+ CSS，无构建步骤，改完刷新即可 |
| 其他依赖 | httpx、openpyxl、pypdf、trafilatura、python-dotenv |

```bash
cd yuanfang-xuanpin-agent
uv sync
cp .env.example .env              # 填 DEEPSEEK_API_KEY；不填也能看选品表和提醒
uv run python -m xuanpin.server   # 打开 http://127.0.0.1:8765
uv run pytest                     # 177 项，全部离线，不花 token，约 3 秒
uv run python -m xuanpin.doctor   # 演示前检查（不花钱）
uv run python -m xuanpin.smoke    # 真跑一轮短调研（约 2 万 token）
```

外层目录（仓库的上一级）`.claude/launch.json` 里配了 8765/8766/8767 三个端口的启动项，方便并行开多个实例。

## 3. 代码地图

```
xuanpin/
  server.py        HTTP 接口 + SSE
  sessions.py      会话：运行、追问、停止、历史、改名、删除、成本上限
  agent.py         组装 ClaudeAgentOptions；命令行入口 `python -m xuanpin "问题"`
  prompts.py       主 agent 系统提示词（12 条规则）
  subagents.py     研究员：产区 / 背书与供应商 / 口碑 / 上市窗口 / 核查员(fact-checker)
  products.py      选品表核心：底表 + 背书 + agent 增量合成一张表，判断八个条件
  season.py        上市期解析（「10月下旬–次年3月」）、月份、节气
  sheets.py        导入《水果分级》、导出 Excel
  credentials.py   国家地标 / 熊猫指南名录查询与刷新命令
  geo_register.py / geo_query.py   地标名录整理（含 2018 年以前老地标和企业名单）
  heritage.py      非遗名录
  patrol.py        每日时令提醒（纯规则）
  boards.py        画布（draw_board，脑图/关系图）
  rules.py         选品规矩（remember_rule / forget_rule）
  keys.py          第三方密钥（TikHub）存储
  recorder.py / events.py   SDK 消息 → 轨迹 → 前端事件
  guard.py         Host 白名单、访问口令、安全响应头
  evaluate.py      搜索准确率评测
  doctor.py / smoke.py / sample.py   检查、冒烟、存示例
  tools/           agent 的 MCP 工具：table.py(查表/查名录/填表) pages.py(读网页) weather.py social.py(TikHub) attachments.py
.claude/skills/    4 个剧本：product-table / season-picks / credential-check / sentiment-analysis
config/            taste.json（江浙沪口味标准，暂定）、watchlist.json（天气盯点、节日）
data/              products.json(底表120行) evidence.json geo.json(7825个地标) panda.json(477个) heritage.json
samples/           离线示例会话（菜心、丹东99草莓、云南蓝莓、水果补背书）
web/               index.html、styles.css、js/*.js、assets/（永联 logo、Agent 头像）
deploy/            nginx + systemd 配置
tests/             pytest，离线
```

运行时产物都在 `output/`（已 gitignore）：`products.json`（agent 填的行）、`traces/`（会话轨迹）、`patrol/`、`boards/`、`keys.json`、`usage.json`、`trash/`、`uploads/`。

## 4. 当前进度

### Git 状态
- 仓库：`github.com/orionsheep/yuanfang-xuanpin-agent`（私有），分支 `main`。核查员和准确率评测已提交（「加核查员和搜索准确率评测；只搜国内产区」），工作区干净。

### 已完成（按时间顺序归纳，详见 `git log`）
1. 骨架：Agent SDK + DeepSeek；剧本可加载；天气工具。
2. 运行层：轨迹记录、前端事件、会话管理分离；SSE 服务端；追问/停止。
3. 前端：研究小队时间轴、对话、来源、回放（5/10/30 倍速）；永联风格（像素头像、硬边框）；窄屏适配。
4. 自研 `read_page` 替代内置 WebFetch（支持非 UTF-8、http、脚本内正文，拒绝内网地址）。
5. 安全：Host 白名单防 DNS 重绑定、对外必须设访问口令、防嵌套响应头；`.agent-home/` 隔离本机 Claude 配置；`permission_mode="dontAsk"` 无 Bash/写文件权限。
6. 成本上限：步数、并发、每日次数、预算、备用端点。
7. 会话改名/删除（移到 trash）、上传内部数据（CSV/Excel/PDF/文本）、选品规矩。
8. 选品表：导入《水果分级》120 行；地标名录 7825 个（含全部获准企业）+ 熊猫指南 477 个；八条件筛选；按时令/按单品两个入口；导出 Excel（列与选品部格式一致）。
9. agent 直接填表（`save_products`），去掉旧的品类卡/打分/飞书推送。
10. 每日提醒改读选品表：快下市+接档、刚上市、最佳赏味、快上市、节日、产区天气。
11. 供应商名单逐家核对地标授权、近似名提示、去重。
12. TikHub 接入（小红书/抖音评论区，按 IP 属地统计江浙沪）；看板、非遗名录、画布视图。
13. 改名「时令选品 Agent」，头像换永联山水标。

### 最近完成：核查员 + 搜索准确率评测

| 文件 | 改动 |
|---|---|
| `xuanpin/evaluate.py` + `tests/test_evaluate.py` | 搜索准确率评测：以《水果分级》国内产区为标准答案，跑题前用 `XUANPIN_SEED` 换成藏掉被测单品的底表，统计召回、地标/熊猫判对率、上市期偏差。百分比只舍一次（21/22 显示 95.5%，不是 96%） |
| `xuanpin/products.py` | 新增 `seed_path()`，支持 `XUANPIN_SEED` 环境变量覆盖底表 |
| `xuanpin/subagents.py` | 新增 `fact-checker` 核查员（只给 read_page + lookup，不给搜索），产区调研员限定只查国内 |
| `xuanpin/prompts.py` | 规则 3 改为只搜国内（含港澳台）；规则 4 加「填表前派核查员」；回复里报核查结果 |
| `.claude/skills/product-table`、`credential-check` | 加入「核查」步骤；熊猫指南「同产区、同品种」才写「有」 |
| `xuanpin/catalog.py`、`web/js/sprites.js` | 核查员的中文名和像素图标 |

### 最近一次评测（`eval/runs/20261217_212113_domestic_checker/report.md`，不进版本库）
- 5 个单品（蜜桔、文旦柚、红美人、脐橙、桃）有效：**产区召回 95.5%（21/22，按题平均 96%）**，地标判对 100%（21/21），熊猫判对 88.2%（15/17，按产区口径 94.1%），国外行 0，带来源 100%。
- **上市期对得上只有 19%（4/21）**——主因是口径：选品部写销售期（含冷库），agent 写产地采收期。
- 另 12 个单品因 **DeepSeek 账户余额不足**出错，未计分。
- 对照组 `20261217_210348_baseline`（加核查员和只搜国内之前，3 个单品）：召回 92.9%、地标 92.3%、熊猫 84.6%、国外行 40。
- 评测跑在熊猫指南「同产区、同品种」这条剧本规则之前；补跑时会用上新规则。

### 对外口径（README、演示、汇报统一用这几句）
- 召回率写 **95.5%（22 个找回 21 个）**，可以补一句「按题平均 96%」；不要只写 96% 配 21/22，两者分母不同。
- 范围要带上：5 个水果单品、22 个产区；另外 12 个单品没跑完、不计分。
- 熊猫指南：底表按「同产区、同品种」判；只同产区别的品种、或同省别处上榜的，算线索。
- 上市期 19% 是口径差异（销售期 vs 采收期），不是 agent 查错；报出来时带上这句。

## 5. 待办（按优先级）

1. **补跑评测**：充值 DeepSeek 后执行
   `uv run python -m xuanpin.evaluate run --into eval/runs/20261217_212113_domestic_checker`，再 `score` 重新打分，把 README 里的结果更新成 17 个单品的数。
2. **上市期口径**：决定是让 agent 同时给「采收期」和「销售期」，还是评测时按口径换算；目前分数低主要不是 agent 错。
3. 没找回的「广西灵山香荔文旦」：agent 的调研轨迹里一次都没出现「灵山」，是搜索漏了，不是比对规则的问题。
4. `config/taste.json` 口味标准是**暂定**，等选品部确认。
5. agent 多填的 150 行（选品部没列的）需要人工抽查准确性，可考虑在评测里加抽样人工标注。

## 6. 约定与注意事项

- **所有面向用户的文字用简体中文**，口吻短、先说结论、少术语（看现有 README 和报错文案的风格）。提交信息也用中文，一句话说清改了什么、用户能感知到什么。
- 测试**必须离线**、不花 token；新功能配测试放 `tests/`。
- 前端无构建，不要引入打包工具。
- 不要把 `.env`、`output/`、`.agent-home/`、`eval/runs/` 提交进库。`.env` 里有真实 DeepSeek Key 和访问口令。
- 网络坑：代理全局走国外出口时，浙江、宁波等地政府网站打不开，`doctor` 会报出来；演示前切规则模式。
- 评测和真实调研都花钱（一次 5 题约 25 分钟、22 万输出 token、484 次搜索）。
- 地标名录刷新 `credentials refresh-geo` 要半小时以上，一年一两次即可。
- `market-watcher`、`general-purpose` 角色已停用，只为兼容旧会话保留显示名。

## 7. 项目目录外的东西（与本项目无关或只是素材）

仓库的上一级目录里，除 `yuanfang-xuanpin-agent/` 外：
- `资料/`：`水果分级.xlsx`（底表来源）、`全国非遗食材目录.xlsx`（非遗名录来源）、`260310 河豚七视图 V1.pdf`（旧 Agent 形象「小河豚」设计稿，已不用）。
- `仓储项目_GateD/`、`仓储项目_GateD_改前备份_20261217/`、`P7_仓储拣选仿真_GateD_交付物_2026-12-17.zip`：**另一个项目**（仓储拣选仿真 Gate D 交付），与选品 Agent 无关，不要混在一起改。
- `永琪北路录音/`：录音素材，与本项目无关。
