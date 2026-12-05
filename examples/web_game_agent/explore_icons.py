#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""explore_icons.py —— 一次性扫描主城所有候选图标，记录每个打开什么面板"""
from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import matcher  # noqa: E402
import ocr as ocr_mod  # noqa: E402
from game_agent import GameContext, Runner, load_profile  # noqa: E402

POPUP_TPL = HERE / "templates" / "popup_close.png"
CLEAN = 90

CANDIDATES = [
    ("左栏1", 100, 95), ("左栏3", 100, 235), ("左栏4", 100, 300),
    ("右栏1", 1200, 60), ("右栏2", 1200, 105), ("右栏3", 1200, 150),
    ("右栏4", 1200, 195), ("右栏5", 1200, 240), ("右栏6", 1200, 285),
    ("右栏7", 1200, 330), ("右栏8", 1200, 375), ("右栏9", 1200, 420),
    ("右下1", 1150, 520), ("右下2", 1215, 560),
]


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
        log(f"主城 {res.get('ok')} {res.get('elapsed')}s")
        b = runner.browser
        ctx = GameContext(b, runner.tools, prof, out, verbose=False)

        def shot(nm="s"):
            return b.screenshot(out / f"{nm}.png")

        def bright():
            return ocr_mod.brightness(shot("b"))

        def find_popup(shot_path):
            try:
                return matcher.find_template(shot_path, POPUP_TPL, threshold=0.75)
            except Exception:
                return None

        def clear(rounds=4):
            for _ in range(rounds):
                s = shot("c")
                if (bright() or 0) >= CLEAN:
                    return True
                p = find_popup(s)
                if p and p["ok"]:
                    b.click_at(p["x"], p["y"])
                    log(f"    关弹窗 @({p['x']},{p['y']}) score={p['score']:.2f}")
                else:
                    b.press_key("Escape")
                time.sleep(1.0)
            return (bright() or 0) >= CLEAN

        def close_panel():
            lines = ctx.ocr_lines_of(shot("cl"))
            for w in ("返回", "关闭", "×", "确定", "点击返回"):
                ln = find(lines, w)
                if ln:
                    b.click_at(ln["x"] + ln["w"] / 2, ln["y"] + ln["h"] / 2)
                    time.sleep(1.0)
                    return f"点「{w}」"
            b.press_key("Escape")
            time.sleep(1.0)
            return "Esc"

        results = []
        for name, x, y in CANDIDATES:
            if not clear():
                log(f"[{name}] 弹窗清不掉，跳过")
                continue
            base = bright()
            b.click_at(x, y)
            time.sleep(1.6)
            s = shot(f"icon-{name}")
            nb = bright()
            opened = nb is not None and base is not None and abs(nb - base) > 15
            lines = ctx.ocr_lines_of(s)
            top = [l for l in lines if l["y"] < 320]
            title = max(top, key=lambda l: len(l["text"]))["text"][:18] if top else "（无文字）"
            results.append((name, x, y, opened, round(nb or 0, 1), title))
            log(f"[{name}] ({x},{y}) 亮度 {base:.0f}→{nb:.0f} {'面板✓' if opened else '无变化'} 标题「{title}」")
            if opened:
                log(f"    关闭：{close_panel()}")
            time.sleep(0.6)

        log("\n=== 汇总 ===")
        for r in results:
            log(f"  {r[0]:<5} ({r[1]},{r[2]}) {'✓' if r[3] else ' '} 亮度{r[4]} 「{r[5]}」")
    finally:
        runner.close()


if __name__ == "__main__":
    main()
