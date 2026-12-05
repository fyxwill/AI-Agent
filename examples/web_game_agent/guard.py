#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
guard.py —— 护栏（Guardrails）

自动化的风险不在"它不会做"，而在"它做了不该做的事"。这个模块负责四件事：

1. **白名单/黑名单**：只允许点允许的按钮；充值、支付、删除、退出这类永远不点。
2. **频率限制**：每分钟最多 N 个动作，避免被风控判定为脚本、也避免自己刷崩。
3. **急停**：只要项目目录出现 `STOP` 文件，当前任务立刻停下（人手一按就停）。
4. **可审计**：每个动作都记一条，出问题能回放。

设计原则：护栏在代码里，不在提示词里。模型再"聪明"也绕过不了。
"""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path

# 默认黑名单：这些词出现在按钮上，一律不点
DEFAULT_DENY = [
    "充值", "支付", "购买", "付款", "下单", "删除", "注销", "解绑",
    "退出登录", "退出游戏", "解散", "清空", "重置", "举报", "拉黑",
]


@dataclass
class Guard:
    allow_texts: list[str] = field(default_factory=list)   # 空 = 不限制（但仍受黑名单约束）
    deny_texts: list[str] = field(default_factory=lambda: list(DEFAULT_DENY))
    max_actions_per_minute: int = 30
    stop_file: str = "STOP"
    workdir: Path = field(default_factory=lambda: Path.cwd())
    # 统计
    actions: deque = field(default_factory=lambda: deque(maxlen=200))
    blocked: list[dict] = field(default_factory=list)

    # ------------------------------------------------------------------
    def text_allowed(self, text: str) -> tuple[bool, str]:
        """只做文本层面的黑白名单判断，不消耗频率额度（观察时用）。"""
        t = (text or "").strip()
        if not t:
            return False, "按钮文本为空"
        for bad in self.deny_texts:
            if bad and bad in t:
                return False, f"命中黑名单「{bad}」"
        if self.allow_texts and not any(a and a in t for a in self.allow_texts):
            return False, "不在白名单内"
        return True, ""

    def check_click(self, text: str) -> tuple[bool, str]:
        """返回 (是否允许, 原因)。黑名单优先于白名单。"""
        ok, why = self.text_allowed(text)
        if not ok:
            return False, why
        if not self.check_rate():
            return False, f"超过频率限制（{self.max_actions_per_minute} 次/分钟）"
        return True, ""

    def check_rate(self) -> bool:
        now = time.time()
        while self.actions and now - self.actions[0] > 60:
            self.actions.popleft()
        return len(self.actions) < self.max_actions_per_minute

    def record(self, text: str, result: str = "ok") -> None:
        self.actions.append(time.time())
        self.blocked.append({"t": round(time.time(), 1), "text": text, "result": result})

    def should_stop(self) -> bool:
        """STOP 文件存在就停（用户随时能一键刹车）。"""
        return (self.workdir / self.stop_file).exists()

    def wait_if_stopped(self, max_wait: float = 3600) -> bool:
        """守护模式用：STOP 出现就原地等，文件删掉后自动继续。返回是否恢复。"""
        waited = 0.0
        while self.should_stop():
            time.sleep(2)
            waited += 2
            if waited >= max_wait:
                return False
        return True

    def stats(self) -> dict:
        now = time.time()
        recent = [a for a in self.actions if now - a <= 60]
        return {
            "actions_last_minute": len(recent),
            "max_actions_per_minute": self.max_actions_per_minute,
            "stopped": self.should_stop(),
            "blocked_count": sum(1 for b in self.blocked if b["result"] != "ok"),
        }


if __name__ == "__main__":
    g = Guard(allow_texts=["领取", "讨伐"], workdir=Path("."))
    for t in ["领取金币", "讨伐妖兽", "充值", "开始游戏"]:
        print(f"{t:<8} -> {g.check_click(t)}")
