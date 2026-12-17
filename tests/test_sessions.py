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
    assert set(rows) == {"done", "half"}            # 示例不进列表
    assert (rows["done"]["status"], rows["done"]["can_continue"]) == ("success", True)
    assert rows["half"]["status"] == "interrupted"   # 没有结束标记，也没有在跑
    sample = manager.get("sample-strawberry")         # 但还能直接打开
    assert sample["sample"] and not sample["can_continue"]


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


# ----- 成本上限 -----

import asyncio as _asyncio
from datetime import date as _date

from xuanpin.config import load_settings as _load
from xuanpin.sessions import SAMPLE_DIR as _SAMPLE_DIR, SessionError as _SessionError, SessionManager as _Manager, Usage as _Usage


def _settings(tmp_path, **over):
    s = _load()
    return type(s)(**{**s.__dict__, "output_dir": tmp_path, "deepseek_api_key": "test", **over})


def test_usage_counts_per_day(tmp_path):
    day = [_date(2026, 12, 17)]
    u = _Usage(tmp_path / "usage.json", today=lambda: day[0])
    u.add(); u.add()
    assert u.count() == 2
    assert _Usage(tmp_path / "usage.json", today=lambda: day[0]).count() == 2    # 重启还在
    day[0] = _date(2026, 12, 18)
    assert u.count() == 0
    u.add()
    assert u.count() == 1


def test_daily_cap(tmp_path):
    m = _Manager(_settings(tmp_path, daily_runs=1))
    m._admit()
    with pytest.raises(_SessionError) as err:
        m._admit()
    assert err.value.status == 429 and "XUANPIN_DAILY_RUNS" in err.value.message


def test_running_cap(tmp_path):
    m = _Manager(_settings(tmp_path, max_running=1))

    class Busy:
        state = "running"
    m.live["a"] = Busy()
    with pytest.raises(_SessionError) as err:
        m._admit()
    assert err.value.status == 429 and m.usage.count() == 0   # 没开始就不记次数


def test_step_cap_stops_the_turn(tmp_path):
    from xuanpin.sessions import LiveSession

    async def go():
        m = _Manager(_settings(tmp_path, max_steps=20))
        live = LiveSession(m, "t1", tmp_path / "t1.jsonl")
        live.state = "running"
        live.write({"kind": "prompt", "text": "调研"})
        for i in range(21):
            live.write({"kind": "tool_use", "agent": "main", "id": f"c{i}", "name": "WebSearch", "input": {"query": f"q{i}"}})
        await _asyncio.sleep(0)
        types = [e["type"] for e in live.events]
        notice = [e for e in live.events if e["type"] == "notice"]
        live._fp.close()
        return types, notice

    types, notice = _asyncio.run(go())
    assert "stopping" in types and notice and "XUANPIN_MAX_STEPS" in notice[0]["text"]


# ----- 改名、删除 -----

def _one_session(tmp_path):
    traces = tmp_path / "traces"
    traces.mkdir(parents=True)
    path = traces / "20261217-090000-abc.jsonl"
    path.write_text(json.dumps({"t": "2026-12-17T09:00:00", "kind": "prompt", "text": "调研一下丹东 99 草莓"}, ensure_ascii=False) + "\n", encoding="utf-8")
    return _Manager(_settings(tmp_path)), path.stem


def test_rename_and_reset(tmp_path):
    m, sid = _one_session(tmp_path)
    m.rename(sid, "  丹东\n草莓  第二轮 ")
    row = m.list()[0] if not m.list()[0]["sample"] else next(r for r in m.list() if r["id"] == sid)
    assert row["title"] == "丹东 草莓 第二轮" and row["renamed"]
    assert _Manager(_settings(tmp_path)).titles.names[sid] == "丹东 草莓 第二轮"    # 重启还在
    m.rename(sid, "")
    row = next(r for r in m.list() if r["id"] == sid)
    assert row["title"] == "调研一下丹东 99 草莓" and not row["renamed"]


def test_delete_moves_to_trash(tmp_path):
    m, sid = _one_session(tmp_path)
    _asyncio.run(m.delete(sid))
    assert not (tmp_path / "traces" / f"{sid}.jsonl").exists()
    assert (tmp_path / "trash" / f"{sid}.jsonl").exists()
    assert all(r["id"] != sid for r in m.list())


def test_samples_are_read_only(tmp_path):
    m = _Manager(_settings(tmp_path))
    sample = next(f"sample-{p.stem}" for p in _SAMPLE_DIR.glob("*.jsonl"))
    with pytest.raises(_SessionError):
        m.rename(sample, "x")
    with pytest.raises(_SessionError):
        _asyncio.run(m.delete(sample))
    with pytest.raises(_SessionError) as err:
        m.rename("no-such-session", "x")
    assert err.value.status == 404
