#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
open_daily.py —— 定位并打开「日常」面板

做法：
    1. 跑到主城，清弹窗直到亮度回到 ~100（干净主城）
    2. 用**高倍区域 OCR** 读左右侧边栏的图标标签（低倍整屏 OCR 读不出这些小字）
    3. 找到含「日常」的标签 → 点它上方的图标
    4. 截图 + OCR 面板内容，打印出来
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import ocr as ocr_mod  # noqa: E402
from game_agent import GameContext, Runner, load_profile  # noqa: E402


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def find(lines, w):
    n = lambda s: (s or "").replace(" ", "")
    return next((l for l in lines if n(w) in n(l.get("text", ""))), None)


def main():
    prof = load_profile("profiles/7li.json")
    runner = Runner(prof, headless=False, port=9333, real=False)
    out = runner.run_dir
    try:
        runner.open()
        res = runner.run_flow(target="main_city", max_loops=25,
                              account="ba21g959", password="a1234567")
        log(f"到主城 ok={res.get('ok')} {res.get('elapsed')}s")
        if not res.get("ok"):
            return

        b = runner.browser
        ctx = GameContext(b, runner.tools, prof, out, verbose=False)
        w, h = b.viewport()

        def shot(name):
            return b.screenshot(out / f"{name}.png")

        # 清弹窗，直到亮度 > 90
        for i in range(6):
            s = shot("mod")
            br = ocr_mod.brightness(s)
            log(f"亮度={br}")
            if br is not None and br > 90:
                break
            lines = ctx.ocr_lines_of(s)
            ln = find(lines, "×") or find(lines, "关闭") or find(lines, "确定") or find(lines, "返回") or find(lines, "使用")
            if ln:
                b.click_at(ln["x"] + ln["w"] / 2, ln["y"] + ln["h"] / 2)
                log(f"  点「{ln['text'][:10]}」")
            else:
                b.press_key("Escape")
                log("  按 Esc")
            time.sleep(1.6)

        clean = shot("mc-clean2")
        log(f"干净主城亮度={ocr_mod.brightness(clean)}")

        # 高倍读左侧栏标签（x 20~190）和右侧栏（x 1100~1279）
        log("\n=== 左侧栏标签（高倍 OCR）===")
        left_lines = ctx.ocr_region(clean, (0.015, 0.07, 0.145, 0.72), zoom=3.0, grayscale=True, threshold=150)
        for l in left_lines:
            print(f"   ({l['x']:4.0f},{l['y']:3.0f}) {l['text'][:20]}")

        log("\n=== 右侧栏标签（高倍 OCR）===")
        right_lines = ctx.ocr_region(clean, (0.86, 0.05, 0.14, 0.75), zoom=3.0, grayscale=True, threshold=150)
        for l in right_lines:
            print(f"   ({l['x']:4.0f},{l['y']:3.0f}) {l['text'][:20]}")

        # 找「日常」
        target = find(left_lines, "日常") or find(right_lines, "日常")
        if not target:
            log("\n✘ 两侧栏都没读到「日常」标签")
            return
        # 图标在标签上方约 38px
        icon_x, icon_y = target["x"], target["y"] - 38
        log(f"\n找到「{target['text'][:12]}」→ 点图标 ({icon_x:.0f},{icon_y:.0f})")
        b.click_at(icon_x, icon_y)
        time.sleep(2.5)
        s2 = shot("daily-open")
        log(f"点击后亮度={ocr_mod.brightness(s2)}")
        lines = ctx.ocr_lines_of(s2)
        log(f"面板 OCR {len(lines)} 行：")
        for l in lines[:30]:
            print(f"   ({l['x']:4.0f},{l['y']:3.0f}) {l['text'][:26]}")
    finally:
        runner.close()


if __name__ == "__main__":
    main()
