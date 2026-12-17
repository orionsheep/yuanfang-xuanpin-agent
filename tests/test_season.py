"""时令：上市期写法、在不在季、节气日期。"""

from datetime import date

import pytest

from xuanpin.season import Window, overlaps, parse_season, period_of, season_of, solar_terms


@pytest.mark.parametrize("text, start, end", [
    ("10月下旬–12月（主销11–12月）", "10-21", "12-31"),
    ("11月–次年1月", "11-01", "01-31"),
    ("11–12月", "11-01", "12-31"),
    ("11月中-次年春节前", "11-11", "02-05"),
    ("5.15-6.19", "05-15", "06-19"),
    ("9月6号-10月中", "09-06", "10-20"),
    ("12月中下旬–次年4月底", "12-15", "04-30"),
    ("3月-5月初", "03-01", "05-05"),
    ("1月下旬–4月（可固≥13%方可采）", "01-21", "04-30"),
    ("4月20日前后–5月上", "04-20", "05-10"),
    ("冷冻全年，鲜果6–8月", "06-01", "08-31"),
])
def test_reads_the_ways_the_team_writes_seasons(text, start, end):
    got = parse_season(text)
    assert (got["start"], got["end"]) == (start, end)


def test_keeps_peak_year_round_and_cold_storage():
    assert parse_season("10月下旬–12月（主销11–12月）")["peak"] == ["11-01", "12-31"]
    all_year = parse_season("全年（冷藏）")
    assert all_year["start"] is None and all_year["all_year"] and all_year["stored"]
    assert parse_season("10月–次年5月（含冷库）")["stored"]
    assert parse_season("看天气") is None
    assert parse_season("") is None


def test_window_over_new_year():
    strawberry = Window((11, 26), (5, 31), ((1, 1), (2, 10)))
    winter = season_of(strawberry, date(2026, 12, 17))
    assert winter.on and winter.start == date(2026, 11, 26) and winter.end == date(2027, 5, 31)
    assert season_of(strawberry, date(2027, 1, 5)).peaking
    summer = season_of(strawberry, date(2026, 8, 1))
    assert not summer.on and summer.start == date(2026, 11, 26)


def test_overlap_with_a_period():
    assert overlaps((11, 1), (1, 31), date(2027, 1, 20), date(2027, 2, 3))
    assert not overlaps((11, 1), (1, 31), date(2027, 2, 1), date(2027, 2, 28))
    assert overlaps((9, 1), (5, 31), date(2026, 12, 1), date(2026, 12, 31))


def test_solar_terms_match_the_calendar():
    terms = dict(solar_terms(2026))
    assert len(terms) == 24
    assert (terms["冬至"], terms["大雪"], terms["立春"], terms["清明"]) == (date(2026, 12, 22), date(2026, 12, 7), date(2026, 2, 4), date(2026, 4, 5))
    assert dict(solar_terms(2027))["立春"] == date(2027, 2, 4)


def test_period_is_this_month_by_default_and_never_in_the_past():
    today = date(2026, 12, 17)
    assert (period_of(today).first, period_of(today).last) == (today, date(2026, 12, 31))
    assert period_of(today, month=1).first == date(2027, 1, 1)
    assert period_of(today, month=11).first == date(2027, 11, 1)
    assert (period_of(today, term="立春").first, period_of(today, term="立春").last) == (date(2027, 2, 4), date(2027, 2, 18))
    for wrong in ({"month": 13}, {"term": "大冷"}):
        with pytest.raises(ValueError):
            period_of(today, **wrong)
