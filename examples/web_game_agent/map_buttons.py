#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
map_buttons.py —— 主城按钮自动测绘

思路：手工标坐标不靠谱（点歪了会开错面板）。改成**自动探测**：
    沿左右侧边栏按网格逐点点击 → 画面变了说明点到了按钮
    → OCR 顶部区域读出面板标题 → 记录坐标+标题+截图 → 关掉 → 下一个点

产物：outputs/map-时间戳/
        map.json    {"坐标": 面板标题}
        index.md    清单
        shot-NNN.png 每个按钮打开的面板截图

用法：
    python map_buttons.py --account 账号 --password 密码 [--step 45]
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from game_agent import GameContext, Runner, load_profile  # noqa: E402


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def find(lines, word):
    n = lambda s: (s or "").replace(" ", "")
    w = n(word)
    return next((l for l in lines if w in n(l.get("text", ""))), None)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="profiles/7li.json")
    ap.add_argument("--account", default=os.environ.get("WGB_ACCOUNT", ""))
    ap.add_argument("--password", default=os.environ.get("WGB_PASSWORD", ""))
    ap.add_argument("--port", type=int, default=9333)
    ap.add_argument("--step", type=int, default=45, help="纵向扫描步长")
    ap.add_argument("--x-list", default="100,1200", help="扫描的横坐标")
    args = ap.parse_args()

    prof = load_profile(args.profile)
    out = HERE / "outputs" / time.strftime("map-%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    log(f"按钮测绘开始 → {out}")

    runner = Runner(prof, headless=False, port=args.port, real=False)
    found: list[dict] = []
    try:
        runner.open()
        res = runner.run_flow(target="main_city", max_loops=25,
                              account=args.account, password=args.password)
        if not res.get("ok"):
            log(f"✘ 没进主城：{res.get('state')}")
            return
        log(f"✔ 主城（{res.get('elapsed')}s）")

        b = runner.browser
        ctx = GameContext(b, runner.tools, prof, runner.run_dir, verbose=False)
        b._ocr = lambda shot: ctx.ocr_lines_of(shot)

        def ocr_of(shot_path):
            return ctx.ocr_lines_of(shot_path)

        def close_panel() -> str:
            shot = b.screenshot(out / "_close.png")
            lines = ocr_of(shot)
            for w in ("返回", "关闭", "×", "确定", "点击返回"):
                ln = find(lines, w)
                if ln:
                    b.click_at(ln["x"] + ln["w"] / 2, ln["y"] + ln["h"] / 2)
                    time.sleep(1.0)
                    return f"点「{w}」"
            b.press_key("Escape")
            time.sleep(1.0)
            return "Esc"

        # 先清弹窗
        for _ in range(3):
            shot = b.screenshot(out / "_modal.png")
            lines = ocr_of(shot)
            ln = find(lines, "使用") or find(lines, "×") or find(lines, "关闭")
            if not ln:
                break
            log(f"清弹窗：点「{ln['text'][:10]}」")
            b.click_at(ln["x"] + ln["w"] / 2, ln["y"] + ln["h"] / 2)
            time.sleep(1.5)

        import ocr as ocr_mod
        w, h = b.viewport()

        def bright():
            shot = b.screenshot(out / "_probe.png")
            return ocr_mod.brightness(shot)

        base_b = bright()
        log(f"基准亮度={base_b} 视口={w}x{h}（弹窗会压暗画面，亮度突变 > 25 视为打开面板）")

        xs = [int(v) for v in args.x_list.split(",")]
        ys = list(range(int(h * 0.10), int(h * 0.82), args.step))
        total = len(xs) * len(ys)
        i = 0
        for x in xs:
            for y in ys:
                i += 1
                log(f"[{i}/{total}] 尝试 ({x},{y})")
                b.click_at(x, y)
                time.sleep(1.4)
                nb = bright()
                if nb is None or base_b is None or abs(nb - base_b) < 25:
                    continue
                # 画面变了 → 有面板
                shot = b.screenshot(out / f"shot-{len(found)+1:03d}-{x}-{y}.png")
                lines = ocr_of(shot)
                title = ""
                top = [l for l in lines if l["y"] < h * 0.25]
                if top:
                    title = max(top, key=lambda l: len(l["text"]))["text"][:24]
                found.append({"x": x, "y": y, "title": title,
                              "texts": [l["text"] for l in lines[:6]],
                              "shot": str(Path(shot).name)})
                log(f"    ✔ 面板标题：「{title}」")
                how = close_panel()
                log(f"    {how}")
                time.sleep(1.2)
                base_b = bright()

        # 输出
        mp = {f"{f['x']},{f['y']}": f["title"] for f in found}
        (out / "map.json").write_text(json.dumps(mp, ensure_ascii=False, indent=2), encoding="utf-8")
        md = ["# 主城按钮测绘", "", f"共发现 {len(found)} 个可点按钮", "",
              "| 坐标 | 面板标题 | 截图 |", "| --- | --- | --- |"]
        for f in found:
            md.append(f"| ({f['x']},{f['y']}) | {f['title'] or '（标题未识别）'} | `{f['shot']}` |")
        (out / "index.md").write_text("\n".join(md), encoding="utf-8")
        log(f"\n完成：{len(found)} 个按钮")
        for f in found:
            log(f"  ({f['x']},{f['y']})  {f['title']}")
    finally:
        runner.close()


if __name__ == "__main__":
    main()
