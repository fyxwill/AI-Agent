#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""measure_load.py —— 分阶段测量页面加载/响应耗时（用于优化分析）

阶段：
    1. 启动 Chrome → 导航到游戏页
    2. 等待页面 DOM 可执行 JS（eval 1+1）
    3. 登录（若是登录页）
    4. 等待渲染器可响应输入（连续 2 次探测成功）
    5. 跳过绑定
    6. 进入游戏 → 主城
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from game_agent import GameContext, Runner, load_profile  # noqa: E402


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def main():
    prof = load_profile("profiles/7li.json")
    t0 = time.time()
    marks: list[tuple[str, float]] = []

    def mark(name):
        marks.append((name, time.time() - t0))
        log(f"  ⏱ {name}: {time.time() - t0:.1f}s")

    runner = Runner(prof, headless=False, port=9333, real=False, attach=False)
    try:
        mark("Chrome 启动 + 导航完成")
        b = runner.browser
        ctx = GameContext(b, runner.tools, prof, runner.run_dir, verbose=False)

        # 等 DOM 可执行
        deadline = time.time() + 180
        ok = False
        while time.time() < deadline:
            try:
                if ctx.eval_js("1+1", timeout=4) == 2:
                    ok = True
                    break
            except Exception:
                pass
            time.sleep(2)
        mark(f"DOM 可执行 JS（{ok}）")

        # 登录
        dom = ctx.dom_text() or ""
        if "登录密码" in dom:
            t = time.time()
            runner.run_flow(target="bind_phone", max_loops=4,
                            account="ba21g959", password="a1234567")
            mark(f"登录流程（{time.time()-t:.1f}s）")
        else:
            mark("已登录（免登录）")

        # 等渲染器可响应输入
        t = time.time()
        streak = 0
        while time.time() - t < 180:
            try:
                if ctx.eval_js("1+1", timeout=4) == 2:
                    streak += 1
                    if streak >= 3:
                        break
                else:
                    streak = 0
            except Exception:
                streak = 0
            time.sleep(1.5)
        mark(f"渲染器可响应（等待 {time.time()-t:.1f}s）")

        # 触摸模拟 + 一次输入耗时
        t = time.time()
        try:
            b.session.send("Emulation.setTouchEmulationEnabled", timeout=8, enabled=True, maxTouchPoints=1)
            b.session.send("Input.dispatchTouchEvent", timeout=8, type="touchStart",
                           touchPoints=[{"x": 600, "y": 400, "id": 1}])
            b.session.send("Input.dispatchTouchEvent", timeout=8, type="touchEnd", touchPoints=[])
        except Exception as e:
            log(f"  输入测试异常：{type(e).__name__}")
        mark(f"一次触摸输入耗时 {time.time()-t:.2f}s")

        # 截图耗时
        t = time.time()
        try:
            b.screenshot(runner.run_dir / "measure.png")
        except Exception as e:
            log(f"  截图异常：{type(e).__name__}")
        mark(f"一次截图耗时 {time.time()-t:.2f}s")
    finally:
        runner.close(keep_alive=True)

    log("\n=== 阶段汇总 ===")
    prev = 0.0
    for name, v in marks:
        log(f"  {v - prev:7.1f}s  {name}")
        prev = v
    log(f"  {'-'*30}")
    log(f"  {marks[-1][1]:7.1f}s  合计")


if __name__ == "__main__":
    main()
