#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_buttons.py —— 实测按钮库：找图 → 点它 → 看面板是否打开 → 关掉"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import matcher  # noqa: E402
import ocr as ocr_mod  # noqa: E402
from game_agent import GameContext, Runner, load_profile  # noqa: E402


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def find(lines, w):
    n = lambda s: (s or "").replace(" ", "")
    return next((l for l in lines if n(w) in n(l.get("text", ""))), None)


def main():
    prof = load_profile("profiles/7li.json")
    tpl_dir = HERE / str(prof.get("template_dir", "templates"))
    lib = json.loads((tpl_dir / "main_city" / "library.json").read_text(encoding="utf-8-sig"))
    log(f"按钮库 {len(lib)} 个：{list(lib)}")

    runner = Runner(prof, headless=False, port=9333, real=False)
    out = runner.run_dir
    try:
        runner.open()
        res = runner.run_flow(target="main_city", max_loops=25,
                              account="ba21g959", password="a1234567")
        log(f"到主城 ok={res.get('ok')} 用时={res.get('elapsed')}s")
        b = runner.browser
        ctx = GameContext(b, runner.tools, prof, out, verbose=False)

        def shot(name):
            return b.screenshot(out / f"{name}.png")

        base = ocr_mod.brightness(shot("btn-base"))
        log(f"主城基准亮度={base}")

        for name in ("背包", "武魂", "更多"):
            item = lib.get(name)
            if not item:
                continue
            tpl = tpl_dir / item["template"]
            s = shot(f"btn-{name}-before")
            r = matcher.find_template(s, tpl, threshold=float(prof.get("template_threshold", 0.85)))
            log(f"[{name}] 找图 score={r['score']:.3f} @({r['x']},{r['y']}) 期望({item['x']},{item['y']})")
            if not r["ok"]:
                log("    没找到，跳过")
                continue
            b.click_at(r["x"], r["y"])
            time.sleep(2.0)
            s2 = shot(f"btn-{name}-after")
            nb = ocr_mod.brightness(s2)
            opened = nb is not None and base is not None and abs(nb - base) > 18
            log(f"    点击后亮度={nb} → {'面板已打开 ✓' if opened else '画面无变化 ✗'}")
            if opened:
                lines = ctx.ocr_lines_of(s2)
                top = [l for l in lines if l["y"] < 300]
                title = max(top, key=lambda l: len(l["text"]))["text"][:20] if top else "（无标题）"
                log(f"    面板标题：{title}")
                for w in ("返回", "关闭", "×", "确定"):
                    ln = find(lines, w)
                    if ln:
                        b.click_at(ln["x"] + ln["w"] / 2, ln["y"] + ln["h"] / 2)
                        log(f"    关闭：点「{w}」")
                        break
                else:
                    b.press_key("Escape")
                    log("    关闭：Esc")
                time.sleep(1.2)
    finally:
        runner.close()


if __name__ == "__main__":
    main()
