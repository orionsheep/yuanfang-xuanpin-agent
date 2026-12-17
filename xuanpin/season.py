"""时令：看懂「10月下旬–次年1月（主销11–12月）」这类写法，算在不在季、还有几天，以及二十四节气。

窗口一律记成两个「月-日」，跨年的照写（11-21 上市、01-31 下市）。选品表和每日巡检用的是同一套算法。
"""

from __future__ import annotations

import calendar
import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

MD = tuple[int, int]
COMING_DAYS = 21       # 上市前几天算「快上市」
ENDING_DAYS = 14       # 下市前几天算「快下市」
TERMS = ("小寒", "大寒", "立春", "雨水", "惊蛰", "春分", "清明", "谷雨", "立夏", "小满", "芒种", "夏至",
         "小暑", "大暑", "立秋", "处暑", "白露", "秋分", "寒露", "霜降", "立冬", "小雪", "大雪", "冬至")


# ---------- 日期 ----------

def on_year(year: int, md: MD) -> date:
    month, day = md
    return date(year, month, min(day, calendar.monthrange(year, month)[1]))


def next_on(md: MD, day: date) -> date:
    """md 在 day 当天或之后第一次出现的日期。"""
    found = on_year(day.year, md)
    return found if found >= day else on_year(day.year + 1, md)


def cn(day: date) -> str:
    return f"{day.month} 月 {day.day} 日"


def to_md(text: Any) -> MD | None:
    """「11-25」→ (11, 25)；写错了返回 None。"""
    found = re.fullmatch(r"\s*(\d{1,2})-(\d{1,2})\s*", str(text or ""))
    if not found:
        return None
    month, day = int(found[1]), int(found[2])
    return (month, day) if 1 <= month <= 12 and 1 <= day <= calendar.monthrange(2028, month)[1] else None


def md_text(md: MD | None) -> str | None:
    return f"{md[0]:02d}-{md[1]:02d}" if md else None


# ---------- 在不在季 ----------

@dataclass(frozen=True)
class Window:
    start: MD
    end: MD
    peak: tuple[MD, MD] | None = None


@dataclass(frozen=True)
class Season:
    """某个窗口在今天看来的这一季（不在季就是下一季）。"""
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
            return ("coming", f"{days} 天后上市") if days <= COMING_DAYS else ("off", f"{cn(self.start)}上市")
        if (self.end - self.today).days <= ENDING_DAYS:
            return "ending", f"{(self.end - self.today).days} 天后下市"
        if self.peaking:
            return "peak", "盛产中"
        return "on", "在售"


def season_of(window: Any, today: date) -> Season:
    """window 有 start、end、peak 三个属性就行（Window 或巡检清单里的 Item）。"""
    start = None
    for year in (today.year - 1, today.year):
        s = on_year(year, window.start)
        if s <= today <= next_on(window.end, s):
            start = s
    if start is None:
        start = next_on(window.start, today)
    end = next_on(window.end, start)
    peak = None
    if window.peak:
        p0 = next_on(window.peak[0], start)
        if p0 <= end:
            peak = (p0, min(next_on(window.peak[1], p0), end))
    return Season(start, end, peak, today)


def overlaps(start: MD, end: MD, first: date, last: date) -> bool:
    """窗口和 first～last 这段日子有没有重叠。"""
    for year in (first.year - 1, first.year, first.year + 1):
        s = on_year(year, start)
        if s <= last and next_on(end, s) >= first:
            return True
    return False


# ---------- 看懂上市期的写法 ----------

_WHEN = {"上旬": (1, 10), "上": (1, 10), "初": (1, 5), "中旬": (11, 20), "中": (11, 20), "中下旬": (15, 25), "中下": (15, 25),
         "下旬": (21, 31), "下": (21, 31), "底": (26, 31), "末": (26, 31)}
_POINT = r"(?:次年|翌年|来年)?(\d{1,2})(?:月|\.(?=\d))?(?:(\d{1,2})[日号]?|(中下旬|上旬|中旬|下旬|中下|初|上|中|下|底|末))?"
_RANGE = re.compile(_POINT + r"–" + _POINT)
_ONE = re.compile(r"(\d{1,2})月(?:(\d{1,2})[日号]|(中下旬|上旬|中旬|下旬|中下|初|上|中|下|底|末))?")


def _edge(month: str, day: str | None, when: str | None, last: bool) -> MD | None:
    m = int(month)
    if not 1 <= m <= 12:
        return None
    size = calendar.monthrange(2027, m)[1]
    d = int(day) if day else _WHEN[when][last] if when else size if last else 1
    return (m, min(d, size)) if d >= 1 else None


def _find_range(text: str) -> tuple[MD, MD] | None:
    for found in _RANGE.finditer(text):
        a, b = _edge(*found.group(1, 2, 3), last=False), _edge(*found.group(4, 5, 6), last=True)
        if a and b and re.search(r"月|\.", found[0]):      # 没有「月」的可能是糖度之类的数字
            return a, b
    one = _ONE.search(text)
    if one:
        a, b = _edge(*one.group(1, 2, 3), last=False), _edge(*one.group(1, 2, 3), last=True)
        if a and b:
            return a, b
    return None


def parse_season(text: str) -> dict[str, Any] | None:
    """「10月下旬–12月（主销11–12月）」→ {start, end, peak, all_year, stored}，日期是「月-日」文字；看不懂返回 None。

    全年有货、没写主销月份的，start 和 end 是 None。括号里的话只用来找主销期和「含冷库」。
    """
    flat = re.sub(r"\s+", "", str(text or "")).replace("次年春节前", "次年2月5日")
    flat = re.sub(r"[-—－~～至到]+", "–", re.sub(r"前后|左右", "", flat))
    inside = "".join(re.findall(r"[（(](.*?)[）)]", flat))
    main = re.sub(r"[（(].*?[）)]", "", flat)
    all_year, stored = "全年" in main, bool(re.search(r"冷库|冷藏", flat))
    span = _find_range(main)
    if not span and not all_year:
        return None
    peak = None
    for clause in re.split(r"[；;，,、]", inside):
        if "–" in clause and re.search(r"主销|高峰|盛产|正季", clause):
            peak = _find_range(clause)
    return {"start": md_text(span[0]) if span else None, "end": md_text(span[1]) if span else None,
            "peak": [md_text(peak[0]), md_text(peak[1])] if peak else None, "all_year": all_year, "stored": stored}


# ---------- 节气 ----------

def _sun(when: datetime) -> float:
    """太阳黄经（度），误差约 0.01°，换成时间是十几分钟。"""
    n = (when - datetime(2000, 1, 1, 12, tzinfo=timezone.utc)).total_seconds() / 86400
    g = math.radians(357.528 + 0.9856003 * n)
    return (280.460 + 0.9856474 * n + 1.915 * math.sin(g) + 0.020 * math.sin(2 * g)) % 360


def solar_terms(year: int) -> list[tuple[str, date]]:
    """这一年的二十四节气（北京时间的日期）：太阳黄经每走 15° 一个，小寒是 285°。"""
    terms = []
    for i, name in enumerate(TERMS):
        target = (285 + 15 * i) % 360
        low = datetime(year, 1, 1, tzinfo=timezone.utc) + timedelta(days=15.2 * i)
        high = low + timedelta(days=12)
        for _ in range(30):
            mid = low + (high - low) / 2
            if (_sun(mid) - target + 180) % 360 - 180 < 0:
                low = mid
            else:
                high = mid
        terms.append((name, (high + timedelta(hours=8)).date()))
    return terms


# ---------- 想看哪段时间 ----------

@dataclass(frozen=True)
class Period:
    first: date
    last: date
    label: str


def period_of(today: date, month: int | None = None, term: str | None = None) -> Period:
    """选一个月或一个节气；都不选就是本月。已经过去的算明年的；正在过的从今天算起，免得把刚下市的也算进来。"""
    if term:
        names = [(n, d) for y in (today.year - 1, today.year, today.year + 1) for n, d in solar_terms(y)]
        for (name, first), (_, after) in zip(names, names[1:]):
            if name == term and after > today:
                return Period(max(first, today), after - timedelta(days=1), term)
        raise ValueError(f"没有「{term}」这个节气。")
    month = month or today.month
    if not 1 <= month <= 12:
        raise ValueError(f"没有 {month} 月。")
    year = today.year if month >= today.month else today.year + 1
    first, last = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
    return Period(max(first, today) if month == today.month else first, last, f"{month} 月")
