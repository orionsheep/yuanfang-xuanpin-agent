"""无限画布：每个调研会话一张，Agent 用 draw_board 往上建节点和连线，页面上可以拖动、导出。

存在 output/boards/<会话编号>.json：
{"title": 标题, "updated": 时间, "nodes": [{id, text, note, parent, color, rid?, x?, y?}], "links": [{from, to, text}]}
节点靠 parent 连成树（页面按树自动排版）；links 是树以外的连线。x、y 是同事拖过的位置，没拖过的由页面排。
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

MAX_NODES = 400
MAX_LINKS = 200
COLORS = ["gray", "red", "orange", "yellow", "green", "blue", "purple"]
_SID = re.compile(r"^[\w-]{1,80}$")

NODE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "id": {"type": "string", "maxLength": 60, "description": "节点编号，自己起，同一张画布里不重复，如「nina」「nina-dandong」。写已有的编号就是改那个节点"},
        "text": {"type": "string", "maxLength": 40, "description": "节点上的大字，短，如「妮娜」「丹东东港」"},
        "note": {"type": "string", "maxLength": 200, "description": "节点上的小字，可选，如上市期、满足几条、一句看点"},
        "parent": {"type": "string", "maxLength": 60, "description": "挂在哪个节点下面（它的编号）；不写就是一个新的根"},
        "color": {"type": "string", "enum": COLORS, "description": "颜色，可选：同一类的用同一种颜色"},
    },
    "required": ["id"],
}

BOARD_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "maxLength": 40, "description": "画布标题，如「草莓品种和产区」"},
        "mode": {"type": "string", "enum": ["add", "replace"], "description": "add（默认）= 在现有画布上加和改；replace = 清空重画"},
        "nodes": {"type": "array", "items": NODE_SCHEMA, "maxItems": 200, "description": "要加或改的节点；按 parent 自动排成树，不用写位置"},
        "links": {"type": "array", "maxItems": 100, "description": "树以外的连线，如「接档」「同一家供应商」",
                  "items": {"type": "object", "properties": {"from": {"type": "string"}, "to": {"type": "string"}, "text": {"type": "string", "maxLength": 20}},
                            "required": ["from", "to"]}},
        "remove": {"type": "array", "items": {"type": "string"}, "maxItems": 200, "description": "要删掉的节点编号，连同它下面挂的"},
        "products": {"type": "object", "description": "直接把选品表里的行摆上画布：按 二级分类 → 品种 → 产区 分好层，同一个品种只出现一次。"
                     "写 ids（search_products 给的编号）或者和 search_products 一样的筛选条件",
                     "properties": {"ids": {"type": "array", "items": {"type": "string"}, "maxItems": 300},
                                    "keyword": {"type": "string"}, "category": {"type": "string"},
                                    "conditions": {"type": "array", "items": {"type": "string"}}, "in_season": {"type": "boolean"},
                                    "under": {"type": "string", "description": "挂在哪个节点下面；不写就新建一个以标题为名的根"}}},
    },
}


class BoardError(Exception):
    pass


def _clean(value: Any, limit: int) -> str:
    return re.sub(r"[\x00-\x08\x0b-\x1f]", "", str(value or "")).strip()[:limit]


def empty() -> dict[str, Any]:
    return {"title": "", "updated": "", "nodes": [], "links": []}


class Boards:
    def __init__(self, output_dir: Path) -> None:
        self.dir = output_dir / "boards"

    def _path(self, sid: str) -> Path:
        if not _SID.match(sid or ""):
            raise BoardError("会话编号不对。")
        return self.dir / f"{sid}.json"

    def get(self, sid: str) -> dict[str, Any]:
        path = self._path(sid)
        if not path.exists():
            return empty()
        try:
            return json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return empty()

    def _save(self, sid: str, board: dict[str, Any]) -> None:
        board["updated"] = datetime.now().isoformat(timespec="seconds")
        self.dir.mkdir(parents=True, exist_ok=True)
        path = self._path(sid)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(board, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(path)

    def move(self, sid: str, positions: dict[str, Any], reset: bool = False) -> dict[str, Any]:
        """同事拖了节点：记下位置。reset 把位置都清掉，回到自动排版。"""
        board = self.get(sid)
        for node in board["nodes"]:
            if reset:
                node.pop("x", None)
                node.pop("y", None)
            p = positions.get(node["id"])
            if isinstance(p, (list, tuple)) and len(p) == 2 and all(isinstance(v, (int, float)) for v in p):
                node["x"], node["y"] = round(float(p[0]), 1), round(float(p[1]), 1)
        self._save(sid, board)
        return board

    def drop(self, sid: str, trash: Path) -> None:
        path = self._path(sid)
        if path.exists():
            trash.mkdir(parents=True, exist_ok=True)
            path.replace(trash / f"board-{sid}.json")

    def apply(self, sid: str, args: dict[str, Any], rows: list[dict[str, Any]] | None = None) -> dict[str, Any]:
        """Agent 画画布。rows 是 products 挑出来的选品表行（由调用方查好）。返回改了什么，给模型看。"""
        board = empty() if args.get("mode") == "replace" else self.get(sid)
        if args.get("title"):
            board["title"] = _clean(args["title"], 40)
        nodes = {n["id"]: n for n in board["nodes"]}
        warnings: list[str] = []
        added = updated = 0

        removed = 0
        gone = {_clean(x, 60) for x in args.get("remove") or []}
        while gone:                                    # 连同挂在下面的一起删
            removed += sum(1 for x in gone if x in nodes)
            for x in gone:
                nodes.pop(x, None)
            gone = {n["id"] for n in nodes.values() if n.get("parent") and n["parent"] not in nodes}

        def put(spec: dict[str, Any]) -> None:
            nonlocal added, updated
            nid = _clean(spec.get("id"), 60)
            if not nid:
                warnings.append("有个节点没写 id，跳过了。")
                return
            node = nodes.get(nid)
            if node is None:
                if len(nodes) >= MAX_NODES:
                    warnings.append(f"画布最多 {MAX_NODES} 个节点，「{nid}」没加上。")
                    return
                if not _clean(spec.get("text"), 40):
                    warnings.append(f"新节点「{nid}」没写 text，跳过了。")
                    return
                node = nodes[nid] = {"id": nid, "text": ""}
                added += 1
            else:
                updated += 1
            for key, limit in (("text", 40), ("note", 200)):
                if key in spec and spec[key] is not None:
                    node[key] = _clean(spec[key], limit)
            if "parent" in spec:
                node["parent"] = _clean(spec["parent"], 60) or None
            if spec.get("color") in COLORS:
                node["color"] = spec["color"]
            if spec.get("rid"):
                node["rid"] = spec["rid"]

        for spec in args.get("nodes") or []:
            if isinstance(spec, dict):
                put(spec)
        if rows:
            for spec in product_nodes(rows, (args.get("products") or {}).get("under") or "", board["title"], nodes):
                put(spec)

        # parent 要指向存在的节点，也不能绕成圈
        for node in nodes.values():
            parent = node.get("parent")
            if parent and parent not in nodes:
                warnings.append(f"「{node['id']}」的 parent「{parent}」不存在，先放成根。")
                node["parent"] = None
        for node in nodes.values():
            seen, at = {node["id"]}, node.get("parent")
            while at:
                if at in seen:
                    warnings.append(f"「{node['id']}」的 parent 绕成了圈，先放成根。")
                    node["parent"] = None
                    break
                seen.add(at)
                at = nodes[at].get("parent")

        links = {(x["from"], x["to"]): x for x in board["links"] if x["from"] in nodes and x["to"] in nodes}
        for spec in args.get("links") or []:
            a, b = _clean(spec.get("from"), 60), _clean(spec.get("to"), 60)
            if a not in nodes or b not in nodes:
                warnings.append(f"连线 {a} → {b} 有一头不存在，没连上。")
                continue
            if len(links) >= MAX_LINKS:
                warnings.append(f"连线最多 {MAX_LINKS} 条。")
                break
            links[(a, b)] = {"from": a, "to": b, "text": _clean(spec.get("text"), 20)}

        board["nodes"] = list(nodes.values())
        board["links"] = list(links.values())
        self._save(sid, board)
        out: dict[str, Any] = {"title": board["title"], "nodes": len(nodes), "links": len(links), "added": added, "updated": updated, "removed": removed}
        if warnings:
            out["warnings"] = warnings[:20]
        return out


def _slug(text: str) -> str:
    return re.sub(r"[\s/\\]+", "-", text)[:40]


def product_nodes(rows: list[dict[str, Any]], under: str, title: str, nodes: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """选品表的行 → 节点：根 → 二级分类（不止一个时）→ 品种 → 产区。品种名相同的只建一个节点。"""
    out: list[dict[str, Any]] = []
    root = under if under in nodes else ""
    if not root:
        root = "p-root"
        out.append({"id": root, "text": title or "选品表", "color": "gray"})
    groups = list(dict.fromkeys(r.get("group") or "其他" for r in rows))
    palette = ["green", "orange", "blue", "purple", "red", "yellow"]
    for gi, group in enumerate(groups):
        color = palette[gi % len(palette)]
        top = root
        if len(groups) > 1:
            top = f"p-g-{_slug(group)}"
            out.append({"id": top, "text": group, "parent": root, "color": color})
        mine = [r for r in rows if (r.get("group") or "其他") == group]
        for variety in dict.fromkeys(r.get("variety") or r["name"] for r in mine):
            vid = f"p-v-{_slug(variety)}"
            kids = [r for r in mine if (r.get("variety") or r["name"]) == variety]
            out.append({"id": vid, "text": variety, "note": f"{len(kids)} 个产区", "parent": top, "color": color})
            for r in kids:
                season = (r.get("season") or {}).get("text") or ""
                note = "｜".join(x for x in (r["name"], season, f"满足 {r.get('score', 0)} 条") if x)
                out.append({"id": f"p-r-{r['id']}", "text": r.get("origin") or r["name"], "note": note, "parent": vid, "color": color, "rid": r["id"]})
    return out
