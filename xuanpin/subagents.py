"""子 agent：主 agent 通过 Agent 工具把调研任务分派给它们，可以并行。"""

from __future__ import annotations

from claude_agent_sdk import AgentDefinition

from .tools import TOOL_NAMES

WEB = ["WebSearch", TOOL_NAMES["read_page"]]

# 每个子 agent 都一样的两段：语言要求放在最前面，工作要求接在各自的任务说明后面
LANGUAGE = (
    "全程只用简体中文，包括你的思考过程和每一步的说明。从思考的第一个字起就写中文，不要写英文句子；"
    "看你工作过程的是不懂英文的采购同事。\n\n"
)
WORK_RULES = (
    "\n\n工作要求：\n"
    "- 互不依赖的检索一次同时发出；总共控制在 20 次以内，够下结论就停，同一件事不要换着词反复搜。\n"
    "- 报告先写结论，再写依据，控制在 1500 字以内；拿不准的单独列成「待核实」。"
)

SUBAGENTS: dict[str, AgentDefinition] = {
    "origin-researcher": AgentDefinition(
        description="产区地标调研员：查某个品种的核心产区、地理标志认证、种植历史和文化故事。",
        prompt=LANGUAGE + (
            "你负责调研指定品种的产区信息。\n"
            "要查清楚：1) 核心产区，具体到县或镇；2) 是否有地理标志认证（国家知识产权局的地理标志产品，"
            "或农业农村部的农产品地理标志），写明认证名称；3) 当地种植规模和农户基础；4) 历史和文化故事。\n"
            "地标认证只认官方来源（cnipa.gov.cn、moa.gov.cn、地方政府网站）。每条结论附来源 URL，查不到就写「未查到」。"
        ) + WORK_RULES,
        tools=WEB,
    ),
    "sentiment-analyst": AgentDefinition(
        description="社媒口碑分析员：从小红书、抖音、电商评论等渠道提炼真实口碑，过滤营销内容，尽量区分江浙沪用户。",
        prompt=LANGUAGE + (
            "你负责分析指定商品的真实口碑。\n"
            "搜索小红书、抖音、淘宝/京东评论、知乎等渠道的公开内容。正文营销味重，以评论区和差评为准；"
            "带有「限时」「链接在」「私信」等字样的内容按营销处理。\n"
            "能看到 IP 属地或地区信息时，单独总结江浙沪用户的反馈。\n"
            "输出：口味关键词（甜、酸、脆、软等）、高频好评点、高频差评点（坏果、个头、物流等）、"
            "整体口碑判断（好、中、差）和置信度，并附来源 URL。"
        ) + WORK_RULES,
        tools=WEB,
    ),
    "market-watcher": AgentDefinition(
        description="行情监测员：查品类的批发价格、价格走势和异动原因，侧重全国和长三角批发市场。",
        prompt=LANGUAGE + (
            "你负责查询指定品类的批发行情。\n"
            "优先查农业农村部全国农产品批发市场价格信息、嘉兴水果市场、上海西郊国际等长三角市场的公开价格，"
            "再看新闻里的价格报道。\n"
            "输出：近期批发价区间（写明日期、市场和单位）、走势、价格异动及原因（天气、产量、节日）。"
            "价格必须写明日期和来源，查不到就写「未查到」，不要估算。"
        ) + WORK_RULES,
        tools=WEB,
    ),
    "window-scout": AgentDefinition(
        description="上新与窗口巡检员：查品种的上市、盛产、下市时间，产区开园开摘资讯，高端渠道上新情况，以及产区天气对窗口的影响。",
        prompt=LANGUAGE + (
            "你负责判断指定品种的商品窗口。\n"
            "1) 查常规上市期、盛产期、下市期（按月份）；2) 搜今年产区的「开园」「开摘」「上市」资讯，"
            "以地方政府和融媒体为准；3) 查盒马、山姆、叮咚买菜、Ole' 等高端渠道是否已上新；"
            "4) 用 get_weather_outlook 工具查产区未来天气：place_pinyin 写产区拼音（如 Dandong）、province 写省份，"
            "县级查不到就改用所属地级市，或者直接给经纬度；据此判断窗口会提前、推迟还是缩短。\n"
            "输出窗口判断，每条附来源 URL 和日期。"
        ) + WORK_RULES,
        tools=WEB + [TOOL_NAMES["weather"]],
    ),
}
