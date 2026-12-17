"""轨迹记录 → 前端事件。

这里不依赖 SDK，是一个只看记录的状态机：实时推送时一条条喂，事后回放时把整个文件喂一遍，
得到的事件完全一样。事件就是前端的全部输入，每条都带 seq（从 1 开始的序号）、ts（毫秒时间戳）和 type：

    turn_started    {turn, prompt, files?}              用户提问，一轮开始；files 是随问题上传的附件 [{name, bytes}]
    session_info    {model, sdk_session}
    skill_loaded    {agent, skill, label}               加载了剧本
    agent_spawned   {agent, role, label, short, title, brief}   派发了一个子 agent（agent 是它的 id）
    agent_progress  {agent, tokens, tool_uses, duration_ms}
    agent_finished  {agent, status?, report?}           completed / failed / stopped
    thinking, text  {agent, text}                       agent 为 "main" 或子 agent 的 id
    delta           {agent, block, text, id?, tool?}    主 agent 正在生成的增量
    tool_call       {agent, id, tool, name, label, detail?}
    tool_result     {agent, id, ok, text, title?, links?, data?}   title 是读到的网页标题
    rows_saved      {rows, failed?}                     填了选品表：rows 每行有 id、name、new、score、checks（八个条件各是什么状态）和填的内容
    card_saved      {card, paths}                       品类卡和飞书是旧版的产出，只在以前的会话里有
    feishu          {status, text, card}
    notice          {level, text}
    stopping        {}                                  用户点了停止
    turn_finished   {turn, status, turns?, duration_ms?, usage?, error?}   success / error / stopped / failed
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from typing import Any, Callable

from .catalog import agent_info, skill_info

AGENT_TOOLS = {"Agent", "Task"}
TERMINAL = {"completed": "completed", "failed": "failed", "killed": "stopped", "stopped": "stopped"}
REPORT_MIN_CHARS = 200    # 比这短的文字不算调研报告
ASYNC_LAUNCHED = "Async agent launched"   # 子 agent 被放到后台时，Agent 工具马上返回的是这句话，不是报告
RESULT_CHARS = 6000
MAX_LINKS = 12            # 一次搜索最多给前端这么多条链接
SAVED_FIELDS = ("id", "name", "new", "by", "category", "variety", "origin", "season", "score", "checks", "warnings")
OWN_FIELDS = ("taste", "points", "risk", "relay", "sources")      # 只有 agent 自己的行才会存下这些

_HANDBACK = re.compile(r"The report follows:\s*")
_LINK = re.compile(r'\{"title":"((?:[^"\\]|\\.)*)","url":"((?:[^"\\]|\\.)*)"\}')
_REMINDER = re.compile(r"\s*REMINDER: You MUST include the sources above.*$", re.S)
_CITE_SUFFIX = re.compile(r"#\d+$")
_PAGE_HEAD = re.compile(r"标题：(.*)\n网址：.*\n")
_QUERY_HEAD = re.compile(r'^\s*Web search results for query: "[^"\n]*"\s*')


def _ts(t: str) -> int:
    return int(datetime.fromisoformat(t).timestamp() * 1000)


def _plain(content: Any) -> str:
    """工具结果统一成纯文本。旧轨迹里 MCP 工具的结果是 JSON 形式的内容块列表。"""
    if not isinstance(content, str):
        return "" if content is None else json.dumps(content, ensure_ascii=False)
    if content.startswith('[{"type"'):
        try:
            blocks = json.loads(content)
            return "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict))
        except ValueError:
            pass
    return content


def tool_kind(name: str | None) -> str:
    name = name or ""
    if name in AGENT_TOOLS:
        return "agent"
    if name == "WebSearch":
        return "search"
    if name == "WebFetch" or name.endswith("read_page"):   # WebFetch 只在旧轨迹里有
        return "fetch"
    if name.endswith("get_weather_outlook"):
        return "weather"
    if name.endswith("search_products"):
        return "products"
    if name.endswith("lookup_credentials"):
        return "credential"
    if name.endswith("save_products"):
        return "save_rows"
    if name.endswith("export_excel"):
        return "export"
    if name.endswith("draw_board"):
        return "board"
    if name.endswith("save_category_card"):         # 这个和下一个只在旧轨迹里有
        return "save_card"
    if name.endswith("push_card_to_feishu"):
        return "feishu"
    if name.endswith("read_attachment"):
        return "attachment"
    if name.endswith(("remember_rule", "forget_rule")):
        return "rule"
    if name.endswith("search_social"):
        return "social"
    if name.endswith("read_comments"):
        return "comments"
    return "tool"


def describe_tool(name: str, args: dict[str, Any]) -> tuple[str, str, str | None]:
    """返回 (工具类别, 一行说明, 补充说明)。"""
    kind = tool_kind(name)
    if kind == "search":
        return kind, str(args.get("query") or ""), None
    if kind == "fetch":
        part = args.get("part") or 1
        detail = f"要找的内容：{args['prompt']}" if args.get("prompt") else f"第 {part} 段" if part != 1 else None
        return kind, str(args.get("url") or ""), detail
    if kind == "weather":
        if args.get("place") or args.get("place_pinyin"):
            place = str(args.get("place") or args.get("place_pinyin"))
            province = str(args.get("province") or "").removesuffix("省")
            where = place if not province or place.startswith(province) else f"{province}{place}"
        else:
            where = f"{args.get('latitude')}, {args.get('longitude')}"
        return kind, f"{where} · 未来 {args.get('days') or 10} 天天气", None
    if kind == "products":
        when = f"{args['month']} 月" if args.get("month") else str(args.get("term") or "")
        what = [str(args.get("keyword") or ""), str(args.get("category") or ""), f"{when}当季" if args.get("in_season") else when, *map(str, args.get("conditions") or [])]
        return kind, " · ".join(x for x in what if x) or "整张表", None
    if kind == "credential":
        return kind, "、".join(map(str, args.get("keywords") or [])), None
    if kind == "export":
        what = [str(args.get("note") or ""), str(args.get("keyword") or ""), str(args.get("category") or ""), *map(str, args.get("conditions") or [])]
        ids = args.get("ids") or []
        return kind, " · ".join(x for x in what if x) or (f"{len(ids)} 行" if ids else "整张表"), None
    if kind == "board":
        nodes = [n for n in args.get("nodes") or [] if isinstance(n, dict)]
        what = [str(args.get("title") or ""), f"{len(nodes)} 个节点" if nodes else "", "摆上选品表" if args.get("products") else "",
                f"删 {len(args.get('remove') or [])} 个" if args.get("remove") else "", "重画" if args.get("mode") == "replace" else ""]
        return kind, " · ".join(x for x in what if x) or "画布", None
    if kind == "save_rows":
        rows = [r for r in args.get("rows") or [] if isinstance(r, dict)]
        names = [str(r["name"]) for r in rows if r.get("name")]
        return kind, ("、".join(names[:3]) + ("等" if len(names) > 3 else "") + "，" if names else "") + f"共 {len(rows)} 行", None
    if kind == "save_card":
        return kind, str(args.get("variety") or args.get("category") or "品类卡"), None
    if kind == "feishu":
        return kind, "推送到飞书「待确认」表", None
    if kind == "rule":
        return kind, str(args.get("text") or f"删掉规矩 {args.get('id') or ''}"), None
    if kind in ("social", "comments"):
        where = {"xhs": "小红书", "douyin": "抖音"}.get(str(args.get("platform") or ""), str(args.get("platform") or ""))
        what = args.get("keyword") if kind == "social" else args.get("target")
        pages = args.get("pages") or 1
        return kind, f"{where} · {what or ''}", f"读 {pages} 页" if kind == "comments" and pages != 1 else None
    if kind == "attachment":
        part = args.get("part") or 1
        return kind, str(args.get("path") or "").rsplit("/", 1)[-1], f"第 {part} 段" if part != 1 else None
    return kind, name, json.dumps(args, ensure_ascii=False)[:300] if args else None


def clean_url(url: str) -> str:
    return _CITE_SUFFIX.sub("", url.strip())


def parse_search(text: str) -> tuple[list[dict[str, str]], str]:
    """从 WebSearch 的结果里拆出链接列表，返回 (链接, 其余文字)。一次搜索可能带回好几组 Links。"""
    links: dict[str, dict[str, str]] = {}
    rest: list[str] = []
    pos = 0
    while True:
        start = text.find("Links: [", pos)
        if start < 0:
            rest.append(text[pos:])
            break
        rest.append(text[pos:start])
        start += len("Links: ")
        try:
            items, pos = json.JSONDecoder().raw_decode(text, start)
            for item in items:
                if isinstance(item, dict) and item.get("url"):
                    url = clean_url(str(item["url"]))
                    links.setdefault(url, {"title": str(item.get("title") or ""), "url": url})
        except ValueError:  # 结果被截断，JSON 不完整：能捞几条算几条
            for title, url in _LINK.findall(text, start):
                try:
                    url = clean_url(json.loads(f'"{url}"'))
                    links.setdefault(url, {"title": json.loads(f'"{title}"'), "url": url})
                except ValueError:
                    continue
            break
    body = _QUERY_HEAD.sub("", _REMINDER.sub("", "".join(rest))).strip()
    return list(links.values()), body


def clean_handback(text: str) -> str:
    """去掉 CLI 包在子 agent 报告外面的说明文字和每行的缩进。"""
    m = _HANDBACK.search(text)
    body = text[m.end():] if m else text
    return "\n".join(line[1:] if line.startswith(" ") else line for line in body.splitlines()).strip()


def saved_rows(args: dict[str, Any], text: str) -> dict[str, Any] | None:
    """save_products 的结果里有存成了什么样，背书的细节在参数里：按第几行对上，页面不用再去查表。"""
    rows = []
    try:
        result = json.loads(text)
        for s in result["saved"]:
            sent, lowered = args["rows"][s["row"] - 1], s.get("lowered") or []
            row = {k: s[k] for k in SAVED_FIELDS if k in s} | {k: sent[k] for k in OWN_FIELDS if sent.get(k) and s.get("by") == "agent"}
            row["credentials"] = [{**c, "status": "线索"} if i in lowered else c for i, c in enumerate(sent.get("credentials") or [])]
            rows.append(row)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        return None
    failed = [{"name": str(f.get("name") or ""), "error": str(f.get("error") or "")} for f in result.get("failed") or []]
    return {"rows": rows, **({"failed": failed} if failed else {})} if rows else None


class Normalizer:
    def __init__(self, project_root: str = "") -> None:
        self.project_root = project_root.rstrip("/")
        self.seq = 0
        self.turn = 0
        self.turn_open = False
        self.stopping = False
        self.sdk_session: str | None = None
        self._info: dict[str, Any] | None = None
        self._agents: dict[str, dict[str, Any]] = {}   # Agent 工具调用 id → 状态
        self._task_agent: dict[str, str] = {}          # task_id → Agent 工具调用 id
        self._calls: dict[str, dict[str, Any]] = {}    # 其他工具调用 id → {agent, tool, input}
        self._skill_calls: set[str] = set()
        self._spent = {"input": 0, "output": 0}        # 到上一轮为止的累计用量

    def feed(self, rec: dict[str, Any]) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        ts = _ts(rec["t"])

        def emit(type_: str, **data: Any) -> None:
            self.seq += 1
            out.append({"seq": self.seq, "ts": ts, "type": type_, **data})

        handler = getattr(self, f"_on_{rec.get('kind')}", None)
        if handler:
            handler(rec, emit)
        return out

    # ----- 每种记录 -----

    def _on_prompt(self, rec: dict[str, Any], emit: Callable[..., None]) -> None:
        self.turn += 1
        self.turn_open = True
        self.stopping = False
        files = [{"name": f.get("name"), "bytes": f.get("bytes")} for f in rec.get("files") or [] if isinstance(f, dict)]
        emit("turn_started", turn=self.turn, prompt=rec.get("text") or "", **({"files": files} if files else {}))

    def _on_system(self, rec: dict[str, Any], emit: Callable[..., None]) -> None:
        sub, d = rec.get("subtype"), rec.get("data") or {}
        if sub == "init":
            self.sdk_session = d.get("session_id") or self.sdk_session
            info = {"model": d.get("model"), "sdk_session": self.sdk_session}
            if info != self._info:
                self._info = info
                emit("session_info", **info)
        elif sub == "task_started":
            aid = d.get("tool_use_id")
            if aid:
                self._task_agent[d.get("task_id")] = aid
                if aid not in self._agents:
                    self._spawn(emit, aid, d.get("subagent_type"), d.get("description"), d.get("prompt"))
        elif sub == "task_progress":
            aid = d.get("tool_use_id") or self._task_agent.get(d.get("task_id"))
            usage = d.get("usage") or {}
            if aid in self._agents:
                emit("agent_progress", agent=aid, tokens=usage.get("total_tokens"),
                     tool_uses=usage.get("tool_uses"), duration_ms=usage.get("duration_ms"))
        elif sub == "task_updated":
            aid = self._task_agent.get(d.get("task_id"))
            status = TERMINAL.get((d.get("patch") or {}).get("status"))
            if aid and status:
                self._finish(emit, aid, status)
        elif sub == "task_notification":
            aid = d.get("tool_use_id") or self._task_agent.get(d.get("task_id"))
            if aid:
                self._finish(emit, aid, TERMINAL.get(d.get("status")), d.get("summary"))
        elif sub == "api_retry":
            text = f"接口重试 {d.get('attempt')}/{d.get('max_retries')}：{d.get('error_status') or ''} {d.get('error') or ''}"
            emit("notice", level="warn", text=text.strip())

    def _on_text(self, rec: dict[str, Any], emit: Callable[..., None]) -> None:
        agent = rec.get("parent") or "main"
        text = rec.get("text") or ""
        if agent != "main" and agent in self._agents and len(text) >= REPORT_MIN_CHARS:
            self._agents[agent]["own_report"] = True
        emit("text", agent=agent, text=text)

    def _on_thinking(self, rec: dict[str, Any], emit: Callable[..., None]) -> None:
        emit("thinking", agent=rec.get("parent") or "main", text=rec.get("text") or "")

    def _on_delta(self, rec: dict[str, Any], emit: Callable[..., None]) -> None:
        extra = {"id": rec.get("id"), "tool": tool_kind(rec.get("name"))} if rec.get("block") == "tool_input" else {}
        emit("delta", agent="main", block=rec.get("block"), text=rec.get("text") or "", **extra)

    def _on_tool_use(self, rec: dict[str, Any], emit: Callable[..., None]) -> None:
        agent = rec.get("parent") or "main"
        name, args, cid = rec.get("name") or "", rec.get("input") or {}, rec.get("id")
        if name in AGENT_TOOLS:
            self._spawn(emit, cid, args.get("subagent_type"), args.get("description"), args.get("prompt"))
        elif name == "Skill":
            self._skill_calls.add(cid)
            skill = str(args.get("skill") or args.get("command") or "")
            emit("skill_loaded", agent=agent, skill=skill, label=skill_info(skill)["label"])
        else:
            tool, label, detail = describe_tool(name, args)
            self._calls[cid] = {"agent": agent, "tool": tool, "input": args}
            emit("tool_call", agent=agent, id=cid, tool=tool, name=name, label=label,
                 **({"detail": detail} if detail else {}))

    def _on_tool_result(self, rec: dict[str, Any], emit: Callable[..., None]) -> None:
        cid = rec.get("id")
        text = _plain(rec.get("content"))
        failed = bool(rec.get("is_error")) or text.startswith("错误：")
        if cid in self._agents and text.startswith(ASYNC_LAUNCHED):
            self._agents[cid]["background"] = True
        elif cid in self._agents:
            status = "stopped" if self.stopping else ("failed" if failed else "completed")
            self._finish(emit, cid, status, None if failed else clean_handback(text), weak=True)
        elif cid in self._skill_calls:
            if failed:
                emit("notice", level="warn", text=f"剧本加载失败：{text[:200]}")
        elif cid in self._calls:
            call = self._calls.pop(cid)
            extra: dict[str, Any] = {}
            text = self._relative(text)
            saved = saved_rows(call["input"], text) if call["tool"] == "save_rows" and not failed else None
            if call["tool"] == "search" and not failed:
                links, text = parse_search(text)
                extra["links"] = links[:MAX_LINKS]
            elif call["tool"] == "fetch" and not failed:
                head = _PAGE_HEAD.match(text)
                if head:
                    text = text[head.end():]
                    if head[1] != "（无）":
                        extra["title"] = head[1]
            elif call["tool"] == "weather" and not failed:
                try:
                    extra["data"] = json.loads(text)
                    text = ""
                except ValueError:
                    pass
            emit("tool_result", agent=call["agent"], id=cid, ok=not failed, text=text[:RESULT_CHARS], **extra)
            if saved:
                emit("rows_saved", **saved)
            if call["tool"] == "save_card" and not failed:
                emit("card_saved", card=call["input"], paths=self._paths(text))
            elif call["tool"] == "feishu":
                status = "failed" if failed else ("skipped" if "跳过" in text else "pushed")
                emit("feishu", status=status, text=text[:300], card=self._relative(call["input"].get("card_json_path")))

    def _relative(self, text: Any) -> str:
        """去掉本机的绝对路径，只留项目里的相对路径。"""
        text = str(text or "")
        return text.replace(self.project_root + "/", "") if self.project_root else text

    def _on_stopped(self, rec: dict[str, Any], emit: Callable[..., None]) -> None:
        if self.turn_open:
            self.stopping = True
            emit("stopping")
            if rec.get("reason"):   # 不是用户点的停止，是撞到了步数上限之类
                emit("notice", level="warn", text=rec["reason"])

    def _on_result(self, rec: dict[str, Any], emit: Callable[..., None]) -> None:
        if not self.turn_open:
            return
        status = "stopped" if self.stopping else ("error" if rec.get("is_error") else "success")
        extra: dict[str, Any] = {}
        if status == "error":
            errors = rec.get("errors")
            extra["error"] = ("；".join(map(str, errors)) if isinstance(errors, list) else str(errors or "")) \
                or rec.get("result") or rec.get("subtype") or "运行出错"
        self._close_turn(emit, status, turns=rec.get("turns"), duration_ms=rec.get("duration_ms"),
                         usage=self._usage(rec), **extra)

    def _on_error(self, rec: dict[str, Any], emit: Callable[..., None]) -> None:
        if self.turn_open:
            self._close_turn(emit, "failed", error=rec.get("message") or "运行出错")
        else:
            emit("notice", level="error", text=rec.get("message") or "运行出错")

    # ----- 内部 -----

    def _spawn(self, emit: Callable[..., None], aid: str, role: Any, title: Any, brief: Any) -> None:
        info = agent_info(role)
        self._agents[aid] = {"status": "running", "turn": self.turn, "background": False,
                             "own_report": False, "sent_report": False}
        emit("agent_spawned", agent=aid, role=role or "", label=info["label"], short=info["short"],
             title=title or "", brief=brief or "")

    def _finish(self, emit: Callable[..., None], aid: str, status: str | None,
                report: str | None = None, weak: bool = False) -> None:
        """子 agent 结束。task_updated、task_notification、Agent 工具结果都会报，先到先发，后到的只补缺。
        weak=True（来自工具结果）不会改掉已经确定的状态。"""
        a = self._agents.get(aid)
        if not a:
            return
        fields: dict[str, Any] = {}
        if status and (a["status"] == "running" or (not weak and status != a["status"])):
            a["status"] = status
            fields["status"] = status
        # 报告正文一般就是子 agent 自己的最后一段长文字（前端已经有了），只有缺的时候才另外带上
        if (report and len(report) >= REPORT_MIN_CHARS and a["status"] == "completed"
                and not a["own_report"] and not a["sent_report"]):
            a["sent_report"] = True
            fields["report"] = report
        if fields:
            emit("agent_finished", agent=aid, **fields)

    def _close_turn(self, emit: Callable[..., None], status: str, **data: Any) -> None:
        for aid, a in self._agents.items():
            if a["status"] == "running" and a["turn"] == self.turn:
                # 还在后台跑就被收尾的，没有交回报告，不能算完成
                self._finish(emit, aid, "completed" if status == "success" and not a["background"] else "stopped")
        emit("turn_finished", turn=self.turn, status=status, **{k: v for k, v in data.items() if v is not None})
        self.turn_open = False
        self.stopping = False

    def _usage(self, rec: dict[str, Any]) -> dict[str, int] | None:
        """这一轮用了多少 token。model_usage 是 SDK 进程启动以来的累计，要减掉前面几轮的。"""
        models = rec.get("model_usage")
        if isinstance(models, dict) and models:
            rows = [m for m in models.values() if isinstance(m, dict)]
            total = {
                "input": sum(int(m.get("inputTokens") or 0) + int(m.get("cacheReadInputTokens") or 0)
                             + int(m.get("cacheCreationInputTokens") or 0) for m in rows),
                "output": sum(int(m.get("outputTokens") or 0) for m in rows),
            }
            before, self._spent = self._spent, total
            if any(total[k] < before[k] for k in total):   # 累计变少了，说明换过进程、从头算起
                return total
            return {k: total[k] - before[k] for k in total}
        usage = rec.get("usage")
        if isinstance(usage, dict):
            return {
                "input": int(usage.get("input_tokens") or 0) + int(usage.get("cache_read_input_tokens") or 0)
                         + int(usage.get("cache_creation_input_tokens") or 0),
                "output": int(usage.get("output_tokens") or 0),
                "main_only": True,
            }
        return None

    def _paths(self, text: str) -> dict[str, str]:
        try:
            saved = json.loads(text).get("saved") or {}
        except (ValueError, AttributeError):
            return {}
        return {k: str(v) for k, v in saved.items()}


def normalize(records: Any, project_root: str = "") -> list[dict[str, Any]]:
    n = Normalizer(project_root)
    events: list[dict[str, Any]] = []
    for rec in records:
        events.extend(n.feed(rec))
    return events


def summarize(events: list[dict[str, Any]]) -> dict[str, Any]:
    """会话列表里的一行：标题、状态、用时、派了几个研究员、填了哪几行。"""
    s: dict[str, Any] = {"title": "", "status": "empty", "started": None, "ended": None, "turns": 0,
                         "duration_ms": 0, "agents": 0, "steps": 0, "rows": [], "cards": [], "sdk_session": None}
    rows: dict[str, str] = {}
    turn_start = None
    for e in events:
        kind = e["type"]
        if kind == "turn_started":
            s["turns"] += 1
            s["status"] = "running"
            s["title"] = s["title"] or e["prompt"]
            s["started"] = s["started"] or e["ts"]
            turn_start = e["ts"]
        elif kind == "session_info":
            s["sdk_session"] = e.get("sdk_session")
        elif kind == "agent_spawned":
            s["agents"] += 1
        elif kind == "tool_call":
            s["steps"] += 1
        elif kind == "rows_saved":
            rows |= {r["id"]: r["name"] for r in e["rows"]}        # 同一行补几次只算一行
            s["rows"] = list(rows.values())
        elif kind == "card_saved":
            card = e.get("card") or {}
            s["cards"].append({"variety": card.get("variety"), "category": card.get("category"),
                               "score": (card.get("recommendation") or {}).get("score")})
        elif kind == "turn_finished":
            s["status"] = e["status"]
            s["duration_ms"] += e.get("duration_ms") or (e["ts"] - turn_start if turn_start else 0)
        s["ended"] = e["ts"]
    return s
