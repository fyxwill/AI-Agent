#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
explore_go2.py —— 「前往」子流程探查器

目标流程（用户给的规则）：
    点「前往」→ 出现挑战类按钮（短文本）→ 点它进入副本 → 右上角「退出」→ 回到面板

本脚本一次只探一个任务，把每一步的画面/OCR/坐标打印出来，便于固化成固定流程。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import matcher  # noqa: E402
from daily_exec import DailyExec, find, find_all, log  # noqa: E402

CHALLENGE_WORDS = ("开始挑战", "挑战", "出战", "扫荡", "开始", "进入")
EXIT_WORDS = ("退出", "离开", "返回", "关闭")


class GoExplorer(DailyExec):
    def step_shot(self, tag: str) -> str:
        self._n = getattr(self, "_n", 0) + 1
        return self.shot(f"go{self._n:02d}-{tag}")

    def observe(self, tag: str) -> list[dict]:
        s = self.step_shot(tag)
        lines = self.ocr(f"go-{tag}", zoom=1.8)
        text = "".join(l["text"] for l in lines)
        log(f"  [{tag}] 画面 {len(lines)} 行: {text[:80]}")
        for l in lines[:18]:
            print(f"       ({l['x']:4.0f},{l['y']:3.0f}) {l['text'][:26]}")
        return lines

    @staticmethod
    def short_button(lines: list[dict], words) -> dict | None:
        """只认短文本按钮（≤6 字），避免长句里出现"挑战"被误匹配。"""
        for w in words:
            cand = [l for l in lines if w in (l.get("text") or "") and len((l.get("text") or "").strip()) <= 6]
            if cand:
                cand.sort(key=lambda l: (l["y"], l["x"]))
                return cand[0]
        return None

    def explore(self, index: int = 0):
        self.runner.open()
        res = self.runner.run_flow(target="main_city", max_loops=18,
                                   account="ba21g959", password="a1234567")
        log(f"到主城 ok={res.get('ok')} {res.get('elapsed')}s")
        self.b = self.runner.browser
        self.ctx = __import__("game_agent").GameContext(self.b, self.runner.tools, self.prof, self.out, verbose=False)
        if not self.reach_panel():
            log("✘ 面板打不开")
            return
        self.ensure_daily_tab()

        lines = self.observe("panel")
        gos = find_all(lines, "前往")
        gos.sort(key=lambda l: l["y"])
        log(f"前往按钮 {len(gos)} 个：{[(int(g['x']), int(g['y'])) for g in gos]}")
        if not gos:
            return
        go = gos[min(index, len(gos) - 1)]

        # 找与前往按钮同一行左侧的任务名
        row = min((l for l in lines if l["y"] <= go["y"] and go["y"] - l["y"] < 40),
                  key=lambda l: abs(l["y"] - go["y"]), default=None)
        log(f"=== 前往 #{index+1} @({go['x']:.0f},{go['y']:.0f}) 所在行: {row['text'] if row else '?'} ===")
        self.click(go)
        time.sleep(3.0)

        for step in range(8):
            lines = self.observe(f"s{step}")
            text = "".join(l["text"] for l in lines)
            # 回到面板就结束
            if "每日必做" in text or ("前往" in text and "活跃" in text):
                log("✔ 已回到日常面板")
                return
            ex = self.short_button(lines, EXIT_WORDS)
            ch = self.short_button(lines, CHALLENGE_WORDS)
            if ch:
                log(f"  → 点挑战类「{ch['text']}」@({ch['x']:.0f},{ch['y']:.0f})")
                self.click(ch)
                time.sleep(4.0)
                continue
            if ex:
                log(f"  → 点退出类「{ex['text']}」@({ex['x']:.0f},{ex['y']:.0f})")
                self.click(ex)
                time.sleep(2.5)
                continue
            log("  → 没找到按钮，滚动画面")
            self.b.scroll(300)
            time.sleep(1.5)
        log("⚠ 8 步内没回到面板")


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--index", type=int, default=0)
    args = ap.parse_args()
    bot = GoExplorer()
    try:
        bot.explore(args.index)
    finally:
        bot.close(keep_alive=True)
