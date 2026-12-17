"""背书的公开名单：国家地理标志、熊猫指南榜单。

选品部挑货先看「背书」：有没有国家地标、熊猫指南几星、是不是非遗……前两份名单是公开的，整份存在 data/ 里，
查的时候不联网、也不用模型猜。查到的每一条都带公告号或产品页网址，人可以点开核对。

- data/geo.json    国家知识产权局、原质检总局批准过的，和农业农村部登记过的地理标志：省份、申请人、获准使用的企业（做法见 geo_register.py）
                   更新：uv run python -m xuanpin.credentials refresh-geo
- data/panda.json  熊猫指南年度榜单，每年 3 月发布一次
                   更新：uv run python -m xuanpin.credentials refresh-panda
"""

from __future__ import annotations

import asyncio
import json
import re
import sys
from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from . import geo_register
from .config import PROJECT_ROOT

PANDA_PATH = PROJECT_ROOT / "data" / "panda.json"
PANDA_SITE = "http://www.pandaguide.com.cn"
PANDA_YEAR, PANDA_CHANNEL = 2026, "A176002002015"
PANDA_PAGE = f"{PANDA_SITE}/pandaguide/xmbd/history/ndbd2026/{PANDA_CHANNEL}Gone1.html"
GEO_PATH = PROJECT_ROOT / "data" / "geo.json"

# 榜单自己的「种类」→ 选品部的五大类
KINDS = {
    "肉": "鸡肉 猪肉 牛肉 羊肉 鸭肉",
    "海鲜": "大黄鱼 大闸蟹",
    "蔬菜": "番茄 菜心 山药 马铃薯 芦笋 萝卜 菜苔 莲藕 南瓜 茭白 竹笋 菊苣 辣椒 百合 玉米 红薯 灰树花 绣球菌 牛肝菌 银耳 "
            "鸡枞菌 褐菇 金耳 木耳 真姬菇 香菇",
    "粮油": "粳米 籼米 粳米/软米 小米 藜麦 荞麦 燕麦 青稞 薏米 芝麻 花生 莲子 板栗 核桃 香榧 澳洲坚果 枸杞 干枣",
    "茶": "普洱茶 白茶 乌龙茶 红茶",
}
_KIND = {name: big for big, names in KINDS.items() for name in names.split()}
STARS = {"三星": 3, "二星": 2, "一星": 1, "YAMI": 0}     # YAMI 是「入围」，没有星


class CredentialError(RuntimeError):
    """名单查不了时给模型看的说明。"""


# ---------- 熊猫指南 ----------

def _panda_entry(raw: dict[str, Any], company: str = "") -> dict[str, Any]:
    name = str(raw.get("productName") or "").strip()
    found = re.fullmatch(r"(.+?)\s*[（(](.+?)[）)]", name)
    months = [int(m) for m in re.findall(r"(\d{1,2})月", str(raw.get("pickingTime") or "")) if 1 <= int(m) <= 12]
    level = next((k for k in STARS if str(raw.get("level") or "").startswith(k)), "YAMI")
    kind = str(raw.get("eategory") or "").strip()
    return {
        "brand": found[1] if found else name, "variety": found[2] if found else "", "kind": kind,
        "category": _KIND.get(kind, "水果"), "area": str(raw.get("area") or "").strip(),
        "stars": STARS[level], "months": sorted(set(months)), "company": company,
        "url": PANDA_SITE + str(raw.get("filePath") or ""),
    }


async def _panda_page(current: int, size: int = 100) -> dict[str, Any]:
    from .tools.pages import _fetch, decode          # tools 包也要用这个模块，放在顶上会循环导入

    query = urlencode({"channelCode": PANDA_CHANNEL, "size": size, "current": current,
                       "pickingTime": "", "eategory": "", "area": "", "level": ""})   # 空参数也要带，不然返回空
    _, body = await _fetch(f"{PANDA_SITE}/api/cmsopenapi/cmsOpenApi/getalllist?{query}")
    return json.loads(decode(body))["data"]


async def _panda_company(url: str) -> str:
    from .tools.pages import _fetch, decode

    _, body = await _fetch(url)
    text = re.sub(r"\s+", " ", re.sub(r"<script.*?</script>|<style.*?</style>|<[^>]+>", " ", decode(body), flags=re.S))
    found = re.search(r"单位名称：\s*(.*?)\s*(?:种植面积|养殖面积|亩产|资质认证|联系方式)", text)
    return found[1].strip() if found else ""


async def refresh_panda(path: Path = PANDA_PATH, pause: float = 1.0) -> int:
    """重新下载整份榜单和每个产品的企业名（约 10 分钟，一秒一页，中断了接着跑）。"""
    from .tools.pages import PageError

    done = {e["url"]: e for e in _load(path)["items"] if e.get("company")}
    raws: list[dict[str, Any]] = []
    while True:
        data = await _panda_page(len(raws) // 100 + 1)
        raws += data.get("data") or []
        if len(raws) >= int(data.get("total") or 0) or not data.get("data"):
            break
        await asyncio.sleep(pause)
    items = []
    for i, raw in enumerate(raws, 1):
        entry = _panda_entry(raw)
        entry["company"] = (done.get(entry["url"]) or {}).get("company", "")
        items.append(entry)
    for i, entry in enumerate(items, 1):
        if not entry["company"]:
            try:
                entry["company"] = await _panda_company(entry["url"])
            except PageError as exc:
                print(f"  {entry['brand']} 的产品页没读到：{exc}", flush=True)
            await asyncio.sleep(pause)
        if i % 50 == 0 or i == len(items):
            _save(path, items)
            print(f"  {i}/{len(items)}", flush=True)
    return len(items)


@lru_cache(maxsize=16)
def _read(path: str, _mtime: float) -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_json(path: Path, default: Any) -> Any:
    """文件没改过就用上次读的。返回的是共用的对象，只读。"""
    try:
        return _read(str(path), path.stat().st_mtime)
    except (OSError, ValueError):
        return default


def forget() -> None:
    """刚写过文件就调一下：同一毫秒里连写两次，修改时间可能没变。"""
    _read.cache_clear()


def _load(path: Path) -> dict[str, Any]:
    saved = read_json(path, {})
    return saved if isinstance(saved, dict) and isinstance(saved.get("items"), list) else {"items": []}


def registers() -> tuple[int, int]:
    """两份名录各有多少条：国家地标、熊猫指南。"""
    return len(_load(GEO_PATH)["items"]), len(_load(PANDA_PATH)["items"])


def _save(path: Path, items: list[dict[str, Any]]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ",\n".join(json.dumps(e, ensure_ascii=False) for e in items)
    path.write_text(f'{{"year": {PANDA_YEAR}, "source": "{PANDA_PAGE}", "fetched": "{date.today().isoformat()}", "items": [\n{lines}\n]}}\n',
                    encoding="utf-8")


def stars_text(stars: int) -> str:
    return f"{'一二三'[stars - 1]}星" if stars else "入围（无星）"


def panda_search(keyword: str = "", area: str = "", category: str = "", month: int | None = None,
                 path: Path = PANDA_PATH) -> list[dict[str, Any]]:
    """在榜单里找：关键词配品牌、品种、种类或企业名；结果按星级从高到低。"""
    words = [w for w in re.split(r"[\s,，、]+", keyword) if w]
    hits = []
    for e in _load(path)["items"]:
        text = f"{e['brand']} {e['variety']} {e['kind']} {e['company']}"
        if words and not any(w in text for w in words):
            continue
        if area and not (e["area"].startswith(area[:2]) or area in e["company"]):
            continue
        if category and e["category"] != category:
            continue
        if month and e["months"] and month not in e["months"]:
            continue
        hits.append(e)
    return sorted(hits, key=lambda e: -e["stars"])


# ---------- 国家地理标志 ----------

def geo_ref(entry: dict[str, Any]) -> str:
    """出处：哪个部门、哪一号。"""
    number = entry["number"]
    if not number:
        return "国家知识产权局专用标志企业名单（上面没写批准年份）"
    if number.startswith("质检总局"):
        return f"原{number}公告"
    return f"农业农村部登记 {number}" if number.startswith("AGI") else f"国家知识产权局公告第 {number} 号"


def geo_search(keyword: str, province: str = "", path: Path = GEO_PATH) -> list[dict[str, Any]]:
    """按地标的正式名字查，也配申请人（写着县市名）。正式名和平时的叫法常常不一样，查不到就换成地名或品种名再查。"""
    words = [w for w in re.split(r"[\s,，、]+", keyword) if w]
    if not words:
        raise CredentialError("关键词不能为空。")
    hits = []
    for e in _load(path)["items"]:
        in_name = sum(w in e["name"] for w in words)
        if not in_name and not all(w in e["holder"] for w in words):
            continue
        if province and e["province"] and not e["province"].startswith(province[:2]):
            continue
        hits.append((in_name, e))
    # 名字正好一样的最前；其余按获准使用的企业多少排，多的一般名气也大
    return [e for _, e in sorted(hits, key=lambda h: (-h[0], h[1]["name"] not in words, -h[1].get("firm_count", 0), len(h[1]["name"])))]


def firm_search(word: str, path: Path = GEO_PATH) -> dict[str, list[str]]:
    """企业名里带这个词的，各获准使用哪些地标：企业 → 地标名。少于 4 个字的太宽，不查。"""
    found: dict[str, list[str]] = {}
    word = geo_register.firm_name(word)
    for e in _load(path)["items"] if len(word) >= 4 else []:
        for firm in e.get("firms") or []:
            if word in firm:
                found.setdefault(firm, []).append(e["name"])
    return found


def main() -> None:
    command, word = (sys.argv[1:] + ["", ""])[:2]
    if command == "refresh-panda":
        print(f"已更新 {PANDA_PATH.name}：{asyncio.run(refresh_panda())} 个产品")
    elif command == "refresh-geo":
        found = geo_register.build()
        geo_register.save(found, GEO_PATH)
        print(f"已更新 {GEO_PATH.name}：{len(found['items'])} 个产品")
    elif command == "geo" and word:
        for p in geo_search(word):
            print(f"{p['name']}｜{p['province']}｜{p['holder']}｜{geo_ref(p)} {p['date']}｜{'、'.join(p.get('firms', [])[:3])}")
        for firm, marks in firm_search(word).items():
            print(f"{firm} 获准使用：{'、'.join(marks)}")
    elif command == "panda" and word:
        for e in panda_search(word):
            print(f"{stars_text(e['stars'])}｜{e['brand']}（{e['variety']}）｜{e['area']}｜{e['company']}｜{e['url']}")
    else:
        sys.exit("用法：python -m xuanpin.credentials refresh-geo | refresh-panda | geo <关键词> | panda <关键词>")


if __name__ == "__main__":
    main()
