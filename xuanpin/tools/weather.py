"""产区天气预报：用 Open-Meteo（免费，无需 key）查产区未来天气。

定位顺序：经纬度 → 拼音或英文名（按省份过滤）→ 中文名。
Open-Meteo 的中文地名库不可靠（「营口市」查不到，「烟台」会匹配到辽宁的村子），拼音名走的是
GeoNames 库，地级市和大部分县都能查到，所以优先用拼音。

走本机代理时偶尔连接超时，所以每个请求会在「系统代理」和「直连」之间重试。
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"

PROVINCE_EN = {
    "北京": "Beijing", "天津": "Tianjin", "上海": "Shanghai", "重庆": "Chongqing",
    "河北": "Hebei", "山西": "Shanxi", "辽宁": "Liaoning", "吉林": "Jilin", "黑龙江": "Heilongjiang",
    "江苏": "Jiangsu", "浙江": "Zhejiang", "安徽": "Anhui", "福建": "Fujian", "江西": "Jiangxi",
    "山东": "Shandong", "河南": "Henan", "湖北": "Hubei", "湖南": "Hunan", "广东": "Guangdong",
    "海南": "Hainan", "四川": "Sichuan", "贵州": "Guizhou", "云南": "Yunnan", "陕西": "Shaanxi",
    "甘肃": "Gansu", "青海": "Qinghai", "台湾": "Taiwan", "内蒙古": "Inner Mongolia",
    "广西": "Guangxi", "西藏": "Tibet", "宁夏": "Ningxia", "新疆": "Xinjiang",
    "香港": "Hong Kong", "澳门": "Macau",
}
_REGIONS = {"CN", "HK", "MO", "TW"}
_CACHE_SECONDS = 600
_geocode_cache: dict[tuple[str, str, str], dict[str, Any] | None] = {}
_forecast_cache: dict[tuple[float, float, int], tuple[float, dict[str, Any]]] = {}


class WeatherError(RuntimeError):
    """查不到天气时给模型看的说明。"""


def _province_zh(text: str | None) -> str:
    """把「辽宁省」「Liaoning」「广西壮族自治区」都归一成「辽宁」「广西」。"""
    text = (text or "").strip()
    for zh, en in PROVINCE_EN.items():
        if text.startswith(zh) or text.lower().startswith(en.lower()):
            return zh
    return ""


async def _get_json(url: str, params: dict[str, Any]) -> dict[str, Any]:
    last: Exception | None = None
    for trust_env in (True, False, True):  # 系统代理 → 直连 → 系统代理
        try:
            async with httpx.AsyncClient(timeout=httpx.Timeout(12, connect=6), trust_env=trust_env) as client:
                resp = await client.get(url, params=params)
                resp.raise_for_status()
                return resp.json()
        except httpx.HTTPStatusError as exc:
            raise WeatherError(f"Open-Meteo 返回 HTTP {exc.response.status_code}") from exc
        except httpx.HTTPError as exc:
            last = exc
    raise WeatherError(f"连不上 Open-Meteo（{type(last).__name__}），重试 3 次都失败") from last


async def _search(name: str, language: str) -> list[dict[str, Any]]:
    data = await _get_json(GEOCODE_URL, {"name": name, "count": 10, "language": language})
    return [r for r in data.get("results") or [] if r.get("country_code") in _REGIONS]


def _best(hits: list[dict[str, Any]]) -> dict[str, Any]:
    return max(hits, key=lambda r: r.get("population") or 0)


async def _geocode(place: str, pinyin: str, province: str) -> dict[str, Any] | None:
    key = (place, pinyin.lower(), province)
    if key in _geocode_cache:
        return _geocode_cache[key]
    zh = _province_zh(province)
    en = PROVINCE_EN.get(zh, "")
    found: dict[str, Any] | None = None

    if pinyin:
        hits = await _search(pinyin, "en")
        if en:
            hits = [r for r in hits if (r.get("admin1") or "").lower().startswith(en.lower())]
        if hits:
            found = _best(hits)

    if not found and place:
        base = place.rstrip("市县区")
        names = list(dict.fromkeys([f"{base}市", place, f"{base}县"]))
        for hits in await asyncio.gather(*(_search(name, "zh") for name in names)):
            if zh:
                hits = [r for r in hits if _province_zh(r.get("admin1")) == zh]
            else:  # 没给省份时只认有人口数据的城市，避免匹配到同名的村
                hits = [r for r in hits if r.get("population")]
            if hits:
                found = _best(hits)
                break

    _geocode_cache[key] = found
    return found


async def _forecast(latitude: float, longitude: float, days: int) -> dict[str, Any]:
    key = (round(latitude, 2), round(longitude, 2), days)
    cached = _forecast_cache.get(key)
    if cached and time.monotonic() - cached[0] < _CACHE_SECONDS:
        return cached[1]
    data = await _get_json(FORECAST_URL, {
        "latitude": latitude,
        "longitude": longitude,
        "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum",
        "timezone": "Asia/Shanghai",
        "forecast_days": days,
    })
    _forecast_cache[key] = (time.monotonic(), data["daily"])
    return data["daily"]


async def weather_outlook(
    place: str = "",
    province: str = "",
    days: int = 10,
    latitude: float | None = None,
    longitude: float | None = None,
    place_pinyin: str = "",
) -> dict[str, Any]:
    """返回产区坐标和未来 days 天的逐日天气（最高温、最低温、降水量）。查不到时返回 {"error": ...}。"""
    days = max(1, min(int(days or 10), 16))
    try:
        if latitude is not None and longitude is not None:
            loc = {"name": place or place_pinyin or "指定坐标", "admin1": province,
                   "latitude": float(latitude), "longitude": float(longitude)}
        elif place or place_pinyin:
            loc = await _geocode(place.strip(), place_pinyin.strip(), province.strip())
            if not loc:
                return {"error": f"找不到地名「{place or place_pinyin}」（{province or '未给省份'}）。"
                                 "县级地名常查不到：请把 place_pinyin 换成所属地级市的拼音（如东港→Dandong），"
                                 "或者直接给 latitude 和 longitude。"}
        else:
            return {"error": "参数不够：给 place_pinyin 和 province（如 Dandong、辽宁），或者给 latitude 和 longitude。"}
        daily = await _forecast(loc["latitude"], loc["longitude"], days)
    except WeatherError as exc:
        return {"error": f"天气查询失败：{exc}。可以稍后重试一次；仍然失败就改用当地气象局的公开预报。"}

    rows = [
        {"date": d, "t_max": hi, "t_min": lo, "rain_mm": rain}
        for d, hi, lo, rain in zip(
            daily["time"], daily["temperature_2m_max"], daily["temperature_2m_min"], daily["precipitation_sum"]
        )
        if hi is not None and lo is not None
    ]
    if not rows:
        return {"error": "Open-Meteo 没有返回这个位置的预报数据。"}
    return {
        "place": place or loc.get("name"),
        "resolved_to": "、".join(str(v) for v in (loc.get("admin1"), loc.get("admin2"), loc.get("name")) if v),
        "latitude": round(loc["latitude"], 3),
        "longitude": round(loc["longitude"], 3),
        "daily": rows,
        "summary": {
            "min_temp": min(r["t_min"] for r in rows),
            "max_temp": max(r["t_max"] for r in rows),
            "total_rain_mm": round(sum(r["rain_mm"] or 0 for r in rows), 1),
            "frost_days": sum(1 for r in rows if r["t_min"] < 0),
        },
        "source": "Open-Meteo",
    }
