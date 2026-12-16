"""读网页工具：编码、正文提取、访问范围、重试。不访问真实网络。"""

import asyncio
import json

import httpx
import pytest

from xuanpin.tools import pages

ARTICLE = """<html><head><meta charset="{charset}"><title>象山红美人开摘</title></head><body>
<nav>首页 新闻 视频</nav><article><h1>象山红美人开摘</h1>
<p>11月16日，2026年象山柑橘开摘仪式在晓塘乡举行，今年全县种植面积3.8万亩，产量比去年增长一成以上。</p>
<p>当地橘农说，统货收购价每斤8元左右，进园采摘每斤16元，比去年略低，预计春节前价格会回升。</p>
<table><tr><th>规格</th><th>价格</th></tr><tr><td>大果</td><td>20元/斤</td></tr></table>
</article></body></html>"""


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(pages, "_failures", {})


@pytest.fixture
def web(monkeypatch):
    """用假网站代替网络：web(处理函数) 之后，返回实际发出的 (网址, 是否走系统代理)。"""
    real = httpx.AsyncClient

    def install(handler):
        sent: list[tuple[str, bool]] = []

        def client(*, trust_env, **kwargs):
            def record(request):
                sent.append((str(request.url), trust_env))
                return handler(request, trust_env)
            return real(transport=httpx.MockTransport(record), **kwargs)

        monkeypatch.setattr(pages.httpx, "AsyncClient", client)
        return sent

    return install


def page(body: str = ARTICLE.format(charset="utf-8"), **kwargs):
    return httpx.Response(200, headers={"content-type": "text/html"}, content=body.encode("utf-8"), **kwargs)


def read(url: str, part: int = 1) -> str:
    return asyncio.run(pages.read_page(url, part))


def test_gbk_page_declared_as_gb2312():
    # 「镕」不在 gb2312 里，但很多网页照样声明成 gb2312
    html = ARTICLE.format(charset="gb2312").replace("当地橘农", "橘农朱镕")
    assert "朱镕" in pages.decode(html.encode("gbk"), "text/html")


def test_wrong_charset_in_header_is_ignored():
    html = ARTICLE.format(charset="utf-8")
    assert "象山红美人" in pages.decode(html.encode("utf-8"), "text/html; charset=gb2312")


def test_reads_title_url_and_table(web):
    web(lambda request, proxy: page())
    text = read("http://news.example.com/a.html")
    assert text.startswith("标题：象山红美人开摘\n网址：http://news.example.com/a.html\n")
    assert "统货收购价每斤8元" in text and "20元/斤" in text


def test_long_page_is_split(web):
    body = "".join(f"<p>第{i}段，" + "草莓价格走势说明" * 20 + "。</p>" for i in range(80))
    web(lambda request, proxy: page(f"<html><head><title>长文</title></head><body><article>{body}</article></body></html>"))
    first, second = read("http://a.example.com/"), read("http://a.example.com/", 2)
    assert "第 1/" in first and "part=2" in first
    assert "第 2/" in second and first.split("正文")[1] != second.split("正文")[1]


def test_body_stored_in_script_data(web):
    body = "<div><p>" + "云南蓝莓提前上市，批发价比去年便宜。" * 20 + '</p><p class="b">头茬别急着冲。</p></div>'
    data = json.dumps({"abstract": "摘要", "cnt_html": body}, ensure_ascii=False).replace("</", "<\\/")
    web(lambda request, proxy: page(f"<html><head><title>腾讯新闻</title></head><body><div id=app></div><script>window.state = {data};</script></body></html>"))
    text = read("https://view.example.com/a")
    assert text.startswith("标题：腾讯新闻\n")
    assert "批发价比去年便宜" in text and "头茬别急着冲" in text and "<p" not in text


def test_login_wall_is_an_error(web):
    web(lambda request, proxy: page("<html><body><p>当前环境异常，完成验证后即可继续访问。</p></body></html>"))
    with pytest.raises(pages.PageError, match="没有正文"):
        read("https://mp.example.com/s/x")


@pytest.mark.parametrize("url", ["http://127.0.0.1:8765/", "http://localhost/", "http://192.168.1.1/", "http://[::1]/", "http://nas.local/", "http://169.254.169.254/"])
def test_local_addresses_are_refused(web, url):
    sent = web(lambda request, proxy: page())
    with pytest.raises(pages.PageError, match="公开网页"):
        read(url)
    assert sent == []


def test_redirect_to_local_address_is_refused(web):
    sent = web(lambda request, proxy: httpx.Response(302, headers={"location": "http://127.0.0.1:8765/api/sessions"}))
    with pytest.raises(pages.PageError, match="公开网页"):
        read("http://evil.example.com/")
    assert [url for url, _ in sent] == ["http://evil.example.com/"]


def test_retries_without_proxy_then_other_scheme(web):
    def handler(request, proxy):
        if request.url.scheme == "https":
            return page()
        if proxy:
            return httpx.Response(502)   # 本机代理连不上对方
        raise httpx.ConnectError("refused")

    sent = web(handler)
    assert "红美人" in read("http://gov.example.com/a")
    assert sent == [("http://gov.example.com/a", True), ("http://gov.example.com/a", False), ("https://gov.example.com/a", True)]


def test_dead_site_is_skipped_after_three_failures(web):
    def handler(request, proxy):
        raise httpx.ConnectTimeout("timeout")

    sent = web(handler)
    for _ in range(pages.DEAD_AFTER):
        with pytest.raises(pages.PageError, match="连不上"):
            read("http://dead.example.com/a")
    before = len(sent)
    with pytest.raises(pages.PageError, match="先不重试"):
        read("http://dead.example.com/b")
    assert len(sent) == before


def test_http_error_and_file(web):
    web(lambda request, proxy: httpx.Response(404))
    with pytest.raises(pages.PageError, match="HTTP 404"):
        read("http://a.example.com/x")
    web(lambda request, proxy: httpx.Response(200, headers={"content-type": "application/pdf"}, content=b"%PDF"))
    with pytest.raises(pages.PageError, match="不是网页"):
        read("http://a.example.com/x.pdf")
