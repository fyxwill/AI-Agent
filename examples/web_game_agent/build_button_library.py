#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build_button_library.py —— 主城按钮库构建器

思路（从踩过的坑来）：
    手工标坐标会点错；截图 hash 判断会被动画干扰。所以：
    1. 先跑到主城、清掉弹窗，存一张"干净底图"
    2. 沿左右侧边栏按网格逐点点击
    3. 用**亮度突变**判断是否弹出了面板（弹窗会盖一层暗色遮罩）
    4. 弹出了 → 从底图裁下这块图标存成模板，用 OCR 读面板标题命名
    5. 关掉面板，继续下一个点

产物：
    templates/main_city/<标题>.png   按钮图标模板
    templates/main_city/library.json {标题: {x, y, template}}
    outputs/library-*/index.md       清单
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import matcher  # noqa: E402
from game_agent import GameContext, Runner, load_profile  # noqa: E402

TPL_DIR = HERE / "templates" / "main_city"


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
    ap.add_argument("--step", type=int, default=55)
    ap.add_argument("--x-list", default="100,1200")
    ap.add_argument("--icon-size", type=int, default=76)
    args = ap.parse_args()

    prof = load_profile(args.profile)
    out = HERE / "outputs" / time.strftime("library-%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    TPL_DIR.mkdir(parents=True, exist_ok=True)
    log(f"按钮库构建开始 → {out}")

    runner = Runner(prof, headless=False, port=args.port, real=False)
    library: dict[str, dict] = {}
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
        w, h = b.viewport()

        def shot(name="probe") -> str:
            return b.screenshot(out / f"{name}.png")

        import ocr as _ocr

        def bright(path=None) -> float | None:
            return _ocr.brightness(path or shot())

        # ---- 1. 清弹窗，取干净底图 ----
        log("清弹窗…")
        for _ in range(4):
            lines = ctx.ocr_lines_of(shot("m"))
            ln = find(lines, "×") or find(lines, "使用") or find(lines, "关闭") or find(lines, "确定")
            if not ln:
                break
            tx = ln["x"] + (ln["w"] - 6 if ("×" in ln["text"] or ln["text"].rstrip().endswith("x")) else ln["w"] / 2)
            b.click_at(tx, ln["y"] + ln["h"] / 2)
            time.sleep(1.5)

        base_shot = shot("main_city_clean")
        base_b = bright(base_shot)
        log(f"干净底图亮度={base_b}")

        def close_panel() -> str:
            lines = ctx.ocr_lines_of(shot("close"))
            for word in ("返回", "关闭", "×", "确定", "点击返回"):
                ln = find(lines, word)
                if ln:
                    b.click_at(ln["x"] + ln["w"] / 2, ln["y"] + ln["h"] / 2)
                    time.sleep(1.2)
                    return f"点「{word}」"
            b.press_key("Escape")
            time.sleep(1.2)
            return "Esc"

        # ---- 2. 网格扫描 ----
        xs = [int(v) for v in args.x_list.split(",")]
        ys = list(range(int(h * 0.10), int(h * 0.80), args.step))
        log(f"扫描 {len(xs)}×{len(ys)} = {len(xs)*len(ys)} 个点")
        i = 0
        for x in xs:
            for y in ys:
                i += 1
                b.click_at(x, y)
                time.sleep(1.5)
                nb = bright()
                if nb is None or base_b is None or abs(nb - base_b) < 18:
                    continue                      # 没变化 → 不是按钮
                # 有面板
                lines = ctx.ocr_lines_of(shot(f"panel_{i:02d}"))
                title = ""
                top = [l for l in lines if l["y"] < h * 0.30]
                if top:
                    title = max(top, key=lambda l: len(l["text"]))["text"][:16]
                title = "".join(ch for ch in title if ch not in '\\/:*?"<>|') or f"未命名{i:02d}"
                # 从干净底图裁图标模板
                half = args.icon_size // 2
                tpl_name = f"{title}.png"
                n = 1
                while (TPL_DIR / tpl_name).exists():
                    n += 1
                    tpl_name = f"{title}_{n}.png"
                matcher.capture_region(base_shot, max(0, x - half), max(0, y - half),
                                       args.icon_size, args.icon_size, TPL_DIR / tpl_name)
                library[Path(tpl_name).stem] = {"x": x, "y": y, "template": f"main_city/{tpl_name}",
                                                "title": title}
                log(f"  [{i}] ({x},{y}) ✔ 面板「{title}」→ {tpl_name}")
                how = close_panel()
                log(f"       关闭：{how}")
                time.sleep(0.8)

        # ---- 3. 输出 ----
        (TPL_DIR / "library.json").write_text(json.dumps(library, ensure_ascii=False, indent=2), encoding="utf-8")
        md = ["# 主城按钮库", "", f"共 {len(library)} 个按钮", "",
              "| 名称 | 坐标 | 模板 |", "| --- | --- | --- |"]
        for k, v in library.items():
            md.append(f"| {k} | ({v['x']},{v['y']}) | `{v['template']}` |")
        (out / "index.md").write_text("\n".join(md), encoding="utf-8")

        log(f"\n完成：{len(library)} 个按钮")
        for k, v in library.items():
            log(f"  {k:<14} ({v['x']},{v['y']})")
        log(f"清单：{out / 'index.md'}")
    finally:
        runner.close()


if __name__ == "__main__":
    main()
