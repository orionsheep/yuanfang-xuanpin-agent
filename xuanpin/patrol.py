"""每日时令巡检：按清单算上下市、返场、盛产、节日和产区天气，每天早上跑一次，不用模型。

照 AgentLand 的 life.mjs：要不要提醒由确定的规则（日期和阈值）决定，不让模型决定；
每条提醒带一句「深入调研」的问题，需要判断的时候再交给 agent。

- 清单在 config/watchlist.json：品名、产区坐标、上市/盛产/下市日期（MM-DD）、卖没卖过、天气阈值，还有节日表。
- 结果存 output/patrol/<日期>.json，页面欢迎页显示最新一份。
- 服务开着时每天 XUANPIN_PATROL_AT（默认 08:00）跑一次；开机时今天还没跑过就补跑。设成 off 就只能手动跑。
- 命令行：uv run python -m xuanpin.patrol [--date 2027-01-20]
"""

from __future__ import annotations

import argparse
import asyncio
import calendar
import contextlib
import json
import re
import time
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Awaitable, Callable

from .config import Settings, load_settings
from .tools.weather import weather_outlook

COMING_DAYS = 21       # 上市前几天开始提醒
BACK_DAYS = 30         # 卖过的品上市后几天内提醒返场
PEAK_SOON_DAYS = 21    # 进入盛产前几天提醒
ENDING_DAYS = 14       # 下市前几天提醒
NEXT_UP_DAYS = 30      # 找接档的品：同类里在售的，或者这么多天内要上市的
HOLIDAY_URGENT = 21    # 节日前几天算紧急
WEATHER_DAYS = 10      # 看未来几天的天气
TONES = {"warn": 0, "good": 1, "info": 2}


class WatchlistError(Exception):
    pass


@dataclass(frozen=True)
class Item:
    name: str
    category: str
    origin: str
    start: tuple[int, int]
    end: tuple[int, int]
    peak: tuple[tuple[int, int], tuple[int, int]] | None = None
    sold_before: bool = False
    gift: bool = False
    lat: float | None = None
    lon: float | None = None
    cold_below: float | None = None
    rain_above: float | None = None
    heat_above: float | None = None
    source: str = ""
    note: str = ""

    @property
    def watches_weather(self) -> bool:
        return self.lat is not None and self.lon is not None and any(
            v is not None for v in (self.cold_below, self.rain_above, self.heat_above))


@dataclass(frozen=True)
class Event:
    name: str
    day: date
    lead_days: int
    hint: str = ""


# ---------- 读清单 ----------

def _md(text: Any, where: str) -> tuple[int, int]:
    found = re.fullmatch(r"\s*(\d{1,2})-(\d{1,2})\s*", str(text or ""))
    if not found:
        raise WatchlistError(f"{where}：日期要写成 月-日，比如 11-25，现在是「{text}」。")
    month, day = int(found[1]), int(found[2])
    if not (1 <= month <= 12 and 1 <= day <= calendar.monthrange(2028, month)[1]):
        raise WatchlistError(f"{where}：没有 {month} 月 {day} 日。")
    return month, day


def _num(value: Any, where: str) -> float | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise WatchlistError(f"{where} 要写数字，现在是「{value}」。")
    return float(value)


def _item(raw: Any, index: int) -> Item:
    if not isinstance(raw, dict) or not str(raw.get("name") or "").strip():
        raise WatchlistError(f"第 {index} 个品没有 name。")
    name = str(raw["name"]).strip()
    start, end = _md(raw.get("start"), f"{name} 的 start"), _md(raw.get("end"), f"{name} 的 end")
    if start == end:
        raise WatchlistError(f"{name}：上市和下市是同一天，全年都卖的品不用巡检。")
    peak = None
    if raw.get("peak") is not None:
        if not (isinstance(raw["peak"], list) and len(raw["peak"]) == 2):
            raise WatchlistError(f"{name} 的 peak 要写成 [\"开始\", \"结束\"]。")
        peak = (_md(raw["peak"][0], f"{name} 的 peak"), _md(raw["peak"][1], f"{name} 的 peak"))
    risks = raw.get("risks") or {}
    if not isinstance(risks, dict):
        raise WatchlistError(f"{name} 的 risks 要写成 {{\"cold_below\": -5}} 这样。")
    lat, lon = _num(raw.get("lat"), f"{name} 的 lat"), _num(raw.get("lon"), f"{name} 的 lon")
    if (lat is None) != (lon is None):
        raise WatchlistError(f"{name}：lat 和 lon 要一起写。")
    return Item(
        name=name, category=str(raw.get("category") or "其他").strip(), origin=str(raw.get("origin") or "").strip(),
        start=start, end=end, peak=peak, sold_before=bool(raw.get("sold_before")), gift=bool(raw.get("gift")),
        lat=lat, lon=lon,
        cold_below=_num(risks.get("cold_below"), f"{name} 的 cold_below"),
        rain_above=_num(risks.get("rain_above"), f"{name} 的 rain_above"),
        heat_above=_num(risks.get("heat_above"), f"{name} 的 heat_above"),
        source=str(raw.get("source") or "").strip(), note=str(raw.get("note") or "").strip(),
    )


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


def load_watchlist(path: Path) -> tuple[list[Item], list[Event], list[str]]:
    """读清单。整个文件读不了就报错；单个品写错就跳过它，记一条问题。"""
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise WatchlistError(f"找不到巡检清单 {path}。") from None
    except (OSError, ValueError) as exc:
        raise WatchlistError(f"巡检清单 {path.name} 读不了：{exc}") from None
    if not isinstance(raw, dict):
        raise WatchlistError(f"巡检清单 {path.name} 最外层要是 {{\"items\": [...], \"events\": [...]}}。")
    items, events, problems = [], [], []
    for i, entry in enumerate(raw.get("items") or [], 1):
        try:
            items.append(_item(entry, i))
        except WatchlistError as exc:
            problems.append(f"清单里有一项没读进来：{exc}")
    for i, entry in enumerate(raw.get("events") or [], 1):
        try:
            events.append(_event(entry, i))
        except WatchlistError as exc:
            problems.append(f"节日表里有一项没读进来：{exc}")
    names = [it.name for it in items]
    for name in {n for n in names if names.count(n) > 1}:
        problems.append(f"清单里「{name}」写了不止一次，只看第一个。")
    seen: set[str] = set()
    items = [it for it in items if not (it.name in seen or seen.add(it.name))]
    return items, events, problems


# ---------- 算窗口 ----------

def _on(year: int, md: tuple[int, int]) -> date:
    month, day = md
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def _from(md: tuple[int, int], day: date) -> date:
    """md 在 day 当天或之后第一次出现的日期。"""
    found = _on(day.year, md)
    return found if found >= day else _on(day.year + 1, md)


@dataclass(frozen=True)
class Season:
    start: date
    end: date
    peak: tuple[date, date] | None
    today: date

    @property
    def on(self) -> bool:
        return self.start <= self.today <= self.end

    @property
    def peaking(self) -> bool:
        return self.on and self.peak is not None and self.peak[0] <= self.today <= self.peak[1]

    def covers(self, day: date) -> bool:
        return self.start <= day <= self.end

    def status(self) -> tuple[str, str]:
        if not self.on:
            days = (self.start - self.today).days
            return ("coming", f"{days} 天后上市") if days <= COMING_DAYS else ("off", f"{_cn(self.start)}上市")
        if (self.end - self.today).days <= ENDING_DAYS:
            return "ending", f"{(self.end - self.today).days} 天后下市"
        if self.peaking:
            return "peak", "盛产中"
        return "on", "在售"


def season_of(item: Item, today: date) -> Season:
    """在季就给这一季，不在季就给下一季。"""
    start = None
    for year in (today.year - 1, today.year):
        s = _on(year, item.start)
        if s <= today <= _from(item.end, s):
            start = s
    if start is None:
        start = _from(item.start, today)
    end = _from(item.end, start)
    peak = None
    if item.peak:
        p0 = _from(item.peak[0], start)
        if p0 <= end:
            peak = (p0, min(_from(item.peak[1], p0), end))
    return Season(start, end, peak, today)


def _cn(day: date) -> str:
    return f"{day.month} 月 {day.day} 日"


def _window_text(item: Item, s: Season) -> str:
    peak = f"，{_cn(s.peak[0])}～{_cn(s.peak[1])}盛产" if s.peak else ""
    return f"窗口：{_cn(s.start)}上市{peak}，{_cn(s.end)}下市"


# ---------- 规则 ----------

def _reminder(kind: str, tone: str, title: str, body: str, prompt: str, *, item: Item | None = None,
              days: int = 0, evidence: list[str] | None = None) -> dict[str, Any]:
    return {
        "id": f"{kind}:{item.name if item else title}", "kind": kind, "tone": tone, "title": title, "body": body,
        "item": item.name if item else None, "days": days, "evidence": [e for e in evidence or [] if e],
        "action": {"label": "深入调研", "prompt": prompt},
    }


def _evidence(item: Item, s: Season) -> list[str]:
    return [_window_text(item, s), f"来源：{item.source}" if item.source else "", item.note]


def _weather_flags(item: Item, outlook: dict[str, Any]) -> tuple[list[str], list[str]]:
    """返回（风险种类，具体说明）。"""
    rows = [r for r in outlook.get("daily") or [] if r.get("t_min") is not None]
    kinds, facts = [], []
    if not rows:
        return kinds, facts
    if item.cold_below is not None:
        cold = [r for r in rows if r["t_min"] <= item.cold_below]
        if cold:
            low = min(cold, key=lambda r: r["t_min"])
            kinds.append("寒潮")
            facts.append(f"{_cn(date.fromisoformat(low['date']))}最低 {low['t_min']:.0f}℃，"
                         f"共 {len(cold)} 天在 {item.cold_below:g}℃ 以下")
    if item.rain_above is not None:
        wet = [r for r in rows if (r.get("rain_mm") or 0) >= item.rain_above]
        if wet:
            top = max(wet, key=lambda r: r["rain_mm"])
            kinds.append("强降水")
            facts.append(f"{_cn(date.fromisoformat(top['date']))}降水 {top['rain_mm']:.0f} 毫米，"
                         f"共 {len(wet)} 天在 {item.rain_above:g} 毫米以上")
    if item.heat_above is not None:
        hot = [r for r in rows if r["t_max"] >= item.heat_above]
        if hot:
            top = max(hot, key=lambda r: r["t_max"])
            kinds.append("高温")
            facts.append(f"{_cn(date.fromisoformat(top['date']))}最高 {top['t_max']:.0f}℃，"
                         f"共 {len(hot)} 天在 {item.heat_above:g}℃ 以上")
    return kinds, facts


def remind(items: list[Item], events: list[Event], today: date,
           weather: dict[str, dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """按规则出提醒。weather：品名 → weather_outlook 的结果。"""
    weather = weather or {}
    seasons = {it.name: season_of(it, today) for it in items}
    out: list[dict[str, Any]] = []

    for it in items:
        s = seasons[it.name]
        since, to_end = (today - s.start).days, (s.end - today).days
        if s.on and to_end <= ENDING_DAYS:
            next_up = [x.name for x in items if x is not it and x.category == it.category and (
                (seasons[x.name].on and (seasons[x.name].end - today).days > ENDING_DAYS)
                or (not seasons[x.name].on and (seasons[x.name].start - today).days <= NEXT_UP_DAYS))]
            out.append(_reminder(
                "ending", "warn", f"{it.name} {to_end} 天后下市" if to_end else f"{it.name}今天下市",
                f"预计 {_cn(s.end)}前后下市：控制进货量，把库存卖完。"
                + (f"同类可以接档的：{'、'.join(next_up)}。" if next_up else f"清单里没有能接档的{it.category}，可以让 agent 找一找。"),
                f"{it.name}快下市了，帮我看看还能卖多久、尾货价格怎么走，以及有什么同类时令品可以接档。",
                item=it, days=to_end, evidence=_evidence(it, s)))
        elif s.on and it.sold_before and since <= BACK_DAYS:
            out.append(_reminder(
                "back", "good", f"{it.name}可以返场了",
                f"{_cn(s.start)}前后已经上市，到今天 {since} 天{'，正在盛产' if s.peaking else ''}。"
                "以前卖过，可以安排返场：先比一比今年的品质和价格。",
                f"{it.name}已经上市了，帮我看看今年的品质、价格和口碑跟去年比怎么样，适不适合返场、什么时候上最好。",
                item=it, days=since, evidence=_evidence(it, s)))
        elif s.on and s.peak and today < s.peak[0] and (s.peak[0] - today).days <= PEAK_SOON_DAYS:
            n = (s.peak[0] - today).days
            out.append(_reminder(
                "peak_soon", "info", f"{it.name} {n} 天后进入盛产",
                f"盛产期 {_cn(s.peak[0])}～{_cn(s.peak[1])}：货量放大、价格回落，适合提前谈价、排促销。",
                f"{it.name}快到盛产期了，帮我看看批发价走势，什么时候进货最划算。",
                item=it, days=n, evidence=_evidence(it, s)))
        elif not s.on and (s.start - today).days <= COMING_DAYS:
            n = (s.start - today).days
            out.append(_reminder(
                "coming", "info", f"{it.name} {n} 天后上市",
                f"{it.origin}，预计 {_cn(s.start)}前后上市。"
                + ("以前卖过：可以先联系老供应商，把返场排上。" if it.sold_before else "新品：可以先要样品试吃、比价，再决定上不上。"),
                f"调研一下{it.name}：今年什么时候上市、产量和价格预判、口碑怎么样，适不适合我们上架。",
                item=it, days=n, evidence=_evidence(it, s)))

        outlook = weather.get(it.name)
        if outlook and "error" not in outlook and (s.on or (s.start - today).days <= COMING_DAYS):
            kinds, facts = _weather_flags(it, outlook)
            if kinds:
                out.append(_reminder(
                    "weather", "warn", f"{it.name}：产区{'、'.join(kinds)}",
                    f"{it.origin}未来 {len(outlook.get('daily') or [])} 天：{'；'.join(facts)}。"
                    "采摘和发货可能停一两天，到货晚、价格短期偏强，在途和下周的订单要留意。",
                    f"{it.origin}未来几天有{'和'.join(kinds)}，帮我查一下对{it.name}的采摘、到货和批发价有什么影响，要不要提前锁货。",
                    item=it, days=0, evidence=[f"Open-Meteo 预报（北纬 {it.lat:g}°、东经 {it.lon:g}°）", it.note]))

    peaking = [it for it in items if seasons[it.name].peaking and seasons[it.name].status()[0] == "peak"]
    if peaking:
        names = [it.name for it in peaking]
        out.append(_reminder(
            "peak", "good", f"正在盛产：{'、'.join(names[:4])}{f' 等 {len(names)} 个' if len(names) > 4 else ''}",
            "品质好、货源足、价格相对低，适合主推，也适合搭在一起做组合促销。",
            f"{'、'.join(names)}正在盛产，帮我排一个本周的主推和组合促销方案：每个品的卖点和定价建议，哪些适合搭在一起卖。",
            days=0, evidence=[f"{it.name}：盛产到 {_cn(seasons[it.name].peak[1])}" for it in peaking]))

    for ev in events:
        n = (ev.day - today).days
        if not 0 <= n <= ev.lead_days:
            continue
        gifts = [it for it in items if it.gift and season_of(it, ev.day).covers(ev.day)]
        labels = [f"{it.name}（盛产）" if season_of(it, ev.day).peaking else it.name for it in gifts]
        out.append(_reminder(
            "holiday", "warn" if n <= HOLIDAY_URGENT else "info", f"{ev.name}还有 {n} 天" if n else f"今天{ev.name}",
            f"{_cn(ev.day)}。{ev.hint + '。' if ev.hint else ''}"
            + (f"那天在季、适合做礼盒的：{'、'.join(labels)}。" if gifts else "清单里没有那天在季、适合做礼盒的品。"),
            f"{ev.name}（{_cn(ev.day)}）快到了，"
            + (f"在{'、'.join(it.name for it in gifts)}里帮我配 2～3 套礼盒组合，说说每套的定价区间、卖点和到货风险。"
               if gifts else "帮我看看这个节点适合上什么时令商品和礼盒。"),
            days=n, evidence=[f"{ev.name}：{ev.day.isoformat()}，提前 {ev.lead_days} 天开始提醒"]))
        out[-1]["id"] = f"holiday:{ev.name}"

    out.sort(key=lambda r: (TONES[r["tone"]], r["days"]))
    return out


def item_rows(items: list[Item], today: date, weather: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """页面画窗口日历用：每个品这一季（或下一季）的日期和状态。"""
    rows = []
    for it in items:
        s = season_of(it, today)
        status, label = s.status()
        outlook = weather.get(it.name)
        rows.append({
            "name": it.name, "category": it.category, "origin": it.origin, "status": status, "label": label,
            "start": s.start.isoformat(), "end": s.end.isoformat(),
            "peak": [s.peak[0].isoformat(), s.peak[1].isoformat()] if s.peak else None,
            "weather": None if not outlook else ("没查到" if "error" in outlook else
                                                  f"{outlook['summary']['min_temp']:.0f}～{outlook['summary']['max_temp']:.0f}℃，"
                                                  f"降水 {outlook['summary']['total_rain_mm']:g} 毫米"),
        })
    return rows


# ---------- 跑一次 ----------

Fetch = Callable[..., Awaitable[dict[str, Any]]]


def patrol_dir(settings: Settings) -> Path:
    return settings.output_dir / "patrol"


async def run_patrol(settings: Settings, today: date | None = None, fetch: Fetch | None = None) -> dict[str, Any]:
    began = time.monotonic()
    fetch = fetch or weather_outlook
    today = today or date.today()
    items, events, problems = load_watchlist(settings.watchlist)
    need = [it for it in items if it.watches_weather
            and (season_of(it, today).on or (season_of(it, today).start - today).days <= COMING_DAYS)]
    gate = asyncio.Semaphore(4)

    async def one(it: Item) -> tuple[str, dict[str, Any]]:
        async with gate:
            try:
                return it.name, await asyncio.wait_for(
                    fetch(place=it.origin, latitude=it.lat, longitude=it.lon, days=WEATHER_DAYS), 40)
            except Exception as exc:   # 天气查不到不影响其他规则
                return it.name, {"error": f"{type(exc).__name__} {exc}".strip()}

    weather = dict(await asyncio.gather(*(one(it) for it in need)))
    problems += [f"{name}的产区天气没查到：{w['error']}" for name, w in weather.items() if "error" in w]
    result = {
        "date": today.isoformat(),
        "ran_at": datetime.now().isoformat(timespec="seconds"),
        "took_ms": round((time.monotonic() - began) * 1000),
        "watched": len(items),
        "weather_checked": sum(1 for w in weather.values() if "error" not in w),
        "reminders": remind(items, events, today, weather),
        "items": item_rows(items, today, weather),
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
    """服务里的巡检：定时跑、手动跑，同一时间只跑一个。"""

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
                    print(f"[巡检] {datetime.now():%H:%M} 跑完")
                except Exception as exc:
                    print(f"[巡检] 失败：{exc}")
                due += timedelta(days=1)
            elif now >= due:
                due += timedelta(days=1)
            # 最多睡 15 分钟再看一眼：电脑睡眠醒来后不会错过
            await asyncio.sleep(min(max((due - datetime.now()).total_seconds(), 5), 900))


def main() -> None:
    parser = argparse.ArgumentParser(description="跑一次时令巡检，打印提醒，结果存到 output/patrol/")
    parser.add_argument("--date", help="按哪天巡检，如 2027-01-20；默认今天")
    args = parser.parse_args()
    today = date.fromisoformat(args.date) if args.date else None
    try:
        result = asyncio.run(run_patrol(load_settings(), today))
    except WatchlistError as exc:
        raise SystemExit(str(exc)) from None
    mark = {"warn": "!", "good": "✓", "info": "·"}
    print(f"{result['date']} 巡检：盯着 {result['watched']} 个品，查了 {result['weather_checked']} 个产区的天气，"
          f"{len(result['reminders'])} 条提醒，用时 {result['took_ms'] / 1000:.1f} 秒\n")
    for r in result["reminders"]:
        print(f" {mark[r['tone']]} {r['title']}\n   {r['body']}")
    for p in result["problems"]:
        print(f"\n 问题：{p}")


if __name__ == "__main__":
    main()
