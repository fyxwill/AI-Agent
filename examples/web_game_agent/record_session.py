#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
record_session.py —— 录屏式页面采集（人手动玩一遍，机器记录）

为什么需要它：
    「前往」类任务的子界面各有差异（走路→挑战→确定→战斗→结算→确认→退出），
    靠机器盲试一轮要 3~5 分钟且经常点错；人手动做一遍只要 1~2 分钟，
    而且每一步都留下了截图 + OCR，可以直接反推成状态机。

用法：
    1. 先启动/附着到游戏（本脚本会自动附着已开的 Chrome）
    2. 运行：python record_session.py --minutes 6 --interval 1.2
    3. 这期间你在游戏窗口里**手动完成一遍日常**（去日常面板、点前往、打副本、领奖）
    4. 结束后脚本会输出 frames 目录和一份 index.md（每帧的 OCR 摘要）

产物：
    outputs/rec-时间戳/frame-XXXX.png   每帧截图
    outputs/rec-时间戳/index.md         帧序列 + OCR 摘要，便于反推状态机
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import ocr as ocr_mod  # noqa: E402
from game_agent import GameContext, Runner, load_profile  # noqa: E402


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--minutes", type=float, default=6.0)
    ap.add_argument("--interval", type=float, default=1.2)
    ap.add_argument("--port", type=int, default=9333)
    args = ap.parse_args()

    prof = load_profile("profiles/7li.json")
    out = HERE / "outputs" / time.strftime("rec-%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    log(f"录制目录：{out}")
    log(f"开始录制 {args.minutes} 分钟，每 {args.interval}s 一帧。请现在手动操作游戏。")

    runner = Runner(prof, headless=False, port=args.port, real=False)
    frames: list[dict] = []
    try:
        # 附着已有会话；如果是新启动的，脚本不导航（避免打断用户）
        b = runner.browser
        ctx = GameContext(b, runner.tools, prof, out, verbose=False)
        deadline = time.time() + args.minutes * 60
        i = 0
        last_sig = ""
        while time.time() < deadline:
            i += 1
            try:
                path = b.screenshot(out / f"frame-{i:04d}.png")
                br = ocr_mod.brightness(path)
                lines = ctx.ocr_lines_of(path)
                sig = "".join(l["text"] for l in lines)[:60]
                changed = sig != last_sig
                last_sig = sig
                frames.append({"i": i, "path": path, "brightness": br,
                               "text": [l["text"] for l in lines][:12], "changed": changed})
                if changed:
                    log(f"  #{i:04d} 亮度={br} | {sig[:50]}")
            except Exception as e:  # noqa: BLE001
                log(f"  #{i:04d} 截图失败：{type(e).__name__}")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        log("手动中断录制")
    finally:
        runner.close(keep_alive=True)

    # 索引
    md = ["# 录制索引", "", f"共 {len(frames)} 帧", "",
          "| 帧 | 截图 | 亮度 | 画面文字摘要 | 有变化 |", "| --- | --- | --- | --- | --- |"]
    for f in frames:
        md.append(f"| {f['i']} | `{Path(f['path']).name}` | {f['brightness']} | "
                  f"{' / '.join(t for t in f['text'] if t)[:80]} | {'✓' if f['changed'] else ''} |")
    (out / "index.md").write_text("\n".join(md), encoding="utf-8")
    changed = sum(1 for f in frames if f["changed"])
    log(f"录制完成：{len(frames)} 帧，其中 {changed} 帧画面有变化")
    log(f"索引：{out / 'index.md'}")


if __name__ == "__main__":
    main()
