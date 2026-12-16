"""产区天气预报：用 Open-Meteo（免费，无需 key）查地名对应的未来天气。

Open-Meteo 的中文地名库对县级地名覆盖差，重名也多（如「丹东」会先匹配到四川的村子），
所以要求同时给出省份，并依次尝试「原名」「原名+市」「原名+县」，按省份过滤、按人口排序。
"""

from __future__ import annotations

from typing import Any

import httpx

GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"


def _province_key(text: str | None) -> str:
    return (text or "").replace("省", "").replace("市", "").replace("自治区", "")[:2]


async def _geocode(client: httpx.AsyncClient, place: str, province: str) -> dict[str, Any] | None:
    want = _province_key(province)
    base = place.rstrip("市县")
    for name in dict.fromkeys([place, f"{base}市", f"{base}县"]):
        resp = await client.get(GEOCODE_URL, params={"name": name, "count": 10, "language": "zh"})
        resp.raise_for_status()
        hits = [r for r in resp.json().get("results") or [] if r.get("country_code") == "CN"]
        if want:
            hits = [r for r in hits if _province_key(r.get("admin1")) == want]
        if hits:
            return max(hits, key=lambda r: r.get("population") or 0)
    return None


async def weather_outlook(
    place: str,
    province: str = "",
    days: int = 10,
    latitude: float | None = None,
    longitude: float | None = None,
) -> dict[str, Any]:
    """返回产区坐标和未来 days 天的逐日天气（最高温、最低温、降水量）。"""
    days = max(1, min(int(days), 16))
    async with httpx.AsyncClient(timeout=20) as client:
        if latitude is not None and longitude is not None:
            loc = {"name": place, "admin1": province, "latitude": latitude, "longitude": longitude}
        else:
            loc = await _geocode(client, place, province)
            if not loc:
                return {"error": f"找不到地名「{place}」（{province or '未给省份'}）。县级地名常查不到，"
                                 "请改用所属地级市（如东港→丹东，province=辽宁），或直接给经纬度。"}
        fc = await client.get(
            FORECAST_URL,
            params={
                "latitude": loc["latitude"],
                "longitude": loc["longitude"],
                "daily": "temperature_2m_max,temperature_2m_min,precipitation_sum",
                "timezone": "Asia/Shanghai",
                "forecast_days": days,
            },
        )
        fc.raise_for_status()
        daily = fc.json()["daily"]

    rows = [
        {"date": d, "t_max": hi, "t_min": lo, "rain_mm": rain}
        for d, hi, lo, rain in zip(
            daily["time"], daily["temperature_2m_max"], daily["temperature_2m_min"], daily["precipitation_sum"]
        )
    ]
    return {
        "place": loc.get("name"),
        "province": loc.get("admin1"),
        "latitude": loc["latitude"],
        "longitude": loc["longitude"],
        "daily": rows,
        "summary": {
            "min_temp": min(r["t_min"] for r in rows),
            "max_temp": max(r["t_max"] for r in rows),
            "total_rain_mm": round(sum(r["rain_mm"] or 0 for r in rows), 1),
            "frost_days": sum(1 for r in rows if r["t_min"] < 0),
        },
        "source": "Open-Meteo",
    }
