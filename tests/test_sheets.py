"""《水果分级》导入：错位的行、两张表合并、写得不一样的地方。"""

import json

from openpyxl import Workbook

from xuanpin.season import parse_season
from xuanpin.sheets import MAIN, SECOND, SEED_PATH, read_table


def sheet(tmp_path, main=(), second=()):
    book = Workbook()
    one, two = book.active, book.create_sheet(SECOND)
    one.title = MAIN
    for ws, rows in ((one, main), (two, second)):
        ws.cell(1, 1, "表头")
        for r, values in rows:
            for c, value in enumerate(values, 1):
                ws.cell(r, c, value)
    path = tmp_path / "分级.xlsx"
    book.save(path)
    return read_table(path)


NAVEL = ["柑橘类", "脐橙", "赣南脐橙", "江西赣州", "11月–次年1月", "酸甜平衡", "12–15", "13.5", "0.7–1.1", "0.009", "=H15/(J15*100)",
         "高", "多", "中", "低", "中", "橙色", "少籽", "体量最大", "别用陈果"]
NAVEL2 = ["Q1", "柑橘类", "脐橙", "赣南脐橙", "江西赣州", "1–2月", "11月上旬–次年2月", "1月上–1月下", "酸甜", "16–18", 17, "0.7", 0.007,
          "=K4/(M4*100)", "高", "多", "脆", "中", "橙", "少", "3月接伦晚", "皮薄怕压"]


def test_a_normal_row(tmp_path):
    [row] = sheet(tmp_path, [(15, NAVEL)])
    assert (row["id"], row["name"], row["origin"], row["points"], row["risk"]) == ("a15", "赣南脐橙", "江西赣州", "体量最大", "别用陈果")
    assert row["taste"]["aroma"] == "高" and row["taste"]["seed"] == "少籽"
    assert row["taste"]["ratio"] == 15.0            # 原表里的数字存成了文字，也要算得出来
    assert row["season"]["start"] == "11-01" and not row["notes"] and not row["imported"]


def test_a_shifted_row_is_moved_back_and_marked(tmp_path):
    shifted = [*NAVEL[:10], 15, *NAVEL[12:]]        # 香气漏填，后面整体往左一格，糖酸比是手填的数
    [row] = sheet(tmp_path, [(15, shifted)])
    assert row["taste"]["aroma"] == "" and row["taste"]["juice"] == "多" and row["points"] == "体量最大" and row["risk"] == "别用陈果"
    assert "错了一列" in row["notes"][0]


def test_same_product_in_both_sheets_is_merged_and_conflicts_are_noted(tmp_path):
    [row] = sheet(tmp_path, [(15, NAVEL)], [(4, NAVEL2)])
    assert row["season"]["text"].startswith("11月–次年1月；另一张表写 11月") and (row["season"]["start"], row["season"]["end"]) == ("11-01", "02-28")
    assert row["season"]["best"] == ["01-01", "01-31"] and row["relay"] == "3月接伦晚" and row["risk"] == "别用陈果；皮薄怕压"
    assert row["taste"]["sugar"] == "12–15"         # 不一样的用第一张，但要写出来让选品部定
    assert len(row["notes"]) == 2 and "上市期" in row["notes"][0] and "糖度" in row["notes"][1]


def test_greenhouse_imported_and_health_claims(tmp_path):
    cherry = [*NAVEL2[:2], "樱桃", "大连设施大樱桃", "辽宁大连", *NAVEL2[5:]]
    kiwi = [*NAVEL[:2], "猕猴桃", "新西兰", *NAVEL[4:18], "低糖适配糖尿病人", "贵"]
    rows = {r["name"]: r for r in sheet(tmp_path, [(90, kiwi)], [(13, cherry)])}
    assert rows["大连设施大樱桃"]["season"]["forced"] and rows["大连设施大樱桃"]["variety"] == "车厘子"
    assert rows["猕猴桃"]["imported"] and "不能用在对外文案里" in rows["猕猴桃"]["notes"][0]


def test_the_imported_table():
    rows = json.loads(SEED_PATH.read_text(encoding="utf-8"))["rows"]
    assert len(rows) == 120 and len({r["id"] for r in rows}) == 120 and len({r["name"] for r in rows}) == 120
    for r in rows:
        assert r["name"] and r["origin"] and r["variety"] and r["group"] and r["taste"]["ratio"], r["name"]
        assert r["season"]["start"] or r["season"]["all_year"], r["name"]
        # 程序看不懂的四条是人改写的，其余的要和原文对得上
        if r["id"] not in ("a27", "a42", "a97", "b23") and not any("上市期" in n for n in r["notes"]):
            assert parse_season(r["season"]["text"])["start"] == r["season"]["start"], r["name"]
