"""选品部的《水果分级》表：读进来变成选品表的底表，也能按他们的格式导出去。

    uv run python -m xuanpin.sheets import 水果分级.xlsx     → 写 data/products.json

原表有两张：「主品种水果产区对比」（全年，98 行）和「第一二季度水果」（32 行，多了最佳赏味窗和错峰衔接）。
同一个单品产区两张都有的，以第一张为准、用第二张补充，写得不一样的地方留一条「待核对」，不替选品部做决定。
"""

from __future__ import annotations

import io
import json
import re
import sys
from collections.abc import Iterable
from datetime import date
from pathlib import Path
from typing import Any

from openpyxl import Workbook, load_workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .config import PROJECT_ROOT
from .season import Window, next_on, on_year, parse_season, to_md

SEED_PATH = PROJECT_ROOT / "data" / "products.json"
MAIN, SECOND = "主品种水果产区对比", "第一 二季度水果"
TASTE = ("aroma", "juice", "crisp", "soft", "melt", "flesh", "seed")       # 香气、汁水、脆度、软糯度、化渣、果肉颜色、籽

# 第二张表的行 → 第一张表里同一个单品产区的行
SAME = {4: 15, 5: 46, 6: 19, 7: 21, 11: 59, 20: 53, 21: 42, 24: 73, 30: 27, 32: 74}
# 只在第二张表里的：三级分类统一成第一张表的叫法，单品名补上品种，免得几行重名
ONLY = {2: ("沃柑", ""), 3: ("春见（耙耙柑）", ""), 8: ("蓝莓", ""), 9: ("枇杷", ""), 10: ("菠萝", ""),
        12: ("芒果", "海南芒果（金煌、贵妃）"), 13: ("车厘子", ""), 14: ("不知火（丑橘）", ""), 15: ("脐橙", ""), 16: ("夏黑葡萄", ""),
        17: ("车厘子", ""), 18: ("荔枝", "茂名特早熟荔枝（三月红等）"), 19: ("西瓜", ""), 22: ("枇杷", ""), 23: ("杨梅", ""),
        25: ("荔枝", "茂名荔枝（妃子笑、白糖罂）"), 26: ("桃", ""), 27: ("桃", ""), 28: ("杨梅", ""), 29: ("杨梅", ""),
        31: ("荔枝", "茂名荔枝（桂味、糯米糍）"), 33: ("车厘子", "")}
GROUP = {"枇杷": "仁果类", "车厘子": "核果类"}             # 两张表的二级分类不一样的，跟第一张
# 写法特殊、程序看不懂的上市期，按原文的意思改写
PLAIN = {(MAIN, 97): "8月底–9月25日", (SECOND, 21): "5月10日–5月底", (SECOND, 23): "5月15日–6月初", (SECOND, 30): "6月5日–7月上旬"}
IMPORTED = re.compile(r"智利|美国|新西兰|秘鲁|墨西哥|泰国|越南|马来西亚|厄瓜多尔|非洲|台湾")
CLAIM = re.compile(r"糖尿病|降血糖|抗癌|治疗|疗效")


def _text(value: Any) -> str:
    return re.sub(r"\s+", " ", str(value if value is not None else "")).strip()


def _number(value: Any) -> float | None:
    try:
        return float(value)          # 原表里有的数字存成了文字
    except (TypeError, ValueError):
        return None


def _cells(ws: Any, row: int, width: int) -> list[Any]:
    return [ws.cell(row, c).value for c in range(1, width + 1)]


def _season(text: str, plain: str = "", best: str = "") -> dict[str, Any]:
    found = parse_season(plain or text)
    if not found:
        raise ValueError(f"上市期「{text}」看不懂")
    season = {"text": text, **found}
    if best and best != "None":
        window = parse_season(best)
        season |= {"best_text": best, "best": [window["start"], window["end"]] if window else None}
    return season


def _taste(style: str, sugar: str, sugar_mid: Any, acid: str, acid_mid: Any, rest: Iterable[Any]) -> dict[str, Any]:
    s, a = _number(sugar_mid), _number(acid_mid)
    return {"style": style, "sugar": sugar, "sugar_mid": s, "acid": acid, "acid_mid": round(a * 100, 3) if a else None,
            "ratio": round(s / (a * 100), 1) if s and a else None, **{k: _text(v) for k, v in zip(TASTE, rest)}}


def _main_rows(ws: Any) -> dict[int, dict[str, Any]]:
    rows = {}
    for r in range(2, ws.max_row + 1):
        v = _cells(ws, r, 20)
        if not _text(v[2]):
            continue
        notes = []
        # 有 11 行从「香气」起整体少了一格：糖酸比是手填的数字，最后一格空着
        if not _text(v[19]) and _number(v[10]) is not None:
            v = [*v[:11], None, *v[11:19]]
            notes.append("原表这一行从「香气」起少填了一格，后面的内容都往左错了一列；这里已经挪回来，香气空着，请核对。")
        if CLAIM.search(_text(v[18]) + _text(v[19])):
            notes.append("原表这一行写了「适配糖尿病人」一类的功效说法，不能用在对外文案里。")
        rows[r] = {
            "id": f"a{r}", "category": "水果", "group": _text(v[0]), "variety": _text(v[1]), "name": _text(v[2]), "origin": _text(v[3]),
            "season": _season(_text(v[4]), PLAIN.get((MAIN, r), "")),
            "taste": _taste(_text(v[5]), _text(v[6]), v[7], _text(v[8]), v[9], v[11:18]),
            "points": _text(v[18]), "risk": _text(v[19]), "relay": "", "notes": notes,
            "source": f"《水果分级》{MAIN} 第 {r} 行",
        }
    return rows


def _second_rows(ws: Any) -> dict[int, dict[str, Any]]:
    rows = {}
    for r in range(2, ws.max_row + 1):
        v = _cells(ws, r, 22)
        if not _text(v[3]):
            continue
        variety, name = ONLY.get(r, ("", ""))
        texture = _text(v[16])           # 这张表把脆度和软糯度写在一格里
        rows[r] = {
            "id": f"b{r}", "category": "水果", "group": GROUP.get(variety, _text(v[1])), "variety": variety,
            "name": name or _text(v[3]), "origin": _text(v[4]),
            "season": _season(_text(v[6]), PLAIN.get((SECOND, r), ""), _text(v[7])),
            "taste": {**_taste(_text(v[8]), _text(v[9]), v[10], _text(v[11]), v[12], (v[14], v[15], "", "", v[17], v[18], v[19])),
                      "texture": texture},
            "points": f"品种：{_text(v[2])}", "risk": _text(v[21]), "relay": _text(v[20]),
            "notes": [], "source": f"《水果分级》第一二季度 第 {r} 行",
        }
    return rows


def _gap(a: str, b: str) -> int:
    """两个「月-日」隔几天，跨年也算近的那边。"""
    x, y = on_year(2027, to_md(a) or (1, 1)), on_year(2027, to_md(b) or (1, 1))
    days = abs((x - y).days)
    return min(days, 365 - days)


def _union(one: dict[str, Any], two: dict[str, Any]) -> tuple[str, str]:
    """两个窗口合起来：从先开始的那个起，到后结束的那个止。"""
    best: tuple[int, str, str] | None = None
    for start in (one["start"], two["start"]):
        day = on_year(2027, to_md(start) or (1, 1))
        ends = []
        for w in (one, two):
            window = Window(to_md(w["start"]) or (1, 1), to_md(w["end"]) or (12, 31))
            begin = next_on(window.start, day)
            ends.append(((next_on(window.end, begin) - day).days, w["end"]))
        length, end = max(ends)
        if best is None or length < best[0]:
            best = (length, start, end)
    assert best
    return best[1], best[2]


def _merge(one: dict[str, Any], two: dict[str, Any]) -> None:
    """第二张表里的同一个单品：补最佳赏味窗、错峰衔接；上市期和糖度对不上的留给选品部定。"""
    s1, s2 = one["season"], two["season"]
    s1 |= {"best_text": s2.get("best_text"), "best": s2.get("best")}
    if s1["start"] and max(_gap(s1["start"], s2["start"]), _gap(s1["end"], s2["end"])) > 15:
        one["notes"].append(f"两张表的上市期不一样：全年表写「{s1['text']}」，一二季度表写「{s2['text']}」。先按合起来的范围算，请选品部定。")
        s1["start"], s1["end"] = _union(s1, s2)
        s1["text"] = f"{s1['text']}；另一张表写 {s2['text']}"      # 条子画的是合起来的范围，字也要写全
    ranges = [[float(n) for n in re.findall(r"\d+(?:\.\d+)?", r["taste"]["sugar"])] for r in (one, two)]
    if all(len(r) == 2 for r in ranges) and (ranges[0][1] < ranges[1][0] or ranges[1][1] < ranges[0][0]):
        one["notes"].append(f"两张表的糖度对不上：全年表写 {one['taste']['sugar']}，一二季度表写 {two['taste']['sugar']}。先用全年表的，请选品部定。")
    one["relay"] = two["relay"]
    if two["risk"]:
        one["risk"] = "；".join(x for x in (one["risk"], two["risk"]) if x)
    one["source"] += f"，{two['source'].removeprefix('《水果分级》')}"


def read_table(path: Path) -> list[dict[str, Any]]:
    """读《水果分级》：两张表合成一份，每行带着原表的行号。"""
    book = load_workbook(path)           # 不用 data_only：要靠「糖酸比是不是公式」认出错位的行
    first, second = _main_rows(book[MAIN]), _second_rows(book[SECOND])
    for r, row in second.items():
        if r in SAME:
            _merge(first[SAME[r]], row)
    rows = [*first.values(), *(row for r, row in second.items() if r not in SAME)]
    for row in rows:
        row["imported"] = bool(IMPORTED.search(row["origin"]))
        # 选品部的说法：产地应季才算，大棚、温室抢早的不算；云南、海南冬天本来就长，不受影响
        row["season"]["forced"] = bool(re.search(r"设施|温室|大棚", row["name"])) and not re.search(r"云南|海南", row["origin"])
    return rows


def save_seed(rows: list[dict[str, Any]], source: str, path: Path = SEED_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = ",\n".join(json.dumps(r, ensure_ascii=False) for r in rows)
    path.write_text(f'{{"source": {json.dumps(source, ensure_ascii=False)}, "imported": "{date.today().isoformat()}", "rows": [\n{lines}\n]}}\n',
                    encoding="utf-8")


# ---------- 导出 ----------

FRUIT = [("二级分类", 10), ("三级分类（品种）", 14), ("核心单品", 20), ("核心产区", 20), ("上市时间（主销期）", 22), ("风味类型", 22),
         ("糖度区间（°Bx）", 10), ("糖度中值", 8), ("酸度区间（%）", 10), ("酸度中值", 8), ("糖酸比", 8), ("香气浓郁度", 8), ("汁水", 8), ("脆度", 8),
         ("软糯度", 8), ("化渣程度", 8), ("果肉颜色", 10), ("籽多少／籽软硬", 12), ("与同类差异看点", 34), ("采购提示／风险", 34)]
OTHER = [("二级分类", 12), ("三级分类（品种）", 14), ("核心单品", 22), ("核心产区", 24), ("上市时间（主销期）", 24), ("风味类型", 28), ("口感", 20),
         ("与同类差异看点", 40), ("采购提示／风险", 34)]
MARK = {"yes": "有", "hint": "线索", "none": "没有", "todo": "没查"}
_HEAD, _YES = PatternFill("solid", fgColor="14171A"), PatternFill("solid", fgColor="CFE7DD")
_LINE = Border(*[Side(style="thin", color="C9C7C0")] * 4)


def _fruit_cells(row: dict[str, Any]) -> list[Any]:
    t = row.get("taste") or {}
    sugar, acid = t.get("sugar_mid"), t.get("acid_mid")
    # 糖酸比写成数值：原表用的是公式，但微信、飞书里预览时公式格会是空的
    return [row["group"], row["variety"], row["name"], row["origin"], row["season"]["text"], t.get("style", ""), t.get("sugar", ""), sugar or "",
            t.get("acid", ""), acid / 100 if acid else "", t.get("ratio") or "", t.get("aroma", ""), t.get("juice", ""), t.get("crisp") or t.get("texture", ""),
            *(t.get(k, "") for k in ("soft", "melt", "flesh", "seed")), row.get("points", ""), row.get("risk", "")]


def _other_cells(row: dict[str, Any]) -> list[Any]:
    t = row.get("taste") or {}
    return [row["group"], row["variety"], row["name"], row["origin"], row["season"]["text"], t.get("style", ""), t.get("texture", ""),
            row.get("points", ""), row.get("risk", "")]


def _evidence(check: dict[str, Any]) -> str:
    """一格背书：有没有、是什么、谁的、哪年、来源网址。"""
    lines = [MARK[check["status"]]]
    for f in check["facts"][:3]:
        about = "，".join(str(x) for x in (f.get("holder"), f.get("year"), f.get("ref"), f.get("note")) if x)
        lines.append(f["text"] + (f"（{about}）" if about else "") + (f" {f['url']}" if f.get("url") else ""))
    return "\n".join(lines)


TOP = 3      # 表头在第几行：上面两行是标题和说明
SAME_COLS = 3   # 前三列（二级分类、品种、核心单品）相同的挨着放，合并成一格


def _grouped(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """同一个二级分类、同一个品种、同一个单品的行挨在一起，顺序按第一次出现的先后。"""
    order: dict[tuple[str, ...], int] = {}
    for r in rows:
        for depth in range(1, SAME_COLS + 1):
            order.setdefault(_key(r, depth), len(order))
    return sorted(rows, key=lambda r: tuple(order[_key(r, d)] for d in range(1, SAME_COLS + 1)))


def _key(row: dict[str, Any], depth: int) -> tuple[str, ...]:
    return tuple(str(row.get(k) or "") for k in ("group", "variety", "name")[:depth])


def _merge_same(ws: Any, count: int) -> None:
    """前三列上下相同的合并：「妮娜」只写一次，右边列出它的各个产区。左边一列不同，右边就不合并。"""
    first, last = TOP + 1, TOP + count
    breaks: set[int] = set()            # 在这些行前面断开
    for col in range(1, SAME_COLS + 1):
        start = first
        for r in range(first + 1, last + 2):
            same = r <= last and r not in breaks and ws.cell(r, col).value == ws.cell(start, col).value and ws.cell(r, col).value not in (None, "")
            if same:
                continue
            breaks.add(r)
            if r - 1 > start:
                ws.merge_cells(start_row=start, start_column=col, end_row=r - 1, end_column=col)
            start = r


def export(rows: list[dict[str, Any]], conditions: list[dict[str, str]], period: str, note: str = "", today: str = "") -> bytes:
    """按《水果分级》的列导出，后面接上八个条件和背书。一个品类一张表。
    每张表最上面一行写这是什么（选品表、哪个时段、哪个品类、怎么筛的、哪天导的），第二行说明怎么看，第三行才是列名。"""
    book = Workbook()
    book.remove(book.active)
    for category in dict.fromkeys(r["category"] for r in rows):
        base, cells = (FRUIT, _fruit_cells) if category == "水果" else (OTHER, _other_cells)
        heads = [*base, (f"满足几条（{period}）", 10), *((c["label"], 28) for c in conditions), ("待核对", 30), ("来源", 24)]
        ws = book.create_sheet(category)
        mine = _grouped([x for x in rows if x["category"] == category])
        title = "　".join(x for x in (f"选品表 · {category}", f"{period}", note, f"共 {len(mine)} 行", f"导出于 {today}" if today else "") if x)
        ws.append([title])
        ws.append(["一行是一个「单品 × 产区」。八个条件：有 = 有来源可查（绿色格）；线索 = 有说法但不算数；没有 = 查过没有；没查 = 还没查。"
                   "「满足几条」只在同一个品类里比，5 条以上值得细看。"])
        ws.append([h for h, _ in heads])
        for r, row in enumerate(mine, TOP + 1):
            pending = [*row.get("notes", []), *([] if row.get("confirmed", True) else ["agent 查的，还没人核对"])]
            ws.append([*cells(row), row["score"], *(_evidence(row["checks"][c["key"]]) for c in conditions), "\n".join(pending), row["source"]])
            for i, c in enumerate(conditions, len(base) + 2):
                if row["checks"][c["key"]]["status"] == "yes":
                    ws.cell(r, i).fill = _YES
            if category == "水果":
                ws.cell(r, 10).number_format = "0.00%"
        _merge_same(ws, len(mine))
        for i, (_, width) in enumerate(heads, 1):
            ws.column_dimensions[get_column_letter(i)].width = width
        for line in ws.iter_rows(min_row=TOP):
            for cell in line:
                cell.border, cell.alignment = _LINE, Alignment(vertical="center" if cell.column <= SAME_COLS else "top", wrap_text=True)
                if cell.data_type == "f":         # 内容有一部分来自网页：等号开头的也只当文字，不当公式
                    cell.data_type = "s"
        for cell in ws[TOP]:
            cell.font, cell.fill = Font(bold=True, color="FFFFFF"), _HEAD
            cell.alignment = Alignment(vertical="center", horizontal="center", wrap_text=True)
        ws.row_dimensions[TOP].height = 32
        last = get_column_letter(len(heads))
        ws.merge_cells(f"A1:{last}1")
        ws.merge_cells(f"A2:{last}2")
        ws["A1"].font = Font(bold=True, size=14)
        ws["A1"].alignment = Alignment(vertical="center")
        ws["A2"].font = Font(size=10, color="5F5E5A")
        ws["A2"].alignment = Alignment(vertical="center", wrap_text=True)
        ws.row_dimensions[1].height = 26
        ws.row_dimensions[2].height = 30
        ws.freeze_panes = f"D{TOP + 1}"
        ws.auto_filter.ref = f"A{TOP}:{last}{ws.max_row}"
        ws.print_title_rows = f"{TOP}:{TOP}"
    if not book.sheetnames:
        book.create_sheet("空")
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] != "import":
        sys.exit("用法：uv run python -m xuanpin.sheets import 水果分级.xlsx")
    path = Path(sys.argv[2]).expanduser()
    rows = read_table(path)
    save_seed(rows, path.name)
    print(f"导入 {len(rows)} 行到 {SEED_PATH.relative_to(PROJECT_ROOT)}，其中 {sum(bool(r['notes']) for r in rows)} 行有要核对的地方：")
    for r in rows:
        for note in r["notes"]:
            print(f"  {r['name']}：{note}")


if __name__ == "__main__":
    main()
