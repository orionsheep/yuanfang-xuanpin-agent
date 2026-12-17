"""示例会话：去掉本机信息，画面和原来一样。"""

import json

from xuanpin.events import normalize
from xuanpin.sample import PRIVATE, QUOTE_CHARS, trim
from xuanpin.sessions import SAMPLE_DIR, read_records

from test_events import Tape

ROOT = "/Users/me/app"


def build():
    tape = Tape().prompt("调研草莓")
    links = [{"title": f"标题{i}", "url": f"https://a.cn/{i}"} for i in range(20)]
    tape.call("s1", "WebSearch", query="草莓").back("s1", f"Links: {json.dumps(links, ensure_ascii=False, separators=(',', ':'))}\n\n" + "摘要" * 900)
    tape.call("p1", "mcp__xuanpin__read_page", url="https://a.cn/1").back("p1", "标题：开摘\n网址：https://a.cn/1\n正文：\n" + "正文" * 900)
    tape.call("c1", "mcp__xuanpin__save_category_card", variety="丹东 99 草莓").back("c1", json.dumps({"saved": {"json": f"{ROOT}/output/cards/x.json"}}))
    tape.add("delta", block="tool_input", id="f1", name="mcp__xuanpin__push_card_to_feishu", text='{"card_json_path": "/Users/m')
    tape.call("f1", "mcp__xuanpin__push_card_to_feishu", card_json_path=f"{ROOT}/output/cards/x.json").back("f1", "已跳过推送")
    return tape.done()


def test_sample_has_no_private_data_and_looks_the_same():
    tape = build()
    lines = list(trim(tape.records, ROOT))
    assert not PRIVATE.search("".join(lines)) and "s1\"" not in lines[1]
    before = [e for e in tape.events() if e["type"] != "delta"]
    after = normalize([json.loads(line) for line in lines], ROOT)
    assert [e["type"] for e in after] == [e["type"] for e in before]
    for a, b in zip(after, before):
        if a["type"] == "tool_result":
            assert (a.get("links"), a.get("title"), a["ok"]) == (b.get("links"), b.get("title"), b["ok"])
            assert len(a["text"]) <= QUOTE_CHARS
        elif a["type"] != "session_info":
            assert {**a, "seq": 0} == {**b, "seq": 0}


def test_committed_samples_are_clean_and_complete():
    for path in SAMPLE_DIR.glob("*.jsonl"):
        assert not PRIVATE.search(path.read_text(encoding="utf-8")), path.name
        events = normalize(read_records(path))
        assert events[-1]["type"] == "turn_finished" and events[-1]["status"] == "success", path.name
        assert any(e["type"] in ("rows_saved", "card_saved") for e in events), path.name
