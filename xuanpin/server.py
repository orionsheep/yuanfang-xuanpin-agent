"""演示前端的服务端：uv run python -m xuanpin.server

    GET  /api/meta                      剧本、子 agent、模型等静态信息
    GET  /api/sessions                  会话列表（含 samples/ 下的示例）
    POST /api/sessions                  {prompt} 新建会话并开始第一轮
    GET  /api/sessions/{id}             会话快照：概要 + 到目前为止的全部事件
    GET  /api/sessions/{id}/stream      SSE：从第 from 条事件开始推送，会话运行期间一直保持
    POST /api/sessions/{id}/messages    {prompt} 追问
    POST /api/sessions/{id}/stop        停止当前这一轮
    GET  /                              前端页面（web/ 目录）

默认只监听 127.0.0.1：接口没有鉴权，而新建会话会花 API 的钱。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
from datetime import date
from typing import Any
from urllib.parse import urlsplit

import uvicorn
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse, Response, StreamingResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from .agent import SKILLS
from .catalog import MAIN_AGENT_LABEL, agent_info, skill_info
from .config import PROJECT_ROOT, load_settings
from .sessions import SessionError, SessionManager
from .subagents import SUBAGENTS

WEB_DIR = PROJECT_ROOT / "web"
HOST = os.getenv("XUANPIN_HOST", "127.0.0.1")
PORT = int(os.getenv("XUANPIN_PORT", "8765"))
PROMPT_LIMIT = 4000


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"error": message}, status_code=status)


def _manager(request: Request) -> SessionManager:
    return request.app.state.manager


async def _prompt(request: Request) -> str:
    """读 POST 的 JSON 里的 prompt。同时挡掉别的网页发来的跨站请求：
    只收 JSON（浏览器跨站发 JSON 要先预检，这里不回应预检），带 Origin 的必须是本站。"""
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        raise SessionError(403, "不接受来自其他站点的请求。")
    if "application/json" not in request.headers.get("content-type", ""):
        raise SessionError(415, "请求体必须是 JSON。")
    try:
        body = await request.json()
    except ValueError:
        raise SessionError(400, "请求体不是合法的 JSON。") from None
    prompt = str((body or {}).get("prompt") or "").strip() if isinstance(body, dict) else ""
    if not prompt:
        raise SessionError(400, "问题不能为空。")
    if len(prompt) > PROMPT_LIMIT:
        raise SessionError(400, f"问题太长了（上限 {PROMPT_LIMIT} 字）。")
    return prompt


async def meta(request: Request) -> JSONResponse:
    settings = _manager(request).settings
    return JSONResponse({
        "main_agent": MAIN_AGENT_LABEL,
        "models": {"main": settings.main_model, "sub": settings.sub_model},
        "has_key": bool(settings.deepseek_api_key),
        "feishu": settings.feishu_enabled,
        "today": date.today().isoformat(),
        "skills": [{"name": name, **skill_info(name)} for name in SKILLS],
        "agents": [{"name": name, **agent_info(name),
                    "description": definition.description.split("：", 1)[-1]}
                   for name, definition in SUBAGENTS.items()],
    })


async def sessions(request: Request) -> JSONResponse:
    manager = _manager(request)
    if request.method == "GET":
        return JSONResponse({"sessions": manager.list()})
    try:
        sid = manager.create(await _prompt(request))
    except SessionError as exc:
        return _error(exc.status, exc.message)
    return JSONResponse({"id": sid}, status_code=201)


async def session(request: Request) -> JSONResponse:
    found = _manager(request).get(request.path_params["sid"])
    return JSONResponse(found) if found else _error(404, "找不到这个会话。")


async def messages(request: Request) -> JSONResponse:
    try:
        _manager(request).follow_up(request.path_params["sid"], await _prompt(request))
    except SessionError as exc:
        return _error(exc.status, exc.message)
    return JSONResponse({"ok": True}, status_code=202)


async def stop(request: Request) -> JSONResponse:
    origin = request.headers.get("origin")
    if origin and urlsplit(origin).netloc != request.headers.get("host"):
        return _error(403, "不接受来自其他站点的请求。")
    return JSONResponse({"stopping": await _manager(request).stop(request.path_params["sid"])})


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


@contextlib.asynccontextmanager
async def lifespan(app: Starlette):
    app.state.manager = SessionManager(load_settings())
    try:
        yield
    finally:
        await app.state.manager.shutdown()


app = Starlette(
    lifespan=lifespan,
    routes=[
        Route("/api/meta", meta),
        Route("/api/sessions", sessions, methods=["GET", "POST"]),
        Route("/api/sessions/{sid}", session),
        Route("/api/sessions/{sid}/stream", stream),
        Route("/api/sessions/{sid}/messages", messages, methods=["POST"]),
        Route("/api/sessions/{sid}/stop", stop, methods=["POST"]),
        Mount("/", _Static(directory=WEB_DIR, html=True, check_dir=False)),
    ],
)


def main() -> None:
    print(f"选品研究台：http://{HOST}:{PORT}")
    uvicorn.run(app, host=HOST, port=PORT, log_level="warning")


if __name__ == "__main__":
    main()
