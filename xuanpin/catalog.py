"""给人看的名字：剧本、子 agent 的中文名和示例问法。前端和命令行打印都从这里取。"""

from __future__ import annotations

SKILL_INFO: dict[str, dict[str, str]] = {
    "new-product-research": {
        "label": "新品调研",
        "blurb": "调研一个品种，四位研究员并行查产区、窗口、口碑和行情，产出品类卡。",
        "example": "调研一下丹东 99 草莓",
    },
    "season-window-patrol": {
        "label": "时令窗口巡检",
        "blurb": "未来 2～6 周哪些品种快上市、快下市、可以返场。",
        "example": "未来一个月有哪些高端水果快上市了？",
    },
    "sentiment-analysis": {
        "label": "口碑舆情分析",
        "blurb": "从社媒和电商评论里提炼真实口碑，区分江浙沪用户。",
        "example": "云南蓝莓今年的口碑怎么样？",
    },
    "market-watch": {
        "label": "行情监测",
        "blurb": "查批发价、走势和价格异动的原因。",
        "example": "智利车厘子现在进货划算吗？",
    },
}

AGENT_INFO: dict[str, dict[str, str]] = {
    "origin-researcher": {"label": "产区地标调研员", "short": "产区地标"},
    "sentiment-analyst": {"label": "社媒口碑分析员", "short": "口碑舆情"},
    "market-watcher": {"label": "行情监测员", "short": "批发行情"},
    "window-scout": {"label": "上新与窗口巡检员", "short": "上市窗口"},
    "general-purpose": {"label": "临时助手", "short": "临时助手"},   # 内置角色，已停用，只在旧会话里有
}

MAIN_AGENT_LABEL = "主研究员"


def skill_info(name: str | None) -> dict[str, str]:
    name = name or ""
    return SKILL_INFO.get(name, {"label": name or "剧本", "blurb": "", "example": ""})


def agent_info(role: str | None) -> dict[str, str]:
    role = role or ""
    return AGENT_INFO.get(role, {"label": role or "子 agent", "short": role or "子 agent"})
