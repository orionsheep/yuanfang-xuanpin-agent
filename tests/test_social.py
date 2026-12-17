"""社媒和评论区（TikHub）：解析、计数、密钥存放、接口开关。不联网，不花钱：TikHub 用 MockTransport 假装。"""

import asyncio
import json
import os
import stat

import httpx
import pytest
from starlette.testclient import TestClient

from xuanpin import agent
from xuanpin.config import load_settings
from xuanpin.guard import Access
from xuanpin.keys import Keys, KeysError
from xuanpin.server import create_app
from xuanpin.tools import SOCIAL_TOOLS, social

KEY = "tikhub-test-key-0123456789"

XHS_SEARCH = {"code": 200, "data": {"data": {"search_id": "s1", "search_session_id": "ss1", "items": [
    {"model_type": "note", "note": {"id": "697c0eee000000000a03c308", "title": "丹东99草莓真的甜吗", "desc": "测评 #草莓",
                                    "type": "normal", "liked_count": "1.2万", "collected_count": 300, "comments_count": 88,
                                    "timestamp": 1765000000, "xsec_token": "tok", "user": {"nickname": "小鹿"}}},
    {"model_type": "hot_query", "hot_query": {"id": "abc", "title": "大家都在搜"}},
]}}}

XHS_COMMENTS = {"code": 200, "data": {"data": {"cursor": "c2", "has_more": False, "comments": [
    {"id": "c1", "content": "很甜，水分足，就是贵", "like_count": "35", "ip_location": "浙江", "time": 1765000000000,
     "user": {"nickname": "a"}, "sub_comment_count": 2},
    {"id": "c2", "content": "收到坏了两个", "like_count": 3, "ip_location": "IP属地：上海", "time": 1765000000000, "user": {"nickname": "b"}},
    {"id": "c3", "content": "一般般，偏酸", "like_count": 10, "ip_location": "辽宁", "user": {"nickname": "c"}},
    {"id": "c4", "content": "求链接", "like_count": 0, "user": {"nickname": "d"}},
]}}}

DY_SEARCH = {"code": 200, "data": {"cursor": 10, "search_id": "x", "business_data": [
    {"data_id": "0", "type": 1, "data": {"type": 1, "aweme_info": {
        "aweme_id": "7448118827402972455", "desc": "独流老醋 开箱", "create_time": 1765000000,
        "author": {"nickname": "老王"}, "statistics": {"digg_count": 5000, "comment_count": 420, "collect_count": 30, "share_count": 9}}}},
]}}

DY_COMMENTS = {"code": 200, "data": {"cursor": 20, "has_more": 0, "comments": [
    {"cid": "1", "text": "江苏人表示酸度刚好", "digg_count": 12, "ip_label": "江苏", "create_time": 1765000000, "user": {"nickname": "x"}},
]}}


def mock(routes, seen=None):
    """routes: 路径 → (状态码, JSON)。seen 记下每次请求。"""
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        status, body = routes.get(request.url.path, (404, {"detail": "no"}))
        return httpx.Response(status, json=body)
    return httpx.MockTransport(handler)


def run(coro):
    return asyncio.run(coro)


# ---------- 解析 ----------

@pytest.mark.parametrize("raw, want", [("1.2万", 12000), ("3456", 3456), ("10w+", 100000), (88, 88), ("", None), ("赞", None), (True, None)])
def test_count(raw, want):
    assert social.count(raw) == want


def test_region_and_day():
    assert social.region("IP属地：浙江") == "浙江" and social.region("上海市") == "上海" and social.region("广西壮族自治区") == "广西"
    assert social.day(1765000000) == social.day(1765000000000) == "2025-12-06"
    assert social.day(None) == "" and social.day("昨天 12:00") == "昨天 12:00"


def test_xhs_notes_skip_non_notes():
    notes = social.xhs_notes(XHS_SEARCH["data"])
    assert len(notes) == 1
    n = notes[0]
    assert n["likes"] == 12000 and n["comments"] == 88 and n["author"] == "小鹿" and n["type"] == "图文"
    assert n["url"] == "https://www.xiaohongshu.com/explore/697c0eee000000000a03c308?xsec_token=tok"


def test_douyin_videos():
    [v] = social.douyin_videos(DY_SEARCH["data"])
    assert v["id"] == "7448118827402972455" and v["likes"] == 5000 and v["comments"] == 420 and v["author"] == "老王"


def test_summarize_counts_jzh():
    result = social.summarize(social.comments_of(XHS_COMMENTS["data"]))
    assert result["comments_read"] == 4 and result["ip_shown"] == 3
    assert result["jzh_count"] == 2 and result["jzh_share"] == "67%"
    assert result["comments"][0].startswith("[浙江 · 赞 35")              # 按点赞排
    assert all(("浙江" in c or "上海" in c) for c in result["jzh_comments"])
    assert social.summarize([])["jzh_share"] == "分不出地区"


# ---------- 请求 ----------

def test_search_xhs_sends_key_and_paging():
    seen = []
    t = mock({"/api/v1/xiaohongshu/app_v2/search_notes": (200, XHS_SEARCH)}, seen)
    result = run(social.search(KEY, None, "xhs", "丹东草莓", sort="最多评论", transport=t))
    assert seen[0].headers["authorization"] == f"Bearer {KEY}"
    assert seen[0].url.params["sort_type"] == "comment_descending"
    assert result["found"] == 1 and json.loads(result["next"]) == {"page": 2, "search_id": "s1", "search_session_id": "ss1"}
    run(social.search(KEY, None, "xhs", "丹东草莓", next_token=result["next"], transport=t))
    assert seen[1].url.params["page"] == "2" and seen[1].url.params["search_id"] == "s1"


def test_search_douyin_posts_body():
    seen = []
    t = mock({"/api/v1/douyin/search/fetch_video_search_v2": (200, DY_SEARCH)}, seen)
    result = run(social.search(KEY, None, "douyin", "独流老醋", sort="最多点赞", time_range="半年内", transport=t))
    body = json.loads(seen[0].content)
    assert seen[0].method == "POST" and body["sort_type"] == "1" and body["publish_time"] == "180"
    assert result["items"][0]["url"] == "https://www.douyin.com/video/7448118827402972455"


def test_comments_from_links():
    seen = []
    t = mock({"/api/v1/xiaohongshu/app_v2/get_note_comments": (200, XHS_COMMENTS),
              "/api/v1/douyin/app/v3/fetch_video_comments": (200, DY_COMMENTS)}, seen)
    r = run(social.comments(KEY, None, "xhs", "https://www.xiaohongshu.com/explore/697c0eee000000000a03c308?xsec_token=1", pages=3, transport=t))
    assert seen[0].url.params["note_id"] == "697c0eee000000000a03c308" and r["jzh_count"] == 2
    assert len(seen) == 1                       # has_more 是 False，不再翻页
    run(social.comments(KEY, None, "xhs", "http://xhslink.com/a/AbCd", transport=t))
    assert seen[1].url.params["share_text"] == "http://xhslink.com/a/AbCd" and seen[1].url.params["note_id"] == ""
    r = run(social.comments(KEY, None, "douyin", "https://www.douyin.com/video/7448118827402972455", transport=t))
    assert seen[2].url.params["aweme_id"] == "7448118827402972455" and r["jzh_count"] == 1


def test_bad_target_not_billed():
    seen = []
    t = mock({}, seen)
    with pytest.raises(social.SocialError, match="24 位"):
        run(social.comments(KEY, None, "xhs", "丹东草莓", transport=t))
    with pytest.raises(social.SocialError, match="xhs"):
        run(social.search(KEY, None, "weibo", "x", transport=t))
    assert seen == []


@pytest.mark.parametrize("status, words", [(401, "重新填"), (402, "余额不足"), (429, "太频繁")])
def test_http_errors(status, words):
    t = mock({"/api/v1/xiaohongshu/app_v2/search_notes": (status, {"detail": "x"})})
    with pytest.raises(social.SocialError, match=words):
        run(social.search(KEY, None, "xhs", "草莓", transport=t))


def test_no_key_and_budget():
    with pytest.raises(social.SocialError, match="设置"):
        run(social.search("", None, "xhs", "草莓"))
    t = mock({"/api/v1/xiaohongshu/app_v2/search_notes": (200, XHS_SEARCH)})
    budget = social.Budget(1)
    run(social.search(KEY, budget, "xhs", "草莓", transport=t))
    with pytest.raises(social.SocialError, match="用完"):
        run(social.search(KEY, budget, "xhs", "草莓", transport=t))


# ---------- 密钥和开关 ----------

def test_keys_store(tmp_path, monkeypatch):
    monkeypatch.delenv("TIKHUB_API_KEY", raising=False)
    keys = Keys(tmp_path / "keys.json")
    assert keys.status()["tikhub"] == {"set": False, "tail": "", "source": ""}
    keys.set_tikhub(f"Bearer {KEY}")
    assert keys.tikhub() == KEY and keys.status()["tikhub"] == {"set": True, "tail": "6789", "source": "page"}
    assert stat.S_IMODE(os.stat(tmp_path / "keys.json").st_mode) == 0o600
    with pytest.raises(KeysError):
        keys.set_tikhub("有 空格 的")
    monkeypatch.setenv("TIKHUB_API_KEY", "env-key-abcdefghijklmn")
    keys.set_tikhub("")
    assert keys.tikhub() == "env-key-abcdefghijklmn" and keys.status()["tikhub"]["source"] == "env"


def _settings(tmp_path):
    s = load_settings()
    return type(s)(**{**s.__dict__, "output_dir": tmp_path, "agent_home": tmp_path / "home", "deepseek_api_key": "test"})


def test_options_only_with_key(tmp_path, monkeypatch):
    monkeypatch.delenv("TIKHUB_API_KEY", raising=False)
    settings = _settings(tmp_path)
    off = agent.build_options(settings)
    assert not set(SOCIAL_TOOLS) & set(off.allowed_tools) and "search_social" not in off.system_prompt
    assert not set(SOCIAL_TOOLS) & set(off.agents["sentiment-analyst"].tools)
    Keys(tmp_path / "keys.json").set_tikhub(KEY)
    on = agent.build_options(settings)
    assert set(SOCIAL_TOOLS) <= set(on.allowed_tools) and "search_social" in on.system_prompt
    assert set(SOCIAL_TOOLS) <= set(on.agents["sentiment-analyst"].tools)


def test_settings_api(tmp_path, monkeypatch):
    monkeypatch.delenv("TIKHUB_API_KEY", raising=False)
    monkeypatch.setattr(social, "account", lambda key, transport=None: _async({"ok": True, "balance": 3.5, "email": ""}))
    with TestClient(create_app(_settings(tmp_path), Access()), base_url="http://127.0.0.1:8765") as client:
        assert client.get("/api/settings").json()["tikhub"]["set"] is False
        res = client.post("/api/settings", json={"tikhub_key": KEY})
        assert res.status_code == 200 and res.json()["tikhub"]["tail"] == "6789" and KEY not in res.text
        assert KEY not in client.get("/api/meta").text
        assert client.post("/api/settings/tikhub/test", json={}).json()["balance"] == 3.5
        assert client.post("/api/settings", json={"tikhub_key": "坏 key"}).status_code == 400
        assert client.post("/api/settings", json={"tikhub_key": KEY}, headers={"origin": "http://evil.example"}).status_code == 403


async def _async(value):
    return value
