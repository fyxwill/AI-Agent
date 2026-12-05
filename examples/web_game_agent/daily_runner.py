#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
daily_runner.py —— 日常任务执行器（领取 / 前往 / 钻石保护）

流程：
    进主城 → 清弹窗 → 打开日常面板 → 循环处理面板里的按钮 → 收尾

安全规则（用户明确要求）：
    **任何出现「钻石」的确认框，一律点「取消」**，绝不消耗钻石。

用法：
    python daily_runner.py [--panel-x 100] [--panel-y 235]
"""
from __future__ import annotations

import argparse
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
DIAMOND_WORDS = ("钻石", "充值", "元宝购买")


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def find(lines, w):
    n = lambda s: (s or "").replace(" ", "")
    return next((l for l in lines if n(w) in n(l.get("text", ""))), None)


def find_all_lines(lines, w):
    n = lambda s: (s or "").replace(" ", "")
    return [l for l in lines if n(w) in n(l.get("text", ""))]


class DailyBot:
    def __init__(self, prof, panel_xy=(100, 235)):
        self.prof = prof
        self.panel_xy = panel_xy
        self.runner = Runner(prof, headless=False, port=9333, real=False)
        self.out = self.runner.run_dir
        self.b = None
        self.ctx = None
        self.diamond_blocked = 0

    # ---------- 基础操作 ----------
    def shot(self, nm="s"):
        return self.b.screenshot(self.out / f"{nm}.png")

    def bright(self):
        return ocr_mod.brightness(self.shot("b"))

    def lines(self, nm="ocr"):
        return self.ctx.ocr_lines_of(self.shot(nm))

    def click(self, ln, dy=0):
        self.b.click_at(ln["x"] + ln["w"] / 2, ln["y"] + ln["h"] / 2 + dy)

    # ---------- 钻石保护 ----------
    def diamond_guard(self) -> bool:
        for _ in range(3):
            lines = self.lines("guard")
            if not any(w in "".join(l["text"] for l in lines) for w in DIAMOND_WORDS):
                return False
            cancel = find(lines, "取消") or find(lines, "关闭") or find(lines, "不再提示")
            if cancel:
                log("  ⚠ 检测到钻石/充值 → 点「取消」")
                self.click(cancel)
            else:
                log("  ⚠ 检测到钻石/充值但没有取消按钮 → Esc")
                self.b.press_key("Escape")
            self.diamond_blocked += 1
            time.sleep(1.2)
        return True

    def safe_click(self, ln) -> None:
        """点之前先确认不是钻石类按钮。"""
        if any(w in (ln.get("text") or "") for w in DIAMOND_WORDS):
            log(f"  ⚠ 按钮「{ln['text'][:10]}」是钻石/充值类，跳过")
            return
        self.click(ln)
        time.sleep(1.6)
        self.diamond_guard()

    # ---------- 弹窗 ----------
    def clear_popups(self, rounds=6) -> bool:
        for _ in range(rounds):
            s = self.shot("c")
            if (ocr_mod.brightness(s) or 0) >= CLEAN:
                return True
            p = matcher.find_template(s, POPUP_TPL, threshold=0.75)
            if p["ok"]:
                self.b.click_at(p["x"], p["y"])
                log(f"  关弹窗 @({p['x']},{p['y']}) {p['score']:.2f}")
            else:
                self.b.press_key("Escape")
            time.sleep(1.0)
        return (ocr_mod.brightness(self.shot("c")) or 0) >= CLEAN

    # ---------- 面板 ----------
    def open_daily(self) -> bool:
        if not self.clear_popups():
            log("  弹窗清不掉")
            return False
        x, y = self.panel_xy
        log(f"点日常入口 ({x},{y})")
        self.b.click_at(x, y)
        time.sleep(2.2)
        return (self.bright() or 0) < CLEAN or True   # 面板打开后亮度会变，不强求

    def close_panel(self) -> str:
        lines = self.lines("close")
        for w in ("返回", "关闭", "×", "确定"):
            ln = find(lines, w)
            if ln:
                self.click(ln)
                time.sleep(1.2)
                return f"点「{w}」"
        self.b.press_key("Escape")
        time.sleep(1.2)
        return "Esc"

    def handle_daily(self, max_actions=12) -> dict:
        """处理日常面板：领取能领的，前往能做的；遇到钻石一律取消。"""
        actions = []
        for i in range(max_actions):
            self.diamond_guard()
            lines = self.lines(f"d{i}")
            text = "".join(l["text"] for l in lines)
            log(f"  [{i+1}] 面板 {len(lines)} 行：{text[:80]}")

            # 领取（可能多个）
            claims = find_all_lines(lines, "领取")
            if claims:
                ln = claims[0]
                log(f"    领取 @({ln['x']:.0f},{ln['y']:.0f})")
                self.safe_click(ln)
                actions.append(("领取", ln["text"][:12]))
                continue

            # 前往：点完会跳去战斗/副本，做完要回来
            go = find(lines, "前往")
            if go:
                log(f"    前往 @({go['x']:.0f},{go['y']:.0f})")
                self.safe_click(go)
                time.sleep(3.0)
                self.diamond_guard()
                # 战斗中可能需要点「自动」「开始」
                for w in ("开始挑战", "开始", "自动战斗", "确定"):
                    l2 = self.lines("fight")
                    ln2 = find(l2, w)
                    if ln2:
                        log(f"    战斗操作：{w}")
                        self.safe_click(ln2)
                        time.sleep(2.0)
                actions.append(("前往", go["text"][:12]))
                time.sleep(3.0)
                self.close_panel()
                self.open_daily()
                continue

            log("    面板里没有「领取/前往」了，结束")
            break
        return {"actions": actions, "diamond_blocked": self.diamond_blocked}

    # ---------- 主流程 ----------
    def run(self) -> dict:
        self.runner.open()
        res = self.runner.run_flow(target="main_city", max_loops=25,
                                   account="ba21g959", password="a1234567")
        log(f"状态机：{res.get('state')} ok={res.get('ok')} {res.get('elapsed')}s")
        self.b = self.runner.browser
        self.ctx = GameContext(self.b, self.runner.tools, self.prof, self.out, verbose=False)

        if not self.open_daily():
            return {"ok": False, "reason": "打不开日常面板"}
        panel = self.lines("daily-panel")
        log(f"日常面板 OCR {len(panel)} 行：")
        for l in panel[:40]:
            print(f"   ({l['x']:4.0f},{l['y']:3.0f}) {l['text'][:26]}")

        result = self.handle_daily()
        log(f"处理完成：{result}")
        return {"ok": True, "panel_lines": len(panel), **result}

    def close(self):
        self.runner.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--panel-x", type=int, default=100)
    ap.add_argument("--panel-y", type=int, default=235)
    args = ap.parse_args()
    prof = load_profile("profiles/7li.json")
    bot = DailyBot(prof, (args.panel_x, args.panel_y))
    try:
        print(bot.run())
    finally:
        bot.close()


if __name__ == "__main__":
    main()
