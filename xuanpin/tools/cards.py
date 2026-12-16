"""品类卡：调研的标准产出。保存为 JSON 和 Markdown，并可推送到飞书多维表格。"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

CARD_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "category": {"type": "string", "description": "大品类，如 草莓"},
        "variety": {"type": "string", "description": "品种，如 丹东 99 草莓（红颜 99）"},
        "origins": {
            "type": "array",
            "description": "核心产区，最重要的排最前，最多 3 个",
            "items": {
                "type": "object",
                "properties": {
                    "region": {"type": "string", "description": "产区，具体到县或镇"},
                    "gi_certification": {"type": "string", "description": "地理标志的名称和类型，如「东港草莓」地理标志证明商标；没有就写「无」，没查到写「未查到」"},
                    "notes": {"type": "string", "description": "种植规模、农户基础、代表主体，80 字以内"},
                },
                "required": ["region", "gi_certification"],
            },
        },
        "season_window": {
            "type": "object",
            "description": "商品窗口",
            "properties": {
                "listing": {"type": "string", "description": "常规上市期，只写时间，如 12 月上旬"},
                "peak": {"type": "string", "description": "盛产期，只写时间"},
                "delisting": {"type": "string", "description": "下市期，只写时间"},
                "months": {
                    "type": "object",
                    "description": "同一个窗口按月份写，页面用它画窗口条。上市和下市月份能确定就必填，确定不了就整个省略",
                    "properties": {
                        "listing_month": {"type": "integer", "minimum": 1, "maximum": 12},
                        "peak_months": {"type": "array", "items": {"type": "integer", "minimum": 1, "maximum": 12}},
                        "delisting_month": {"type": "integer", "minimum": 1, "maximum": 12},
                    },
                    "required": ["listing_month", "peak_months", "delisting_month"],
                },
                "this_year": {"type": "string", "description": "今年的实际情况或预判，含天气影响，120 字以内"},
            },
            "required": ["listing", "peak", "delisting"],
        },
        "taste_profile": {"type": "array", "items": {"type": "string"}, "description": "口味关键词，每个不超过 8 个字"},
        "reputation": {
            "type": "object",
            "properties": {
                "overall": {"type": "string", "enum": ["好", "中", "差", "未知"]},
                "positives": {"type": "array", "items": {"type": "string"}, "description": "高频好评，每条一句话，最多 5 条"},
                "negatives": {"type": "array", "items": {"type": "string"}, "description": "高频差评，每条一句话，最多 5 条"},
                "jzh_users": {"type": "string", "description": "江浙沪用户的反馈摘要，100 字以内"},
            },
            "required": ["overall"],
        },
        "price_reference": {"type": "string", "description": "批发价参考，写明日期、市场、规格和单位，150 字以内"},
        "culture_story": {"type": "string", "description": "可用于推文的历史和文化故事，200 字以内"},
        "risks": {"type": "array", "items": {"type": "string"}, "description": "风险提示，每条一句话，最重要的排最前，最多 6 条"},
        "recommendation": {
            "type": "object",
            "properties": {
                "score": {"type": "integer", "minimum": 1, "maximum": 5, "description": "推荐指数 1-5"},
                "reason": {"type": "string", "description": "先说推荐还是不推荐，再说理由，100 字以内"},
                "suggested_action": {"type": "string", "description": "下一步建议，写明做什么、什么时候做，如 12 月 25 日前联系东港供应商要样品，80 字以内"},
            },
            "required": ["score", "reason"],
        },
        "to_verify": {"type": "array", "items": {"type": "string"}, "description": "需要人工核实的事项，只留会影响选品决定的，最重要的排最前，最多 8 条"},
        "sources": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {"title": {"type": "string"}, "url": {"type": "string"}},
                "required": ["url"],
            },
        },
    },
    "required": ["category", "variety", "origins", "season_window", "reputation", "recommendation", "sources"],
}


def _slug(text: str) -> str:
    return re.sub(r"[\\/:*?\"<>|\s]+", "_", text).strip("_")[:60] or "card"


def card_to_markdown(card: dict[str, Any]) -> str:
    sw = card.get("season_window", {})
    rep = card.get("reputation", {})
    rec = card.get("recommendation", {})
    lines = [
        f"# 品类卡｜{card.get('variety', '')}",
        f"大品类：{card.get('category', '')}　｜　推荐指数：{'★' * int(rec.get('score', 0))}{'☆' * (5 - int(rec.get('score', 0)))}",
        "",
        "## 核心产区",
        *[f"- {o.get('region')}（地标：{o.get('gi_certification')}）{('— ' + o['notes']) if o.get('notes') else ''}" for o in card.get("origins", [])],
        "",
        "## 商品窗口",
        f"- 上市：{sw.get('listing', '')}　盛产：{sw.get('peak', '')}　下市：{sw.get('delisting', '')}",
        f"- 今年：{sw.get('this_year', '—')}",
        "",
        "## 口味与口碑",
        f"- 口味：{'、'.join(card.get('taste_profile', [])) or '—'}",
        f"- 整体口碑：{rep.get('overall', '未知')}",
        f"- 好评：{'；'.join(rep.get('positives', [])) or '—'}",
        f"- 差评：{'；'.join(rep.get('negatives', [])) or '—'}",
        f"- 江浙沪用户：{rep.get('jzh_users', '—')}",
        "",
        "## 行情",
        f"- {card.get('price_reference', '—')}",
        "",
        "## 文化故事",
        card.get("culture_story", "—") or "—",
        "",
        "## 选品建议",
        f"- {rec.get('reason', '')}",
        f"- 下一步：{rec.get('suggested_action', '—')}",
        "",
        "## 风险提示",
        *([f"- {r}" for r in card.get("risks", [])] or ["- —"]),
        "",
        "## 待人工核实",
        *([f"- [ ] {v}" for v in card.get("to_verify", [])] or ["- 无"]),
        "",
        "## 信息来源",
        *[f"- [{s.get('title') or s['url']}]({s['url']})" for s in card.get("sources", [])],
    ]
    return "\n".join(lines) + "\n"


def save_card(card: dict[str, Any], output_dir: Path) -> dict[str, str]:
    cards_dir = output_dir / "cards"
    cards_dir.mkdir(parents=True, exist_ok=True)
    stem = f"{_slug(card.get('variety') or card.get('category') or 'card')}_{datetime.now():%Y%m%d_%H%M%S}"
    card = {**card, "generated_at": datetime.now().isoformat(timespec="seconds")}
    json_path = cards_dir / f"{stem}.json"
    md_path = cards_dir / f"{stem}.md"
    json_path.write_text(json.dumps(card, ensure_ascii=False, indent=2), encoding="utf-8")
    md_path.write_text(card_to_markdown(card), encoding="utf-8")
    return {"json": str(json_path), "markdown": str(md_path)}


def card_to_feishu_fields(card: dict[str, Any]) -> dict[str, Any]:
    """映射到飞书多维表格「待确认」表的字段（表里需要建同名的文本或数字字段）。"""
    sw = card.get("season_window", {})
    rec = card.get("recommendation", {})
    return {
        "品种": card.get("variety", ""),
        "大品类": card.get("category", ""),
        "核心产区": "；".join(f"{o.get('region')}（{o.get('gi_certification')}）" for o in card.get("origins", [])),
        "上市期": sw.get("listing", ""),
        "盛产期": sw.get("peak", ""),
        "下市期": sw.get("delisting", ""),
        "口碑": card.get("reputation", {}).get("overall", "未知"),
        "推荐指数": int(rec.get("score", 0)),
        "推荐理由": rec.get("reason", ""),
        "待核实": "；".join(card.get("to_verify", [])),
        "调研卡": card_to_markdown(card),
    }
