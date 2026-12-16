"""选品规矩：同事交代的长期标准和经验，每次调研都遵守。照 AgentLand 的长期规矩（rules.json）：

- 存在 output/rules.json，重启还在；页面上能看、能加、能删，agent 也能用 remember_rule / forget_rule 记和删。
- 写进系统提示词。进程还活着时规矩变了，下一轮的问题前面会附上最新的一份。
- 这是给模型的软约束：要它一定做到的事（比如成本上限）写在代码里，不靠规矩。
"""

from __future__ import annotations

import json
import re
from datetime import date
from pathlib import Path
from typing import Any

MAX_RULES = 50
MAX_CHARS = 200


class RuleError(Exception):
    pass


class Rules:
    def __init__(self, path: Path) -> None:
        self.path = path

    def all(self) -> list[dict[str, Any]]:
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            return [r for r in saved.get("rules", []) if isinstance(r, dict) and r.get("id") and r.get("text")]
        except (OSError, ValueError, AttributeError):
            return []

    def add(self, text: str, by: str = "同事") -> dict[str, Any]:
        text = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", str(text or ""))).strip()
        if not text:
            raise RuleError("规矩不能是空的。")
        if len(text) > MAX_CHARS:
            raise RuleError(f"一条规矩不超过 {MAX_CHARS} 字，写短一点、一条只说一件事。")
        rules = self.all()
        if any(r["text"] == text for r in rules):
            raise RuleError("这条规矩已经记过了。")
        if len(rules) >= MAX_RULES:
            raise RuleError(f"最多记 {MAX_RULES} 条，先删掉过时的。")
        number = max((int(r["id"][1:]) for r in rules if re.fullmatch(r"r\d+", r["id"])), default=0) + 1
        rule = {"id": f"r{number}", "text": text, "by": by, "date": date.today().isoformat()}
        self._save([*rules, rule])
        return rule

    def remove(self, rid: str) -> dict[str, Any]:
        rules = self.all()
        found = next((r for r in rules if r["id"] == rid), None)
        if not found:
            raise RuleError(f"没有编号是 {rid} 的规矩。")
        self._save([r for r in rules if r["id"] != rid])
        return found

    def key(self) -> str:
        """规矩有没有变：比较这个字符串就行。"""
        return json.dumps([[r["id"], r["text"]] for r in self.all()], ensure_ascii=False)

    def prompt_section(self) -> str:
        rules = self.all()
        if not rules:
            return ""
        lines = "\n".join(f"- [{r['id']}] {r['text']}" for r in rules)
        return ("\n\n## 选品规矩（同事交代的长期标准，每次都要遵守；派研究员时把相关的几条写进任务书）\n" + lines)

    def change_note(self) -> str:
        """进程启动后规矩变了：附在下一轮问题前面的说明。"""
        rules = self.all()
        lines = "\n".join(f"- [{r['id']}] {r['text']}" for r in rules) or "（没有了，同事把规矩都删了）"
        return f"[选品规矩有变化，以这份为准，替换之前的：\n{lines}]\n\n"

    def _save(self, rules: list[dict[str, Any]]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"rules": rules}, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)
