"""每日时令提醒：按选品表算上下市、最佳赏味、节日和产区天气，每天早上跑一次，不用模型。

照 AgentLand 的 life.mjs：要不要提醒由确定的规则（日期和阈值）决定，不让模型决定；
每条提醒带一句「深入调研」的问题，需要判断的时候再交给 agent。

- 上市期就是选品表里的那一栏，表里多一行、改一行，提醒跟着变。同一大类的并成一条，不然一天几十条没人看。
- config/watchlist.json 只写表里没有的两样：要盯天气的产区（坐标、多冷多大雨算风险）和节日表。
- 结果存 output/patrol/<日期>.json，页面显示最新一份。
- 服务开着时每天 XUANPIN_PATROL_AT（默认 08:00）跑一次；开机时今天还没跑过就补跑。设成 off 就只能手动跑。
- 命令行：uv run python -m xuanpin.patrol [--date 2027-01-20]
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import re
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from .config import Settings, load_settings
from .products import Products, season_at, table
from .season import COMING_DAYS, ENDING_DAYS, Season, cn, period_of
from .tools.weather import weather_outlook

FRESH_DAYS = 21        # 上市几天内算「刚上市」，提醒返场
NEXT_UP_DAYS = 30      # 找接档的：同类里还能卖一阵的，或者这么多天内要上市的
HOLIDAY_URGENT = 21    # 节日前几天算紧急
GIFT_SCORE = 4         # 节日提醒里只提满足这么多条以上的
WEATHER_DAYS = 10      # 看未来几天的天气
NAMES = 6              # 一条提醒里最多点几个名字
NEXT_NAMES = 4         # 能接档的最多点几个
TONES = {"warn": 0, "good": 1, "info": 2}


class WatchlistError(Exception):
    pass


@dataclass(frozen=True)
class Spot:
    """要盯天气的产区，id 是选品表里的哪一行。"""
    id: str
    place: str
    lat: float
    lon: float
    cold_below: float | None = None
    rain_above: float | None = None
    heat_above: float | None = None
    note: str = ""


@dataclass(frozen=True)
class Event:
    name: str
    day: date
    lead_days: int
    hint: str = ""


# ---------- 读设置 ----------

def _num(value: Any, where: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WatchlistError(f"{where} 要写数字，现在是「{value}」。")
    return float(value)


def _spot(raw: Any, index: int) -> Spot:
    if not isinstance(raw, dict) or not str(raw.get("id") or "").strip():
        raise WatchlistError(f"第 {index} 个产区没有 id（选品表里那一行的编号）。")
    name = str(raw.get("name") or raw["id"])
    lat, lon, cold, rain, heat = (_num(raw.get(k), f"{name} 的 {k}") for k in ("lat", "lon", "cold_below", "rain_above", "heat_above"))
    if lat is None or lon is None:
        raise WatchlistError(f"{name}：要写产区坐标 lat 和 lon。")
    if cold is rain is heat is None:
        raise WatchlistError(f"{name}：cold_below、rain_above、heat_above 至少写一个，不然没什么可盯的。")
    return Spot(str(raw["id"]).strip(), str(raw.get("place") or "").strip(), lat, lon, cold, rain, heat, str(raw.get("note") or "").strip())


def _event(raw: Any, index: int) -> Event:
    if not isinstance(raw, dict) or not str(raw.get("name") or "").strip():
        raise WatchlistError(f"第 {index} 个节日没有 name。")
    name = str(raw["name"]).strip()
    try:
        day = date.fromisoformat(str(raw.get("date") or ""))
    except ValueError:
        raise WatchlistError(f"节日「{name}」的 date 要写成 2027-02-06 这样。") from None
    lead = raw.get("lead_days", 21)
    if isinstance(lead, bool) or not isinstance(lead, int) or not 0 <= lead <= 120:
        raise WatchlistError(f"节日「{name}」的 lead_days 要写 0～120 的整数。")
    return Event(name=name, day=day, lead_days=lead, hint=str(raw.get("hint") or "").strip())


def load_watchlist(path: Path) -> tuple[list[Spot], list[Event], list[str]]:
    """整个文件读不了就报错；单独一项写错就跳过它，记一条问题。"""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise WatchlistError(f"找不到提醒设置 {path}。") from None
    except (OSError, ValueError) as exc:
        raise WatchlistError(f"提醒设置 {path.name} 读不了：{exc}") from None
    if not isinstance(raw, dict):
        raise WatchlistError(f"提醒设置 {path.name} 最外层要是 {{\"weather\": [...], \"events\": [...]}}。")
    problems: list[str] = []

    def read(key: str, parse: Callable[[Any, int], Any], title: str) -> list[Any]:
        out = []
        for i, entry in enumerate(raw.get(key) or [], 1):
            try:
                out.append(parse(entry, i))
            except WatchlistError as exc:
                problems.append(f"{title}里有一项没读进来：{exc}")
        return out

    return read("weather", _spot, "天气设置"), read("events", _event, "节日表"), problems


# ---------- 规则 ----------

def _reminder(kind: str, key: str, tone: str, title: str, body: str, prompt: str, rows: list[dict[str, Any]], *,
              days: int = 0, evidence: list[str] | None = None) -> dict[str, Any]:
    return {
        "id": f"{kind}:{key}", "kind": kind, "tone": tone, "title": title, "body": body, "days": days,
        "rows": [{"id": r["id"], "name": r["name"]} for r in rows[:NAMES]], "evidence": [e for e in evidence or [] if e],
        "action": {"label": "深入调研", "prompt": prompt},
    }


def _names(rows: list[dict[str, Any]], say: Callable[[dict[str, Any]], str] | None = None, most: int = NAMES) -> str:
    """「赣南脐橙（到 1 月 31 日）、……等 9 个」。agent 填的、还没人核对的标出来。"""
    out = []
    for r in rows[:most]:
        notes = [x for x in (say(r) if say else "", "" if r["confirmed"] else "待核对") if x]
        out.append(r["name"] + (f"（{'，'.join(notes)}）" if notes else ""))
    return "、".join(out) + (f"等 {len(rows)} 个" if len(rows) > most else "")


def _plain(rows: list[dict[str, Any]]) -> str:
    return "、".join(r["name"] for r in rows[:NAMES])


def _by_group(rows: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault(r["group"] or r["variety"], []).append(r)
    return groups


def _weather_flags(spot: Spot, outlook: dict[str, Any]) -> tuple[list[str], list[str]]:
    """返回（风险种类，具体说明）。"""
    days = [r for r in outlook.get("daily") or [] if r.get("t_min") is not None]
    kinds, facts = [], []
    for kind, limit, value, worst, unit, side in (
            ("寒潮", spot.cold_below, lambda r: -r["t_min"], "最低 {:.0f}℃", "℃", "以下"),
            ("强降水", spot.rain_above, lambda r: r.get("rain_mm") or 0, "降水 {:.0f} 毫米", " 毫米", "以上"),
            ("高温", spot.heat_above, lambda r: r["t_max"], "最高 {:.0f}℃", "℃", "以上")):
        if limit is None:
            continue
        sign = -1 if kind == "寒潮" else 1
        bad = [r for r in days if value(r) >= sign * limit]
        if bad:
            top = max(bad, key=value)
            kinds.append(kind)
            facts.append(f"{cn(date.fromisoformat(top['date']))}{worst.format(sign * value(top))}，共 {len(bad)} 天在 {limit:g}{unit}{side}")
    return kinds, facts


def remind(rows: list[dict[str, Any]], spots: list[Spot], events: list[Event], today: date,
           weather: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """按规则出提醒。rows 是选品表（满足条数多的在前），weather：行编号 → weather_outlook 的结果。"""
    out: list[dict[str, Any]] = []
    seasons: dict[str, Season] = {r["id"]: s for r in rows if (s := season_at(r, today))}
    live = [r for r in rows if r["id"] in seasons]
    left = {i: (s.end - today).days for i, s in seasons.items()}
    until = {i: (s.start - today).days for i, s in seasons.items()}

    def ends(r: dict[str, Any]) -> str:
        return f"到 {cn(seasons[r['id']].end)}"

    def starts(r: dict[str, Any]) -> str:
        return f"{cn(seasons[r['id']].start)}上市"

    def best_until(r: dict[str, Any]) -> str:
        peak = seasons[r["id"]].peak
        return f"最佳期到 {cn(peak[1])}" if peak else ""

    for group, going in _by_group([r for r in live if seasons[r["id"]].on and left[r["id"]] <= ENDING_DAYS]).items():
        going.sort(key=lambda r: left[r["id"]])
        days = left[going[0]["id"]]
        same = [r for r in live if r["group"] == group and r not in going]
        stay = [r for r in same if seasons[r["id"]].on]
        soon = [r for r in same if not seasons[r["id"]].on and until[r["id"]] <= NEXT_UP_DAYS]
        stay.sort(key=lambda r: -left[r["id"]] if r["score"] >= GIFT_SCORE else 0)          # 满足条数多的里面，能卖得久的在前
        say = "，".join(x for x in (f"还在季的有{_names(stay, ends, NEXT_NAMES)}" if stay else "", f"马上上市的有{_names(soon, starts, NEXT_NAMES)}" if soon else "") if x)
        out.append(_reminder(
            "ending", group, "warn", (f"{going[0]['name']}" if len(going) == 1 else f"{group}有 {len(going)} 个") + (f" {days} 天后下市" if days else "今天下市"),
            f"{_names(going, ends)}。控制进货量，把库存卖完。" + (f"同类能接上的：{say}。" if say else f"表里没有能接上的{group}，可以让 agent 找一找。"),
            f"{_plain(going)}快下市了。从选品表里找能接档的，排出先后：每个什么时候上、有什么背书、口味跟原来的差在哪。", going + stay + soon,
            days=days, evidence=[f"选品部写的接档：{r['name']}，{r['relay']}" for r in going if r["relay"]]))

    for group, near in _by_group([r for r in live if not seasons[r["id"]].on and until[r["id"]] <= COMING_DAYS]).items():
        near.sort(key=lambda r: until[r["id"]])
        days = until[near[0]["id"]]
        out.append(_reminder(
            "coming", group, "info", (f"{near[0]['name']}" if len(near) == 1 else f"{group}有 {len(near)} 个快上市，最早的") + f" {days} 天后上市",
            f"{_names(near, starts)}。去年卖过的先联系老供应商，把返场排上；没卖过的先要样品。",
            f"{_plain(near)}快上市了。查一下今年什么时候开园、产量和品质怎么样，再把没查的背书补进选品表。", near, days=days))

    fresh = [r for r in live if seasons[r["id"]].on and -until[r["id"]] <= FRESH_DAYS]
    if fresh:
        out.append(_reminder(
            "fresh", "all", "good", f"刚上市 {len(fresh)} 个，可以安排返场" if len(fresh) > 1 else f"{fresh[0]['name']}刚上市，可以安排返场",
            f"{_names(fresh, starts)}。去年卖过的可以返场，没卖过的先试吃。",
            f"{_plain(fresh)}刚上市。查一下今年的品质和真实口碑，江浙沪的人爱不爱吃，哪几个值得先要样品。", fresh))

    best = [r for r in live if seasons[r["id"]].peaking and left[r["id"]] > ENDING_DAYS and r not in fresh]
    if best:
        out.append(_reminder(
            "best", "all", "good", f"正是最好吃的时候：{_names(best[:3])}" + (f" 等 {len(best)} 个" if len(best) > 3 else ""),
            f"{_names(best, best_until)}。适合主推，也适合搭成一组。",
            f"从正在最佳赏味期的{_plain(best)}里搭一组 4～6 个的组合，说说每个为什么选、有什么背书可以讲、后面谁来接档。", best))

    for spot in spots:
        outlook, row = (weather or {}).get(spot.id), next((r for r in live if r["id"] == spot.id), None)
        if not row or not outlook or "error" in outlook:
            continue
        kinds, facts = _weather_flags(spot, outlook)
        if kinds:
            risk = "、".join(kinds)
            out.append(_reminder(
                "weather", row["name"], "warn", f"{row['name']}：产区{risk}",
                f"{spot.place}未来 {len(outlook['daily'])} 天：{'；'.join(facts)}。采摘和发货可能停一两天，在途和下周的订单要留意。",
                f"{spot.place}未来几天有{risk}，查一下对{row['name']}的采摘、到货有什么影响，要不要提前备货。", [row],
                evidence=[f"Open-Meteo 预报（北纬 {spot.lat:g}°、东经 {spot.lon:g}°）", spot.note]))

    for ev in events:
        n = (ev.day - today).days
        if not 0 <= n <= ev.lead_days:
            continue
        gifts = []
        for r in rows:            # 按节日那天算：当季的才算，满足条数也按那天的
            s = season_at(r, ev.day)
            if s and s.covers(ev.day) and not r["season"].get("forced"):
                score = r["score"] + (r["checks"]["season"]["status"] != "yes")
                if score >= GIFT_SCORE:
                    gifts.append((score, r))
        gifts = [r for _, r in sorted(gifts, key=lambda g: -g[0])]
        out.append(_reminder(
            "holiday", ev.name, "warn" if n <= HOLIDAY_URGENT else "info", f"{ev.name}还有 {n} 天" if n else f"今天{ev.name}",
            f"{cn(ev.day)}。{ev.hint + '。' if ev.hint else ''}"
            + (f"那天当季、满足 {GIFT_SCORE} 条以上的：{_names(gifts)}。" if gifts else f"表里没有那天当季、又满足 {GIFT_SCORE} 条以上的。"),
            f"{ev.name}（{cn(ev.day)}）快到了。从选品表里配 2～3 套礼盒，每套 3～4 个：为什么这么搭、每个有什么背书可以讲、到货有什么风险。",
            gifts, days=n))
    return sorted(out, key=lambda r: (TONES[r["tone"]], r["days"]))


# ---------- 跑一次 ----------

Fetch = Callable[..., Awaitable[dict[str, Any]]]


def patrol_dir(settings: Settings) -> Path:
    return settings.output_dir / "patrol"


async def run_patrol(settings: Settings, today: date | None = None, fetch: Fetch | None = None) -> dict[str, Any]:
    began = time.monotonic()
    fetch = fetch or weather_outlook
    today = today or date.today()
    spots, events, problems = load_watchlist(settings.watchlist)
    rows = table(Products(settings.output_dir), period_of(today), today)
    named = {r["id"]: r for r in rows}
    problems += [f"天气设置里的 {s.id}（{s.place}）在选品表里找不到。" for s in spots if s.id not in named]

    def due(spot: Spot) -> bool:       # 在季或者快上市的才查
        season = season_at(named[spot.id], today) if spot.id in named else None
        return bool(season and (season.on or (season.start - today).days <= COMING_DAYS))

    gate = asyncio.Semaphore(4)

    async def one(spot: Spot) -> tuple[str, dict[str, Any]]:
        async with gate:
            try:
                return spot.id, await asyncio.wait_for(fetch(place=spot.place, latitude=spot.lat, longitude=spot.lon, days=WEATHER_DAYS), 40)
            except Exception as exc:   # 天气查不到不影响其他规则
                return spot.id, {"error": f"{type(exc).__name__} {exc}".strip()}

    weather = dict(await asyncio.gather(*(one(s) for s in spots if due(s))))
    problems += [f"{named[i]['name']}的产区天气没查到：{w['error']}" for i, w in weather.items() if "error" in w]
    result = {
        "date": today.isoformat(),
        "ran_at": datetime.now().isoformat(timespec="seconds"),
        "took_ms": round((time.monotonic() - began) * 1000),
        "watched": len(rows),
        "weather_checked": sum(1 for w in weather.values() if "error" not in w),
        "reminders": remind(rows, spots, events, today, weather),
        "problems": problems,
    }
    folder = patrol_dir(settings)
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f".{today.isoformat()}.tmp"
    tmp.write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(folder / f"{today.isoformat()}.json")
    return result


def latest(settings: Settings) -> dict[str, Any] | None:
    for path in sorted(patrol_dir(settings).glob("*.json"), reverse=True):
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
    return None


def parse_at(text: str) -> tuple[int, int] | None:
    """「08:00」→ (8, 0)；off、空 → None。写错了按 08:00。"""
    text = (text or "").strip().lower()
    if text in ("", "off", "no", "false", "0"):
        return None
    found = re.fullmatch(r"(\d{1,2}):(\d{2})", text)
    if found and int(found[1]) < 24 and int(found[2]) < 60:
        return int(found[1]), int(found[2])
    print(f"[配置] XUANPIN_PATROL_AT={text} 不是 时:分（如 08:00）或 off，按 08:00 处理")
    return 8, 0


class Patrol:
    """服务里的提醒：定时跑、手动跑，同一时间只跑一个。"""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.at = parse_at(settings.patrol_at)
        self.lock = asyncio.Lock()
        self.task: asyncio.Task | None = None
        self.error = ""

    def info(self) -> dict[str, Any]:
        return {"at": f"{self.at[0]:02d}:{self.at[1]:02d}" if self.at else None,
                "running": self.lock.locked(), "error": self.error or None}

    def latest(self) -> dict[str, Any] | None:
        return latest(self.settings)

    async def run(self, today: date | None = None) -> dict[str, Any] | None:
        if self.lock.locked():            # 已经在跑：等它跑完，用它的结果
            async with self.lock:
                return self.latest()
        async with self.lock:
            try:
                result = await run_patrol(self.settings, today)
            except Exception as exc:
                self.error = str(exc)
                raise
            self.error = ""
            return result

    def start(self) -> None:
        if self.at and self.task is None:
            self.task = asyncio.create_task(self._loop())

    async def stop(self) -> None:
        if self.task:
            self.task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self.task
            self.task = None

    async def _loop(self) -> None:
        hour, minute = self.at or (8, 0)
        while True:
            now = datetime.now()
            due = now.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if now >= due and not (patrol_dir(self.settings) / f"{now.date().isoformat()}.json").exists():
                try:
                    await self.run()
                    print(f"[提醒] {datetime.now():%H:%M} 跑完")
                except Exception as exc:
                    print(f"[提醒] 失败：{exc}")
                due += timedelta(days=1)
            elif now >= due:
                due += timedelta(days=1)
            # 最多睡 15 分钟再看一眼：电脑睡眠醒来后不会错过
            await asyncio.sleep(min(max((due - datetime.now()).total_seconds(), 5), 900))


def main() -> None:
    parser = argparse.ArgumentParser(description="算一次时令提醒，打印出来，结果存到 output/patrol/")
    parser.add_argument("--date", help="按哪天算，如 2027-01-20；默认今天")
    args = parser.parse_args()
    today = date.fromisoformat(args.date) if args.date else None
    try:
        result = asyncio.run(run_patrol(load_settings(), today))
    except WatchlistError as exc:
        raise SystemExit(str(exc)) from None
    mark = {"warn": "!", "good": "✓", "info": "·"}
    print(f"{result['date']}：看了选品表 {result['watched']} 行，查了 {result['weather_checked']} 个产区的天气，"
          f"{len(result['reminders'])} 条提醒，用时 {result['took_ms'] / 1000:.1f} 秒\n")
    for r in result["reminders"]:
        print(f" {mark[r['tone']]} {r['title']}\n   {r['body']}")
    for p in result["problems"]:
        print(f"\n 问题：{p}")


if __name__ == "__main__":
    main()
