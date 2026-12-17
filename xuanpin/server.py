"""演示前端的服务端：uv run python -m xuanpin.server

    GET  /api/meta                      剧本、子 agent、模型等静态信息
    GET  /api/sessions                  会话列表（含 samples/ 下的示例）
    POST /api/sessions                  {prompt, files?} 新建会话并开始第一轮；files 是附件 [{name, base64}]
    GET  /api/sessions/{id}             会话快照：概要 + 到目前为止的全部事件
    GET  /api/sessions/{id}/stream      SSE：从第 from 条事件开始推送，会话运行期间一直保持
    POST /api/sessions/{id}/messages    {prompt, files?} 追问
    POST /api/sessions/{id}/stop        停止当前这一轮
    POST /api/sessions/{id}/rename      {title} 改名（空字符串恢复成第一个问题）
    POST /api/sessions/{id}/delete      删除：移到 output/trash/，可以找回
    GET  /api/rules                     选品规矩；POST {text} 加一条；POST /api/rules/{id}/delete 删一条
    GET  /api/settings                  设置：模型 Key、TikHub Key 填没填（不回原文），和常用选项（模型、思考强度、成本上限）；
                                        POST {deepseek_key?, tikhub_key?, options?} 保存，空字符串 = 清掉 / 恢复 .env
    POST /api/settings/model/test       用现在的模型 Key 和地址发一个 8 个 token 的请求，看能不能用
    POST /api/settings/model/test       用填好的模型 Key 发一个 8 个 token 的请求，看能不能用
    POST /api/settings/tikhub/test      用填好的 Key 调一次 TikHub 账户信息（不计费），看能不能用、余额多少
    GET  /api/products                  选品表：?month=12 或 ?term=冬至，每行带八个条件的判断和背书
    GET  /api/products/export           导出 Excel：参数同上，再加 ids=a10,a46（不写就是全部）
    POST /api/products/{id}/confirm     agent 填的行核对过了；/discard 丢掉 agent 填的内容
    GET  /api/patrol                    最新一份时令提醒；POST /api/patrol/run 马上跑一次
    POST /api/login                     {key} 输访问口令（设了 XUANPIN_ACCESS_KEY 时）
    GET  /                              前端页面（web/ 目录）

默认只监听 127.0.0.1。要让别人访问，见 guard.py：必须设访问口令，否则不启动。
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import json
import os
import re
import shutil
from datetime import date
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .agent import SKILLS
from .boards import BoardError, Boards
from .catalog import MAIN_AGENT_LABEL, agent_info, skill_info
from .config import PROJECT_ROOT, Settings, load_settings
from .doctor import check_model
from .guard import Access, Guard, session_cookie
from .heritage import link_rows as heritage_items
from .keys import OPTIONS, Keys, KeysError, Options
from .heritage import load as heritage_load
from .patrol import Patrol, WatchlistError
from .products import ProductError, Products, condition_list
from .products import page as product_page
from .rules import RuleError, Rules
from .season import Period, period_of
from .sessions import SessionError, SessionManager
from .sheets import export
from .subagents import SUBAGENTS
from .tools import social
from .tools.attachments import AttachmentError, parse_upload

WEB_DIR = PROJECT_ROOT / "web"
SAMPLE_ROWS = PROJECT_ROOT / "samples" / "products.json"     # 示例里 agent 填过的行
HOST = os.getenv("XUANPIN_HOST", "127.0.0.1")
PORT = int(os.getenv("XUANPIN_PORT", "8765"))
PROMPT_LIMIT = 4000
BODY_LIMIT = 40_000_000     # 附件按 base64 发来，25 MB 的文件约 34 MB


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _manager(request: Request) -> SessionManager:
    return request.app.state.manager


def _same_site(request: Request) -> None:
    """挡掉别的网页发来的跨站请求：带 Origin 的必须是本站。"""
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        raise SessionError(403, "不接受来自其他站点的请求。")


async def _body(request: Request) -> dict[str, Any]:
    """读 POST 的 JSON。只收 JSON：浏览器跨站发 JSON 要先预检，这里不回应预检。"""
    _same_site(request)
    if int(request.headers.get("content-length") or 0) > BODY_LIMIT:
        raise SessionError(413, "附件太大了。")
    if "application/json" not in request.headers.get("content-type", ""):
        raise SessionError(415, "请求体必须是 JSON。")
    try:
        body = await request.json()
    except ValueError:
        raise SessionError(400, "请求体不是合法的 JSON。") from None
    if not isinstance(body, dict):
        raise SessionError(400, "请求体必须是 JSON 对象。")
    return body


async def _ask(request: Request) -> tuple[str, list[tuple[str, bytes]]]:
    """问题和附件。"""
    body = await _body(request)
    try:
        files = parse_upload(body.get("files"))
    except AttachmentError as exc:
        raise SessionError(400, str(exc)) from None
    prompt = str(body.get("prompt") or "").strip()
    if not prompt:
        raise SessionError(400, "问题不能为空。")
    if len(prompt) > PROMPT_LIMIT:
        raise SessionError(400, f"问题太长了（上限 {PROMPT_LIMIT} 字）。")
    return prompt, files


async def meta(request: Request) -> JSONResponse:
    settings = _manager(request).settings
    return JSONResponse({
        "main_agent": MAIN_AGENT_LABEL,
        "models": {"main": settings.main_model, "sub": settings.sub_model},
        "has_key": bool(settings.deepseek_api_key),
        "keys": _settings_status(request),
        "limits": _manager(request).limits(),
        "today": date.today().isoformat(),
        "conditions": condition_list(),
        "skills": [{"name": name, **skill_info(name)} for name in SKILLS],
        "agents": [{"name": name, **agent_info(name),
                    "description": definition.description.split("：", 1)[-1]}
                   for name, definition in SUBAGENTS.items()],
    })


async def sessions(request: Request) -> JSONResponse:
    manager = _manager(request)
    if request.method == "GET":
        return JSONResponse({"sessions": manager.list(), "limits": manager.limits(), "rules": _rules(request).all()})
    try:
        sid = manager.create(*await _ask(request))
    except SessionError as exc:
        return _error(exc.status, exc.message)
    return JSONResponse({"id": sid}, status_code=201)


async def session(request: Request) -> JSONResponse:
    found = _manager(request).get(request.path_params["sid"])
    return JSONResponse(found) if found else _error(404, "找不到这个会话。")


async def messages(request: Request) -> JSONResponse:
    try:
        _manager(request).follow_up(request.path_params["sid"], *await _ask(request))
    except SessionError as exc:
        return _error(exc.status, exc.message)
    return JSONResponse({"ok": True}, status_code=202)


async def rename(request: Request) -> JSONResponse:
    try:
        body = await _body(request)
        _manager(request).rename(request.path_params["sid"], str(body.get("title") or ""))
    except SessionError as exc:
        return _error(exc.status, exc.message)
    return JSONResponse({"ok": True})


async def delete(request: Request) -> JSONResponse:
    try:
        await _body(request)
        await _manager(request).delete(request.path_params["sid"])
    except SessionError as exc:
        return _error(exc.status, exc.message)
    return JSONResponse({"ok": True})


def _board_sid(request: Request) -> str:
    sid = request.path_params["sid"]
    if not _manager(request).exists(sid):
        raise SessionError(404, "找不到这个会话。")
    return sid


async def board(request: Request) -> JSONResponse:
    """一个会话的无限画布。GET 读；POST {positions: {节点: [x, y]}, reset} 记下同事拖过的位置。"""
    try:
        sid = _board_sid(request)
        boards = Boards(_manager(request).settings.output_dir)
        if request.method == "GET":
            return JSONResponse(boards.get(sid))
        body = await _body(request)
        positions = body.get("positions") or {}
        if not isinstance(positions, dict):
            raise SessionError(400, "positions 要写成 {节点编号: [x, y]}。")
        return JSONResponse(boards.move(sid, positions, reset=bool(body.get("reset"))))
    except SessionError as exc:
        return _error(exc.status, exc.message)
    except BoardError as exc:
        return _error(400, str(exc))


def _rules(request: Request) -> Rules:
    return Rules(_manager(request).settings.output_dir / "rules.json")


def _period(request: Request) -> Period:
    query = request.query_params
    try:
        return period_of(date.today(), int(query["month"]) if query.get("month") else None, query.get("term") or None)
    except ValueError as exc:
        raise SessionError(400, str(exc) if query.get("term") else "month 要写 1 到 12。") from None


async def products(request: Request) -> JSONResponse:
    try:
        return JSONResponse(product_page(_manager(request).settings, _period(request), date.today()))
    except SessionError as exc:
        return _error(exc.status, exc.message)


async def heritage(request: Request) -> JSONResponse:
    rows = product_page(_manager(request).settings, period_of(date.today(), None, None), date.today())["rows"]
    return JSONResponse({"items": heritage_items(heritage_load(), rows)})


async def products_export(request: Request) -> Response:
    try:
        period = _period(request)
    except SessionError as exc:
        return _error(exc.status, exc.message)
    data = product_page(_manager(request).settings, period, date.today())
    ids = [x for x in (request.query_params.get("ids") or "").split(",") if x]
    by_id = {r["id"]: r for r in data["rows"]}
    rows = [by_id[x] for x in ids if x in by_id] if ids else data["rows"]
    note = re.sub(r"[\x00-\x1f]", "", request.query_params.get("note") or "")[:120]   # 页面上怎么筛的，写进标题行
    name = quote(f"选品表_{period.label.replace(' ', '')}_{date.today().isoformat()}.xlsx")
    return Response(export(rows, data["conditions"], period.label, note, date.today().isoformat()),
                    media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f"attachment; filename*=UTF-8''{name}", "Cache-Control": "no-store"})


async def products_review(request: Request) -> JSONResponse:
    """人看过 agent 填的行：核对无误，或者丢掉。"""
    store = Products(_manager(request).settings.output_dir)
    act = store.confirm if request.url.path.endswith("/confirm") else store.discard
    try:
        await _body(request)
        act(request.path_params["rid"])
    except SessionError as exc:
        return _error(exc.status, exc.message)
    except ProductError as exc:
        return _error(404, str(exc))
    return JSONResponse({"ok": True})


async def patrol(request: Request) -> JSONResponse:
    watcher: Patrol = request.app.state.patrol
    return JSONResponse({"patrol": watcher.latest(), **watcher.info()})


async def patrol_run(request: Request) -> JSONResponse:
    watcher: Patrol = request.app.state.patrol
    try:
        await _body(request)
        result = await watcher.run()
    except SessionError as exc:
        return _error(exc.status, exc.message)
    except WatchlistError as exc:
        return _error(400, str(exc))
    return JSONResponse({"patrol": result, **watcher.info()})


async def rules(request: Request) -> JSONResponse:
    if request.method == "GET":
        return JSONResponse({"rules": _rules(request).all()})
    try:
        body = await _body(request)
        rule = _rules(request).add(str(body.get("text") or ""))
    except SessionError as exc:
        return _error(exc.status, exc.message)
    except RuleError as exc:
        return _error(400, str(exc))
    return JSONResponse({"rule": rule, "rules": _rules(request).all()}, status_code=201)


async def forget(request: Request) -> JSONResponse:
    try:
        await _body(request)
        _rules(request).remove(request.path_params["rid"])
    except SessionError as exc:
        return _error(exc.status, exc.message)
    except RuleError as exc:
        return _error(404, str(exc))
    return JSONResponse({"rules": _rules(request).all()})


def _keys(request: Request) -> Keys:
    return Keys(_manager(request).settings.output_dir / "keys.json")


async def settings_view(request: Request) -> JSONResponse:
    """改了马上生效：下一轮调研开始时读。"""
    if request.method == "POST":
        try:
            body = await _body(request)
            keys = _keys(request)
            if "tikhub_key" in body:
                keys.set_tikhub(str(body.get("tikhub_key") or ""))
            if isinstance(body.get("options"), dict):
                Options(_manager(request).settings.output_dir / "options.json").save(body["options"])
            if "deepseek_key" in body:
                keys.set_deepseek(str(body.get("deepseek_key") or ""))
            _apply_page_settings(_manager(request))
        except SessionError as exc:
            return _error(exc.status, exc.message)
        except KeysError as exc:
            return _error(400, str(exc))
    return JSONResponse(_settings_status(request))


def _settings_status(request: Request) -> dict[str, Any]:
    """Key 填没填（不回原文）、现在用的选项、.env 里的默认、哪几项是页面上改过的。"""
    manager = _manager(request)
    base = getattr(manager, "env_settings", manager.settings)
    return {**_keys(request).status(),
            "options": {name: getattr(manager.settings, name) for name in OPTIONS},
            "defaults": {name: getattr(base, name) for name in OPTIONS},
            "changed": sorted(Options(base.output_dir / "options.json").load())}


def _apply_page_settings(manager: SessionManager) -> None:
    """页面上填的 Key 和选项马上换进设置里：下一轮调研就用，不用重启。"""
    base = getattr(manager, "env_settings", None)
    if base is None:
        base = manager.env_settings = manager.settings      # .env 里的原样；页面上改的盖在它上面
    key = Keys(base.output_dir / "keys.json").deepseek()
    manager.settings = dataclasses.replace(base, deepseek_api_key=key, **Options(base.output_dir / "options.json").load())


async def model_test(request: Request) -> JSONResponse:
    try:
        await _body(request)
    except SessionError as exc:
        return _error(exc.status, exc.message)
    check = await check_model(_manager(request).settings)
    if check.level == "fail":
        return _error(400, f"{check.detail}" + (f"。{check.fix}" if check.fix else ""))
    return JSONResponse({"ok": True, "detail": check.detail})


async def tikhub_test(request: Request) -> JSONResponse:
    try:
        await _body(request)
    except SessionError as exc:
        return _error(exc.status, exc.message)
    try:
        return JSONResponse(await social.account(_keys(request).tikhub(), transport=getattr(request.app.state, "tikhub_transport", None)))
    except social.SocialError as exc:   # 人已经在设置页了，不用再叫他去设置里填
        return _error(400, str(exc).replace("，请到页面左下角「设置」里重新填", "，请重新填").replace("：请同事到页面左下角「设置」里填，这次先用 WebSearch", ""))


async def stop(request: Request) -> JSONResponse:
    try:
        _same_site(request)
    except SessionError as exc:
        return _error(exc.status, exc.message)
    return JSONResponse({"stopping": await _manager(request).stop(request.path_params["sid"])})


async def login(request: Request) -> JSONResponse:
    access: Access = request.app.state.access
    try:
        body = await _body(request)
    except SessionError as exc:
        return _error(exc.status, exc.message)
    if not access.key:
        return JSONResponse({"ok": True})
    if not access.key_ok(body.get("key")):
        await asyncio.sleep(1)   # 慢一点，猜口令就难了
        return _error(401, "口令不对。")
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    return JSONResponse({"ok": True}, headers={"set-cookie": session_cookie(access.open_session(), secure)})


def _sse(data: Any, event: str | None = None, event_id: int | None = None) -> str:
    head = (f"event: {event}\n" if event else "") + (f"id: {event_id}\n" if event_id is not None else "")
    return f"{head}data: {json.dumps(data, ensure_ascii=False)}\n\n"


async def stream(request: Request) -> Response:
    live = _manager(request).live.get(request.path_params["sid"])
    try:
        # 断线重连时浏览器会带上 Last-Event-ID（最后收到的事件序号），从它后面接着发
        start = int(request.headers.get("last-event-id") or request.query_params.get("from") or 0)
    except ValueError:
        start = 0

    async def body():
        if live is None:  # 会话不在运行：没有新事件可推
            yield _sse({"state": "closed"}, "state")
            return
        queue, backlog = live.subscribe(max(start, 0))
        try:
            yield _sse({"state": live.state}, "state")
            for event in backlog:
                yield _sse(event, event_id=event["seq"])
            while True:
                try:
                    kind, payload = await asyncio.wait_for(queue.get(), 15)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                if kind == "event":
                    yield _sse(payload, event_id=payload["seq"])
                else:
                    yield _sse(payload, "state")
                    if payload["state"] == "closed":
                        return
        finally:
            live.subscribers.discard(queue)

    return StreamingResponse(body(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


class _Static(StaticFiles):
    """开发和演示时改了前端文件，刷新就要生效。"""

    async def get_response(self, path: str, scope: Any) -> Response:
        response = await super().get_response(path, scope)
        response.headers["Cache-Control"] = "no-cache"
        return response


def create_app(settings: Settings | None = None, access: Access | None = None) -> Guard:
    """settings、access 留空时从 .env 读；测试时传进来。"""

    @contextlib.asynccontextmanager
    async def lifespan(app: Starlette):
        current = settings or load_settings()
        app.state.manager = SessionManager(current)
        if settings is None:
            _apply_page_settings(app.state.manager)   # 上次在页面上填过的 Key 和选项
        app.state.patrol = Patrol(current)
        app.state.patrol.start()         # 每天定时算提醒；今天还没跑过就补跑
        try:
            yield
        finally:
            await app.state.patrol.stop()
            await app.state.manager.shutdown()

    inner = Starlette(lifespan=lifespan, routes=ROUTES)
    inner.state.access = access or Access.from_env(HOST)
    return Guard(inner, inner.state.access)


ROUTES = [
    Route("/api/login", login, methods=["POST"]),
    Route("/api/meta", meta),
    Route("/api/sessions", sessions, methods=["GET", "POST"]),
    Route("/api/sessions/{sid}", session),
    Route("/api/sessions/{sid}/stream", stream),
    Route("/api/sessions/{sid}/messages", messages, methods=["POST"]),
    Route("/api/sessions/{sid}/stop", stop, methods=["POST"]),
    Route("/api/sessions/{sid}/rename", rename, methods=["POST"]),
    Route("/api/sessions/{sid}/delete", delete, methods=["POST"]),
    Route("/api/sessions/{sid}/board", board, methods=["GET", "POST"]),
    Route("/api/rules", rules, methods=["GET", "POST"]),
    Route("/api/rules/{rid}/delete", forget, methods=["POST"]),
    Route("/api/settings", settings_view, methods=["GET", "POST"]),
    Route("/api/settings/tikhub/test", tikhub_test, methods=["POST"]),
    Route("/api/settings/model/test", model_test, methods=["POST"]),
    Route("/api/products", products),
    Route("/api/products/export", products_export),
    Route("/api/heritage", heritage),
    Route("/api/products/{rid}/confirm", products_review, methods=["POST"]),
    Route("/api/products/{rid}/discard", products_review, methods=["POST"]),
    Route("/api/patrol", patrol),
    Route("/api/patrol/run", patrol_run, methods=["POST"]),
    Mount("/", _Static(directory=WEB_DIR, html=True, check_dir=False)),
]
app = create_app()


def first_rows(output_dir: Path, sample: Path = SAMPLE_ROWS) -> bool:
    """第一次启动：把示例里 agent 填过的行放进选品表，打开就有蔬菜、肉、海鲜、粮油可看。以后不再动它。"""
    target = output_dir / "products.json"
    if target.exists() or not sample.exists():
        return False
    output_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(sample, target)
    return True


def main() -> None:
    problem = app.access.problem()
    if problem:
        raise SystemExit(problem)
    shown = "127.0.0.1" if HOST in ("0.0.0.0", "::") else HOST
    if first_rows(load_settings().output_dir):
        print("选品表里放进了示例：agent 查过的几个单品，都标着「待核对」。")
    print(f"时令选品 Agent：http://{shown}:{PORT}" + ("（需要访问口令）" if app.access.key else ""))
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
