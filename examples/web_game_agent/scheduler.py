#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
scheduler.py —— 任务调度（让"自动化"能 7×24 跑，而不是跑一次就完）

三件事：
1. **任务表**：每个任务 = 名字 + 目标 + 每隔几分钟跑一次；
2. **状态持久化**：上次跑的时间、成功/失败记在 JSON 里，进程重启不会重复跑；
3. **到点才算**：到期的任务才执行，没到期就睡。

状态文件：outputs/scheduler-state.json
"""
from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Task:
    name: str
    goal: str
    every_minutes: float = 60.0
    enabled: bool = True
    max_steps: int = 25
    last_run: float = 0.0          # unix 秒
    last_status: str = ""
    run_count: int = 0

    # ------------------------------------------------------------------
    def due(self, now: float | None = None) -> bool:
        if not self.enabled:
            return False
        now = now if now is not None else time.time()
        return (now - self.last_run) >= self.every_minutes * 60

    def next_run(self) -> float:
        return self.last_run + self.every_minutes * 60

    def describe(self) -> str:
        if not self.enabled:
            return f"{self.name}: 已禁用"
        left = max(0, int(self.next_run() - time.time()))
        return f"{self.name}: 每 {self.every_minutes:g} 分钟, {left}s 后到期, 已跑 {self.run_count} 次, 上次 {self.last_status or '无'}"


@dataclass
class Scheduler:
    tasks: list[Task] = field(default_factory=list)
    state_path: Path = field(default_factory=lambda: Path("outputs/scheduler-state.json"))

    # ------------------------------------------------------------------
    @classmethod
    def from_profile(cls, profile: dict, state_path: Path | None = None) -> "Scheduler":
        tasks = []
        for t in profile.get("tasks", []):
            tasks.append(Task(
                name=t.get("name", "未命名任务"),
                goal=t.get("goal", ""),
                every_minutes=float(t.get("every_minutes", 60)),
                enabled=bool(t.get("enabled", True)),
                max_steps=int(t.get("max_steps", 25)),
            ))
        s = cls(tasks=tasks, state_path=state_path or Path("outputs/scheduler-state.json"))
        s.load()
        return s

    # ------------------------------------------------------------------
    def load(self) -> None:
        if not self.state_path.exists():
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
        except Exception:
            return
        by_name = {t["name"]: t for t in data.get("tasks", [])}
        for task in self.tasks:
            old = by_name.get(task.name)
            if old:
                task.last_run = float(old.get("last_run", 0))
                task.last_status = str(old.get("last_status", ""))
                task.run_count = int(old.get("run_count", 0))

    def save(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "saved_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "tasks": [
                {
                    "name": t.name,
                    "last_run": t.last_run,
                    "last_status": t.last_status,
                    "run_count": t.run_count,
                    "every_minutes": t.every_minutes,
                }
                for t in self.tasks
            ],
        }
        self.state_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    # ------------------------------------------------------------------
    def due_tasks(self, now: float | None = None) -> list[Task]:
        return [t for t in self.tasks if t.due(now)]

    def mark(self, task: Task, status: str) -> None:
        task.last_run = time.time()
        task.last_status = status
        task.run_count += 1
        self.save()

    def describe(self) -> str:
        if not self.tasks:
            return "(没有配置任务)"
        return "\n".join("  " + t.describe() for t in self.tasks)


if __name__ == "__main__":
    # 自测：不联网，只验证调度逻辑
    import tempfile

    tmp = Path(tempfile.gettempdir()) / "sched-selftest.json"
    tmp.unlink(missing_ok=True)
    s = Scheduler(tasks=[
        Task("领日常", "领取每日奖励", every_minutes=30),
        Task("清体力", "把体力用完", every_minutes=10),
        Task("已停用", "不该跑", every_minutes=1, enabled=False),
    ], state_path=tmp)
    print("初始:", [t.name for t in s.due_tasks()])
    s.mark(s.tasks[0], "ok")
    print("跑完第一个后到期:", [t.name for t in s.due_tasks()])
    s2 = Scheduler(tasks=[Task("领日常", "x", every_minutes=30)], state_path=tmp)
    s2.load()
    print("重启后恢复 last_run:", s2.tasks[0].last_run > 0, "| 到期:", [t.name for t in s2.due_tasks()])
    print(s2.describe())
