#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
daily_run.py —— 打开并执行「日常」

关键经验（都是踩出来的）：
    1. 进游戏后弹窗（百亿补贴/宝箱）会反复出现，把画面压暗（亮度 100 → 39）
    2. 必须在"干净窗口"（亮度 > 90）里**立刻动作**，否则一秒后又被弹窗盖住
    3. 弹窗的 × 不能用 OCR 行中心点（OCR 把标题和 × 读成一行），要用实测坐标 (810,199)

安全规则：任何出现「钻石」的确认框，一律点「取消」。
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import matcher  # noqa: E402
import ocr as ocr_mod  # noqa: E402
from game_agent import GameContext, Runner, load_profile  # noqa: E402

POPUP_X = (810, 199)
CLEAN = 90


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def find(lines, w):
    n = lambda s: (s or "").replace(" ", "")
    return next((l for l in lines if n(w) in n(l.get("text", ""))), None)


def find_all(lines, w):
    n = lambda s: (s or "").replace(" ", "")
    return [l for l in lines if n(w) in n(l.get("text", ""))]


class Bot:
    def __init__(self, prof):
        self.prof = prof
        self.runner = Runner(prof, headless=False, port=9333, real=False)
        self.out = self.runner.run_dir
        self.b = None
        self.ctx = None

    def start(self):
        self.runner.open()
        res = self.runner.run_flow(target="main_city", max_loops=25,
                                   account="ba21g959", password="a1234567")
        log(f"状态机：{res.get('state')} {res.get('elapsed')}s")
        self.b = self.runner.browser
        self.ctx = GameContext(self.b, self.runner.tools, self.prof, self.out, verbose=False)
        return res.get("ok")

    def shot(self, nm="s"):
        return self.b.screenshot(self.out / f"{nm}.png")

    def bright(self):
        return ocr_mod.brightness(self.shot("b"))

    def lines(self):
        return self.ctx.ocr_lines_of(self.shot("ocr"))

    def click(self, ln, dy=0):
        self.b.click_at(ln["x"] + ln["w"] / 2, ln["y"] + ln["h"] / 2 + dy)

    def diamond_guard(self) -> bool:
        """如果出现含「钻石」的确认框 → 点取消。返回是否处理过。"""
        for _ in range(2):
            lines = self.lines()
            price = find(lines, "钻石")
            if not price:
                return False
            cancel = find(lines, "取消")
            if cancel:
                log("  ⚠ 检测到消耗钻石 → 点「取消」")
                self.click(cancel)
                time.sleep(1.2)
            else:
                log("  ⚠ 检测到钻石相关提示但没有取消按钮，按 Esc")
                self.b.press_key("Escape")
                time.sleep(1.0)
        return True

    def clear_popups(self, max_rounds=5) -> int:
        """清弹窗，返回当前亮度。"""
        for i in range(max_rounds):
            br = self.bright()
            if br and br >= CLEAN:
                return br
            lines = self.lines()
            for w in ("使用", "领取", "确定", "关闭", "返回", "取消"):
                ln = find(lines, w)
                if ln:
                    self.click(ln)
                    log(f"  清弹窗：点「{ln['text'][:8]}」")
                    break
            else:
                self.b.click_at(*POPUP_X)
                log(f"  清弹窗：点固定 × {POPUP_X}")
            time.sleep(1.2)
        return self.bright()

    def open_menu(self) -> bool:
        """在干净窗口里点「更多」，返回是否成功打开菜单。"""
        br = self.clear_popups()
        log(f"准备点更多，亮度={br}")
        if not br or br < CLEAN:
            return False
        r = matcher.find_template(self.shot("pre"), Path("templates/main_city/更多.png"), threshold=0.80)
        log(f"更多 score={r['score']:.3f} @({r['x']},{r['y']})")
        if not r["ok"]:
            return False
        self.b.click_at(r["x"], r["y"])
        time.sleep(2.0)
        return True


def main():
    prof = load_profile("profiles/7li.json")
    bot = Bot(prof)
    try:
        if not bot.start():
            log("✘ 没进主城")
            return
        for attempt in range(4):
            log(f"=== 尝试 {attempt+1}：打开「更多」菜单 ===")
            if not bot.open_menu():
                log("  没打开，重试")
                continue
            lines = bot.lines()
            log(f"菜单 OCR {len(lines)} 行：")
            for l in lines[:30]:
                print(f"   ({l['x']:4.0f},{l['y']:3.0f}) {l['text'][:22]}")
            daily = find(lines, "日常") or find(lines, "每日") or find(lines, "任务")
            if not daily:
                log("  ✘ 菜单里没找到日常/每日/任务")
                break
            log(f"→ 点「{daily['text'][:10]}」")
            bot.click(daily)
            time.sleep(2.5)
            panel = bot.lines()
            log(f"面板 OCR {len(panel)} 行：")
            for l in panel[:40]:
                print(f"   ({l['x']:4.0f},{l['y']:3.0f}) {l['text'][:26]}")
            break
    finally:
        bot.runner.close()


if __name__ == "__main__":
    main()
