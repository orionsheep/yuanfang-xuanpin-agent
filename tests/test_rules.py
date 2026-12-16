"""选品规矩：增删、写进系统提示词、进程活着时规矩变了要告诉模型。不联网。"""

import pytest
from starlette.testclient import TestClient

from xuanpin.agent import build_options
from xuanpin.config import load_settings
from xuanpin.events import Normalizer
from xuanpin.guard import Access
from xuanpin.rules import RuleError, Rules
from xuanpin.server import create_app


def _settings(tmp_path):
    s = load_settings()
    return type(s)(**{**s.__dict__, "output_dir": tmp_path})


def test_add_remove(tmp_path):
    rules = Rules(tmp_path / "rules.json")
    a = rules.add("  单价 200 元以上的\n水果先不考虑 ")
    b = rules.add("批发价优先看嘉兴水果市场", by="agent")
    assert (a["id"], a["text"], b["id"]) == ("r1", "单价 200 元以上的 水果先不考虑", "r2")
    with pytest.raises(RuleError, match="记过了"):
        rules.add("批发价优先看嘉兴水果市场")
    with pytest.raises(RuleError):
        rules.add("   ")
    with pytest.raises(RuleError, match="200 字"):
        rules.add("长" * 201)
    rules.remove("r1")
    assert [r["id"] for r in rules.all()] == ["r2"]
    assert rules.add("第三条")["id"] == "r3"           # 编号不复用
    with pytest.raises(RuleError):
        rules.remove("r1")


def test_rules_go_into_system_prompt(tmp_path):
    settings = _settings(tmp_path)
    assert "## 选品规矩" not in build_options(settings).system_prompt
    Rules(tmp_path / "rules.json").add("只推荐有地理标志的产区")
    prompt = build_options(settings).system_prompt
    assert "## 选品规矩" in prompt and "[r1] 只推荐有地理标志的产区" in prompt


def test_change_note(tmp_path):
    rules = Rules(tmp_path / "rules.json")
    before = rules.key()
    rules.add("不做进口水果")
    assert rules.key() != before and "不做进口水果" in rules.change_note()
    rules.remove("r1")
    assert "删了" in rules.change_note()


def test_rule_steps_have_their_own_kind():
    n = Normalizer("")
    n.feed({"t": "2026-12-17T10:00:00", "kind": "prompt", "text": "以后都不做进口水果"})
    ev = n.feed({"t": "2026-12-17T10:00:01", "kind": "tool_use", "id": "c1", "name": "mcp__xuanpin__remember_rule", "input": {"text": "不做进口水果"}})
    assert ev[0]["tool"] == "rule" and ev[0]["label"] == "不做进口水果"


def test_rules_api(tmp_path):
    with TestClient(create_app(_settings(tmp_path), Access()), base_url="http://127.0.0.1:8765") as c:
        assert c.get("/api/rules").json() == {"rules": []}
        r = c.post("/api/rules", json={"text": "春节前两周不上新"})
        assert r.status_code == 201 and r.json()["rule"]["id"] == "r1"
        assert c.post("/api/rules", json={"text": ""}).status_code == 400
        assert c.get("/api/sessions").json()["rules"][0]["text"] == "春节前两周不上新"
        assert c.post("/api/rules/r1/delete", json={}).json() == {"rules": []}
        assert c.post("/api/rules/r9/delete", json={}).status_code == 404
