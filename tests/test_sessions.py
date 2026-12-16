"""会话列表：示例只读、中断的会话、会话 id 的范围。"""

import json

import pytest
from claude_agent_sdk import ProcessError

from xuanpin import sessions
from xuanpin.config import load_settings


@pytest.fixture
def manager(tmp_path, monkeypatch):
    monkeypatch.setenv("XUANPIN_OUTPUT_DIR", str(tmp_path / "output"))
    monkeypatch.setattr(sessions, "SAMPLE_DIR", tmp_path / "samples")
    (tmp_path / "output/traces").mkdir(parents=True)
    (tmp_path / "samples").mkdir()

    def write(path, *kinds):
        base = {"prompt": {"text": "调研草莓"}, "system": {"subtype": "init", "data": {"session_id": "s1"}}, "result": {"is_error": False, "duration_ms": 1000}}
        path.write_text("".join(json.dumps({"t": f"2026-12-17T10:00:0{i}", "kind": k, **base[k]}) + "\n" for i, k in enumerate(kinds)))

    write(tmp_path / "output/traces/done.jsonl", "prompt", "system", "result")
    write(tmp_path / "output/traces/half.jsonl", "prompt", "system")
    write(tmp_path / "samples/strawberry.jsonl", "prompt", "system", "result")
    (tmp_path / "output/secret.jsonl").write_text("{}")
    return sessions.SessionManager(load_settings())


def test_list_and_status(manager):
    rows = {r["id"]: r for r in manager.list()}
    assert set(rows) == {"done", "half", "sample-strawberry"}
    assert (rows["done"]["status"], rows["done"]["can_continue"]) == ("success", True)
    assert rows["half"]["status"] == "interrupted"   # 没有结束标记，也没有在跑
    assert rows["sample-strawberry"]["sample"] and not rows["sample-strawberry"]["can_continue"]


def test_sample_cannot_be_continued(manager):
    with pytest.raises(sessions.SessionError) as err:
        manager.follow_up("sample-strawberry", "接着问")
    assert err.value.status == 409


@pytest.mark.parametrize("sid", ["../secret", "secret", "", "done.jsonl", "/etc/passwd"])
def test_only_listed_sessions_can_be_read(manager, sid):
    assert manager.get(sid) is None


def test_errors_are_explained():
    killed = ProcessError("Command failed with exit code 143", exit_code=143, stderr="Check stderr output for details")
    assert "服务被关掉" in sessions.explain(killed, [])
    other = ProcessError("Command failed with exit code 1", exit_code=1, stderr="Check stderr output for details")
    assert sessions.explain(other, ['[claude-code:unrecognized_model] {"model":"deepseek"}', "余额不足\n"]) \
        == "运行出错：Command failed with exit code 1 (exit code: 1)（余额不足）"
