"""每日时令提醒：规则出哪些提醒、设置写错怎么办、接口和定时。不联网（天气用假数据）。"""

import asyncio
import dataclasses
import json
from datetime import date

import pytest
from starlette.testclient import TestClient

from xuanpin.config import load_settings
from xuanpin.guard import Access
from xuanpin.patrol import Patrol, WatchlistError, load_watchlist, parse_at, remind, run_patrol
from xuanpin.products import Products, table
from xuanpin.season import parse_season, period_of
from xuanpin.server import create_app

TODAY = date(2026, 12, 17)

WATCHLIST = {
    "weather": [{"id": "a46", "name": "丹东99草莓", "place": "辽宁丹东东港", "lat": 39.87, "lon": 124.15, "cold_below": -15}],
    "events": [
        {"name": "元旦", "date": "2027-01-01", "lead_days": 21, "hint": "年前第一个节点"},
        {"name": "春节", "date": "2027-02-06", "lead_days": 60},
        {"name": "中秋", "date": "2027-09-15", "lead_days": 45},
    ],
}
NO_WEATHER = {**WATCHLIST, "weather": []}


def _settings(tmp_path, watchlist=WATCHLIST, at="off"):
    path = tmp_path / "watchlist.json"
    path.write_text(json.dumps(watchlist, ensure_ascii=False), encoding="utf-8")
    return dataclasses.replace(load_settings(), output_dir=tmp_path / "out", watchlist=path, patrol_at=at)


def _rows(tmp_path, *items):
    """(编号, 名字, 大类, 上市期, 接档) → 选品表的几行。"""
    rows = [{"id": i, "name": name, "category": "水果", "group": group, "variety": name, "origin": "某地", "taste": {"ratio": 25}, "points": "", "risk": "",
             "relay": relay, "notes": [], "source": "测试", "imported": False, "season": {"text": text, "forced": False, **parse_season(text)}}
            for i, name, group, text, relay in items]
    seed, evidence = tmp_path / "seed.json", tmp_path / "evidence.json"
    seed.write_text(json.dumps({"rows": rows}, ensure_ascii=False), encoding="utf-8")
    known = {"geo": [{"status": "yes", "name": "丹东草莓"}], "panda": [{"status": "yes", "name": "玖玖农场丹东草莓"}]}
    evidence.write_text(json.dumps({r["id"]: known for r in rows}, ensure_ascii=False), encoding="utf-8")
    return table(Products(tmp_path / "out", seed, evidence), period_of(TODAY), TODAY)


def test_rules(tmp_path):
    rows = _rows(tmp_path,
                 ("a46", "丹东99草莓", "浆果类", "12月–次年3月", ""), ("k1", "云南蓝莓", "浆果类", "11月–次年5月（主销12–次年3月）", ""),
                 ("c1", "涌泉蜜桔", "柑橘类", "10月下旬–12月", "1月由赣南脐橙接"), ("c2", "黄岩蜜桔", "柑橘类", "10月中–12月", ""),
                 ("c3", "赣南脐橙", "柑橘类", "11月–次年1月", ""), ("c4", "武鸣沃柑", "柑橘类", "12月下旬–次年4月", ""),
                 ("t1", "大连大樱桃", "核果类", "5–7月", ""), ("y1", "越南金枕", "热带水果", "全年", ""))
    spots, events, problems = load_watchlist(_settings(tmp_path).watchlist)
    assert problems == []
    cold = {"daily": [{"date": "2026-12-20", "t_max": -8, "t_min": -19, "rain_mm": 0}, {"date": "2026-12-21", "t_max": -5, "t_min": -12, "rain_mm": 1}]}
    out = remind(rows, spots, events, TODAY, {"a46": cold})
    found = {r["id"]: r for r in out}
    assert set(found) == {"weather:丹东99草莓", "ending:柑橘类", "holiday:元旦", "holiday:春节", "fresh:all", "best:all", "coming:柑橘类"}
    assert "12 月 20 日最低 -19℃，共 1 天在 -15℃以下" in found["weather:丹东99草莓"]["body"]
    ending = found["ending:柑橘类"]                       # 同一大类的并成一条，带上谁能接
    assert ending["title"] == "柑橘类有 2 个 14 天后下市" and "赣南脐橙（到 1 月 31 日）" in ending["body"] and "武鸣沃柑（12 月 21 日上市）" in ending["body"]
    assert ending["evidence"] == ["选品部写的接档：涌泉蜜桔，1月由赣南脐橙接"] and [r["id"] for r in ending["rows"]][:2] == ["c1", "c2"]
    assert found["coming:柑橘类"]["title"] == "武鸣沃柑 4 天后上市" and "丹东99草莓" in found["fresh:all"]["body"]
    assert found["best:all"]["title"].endswith("云南蓝莓")
    # 元旦那天当季的才列：蜜桔 12 月 31 日就下市了，樱桃没到季，全年有货的不算时令
    assert all(n in found["holiday:元旦"]["body"] for n in ("丹东99草莓", "赣南脐橙", "武鸣沃柑"))
    assert not any(n in found["holiday:元旦"]["body"] for n in ("蜜桔", "樱桃", "金枕"))
    assert (found["holiday:元旦"]["tone"], found["holiday:春节"]["tone"]) == ("warn", "info")
    assert all(r["action"]["prompt"] for r in out)
    assert [r["tone"] for r in out] == sorted((r["tone"] for r in out), key=["warn", "good", "info"].index)      # 要紧的排前面


def test_watchlist_mistakes(tmp_path):
    bad = {"weather": [{"name": "没编号"}, {"id": "a1", "name": "甲", "lat": 30, "cold_below": 0}, {"id": "a2", "name": "乙", "lat": 30, "lon": 120},
                       {"id": "a3", "name": "丙", "lat": "北纬30", "lon": 120, "cold_below": 0}, {"id": "a46", "lat": 39.8, "lon": 124.1, "rain_above": 10}],
           "events": [{"name": "春节", "date": "2027-2-6"}]}
    spots, events, problems = load_watchlist(_settings(tmp_path, bad).watchlist)
    assert [s.id for s in spots] == ["a46"] and events == []
    text = "\n".join(problems)
    for expect in ("第 1 个产区没有 id", "甲：要写产区坐标", "乙：cold_below", "丙 的 lat 要写数字", "2027-02-06 这样"):
        assert expect in text
    with pytest.raises(WatchlistError, match="找不到"):
        load_watchlist(tmp_path / "nope.json")
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")
    with pytest.raises(WatchlistError, match="读不了"):
        load_watchlist(tmp_path / "broken.json")


def test_weather_failure_keeps_going(tmp_path):
    async def down(**kwargs):
        raise TimeoutError("连不上")
    lost = {**WATCHLIST, "weather": [*WATCHLIST["weather"], {"id": "没有这行", "place": "某地", "lat": 1, "lon": 1, "cold_below": 0}]}
    result = asyncio.run(run_patrol(_settings(tmp_path, lost), TODAY, fetch=down))
    assert result["weather_checked"] == 0 and any("没有这行" in p for p in result["problems"]) and any("丹东99草莓的产区天气没查到" in p for p in result["problems"])
    assert result["watched"] >= 120 and any(r["kind"] == "ending" for r in result["reminders"])
    assert json.loads((tmp_path / "out" / "patrol" / "2026-12-17.json").read_text())["date"] == "2026-12-17"


def test_shipped_settings_match_the_table():
    """仓库里的天气设置，编号和名字都要对得上选品表。"""
    spots, events, problems = load_watchlist(load_settings().watchlist)
    assert problems == [] and len(events) >= 9
    rows = {r["id"]: r for r in Products(load_settings().output_dir).rows()}
    for raw in json.loads(load_settings().watchlist.read_text(encoding="utf-8"))["weather"]:
        assert rows[raw["id"]]["name"] == raw["name"]


def test_parse_at():
    assert parse_at("08:00") == (8, 0) and parse_at("7:30") == (7, 30)
    assert parse_at("off") is None and parse_at("") is None
    assert parse_at("25:00") == (8, 0)


def test_patrol_api(tmp_path):
    with TestClient(create_app(_settings(tmp_path, NO_WEATHER), Access()), base_url="http://127.0.0.1:8765") as c:
        first = c.get("/api/patrol").json()
        assert first == {"patrol": None, "at": None, "running": False, "error": None}
        ran = c.post("/api/patrol/run", json={}).json()
        assert ran["patrol"]["watched"] >= 120 and ran["patrol"]["reminders"]
        assert c.get("/api/patrol").json()["patrol"]["ran_at"] == ran["patrol"]["ran_at"]
        assert c.post("/api/patrol/run", json={}, headers={"Origin": "https://evil.example"}).status_code == 403


def test_schedule_catches_up(tmp_path):
    settings = _settings(tmp_path, NO_WEATHER, at="00:00")

    async def scenario():
        watcher = Patrol(settings)
        watcher.start()
        for _ in range(100):           # 今天还没跑过：一启动就补跑
            if watcher.latest():
                break
            await asyncio.sleep(0.02)
        await watcher.stop()
        return watcher.latest()

    assert asyncio.run(scenario())["date"] == date.today().isoformat()
