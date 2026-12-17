"""页面「设置」里的模型 Key 和常用选项。"""

import pytest

from xuanpin.keys import Keys, KeysError, Options, clean_options


def test_page_key_beats_env(tmp_path, monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-from-env-0000000000")
    monkeypatch.delenv("XUANPIN_API_KEY", raising=False)
    keys = Keys(tmp_path / "keys.json")
    assert keys.deepseek() == "sk-from-env-0000000000"
    keys.set_deepseek("sk-from-page-1111111111")
    assert keys.deepseek() == "sk-from-page-1111111111"
    assert keys.status()["deepseek"] == {"set": True, "tail": "1111", "source": "page"}
    keys.set_deepseek("")
    assert keys.status()["deepseek"]["source"] == "env"
    with pytest.raises(KeysError):
        keys.set_deepseek("not a key")


def test_options_validate_and_reset(tmp_path):
    opts = Options(tmp_path / "options.json")
    assert opts.save({"max_running": "3", "effort": "max", "api_base_url": "https://x.example/anthropic/"}) == {
        "max_running": 3, "effort": "max", "api_base_url": "https://x.example/anthropic"}
    assert opts.save({"effort": ""}) == {"max_running": 3, "api_base_url": "https://x.example/anthropic"}
    for bad in ({"max_running": 99}, {"effort": "huge"}, {"api_base_url": "ftp://x"}, {"main_model": "a b"}):
        with pytest.raises(KeysError):
            clean_options(bad)
    assert clean_options({"unknown": 1}) == {}
