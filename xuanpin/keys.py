"""在页面「设置」里填的密钥（模型、TikHub）和常用选项（模型名、思考强度、成本上限）。

密钥存在 output/keys.json（不进 git，文件权限 600），选项存在 output/options.json。页面填的优先；没填就看 .env。
密钥只在服务端用，接口只回「填没填、末尾 4 位、哪来的」，不把原文发回浏览器。
"""

from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any

_KEY_SHAPE = re.compile(r"^[A-Za-z0-9._\-+/=]{16,300}$")


class KeysError(ValueError):
    """密钥格式不对。"""


class Keys:
    def __init__(self, path: Path):
        self.path = path

    def _load(self) -> dict[str, str]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return {k: v for k, v in data.items() if isinstance(v, str)} if isinstance(data, dict) else {}

    def _save(self, data: dict[str, str]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fp:
            json.dump(data, fp, ensure_ascii=False, indent=2)
        os.replace(tmp, self.path)

    def tikhub(self) -> str:
        return self._load().get("tikhub") or os.getenv("TIKHUB_API_KEY", "").strip()

    def set_tikhub(self, key: str) -> None:
        """空字符串 = 清掉页面上填的（.env 里的还在）。"""
        key = (key or "").strip().removeprefix("Bearer ").strip()
        data = self._load()
        if not key:
            data.pop("tikhub", None)
        elif not _KEY_SHAPE.match(key):
            raise KeysError("这不像 TikHub 的 API Key：应该是一串 16 位以上的字母数字，中间没有空格。")
        else:
            data["tikhub"] = key
        self._save(data)

    def deepseek(self) -> str:
        """模型 Key：页面上填的优先，没填用 .env 里的。"""
        return self._load().get("deepseek") or (os.getenv("XUANPIN_API_KEY") or os.getenv("DEEPSEEK_API_KEY") or "").strip()

    def set_deepseek(self, key: str) -> None:
        """空字符串 = 清掉页面上填的（.env 里的还在）。"""
        key = (key or "").strip().removeprefix("Bearer ").strip()
        data = self._load()
        if not key:
            data.pop("deepseek", None)
        elif not _KEY_SHAPE.match(key):
            raise KeysError("这不像模型的 API Key：应该是 sk- 开头的一串字母数字，中间没有空格。")
        else:
            data["deepseek"] = key
        self._save(data)

    def status(self) -> dict[str, Any]:
        data = self._load()
        out: dict[str, Any] = {}
        for name, env_key in (("tikhub", os.getenv("TIKHUB_API_KEY", "")),
                              ("deepseek", os.getenv("XUANPIN_API_KEY") or os.getenv("DEEPSEEK_API_KEY") or "")):
            page, env = data.get(name, ""), env_key.strip()
            key = page or env
            out[name] = {"set": bool(key), "tail": key[-4:] if key else "", "source": "page" if page else "env" if env else ""}
        return out


# 页面「设置」里能改的选项：名字 → (类型, 下限, 上限)。存在 output/options.json，盖过 .env；没填的照 .env
OPTIONS: dict[str, tuple[type, Any, Any]] = {
    "api_base_url": (str, None, None),
    "main_model": (str, None, None),
    "sub_model": (str, None, None),
    "effort": (str, None, None),
    "max_steps": (int, 20, 5000),
    "max_running": (int, 1, 20),
    "daily_runs": (int, 0, 100000),
    "tikhub_calls": (int, 0, 1000),
}
EFFORTS = ("low", "medium", "high", "max")
_LABELS = {"api_base_url": "模型服务地址", "main_model": "主模型", "sub_model": "研究员模型", "effort": "思考强度",
           "max_steps": "一轮最多几步", "max_running": "同时最多几个调研", "daily_runs": "每天最多几轮", "tikhub_calls": "一轮最多调几次 TikHub"}


class Options:
    def __init__(self, path: Path):
        self.path = path

    def load(self) -> dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        if not isinstance(data, dict):
            return {}
        try:
            return clean_options(data)
        except KeysError:
            return {}

    def save(self, changes: dict[str, Any]) -> dict[str, Any]:
        """值为 None 或空字符串 = 恢复 .env 里的。先全部检查过再写，不会只存一半。"""
        data = self.load()
        for name, value in clean_options(changes, allow_empty=True).items():
            if value is None:
                data.pop(name, None)
            else:
                data[name] = value
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        return data


def clean_options(raw: dict[str, Any], allow_empty: bool = False) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for name, value in raw.items():
        if name not in OPTIONS:
            continue
        kind, low, high = OPTIONS[name]
        label = _LABELS[name]
        if value is None or (isinstance(value, str) and not value.strip()):
            if allow_empty:
                out[name] = None
            continue
        if kind is int:
            try:
                n = int(str(value).strip())
            except ValueError:
                raise KeysError(f"「{label}」要填整数。") from None
            if not low <= n <= high:
                raise KeysError(f"「{label}」要在 {low}～{high} 之间。")
            out[name] = n
            continue
        text = str(value).strip()
        if len(text) > 200 or any(c.isspace() for c in text):
            raise KeysError(f"「{label}」不能有空格，也不能太长。")
        if name == "api_base_url":
            if not text.startswith(("https://", "http://")):
                raise KeysError("「模型服务地址」要以 https:// 开头。")
            text = text.rstrip("/")
        if name == "effort" and text not in EFFORTS:
            raise KeysError("「思考强度」只能是 low / medium / high / max。")
        out[name] = text
    return out
