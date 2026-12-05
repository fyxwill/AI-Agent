#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
explore_go.py —— 探查「前往」子流程（先只做第一个）

流程假设（来自用户）：
    点「前往」→ 出现挑战类按钮 → 点它 → 进入副本 → 右上角有「退出」→ 直接退出即可完成
    魂兽森林需要先点开下拉，再上下翻找「挑战」

本脚本只做「观察 + 记录」：每点一步就截图 + OCR，输出可读的步骤轨迹，
方便下一步把这些步骤编码成固定流程。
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

TITLE_TPL = HERE / "templates" / "daily_panel_title.png"
DAILY_ICON = HERE / "templates" / "main_city" / "日常.png"
DIAMOND = ("钻石", "充值", "元宝购买")
CHALLENGE = ("挑战", "开始挑战", "出战", "扫荡", "开始", "进入")
EXIT = ("退出", "离开", "返回")


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def find(lines, w):
    n = lambda s: (s or "").replace(" ", "")
    return next((l for l in lines if n(w) in n(l.get("text", ""))), None)


def find_all(lines, w):
    n = lambda s: (s or "").replace(" ", "")
    return [l for l in lines if n(w) in n(l.get("text", ""))]


class Explorer:
    def __init__(self):
        self.prof = load_profile("profiles/7li.json")
        self.runner = Runner(self.prof, headless=False, port=9333, real=False)
        self.out = self.runner.run_dir
        self.b = None
        self.ctx = None
        self.step = 0

    def shot(self, nm=None):
        self.step += 1
        return self.b.screenshot(self.out / f"step{self.step:02d}-{nm or 'x'}.png")

    def ocr(self, nm=None, zoom=1.8):
        return ocr_mod.ocr(self.shot(nm), zoom=zoom, psm=11, use_cache=False).get("lines", [])

    def click(self, ln):
        self.b.click_at(ln["x"] + ln["w"] / 2, ln["y"] + ln["h"] / 2)

    def dump(self, tag, lines, limit=24):
        log(f"--- {tag}（{len(lines)} 行）")
        for l in lines[:limit]:
            print(f"     ({l['x']:4.0f},{l['y']:3.0f}) {l['text'][:30]}")

    def panel_open(self):
        try:
            if matcher.find_template(self.shot("chk"), TITLE_TPL, threshold=0.85)["ok"]:
                return True
        except Exception:
            pass
        lines = self.ocr("chk2")
        text = "".join(l["text"] for l in lines)
        return any(k in text for k in ("每日必做", "活跃度", "学院试炼"))

    def drain(self, rounds=15) -> bool:
        quiet = 0
        for i in range(rounds):
            lines = self.ocr(f"drain{i}", zoom=1.6)
            text = "".join(l["text"] for l in lines)
            if any(k in text for k in ("使用", "点击返回", "选择宝箱", "宝箱")):
                ln = find(lines, "使用") or find(lines, "点击返回")
                if ln:
                    log(f"[排空] 点「{ln['text'][:8]}」")
                    self.click(ln)
                    quiet = 0
                    time.sleep(1.6)
                    continue
            quiet += 1
            if quiet >= 3:
                return True
            time.sleep(1.0)
        return False

    def open_panel(self):
        for i in range(4):
            if self.panel_open():
                return True
            self.drain()
            s = self.shot(f"pre{i}")
            r = matcher.find_template(s, DAILY_ICON, threshold=0.70)
            log(f"[打开面板 {i}] 点日常 score={r['score']:.2f} @({r['x']},{r['y']})")
            self.b.click_at(r["x"], r["y"])
            for _ in range(8):
                time.sleep(2.5)
                if self.panel_open():
                    return True
        return False

    def run(self):
        self.runner.open()
        res = self.runner.run_flow(target="main_city", max_loops=25,
                                   account="ba21g959", password="a1234567")
        log(f"到主城 ok={res.get('ok')} {res.get('elapsed')}s")
        time.sleep(4)
        self.b = self.runner.browser
        self.ctx = GameContext(self.b, self.runner.tools, self.prof, self.out, verbose=False)
        if not self.open_panel():
            log("✘ 面板打不开")
            return

        # 切到「每日必做」标签页（面板会记住上次停留的 tab，可能是资源找回）
        lines = []
        for ty in (683, 690, 672, 700):
            log(f"点底部「每日必做」标签 (596,{ty})")
            self.b.click_at(596, ty)
            time.sleep(2.0)
            lines = self.ocr(f"tab{ty}", zoom=1.8)
            text = "".join(l["text"] for l in lines)
            if any(k in text for k in ("登录", "魂环分解", "每日必做")) and "找回" not in text:
                log("✔ 已切到每日必做")
                break
        self.dump("日常面板", lines)
        gos = find_all(lines, "前往")
        log(f"发现 {len(gos)} 个「前往」按钮：{[(int(g['x']), int(g['y'])) for g in gos]}")
        if not gos:
            return
        gos.sort(key=lambda l: l["y"])

        # 只探第一个（学院试炼）
        go = gos[0]
        log(f"=== 点第一个前往 @({go['x']:.0f},{go['y']:.0f}) ===")
        self.click(go)
        time.sleep(3.0)

        for round_ in range(6):
            lines = self.ocr(f"after{round_}", zoom=1.8)
            text = "".join(l["text"] for l in lines)
            self.dump(f"第{round_+1}次观察", lines, limit=30)
            # 钻石保护
            if any(w in text for w in DIAMOND):
                cancel = find(lines, "取消") or find(lines, "关闭")
                if cancel:
                    log("⚠ 钻石 → 取消")
                    self.click(cancel)
                    time.sleep(1.5)
                    continue
            # 退出（已进副本）
            ex = None
            for w in EXIT:
                ex = find(lines, w)
                if ex:
                    break
            ch = None
            for w in CHALLENGE:
                cand = [l for l in lines if w in (l.get("text") or "") and len((l.get("text") or "").strip()) <= 6]
                if cand:
                    ch = cand[0]
                    break
            if ch:
                log(f"→ 点挑战类「{ch['text'][:10]}」@({ch['x']:.0f},{ch['y']:.0f})")
                self.click(ch)
                time.sleep(4.0)
                continue
            if ex:
                log(f"→ 点退出类「{ex['text'][:10]}」@({ex['x']:.0f},{ex['y']:.0f})")
                self.click(ex)
                time.sleep(3.0)
                if self.panel_open():
                    log("✔ 回到日常面板")
                    break
                continue
            # 魂兽森林这类：先选一行副本，再找挑战按钮
            row = None
            for kw in ("落日森林", "森林边缘", "森林外围"):
                row = find(lines, kw)
                if row:
                    break
            if row:
                log(f"→ 选副本行「{row['text'][:14]}」@({row['x']:.0f},{row['y']:.0f})")
                self.click(row)
                time.sleep(2.0)
                continue
            log("→ 没找到挑战/退出，滚动画面")
            self.b.scroll(300)
            time.sleep(1.5)

    def close(self):
        self.runner.close()


if __name__ == "__main__":
    e = Explorer()
    try:
        e.run()
    finally:
        e.close()
