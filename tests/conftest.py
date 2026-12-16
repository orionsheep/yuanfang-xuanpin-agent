import os

# 测试里不开定时巡检（它会联网查天气）；要测巡检的用例自己传 settings
os.environ["XUANPIN_PATROL_AT"] = "off"
