"""给人看的名字：剧本、研究员的中文名和示例问法。前端和命令行打印都从这里取。"""

from __future__ import annotations

SKILL_INFO: dict[str, dict[str, str]] = {
    "product-table": {
        "label": "按单品出表",
        "blurb": "给一个单品，查出核心产区、上市期和背书，一个产区一行，填进选品表。",
        "example": "菜心有哪些核心产区？各自什么时候上市、有什么背书？",
    },
    "season-picks": {
        "label": "按时令配组合",
        "blurb": "从表里挑当季的配成一组，说清哪个先下市、谁来接档。",
        "example": "12 月下旬给客户配一组当季的，放哪几样？",
    },
    "credential-check": {
        "label": "补查背书",
        "blurb": "给表里的行补查非遗、获奖、高端渠道和供应商，写清是谁的、哪一年。",
        "example": "给象山红美人补查获奖、高端渠道和供应商",
    },
    "sentiment-analysis": {
        "label": "口碑和口味",
        "blurb": "看真实评论，判断合不合江浙沪的口味。",
        "example": "独流老醋的口碑怎么样？江浙沪的人吃得惯吗？",
    },
    # 下面几本已经停用，只在以前的会话里有
    "new-product-research": {"label": "新品调研", "blurb": "", "example": ""},
    "season-window-patrol": {"label": "时令窗口巡检", "blurb": "", "example": ""},
    "market-watch": {"label": "行情监测", "blurb": "", "example": ""},
}

AGENT_INFO: dict[str, dict[str, str]] = {
    "origin-researcher": {"label": "产区调研员", "short": "核心产区"},
    "credential-researcher": {"label": "背书与供应商调研员", "short": "背书供应商"},
    "sentiment-analyst": {"label": "口碑分析员", "short": "口碑口味"},
    "window-scout": {"label": "上市窗口调研员", "short": "上市窗口"},
    "fact-checker": {"label": "核查员", "short": "核对来源"},
    "market-watcher": {"label": "行情监测员", "short": "批发行情"},      # 已停用，只在以前的会话里有
    "general-purpose": {"label": "临时助手", "short": "临时助手"},       # 内置角色，已停用
}

MAIN_AGENT_LABEL = "主 Agent"


def skill_info(name: str | None) -> dict[str, str]:
    name = name or ""
    return SKILL_INFO.get(name, {"label": name or "剧本", "blurb": "", "example": ""})


def agent_info(role: str | None) -> dict[str, str]:
    role = role or ""
    return AGENT_INFO.get(role, {"label": role or "子 agent", "short": role or "子 agent"})
