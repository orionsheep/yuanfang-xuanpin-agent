"""搜索准确率评测：地名比对、打分、藏底表。"""

import json

from xuanpin.evaluate import EVIDENCE, cases, day_gap, matches, oracle, prepare, region_keys, score_case
from xuanpin.credentials import read_json
from xuanpin.products import Products


def row(name, origin, season=("10-21", "12-31"), **more):
    return {"id": name, "name": name, "origin": origin, "variety": "x", "evidence": {},
            "season": {"text": "", "start": season[0], "end": season[1]}, **more}


def test_admin_words_and_province_do_not_matter():
    truth = row("黄岩蜜桔", "浙江台州黄岩")
    assert matches(truth, row("黄岩蜜橘", "浙江省台州市黄岩区"))
    assert matches(truth, row("台州蜜桔", "浙江黄岩"))
    assert not matches(truth, row("临海蜜桔", "浙江省台州市临海市"))


def test_place_names_with_zhen_are_kept():
    keys, _ = region_keys(row("蜂糖李", "贵州镇宁、安顺"))
    assert "镇宁" in keys
    assert matches(row("阳山水蜜桃", "江苏无锡惠山阳山镇"), row("阳山水蜜桃", "江苏省无锡市惠山区阳山镇"))


def test_province_only_truth_is_marked_coarse():
    assert region_keys(row("云南红梨", "云南")) == ({"云南"}, True)
    keys, coarse = region_keys(row("宁夏硒砂瓜", "宁夏中卫"))
    assert keys == {"中卫"} and not coarse     # 有县名就不拿省名去认


def test_day_gap_wraps_around_new_year():
    assert day_gap("12-20", "01-05") == 16
    assert day_gap("03-01", "03-01") == 0
    assert day_gap(None, "03-01") is None


def test_score_case_counts_hits_misses_extras_and_credentials():
    truth = [row("黄岩蜜桔", "浙江台州黄岩"), row("南丰蜜桔", "江西抚州南丰")]
    evidence = {"黄岩蜜桔": {"geo": [{"status": "yes"}]}}
    found = [row("黄岩蜜橘", "浙江省台州市黄岩区", season=("11-01", "12-31"), evidence={"geo": [{"status": "hint"}]}),
             row("石门蜜橘", "湖北宜昌石门")]
    r = score_case(truth, found, evidence)
    assert (r["hit"], r["truth"], r["recall"]) == (1, 2, 0.5)
    assert r["misses"] == ["南丰蜜桔（江西抚州南丰）"]
    assert r["extras"] == ["石门蜜橘（湖北宜昌石门）"]
    assert r["hits"][0]["start_gap"] == 11
    assert r["geo"]["wrong"] == [{"row": "黄岩蜜桔", "want": True, "got": False}]


def test_oracle_scores_full_marks():
    t = oracle()["total"]
    assert t["recall_micro"] == 1.0 and t["extras"] == 0
    assert t["season_start_mae"] == 0 and t["season_end_mae"] == 0
    assert t["geo"]["accuracy"] == 1.0 and t["panda"]["accuracy"] == 1.0


def test_cases_skip_single_county_varieties():
    picked = cases()
    assert "桃" in picked and "杨梅" not in picked and "荔枝" not in picked


def test_prepare_hides_the_variety_from_the_table(tmp_path, monkeypatch):
    case_dir, env = prepare(tmp_path, "桃")
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    rows = Products(case_dir).rows()
    assert rows and not any(r["variety"] == "桃" for r in rows)
    assert any(r["variety"] == "蜜桔" for r in rows)
    assert json.loads((case_dir / "seed.json").read_text())["rows"]
    assert read_json(EVIDENCE, {})       # 背书照常可读


def test_only_domestic_regions_are_asked_and_counted():
    from xuanpin.evaluate import PROMPT, abroad

    assert "国外" not in PROMPT and "国内外" not in PROMPT
    assert abroad(row("智利车厘子", "智利（空运＋海运）"))
    assert not abroad(row("突尼斯软籽石榴", "大理宾川"))      # 名字里有国名，种在国内
    picked = cases()
    assert "车厘子" not in picked and "榴莲" not in picked     # 国内不到 3 个产区
    assert not any(abroad(r) for rows in picked.values() for r in rows)
    found = [row("黄岩蜜桔", "浙江台州黄岩"), row("和歌山蜜桔", "日本和歌山")]
    assert score_case([row("黄岩蜜桔", "浙江台州黄岩")], found, {})["abroad"] == 1


def test_search_stays_domestic_unless_asked():
    from xuanpin.config import PROJECT_ROOT
    from xuanpin.prompts import MAIN_SYSTEM_PROMPT
    from xuanpin.subagents import SUBAGENTS

    assert "只搜国内" in MAIN_SYSTEM_PROMPT and "只查国内" in SUBAGENTS["origin-researcher"].prompt
    assert "只搜国内" in (PROJECT_ROOT / ".claude" / "skills" / "product-table" / "SKILL.md").read_text()


def test_same_name_matches_even_if_origin_is_coarser():
    assert matches(row("赣南脐橙", "江西赣州信丰、安远"), row("赣南脐橙", "江西赣州"))


def test_failed_cases_are_left_out_of_the_score():
    from xuanpin.evaluate import totals

    ok = {**score_case([row("黄岩蜜桔", "浙江台州黄岩")], [row("黄岩蜜桔", "浙江台州黄岩")], {}), "stats": {"error": "", "duration_s": 60,
          "output_tokens": 1, "searches": 1}}
    bad = {**score_case([row("南丰蜜桔", "江西抚州南丰")], [], {}), "stats": {"error": "error_during_execution", "duration_s": 1,
           "output_tokens": 0, "searches": 0}}
    t = totals({"蜜桔": ok, "梨": bad})
    assert t["recall_micro"] == 1.0 and t["cases"] == 1 and t["failed"] == ["梨"]


def test_pct_rounds_once():
    from xuanpin.evaluate import _pct
    assert _pct(21 / 22) == "95.5%"       # 不会先舍成 0.955 再显示成 96%
    assert _pct(1.0) == "100%" and _pct(0.96) == "96%" and _pct(None) == "—"
