"""选品表：一行是一个「单品 × 产区」。只做选品的第一步——从一大堆里缩小范围，不打分、不替人拍板。

三份数据合成一张表：
- data/products.json    底表，选品部的《水果分级》导进来的（sheets.py），只读
- data/evidence.json    底表每一行的背书，只记「对应名录里的哪一条」，细节从名录里取
- output/products.json  agent 新填的行、给老行补的背书；人点过「核对无误」之前都标着「待核对」

八个条件里，应季按日期算，口味按糖酸比算，地标和熊猫指南拿名录对，都是代码判断；其余几条要有来源网址才算数。
满足几条由代码数。没满足、没查到的照样留在表里：没查到不代表东西不好。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from .config import PROJECT_ROOT, Settings
from .credentials import GEO_PATH, PANDA_PAGE, PANDA_PATH, forget, geo_ref, read_json, stars_text
from .geo_register import firm_name, plain_name
from .season import Period, Season, Window, cn, overlaps, parse_season, period_of, season_of, solar_terms, to_md

SEED_PATH = PROJECT_ROOT / "data" / "products.json"
EVIDENCE_PATH = PROJECT_ROOT / "data" / "evidence.json"
TASTE_PATH = PROJECT_ROOT / "config" / "taste.json"


def seed_path() -> Path:
    """底表在哪。评测时用 XUANPIN_SEED 换成藏掉了被测单品的底表，免得 agent 从表里直接抄答案（见 evaluate.py）。"""
    return Path(os.environ["XUANPIN_SEED"]) if os.environ.get("XUANPIN_SEED") else SEED_PATH
CATEGORIES = ("水果", "蔬菜", "肉", "海鲜", "粮油")

CONDITIONS: dict[str, dict[str, str]] = {
    "season": {"label": "产地应季", "short": "应季", "hint": "看产地那边是不是正在采收。大棚、温室抢早的不算，全年都有的也不算。"},
    "geo": {"label": "国家地标", "short": "地标", "hint": "国家知识产权局公告过、或者农业农村部登记过的地理标志，写明谁申请的、哪一号。"},
    "panda": {"label": "熊猫指南", "short": "熊猫 指南", "hint": "熊猫指南 2026 年榜单，三星最高。同产区上榜的是别的品种，或者只是同省别处的产品上榜，算线索、不算满足。"},
    "heritage": {"label": "非遗", "short": "非遗", "hint": "种植或制作技艺是非物质文化遗产。醋、茶、火腿常见，鲜果很少有。"},
    "award": {"label": "有机或获奖", "short": "有机 获奖", "hint": "有有机认证，或者拿过评比的奖。"},
    "channel": {"label": "高端渠道供过", "short": "高端 渠道", "hint": "供过高端餐厅、山姆、盒马等。多半是供应商自己说的，要有报道才算满足。"},
    "supplier": {"label": "有供应商线索", "short": "供应商", "hint": "查得到企业或合作社：获准使用地标的、熊猫指南上榜的，或者 agent 查到的。"},
    "taste": {"label": "合江浙沪口味", "short": "江浙沪 口味", "hint": "水果看糖酸比，其余看 agent 查到的说法。标准还要选品部定。"},
}
STATUS_WORDS = {"有": "yes", "线索": "hint", "没查到": "none"}
TYPE_WORDS = {"国家地标": "geo", "熊猫指南": "panda", "非遗": "heritage", "有机或获奖": "award",
              "高端渠道": "channel", "供应商": "supplier", "江浙沪口味": "taste"}
RANK = {"yes": 3, "hint": 2, "none": 1}
SHOW_FIRMS = 8          # 一个地标可能有几百家企业获准使用，页面上列前几家
SELF_SAID = re.compile(r"自述|自称|自己说|店铺说|商家宣称|宣传页")


class ProductError(ValueError):
    """填表的内容不对，说明给 agent 或页面看。"""


def _clean(value: Any, limit: int) -> str:
    """压成一行、去掉控制字符、限长。"""
    return re.sub(r"[\s\x00-\x1f\x7f]+", " ", str(value or "")).strip()[:limit]


# ---------- 读文件 ----------

@lru_cache(maxsize=4)
def _geo_index(_mtime: float) -> dict[str, dict[str, Any]]:
    return {plain_name(e["name"]): e for e in reversed(read_json(GEO_PATH, {"items": []})["items"])}


def _panda_key(name: str) -> str:
    return re.sub(r"\s+", "", name).replace("(", "（").replace(")", "）")


@lru_cache(maxsize=4)
def _panda_index(_mtime: float) -> dict[str, dict[str, Any]]:
    """品牌名和「品牌（品种）」都能找到；同一个品牌有几个品种上榜时，只写品牌名取星级最高的。"""
    index = {}
    for e in sorted(read_json(PANDA_PATH, {"items": []})["items"], key=lambda e: e["stars"]):
        index[_panda_key(e["brand"])] = index[_panda_key(f"{e['brand']}（{e['variety']}）")] = e
    return index


def geo_entry(name: str) -> dict[str, Any] | None:
    return _geo_index(GEO_PATH.stat().st_mtime if GEO_PATH.exists() else 0).get(plain_name(name))


def panda_entry(name: str) -> dict[str, Any] | None:
    index = _panda_index(PANDA_PATH.stat().st_mtime if PANDA_PATH.exists() else 0)
    return index.get(_panda_key(name)) or index.get(re.sub(r"（.*", "", _panda_key(name)))


# ---------- 八个条件 ----------

def _fact(status: str, text: str, **more: Any) -> dict[str, Any]:
    return {"status": status, "text": text or ("查过，没有" if status == "none" else "没写依据"), **{k: v for k, v in more.items() if v not in (None, "", [])}}


def _geo_facts(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    facts = []
    for it in items:
        e = geo_entry(it.get("name") or "")
        if not e:       # 名录里没有的要有出处才算数；agent 填的在存的时候已经降成线索了
            status = "hint" if it["status"] == "yes" and not it.get("url") else it["status"]
            facts.append(_fact(status, it.get("name") or it.get("note") or "名录里没有", note=it.get("note") if it.get("name") else "",
                               url=it.get("url"), holder=it.get("holder"), year=it.get("year"), by=it.get("by")))
            continue
        facts.append(_fact(it["status"], e["name"], holder=e["holder"], year=e["date"][:4], note=it.get("note"), url=e["url"],
                           ref=geo_ref(e), by=it.get("by")))
    return facts


def _panda_facts(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    facts = []
    for it in items:
        e = panda_entry(it.get("name") or "")
        if e:
            name = f"{e['brand']}（{e['variety']}）" if e["variety"] else e["brand"]
            facts.append(_fact(it["status"], f"{name} {stars_text(e['stars'])}", holder=e["company"], stars=e["stars"],
                               note=it.get("note"), url=e["url"], ref="熊猫指南 2026 榜单", by=it.get("by")))
        else:
            facts.append(_fact("none" if it["status"] == "none" else "hint", it.get("name") or it.get("note") or "榜单里没有",
                               note=it.get("note") if it.get("name") else "", url=it.get("url"), by=it.get("by")))
    return facts


def _loose(firm: str) -> str:
    """企业名去掉省市县、公司性质这些字，用来看是不是只差一点。"""
    return re.sub(r"[省市县区]|有限责任公司|股份有限公司|有限公司|专业合作社", "", firm_name(firm))


def _licence(text: str, marks: list[dict[str, Any]]) -> str:
    """写的企业能不能用这一行的地标。不在国家名单里不等于没有资格：也可能是协会自己授权的。"""
    marks = [e for e in marks if e.get("firms")]
    firms = [f.strip() for f in re.split(r"[、，,；;]", text) if f.strip()]
    if not firms or not marks:
        return ""
    listed, alike, missing = {}, {}, []          # 一条里可能写了好几家，一家一家对
    for firm in firms:
        allowed = [e["name"] for e in marks if firm_name(firm) in e["firms"]]
        near = next((f for e in marks for f in e["firms"] if _loose(f) == _loose(firm)), "")      # 「安徽南水…」和「安徽省南水…」
        if allowed:
            listed[firm] = "、".join(allowed)
        elif near:
            alike[firm] = near
        else:
            missing.append(firm)
    if len(firms) == 1:
        if listed:
            return f"在国家的专用标志企业名单里，获准使用「{listed[firms[0]]}」"
        if alike:
            return f"国家的专用标志企业名单里写的是「{alike[firms[0]]}」，名字差一点，请核对是不是同一家"
        return f"国家的「{'、'.join(e['name'] for e in marks)}」专用标志企业名单里没有这家，要用地标得请它出示授权"
    if len(listed) == len(firms):
        return "这几家都在国家的专用标志企业名单里"
    return "；".join(x for x in (
        f"在国家的专用标志企业名单里的：{'、'.join(listed)}" if listed else "",
        f"名字和名单差一点、请核对的：{'、'.join(f'{f}（名单里写「{g}」）' for f, g in alike.items())}" if alike else "",
        f"名单里没有、要用地标得请它出示授权的：{'、'.join(missing)}" if missing else "") if x)


def _supplier_facts(evidence: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    """agent 查到的供应商，加上从名录里带出来的：获准使用地标的企业、熊猫指南上榜的企业、地标申请人。"""
    marks = [e for it in evidence.get("geo", []) if it["status"] == "yes" and (e := geo_entry(it.get("name") or ""))]

    def about(firm: str, note: str) -> str:
        return "。".join(x.rstrip("。") for x in (note, _licence(firm, marks)) if x)

    facts = [_fact(it["status"], it.get("name") or "", note=about(it.get("name") or "", it.get("note") or ""), url=it.get("url"), by=it.get("by"))
             for it in evidence.get("supplier", [])]
    for it in evidence.get("panda", []):
        e = panda_entry(it.get("name") or "")
        if e and e["company"] and it["status"] != "none":
            note = f"熊猫指南上榜的「{e['brand']}」是它家的" + (f"。{it['note']}" if it.get("note") else "")
            same = next((f for f in facts if firm_name(f["text"]) == firm_name(e["company"])), None)
            if same:        # agent 已经写了这家，并到一起
                same["note"] = "。".join(x for x in (f"熊猫指南上榜的「{e['brand']}」是它家的", same.get("note")) if x)
                same["status"] = max(same["status"], it["status"], key=lambda s: RANK[s])
            else:
                facts.append(_fact(it["status"], e["company"], url=e["url"], note=about(e["company"], note)))
    for e in marks:
        if e.get("firms"):
            facts.append(_fact("yes", "、".join(e["firms"][:SHOW_FIRMS]) + (f" 等 {e['firm_count']} 家" if e["firm_count"] > SHOW_FIRMS else ""), url=e["firm_url"],
                               note=f"获准使用「{e['name']}」地理标志的企业",
                               ref=f"国家知识产权局公告第 {e['firm_number']} 号" if e["firm_number"] else "国家知识产权局专用标志企业名单"))
        elif e["holder"]:
            facts.append(_fact("hint", e["holder"], note=f"「{e['name']}」地标的申请人，可以向它打听主产企业", url=e["url"]))
    return facts


def _season_facts(row: dict[str, Any], period: Period) -> list[dict[str, Any]]:
    s = row["season"]
    start, end = to_md(s.get("start")), to_md(s.get("end"))
    if not start or not end:
        return [_fact("hint", "全年都有货，谈不上时令")]
    if not overlaps(start, end, period.first, period.last):
        text = f"{period.label}不在季，{s['text']}"
        return [_fact("none", text + ("；平时有货但不是时令" if s.get("all_year") else ""))]
    if s.get("forced"):
        return [_fact("hint", "大棚、温室抢早上市，按选品部的说法不算产地应季")]
    notes = []
    best = [to_md(x) for x in s.get("best") or []]
    if len(best) == 2 and all(best) and overlaps(best[0], best[1], period.first, period.last):
        notes.append(f"正赶上最佳赏味窗（{s['best_text']}）")
    if s.get("stored"):
        notes.append("里面含冷库货")
    return [_fact("yes", f"{period.label}正当季，{s['text']}", note="；".join(notes))]


def _taste_facts(row: dict[str, Any], items: list[dict[str, Any]], rule: dict[str, Any]) -> list[dict[str, Any]]:
    ratio, least = (row.get("taste") or {}).get("ratio"), rule.get("ratio_min")
    if ratio is not None and least is not None:
        ok = ratio >= least
        return [_fact("yes" if ok else "none", f"糖酸比 {ratio:g}，{'够甜' if ok else '偏酸'}（标准是 {least:g} 以上）", note=rule.get("note"))]
    return [_fact(it["status"], it.get("name") or it.get("note") or "", note=it.get("note") if it.get("name") else "", url=it.get("url"), by=it.get("by"))
            for it in items]


def check(row: dict[str, Any], period: Period, taste_rules: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """八个条件逐条判断：{条件: {status, facts}}。status：yes 满足 / hint 有线索 / none 查过没有 / todo 还没查。"""
    ev = row.get("evidence") or {}
    facts = {
        "season": _season_facts(row, period), "geo": _geo_facts(ev.get("geo", [])), "panda": _panda_facts(ev.get("panda", [])),
        "supplier": _supplier_facts(ev), "taste": _taste_facts(row, ev.get("taste", []), taste_rules.get(row["category"]) or {}),
        **{key: [_fact(it["status"], it.get("name") or it.get("note") or "", holder=it.get("holder"), year=it.get("year"),
                       note=it.get("note") if it.get("name") else "", url=it.get("url"), by=it.get("by")) for it in ev.get(key, [])]
           for key in ("heritage", "award", "channel")},
    }
    out = {}
    for key in CONDITIONS:
        found = sorted(facts[key], key=lambda f: (-RANK[f["status"]], -f.get("stars", 0)))
        out[key] = {"status": found[0]["status"] if found else "todo", "facts": found}
    return out


# ---------- 存取 ----------

def row_id(name: str, origin: str) -> str:
    return "n" + hashlib.sha1(f"{name}|{origin}".encode()).hexdigest()[:10]


def _credential(raw: Any) -> tuple[str, dict[str, Any], str]:
    """检查 agent 报的一条背书，返回 (条件, 记下来的内容, 给 agent 的提醒)。"""
    if not isinstance(raw, dict) or raw.get("type") not in TYPE_WORDS:
        raise ProductError(f"背书的 type 只能是：{'、'.join(TYPE_WORDS)}。")
    key, status = TYPE_WORDS[raw["type"]], STATUS_WORDS.get(str(raw.get("status") or ""), "")
    if not status:
        raise ProductError(f"{raw['type']}的 status 只能是：有、线索、没查到。")
    text = {k: _clean(raw.get(k), limit) for k, limit in (("name", 80), ("holder", 60), ("note", 160), ("url", 500))}
    if text["url"] and not re.match(r"https?://[^\s/]+", text["url"]):
        text["url"] = ""
    item = {"status": status, **{k: v for k, v in text.items() if v}}
    if str(raw.get("year") or "").isdigit():
        item["year"] = int(raw["year"])
    warn = ""
    if status == "yes":
        if key == "geo" and not geo_entry(text["name"]):
            item["status"], warn = "hint", f"国家地理标志名录里没有叫「{text['name']}」的，先记成线索；用 lookup_credentials 查到正式名字再填。"
        elif key == "panda" and not panda_entry(text["name"]):
            item["status"], warn = "hint", f"熊猫指南 2026 榜单里没有「{text['name']}」，先记成线索；name 要写榜单上的品牌名。"
        elif key == "taste" and not (text["url"] or text["note"]):
            item["status"], warn = "hint", "江浙沪口味写「有」要在 note 里写依据（哪些人怎么说的），先记成线索。"
        elif key not in ("geo", "panda", "taste") and not text["url"]:
            item["status"], warn = "hint", f"{raw['type']}「{text['name'] or text['note']}」没有来源网址，只能算线索。"
        elif key == "channel" and SELF_SAID.search(text["name"] + text["note"]):
            item["status"], warn = "hint", f"「{text['name']}」是供应商自己说的，只能算线索。"
    return key, item, warn


_CONTENT = ("name", "origin", "category", "group", "variety", "season", "greenhouse", "taste", "points", "risk", "relay", "sources")


def _similar(rows: list[dict[str, Any]], new: dict[str, Any]) -> list[dict[str, Any]]:
    """单品相同、名字里的地名对得上的行：多半是同一行，只是写法不一样（象山红美人、象山红美人柑橘）。"""
    kind = plain_name(new["variety"])

    def place(row: dict[str, Any]) -> str:
        return plain_name(row["name"]).replace(kind, "")

    mine, out = place(new), []
    for r in rows:
        if plain_name(r["variety"]) != kind:
            continue
        theirs = place(r)
        if (len(mine) >= 2 and (mine in plain_name(r["name"]) or mine in r["origin"])) or (len(theirs) >= 2 and theirs in plain_name(new["name"])) \
                or r["origin"] == new["origin"]:
            out.append(r)
    return out


class Products:
    """底表 + 增量。增量文件很小，每次读写整份。"""

    def __init__(self, output_dir: Path, seed: Path | None = None, evidence: Path = EVIDENCE_PATH) -> None:
        self.path = output_dir / "products.json"
        self.seed, self.evidence = seed or seed_path(), evidence

    def _extra(self) -> dict[str, dict[str, Any]]:
        saved = read_json(self.path, {})
        return saved if isinstance(saved, dict) else {}

    def _write(self, extra: dict[str, dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(extra, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)
        forget()

    def rows(self) -> list[dict[str, Any]]:
        base, known, extra = read_json(self.seed, {"rows": []})["rows"], read_json(self.evidence, {}), self._extra()
        out = []
        for row in base:
            more = extra.get(row["id"]) or {}
            found: dict[str, list[dict[str, Any]]] = {k: list(v) for k, v in (known.get(row["id"]) or {}).items()}
            for key, items in (more.get("evidence") or {}).items():
                found[key] = [*found.get(key, []), *items]
            out.append({**row, "by": "选品部", "evidence": found, **({"added": more["time"], "trace": more.get("trace"),
                        "confirmed": bool(more.get("confirmed"))} if more else {"confirmed": True})})
        seeds = {row["id"] for row in base}
        out += [{**x["row"], "id": rid, "by": "agent", "evidence": x.get("evidence") or {}, "added": x["time"], "trace": x.get("trace"),
                 "confirmed": bool(x.get("confirmed"))} for rid, x in extra.items() if rid not in seeds and x.get("row")]
        return out

    def find(self, rid: str) -> dict[str, Any] | None:
        return next((r for r in self.rows() if r["id"] == rid), None)

    @staticmethod
    def _row(raw: dict[str, Any]) -> dict[str, Any]:
        """检查 agent 写的一行，整理成表里的样子。"""
        name, origin, variety = (_clean(raw.get(k), n) for k, n in (("name", 60), ("origin", 60), ("variety", 30)))
        if raw.get("category") not in CATEGORIES:
            raise ProductError(f"category 只能是：{'、'.join(CATEGORIES)}。")
        if not name or not origin or not variety:
            raise ProductError("新的一行要写 name（产区加单品，如 连州菜心）、variety（单品，如 菜心）和 origin（产区，具体到县）。")
        season = parse_season(str(raw.get("season") or ""))
        if not season:
            raise ProductError(f"{name} 的上市期「{raw.get('season') or ''}」看不懂，写成「11月–次年2月」「10月下旬–12月（主销11–12月）」「全年」这样。")
        taste = raw.get("taste") if isinstance(raw.get("taste"), dict) else {}
        return {
            "category": raw["category"], "group": _clean(raw.get("group"), 20) or variety, "variety": variety,
            "name": name, "origin": origin, "season": {"text": _clean(raw["season"], 60), **season, "forced": bool(raw.get("greenhouse"))},
            "taste": {k: _clean(v, 60) for k, v in taste.items() if k in ("style", "sugar", "acid", "texture") and v},
            **{k: _clean(raw.get(k), 200) for k in ("points", "risk", "relay")}, "notes": [], "imported": False,
            "source": "agent 查的", "sources": [u for u in map(str, raw.get("sources") or []) if u.startswith("http")][:8],
        }

    def save(self, raw: dict[str, Any], trace: str = "") -> dict[str, Any]:
        """agent 填一行。选品部的行只补背书、不改他们写的内容；agent 自己填的、还没人核对过的行可以重写。"""
        if not isinstance(raw, dict):
            raise ProductError("每一行要是一个对象。")
        name = _clean(raw.get("name"), 60)
        rows = self.rows()
        old = next((r for r in rows if r["id"] == raw.get("id")), None) or next(
            (r for r in rows if name and plain_name(r["name"]) == plain_name(name)), None)
        warnings, lowered, evidence = [], [], {}
        for number, entry in enumerate(raw.get("credentials") or []):
            key, item, warn = _credential(entry)
            evidence.setdefault(key, []).append({**item, "by": "agent"})
            if warn:
                warnings.append(warn)
                lowered.append(number)
        extra = {k: dict(v) for k, v in self._extra().items()}
        if old is None:
            row = self._row(raw)
            same = [] if raw.get("different") is True else _similar(rows, row)
            if same:
                raise ProductError(f"表里已经有相近的行：{'、'.join(f'[{r['id']}] {r['name']}（{r['origin']}）' for r in same[:3])}。"
                                   f"是同一个就带上它的 id 补背书；确实不是一回事（另一个产区、另一个品种），加上 different: true 再存。")
            rid = row_id(row["name"], row["origin"])
            extra[rid] = {"row": row}
        else:
            rid = old["id"]
            extra.setdefault(rid, {})
            mine = {k: v for k, v in raw.items() if k in _CONTENT and v not in (None, "", [], {})}
            if old["by"] == "agent" and not old["confirmed"] and mine:
                was = {**{k: old.get(k) for k in _CONTENT}, "season": old["season"]["text"], "greenhouse": old["season"]["forced"]}
                extra[rid]["row"] = self._row({**was, **mine})
        # 同一个条件再查一次，用新的换掉 agent 以前写的
        extra[rid]["evidence"] = {**(extra[rid].get("evidence") or {}), **evidence}
        extra[rid] |= {"time": datetime.now().isoformat(timespec="seconds"), "trace": trace or extra[rid].get("trace") or "", "confirmed": False}
        self._write(extra)
        return {"id": rid, "name": old["name"] if old else name, "new": old is None, "warnings": warnings, "lowered": lowered}

    def confirm(self, rid: str) -> None:
        extra = {k: dict(v) for k, v in self._extra().items()}
        if rid not in extra:
            raise ProductError("这一行没有要核对的内容。")
        extra[rid]["confirmed"] = True
        self._write(extra)

    def discard(self, rid: str) -> None:
        """丢掉 agent 填的内容。底表的行还在，只是去掉补的背书。"""
        extra = dict(self._extra())
        gone = extra.pop(rid, None)
        if gone is None:
            raise ProductError("这一行不是 agent 填的，不能丢掉。")
        trash = self.path.parent / "trash" / "products.jsonl"
        trash.parent.mkdir(parents=True, exist_ok=True)
        with trash.open("a", encoding="utf-8") as fp:
            fp.write(json.dumps({"id": rid, "discarded": datetime.now().isoformat(timespec="seconds"), **gone}, ensure_ascii=False) + "\n")
        self._write(extra)


# ---------- 给页面和 agent 的表 ----------

def taste_rules() -> dict[str, Any]:
    return {k: v for k, v in read_json(TASTE_PATH, {}).items() if isinstance(v, dict)}


def condition_list() -> list[dict[str, str]]:
    """八个条件的名字和说明；type 是 agent 填背书时用的叫法。"""
    words = {key: word for word, key in TYPE_WORDS.items()}
    return [{"key": k, **v, "type": words.get(k, "")} for k, v in CONDITIONS.items()]


def taste_section() -> str:
    """写进系统提示词：各品类合江浙沪口味的标准。"""
    lines = [f"- {c}：{rule['like']}" + (f"。有糖度和酸度的按糖酸比算，{rule['ratio_min']} 以上算合" if rule.get("ratio_min") else "")
             for c, rule in taste_rules().items() if rule.get("like")]
    return "\n\n## 江浙沪口味的标准（选品部还没最后定，先按这个；派研究员查口味时写进任务书）\n" + "\n".join(lines) if lines else ""


def season_months(row: dict[str, Any], today: date) -> list[int]:
    """产地当季的月份，口径和「产地应季」一样：本月从今天算起，全年有货的、大棚抢早的不算。"""
    s = row["season"]
    start, end = to_md(s.get("start")), to_md(s.get("end"))
    if not start or not end or s.get("forced"):
        return []
    months = {m: period_of(today, m) for m in range(1, 13)}
    return [m for m, p in months.items() if overlaps(start, end, p.first, p.last)]


def season_at(row: dict[str, Any], day: date) -> Season | None:
    """这一行在 day 那天看是哪一季（不在季就是下一季）。没写盛产期就用最佳赏味期。全年有货的没有季，返回 None。"""
    start, end = to_md(row["season"].get("start")), to_md(row["season"].get("end"))
    if not start or not end:
        return None
    best = [to_md(x) for x in row["season"].get("peak") or row["season"].get("best") or []]
    return season_of(Window(start, end, (best[0], best[1]) if len(best) == 2 and all(best) else None), day)


def _state(row: dict[str, Any], today: date) -> dict[str, str]:
    """今天看在不在季：{status, label}，status 是 on / peak / coming / ending / off，加一个 year（全年）。"""
    s = season_at(row, today)
    if s is None:
        return {"status": "year", "label": "全年有货"}
    status, label = s.status()
    if status == "peak" and not row["season"].get("peak"):
        label = "最佳赏味期"
    return {"status": status, "label": "当季" if label == "在售" else label}


def table(products: Products, period: Period, today: date) -> list[dict[str, Any]]:
    rules = taste_rules()
    out = []
    for row in products.rows():
        checks = check(row, period, rules)
        out.append({**{k: v for k, v in row.items() if k != "evidence"}, "state": _state(row, today), "months": season_months(row, today), "checks": checks,
                    "score": sum(c["status"] == "yes" for c in checks.values())})
    return sorted(out, key=lambda r: (-r["score"], r["name"]))


def page(settings: Settings, period: Period, today: date) -> dict[str, Any]:
    # 从这个月起往后 24 个节气，和页面上从本月排起的 12 个月对得上
    terms = [(n, d) for y in (today.year, today.year + 1) for n, d in solar_terms(y) if d >= today.replace(day=1)][:24]
    now = [n for n, d in terms if d <= today][-1:]
    return {
        "today": today.isoformat(), "period": {"label": period.label, "first": period.first.isoformat(), "last": period.last.isoformat()},
        "categories": list(CATEGORIES), "conditions": condition_list(),
        "terms": [{"name": n, "month": d.month, "label": cn(d), "now": n in now, "past": d < today and n not in now} for n, d in terms],
        "taste": taste_rules(), "panda_page": PANDA_PAGE, "rows": table(Products(settings.output_dir), period, today),
    }


def search(products: Products, period: Period, today: date, *, keyword: str = "", category: str = "", conditions: list[str] | None = None,
           in_season: bool = False) -> list[dict[str, Any]]:
    """给 agent 用：关键词配单品、产区、品种；conditions 是必须满足的条件（中文名）。"""
    words = [w for w in re.split(r"[\s,，、]+", keyword) if w]
    need = [k for k, v in CONDITIONS.items() if v["label"] in (conditions or []) or k in (conditions or [])] + (["season"] if in_season else [])
    hits = []
    for row in table(products, period, today):
        text = f"{row['name']} {row['variety']} {row['group']} {row['origin']}"
        if words and not all(w in text for w in words):
            continue
        if (category and row["category"] != category) or any(row["checks"][k]["status"] != "yes" for k in need):
            continue
        hits.append(row)
    return hits


def brief(row: dict[str, Any]) -> str:
    """一行表格压成一段话给 agent 看。"""
    marks = {"yes": "✓", "hint": "线索：", "none": "✗", "todo": "没查"}
    seen = []
    for key, c in row["checks"].items():
        first = c["facts"][0] if c["facts"] else None
        if key == "season" and first:
            seen.append(f"{marks[c['status']]}{first['text']}")
        elif c["status"] in ("yes", "hint") and first:
            seen.append(f"{CONDITIONS[key]['label']}{marks[c['status']]}{first['text']}" + (f"（{first['holder']}）" if first.get("holder") else ""))
        else:
            seen.append(f"{CONDITIONS[key]['label']}{marks[c['status']]}")
    taste = row.get("taste") or {}
    return (f"[{row['id']}] {row['name']}｜{row['category']}·{row['variety']}｜{row['origin']}｜上市期 {row['season']['text']}｜"
            f"{taste.get('style') or ''}｜满足 {row['score']}/8：" + "；".join(seen))
