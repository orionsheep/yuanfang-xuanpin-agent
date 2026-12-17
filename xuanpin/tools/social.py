"""社媒和评论区：通过 TikHub（api.tikhub.io）搜小红书、抖音的笔记和视频，读评论区。

TikHub 是付费的第三方数据接口，按次计费，要在页面「设置」里填 API Key。我们不登录任何平台账号。
用的接口（以 TikHub OpenAPI 文档为准）：
    小红书搜索   GET  /api/v1/xiaohongshu/app_v2/search_notes
    小红书评论   GET  /api/v1/xiaohongshu/app_v2/get_note_comments（支持 xhslink 短链）
    抖音搜索     POST /api/v1/douyin/search/fetch_video_search_v2
    抖音评论     GET  /api/v1/douyin/app/v3/fetch_video_comments
    抖音链接取id GET  /api/v1/douyin/web/get_aweme_id
    账户信息     GET  /api/v1/tikhub/user/get_user_info（设置页「测试」用）

文档只写了参数，没写返回结构，而且上游字段时常变化，所以这里不按固定路径取值：在返回的 JSON 里找
「长得像笔记 / 视频 / 评论」的对象，字段名列了几种常见写法。
评论带 IP 属地时，江浙沪的条数和原话由代码数出来，不让模型估。
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone, timedelta
from typing import Any, Iterator

import httpx

BASE_URL = "https://api.tikhub.io"
TIMEOUT = httpx.Timeout(45, connect=8)      # 文档建议 30～60 秒
PLATFORMS = {"xhs": "小红书", "douyin": "抖音"}
JZH = ("江苏", "浙江", "上海")
CN_TZ = timezone(timedelta(hours=8))
TEXT_CHARS = 280            # 一条评论、一段笔记描述最多给模型这么多字
MAX_PAGES = 3               # 评论一次最多翻几页（每页都计费）

XHS_SORT = {"综合": "general", "最多点赞": "popularity_descending", "最多评论": "comment_descending",
            "最多收藏": "collect_descending", "最新": "time_descending"}
DY_SORT = {"综合": "0", "最多点赞": "1", "最新": "2"}
XHS_TIME = {"不限": "不限", "一天内": "一天内", "一周内": "一周内", "半年内": "半年内"}
DY_TIME = {"不限": "0", "一天内": "1", "一周内": "7", "半年内": "180"}
COMMENT_SORT = {"最热": "like_count", "最新": "latest_v2"}

_XHS_ID = re.compile(r"(?:explore|discovery/item|search_result|item)/([0-9a-f]{24})")
_HEX24 = re.compile(r"^[0-9a-f]{24}$")
_DY_ID = re.compile(r"(?:/video/|/note/|modal_id=|aweme_id=)(\d{15,21})")
_DIGITS = re.compile(r"^\d{15,21}$")


class SocialError(Exception):
    """给模型看的错误：写清楚怎么办。"""


class Budget:
    """一轮调研最多调多少次 TikHub（每次都计费）。"""

    def __init__(self, limit: int):
        self.left = limit

    def take(self) -> None:
        if self.left <= 0:
            raise SocialError("这一轮调 TikHub 的次数用完了（每次都计费）。用手里已有的评论下结论，或者改用 WebSearch。")
        self.left -= 1


# ---------- 请求 ----------

_STATUS = {
    401: "TikHub API Key 不对或过期了，请到页面左下角「设置」里重新填。",
    402: "TikHub 账户余额不足，请充值后再试。",
    403: "TikHub 账户没有权限（可能被停用或邮箱没验证）。",
    404: "TikHub 没找到这条内容（可能已删除或链接不对）。",
    429: "TikHub 请求太频繁，稍等再试，不要连续重试。",
}


async def call(key: str, method: str, path: str, budget: Budget | None = None, *,
               params: dict[str, Any] | None = None, body: dict[str, Any] | None = None,
               transport: httpx.AsyncBaseTransport | None = None) -> Any:
    """调一次 TikHub，返回 data 字段。"""
    if not key:
        raise SocialError("还没有填 TikHub API Key：请同事到页面左下角「设置」里填，这次先用 WebSearch。")
    if budget:
        budget.take()
    headers = {"Authorization": f"Bearer {key}", "Accept": "application/json"}
    try:
        async with httpx.AsyncClient(base_url=BASE_URL, timeout=TIMEOUT, headers=headers, transport=transport) as client:
            resp = await client.request(method, path, params=params, json=body)
    except httpx.TimeoutException:
        raise SocialError("TikHub 超时没有响应，稍后再试一次；还不行就改用 WebSearch。") from None
    except httpx.HTTPError as exc:
        raise SocialError(f"连不上 TikHub：{type(exc).__name__}") from None
    if resp.status_code != 200:
        message = _STATUS.get(resp.status_code) or f"TikHub 返回 {resp.status_code}"
        try:
            detail = resp.json()
            extra = detail.get("message_zh") or detail.get("message") or detail.get("detail")
            if extra and resp.status_code not in _STATUS:
                message += f"：{str(extra)[:200]}"
        except ValueError:
            pass
        raise SocialError(message)
    try:
        payload = resp.json()
    except ValueError:
        raise SocialError("TikHub 返回的不是 JSON。") from None
    return payload.get("data") if isinstance(payload, dict) else payload


# ---------- 在 JSON 里找东西 ----------

def walk(node: Any) -> Iterator[dict[str, Any]]:
    """深度优先列出所有 dict。"""
    stack = [node]
    while stack:
        cur = stack.pop()
        if isinstance(cur, dict):
            yield cur
            stack.extend(reversed(list(cur.values())))
        elif isinstance(cur, list):
            stack.extend(reversed(cur))


def pick(d: dict[str, Any], *paths: str) -> Any:
    """按「a.b.c」取第一个有值的。"""
    for path in paths:
        cur: Any = d
        for part in path.split("."):
            cur = cur.get(part) if isinstance(cur, dict) else None
        if cur not in (None, "", [], {}):
            return cur
    return None


def count(value: Any) -> int | None:
    """「1.2万」「3456」「10w+」→ 整数。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    text = str(value).strip().lower().rstrip("+")
    m = re.match(r"^([\d.]+)\s*(万|w|千|k|亿)?$", text)
    if not m:
        return None
    try:
        num = float(m[1])
    except ValueError:
        return None
    return int(num * {"万": 1e4, "w": 1e4, "千": 1e3, "k": 1e3, "亿": 1e8}.get(m[2] or "", 1))


def day(value: Any) -> str:
    """秒或毫秒时间戳 → 2026-12-01；本来就是字符串的原样给。"""
    if isinstance(value, str) and not value.isdigit():
        return value[:16]
    try:
        ts = float(value)
    except (TypeError, ValueError):
        return ""
    if ts > 1e12:
        ts /= 1000
    if ts < 1e9:
        return ""
    return datetime.fromtimestamp(ts, CN_TZ).strftime("%Y-%m-%d")


def clip(text: Any, limit: int = TEXT_CHARS) -> str:
    text = re.sub(r"\s+", " ", str(text or "")).strip()
    return text if len(text) <= limit else text[:limit] + "…"


def region(value: Any) -> str:
    """「IP属地：浙江」「浙江省」→「浙江」。"""
    text = str(value or "").strip()
    text = re.sub(r"^(ip属地|IP属地|IP)[:：\s]*", "", text)
    for suffix in ("壮族自治区", "回族自治区", "维吾尔自治区", "特别行政区", "自治区", "省", "市"):
        text = text.removesuffix(suffix)
    return text


# ---------- 笔记 / 视频 ----------

def xhs_notes(data: Any) -> list[dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for d in walk(data):
        nid = d.get("id") or d.get("note_id")
        if not (isinstance(nid, str) and _HEX24.match(nid)):
            continue
        title = pick(d, "title", "display_title", "note_card.display_title", "name")
        desc = pick(d, "desc", "note_card.desc")
        likes = pick(d, "liked_count", "likes", "interact_info.liked_count", "note_card.interact_info.liked_count")
        if title is None and desc is None:
            continue
        if likes is None and not any(k in d for k in ("user", "note_card", "type", "model_type")):
            continue                     # 只是带 id 的别的东西（话题、用户）
        item = {
            "id": nid,
            "title": clip(title, 80),
            "desc": clip(desc, 160),
            "author": pick(d, "user.nickname", "user.nick_name", "note_card.user.nickname", "author.nickname") or "",
            "likes": count(likes),
            "collects": count(pick(d, "collected_count", "interact_info.collected_count", "note_card.interact_info.collected_count")),
            "comments": count(pick(d, "comments_count", "comment_count", "interact_info.comment_count", "note_card.interact_info.comment_count")),
            "date": day(pick(d, "timestamp", "time", "publish_time", "last_update_time", "note_card.time")),
            "type": "视频" if pick(d, "type", "note_card.type") == "video" else "图文",
            "url": f"https://www.xiaohongshu.com/explore/{nid}",
        }
        token = pick(d, "xsec_token")
        if token:
            item["url"] += f"?xsec_token={token}"
        out.setdefault(nid, item)
    return list(out.values())


def douyin_videos(data: Any) -> list[dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for d in walk(data):
        aid = d.get("aweme_id")
        if not aid or "desc" not in d:
            continue
        aid = str(aid)
        stats = d.get("statistics") if isinstance(d.get("statistics"), dict) else {}
        out.setdefault(aid, {
            "id": aid,
            "title": clip(d.get("desc"), 120),
            "author": pick(d, "author.nickname") or "",
            "likes": count(stats.get("digg_count")),
            "collects": count(stats.get("collect_count")),
            "comments": count(stats.get("comment_count")),
            "shares": count(stats.get("share_count")),
            "date": day(d.get("create_time")),
            "ad": bool(pick(d, "is_ads", "commerce_info.ad_source", "anchor_info")),
            "url": f"https://www.douyin.com/video/{aid}",
        })
    return list(out.values())


# ---------- 评论 ----------

def comments_of(data: Any) -> list[dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for d in walk(data):
        text = d.get("content") if isinstance(d.get("content"), str) else d.get("text")
        cid = d.get("id") or d.get("cid") or d.get("comment_id")
        if not isinstance(text, str) or not text.strip() or not cid:
            continue
        if not isinstance(d.get("user") or d.get("user_info"), dict):
            continue                     # 评论都带发评论的人；没有的多半是笔记正文、话题
        out.setdefault(str(cid), {
            "text": clip(text),
            "likes": count(pick(d, "like_count", "digg_count", "liked_count")) or 0,
            "ip": region(pick(d, "ip_location", "ip_label", "ip_location_text")),
            "date": day(pick(d, "create_time", "time")),
            "replies": count(pick(d, "sub_comment_count", "reply_comment_total")) or 0,
        })
    return list(out.values())


def summarize(comments: list[dict[str, Any]], limit: int = 60) -> dict[str, Any]:
    """按点赞排，数出 IP 属地分布和江浙沪的条数。"""
    by_ip: dict[str, int] = {}
    for c in comments:
        by_ip[c["ip"] or "没显示"] = by_ip.get(c["ip"] or "没显示", 0) + 1
    with_ip = sum(n for ip, n in by_ip.items() if ip != "没显示")
    jzh = [c for c in comments if c["ip"] in JZH]
    ranked = sorted(comments, key=lambda c: -c["likes"])

    def line(c: dict[str, Any]) -> str:
        head = " · ".join(x for x in (c["ip"], f"赞 {c['likes']}" if c["likes"] else "", c["date"]) if x)
        return f"[{head}] {c['text']}" if head else c["text"]

    return {
        "comments_read": len(comments),
        "ip_shown": with_ip,
        "ip_top": dict(sorted(by_ip.items(), key=lambda kv: -kv[1])[:10]),
        "jzh_count": len(jzh),
        "jzh_share": f"{len(jzh) / with_ip:.0%}" if with_ip else "分不出地区",
        "jzh_comments": [line(c) for c in sorted(jzh, key=lambda c: -c["likes"])[:30]],
        "comments": [line(c) for c in ranked[:limit]],
    }


# ---------- 对外的两个操作 ----------

def _choice(table: dict[str, str], value: Any, default: str) -> str:
    return table.get(str(value or "").strip(), table[default])


async def search(key: str, budget: Budget | None, platform: str, keyword: str, sort: str = "综合",
                 time_range: str = "不限", page: int = 1, next_token: str = "",
                 transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    keyword = (keyword or "").strip()
    if not keyword:
        raise SocialError("keyword 不能为空。")
    state: dict[str, Any] = {}
    if next_token:
        try:
            state = json.loads(next_token)
        except ValueError:
            raise SocialError("next 要照抄上次结果里的 next，不要自己改。") from None
    if platform == "xhs":
        params = {"keyword": keyword, "page": max(1, int(state.get("page") or page or 1)),
                  "sort_type": _choice(XHS_SORT, sort, "综合"), "note_type": "不限",
                  "time_filter": _choice(XHS_TIME, time_range, "不限"),
                  "search_id": state.get("search_id", ""), "search_session_id": state.get("search_session_id", "")}
        data = await call(key, "GET", "/api/v1/xiaohongshu/app_v2/search_notes", budget, params=params, transport=transport)
        items = xhs_notes(data)
        nxt = {"page": params["page"] + 1,
               "search_id": _find(data, "search_id") or params["search_id"],
               "search_session_id": _find(data, "search_session_id") or params["search_session_id"]}
    elif platform == "douyin":
        body = {"keyword": keyword, "cursor": int(state.get("cursor") or 0), "sort_type": _choice(DY_SORT, sort, "综合"),
                "publish_time": _choice(DY_TIME, time_range, "不限"), "filter_duration": "0", "content_type": "0",
                "search_id": state.get("search_id", ""), "backtrace": state.get("backtrace", "")}
        data = await call(key, "POST", "/api/v1/douyin/search/fetch_video_search_v2", budget, body=body, transport=transport)
        items = douyin_videos(data)
        nxt = {"cursor": _find(data, "cursor"), "search_id": _find(data, "search_id") or "",
               "backtrace": _find(data, "backtrace") or ""}
        if nxt["cursor"] in (None, "", body["cursor"]):
            nxt = {}
    else:
        raise SocialError("platform 只能是 xhs（小红书）或 douyin（抖音）。")
    result: dict[str, Any] = {"platform": PLATFORMS[platform], "keyword": keyword, "found": len(items), "items": items}
    if not items:
        result["note"] = _upstream_hint(data) or "这一页没搜到内容，换个说法再搜一次；还没有就说明这个词在这个平台上讨论很少。"
    elif nxt:
        result["next"] = json.dumps(nxt, ensure_ascii=False)
    return result


async def comments(key: str, budget: Budget | None, platform: str, target: str, sort: str = "最热", pages: int = 1,
                   transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    target = (target or "").strip()
    if not target:
        raise SocialError("要给笔记或视频的 id，或者链接。")
    pages = max(1, min(MAX_PAGES, int(pages or 1)))
    found: list[dict[str, Any]] = []
    if platform == "xhs":
        m = _XHS_ID.search(target)
        note_id = target if _HEX24.match(target) else (m[1] if m else "")
        if not note_id and not re.search(r"xhslink\.(com|cn)|xiaohongshu\.com", target):
            raise SocialError("小红书笔记 id 是 24 位的十六进制（照抄 search_social 给的 id），或者给 xiaohongshu.com / xhslink 链接。")
        params: dict[str, Any] = {"note_id": note_id, "share_text": "" if note_id else target, "cursor": "", "index": 0,
                                  "pageArea": "UNFOLDED", "sort_strategy": _choice(COMMENT_SORT, sort, "最热")}
        url = f"https://www.xiaohongshu.com/explore/{note_id}" if note_id else target
        for _ in range(pages):
            data = await call(key, "GET", "/api/v1/xiaohongshu/app_v2/get_note_comments", budget, params=params, transport=transport)
            batch = comments_of(data)
            found += batch
            cursor = _find(data, "cursor")
            if not batch or not cursor or cursor == params["cursor"] or _find(data, "has_more") is False:
                break
            params.update(cursor=cursor, index=_find(data, "index") or params["index"],
                          pageArea=_find(data, "pageArea") or params["pageArea"])
    elif platform == "douyin":
        m = _DY_ID.search(target)
        aweme_id = target if _DIGITS.match(target) else (m[1] if m else "")
        if not aweme_id:
            if "douyin.com" not in target:
                raise SocialError("抖音视频 id 是一串数字（照抄 search_social 给的 id），或者给 douyin.com 链接。")
            got = await call(key, "GET", "/api/v1/douyin/web/get_aweme_id", budget, params={"url": target}, transport=transport)
            aweme_id = str(got if isinstance(got, (str, int)) else _find(got, "aweme_id") or "")
            if not _DIGITS.match(aweme_id):
                raise SocialError("从这个抖音链接里取不出视频 id，请换成视频页的完整链接。")
        params = {"aweme_id": aweme_id, "cursor": 0, "count": 20}
        url = f"https://www.douyin.com/video/{aweme_id}"
        for _ in range(pages):
            data = await call(key, "GET", "/api/v1/douyin/app/v3/fetch_video_comments", budget, params=params, transport=transport)
            batch = comments_of(data)
            found += batch
            cursor = _find(data, "cursor")
            if not batch or not cursor or cursor == params["cursor"] or _find(data, "has_more") in (False, 0):
                break
            params["cursor"] = cursor
    else:
        raise SocialError("platform 只能是 xhs（小红书）或 douyin（抖音）。")
    unique = list({c["text"] + c["date"]: c for c in found}.values())
    result: dict[str, Any] = {"platform": PLATFORMS[platform], "url": url, **summarize(unique)}
    if not unique:
        result["note"] = _upstream_hint(data) or "没读到评论：可能评论区关了、没人评论，或者 id 不对。"
    return result


async def account(key: str, transport: httpx.AsyncBaseTransport | None = None) -> dict[str, Any]:
    """设置页「测试」：Key 能不能用，余额多少（这个接口不计费）。"""
    data = await call(key, "GET", "/api/v1/tikhub/user/get_user_info", None, transport=transport)
    balance = _find(data, "balance")
    email = _find(data, "email")
    return {"ok": True, "balance": balance, "email": _mask(email) if isinstance(email, str) else ""}


def _find(data: Any, name: str) -> Any:
    """浅的优先：在 JSON 里找第一个叫 name 的字段。"""
    queue = [data]
    while queue:
        cur = queue.pop(0)
        if isinstance(cur, dict):
            if name in cur and cur[name] not in (None, ""):
                return cur[name]
            queue.extend(v for v in cur.values() if isinstance(v, (dict, list)))
        elif isinstance(cur, list):
            queue.extend(v for v in cur if isinstance(v, (dict, list)))
    return None


def _upstream_hint(data: Any) -> str:
    """接口照常返回 200、但 data 里是上游的错误说明时（这种也计费），把说明带出来。"""
    msg = _find(data, "msg") or _find(data, "message") or _find(data, "status_msg")
    return f"上游返回：{clip(msg, 120)}" if isinstance(msg, str) and msg.strip() and msg.lower() not in ("success", "ok") else ""


def _mask(email: str) -> str:
    name, _, host = email.partition("@")
    return f"{name[:2]}***@{host}" if host else ""

