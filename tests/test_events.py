"""轨迹记录 → 前端事件：并行派发、报告、后台启动、用量、停止、搜索和网页结果。"""

import json

from xuanpin.events import Normalizer, normalize, parse_search, summarize

REPORT = "结论：东港市椅圈镇是丹东草莓的核心产区。" * 15


class Tape:
    """按顺序写记录，时间自动往后走。"""

    def __init__(self):
        self.records = []

    def add(self, kind, **data):
        self.records.append({"t": f"2026-12-17T10:00:{len(self.records):02d}.000", "kind": kind, **data})
        return self

    def prompt(self, text="调研一下丹东 99 草莓"):
        return self.add("prompt", text=text).add("system", subtype="init", data={"session_id": "s1", "model": "m"})

    def call(self, cid, name, parent=None, **args):
        return self.add("tool_use", parent=parent, id=cid, name=name, input=args)

    def back(self, cid, content, parent=None, is_error=False):
        return self.add("tool_result", parent=parent, id=cid, is_error=is_error, content=content)

    def done(self, **data):
        return self.add("result", subtype="success", is_error=False, turns=3, duration_ms=9000, **data)

    def events(self, *types):
        return [e for e in normalize(self.records, "/Users/me/app") if not types or e["type"] in types]


def spent(inp, out):
    return {"model_usage": {"deepseek-flash": {"inputTokens": inp, "cacheReadInputTokens": 100, "outputTokens": out}}}


def test_parallel_agents_hand_back_reports():
    tape = Tape().prompt()
    tape.call("a1", "Agent", subagent_type="origin-researcher", description="产区", prompt="查产区")
    tape.call("a2", "Agent", subagent_type="market-watcher", description="行情", prompt="查行情")
    tape.add("text", parent="a1", text=REPORT)
    tape.back("a1", f"The report follows:\n {REPORT}")
    tape.back("a2", "错误：接口超时", is_error=True)
    tape.done()
    spawned = tape.events("agent_spawned")
    assert [(e["agent"], e["label"]) for e in spawned] == [("a1", "产区调研员"), ("a2", "行情监测员")]
    finished = {e["agent"]: e for e in tape.events("agent_finished")}
    assert finished["a1"]["status"] == "completed" and "report" not in finished["a1"]   # 正文已经在 text 事件里，不重复发
    assert finished["a2"]["status"] == "failed"


def test_report_is_added_when_agent_text_is_missing():
    tape = Tape().prompt().call("a1", "Agent", subagent_type="origin-researcher")
    tape.back("a1", f"说明文字 The report follows:\n {REPORT}").done()
    assert tape.events("agent_finished")[0]["report"] == REPORT


def test_background_agent_does_not_count_as_done():
    tape = Tape().prompt().call("a1", "Agent", subagent_type="origin-researcher")
    tape.back("a1", "Async agent launched successfully. The agent is working in the background.").done()
    assert [e["status"] for e in tape.events("agent_finished")] == ["stopped"]


def test_usage_is_per_turn():
    tape = Tape().prompt().done(**spent(1000, 50)).prompt("你好").done(**spent(1300, 60)).prompt("再查").done(**spent(200, 5))
    usage = [e["usage"] for e in tape.events("turn_finished")]
    assert usage == [{"input": 1100, "output": 50}, {"input": 300, "output": 10}, {"input": 300, "output": 5}]


def test_stopped_turn():
    tape = Tape().prompt().call("a1", "Agent", subagent_type="window-scout").add("stopped").done()
    events = tape.events()
    assert [e["status"] for e in events if e["type"] == "turn_finished"] == ["stopped"]
    assert [e["status"] for e in events if e["type"] == "agent_finished"] == ["stopped"]


def test_failed_turn_keeps_the_reason():
    tape = Tape().prompt().add("error", message="DeepSeek 拒绝了 API Key")
    assert tape.events("turn_finished")[0] == {**tape.events("turn_finished")[0], "status": "failed", "error": "DeepSeek 拒绝了 API Key"}


def test_page_result_gives_title_and_body():
    tape = Tape().prompt().call("p1", "mcp__xuanpin__read_page", url="http://a.gov.cn/1", part=2)
    tape.back("p1", "标题：东港草莓上市\n网址：http://a.gov.cn/1\n日期：2026-11-26（自动识别，以正文为准）\n正文：\n头茬已经开摘").done()
    call, result = tape.events("tool_call", "tool_result")
    assert (call["tool"], call["label"], call["detail"]) == ("fetch", "http://a.gov.cn/1", "第 2 段")
    assert result["title"] == "东港草莓上市" and result["text"].startswith("日期：2026-11-26")


def test_page_error_is_a_failed_step():
    tape = Tape().prompt().call("p1", "mcp__xuanpin__read_page", url="http://a.gov.cn/1").back("p1", "错误：a.gov.cn 连不上（超时），请换一个来源。")
    result = tape.events("tool_result")[0]
    assert result["ok"] is False and "title" not in result


def test_search_links_survive_truncation():
    links = [{"title": f"标题{i}", "url": f"https://a.cn/{i}#1"} for i in range(3)]
    whole = f'Web search results for query: "草莓"\n\nLinks: {json.dumps(links, ensure_ascii=False, separators=(",", ":"))}\n\n摘要文字\n\nREMINDER: You MUST include the sources above in your response'
    found, rest = parse_search(whole)
    assert [x["url"] for x in found] == ["https://a.cn/0", "https://a.cn/1", "https://a.cn/2"] and rest == "摘要文字"
    found, _ = parse_search(whole[: whole.index("标题2") + 1])
    assert [x["title"] for x in found] == ["标题0", "标题1"]


def test_saved_card_and_relative_paths():
    tape = Tape().prompt().call("c1", "mcp__xuanpin__save_category_card", variety="丹东 99 草莓")
    tape.back("c1", json.dumps({"saved": {"json": "/Users/me/app/output/cards/x.json"}}))
    tape.call("f1", "mcp__xuanpin__push_card_to_feishu", card_json_path="x").back("f1", "飞书多维表格未配置，已跳过推送。").done()
    saved, feishu = tape.events("card_saved", "feishu")
    assert saved["card"]["variety"] == "丹东 99 草莓" and saved["paths"] == {"json": "output/cards/x.json"}
    assert feishu["status"] == "skipped"


def test_saved_rows_carry_what_was_filled_in():
    """表是会变的，事件里要带够内容：以后回放、换一台电脑看，也知道当时填了什么。"""
    sent = [{"name": "连州菜心", "season": "11月–次年2月", "points": "霜后更甜", "credentials": [
                {"type": "国家地标", "status": "有", "name": "连州菜心"}, {"type": "非遗", "status": "有", "name": "没写网址的"}]},
            {"name": "没有上市期的"}, {"id": "a10", "points": "改不了选品部写的", "credentials": [{"type": "非遗", "status": "没查到"}]}]
    result = {"saved": [{"row": 1, "id": "n1", "name": "连州菜心", "new": True, "by": "agent", "origin": "广东清远连州", "season": "11月–次年2月", "score": 4,
                         "checks": {"geo": "yes"}, "now": "……", "lowered": [1]},
                        {"row": 3, "id": "a10", "name": "象山红美人", "new": False, "by": "选品部", "season": "11月–次年1月", "score": 4, "checks": {"geo": "hint"}, "now": "……"}],
              "failed": [{"row": 2, "name": "没有上市期的", "error": "上市期看不懂"}]}
    tape = Tape().prompt().call("s1", "mcp__xuanpin__save_products", rows=sent).back("s1", json.dumps(result, ensure_ascii=False))
    tape.call("s2", "mcp__xuanpin__save_products", rows=sent[2:]).back("s2", json.dumps({"saved": [{**result["saved"][1], "row": 1}]}, ensure_ascii=False))
    tape.call("s3", "mcp__xuanpin__save_products", rows=sent[1:2]).back("s3", "一行都没存进去：上市期看不懂", is_error=True).done()
    call = tape.events("tool_call")[0]
    assert (call["tool"], call["label"]) == ("save_rows", "连州菜心、没有上市期的，共 3 行")
    first, again = tape.events("rows_saved")                       # 全没存进去的那次没有事件
    assert [(r["id"], r["name"], r["new"]) for r in first["rows"]] == [("n1", "连州菜心", True), ("a10", "象山红美人", False)]
    mine, theirs = first["rows"]
    assert mine["origin"] == "广东清远连州" and mine["points"] == "霜后更甜" and [c["status"] for c in mine["credentials"]] == ["有", "线索"]
    assert theirs["credentials"][0]["status"] == "没查到" and "points" not in theirs       # 选品部的行只补背书
    assert first["failed"] == [{"name": "没有上市期的", "error": "上市期看不懂"}] and "failed" not in again
    assert summarize(tape.events())["rows"] == ["连州菜心", "象山红美人"]      # 同一行补两次只算一行


def test_table_tools_have_readable_labels():
    tape = Tape().prompt().call("t1", "mcp__xuanpin__search_products", category="水果", month=12, in_season=True, conditions=["国家地标"])
    tape.call("t2", "mcp__xuanpin__search_products").call("t3", "mcp__xuanpin__lookup_credentials", keywords=["菜心", "菜薹"])
    assert [(e["tool"], e["label"]) for e in tape.events("tool_call")] == [
        ("products", "水果 · 12 月当季 · 国家地标"), ("products", "整张表"), ("credential", "菜心、菜薹")]


def test_live_feed_equals_replay():
    tape = Tape().prompt().call("a1", "Agent", subagent_type="origin-researcher").add("text", parent="a1", text=REPORT)
    tape.back("a1", REPORT).add("delta", block="text", text="推荐").add("text", text="推荐").done(**spent(10, 1))
    n = Normalizer("/Users/me/app")
    live = [e for rec in tape.records for e in n.feed(rec)]
    assert live == tape.events()
    assert [e["seq"] for e in live] == list(range(1, len(live) + 1))   # 前端靠它去重和断线续传


def test_summary():
    tape = Tape().prompt().call("a1", "Agent", subagent_type="origin-researcher").back("a1", REPORT)
    tape.call("c1", "mcp__xuanpin__save_category_card", variety="丹东 99 草莓", recommendation={"score": 4}).back("c1", "{}").done()
    row = summarize(tape.events())
    assert (row["title"], row["status"], row["agents"], row["cards"][0]["score"], row["sdk_session"]) == ("调研一下丹东 99 草莓", "success", 1, 4, "s1")
    assert summarize(Tape().prompt().events())["status"] == "running"
