"""无限画布：小河豚建节点、摆选品表（同一个品种只出现一次）、删、记位置、接口；Excel 里同一个品种合并成一格。不联网，不花钱。"""

import asyncio
import io
import json
from datetime import date

import pytest
from openpyxl import load_workbook
from starlette.testclient import TestClient

from xuanpin.boards import BoardError, Boards
from xuanpin.config import load_settings
from xuanpin.guard import Access
from xuanpin.products import Products, table
from xuanpin.season import period_of
from xuanpin.server import create_app
from xuanpin.sheets import export

TODAY = date(2026, 12, 17)


def settings(tmp_path):
    base = load_settings()
    return type(base)(**{**base.__dict__, "output_dir": tmp_path})


def strawberries(tmp_path):
    return [r for r in table(Products(tmp_path), period_of(TODAY, 12), TODAY) if "草莓" in r["name"] + r["variety"]]


def test_nodes_tree_and_links(tmp_path):
    boards = Boards(tmp_path)
    out = boards.apply("s1", {"title": "草莓", "nodes": [
        {"id": "nina", "text": "妮娜", "color": "red"},
        {"id": "nina-dd", "text": "丹东东港", "parent": "nina", "note": "12–5 月"},
        {"id": "orphan", "text": "孤儿", "parent": "nobody"},
        {"id": "notext"},
    ], "links": [{"from": "nina-dd", "to": "orphan", "text": "接档"}, {"from": "nina", "to": "ghost"}]})
    assert out["added"] == 3 and out["links"] == 1
    assert any("nobody" in w for w in out["warnings"]) and any("notext" in w for w in out["warnings"]) and any("ghost" in w for w in out["warnings"])
    board = boards.get("s1")
    by = {n["id"]: n for n in board["nodes"]}
    assert board["title"] == "草莓" and by["nina-dd"]["parent"] == "nina" and by["orphan"]["parent"] is None

    # 改、绕圈、删（连同下面挂的）
    out = boards.apply("s1", {"nodes": [{"id": "nina", "parent": "nina-dd"}]})
    assert any("圈" in w for w in out["warnings"])
    out = boards.apply("s1", {"remove": ["nina"]})
    assert out["removed"] == 2 and {n["id"] for n in boards.get("s1")["nodes"]} == {"orphan"} and out["links"] == 0
    assert boards.apply("s1", {"mode": "replace", "nodes": [{"id": "a", "text": "A"}]})["nodes"] == 1


def test_products_variety_once(tmp_path):
    rows = strawberries(tmp_path)
    assert len(rows) >= 2
    boards = Boards(tmp_path)
    boards.apply("s2", {"title": "草莓产区", "products": {"keyword": "草莓"}}, rows)
    nodes = boards.get("s2")["nodes"]
    varieties = [n for n in nodes if n["id"].startswith("p-v-")]
    assert len({n["text"] for n in varieties}) == len(varieties) == len({r["variety"] for r in rows})
    leaves = [n for n in nodes if n.get("rid")]
    assert len(leaves) == len(rows) and all(n["parent"].startswith("p-v-") for n in leaves)
    boards.apply("s2", {"products": {}}, rows)                  # 再摆一次不重复
    assert len(boards.get("s2")["nodes"]) == len(nodes)


def test_positions_and_bad_sid(tmp_path):
    boards = Boards(tmp_path)
    boards.apply("s3", {"nodes": [{"id": "a", "text": "A"}]})
    assert boards.move("s3", {"a": [10, 20.5], "zz": [1, 1]})["nodes"][0] | {} == {"id": "a", "text": "A", "x": 10.0, "y": 20.5}
    assert "x" not in boards.move("s3", {}, reset=True)["nodes"][0]
    with pytest.raises(BoardError):
        boards.get("../etc")


def test_draw_board_tool(tmp_path, monkeypatch):
    import xuanpin.tools as tools
    s = settings(tmp_path)
    monkeypatch.setattr(tools, "load_settings", lambda: s)
    draw = tools._draw_board("trace_x")
    out = asyncio.run(draw.handler({"title": "草莓", "products": {"keyword": "草莓", "month": 12}}))
    data = json.loads(out["content"][0]["text"])
    assert data["nodes"] > 1 and "#board/trace_x" in data["how"]
    bad = asyncio.run(draw.handler({"products": {"keyword": "没有这种东西"}}))
    assert bad["is_error"]


def test_board_route(tmp_path):
    s = settings(tmp_path)
    with TestClient(create_app(s, access=Access()), base_url="http://127.0.0.1:8765") as client:
        sid = client.get("/api/sessions").json()["sessions"]
        assert client.get("/api/sessions/nope/board").status_code == 404
    traces = s.output_dir / "traces"
    traces.mkdir(parents=True, exist_ok=True)
    (traces / "trace_20261217_000000.jsonl").write_text("")
    Boards(s.output_dir).apply("trace_20261217_000000", {"nodes": [{"id": "a", "text": "A"}]})
    with TestClient(create_app(s, access=Access()), base_url="http://127.0.0.1:8765") as client:
        got = client.get("/api/sessions/trace_20261217_000000/board")
        assert got.status_code == 200 and got.json()["nodes"][0]["text"] == "A", sid
        moved = client.post("/api/sessions/trace_20261217_000000/board", json={"positions": {"a": [5, 6]}})
        assert moved.json()["nodes"][0]["x"] == 5


def test_excel_merges_same_variety(tmp_path):
    rows = strawberries(tmp_path)
    shuffled = rows[1:] + rows[:1]
    book = load_workbook(io.BytesIO(export(shuffled, [], "12 月")))
    ws = book["水果"]
    merged = [str(r) for r in ws.merged_cells.ranges]
    variety_rows = [ws.cell(r, 2).value for r in range(4, 4 + len(rows))]
    shown = [v for v in variety_rows if v]
    assert len(shown) == len(set(shown)) == len({r["variety"] for r in rows})     # 每个品种只写一次
    assert any(m.startswith("B4:") for m in merged) or len(shown) == len(rows)
