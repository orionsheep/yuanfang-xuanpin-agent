"""会话：一次对话（可以多轮追问）对应一个轨迹文件。

SessionManager 列出和读取磁盘上的会话，并管理正在运行的 LiveSession；
LiveSession 在一个后台任务里持有 SDK 客户端，把记录写盘、转成事件、推给订阅者（SSE）。
"""

from __future__ import annotations

import asyncio
import json
import re
from datetime import date
from pathlib import Path
from typing import Any, Iterator

from claude_agent_sdk import ClaudeSDKClient

from .agent import build_options
from .boards import Boards
from .config import PROJECT_ROOT, Settings
from .events import Normalizer, summarize
from .recorder import Recorder, dump, new_trace_path, now
from .rules import Rules
from .tools.attachments import agent_note, save_uploads

SAFE_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")
SAMPLE_DIR = PROJECT_ROOT / "samples"
IDLE_SECONDS = 20 * 60      # 一轮结束后 SDK 进程再留这么久，方便追问
STOP_GRACE_SECONDS = 20     # 点了停止之后最多等这么久，还不结束就强制结束
KILLED = {143, 137, -15, -9}        # agent 进程被外面终止时的退出码，一般是服务被关掉
NOISE = "unrecognized_model"        # 启动时提示不认识 DeepSeek 的模型名，不影响使用


def explain(exc: Exception, stderr_lines: list[str]) -> str:
    """运行出错时给人看的说明。"""
    if getattr(exc, "exit_code", None) in KILLED:
        return "服务被关掉了，这一轮没有跑完。可以接着追问，但没交回报告的研究员要重新查。"
    reason = (str(exc) or type(exc).__name__).splitlines()[0]
    tail = " ｜ ".join([line.strip() for line in stderr_lines if line.strip() and NOISE not in line][-3:])
    return f"运行出错：{reason}" + (f"（{tail}）" if tail else "")


class Usage:
    """今天开始了几轮调研，写在 output/usage.json，重启还在。只记次数，不记内容。"""

    def __init__(self, path: Path, today=date.today) -> None:
        self.path = path
        self.today = today
        self.day, self.runs = "", 0
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.day, self.runs = str(saved["date"]), int(saved["runs"])
        except (OSError, ValueError, KeyError, TypeError):
            pass

    def count(self) -> int:
        return self.runs if self.day == self.today().isoformat() else 0

    def add(self) -> None:
        day = self.today().isoformat()
        self.runs = (self.runs if self.day == day else 0) + 1
        self.day = day
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"date": day, "runs": self.runs}), encoding="utf-8")
        tmp.replace(self.path)


TITLE_MAX = 60


class Titles:
    """改过名的会话：id → 名字，写在 output/titles.json。没改过的用第一个问题当名字。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            saved = json.loads(path.read_text(encoding="utf-8"))
            self.names = {str(k): str(v) for k, v in saved.items()} if isinstance(saved, dict) else {}
        except (OSError, ValueError):
            self.names = {}

    def set(self, sid: str, title: str) -> None:
        title = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", title)).strip()[:TITLE_MAX]
        if title:
            self.names[sid] = title
        else:
            self.names.pop(sid, None)      # 清空就恢复成第一个问题
        self._save()

    def drop(self, sid: str) -> None:
        if self.names.pop(sid, None) is not None:
            self._save()

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.names, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(self.path)


class SessionError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def read_records(path: Path) -> Iterator[dict[str, Any]]:
    with path.open(encoding="utf-8") as fp:
        for line in fp:
            # 旧轨迹里每个思考 token 都有一条系统消息，占了三分之二的行数，前端用不到
            if not line.strip() or '"subtype": "thinking_tokens"' in line:
                continue
            try:
                yield json.loads(line)
            except ValueError:
                continue


class LiveSession:
    def __init__(self, manager: "SessionManager", sid: str, path: Path, resume: str | None = None) -> None:
        self.manager = manager
        self.id = sid
        self.path = path
        self.resume = resume
        self.recorder = Recorder()
        self.normalizer = Normalizer(str(PROJECT_ROOT))
        self.events: list[dict[str, Any]] = []
        if path.exists():
            for rec in read_records(path):
                self.events.extend(self.normalizer.feed(rec))
        self._fp = path.open("a", encoding="utf-8")
        self.subscribers: set[asyncio.Queue] = set()
        self.inbox: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()   # 追问：{text, ask, files}
        self.state = "starting"       # starting → running ⇄ idle → closed
        self.client: ClaudeSDKClient | None = None
        self.task: asyncio.Task | None = None
        self._watchdog: asyncio.Task | None = None
        self.steps = 0                # 这一轮走了几步（主 agent 和研究员的工具调用都算）
        self.rules = Rules(manager.settings.output_dir / "rules.json")
        self.rules_key = ""           # 模型现在知道的是哪一版选品规矩

    # ----- 对外 -----

    def start(self, turn: dict[str, Any]) -> None:
        """turn：text 是页面上显示的问题，ask 是发给模型的（附件说明接在后面），files 是附件清单。"""
        self.state = "running"
        self.task = asyncio.create_task(self._main(turn))

    def send(self, turn: dict[str, Any]) -> None:
        if self.state != "idle":
            raise SessionError(409, "研究员还在忙，等这一轮结束再追问。")
        self.state = "running"
        self.inbox.put_nowait(turn)

    async def stop(self, reason: str = "") -> bool:
        if self.state != "running" or self.normalizer.stopping:
            return False
        self.write({"kind": "stopped", **({"reason": reason} if reason else {})})
        self._watchdog = asyncio.create_task(self._force_stop())
        if self.client:
            try:
                await asyncio.wait_for(self.client.interrupt(), 10)
            except Exception:  # 打断失败就等看门狗强制结束
                pass
        return True

    def subscribe(self, start: int) -> tuple[asyncio.Queue, list[dict[str, Any]]]:
        queue: asyncio.Queue = asyncio.Queue()
        backlog = self.events[start:]
        self.subscribers.add(queue)
        return queue, backlog

    # ----- 内部 -----

    def write(self, rec: dict[str, Any]) -> None:
        rec = {"t": now(), **rec}
        self._fp.write(dump(rec))
        self._fp.flush()
        events = self.normalizer.feed(rec)
        self.events.extend(events)
        for queue in self.subscribers:
            for event in events:
                queue.put_nowait(("event", event))
        if rec.get("kind") == "prompt":
            self.steps = 0
        self.steps += sum(1 for e in events if e["type"] in ("tool_call", "agent_spawned"))
        cap = self.manager.settings.max_steps
        if self.steps > cap and self.state == "running" and not self.normalizer.stopping:
            asyncio.get_running_loop().create_task(self.stop(
                f"这一轮已经走了 {cap} 步（搜索、读网页、派研究员都算一步），先停下来，免得花太多钱。"
                "要接着查就说「继续」；想放宽上限，改 .env 里的 XUANPIN_MAX_STEPS。"))

    def _set_state(self, state: str) -> None:
        self.state = state
        for queue in self.subscribers:
            queue.put_nowait(("state", {"state": state}))

    async def _force_stop(self) -> None:
        await asyncio.sleep(STOP_GRACE_SECONDS)
        if self.state == "running" and self.task:
            self.task.cancel()

    async def _main(self, turn: dict[str, Any] | None) -> None:
        stderr_lines: list[str] = []
        options = build_options(self.manager.settings, stderr=stderr_lines.append, resume=self.resume, partial=True, trace=self.id)
        self.rules_key = self.rules.key()     # 系统提示词里已经是这一版
        try:
            if self.normalizer.turn_open:  # 接着一个没正常结束的会话继续：先把上一轮收尾
                self.write({"kind": "error", "message": "上一轮没有正常结束。"})
            async with ClaudeSDKClient(options=options) as client:
                self.client = client
                while turn is not None:
                    self._set_state("running")
                    self.write({"kind": "prompt", "text": turn["text"], **({"files": turn["files"]} if turn["files"] else {})})
                    ask = turn["ask"]
                    if self.rules.key() != self.rules_key:   # 进程还活着时规矩变了：这一轮先告诉它
                        self.rules_key = self.rules.key()
                        ask = self.rules.change_note() + ask
                    await client.query(ask)
                    fatal = False
                    async for msg in client.receive_response():
                        for rec in self.recorder.handle(msg):
                            self.write(rec)
                            fatal = fatal or bool(rec.get("fatal"))
                        if fatal:
                            break
                    if fatal:
                        break
                    if self.normalizer.turn_open:  # 消息流结束了却没有 result
                        self.write({"kind": "error", "message": "运行意外中断，没有收到结果。"})
                    if self._watchdog:
                        self._watchdog.cancel()
                        self._watchdog = None
                    self._set_state("idle")
                    try:
                        turn = await asyncio.wait_for(self.inbox.get(), IDLE_SECONDS)
                    except asyncio.TimeoutError:
                        turn = None
        except asyncio.CancelledError:
            if self.normalizer.turn_open:
                self.write({"kind": "error", "message": "已强制结束这一轮。"})
        except Exception as exc:
            if self.normalizer.turn_open:
                self.write({"kind": "error", "message": explain(exc, stderr_lines)})
        finally:
            self.client = None
            if self._watchdog:
                self._watchdog.cancel()
            self._set_state("closed")
            self._fp.close()
            self.manager.live.pop(self.id, None)


class SessionManager:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.trace_dir = settings.output_dir / "traces"
        self.live: dict[str, LiveSession] = {}
        self._cache: dict[str, tuple[tuple[int, int], list[dict[str, Any]]]] = {}
        self.usage = Usage(settings.output_dir / "usage.json")
        self.titles = Titles(settings.output_dir / "titles.json")
        self.trash_dir = settings.output_dir / "trash"

    # ----- 读 -----

    def _files(self) -> dict[str, tuple[Path, bool]]:
        """会话 id → (轨迹文件, 是否示例)。id 只来自目录列表，不会把用户输入拼进路径。"""
        files: dict[str, tuple[Path, bool]] = {}
        for directory, prefix, sample in ((SAMPLE_DIR, "sample-", True), (self.trace_dir, "", False)):
            if directory.is_dir():
                for path in directory.glob("*.jsonl"):
                    sid = f"{prefix}{path.stem}"
                    if SAFE_ID.match(sid):
                        files[sid] = (path, sample)
        return files

    def _events(self, sid: str, path: Path) -> list[dict[str, Any]]:
        if sid in self.live:
            return self.live[sid].events
        stat = path.stat()
        key = (stat.st_mtime_ns, stat.st_size)
        cached = self._cache.get(sid)
        if cached and cached[0] == key:
            return cached[1]
        normalizer = Normalizer(str(PROJECT_ROOT))
        events: list[dict[str, Any]] = []
        for rec in read_records(path):
            events.extend(normalizer.feed(rec))
        self._cache[sid] = (key, events)
        return events

    def _summary(self, sid: str, path: Path, sample: bool) -> dict[str, Any]:
        summary = summarize(self._events(sid, path))
        live = self.live.get(sid)
        if summary["status"] == "running" and not live:
            summary["status"] = "interrupted"   # 服务重启等原因，这一轮没有跑完
        sdk_session = summary.pop("sdk_session", None)
        can_continue = live.state == "idle" if live else bool(sdk_session) and not sample
        renamed = self.titles.names.get(sid) if not sample else None
        return {**summary, **({"title": renamed} if renamed else {}), "renamed": bool(renamed),
                "id": sid, "sample": sample, "live": bool(live),
                "state": live.state if live else "closed", "can_continue": can_continue}

    def list(self) -> list[dict[str, Any]]:
        # 只列真实会话；示例还能用链接直接打开，但不再占左边的列表
        rows = [self._summary(sid, path, sample) for sid, (path, sample) in self._files().items() if not sample]
        rows = [r for r in rows if r["status"] != "empty"]
        return sorted(rows, key=lambda r: (r["sample"], -(r["started"] or 0)))

    def exists(self, sid: str) -> bool:
        return sid in self._files()

    def get(self, sid: str) -> dict[str, Any] | None:
        found = self._files().get(sid)
        if not found:
            return None
        path, sample = found
        return {**self._summary(sid, path, sample), "events": self._events(sid, path)}

    # ----- 写 -----

    def _own(self, sid: str) -> Path:
        """自己的会话（不是示例）才能改名、删除。"""
        found = self._files().get(sid)
        if not found:
            raise SessionError(404, "找不到这个会话。")
        path, sample = found
        if sample:
            raise SessionError(409, "示例会话不能改名或删除。")
        return path

    def rename(self, sid: str, title: str) -> None:
        self._own(sid)
        self.titles.set(sid, title)

    async def delete(self, sid: str) -> None:
        """移到 output/trash/，不真删：放回 output/traces/ 就找回来了。"""
        path = self._own(sid)
        live = self.live.get(sid)
        if live:
            if live.state in ("starting", "running"):
                raise SessionError(409, "这个会话还在跑，先停下再删除。")
            if live.task:      # 一轮结束后留着等追问的进程，先关掉
                live.task.cancel()
                await asyncio.gather(live.task, return_exceptions=True)
        self.trash_dir.mkdir(parents=True, exist_ok=True)
        path.replace(self.trash_dir / path.name)
        uploads = self.settings.output_dir / "uploads" / sid
        if uploads.is_dir():
            uploads.replace(self.trash_dir / f"uploads-{sid}")
        Boards(self.settings.output_dir).drop(sid, self.trash_dir)
        self.titles.drop(sid)
        self._cache.pop(sid, None)

    def limits(self) -> dict[str, int]:
        return {"today_runs": self.usage.count(), "daily_runs": self.settings.daily_runs,
                "max_running": self.settings.max_running, "max_steps": self.settings.max_steps,
                "tikhub_calls": self.settings.tikhub_calls}

    def _admit(self) -> None:
        """开始新的一轮之前：同时在跑的不能太多，今天的次数没用完。照 AgentLand 的模型积分和共用进程上限。"""
        running = sum(1 for s in self.live.values() if s.state in ("starting", "running"))
        if running >= self.settings.max_running:
            raise SessionError(429, f"现在已经有 {running} 个调研在跑（同时最多 {self.settings.max_running} 个），等其中一个结束再开新的。")
        cap = self.settings.daily_runs
        if cap and self.usage.count() >= cap:
            raise SessionError(429, f"今天的 {cap} 次调研已经用完，明天再来；要放宽就改 .env 里的 XUANPIN_DAILY_RUNS。")
        self.usage.add()

    def _turn(self, sid: str, prompt: str, files: list[tuple[str, bytes]]) -> dict[str, Any]:
        """附件存到 output/uploads/<会话 id>/，发给模型的问题后面接一段说明。"""
        if not files:
            return {"text": prompt, "ask": prompt, "files": []}
        saved = save_uploads(files, self.settings.output_dir / "uploads" / sid)
        return {"text": prompt, "ask": prompt + agent_note(saved, f"uploads/{sid}"), "files": saved}

    def create(self, prompt: str, files: list[tuple[str, bytes]] | None = None) -> str:
        self._require_key()
        self._admit()
        path = new_trace_path(self.settings.output_dir)
        session = LiveSession(self, path.stem, path)
        self.live[session.id] = session
        session.start(self._turn(session.id, prompt, files or []))
        return session.id

    def follow_up(self, sid: str, prompt: str, files: list[tuple[str, bytes]] | None = None) -> None:
        live = self.live.get(sid)
        if live:
            if live.state != "idle":
                raise SessionError(409, "研究员还在忙，等这一轮结束再追问。")
            self._admit()
            live.send(self._turn(sid, prompt, files or []))
            return
        found = self._files().get(sid)
        if not found:
            raise SessionError(404, "找不到这个会话。")
        path, sample = found
        sdk_session = summarize(self._events(sid, path)).get("sdk_session")
        if sample or not sdk_session:
            raise SessionError(409, "这个会话不能继续追问，请新建一个调研。")
        self._require_key()
        self._admit()
        session = LiveSession(self, sid, path, resume=sdk_session)
        self.live[sid] = session
        session.start(self._turn(sid, prompt, files or []))

    async def stop(self, sid: str) -> bool:
        live = self.live.get(sid)
        return await live.stop() if live else False

    async def shutdown(self) -> None:
        tasks = [s.task for s in self.live.values() if s.task]
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def _require_key(self) -> None:
        if not self.settings.deepseek_api_key:
            raise SessionError(400, "缺少 DEEPSEEK_API_KEY：复制 .env.example 为 .env 并填入 DeepSeek 的 API Key。")
