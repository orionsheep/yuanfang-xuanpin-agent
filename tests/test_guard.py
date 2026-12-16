"""服务的门：Host 白名单、访问口令、响应头。不联网，不花钱。"""

from pathlib import Path

import pytest
from starlette.testclient import TestClient

from xuanpin.config import load_settings
from xuanpin.guard import Access, hostname
from xuanpin.server import create_app


@pytest.mark.parametrize("raw, want", [
    ("localhost:8765", "localhost"), ("127.0.0.1", "127.0.0.1"), ("[::1]:8765", "[::1]"),
    ("Demo.Example.COM:443", "demo.example.com"), ("", ""),
])
def test_hostname(raw, want):
    assert hostname(raw) == want


def test_host_rules_local():
    a = Access(bind="127.0.0.1")
    assert a.host_ok("localhost:8765") and a.host_ok("127.0.0.1:8765") and a.host_ok("[::1]:8765")
    assert not a.host_ok("evil.example:8765")        # DNS 重绑定
    assert not a.host_ok("192.168.1.5:8765")         # 只听本机时，不认局域网 IP（可能是反向代理转来的）
    assert not a.public and a.problem() is None


def test_host_rules_public():
    lan = Access(bind="0.0.0.0", key="k" * 8)
    assert lan.public and lan.host_ok("192.168.1.5:8765") and not lan.host_ok("evil.example")
    named = Access(bind="127.0.0.1", allowed=frozenset({"xuanpin.example.com"}), key="k" * 8)
    assert named.public and named.host_ok("xuanpin.example.com") and not named.host_ok("other.example.com")


def test_public_needs_key():
    assert "XUANPIN_ACCESS_KEY" in Access(bind="0.0.0.0").problem()
    assert Access(bind="127.0.0.1", allowed=frozenset({"a.example"}), key="short").problem()
    assert Access(bind="0.0.0.0", key="long-enough").problem() is None


def test_sessions_expire():
    clock = [1000.0]
    a = Access(key="secret-key", now=lambda: clock[0])
    token = a.open_session()
    assert a.session_ok(token) and not a.session_ok("guess") and not a.session_ok(None)
    clock[0] += 13 * 3600
    assert not a.session_ok(token)
    assert Access().session_ok(None)       # 没设口令就不用凭证


def _client(tmp_path: Path, **access) -> TestClient:
    settings = load_settings()
    settings = type(settings)(**{**settings.__dict__, "output_dir": tmp_path})
    return TestClient(create_app(settings, Access(**access)), base_url="http://127.0.0.1:8765")


def test_headers_and_host(tmp_path):
    with _client(tmp_path) as c:
        r = c.get("/api/meta")
        assert r.status_code == 200
        assert r.headers["x-frame-options"] == "DENY" and "frame-ancestors 'none'" in r.headers["content-security-policy"]
        assert c.get("/", headers={"host": "evil.example:8765"}).status_code == 403


def test_login_flow(tmp_path):
    with _client(tmp_path, key="correct-horse") as c:
        r = c.get("/api/sessions")
        assert r.status_code == 401 and r.json()["login"] is True
        assert c.get("/").status_code == 200                       # 页面本身不用口令
        assert c.post("/api/login", json={"key": "wrong-guess"}).status_code == 401
        r = c.post("/api/login", json={"key": "correct-horse"})
        assert r.status_code == 200 and "HttpOnly" in r.headers["set-cookie"] and "SameSite=Strict" in r.headers["set-cookie"]
        assert c.get("/api/sessions").status_code == 200           # Cookie 由 TestClient 带上
        cross = c.post("/api/login", json={"key": "correct-horse"}, headers={"origin": "http://evil.example"})
        assert cross.status_code == 403
