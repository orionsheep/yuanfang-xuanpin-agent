"""国家地理标志名录：把几处公开数据整理成一份本地清单 data/geo.json。

一、国家知识产权局的公告，一页就列着 2018 年机构改革以来的所有公告：

- 「产品认定公告」：认定了哪些地理标志产品，每个写着省份和申请人（就是「谁家的」）。2025 年起，农业农村部
  以前登记的农产品地理标志也分批转到这里重新认定，一次一千多个。
- 「专用标志核准公告」：哪些企业获准使用某个地理标志。赣南脐橙、烟台苹果这些早年批准的产品只在这里出现；
  企业名单也正好是找供应商的线索。

2021 年起名单大多放在 PDF 附件里（有两份是 Word）。这里只在内存里读出文字，不保存文件。

二、农业农村部 2008～2022 年登记的农产品地理标志（AGI 编号），全国地理标志农产品查询系统能按页取全。
已经转到国家知识产权局的，以国家知识产权局的公告为准；还没转的（临海蜜桔、镇宁蜂糖李……）补在后面。

三、2018 年以前原质检总局批准的（会理石榴、茂名荔枝……），和全部获准使用专用标志的企业，
在国家知识产权局另一个检索系统里，见 geo_query.py。更早的（镇江香醋、宣威火腿）只在企业名单里有，没有批准公告。

更新（约半小时，一年跑一两次就够）：uv run python -m xuanpin.credentials refresh-geo
"""

from __future__ import annotations

import html
import io
import json
import re
import time
import zipfile
from collections import Counter
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from pypdf import PdfReader
from pypdf.errors import PyPdfError

from . import geo_query

SITE = "https://www.cnipa.gov.cn"
INDEX = f"{SITE}/col/col1392/index.html"
PRODUCTS, FIRMS = "1400", "1401"       # 两个公告栏目的编号
AGRI = "http://www.anluyun.com"         # 全国地理标志农产品查询系统
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; page-reader/1.0)", "Accept-Language": "zh-CN,zh;q=0.9"}
Chunk = tuple[float, float, str]        # 横坐标、纵坐标、文字

_TAG = re.compile(r"<!--.*?-->|<script.*?</script>|<style.*?</style>|<[^>]+>", re.S)
_CODE = re.compile(r"[0-9A-Z]{15,18}")
_PAGE_NO = re.compile(r"(?:[-－—]+\d+)+[-－—]*$")      # 跟在最后一格后面的页码：「万宁市柠檬协会-111」


def _get(url: str) -> httpx.Response:
    reason: Any = ""
    for trust_env in (True, False, True):
        try:
            with httpx.Client(headers=HEADERS, follow_redirects=True, trust_env=trust_env,
                              timeout=httpx.Timeout(120, connect=8)) as client:
                resp = client.get(url)
                if resp.status_code == 200:
                    return resp
                reason = f"HTTP {resp.status_code}"
        except httpx.HTTPError as exc:
            reason = type(exc).__name__
        time.sleep(1)
    raise RuntimeError(f"{url} 读不到：{reason}")


def _attachment(page: str) -> str:
    """名单附件的网址。有的公告把内网地址写进了链接，一律换成官网域名。"""
    found = re.search(r"""href=["']([^"']*(?:downfile\.jsp|down\.jsp|\.pdf)[^"']*)["']""", page)
    if not found:
        return ""
    link = urlsplit(html.unescape(found[1]))
    return f"{SITE}{link.path}" + (f"?{link.query}" if link.query else "")


def _plain(fragment: str) -> str:
    return re.sub(r"^.*?-->|\s+", "", html.unescape(_TAG.sub("", fragment)), flags=re.S)


def announcements(page: str) -> list[dict[str, str]]:
    """栏目首页 → [{column, url, date, title, number}]，新的在前。"""
    found: dict[str, dict[str, str]] = {}
    for url, y, m, d, column, title in re.findall(
            r"""href=["']?([^"'> ]*/art/(\d{4})/(\d+)/(\d+)/art_(\d+)_\d+\.html)["']?[^>]*>(.{0,400}?)</a>""", page, re.S):
        title = _plain(title)
        number = re.search(r"第(\d+)号", title)
        if column in (PRODUCTS, FIRMS) and number and "特殊标志" not in title and url not in found:
            found[url] = {"column": column, "url": url, "date": f"{y}-{int(m):02d}-{int(d):02d}", "title": title, "number": number[1]}
    return list(found.values())


# ---------- PDF 和网页里的表格 ----------

def _chunks(data: bytes) -> Iterator[list[Chunk]]:
    """一页一页给出文字块。块的顺序就是表格里一格一格的顺序。"""
    for page in PdfReader(io.BytesIO(data)).pages:
        chunks: list[Chunk] = []

        def visit(text: str, cm: list[float], tm: list[float], *_: Any) -> None:
            if text.strip():
                chunks.append((tm[4] * cm[0] + cm[4], tm[5] * cm[3] + cm[5], re.sub(r"\s+", "", text)))

        page.extract_text(visitor_text=visit)
        yield [c for c in chunks if not (c[1] < 84 and re.fullmatch(r"[-—－\d]+", c[2]))]     # 去掉页码


def product_rows(pages: Iterator[list[Chunk]]) -> list[dict[str, str]]:
    """认定公告的附件：序号、产品名称、省份、申请人、产地范围、备注。按表头的横坐标分栏。"""
    rows: list[dict[str, str]] = []
    heads: dict[str, float] = {}
    started = in_number = False
    for chunks in pages:
        seen = {text: x for x, _, text in chunks if text in ("序号", "省份", "申请人", "产地范围")}
        if len(seen) == 4:
            heads = seen
        if not heads:
            continue
        starts = Counter(round(x) for x, _, _ in chunks if heads["申请人"] < x <= heads["产地范围"])
        scope = starts.most_common(1)[0][0] if starts else heads["产地范围"]        # 「产地范围」靠左排，行首最整齐
        for x, _, text in chunks:
            if text in ("序号", "产品名称", "省份", "申请人", "产地范围", "备注"):
                started = True
                continue
            if not started:          # 首页表格上方的标题
                continue
            if x < heads["序号"] + 30 and text.isdigit():      # 序号可能被拆成几段（1、12 → 1 2），连着的算一个
                if not in_number:
                    rows.append({"name": "", "province": "", "holder": ""})
                in_number = True
                continue
            in_number = False
            if not rows or x >= scope - 2:
                continue
            part = "name" if x < heads["省份"] - 17 else "province" if x < heads["省份"] + 30 else "holder"
            rows[-1][part] += text
    for r in rows:           # 「新疆维吾尔自治区」一格放不下，前半截会落进产品名那一栏
        if r["province"] == "自治区" and r["name"].endswith("新疆维吾尔"):
            r |= {"name": r["name"].removesuffix("新疆维吾尔"), "province": "新疆维吾尔自治区"}
    return [r | {"holder": _PAGE_NO.sub("", r["holder"])} for r in rows if r["name"]]


def firm_rows(pages: Iterator[list[Chunk]]) -> list[tuple[str, str]]:
    """核准公告的附件：序号、地理标志产品名称、企业名称、统一社会信用代码。"""
    rows: list[list[str]] = []
    split = 0.0              # 产品名称和企业名称两栏的分界，从表头的位置推出来
    closed = in_number = heading = False
    for chunks in pages:
        for x, _, text in chunks:
            if text in ("序号", "序"):                # 表头到「备注」为止，中间「地理标志产品名称」可能被拆成几段
                heading, start = True, 0.0
                continue
            if heading:
                if not start and text.startswith(("地理标志", "产品名称")):
                    start = x
                    split = x + 11 * len(text)
                heading = text != "备注"
                continue
            if not split:
                continue
            if x < 106 and text.isdigit():
                if not in_number:
                    rows.append(["", ""])
                in_number, closed = True, False
                continue
            in_number = False
            if _CODE.fullmatch(text):
                closed = True
            elif rows and x < split and not closed:
                rows[-1][0] += text
            elif rows and split <= x < 345:         # 信用代码后面还有字，是换页时企业名没排完的尾巴
                rows[-1][1] += text
    # 最后一行后面可能跟着抄送单位
    return [(name, re.sub(r"(?:各省、.*|和新疆生产建设兵团.*)$", "", firm)) for name, firm in rows if name and firm]


def _word_rows(data: bytes) -> list[list[str]]:
    """Word 附件里的表格。合并的单元格只有第一行有字，往下补。"""
    xml = zipfile.ZipFile(io.BytesIO(data)).read("word/document.xml").decode("utf-8")
    rows, above = [], ""
    for line in re.findall(r"<w:tr[ >].*?</w:tr>", xml, re.S):
        cells = [re.sub(r"\s+", "", html.unescape("".join(re.findall(r"<w:t(?: [^>]*)?>(.*?)</w:t>", c, re.S))))
                 for c in re.findall(r"<w:tc[ >].*?</w:tc>", line, re.S)]
        if len(cells) >= 3 and cells[0].isdigit():
            above = cells[1] = cells[1] or above
            rows.append(cells)
    return rows


def _html_rows(page: str) -> list[list[str]]:
    rows = [[_plain(c) for c in re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", tr, re.S)] for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", page, re.S)]
    return [r for r in rows if len(r) >= 3 and r[0].isdigit()]


def named_in_text(title: str, text: str) -> list[str]:
    """一次只批几个、十几个的，没有名单附件，名字写在正文里（网页上，或者公告的 PDF 里）；都没有的从标题里取第一个。"""
    found = (re.search(r"(?:审查委员会|号公告，)对(.{2,900}?)(?:等\d+个)?(?:地理标志)?产品(?:予以初步认定|保护申请|申报)", text)
             or re.search(r"(?:批准对|批准|对)(.{2,60}?)(?:等\d*个?产品|等产品|实施|予以)", title))
    names = re.split(r"[、，]|(?<=[^、，])和", found[1]) if found else []          # 「和县辣椒」的「和」不是连接词
    return [n for n in (re.sub(r"等\d*个.*$", "", n) for n in names) if 2 <= len(n) <= 20]


# ---------- 农业农村部登记的 ----------

def agri_rows(pause: float = 1.0) -> list[dict[str, str]]:
    """农业农村部登记过的全部农产品地理标志，一页 30 个。"""
    rows, page, pages = [], 0, 1             # 页码从 0 开始
    while page < pages:
        found = _get(f"{AGRI}/DbHelper/SearchProduct?kw=&Kind1=&Kind2=&Sheng=&Shi=&RegisteYear=&PageIndex={page}").json()
        found = json.loads(found) if isinstance(found, str) else found
        pages = int(found["PageCount"])
        for p in found["plist"]:
            area = str(p.get("AreaName") or "")
            province = re.match(r".+?(?:省|自治区|市)", area)
            rows.append({"name": p["Name_"].strip(), "province": province[0] if province else area, "holder": str(p.get("Owner_") or "").strip(),
                         "number": str(p.get("CertiNo") or ""), "date": str(p.get("RegisteYear") or ""), "url": f"{AGRI}/Home/Product/{p['ID']}"})
        page += 1
        time.sleep(pause)
    return rows


_SAME = str.maketrans("橘弥椹籽黒", "桔猕葚子黑")


def firm_name(name: str) -> str:
    """企业名里的括号，各份公告全角半角混着写。"""
    return re.sub(r"\s+", "", name).replace("(", "（").replace(")", "）")


def plain_name(name: str) -> str:
    """只用来比对：两份名录、日常叫法常差一个字（桔和橘，官方也写「蒲江弥猴桃」「德昌桑椹」），括号里是别名。"""
    return re.sub(r"\s+|[（(].*?[）)]", "", name).translate(_SAME)


def add_agri(found: dict[str, Any], rows: list[dict[str, str]]) -> int:
    """把国家知识产权局公告里没有的补进清单；有但没写申请人的，补上省份和申请人。返回新补了几个。"""
    known = {plain_name(e["name"]): e for e in found["items"]}
    new = []
    for r in rows:
        old = known.get(plain_name(r["name"]))
        if old is None:
            known[plain_name(r["name"])] = r
            new.append(r)
        elif not old["holder"]:
            old |= {"holder": r["holder"], "province": r["province"]}
    found["items"] = sorted([*found["items"], *new], key=lambda p: p["name"])
    return len(new)


# ---------- 2018 年以前批准的，和获准使用的企业 ----------

def add_old(found: dict[str, Any], approvals: list[dict[str, str]], users: dict[str, dict[str, Any]]) -> int:
    """补上原质检总局批准的产品，和全部获准使用专用标志的企业。返回新补了几个。"""
    known = {plain_name(e["name"]): e for e in found["items"]}
    before = len(known)
    for a in approvals:
        entry = known.setdefault(plain_name(a["name"]), {"name": a["name"], "province": "", "holder": "", "number": "", "date": "", "url": ""})
        if not entry["date"]:            # 公告栏目里只有企业名单、没有批准公告的，出处换成当年的批准公告
            entry |= {k: a[k] for k in ("number", "date", "url")}
    for name, got in users.items():
        entry = known.setdefault(plain_name(name), {"name": name, "province": "", "holder": "", "number": "", "date": "", "url": geo_query.FIRMS_PAGE})
        names = list(dict.fromkeys(map(firm_name, [*entry.get("firms", []), *got["firms"]])))      # 公告里的是最近获准的，排在前面
        entry |= {"province": entry["province"] or got["province"], "firms": names, "firm_count": len(names),
                  "firm_number": entry.get("firm_number", ""), "firm_url": entry.get("firm_url") or geo_query.FIRMS_PAGE}
    found["items"] = sorted(known.values(), key=lambda p: p["name"])
    return len(known) - before


# ---------- 合成清单 ----------

def build(pause: float = 1.0) -> dict[str, Any]:
    products: dict[str, dict[str, Any]] = {}
    firms: dict[str, list[tuple[str, str, str]]] = {}
    listed = announcements(_get(INDEX).text)
    print(f"共 {len(listed)} 份公告", flush=True)
    for a in listed:
        time.sleep(pause)
        try:
            page = _get(a["url"]).text
            tables, link = _html_rows(page), _attachment(page)
            data = _get(link).content if link and not tables else b""
            if data[:2] == b"PK":
                tables = _word_rows(data)
            pdf = _chunks(data) if data[:4] == b"%PDF" else iter(())
            ref = {"number": a["number"], "date": a["date"], "url": a["url"]}
            if a["column"] == PRODUCTS:
                pages = list(pdf)
                text = _plain(page) + "".join(t for chunks in pages[:3] for _, _, t in chunks)
                found = product_rows(iter(pages)) or [{"name": n, "province": "", "holder": ""} for n in named_in_text(a["title"], text)]
                for r in found:
                    products.setdefault(r["name"], {**r, **ref})
            else:
                found = [(r[1], r[2]) for r in tables] or firm_rows(pdf)
                for name, firm in found:
                    firms.setdefault(name, []).append((firm, a["number"], a["url"]))
        except (RuntimeError, PyPdfError, zipfile.BadZipFile, KeyError) as exc:      # 一份读不到不影响其余的
            print(f"  第 {a['number']} 号没读到：{exc}", flush=True)
            continue
        total = re.search(r"(\d+)\s*(?:个|家|件)", a["title"])         # 标题里写了总数的，对一下账
        short = f"，标题写的是 {total[1]}" if total and int(total[1]) != len(found) else ""
        print(f"  第 {a['number']} 号 {a['date']} {'产品' if a['column'] == PRODUCTS else '企业'} {len(found)}{short}", flush=True)
    for name, got in firms.items():
        entry = products.setdefault(name, {"name": name, "province": "", "holder": "", "number": got[0][1], "date": "", "url": got[0][2]})
        names = list(dict.fromkeys(firm_name(f) for f, _, _ in got))
        entry |= {"firms": names, "firm_count": len(names), "firm_number": got[0][1], "firm_url": got[0][2]}
    found = {"source": INDEX, "fetched": date.today().isoformat(), "items": list(products.values())}
    print(f"  农业农村部登记、还没转过来的：{add_agri(found, agri_rows(pause))} 个", flush=True)
    print(f"  公告栏目里没有的老地标：{add_old(found, geo_query.old_products(_get, pause), geo_query.users(_get, pause))} 个", flush=True)
    return found


def save(found: dict[str, Any], path: Path) -> None:
    lines = ",\n".join(json.dumps(e, ensure_ascii=False) for e in found["items"])
    path.write_text(f'{{"source": "{found["source"]}", "fetched": "{found["fetched"]}", "items": [\n{lines}\n]}}\n', encoding="utf-8")
