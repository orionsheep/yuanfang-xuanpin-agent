"""搜索准确率评测：拿选品部的《水果分级》当标准答案，量 agent「按单品找产区」找得全不全、准不准。

一个单品是一道题。跑之前先从底表里藏掉这个单品的行（XUANPIN_SEED 指向藏过的底表），
agent 只能靠名录和上网自己找，找完再拿藏掉的行对答案。每道题有自己的输出目录，不碰 output/。

量四样：
- 产区召回：选品部列的产区，agent 找回了几个。主指标。
- 多找的：选品部没列、agent 填了的产区。不一定是错的（底表本来就不全），列出来给人看。
- 上市期：对上的产区，开始、结束日期各差几天。
- 背书：对上的产区，国家地标、熊猫指南「有没有」和底表核过的结论是否一致。

用法：
  uv run python -m xuanpin.evaluate cases                      列出题目
  uv run python -m xuanpin.evaluate run --only 桃,蜜桔 -j 2     跑题（要 API Key，花钱）
  uv run python -m xuanpin.evaluate score eval/runs/<时间>     只重新打分，不花钱
  uv run python -m xuanpin.evaluate oracle                     拿标准答案自己答一遍，检查打分逻辑（应全部满分）
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import replace
from datetime import date, datetime
from pathlib import Path
from typing import Any

from .config import PROJECT_ROOT
from .credentials import read_json
from .geo_register import plain_name

SEED = PROJECT_ROOT / "data" / "products.json"
EVIDENCE = PROJECT_ROOT / "data" / "evidence.json"
RUNS = PROJECT_ROOT / "eval" / "runs"
PROMPT = "{variety}有哪些核心产区？填进选品表。"
MIN_REGIONS = 3          # 底表里少于 3 行的单品不出题：答案太少，召回率没意义
CLOSE_DAYS = 15          # 上市期差 15 天以内算对得上
TIMEOUT = 30 * 60        # 一道题最多跑 30 分钟

PROVINCES = ("北京 天津 上海 重庆 河北 山西 辽宁 吉林 黑龙江 江苏 浙江 安徽 福建 江西 山东 河南 湖北 湖南 广东 海南 四川 贵州 "
             "云南 陕西 甘肃 青海 台湾 内蒙古 广西 西藏 宁夏 新疆 香港 澳门").split()
# 产区里常夹着的不是地名的词
# 现在只搜国内（主提示词第 3 条），底表里产区在这些国家的行不当标准答案
ABROAD = ("智利", "美国", "新西兰", "泰国", "越南", "马来西亚", "秘鲁", "墨西哥", "厄瓜多尔", "非洲", "肯尼亚", "日本", "韩国",
          "澳大利亚", "南非", "西班牙", "意大利", "法国", "以色列", "土耳其", "埃及", "摩洛哥", "菲律宾", "印度尼西亚", "柬埔寨")
NOT_PLACE = {"空运", "海运", "设施", "露地", "露天", "温室", "大棚", "进口", "国产", "等", "南部", "北部", "西北", "胶东"}
_ADMIN = re.compile(r"特别行政区|维吾尔自治区|壮族自治区|回族自治区|自治区|[一-龥]{1,4}族自治[州县]|自治[州县旗]|地区|[省市县区]")
_SPLIT = re.compile(r"[·、，,／/（）()\s＋+和及与\-–—]+")


# ---------- 地名比对 ----------

def norm(text: str) -> str:
    """去掉省、市、县、区这些字，「浙江省台州市黄岩区」和「浙江台州黄岩」就一样了。两边用同一套，误删也对称。
    镇、乡不在这里删：镇宁、镇江、乡城这些地名里就有；产区最后的「镇」「乡」在 _place 里单独去掉。"""
    return _ADMIN.sub("", re.sub(r"\s+", "", str(text or "")))


def _place(seg: str) -> str:
    """一段产区去掉开头的省份和末尾的镇、乡、等：「江苏无锡惠山阳山镇」→「无锡惠山阳山」。"""
    seg = re.sub(r"[镇乡等]$", "", norm(seg))
    for p in PROVINCES:
        if seg.startswith(p) and len(seg) > len(p) + 1:
            return seg[len(p):]
    return seg


def region_keys(row: dict[str, Any]) -> tuple[set[str], bool]:
    """一行底表的产区能用哪些词去认。返回 (词, 是否只到省或国家这一级)。

    - 产区按顿号、斜杠、括号拆开，每段去掉省份和行政区划字；剩下 ≤3 字的整段用，长的取最后两个字（「浙江台州黄岩」→「黄岩」）。
    - 名字开头能在产区里找到的地名也用上（「涌泉蜜桔」→「涌泉」）。
    只到省的行（「云南」「江苏」）只能按省认，标出来，报告里另算。
    """
    origin = norm(row["origin"])
    keys: set[str] = set()
    for raw in _SPLIT.split(row["origin"]):
        seg = _place(raw)
        key = seg if len(seg) <= 3 else seg[-2:]
        if len(key) >= 2 and key not in NOT_PLACE and seg not in NOT_PLACE:
            keys.add(key)
    name = norm(plain_name(row["name"]))
    for n in range(min(len(name), 6), 1, -1):
        if name[:n] in origin and name[:n] not in NOT_PLACE:
            keys.add(name[:n])
            break
    coarse = bool(keys) and all(k in PROVINCES for k in keys)
    if not coarse:   # 有更细的词，就不再拿省名去认，免得同省别的产区也算对上
        keys = {k for k in keys if k not in PROVINCES} or keys
    return keys, coarse


def matches(truth: dict[str, Any], row: dict[str, Any]) -> bool:
    if plain_name(truth["name"]) == plain_name(row.get("name", "")):     # 「赣南脐橙」只写到赣州、底表写到信丰安远，名字一样就算
        return True
    keys, _ = region_keys(truth)
    text = norm(row.get("origin", "")) + "|" + norm(plain_name(row.get("name", "")))
    return any(k in text for k in keys)


# ---------- 出题 ----------

def seed_rows() -> list[dict[str, Any]]:
    return read_json(SEED, {"rows": []})["rows"]


def abroad(row: dict[str, Any]) -> bool:
    """产区在国外（看产区，不看名字：「突尼斯软籽石榴」种在大理宾川）。"""
    return any(c in row["origin"] for c in ABROAD)


def cases(min_regions: int = MIN_REGIONS) -> dict[str, list[dict[str, Any]]]:
    """单品 → 底表里它在国内的行。只出至少 min_regions 行、而且不全是同一个县的题（仙居杨梅三行都是仙居，不出）。"""
    groups: dict[str, list[dict[str, Any]]] = {}
    for r in seed_rows():
        if not abroad(r):
            groups.setdefault(r["variety"], []).append(r)
    out = {}
    for variety, rows in groups.items():
        if len(rows) < min_regions:
            continue
        first = rows[0]
        if all(matches(first, r) and matches(r, first) for r in rows[1:]):
            continue
        out[variety] = rows
    return out


def slug(variety: str) -> str:
    return re.sub(r"[\\/:*?\"<>|（）()\s]+", "_", variety).strip("_")


# ---------- 打分 ----------

def _day(md: str | None) -> int | None:
    if not md:
        return None
    m, d = map(int, md.split("-"))
    return (date(2025, m, d) - date(2025, 1, 1)).days


def day_gap(a: str | None, b: str | None) -> int | None:
    """两个「月-日」差几天，跨年按近的算（12-20 和 01-05 差 16 天）。"""
    x, y = _day(a), _day(b)
    if x is None or y is None:
        return None
    gap = abs(x - y)
    return min(gap, 365 - gap)


def has_yes(items: list[dict[str, Any]] | None) -> bool | None:
    """一个条件的背书有没有「有」。没写过就是 None（没查）。"""
    if not items:
        return None
    return any(i.get("status") == "yes" for i in items)


def agent_rows(run_dir: Path) -> list[dict[str, Any]]:
    """这道题 agent 新填的行（带它写的背书）。"""
    extra = read_json(run_dir / "products.json", {})
    return [{**x["row"], "id": rid, "evidence": x.get("evidence") or {}} for rid, x in extra.items() if isinstance(x, dict) and x.get("row")]


def trace_stats(run_dir: Path) -> dict[str, Any]:
    """从轨迹里数：花了多久、多少 token、搜了几次、读了几页、派了几个研究员、有没有出错结束。"""
    stats = {"turns": 0, "duration_s": 0, "output_tokens": 0, "input_tokens": 0, "tool_calls": 0, "searches": 0, "pages": 0,
             "researchers": 0, "error": ""}
    for path in sorted((run_dir / "traces").glob("*.jsonl")):
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            kind = rec.get("kind")
            if kind == "tool_use":
                stats["tool_calls"] += 1
                name = rec.get("name", "")
                stats["searches"] += name == "WebSearch" or name.endswith("search_social")
                stats["pages"] += name.endswith("read_page")
                stats["researchers"] += name in ("Agent", "Task")
            elif kind == "result":
                usage = rec.get("usage") or {}
                stats["turns"] += rec.get("turns") or 0
                stats["duration_s"] += round((rec.get("duration_ms") or 0) / 1000)
                stats["output_tokens"] += usage.get("output_tokens") or 0
                stats["input_tokens"] += (usage.get("input_tokens") or 0) + (usage.get("cache_read_input_tokens") or 0)
                if rec.get("is_error"):
                    stats["error"] = rec.get("subtype") or "error"
            elif kind == "error" and rec.get("fatal"):
                stats["error"] = str(rec.get("text") or rec.get("message") or "fatal")[:120]
    return stats


def score_case(truth: list[dict[str, Any]], found: list[dict[str, Any]], evidence: dict[str, Any]) -> dict[str, Any]:
    """一道题的分数。truth 是底表里藏掉的行，found 是 agent 填的行，evidence 是底表核过的背书。"""
    hits, misses, season_gaps, geo, panda = [], [], [], [], []
    used: set[str] = set()
    for t in truth:
        same = [r for r in found if matches(t, r)]
        if not same:
            misses.append(f"{t['name']}（{t['origin']}）")
            continue
        # 同一个产区 agent 可能填了几行（早熟、晚熟），拿上市期最接近的那行比
        # 上市期一样近的，名字一样的优先（秋月梨和莱阳慈梨都在莱阳）
        r = min(same, key=lambda x: ((day_gap(t["season"].get("start"), x["season"].get("start")) or 0)
                                     + (day_gap(t["season"].get("end"), x["season"].get("end")) or 0),
                                     plain_name(x["name"]) != plain_name(t["name"])))
        used.update(x["id"] for x in same)
        start = day_gap(t["season"].get("start"), r["season"].get("start"))
        end = day_gap(t["season"].get("end"), r["season"].get("end"))
        hits.append({"truth": f"{t['name']}（{t['origin']}）", "agent": f"{r['name']}（{r['origin']}）",
                     "season": [t["season"]["text"], r["season"]["text"]], "start_gap": start, "end_gap": end})
        if start is not None and end is not None:
            season_gaps.append((start, end))
        known = evidence.get(t["id"]) or {}
        for key, bucket in (("geo", geo), ("panda", panda)):
            want, got = has_yes(known.get(key)), has_yes(r["evidence"].get(key))
            if want is None:
                continue
            bucket.append({"row": t["name"], "want": want, "got": got})
    extras = [f"{r['name']}（{r['origin']}）" for r in found if r["id"] not in used]
    coarse = sum(region_keys(t)[1] for t in truth)

    def agree(bucket: list[dict[str, Any]]) -> dict[str, Any]:
        checked = [b for b in bucket if b["got"] is not None]
        return {"compared": len(bucket), "checked": len(checked), "agree": sum(b["want"] == b["got"] for b in checked),
                "wrong": [b for b in checked if b["want"] != b["got"]], "unchecked": [b["row"] for b in bucket if b["got"] is None]}

    return {
        "truth": len(truth), "found": len(found), "hit": len(hits), "recall": round(len(hits) / len(truth), 3) if truth else None,
        "coarse_truth": coarse, "extras": extras, "misses": misses, "hits": hits,
        "season": {"compared": len(season_gaps),
                   "start_mae": round(sum(s for s, _ in season_gaps) / len(season_gaps), 1) if season_gaps else None,
                   "end_mae": round(sum(e for _, e in season_gaps) / len(season_gaps), 1) if season_gaps else None,
                   "close": sum(s <= CLOSE_DAYS and e <= CLOSE_DAYS for s, e in season_gaps)},
        "geo": agree(geo), "panda": agree(panda),
        "sourced": sum(bool(r.get("sources")) for r in found),
        "abroad": sum(abroad(r) for r in found),     # 现在只搜国内，这里应该是 0
    }


def score_run(run: Path) -> dict[str, Any]:
    """给一次评测的每道题打分，写 summary.json 和 report.md。"""
    meta = read_json(run / "meta.json", {})
    all_cases, evidence = cases(meta.get("min_regions", MIN_REGIONS)), read_json(EVIDENCE, {})
    results = {}
    for variety in meta.get("cases") or []:
        case_dir = run / slug(variety)
        if not case_dir.exists() or variety not in all_cases:
            continue
        results[variety] = {**score_case(all_cases[variety], agent_rows(case_dir), evidence), "stats": trace_stats(case_dir)}
    summary = {"run": run.name, "meta": meta, "total": totals(results), "cases": results}
    (run / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    (run / "report.md").write_text(report(summary), encoding="utf-8")
    return summary


def totals(results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    # 中途出错的题（余额不足、断网）不计分：它们没填完，算进去只会把召回拉低，看不出搜索本身好不好
    done = [r for r in results.values() if not r["stats"]["error"]]
    failed = [v for v, r in results.items() if r["stats"]["error"]]
    if not done:
        return {"cases": 0, "failed": failed, "errors": len(failed)} if failed else {}
    truth, hit = sum(r["truth"] for r in done), sum(r["hit"] for r in done)
    gaps = [h for r in done for h in r["hits"] if h["start_gap"] is not None and h["end_gap"] is not None]

    def credential(key: str) -> dict[str, Any]:
        checked = sum(r[key]["checked"] for r in done)
        return {"compared": sum(r[key]["compared"] for r in done), "checked": checked,
                "agree": sum(r[key]["agree"] for r in done),
                "accuracy": round(sum(r[key]["agree"] for r in done) / checked, 4) if checked else None}

    return {
        "cases": len(done), "truth": truth, "hit": hit,
        "recall_micro": round(hit / truth, 4) if truth else None,   # 多留一位，免得 21/22 先舍成 0.955 再显示成 96%
        "recall_macro": round(sum(r["recall"] for r in done) / len(done), 3),
        "found": sum(r["found"] for r in done), "extras": sum(len(r["extras"]) for r in done),
        "abroad": sum(r.get("abroad", 0) for r in done),
        "sourced_rate": round(sum(r["sourced"] for r in done) / max(1, sum(r["found"] for r in done)), 3),
        "season_start_mae": round(sum(h["start_gap"] for h in gaps) / len(gaps), 1) if gaps else None,
        "season_end_mae": round(sum(h["end_gap"] for h in gaps) / len(gaps), 1) if gaps else None,
        "season_close_rate": round(sum(h["start_gap"] <= CLOSE_DAYS and h["end_gap"] <= CLOSE_DAYS for h in gaps) / len(gaps), 3) if gaps else None,
        # 开始、结束分开看，再放宽到 30 天：分得清是哪一头差得多
        "season_within": {str(d): {"start": sum(h["start_gap"] <= d for h in gaps), "end": sum(h["end_gap"] <= d for h in gaps),
                                   "both": sum(h["start_gap"] <= d and h["end_gap"] <= d for h in gaps)}
                          for d in (CLOSE_DAYS, 2 * CLOSE_DAYS)},
        "season_compared": len(gaps),
        "geo": credential("geo"), "panda": credential("panda"),
        "errors": len(failed), "failed": failed,
        "duration_s": sum(r["stats"]["duration_s"] for r in done),
        "output_tokens": sum(r["stats"]["output_tokens"] for r in done),
        "searches": sum(r["stats"]["searches"] for r in done),
    }


def _pct(x: float | None) -> str:
    """百分比只舍一次，留一位小数（95.5%）；整数就不带小数（100%）。"""
    if x is None:
        return "—"
    text = f"{x * 100:.1f}"
    return (text[:-2] if text.endswith(".0") else text) + "%"


def report(summary: dict[str, Any]) -> str:
    t, meta = summary["total"], summary["meta"]
    if not t.get("cases"):
        return f"# 评测 {summary['run']}\n\n还没有跑完的题。出错的：{'、'.join(t.get('failed') or []) or '无'}\n"
    lines = [
        f"# 搜索准确率评测 · {summary['run']}",
        "",
        f"题目：{t['cases']} 个单品（底表里至少 {meta.get('min_regions', MIN_REGIONS)} 个产区的）；问法：「{meta.get('prompt', PROMPT)}」；"
        f"模型：{meta.get('model', '')}。每道题跑之前把这个单品在底表里的行藏掉了。",
        "",
        "## 总分",
        "",
        "| 指标 | 结果 | 怎么算 |",
        "|---|---|---|",
        f"| 产区召回（按行） | **{_pct(t['recall_micro'])}**（{t['hit']}/{t['truth']}） | 选品部列的产区，agent 找回了几个 |",
        f"| 产区召回（按题平均） | {_pct(t['recall_macro'])} | 每道题的召回率取平均 |",
        f"| agent 一共填了 | {t['found']} 行，其中 {t['extras']} 行选品部没列 | 多出来的不一定错，要人看 |",
        f"| 国外产区的行 | {t['abroad']} | 现在只搜国内，应该是 0 |",
        f"| 带来源网址的行 | {_pct(t['sourced_rate'])} | |",
        f"| 上市期差几天（开始／结束） | {t['season_start_mae']} 天／{t['season_end_mae']} 天 | 对上的产区，平均差几天 |",
        f"| 上市期对得上 | {_pct(t['season_close_rate'])} | 开始和结束都差 {CLOSE_DAYS} 天以内 |",
        *([f"| 上市期分开看 | " + "；".join(f"差 {d} 天以内：开始 {w['start']}/{t['season_compared']}，结束 {w['end']}/{t['season_compared']}，两头都 {w['both']}/{t['season_compared']}"
                                       for d, w in t["season_within"].items()) + " | 选品部写销售期（含冷库），agent 写产地采收期，口径不同 |"]
          if t.get("season_within") else []),
        f"| 国家地标判对 | {_pct(t['geo']['accuracy'])}（{t['geo']['agree']}/{t['geo']['checked']}，另有 {t['geo']['compared'] - t['geo']['checked']} 行没查） | 和底表拿名录核过的结论比 |",
        f"| 熊猫指南判对 | {_pct(t['panda']['accuracy'])}（{t['panda']['agree']}/{t['panda']['checked']}，另有 {t['panda']['compared'] - t['panda']['checked']} 行没查） | 同上 |",
        f"| 出错没跑完的题 | {t['errors']}{'：' + '、'.join(t['failed']) if t['failed'] else ''} | 不计入上面的分数，用 run --into 补跑 |",
        f"| 花费 | {t['duration_s'] // 60} 分钟，输出 {t['output_tokens']:,} token，搜索 {t['searches']} 次 | 只算主 agent 的 token |",
        "",
        "## 每道题",
        "",
        "| 单品 | 召回 | 填了 | 多找 | 上市期差（始／终） | 地标 | 熊猫 | 用时 |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for variety, r in summary["cases"].items():
        s = r["stats"]
        lines.append(f"| {variety} | {r['hit']}/{r['truth']} | {r['found']} | {len(r['extras'])} | "
                     f"{r['season']['start_mae'] if r['season']['start_mae'] is not None else '—'}／{r['season']['end_mae'] if r['season']['end_mae'] is not None else '—'} | "
                     f"{r['geo']['agree']}/{r['geo']['checked']} | {r['panda']['agree']}/{r['panda']['checked']} | "
                     f"{s['duration_s'] // 60} 分{'（出错，不计分）' if s['error'] else ''} |")
    lines += ["", "## 没找回的产区", ""]
    for variety, r in summary["cases"].items():
        if r["misses"]:
            lines.append(f"- **{variety}**：{'；'.join(r['misses'])}")
    lines += ["", "## 判错的背书", ""]
    for variety, r in summary["cases"].items():
        for key, label in (("geo", "地标"), ("panda", "熊猫指南")):
            for w in r[key]["wrong"]:
                lines.append(f"- {variety} · {w['row']} · {label}：底表「{'有' if w['want'] else '没有'}」，agent「{'有' if w['got'] else '没有'}」")
    lines += ["", "## 多找的产区（选品部没列，要人看是补全了还是找偏了）", ""]
    for variety, r in summary["cases"].items():
        if r["extras"]:
            lines.append(f"- **{variety}**（{len(r['extras'])}）：{'；'.join(r['extras'])}")
    lines += ["", "说明：产区按地名比对（去掉省市县区字后看县名、镇名在不在），只到省的行（如「云南」）只能按省认，会偏宽松。"
              "「多找的」里可能有写法不同、其实对上的，看到了就补进 evaluate.py 的比对规则。", ""]
    return "\n".join(lines)


# ---------- 跑题 ----------

def prepare(run: Path, variety: str) -> tuple[Path, dict[str, str]]:
    """建这道题的目录：藏掉这个单品的底表、自己的输出目录和 agent 配置目录。返回目录和要加的环境变量。"""
    case_dir = run / slug(variety)
    if case_dir.exists():      # 补跑：上次没跑完的结果清掉重来
        shutil.rmtree(case_dir)
    case_dir.mkdir(parents=True)
    seed = read_json(SEED, {"rows": []})
    hidden = {**seed, "rows": [r for r in seed["rows"] if r["variety"] != variety]}
    (case_dir / "seed.json").write_text(json.dumps(hidden, ensure_ascii=False), encoding="utf-8")
    rules = PROJECT_ROOT / "output" / "rules.json"     # 选品规矩照常带上，它是系统的一部分
    if rules.exists():
        (case_dir / "rules.json").write_text(rules.read_text(encoding="utf-8"), encoding="utf-8")
    return case_dir, {"XUANPIN_SEED": str(case_dir / "seed.json"), "XUANPIN_OUTPUT_DIR": str(case_dir)}


def page_settings():
    """和页面用同一套：.env 打底，页面「设置」里填的 DeepSeek Key 和模型选项（存在 output/ 下）盖在上面。"""
    from .config import load_settings
    from .keys import Keys, Options

    settings, home = load_settings(), PROJECT_ROOT / "output"
    return replace(settings, deepseek_api_key=Keys(home / "keys.json").deepseek(), **Options(home / "options.json").load())


async def _one(variety: str, prompt: str) -> None:
    """子进程里跑一道题。环境变量由父进程设好（输出目录、藏过的底表）。"""
    from .agent import run as run_agent

    settings = page_settings()
    await run_agent(prompt.format(variety=variety), replace(settings, agent_home=settings.output_dir / ".agent-home"))


NO_MONEY = re.compile(r"Insufficient Balance|余额不足|\b402\b")


def run_cases(varieties: list[str], jobs: int, prompt: str, min_regions: int, label: str = "", into: Path | None = None) -> Path:
    """跑题。into：补跑进已有的评测目录（比如上次余额不足没跑完的题），总分按整个目录重算。"""
    settings = page_settings()
    if not settings.deepseek_api_key:
        raise SystemExit("缺少 DeepSeek API Key：评测要真的跑 agent，在页面「设置」或 .env 里填好。")
    if into:
        run, meta = into, read_json(into / "meta.json", {})
        if not meta:
            raise SystemExit(f"{into} 不是评测目录。")
        prompt, min_regions, label = meta.get("prompt", prompt), meta.get("min_regions", min_regions), meta.get("label", "")
        varieties_all = list(dict.fromkeys([*meta.get("cases", []), *varieties]))
    else:
        run = RUNS / (datetime.now().strftime("%Y%m%d_%H%M%S") + (f"_{label}" if label else ""))
        run.mkdir(parents=True)
        varieties_all = varieties
    (run / "meta.json").write_text(json.dumps({"cases": varieties_all, "prompt": prompt, "min_regions": min_regions, "label": label,
                                               "model": f"{settings.main_model} / {settings.sub_model}",
                                               "started": datetime.now().isoformat(timespec="seconds")},
                                              ensure_ascii=False, indent=1), encoding="utf-8")
    queue, running = list(varieties), []
    print(f"评测目录：{run.relative_to(PROJECT_ROOT)}，{len(varieties)} 道题，同时跑 {jobs} 道")
    while queue or running:
        while queue and len(running) < jobs:
            variety = queue.pop(0)
            case_dir, extra = prepare(run, variety)
            log = (case_dir / "console.log").open("w", encoding="utf-8")
            proc = subprocess.Popen([sys.executable, "-m", "xuanpin.evaluate", "_one", variety, "--prompt", prompt],
                                    cwd=PROJECT_ROOT, env={**os.environ, **extra}, stdout=log, stderr=subprocess.STDOUT)
            running.append((variety, proc, time.monotonic(), log))
            print(f"  开始：{variety}")
        time.sleep(3)
        for item in list(running):
            variety, proc, started, log = item
            code = proc.poll()
            if code is None and time.monotonic() - started > TIMEOUT:
                proc.kill()
                code = "超时"
            if code is not None:
                log.close()
                running.remove(item)
                r = score_case(cases(min_regions)[variety], agent_rows(run / slug(variety)), read_json(EVIDENCE, {}))
                print(f"  结束：{variety}（{'正常' if code == 0 else f'退出码 {code}'}）召回 {r['hit']}/{r['truth']}，填了 {r['found']} 行")
                if queue and NO_MONEY.search((run / slug(variety) / "console.log").read_text(encoding="utf-8", errors="ignore")):
                    print(f"  模型账户余额不足，后面 {len(queue)} 道不跑了：{'、'.join(queue)}。充值后用 run --into {run.relative_to(PROJECT_ROOT)} --only … 补跑")
                    queue.clear()
    summary = score_run(run)
    t = summary["total"]
    print(f"\n产区召回 {_pct(t.get('recall_micro'))}（{t.get('hit')}/{t.get('truth')}），报告：{(run / 'report.md').relative_to(PROJECT_ROOT)}")
    return run


def oracle(min_regions: int = MIN_REGIONS) -> dict[str, Any]:
    """拿标准答案当 agent 的答案打分，检查比对逻辑：召回应是 100%，上市期差 0 天，背书全对。"""
    evidence, results = read_json(EVIDENCE, {}), {}
    for variety, rows in cases(min_regions).items():
        found = [{**r, "id": "o" + r["id"], "evidence": evidence.get(r["id"]) or {}, "sources": ["https://example.com"]} for r in rows]
        results[variety] = {**score_case(rows, found, evidence), "stats": trace_stats(Path("/nonexistent"))}
    return {"total": totals(results), "cases": results}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="python -m xuanpin.evaluate", description="搜索准确率评测")
    sub = ap.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("cases", help="列出题目")
    c.add_argument("--min", type=int, default=MIN_REGIONS)
    r = sub.add_parser("run", help="跑题并打分（要 API Key）")
    r.add_argument("--only", default="", help="只跑这几个单品，逗号分开")
    r.add_argument("--limit", type=int, default=0, help="只跑前几道")
    r.add_argument("-j", "--jobs", type=int, default=2)
    r.add_argument("--min", type=int, default=MIN_REGIONS)
    r.add_argument("--prompt", default=PROMPT)
    r.add_argument("--label", default="", help="给这次评测起个名字，如 baseline、embedding")
    r.add_argument("--into", type=Path, help="补跑进已有的评测目录；不写 --only 就补跑里面出错的题")
    s = sub.add_parser("score", help="重新打分")
    s.add_argument("run", type=Path)
    sub.add_parser("oracle", help="用标准答案自测打分逻辑")
    one = sub.add_parser("_one")
    one.add_argument("variety")
    one.add_argument("--prompt", default=PROMPT)
    args = ap.parse_args(argv)

    if args.cmd == "cases":
        for variety, rows in cases(args.min).items():
            print(f"{variety}（{len(rows)}）：{'、'.join(r['name'] for r in rows)}")
    elif args.cmd == "run":
        all_cases = cases(args.min)
        into = (args.into if args.into.is_absolute() else PROJECT_ROOT / args.into) if args.into else None
        failed = (read_json(into / "summary.json", {}).get("total") or {}).get("failed") or [] if into else []
        picked = [v.strip() for v in args.only.split(",") if v.strip()] or failed or list(all_cases)
        unknown = [v for v in picked if v not in all_cases]
        if unknown:
            raise SystemExit(f"没有这几道题：{'、'.join(unknown)}。用 cases 看题目。")
        run_cases(picked[: args.limit] if args.limit else picked, max(1, args.jobs), args.prompt, args.min, args.label, into)
    elif args.cmd == "score":
        run = args.run if args.run.is_absolute() else PROJECT_ROOT / args.run
        print(report(score_run(run)))
    elif args.cmd == "oracle":
        t = oracle()["total"]
        print(json.dumps(t, ensure_ascii=False, indent=1))
    elif args.cmd == "_one":
        asyncio.run(_one(args.variety, args.prompt))


if __name__ == "__main__":
    main()
