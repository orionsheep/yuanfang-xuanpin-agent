"""选品表：八个条件的判断、agent 填表的规矩、核对和丢掉、导出、接口。不联网，不花钱。"""

import io
import json
from datetime import date

import pytest
from openpyxl import load_workbook
from starlette.testclient import TestClient

from xuanpin.config import load_settings
from xuanpin.guard import Access
from xuanpin.products import (CONDITIONS, EVIDENCE_PATH, SEED_PATH, ProductError, Products, _licence, brief, geo_entry, page, panda_entry,
                              search, table)
from xuanpin.season import period_of
from xuanpin.server import create_app, first_rows
from xuanpin.sheets import export

TODAY = date(2026, 12, 17)
NEW = {"name": "连州菜心", "origin": "广东清远连州", "category": "蔬菜", "group": "叶菜", "variety": "菜心", "season": "11月–次年2月",
       "taste": {"style": "清甜、脆嫩"}, "points": "霜后更甜", "risk": "货架期短", "sources": ["https://example.com/a"],
       "credentials": [{"type": "国家地标", "status": "有", "name": "连州菜心"}]}


def settings(tmp_path):
    base = load_settings()
    return type(base)(**{**base.__dict__, "output_dir": tmp_path})


def row(products, rid, month=12):
    return next(r for r in table(products, period_of(TODAY, month), TODAY) if r["id"] == rid)


def test_every_evidence_name_is_in_the_registers():
    rows = {r["id"]: r for r in json.loads(SEED_PATH.read_text())["rows"]}
    evidence = json.loads(EVIDENCE_PATH.read_text())
    assert set(evidence) == set(rows)
    for rid, kinds in evidence.items():
        for it in kinds["geo"]:
            assert not it.get("name") or it.get("url") or geo_entry(it["name"]), (rows[rid]["name"], it["name"])
            assert it["status"] != "yes" or it.get("name")
        for it in kinds["panda"]:
            assert not it.get("name") or panda_entry(it["name"]), (rows[rid]["name"], it["name"])


def test_conditions_are_judged_by_code(tmp_path):
    products = Products(tmp_path)
    berry = row(products, "a46")                 # 丹东 99 草莓
    checks = {k: v["status"] for k, v in berry["checks"].items()}
    assert checks == {"season": "yes", "geo": "yes", "panda": "yes", "supplier": "yes", "taste": "none",
                      "heritage": "todo", "award": "todo", "channel": "todo"}
    assert berry["score"] == 4
    geo = berry["checks"]["geo"]["facts"][0]
    assert geo["text"] == "丹东草莓" and geo["holder"] and geo["ref"].startswith("国家知识产权局公告第") and geo["url"].startswith("https://www.cnipa.gov.cn/")
    assert row(products, "a46", month=7)["checks"]["season"]["status"] == "none"


def test_greenhouse_year_round_and_hints_do_not_count(tmp_path):
    products = Products(tmp_path)
    assert row(products, "b13", month=3)["checks"]["season"]["status"] == "hint"      # 大连设施大樱桃：大棚抢早
    assert row(products, "b13")["months"] == []
    grape = row(products, "a54")                 # 江浙阳光玫瑰：只有浦江、丁庄产的能用地标，算线索
    assert grape["checks"]["geo"]["status"] == "hint"
    assert grape["score"] == sum(c["status"] == "yes" for c in grape["checks"].values())


def test_named_suppliers_are_checked_against_the_licence_list(tmp_path):
    orange = row(Products(tmp_path), "a15")      # 赣南脐橙：四家上了熊猫指南，只有一家在国家名单里
    notes = {f["text"]: f["note"] for f in orange["checks"]["supplier"]["facts"]}
    assert "获准使用「赣南脐橙」" in notes["赣州市橙园几里农业发展有限责任公司"]
    assert "请它出示授权" in notes["赣州乐脐农业发展有限公司"]          # 可能是协会自己授权的，不能说它没有资格
    marks = [{"name": "金寨土鸡", "firms": ["安徽省南水农业科技有限公司"]}]
    assert "名字差一点" in _licence("安徽南水农业科技有限公司", marks) and "出示授权" in _licence("安徽南山农业科技有限公司", marks)
    assert _licence("安徽南水农业科技有限公司", []) == ""              # 这一行没有地标，就不提授权
    marks[0]["firms"].append("金寨先行时代农业开发有限公司")           # 一条里写了几家的，一家一家对
    assert _licence("安徽省南水农业科技有限公司、金寨先行时代农业开发有限公司", marks) == "这几家都在国家的专用标志企业名单里"
    mixed = _licence("金寨先行时代农业开发有限公司、安徽南山农业科技有限公司", marks)
    assert "名单里的：金寨先行时代农业开发有限公司；" in mixed and mixed.endswith("出示授权的：安徽南山农业科技有限公司")


def test_year_strip_agrees_with_the_list(tmp_path):
    data = page(settings(tmp_path), period_of(TODAY, 12), TODAY)
    assert sum(12 in r["months"] for r in data["rows"]) == sum(r["checks"]["season"]["status"] == "yes" for r in data["rows"])
    assert len(data["terms"]) == 24 and [t["name"] for t in data["terms"] if t["now"]] == ["大雪"]
    assert [c["key"] for c in data["conditions"]] == list(CONDITIONS)


def test_agent_adds_a_row(tmp_path):
    products = Products(tmp_path)
    saved = products.save(NEW, trace="t1")
    assert saved["new"] and not saved["warnings"]
    r = row(products, saved["id"])
    assert (r["by"], r["confirmed"], r["trace"], r["category"]) == ("agent", False, "t1", "蔬菜")
    assert r["checks"]["season"]["status"] == "yes" and r["checks"]["geo"]["facts"][0]["holder"].startswith("连州市")
    assert r["checks"]["supplier"]["status"] == "yes"          # 获准使用地标的企业自动带出来
    again = products.save({"name": "连州菜心", "credentials": [{"type": "非遗", "status": "没查到"}]})
    assert again["id"] == saved["id"] and not again["new"]
    r = row(products, saved["id"])
    assert r["checks"]["heritage"]["status"] == "none" and r["checks"]["geo"]["status"] == "yes"     # 以前填的还在
    assert "连州菜心" in brief(r) and "非遗✗" in brief(r)


@pytest.mark.parametrize("credential, words", [
    ({"type": "国家地标", "status": "有", "name": "根本没有的地标"}, "名录里没有"),
    ({"type": "熊猫指南", "status": "有", "name": "没上榜的牌子"}, "榜单里没有"),
    ({"type": "非遗", "status": "有", "name": "某某技艺"}, "没有来源网址"),
    ({"type": "高端渠道", "status": "有", "name": "供应商自称供过山姆", "url": "https://example.com/x"}, "自己说的"),
])
def test_unproven_credentials_become_hints(tmp_path, credential, words):
    products = Products(tmp_path)
    saved = products.save({**NEW, "credentials": [credential]})
    assert any(words in w for w in saved["warnings"])
    key = {"国家地标": "geo", "熊猫指南": "panda", "非遗": "heritage", "高端渠道": "channel"}[credential["type"]]
    assert row(products, saved["id"])["checks"][key]["status"] == "hint"


@pytest.mark.parametrize("bad, words", [
    ({"category": "电器"}, "category"), ({"season": "随缘"}, "上市期"), ({"origin": ""}, "origin"),
    ({"credentials": [{"type": "网红推荐", "status": "有"}]}, "type"), ({"credentials": [{"type": "非遗", "status": "大概有"}]}, "status"),
])
def test_bad_rows_are_refused_with_a_reason(tmp_path, bad, words):
    with pytest.raises(ProductError, match=words):
        Products(tmp_path).save({**NEW, **bad})
    assert not (tmp_path / "products.json").exists()


def test_seed_rows_keep_their_content(tmp_path):
    products = Products(tmp_path)
    before = products.find("a46")
    products.save({"id": "a46", "name": "改个名字", "points": "改看点", "credentials": [
        {"type": "有机或获奖", "status": "有", "name": "某某奖", "year": 2025, "url": "https://example.com/p"}]})
    after = products.find("a46")
    assert (after["name"], after["points"]) == (before["name"], before["points"]) and not after["confirmed"]
    r = row(products, "a46")
    assert r["score"] == 5 and r["checks"]["award"]["facts"][0]["by"] == "agent"
    products.confirm("a46")
    assert products.find("a46")["confirmed"]
    products.discard("a46")
    assert row(products, "a46")["score"] == 4
    assert "某某奖" in (tmp_path / "trash" / "products.jsonl").read_text()
    with pytest.raises(ProductError):
        products.discard("a46")


def test_near_duplicates_are_refused(tmp_path):
    products = Products(tmp_path)
    for name, origin in (("象山红美人柑橘", "浙江宁波象山"), ("象山爱媛红美人", "浙江象山县")):
        with pytest.raises(ProductError, match=r"\[a10\] 象山红美人"):
            products.save({**NEW, "name": name, "origin": origin, "category": "水果", "variety": "红美人"})
    late = {**NEW, "category": "水果", "variety": "红美人", "credentials": []}
    assert products.save({**late, "name": "衢州红美人", "origin": "浙江衢州"})["new"]
    assert products.save({**late, "name": "象山露天红美人", "origin": "浙江宁波象山", "different": True})["new"]      # 同一个地方的另一种


def test_agent_can_rewrite_its_own_row_until_confirmed(tmp_path):
    products = Products(tmp_path)
    rid = products.save(NEW)["id"]
    products.save({"id": rid, "season": "11月–次年3月", "risk": "运输怕压"})
    again = products.find(rid)
    assert again["season"]["text"] == "11月–次年3月" and again["risk"] == "运输怕压" and again["points"] == "霜后更甜"
    assert len(again["evidence"]["geo"]) == 1                 # 没提到的背书还在
    products.confirm(rid)
    products.save({"id": rid, "season": "全年"})
    assert products.find(rid)["season"]["text"] == "11月–次年3月"       # 人核对过的不再改


def test_table_tools(tmp_path):
    from xuanpin.tools.table import fill, look, lookup

    s = settings(tmp_path)
    found = lookup({"keywords": ["连州菜心", "不存在的东西"]})
    assert "连州菜心｜广东省｜申请人 连州市" in found and "国家地标里没有「不存在的东西」" in found and "粤小芊" in found
    with pytest.raises(ProductError):
        lookup({"keywords": [" "]})
    assert "没有对得上的" in look(s, {"keyword": "菜心"}, TODAY)
    result = fill(s, {"rows": [NEW, {**NEW, "name": "没写上市期", "season": ""}, {"id": "a10", "credentials": [
        {"type": "高端渠道", "status": "有", "name": "供过山姆"}]}]}, TODAY, "trace_1")
    assert [(x["row"], x["name"], x["new"]) for x in result["saved"]] == [(1, "连州菜心", True), (3, "象山红美人", False)]
    assert result["saved"][0]["checks"]["geo"] == "yes" and result["saved"][0]["score"] == sum(v == "yes" for v in result["saved"][0]["checks"].values())
    assert result["saved"][1]["checks"]["channel"] == "hint" and "没有来源网址" in result["saved"][1]["warnings"][0]
    assert result["saved"][1]["lowered"] == [0] and result["saved"][1]["by"] == "选品部" and result["saved"][1]["origin"] == "浙江宁波象山"
    assert result["failed"][0]["row"] == 2 and "看不懂" in result["failed"][0]["error"]
    assert Products(tmp_path).find(result["saved"][0]["id"])["trace"] == "trace_1"
    assert "连州菜心" in look(s, {"keyword": "菜心", "in_season": True}, TODAY)
    with pytest.raises(ProductError):
        look(s, {"month": 13}, TODAY)


def test_agent_is_wired_up(tmp_path):
    """剧本、研究员、工具的名字对得上；口味标准写进了提示词。"""
    import re

    from xuanpin.agent import SKILLS, build_options
    from xuanpin.catalog import AGENT_INFO, SKILL_INFO
    from xuanpin.config import PROJECT_ROOT
    from xuanpin.subagents import SUBAGENTS
    from xuanpin.tools import SOCIAL_TOOLS, TOOL_NAMES

    options = build_options(settings(tmp_path), trace="t1")
    # 没填 TikHub Key 时不给社媒工具（test_social.py 测填了的情况）
    assert "醋要酸里带香" in options.system_prompt and set(TOOL_NAMES.values()) - set(SOCIAL_TOOLS) <= set(options.allowed_tools)
    books = {p.parent.name: p.read_text() for p in (PROJECT_ROOT / ".claude" / "skills").glob("*/SKILL.md")}
    assert set(books) == set(SKILLS) and all(SKILL_INFO[s]["example"] for s in SKILLS) and set(SUBAGENTS) <= set(AGENT_INFO)
    known = set(SKILLS) | set(SUBAGENTS) | {n.rsplit("__", 1)[-1] for n in TOOL_NAMES.values()}
    for name, text in {**books, "系统提示词": options.system_prompt}.items():
        assert f"name: {name}\n" in text or name == "系统提示词"
        used = {w for w in re.findall(r"\b[a-z]+(?:[-_][a-z]+)+\b", text)} - {"in_season", "people-first"}
        assert used <= known, (name, used - known)
    assert all(set(a.tools) <= set(options.allowed_tools) for a in SUBAGENTS.values())


def test_search_for_the_agent(tmp_path):
    products = Products(tmp_path)
    names = [r["name"] for r in search(products, period_of(TODAY, 12), TODAY, keyword="红美人")]
    assert set(names) == {"象山红美人", "眉山红美人", "台州产区红美人（黄岩／临海）"}
    best = search(products, period_of(TODAY, 12), TODAY, category="水果", conditions=["国家地标", "熊猫指南"], in_season=True)
    assert best and all(r["checks"][k]["status"] == "yes" for r in best for k in ("season", "geo", "panda"))


def test_export_never_writes_formulas(tmp_path):
    products = Products(tmp_path)
    products.save({**NEW, "points": "=HYPERLINK(\"http://evil\")\x01"})
    period = period_of(TODAY, 12)
    rows = [r for r in table(products, period, TODAY) if r["category"] == "蔬菜" or r["id"] == "a46"]
    book = load_workbook(io.BytesIO(export(rows, [{"key": k, **v} for k, v in CONDITIONS.items()], period.label)))
    assert set(book.sheetnames) == {"水果", "蔬菜"}
    fruit = book["水果"]
    assert "选品表 · 水果" in fruit["A1"].value and "12 月" in fruit["A1"].value   # 第一行是标题
    heads = [c.value for c in fruit[3]]
    assert heads[:4] == ["大类", "单品", "品种", "核心产区"] or "核心产区" in heads
    assert "满足几条（12 月）" in heads and "国家地标" in heads
    assert all(c.data_type != "f" for ws in book for line in ws.iter_rows() for c in line)
    veg = book["蔬菜"]
    assert any("还没人核对" in str(c.value) for c in veg[4])


def test_routes(tmp_path):
    with TestClient(create_app(settings(tmp_path), access=Access()), base_url="http://127.0.0.1:8765") as client:
        data = client.get("/api/products?term=冬至").json()
        assert data["period"]["label"] == "冬至" and len(data["rows"]) == 120
        assert "1 到 12" in client.get("/api/products?month=13").json()["error"]
        assert client.get("/api/products?term=春分节").status_code == 400
        sheet = client.get("/api/products/export?month=12&ids=a46,a10")
        assert sheet.headers["content-type"].startswith("application/vnd.openxmlformats")
        assert load_workbook(io.BytesIO(sheet.content))["水果"].max_row == 5
        assert client.post("/api/products/a46/confirm", json={}).status_code == 404       # 没有要核对的
        Products(tmp_path).save(NEW)
        rid = next(r["id"] for r in client.get("/api/products").json()["rows"] if r["name"] == "连州菜心")
        assert client.post(f"/api/products/{rid}/confirm", json={}).status_code == 200
        assert client.post(f"/api/products/{rid}/discard", json={}).status_code == 200
        assert all(r["id"] != rid for r in client.get("/api/products").json()["rows"])


def test_example_rows_are_copied_only_once(tmp_path):
    sample, out = tmp_path / "sample.json", tmp_path / "out"
    sample.write_text('{"n1": {}}', encoding="utf-8")
    assert first_rows(out, sample) and (out / "products.json").read_text() == '{"n1": {}}'
    (out / "products.json").write_text("{}", encoding="utf-8")            # 用过以后就是自己的了
    assert not first_rows(out, sample) and (out / "products.json").read_text() == "{}"
    assert not first_rows(tmp_path / "other", tmp_path / "none.json")


def test_agent_export_link(tmp_path):
    from urllib.parse import parse_qs, urlparse

    from xuanpin.tools.table import export_link
    s = settings(tmp_path)
    out = export_link(s, {"keyword": "草莓", "month": 12, "note": "草莓 产区"}, TODAY)
    q = parse_qs(urlparse(out["url"]).query)
    assert out["rows"] >= 1 and q["month"] == ["12"] and q["note"] == ["草莓 产区"] and out["url"] in out["how"]
    picked = export_link(s, {"ids": ["a46", "nope"], "term": "冬至"}, TODAY)
    assert picked["rows"] == 1 and picked["missing"] == ["nope"] and "term=" in picked["url"]
    with pytest.raises(ProductError):
        export_link(s, {"keyword": "没有这种东西"}, TODAY)
    with TestClient(create_app(s, access=Access()), base_url="http://127.0.0.1:8765") as client:   # 链接真能下载
        book = load_workbook(io.BytesIO(client.get(out["url"]).content))
        assert "草莓 产区" in book.worksheets[0]["A1"].value


def test_fact_checker_only_reads_cited_pages(tmp_path):
    """核查员只打开研究员引的网页、查名录，不自己上网找新说法；主提示词和剧本都叫它在填表前核对。"""
    from xuanpin.agent import build_options
    from xuanpin.config import PROJECT_ROOT
    from xuanpin.subagents import SUBAGENTS
    from xuanpin.tools import TOOL_NAMES

    checker = SUBAGENTS["fact-checker"]
    assert set(checker.tools) == {TOOL_NAMES["read_page"], TOOL_NAMES["lookup"]}
    assert "原文没写" in checker.prompt and "打不开" in checker.prompt
    assert "fact-checker" in build_options(settings(tmp_path), trace="t").system_prompt
    for book in ("product-table", "credential-check"):
        assert "fact-checker" in (PROJECT_ROOT / ".claude" / "skills" / book / "SKILL.md").read_text()
