"""每日时令巡检：窗口怎么算、规则出哪些提醒、清单写错怎么办、接口和定时。不联网（天气用假数据）。"""

import asyncio
import dataclasses
import json
from datetime import date

import pytest
from starlette.testclient import TestClient

from xuanpin.config import load_settings
from xuanpin.guard import Access
from xuanpin.patrol import Patrol, WatchlistError, load_watchlist, parse_at, remind, run_patrol, season_of
from xuanpin.server import create_app

TODAY = date(2026, 12, 17)

WATCHLIST = {
    "items": [
        {"name": "丹东 99 草莓", "category": "水果", "origin": "辽宁丹东东港", "lat": 39.87, "lon": 124.15,
         "start": "11-25", "peak": ["12-15", "03-31"], "end": "05-15", "sold_before": True, "gift": True,
         "risks": {"cold_below": -15}, "source": "品类卡"},
        {"name": "云南蓝莓", "category": "水果", "origin": "云南澄江", "start": "11-10", "peak": ["01-01", "03-31"],
         "end": "05-10", "gift": True},
        {"name": "武鸣沃柑", "category": "水果", "origin": "广西武鸣", "start": "12-25", "end": "04-30", "sold_before": True},
        {"name": "阳澄湖大闸蟹", "category": "水产", "origin": "苏州阳澄湖", "start": "09-28", "peak": ["10-20", "11-30"],
         "end": "12-31", "gift": True},
        {"name": "烟台大樱桃", "category": "水果", "origin": "山东烟台", "start": "05-10", "end": "06-30"},
    ],
    "events": [
        {"name": "元旦", "date": "2027-01-01", "lead_days": 21, "hint": "年前第一个节点"},
        {"name": "春节", "date": "2027-02-06", "lead_days": 60},
        {"name": "中秋", "date": "2027-09-15", "lead_days": 45},
    ],
}


def _settings(tmp_path, watchlist=WATCHLIST, at="off"):
    path = tmp_path / "watchlist.json"
    path.write_text(json.dumps(watchlist, ensure_ascii=False), encoding="utf-8")
    return dataclasses.replace(load_settings(), output_dir=tmp_path / "out", watchlist=path, patrol_at=at)


def _items(tmp_path):
    items, events, problems = load_watchlist(_settings(tmp_path).watchlist)
    assert problems == []
    return items, events


def test_season_across_new_year(tmp_path):
    berry = _items(tmp_path)[0][0]
    s = season_of(berry, TODAY)
    assert (s.on, s.start, s.end, s.peaking) == (True, date(2026, 11, 25), date(2027, 5, 15), True)
    assert season_of(berry, date(2027, 1, 20)).start == date(2026, 11, 25)      # 跨年还是同一季
    summer = season_of(berry, date(2027, 6, 1))
    assert (summer.on, summer.start, summer.status()) == (False, date(2027, 11, 25), (("off", "11 月 25 日上市")))
    crab = _items(tmp_path)[0][3]
    assert season_of(crab, TODAY).status() == ("ending", "14 天后下市")


def test_rules(tmp_path):
    items, events = _items(tmp_path)
    cold = {"daily": [{"date": "2026-12-20", "t_max": -8, "t_min": -19, "rain_mm": 0},
                      {"date": "2026-12-21", "t_max": -5, "t_min": -12, "rain_mm": 1}]}
    found = {r["id"]: r for r in remind(items, events, TODAY, {"丹东 99 草莓": cold})}
    assert set(found) == {"weather:丹东 99 草莓", "ending:阳澄湖大闸蟹", "holiday:元旦", "back:丹东 99 草莓",
                          "coming:武鸣沃柑", "peak_soon:云南蓝莓", "holiday:春节", "peak:正在盛产：丹东 99 草莓"}
    assert "12 月 20 日最低 -19℃" in found["weather:丹东 99 草莓"]["body"]
    assert "没有能接档的水产" in found["ending:阳澄湖大闸蟹"]["body"]
    assert found["coming:武鸣沃柑"]["title"] == "武鸣沃柑 8 天后上市"
    assert found["peak_soon:云南蓝莓"]["title"] == "云南蓝莓 15 天后进入盛产"
    # 元旦那天在季、适合做礼盒的：草莓、蓝莓；大闸蟹 12 月 31 日就下市了
    assert "丹东 99 草莓（盛产）、云南蓝莓（盛产）" in found["holiday:元旦"]["body"]
    assert "大闸蟹" not in found["holiday:元旦"]["body"]
    assert (found["holiday:元旦"]["tone"], found["holiday:春节"]["tone"]) == ("warn", "info")
    assert all(r["action"]["prompt"] for r in found.values())
    tones = [r["tone"] for r in remind(items, events, TODAY, {"丹东 99 草莓": cold})]
    assert tones == sorted(tones, key=["warn", "good", "info"].index)                   # 要紧的排前面


def test_watchlist_mistakes(tmp_path):
    bad = {"items": [{"name": "甲", "start": "13-01", "end": "02-01"}, {"start": "01-01", "end": "02-01"},
                     {"name": "乙", "start": "01-01", "end": "03-01", "lat": 30},
                     {"name": "丙", "start": "01-01", "end": "03-01"}, {"name": "丙", "start": "02-01", "end": "04-01"}],
           "events": [{"name": "春节", "date": "2027-2-6"}]}
    items, events, problems = load_watchlist(_settings(tmp_path, bad).watchlist)
    assert [it.name for it in items] == ["丙"] and events == []
    text = "\n".join(problems)
    for expect in ("没有 13 月", "第 2 个品没有 name", "lat 和 lon 要一起写", "「丙」写了不止一次", "2027-02-06 这样"):
        assert expect in text
    with pytest.raises(WatchlistError, match="找不到"):
        load_watchlist(tmp_path / "nope.json")
    (tmp_path / "broken.json").write_text("{", encoding="utf-8")
    with pytest.raises(WatchlistError, match="读不了"):
        load_watchlist(tmp_path / "broken.json")


def test_weather_failure_keeps_going(tmp_path):
    async def down(**kwargs):
        raise TimeoutError("连不上")
    result = asyncio.run(run_patrol(_settings(tmp_path), TODAY, fetch=down))
    assert result["weather_checked"] == 0 and "丹东 99 草莓的产区天气没查到" in result["problems"][0]
    assert any(r["kind"] == "ending" for r in result["reminders"])
    assert json.loads((tmp_path / "out" / "patrol" / "2026-12-17.json").read_text())["date"] == "2026-12-17"
    rows = {r["name"]: r for r in result["items"]}
    assert rows["丹东 99 草莓"]["weather"] == "没查到" and rows["烟台大樱桃"]["status"] == "off"


def test_parse_at():
    assert parse_at("08:00") == (8, 0) and parse_at("7:30") == (7, 30)
    assert parse_at("off") is None and parse_at("") is None
    assert parse_at("25:00") == (8, 0)


def test_patrol_api(tmp_path):
    no_weather = {**WATCHLIST, "items": [{k: v for k, v in it.items() if k not in ("lat", "lon")} for it in WATCHLIST["items"]]}
    with TestClient(create_app(_settings(tmp_path, no_weather), Access()), base_url="http://127.0.0.1:8765") as c:
        first = c.get("/api/patrol").json()
        assert first == {"patrol": None, "at": None, "running": False, "error": None}
        ran = c.post("/api/patrol/run", json={}).json()
        assert ran["patrol"]["watched"] == 5 and ran["patrol"]["reminders"]
        assert c.get("/api/patrol").json()["patrol"]["ran_at"] == ran["patrol"]["ran_at"]
        assert c.post("/api/patrol/run", json={}, headers={"Origin": "https://evil.example"}).status_code == 403


def test_schedule_catches_up(tmp_path):
    no_weather = {**WATCHLIST, "items": [{k: v for k, v in it.items() if k not in ("lat", "lon")} for it in WATCHLIST["items"]]}
    settings = _settings(tmp_path, no_weather, at="00:00")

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
