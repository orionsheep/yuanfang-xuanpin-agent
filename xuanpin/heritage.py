"""全国非遗食材目录：选品部给的供应商名单（地区、非遗产品、等级、供应商、联系方式、供货范围、适合渠道）。

导入：uv run python -m xuanpin.heritage import 全国非遗食材目录.xlsx
画布上按品类摆成供应商区，和选品表里同名的单品连线。
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from .config import PROJECT_ROOT

HERITAGE_PATH = PROJECT_ROOT / "data" / "heritage.json"

COLUMNS = {"地区": "region", "非遗产品": "product", "品类": "kind", "非遗等级": "level", "供应商 / 合作社名称": "supplier",
           "联系电话": "phone", "详细地址": "address", "供货范围": "scope", "适合渠道": "channels"}

# 目录里的「品类」写法很散，归到选品表的一级品类
_CATEGORY = [("水果", "水果"), ("干果", "水果"), ("茶", "茶饮"), ("禽", "肉"), ("猪", "肉"), ("牛", "肉"), ("羊", "肉"), ("肉", "肉"),
             ("腊", "肉"), ("海", "海鲜"), ("水产", "海鲜"), ("河鲜", "海鲜"), ("蔬", "蔬菜"), ("根茎", "蔬菜"), ("菌", "蔬菜"),
             ("米", "粮油"), ("粮", "粮油"), ("醋", "粮油"), ("调味", "粮油"), ("油", "粮油"), ("酱", "粮油")]


def category_of(kind: str) -> str:
    return next((cat for word, cat in _CATEGORY if word in kind), "其他")


def level_rank(level: str) -> int:
    """国家级 3、省级 2、市级 1。"""
    return 3 if "国家" in level else 2 if "省" in level else 1


def import_xlsx(path: Path) -> list[dict[str, Any]]:
    from openpyxl import load_workbook

    ws = load_workbook(path, read_only=True, data_only=True).worksheets[0]
    rows = ws.iter_rows(values_only=True)
    head = [str(c or "").strip() for c in next(rows)]
    missing = [k for k in COLUMNS if k not in head]
    if missing:
        raise SystemExit(f"表头里没有：{'、'.join(missing)}")
    items = []
    for i, row in enumerate(rows, start=2):
        rec = {COLUMNS[k]: re.sub(r"\s+", " ", str(row[head.index(k)] or "")).strip() for k in COLUMNS}
        if not rec["product"]:
            continue
        rec.update(id=f"h{i}", category=category_of(rec["kind"]), rank=level_rank(rec["level"]))
        items.append(rec)
    return items


def load() -> list[dict[str, Any]]:
    if not HERITAGE_PATH.exists():
        return []
    return json.loads(HERITAGE_PATH.read_text(encoding="utf-8")).get("items", [])


def _key(text: str) -> str:
    return re.sub(r"[（(].*?[）)]|\s", "", text)


def link_rows(items: list[dict[str, Any]], rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """目录里的产品和选品表里的单品对上名字的，记下行 id：「深州蜜桃」对「深州蜜桃」，「赣南脐橙」对「赣南脐橙」。"""
    out = []
    for it in items:
        p = _key(it["product"])
        hits = [r["id"] for r in rows if p and (p in _key(r["name"]) or _key(r["name"]) in p)]
        out.append({**it, "rows": hits})
    return out


def main() -> None:
    if len(sys.argv) != 3 or sys.argv[1] != "import":
        raise SystemExit("用法：python -m xuanpin.heritage import 全国非遗食材目录.xlsx")
    items = import_xlsx(Path(sys.argv[2]).expanduser())
    lines = ",\n".join(json.dumps(it, ensure_ascii=False) for it in items)
    HERITAGE_PATH.write_text(f'{{"source": "全国非遗食材目录.xlsx", "items": [\n{lines}\n]}}\n', encoding="utf-8")
    print(f"导入 {len(items)} 条 → {HERITAGE_PATH.relative_to(PROJECT_ROOT)}")


if __name__ == "__main__":
    main()
