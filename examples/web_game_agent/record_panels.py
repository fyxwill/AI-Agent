#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
record_panels.py —— 主城面板录制器

流程：先跑状态机进主城 → 逐个点开面板（签到/邮件/日常/福利…）
     → 每个面板截图 + OCR → 关掉 → 记录 → 输出清单

产物：outputs/panels-时间戳/
        index.md            面板清单
        panel-NN-xxx/shot.png   面板截图
        panel-NN-xxx/ocr.json   OCR 文字和坐标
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
from flow import Flow                                     # noqa: E402

# 想探索的面板关键词（按优先级）
CANDIDATES = ["签到", "邮件", "日常", "任务", "福利", "活动", "领取", "商城", "背包", "斗魂场"]
CLOSE_WORDS = ["关闭", "返回", "点击返回", "×", "确定", "取消"]


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def find(lines: list[dict], word: str) -> dict | None:
    n = lambda s: (s or "").replace(" ", "")
    w = n(word)
    return next((l for l in lines if w in n(l.get("text", ""))), None)


def click_line(b, line: dict) -> None:
    b.click_at(line["x"] + line["w"] / 2, line["y"] + line["h"] / 2)


def close_panel(b, out_dir: Path, tag: str) -> str:
    """关掉当前面板：先找关闭类文字，找不到就按 Esc。"""
    shot = b.screenshot(out_dir / f"close-{tag}.png")
    lines = b._ocr(shot)
    for w in CLOSE_WORDS:
        ln = find(lines, w)
        if ln:
            click_line(b, ln)
            time.sleep(1.0)
            return f"点「{w}」"
    b.press_key("Escape")
    time.sleep(1.0)
    return "按 Esc"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="profiles/7li.json")
    ap.add_argument("--account", default=os.environ.get("WGB_ACCOUNT", ""))
    ap.add_argument("--password", default=os.environ.get("WGB_PASSWORD", ""))
    ap.add_argument("--panels", type=int, default=6)
    ap.add_argument("--port", type=int, default=9333)
    args = ap.parse_args()

    prof = load_profile(args.profile)
    out_dir = HERE / "outputs" / time.strftime("panels-%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)
    log(f"面板录制开始 → {out_dir}")

    runner = Runner(prof, headless=False, port=args.port, real=False)
    try:
        runner.open()
        log("先跑状态机进主城…")
        res = runner.run_flow(target="main_city", max_loops=25,
                              account=args.account, password=args.password)
        if not res.get("ok"):
            log(f"✘ 没进主城：{res.get('state')} {res.get('reason','')}")
            return
        log(f"✔ 已进主城（{res.get('elapsed')}s）")

        # 给浏览器加一个便捷 OCR（复用 GameContext 的能力）
        ctx = GameContext(runner.browser, runner.tools, prof, runner.run_dir, verbose=False)

        def ocr_now() -> list[dict]:
            shot = runner.browser.screenshot(out_dir / f"scan-{int(time.time()*1000)}.png")
            return ctx.ocr_lines_of(shot)

        runner.browser._ocr = lambda shot: ctx.ocr_lines_of(shot)

        # 主城先关掉可能挡路的弹窗
        for _ in range(3):
            lines = ocr_now()
            popup = None
            for w in ("使用", "领取", "×", "关闭"):
                popup = find(lines, w)
                if popup:
                    break
            if not popup:
                break
            log(f"关弹窗：点「{popup['text'][:10]}」")
            click_line(runner.browser, popup)
            time.sleep(1.5)

        base = ocr_now()
        log(f"主城 OCR {len(base)} 行：{[l['text'][:10] for l in base[:8]]}")

        panels: list[dict] = []
        seen_sig: set[str] = set()
        for word in CANDIDATES:
            if len(panels) >= args.panels:
                break
            target = find(base, word)
            if not target:
                log(f"跳过「{word}」：主城画面上没找到")
                continue
            log(f"--- 点「{target['text'][:12]}」（找的是「{word}」）")
            click_line(runner.browser, target)
            time.sleep(3.0)

            shot = runner.browser.screenshot(out_dir / f"panel-{len(panels)+1:02d}-{word}.png")
            lines = ctx.ocr_lines_of(shot)
            sig = hashlib.md5(("".join(l["text"] for l in lines)).encode("utf-8", "ignore")).hexdigest()[:8]
            if sig in seen_sig:
                log("    和之前的面板一样，跳过记录")
            else:
                seen_sig.add(sig)
                idx = len(panels) + 1
                d = out_dir / f"panel-{idx:02d}-{word}"
                d.mkdir(exist_ok=True)
                (d / "shot.png").write_bytes(Path(shot).read_bytes())
                (d / "ocr.json").write_text(json.dumps(lines, ensure_ascii=False, indent=2), encoding="utf-8")
                panels.append({"idx": idx, "word": word, "texts": [l["text"] for l in lines][:15],
                               "shot": str(d / "shot.png"), "close": ""})
                log(f"    [新面板 #{idx}] OCR {len(lines)} 行：{[l['text'][:12] for l in lines[:6]]}")

            how = close_panel(runner.browser, out_dir, f"{len(panels):02d}")
            if panels:
                panels[-1]["close"] = how
            log(f"    关闭：{how}")
            time.sleep(1.5)
            base = ocr_now()

        # 写清单
        md = ["# 主城面板录制清单", "", f"共 {len(panels)} 个面板", "",
              "| # | 触发词 | OCR 前几行 | 关闭方式 | 截图 |", "| --- | --- | --- | --- | --- |"]
        for p in panels:
            texts = " / ".join(t[:16] for t in p["texts"][:4]) or "（无文字）"
            md.append(f"| {p['idx']} | {p['word']} | {texts} | {p['close']} | `{Path(p['shot']).parent.name}/shot.png` |")
        (out_dir / "index.md").write_text("\n".join(md), encoding="utf-8")

        log(f"\n录制完成：{len(panels)} 个面板")
        log(f"清单：{out_dir / 'index.md'}")
        for p in panels:
            log(f"  #{p['idx']} {p['word']:<6} 关闭={p['close']:<10} 首行={(p['texts'][0] if p['texts'] else '无')[:30]}")
    finally:
        runner.close()


if __name__ == "__main__":
    main()
