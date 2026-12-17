"""选品表的三个工具背后的活：查表、查背书名录、填表。参数格式和给模型看的文字都在这里。"""

from __future__ import annotations

from datetime import date
from typing import Any
from urllib.parse import urlencode

from ..config import Settings
from ..credentials import firm_search, geo_ref, geo_search, panda_search, registers, stars_text
from ..products import CATEGORIES, CONDITIONS, STATUS_WORDS, TYPE_WORDS, ProductError, Products, brief, search, table
from ..season import TERMS, period_of

MAX_ROWS = 40          # 一次最多给模型看这么多行
MAX_SAVE = 20          # 一次最多填这么多行
MAX_HITS = 60          # 每个关键词最多给这么多条地标、这么多条熊猫指南：要能把一个单品的产区列全

SEARCH_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "keyword": {"type": "string", "description": "单品、品种或产区，如 红美人、象山；不写就是全部"},
        "category": {"type": "string", "enum": list(CATEGORIES)},
        "month": {"type": "integer", "minimum": 1, "maximum": 12, "description": "看哪个月当季，不写就是本月"},
        "term": {"type": "string", "enum": list(TERMS), "description": "看哪个节气当季，和 month 二选一"},
        "in_season": {"type": "boolean", "description": "只要产地应季的"},
        "conditions": {"type": "array", "items": {"type": "string", "enum": [c["label"] for c in CONDITIONS.values()]}, "description": "必须满足的条件"},
    },
}

EXPORT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        **SEARCH_SCHEMA["properties"],
        "ids": {"type": "array", "items": {"type": "string"}, "maxItems": 500,
                "description": "只导这几行（search_products 给的编号，如 a10）。写了就不看上面的筛选条件"},
        "note": {"type": "string", "maxLength": 80, "description": "写进表格标题的一句话，说明这是什么，如「苹果全年高端产区」"},
    },
}

LOOKUP_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "keywords": {"type": "array", "items": {"type": "string"}, "minItems": 1, "maxItems": 8,
                     "description": "单品名、别名或地名，每个分开查，如 [\"菜心\", \"菜薹\", \"连州\"]"},
        "exclude": {"type": "array", "items": {"type": "string"}, "maxItems": 20,
                    "description": "名字里带这些词的不要，用来去掉字面沾边的别的东西。如查「桃」时写 [\"猕猴桃\", \"核桃\", \"樱桃\", \"杨桃\"]"},
    },
    "required": ["keywords"],
}

SAVE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "rows": {
            "type": "array", "minItems": 1, "maxItems": MAX_SAVE,
            "description": "一个「单品 × 产区」一行",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string", "description": "表里已有的行写它的编号（如 a10），只补背书；新的一行不写"},
                    "different": {"type": "boolean", "description": "提示表里有相近的行、而你确认不是一回事时才写 true"},
                    "name": {"type": "string", "description": "产区加单品，如 连州菜心"},
                    "category": {"type": "string", "enum": list(CATEGORIES)},
                    "group": {"type": "string", "description": "大类，如 叶菜、禽、醋"},
                    "variety": {"type": "string", "description": "单品，同一次里写法要一样，如 菜心"},
                    "origin": {"type": "string", "description": "核心产区，具体到县，如 广东清远连州"},
                    "season": {"type": "string", "description": "产地的上市期，如 11月–次年2月、10月下旬–12月（主销11–12月）、全年"},
                    "greenhouse": {"type": "boolean", "description": "靠大棚、温室抢早上市的写 true"},
                    "taste": {"type": "object", "properties": {
                        "style": {"type": "string", "description": "风味，如 清甜、微苦回甘"},
                        "texture": {"type": "string", "description": "口感，如 脆嫩、粉糯"},
                        "sugar": {"type": "string", "description": "糖度 °Bx，有实测或标准才写"},
                        "acid": {"type": "string", "description": "酸度 %，有实测或标准才写"},
                    }},
                    "points": {"type": "string", "description": "看点：种植历史、为什么这里的好，80 字以内"},
                    "risk": {"type": "string", "description": "风险：货架期、坏果、假冒、断档等，60 字以内"},
                    "relay": {"type": "string", "description": "它下市以后谁来接档，没有就不写"},
                    "credentials": {
                        "type": "array",
                        "description": "背书。查过的都要写，没有的写「没查到」，下次就不用再查",
                        "items": {
                            "type": "object",
                            "properties": {
                                "type": {"type": "string", "enum": list(TYPE_WORDS)},
                                "status": {"type": "string", "enum": list(STATUS_WORDS), "description": "有：有来源能证明。线索：供应商自己说的、只沾边的。没查到：查过没有"},
                                "name": {"type": "string", "description": "叫什么：地标和熊猫指南照抄 lookup_credentials 给的名字；供应商写企业全名，一条只写一家；获奖写奖项名"},
                                "holder": {"type": "string", "description": "是谁的：申请人、保护单位、获奖或供货的企业"},
                                "year": {"type": "integer", "description": "哪一年"},
                                "note": {"type": "string", "description": "补充说明，如 只管某个镇、要向供应商要哪张证"},
                                "url": {"type": "string", "description": "来源网址。除了地标和熊猫指南，写「有」必须带"},
                            },
                            "required": ["type", "status"],
                        },
                    },
                    "sources": {"type": "array", "items": {"type": "string"}, "description": "产区、上市期、口味的来源网址"},
                },
            },
        },
    },
    "required": ["rows"],
}


def look(settings: Settings, args: dict[str, Any], today: date) -> str:
    """在选品表里找。"""
    month = args.get("month")
    try:
        period = period_of(today, int(month) if month else None, args.get("term") or None)
    except (TypeError, ValueError) as exc:
        raise ProductError(str(exc)) from None
    hits = search(Products(settings.output_dir), period, today, keyword=str(args.get("keyword") or ""), category=str(args.get("category") or ""),
                  conditions=args.get("conditions") or [], in_season=bool(args.get("in_season")))
    if not hits:
        return f"选品表里没有对得上的（按{period.label}看）。没有不代表不存在，可以去查了填进来。"
    head = f"按{period.label}看，找到 {len(hits)} 行，满足条数多的在前" + (f"，先给前 {MAX_ROWS} 行，要看别的就把条件收窄" if len(hits) > MAX_ROWS else "") + "："
    return "\n".join([head, *map(brief, hits[:MAX_ROWS])])


def _geo_line(e: dict[str, Any]) -> str:
    firms = e.get("firms") or []
    more = f" 等 {e['firm_count']} 家" if firms and e.get("firm_count", 0) > 4 else ""
    return "｜".join(x for x in (e["name"], e["province"], f"申请人 {e['holder']}" if e["holder"] else "", geo_ref(e), e["date"][:4], e["url"],
                                f"获准使用的企业：{'、'.join(firms[:4])}{more}" if firms else "") if x)


def _panda_line(e: dict[str, Any]) -> str:
    months = "、".join(map(str, e["months"]))
    name = f"{e['brand']}（{e['variety']}）" if e["variety"] else e["brand"]
    return "｜".join(x for x in (name, stars_text(e["stars"]), e["area"], e["company"], f"{months} 月" if months else "", e["url"]) if x)


def lookup(args: dict[str, Any]) -> str:
    """在两份完整的名录里查。"""
    words = [str(w).strip() for w in args.get("keywords") or [] if str(w).strip()]
    if not words:
        raise ProductError("keywords 不能是空的。")
    drop = [str(w).strip() for w in args.get("exclude") or [] if str(w).strip()]
    keep = lambda e, *keys: not any(d in str(e.get(k, "")) for d in drop for k in keys)  # noqa: E731
    geo, panda = registers()
    out = [f"这是两份完整的名录：国家地理标志 {geo} 个、熊猫指南 2026 榜单 {panda} 个。这里没有，就是没有。"]
    for word in words[:8]:
        found = (("国家地标", [e for e in geo_search(word) if keep(e, "name")], _geo_line),
                 ("熊猫指南", [e for e in panda_search(word) if keep(e, "brand", "variety", "kind")], _panda_line))
        for title, hits, line in found:
            if not hits:
                out.append(f"\n{title}里没有「{word}」。")
                continue
            out.append(f"\n{title}里和「{word}」有关的 {len(hits)} 条" + (f"，先给 {MAX_HITS} 条，加上地名可以收窄" if len(hits) > MAX_HITS else "") + "：")
            out += [f"- {line(e)}" for e in hits[:MAX_HITS]]
        firms = firm_search(word)
        if firms:
            out.append(f"\n国家的专用标志企业名单里，名字带「{word}」的企业 {len(firms)} 家" + (f"，先给 {MAX_HITS} 家" if len(firms) > MAX_HITS else "") + "：")
            out += [f"- {firm}｜获准使用：{'、'.join(marks)}" for firm, marks in list(firms.items())[:MAX_HITS]]
    return "\n".join(out)


def fill(settings: Settings, args: dict[str, Any], today: date, trace: str = "") -> dict[str, Any]:
    """填表：能存的先存，存不了的说清原因。row 是第几行，页面靠它把结果和填的内容对上。"""
    rows = args.get("rows")
    if not isinstance(rows, list) or not rows:
        raise ProductError("rows 要是一个列表，一个「单品 × 产区」一行。")
    store, saved, failed = Products(settings.output_dir), [], []
    for number, raw in enumerate(rows[:MAX_SAVE], 1):
        try:
            saved.append({"row": number, **store.save(raw, trace)})
        except ProductError as exc:
            failed.append({"row": number, "name": str(raw.get("name") or raw.get("id") or "") if isinstance(raw, dict) else "", "error": str(exc)})
    if len(rows) > MAX_SAVE:
        failed.append({"row": MAX_SAVE + 1, "name": f"第 {MAX_SAVE + 1} 行以后", "error": f"一次最多填 {MAX_SAVE} 行，剩下的再调用一次。"})
    by_id = {r["id"]: r for r in table(store, period_of(today), today)}
    out: dict[str, Any] = {"saved": []}
    for done in saved:
        row = by_id[done["id"]]
        out["saved"].append({
            **{k: done[k] for k in ("row", "id", "name", "new")}, "now": brief(row),
            # 下面这些给页面用：页面只看会话记录就能把这一行画出来，不用再去查表
            **{k: row[k] for k in ("by", "category", "variety", "origin", "score")}, "season": row["season"]["text"],
            "checks": {k: c["status"] for k, c in row["checks"].items()},
            **{k: done[k] for k in ("warnings", "lowered") if done[k]},
        })
    if failed:
        out["failed"] = failed
    return out


def pick_rows(settings: Settings, args: dict[str, Any], today: date) -> tuple[list[dict[str, Any]], list[str]]:
    """按 ids 或筛选条件（和 search_products 一样）挑出选品表里的行；返回 (行, 没找到的编号)。"""
    month = args.get("month")
    try:
        period = period_of(today, int(month) if month else None, args.get("term") or None)
    except (TypeError, ValueError) as exc:
        raise ProductError(str(exc)) from None
    want = [str(x) for x in args.get("ids") or [] if str(x).strip()]
    if want:
        by_id = {r["id"]: r for r in table(Products(settings.output_dir), period, today)}
        return [by_id[x] for x in dict.fromkeys(want) if x in by_id], [x for x in want if x not in by_id]
    return search(Products(settings.output_dir), period, today, keyword=str(args.get("keyword") or ""), category=str(args.get("category") or ""),
                  conditions=args.get("conditions") or [], in_season=bool(args.get("in_season"))), []


def export_link(settings: Settings, args: dict[str, Any], today: date) -> dict[str, Any]:
    """导出 Excel：按筛选条件（或给定的编号）挑出行，给一个下载链接。文件由页面点链接时现做，和选品表页上的「导出 Excel」是同一份。"""
    month = args.get("month")
    hits, missing = pick_rows(settings, args, today)
    if not hits:
        raise ProductError("没有对得上的行，没法导出。先用 search_products 看看表里有什么，再换个条件或写 ids。")
    query: dict[str, Any] = {"term": args["term"]} if args.get("term") else {"month": int(month) if month else today.month}
    query |= {"ids": ",".join(r["id"] for r in hits), "note": str(args.get("note") or "")[:80]}
    url = "/api/products/export?" + urlencode({k: v for k, v in query.items() if v})
    return {"rows": len(hits), "names": [r["name"] for r in hits[:60]], "url": url,
            **({"missing": missing} if missing else {}),
            "how": f"在回复里原样写一个 Markdown 链接：[下载 Excel（{len(hits)} 行）]({url})。页面会把它显示成下载按钮；不要再把表格内容贴进回复。"}
