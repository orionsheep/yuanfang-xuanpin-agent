"""国家知识产权局的「地理标志产品及相关标准检索」，补公告栏目里没有的老地标。

公告栏目只到 2018 年机构改革以后。更早的在这个检索系统里，不用登录：

- 批准公告：原质检总局 2005～2018 年的 495 份。大多数标题里就写着产品名；只写「等 24 个产品」的，名字在公告 PDF 的
  第一段里。PDF 只在内存里读，不保存。
- 专用标志使用企业：约 5.9 万条，每条是省份、产品、企业。2005 年以前批准的（镇江香醋、宣威火腿）没有公告可查，
  只能从这里知道；这也是最全的供应商线索。
"""

from __future__ import annotations

import io
import re
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import quote

import httpx
from pypdf import PdfReader
from pypdf.errors import PyPdfError

SITE = "https://ggfw.cnipa.gov.cn/dlbzsq"
API = f"{SITE}/landmark"
FIRMS_PAGE = f"{SITE}/zybzqyQuery"           # 「专用标志使用企业检索」页面，给人点开核对
PAGE = 500
REGIONS = ("省", "市", "区")                    # 省份名里总有其中一个字，这三个词能取全

Get = Callable[[str], httpx.Response]

_APPROVED = re.compile(r"批准(?:对)?(.+?)(?:实施)?(?:国家)?地[理埋]标志")
_NAMES = re.compile(r"组织(?:专家|了)?对(.{2,1500}?)(?:等?共?\d+个(?:产品)?)?(?:地理标志|地理标志产品)(?:产品)?保护申请")
_SPLIT = re.compile(r"[、，](?![^（(]*[）)])")          # 括号里的顿号不是分隔


def _rows(get: Get, path: str, pause: float, **params: str) -> list[dict[str, Any]]:
    """一页一页取完。一取就是一百多页，中间断网、系统返回错误码都碰到过：多等一会儿再要。"""
    rows: list[dict[str, Any]] = []
    page = 1
    while True:
        query = "&".join(f"{k}={quote(v)}" for k, v in {**params, "limit": str(PAGE), "page": str(page)}.items())
        for wait in (3, 10, 30, 60, 0):
            try:
                found = get(f"{API}/{path}?{query}").json()
                if found.get("success"):
                    break
                reason = str(found.get("errorMsg"))
            except (RuntimeError, ValueError) as exc:
                reason = str(exc)
            time.sleep(wait)
        else:
            raise RuntimeError(f"{path} 第 {page} 页没取到：{reason}")
        data = found["data"]
        rows += data["data"]
        if len(rows) >= int(data["count"]) or not data["data"]:
            return rows
        page += 1
        time.sleep(pause)


def names_in(text: str) -> list[str]:
    """「燕潮酩酒、公主屯鸡蛋、茅山螃蟹（茅蟹）」→ 一个个名字。"""
    return [n for n in (x.strip() for x in _SPLIT.split(re.sub(r"\s+", "", text))) if 2 <= len(n) <= 30]


def approved(title: str, first_page: Callable[[], str]) -> list[str]:
    """一份批准公告批了哪些产品。标题写全了就不读原文。"""
    title = re.sub(r"\s+", "", title)
    if re.search(r"变更|调整|修改|关联性|附属产区", title):        # 改技术要求、改名称的，不是新批准
        return []
    found = _APPROVED.search(title)
    if found and not re.search(r"等\d*个?(?:产品)?$", found[1]):
        return names_in(found[1])
    found = _NAMES.search(re.sub(r"\s+", "", first_page()))
    return names_in(re.sub(r"等$", "", found[1])) if found else []


def _first_page(get: Get, notice: dict[str, Any]) -> str:
    link = get(f"{API}/product/search/detail?id={notice['id']}").json().get("data")
    data = get(link).content if link else b""
    return "".join(p.extract_text() or "" for p in PdfReader(io.BytesIO(data)).pages[:2]) if data[:4] == b"%PDF" else ""


def old_products(get: Get, pause: float = 1.0) -> list[dict[str, str]]:
    """原质检总局批准的：产品名、公告号、年份、公告网址。"""
    out = []
    for notice in _rows(get, "product/search/list", pause, name="", type="1"):
        def read(notice: dict[str, Any] = notice) -> str:
            time.sleep(pause)
            return _first_page(get, notice)
        try:
            names = approved(str(notice["name"]), read)
        except (RuntimeError, PyPdfError, KeyError, ValueError) as exc:        # 一份读不到不影响其余的
            print(f"  {notice['coding']} 没读到：{exc}", flush=True)
            continue
        if not names:
            print(f"  {notice['coding']} 没有新批准的产品：{notice['name']}", flush=True)
        year = re.search(r"\d{4}", str(notice["coding"]))
        out += [{"name": n, "number": f"质检总局 {notice['coding']}", "date": year[0] if year else "", "url": f"{SITE}/detail?id={notice['id']}"}
                for n in names]
    return out


def users(get: Get, pause: float = 1.0) -> dict[str, dict[str, Any]]:
    """哪些企业在用专用标志：产品 → {province, firms}。"""
    out: dict[str, dict[str, Any]] = {}
    for word in REGIONS:
        rows = _rows(get, "logo/search", pause, province=word, productName="", company="", creditId="")
        print(f"  专用标志使用企业，省份带「{word}」的 {len(rows)} 条", flush=True)
        for r in rows:
            name, firm = (re.sub(r"\s+", "", str(r.get(k) or "")) for k in ("productName", "company"))
            if name and firm:
                entry = out.setdefault(name, {"province": str(r.get("province") or ""), "firms": {}})
                entry["firms"][firm] = None            # 省份名可能同时带「省」和「区」，去重
    return {name: {"province": e["province"], "firms": list(e["firms"])} for name, e in out.items()}

