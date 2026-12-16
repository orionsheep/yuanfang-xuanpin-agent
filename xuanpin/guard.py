"""谁能用这个服务：Host 白名单、访问口令、防嵌套的响应头。做法照 AgentLand 的 Agent 服务。

1. Host 必须是本机、XUANPIN_ALLOWED_HOSTS 里列出的名字，或者（监听本机以外的地址时）一个 IP。
   这一条挡的是 DNS 重绑定：恶意网站把自己的域名解析到 127.0.0.1，浏览器就会把它的页面
   当成和本服务同一个站点，Origin 检查拦不住。按原文比较，不当作网址解析。
2. 允许本机以外的人访问时（XUANPIN_HOST 不是本机地址，或者配了 XUANPIN_ALLOWED_HOSTS），
   必须设 XUANPIN_ACCESS_KEY，否则不启动：新建调研要花 API 的钱。
   页面上输一次口令，换一个 12 小时有效的 Cookie（HttpOnly、SameSite=Strict，别的网站发来的请求不会带上它）。
   凭证只存在内存里，服务重启后要重新输。
3. 每个响应都带 X-Frame-Options 等头：别的网站不能把页面藏在自己的内容下面骗人点按钮。
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import os
import secrets
import time
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from typing import Any, Awaitable, Callable

COOKIE = "xuanpin_session"
SESSION_SECONDS = 12 * 3600
MAX_SESSIONS = 200
MIN_KEY_CHARS = 8
THIS_MACHINE = {"localhost", "127.0.0.1", "[::1]"}
# 登录接口不需要凭证；其余 /api/ 都要（设了口令时）
OPEN_PATHS = {"/api/login"}
SECURITY_HEADERS = [
    (b"x-frame-options", b"DENY"),
    (b"content-security-policy", b"frame-ancestors 'none'"),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
]


def hostname(host: str) -> str:
    """Host 头去掉端口：localhost:8765 → localhost，[::1]:8765 → [::1]。"""
    host = (host or "").strip().lower()
    if host.startswith("["):
        end = host.find("]")
        return host[: end + 1] if end > 0 else host
    return host.rsplit(":", 1)[0] if host.count(":") == 1 else host


def is_ip(name: str) -> bool:
    try:
        ipaddress.ip_address(name.strip("[]"))
        return True
    except ValueError:
        return False


def is_local_bind(bind: str) -> bool:
    if bind == "localhost":
        return True
    try:
        return ipaddress.ip_address(bind.strip("[]")).is_loopback
    except ValueError:
        return False


def _names(raw: str) -> frozenset[str]:
    return frozenset(hostname(n) for n in raw.replace("，", ",").split(",") if n.strip())


@dataclass
class Access:
    bind: str = "127.0.0.1"
    allowed: frozenset[str] = frozenset()
    key: str = ""
    now: Callable[[], float] = time.time
    sessions: dict[str, float] = field(default_factory=dict)   # 凭证 → 到期时间

    @classmethod
    def from_env(cls, bind: str) -> "Access":
        return cls(bind=bind, allowed=_names(os.getenv("XUANPIN_ALLOWED_HOSTS", "")),
                   key=os.getenv("XUANPIN_ACCESS_KEY", "").strip())

    @property
    def public(self) -> bool:
        """本机以外的人能不能访问。"""
        return not is_local_bind(self.bind) or bool(self.allowed)

    def problem(self) -> str | None:
        """启动前的检查：有问题就返回说明，服务不启动。"""
        if self.public and len(self.key) < MIN_KEY_CHARS:
            return (f"允许本机以外访问时（XUANPIN_HOST 不是 127.0.0.1，或者配了 XUANPIN_ALLOWED_HOSTS），"
                    f"必须在 .env 里设 XUANPIN_ACCESS_KEY（至少 {MIN_KEY_CHARS} 位）：新建调研要花 API 的钱。")
        if self.key and len(self.key) < MIN_KEY_CHARS:
            return f"XUANPIN_ACCESS_KEY 至少要 {MIN_KEY_CHARS} 位。"
        return None

    def host_ok(self, host_header: str) -> bool:
        name = hostname(host_header)
        if name in THIS_MACHINE or name in self.allowed:
            return True
        # 监听本机以外的地址时，同一个局域网里的手机会用 IP 访问；IP 不会被 DNS 重绑定
        return not is_local_bind(self.bind) and is_ip(name)

    def key_ok(self, given: Any) -> bool:
        return bool(self.key) and isinstance(given, str) and hmac.compare_digest(given.encode(), self.key.encode())

    def open_session(self) -> str:
        now = self.now()
        for token, until in list(self.sessions.items()):
            if until < now:
                del self.sessions[token]
        while len(self.sessions) >= MAX_SESSIONS:
            del self.sessions[next(iter(self.sessions))]
        token = secrets.token_urlsafe(32)
        self.sessions[token] = now + SESSION_SECONDS
        return token

    def session_ok(self, token: str | None) -> bool:
        if not self.key:
            return True
        until = self.sessions.get(token or "")
        return until is not None and until >= self.now()


def _cookie(headers: list[tuple[bytes, bytes]]) -> str | None:
    for name, value in headers:
        if name == b"cookie":
            jar = SimpleCookie()
            try:
                jar.load(value.decode("latin-1"))
            except Exception:
                return None
            if COOKIE in jar:
                return jar[COOKIE].value
    return None


class Guard:
    """包在整个应用外面的 ASGI 中间件。不用 BaseHTTPMiddleware：它会打断 SSE 这类流式响应。"""

    def __init__(self, app: Callable[..., Awaitable[None]], access: Access) -> None:
        self.app = app
        self.access = access

    async def __call__(self, scope: dict, receive: Callable, send: Callable) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: dict) -> None:
            if message["type"] == "http.response.start":
                message["headers"] = [*message.get("headers", []), *SECURITY_HEADERS]
            await send(message)

        headers = scope.get("headers") or []
        host = next((v.decode("latin-1") for k, v in headers if k == b"host"), "")
        if not self.access.host_ok(host):
            await _refuse(send_with_headers, 403, "这个服务不接受用这个地址访问。要用别的域名访问，把它加进 .env 的 XUANPIN_ALLOWED_HOSTS。")
            return
        path = scope.get("path", "")
        if path.startswith("/api/") and path not in OPEN_PATHS and not self.access.session_ok(_cookie(headers)):
            await _refuse(send_with_headers, 401, "需要访问口令。", login=True)
            return
        await self.app(scope, receive, send_with_headers)


async def _refuse(send: Callable, status: int, message: str, **extra: Any) -> None:
    body = json.dumps({"error": message, **extra}, ensure_ascii=False).encode()
    await send({"type": "http.response.start", "status": status,
                "headers": [(b"content-type", b"application/json; charset=utf-8"),
                            (b"content-length", str(len(body)).encode()), (b"cache-control", b"no-store")]})
    await send({"type": "http.response.body", "body": body})


def session_cookie(token: str, secure: bool) -> str:
    return (f"{COOKIE}={token}; Path=/; Max-Age={SESSION_SECONDS}; HttpOnly; SameSite=Strict"
            + ("; Secure" if secure else ""))
