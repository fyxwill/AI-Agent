#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
record_pages.py —— 页面录制器：把游戏每一步的"真实长相"记下来，再照着写状态机

为什么要有它：
    状态机不能靠猜。瞎猜的结果就是"卡在公告页没动静"——因为你不知道那一页
    到底长什么样、有几个按钮、点哪个能走。

它会做三件事：
    1. 每走一步：截图 + OCR + DOM 文本，全部落盘
    2. 按"页面指纹"去重，同一页只记一次
    3. 输出 outputs/pages/index.md：页面清单（截图 + 识别文字 + 用什么动作推进的）

用法：
    python record_pages.py --profile profiles/7li.json --account xxx --password yyy [--steps 30]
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

from browser import Browser  # noqa: E402
import ocr as ocr_mod        # noqa: E402

URL_DEFAULT = "https://game.7li.cn/#/play/179/572"


def log(msg: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def safe(fn, default=None):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001
        log(f"    (调用失败 {type(e).__name__}: {e})")
        return default


def ocr_lines(b: Browser, shot: str, zoom: float = 1.4, psm: int = 11) -> list[dict]:
    r = ocr_mod.ocr(shot, zoom=zoom, psm=psm)
    return r.get("lines", [])


def find(lines: list[dict], word: str) -> dict | None:
    n = lambda s: (s or "").replace(" ", "")
    w = n(word)
    return next((l for l in lines if w in n(l.get("text", ""))), None)


def ocr_bottom(b: Browser, shot: str) -> list[dict]:
    """底部条带精读：公告的「点击返回」在底部，小字 + 花背景，整屏 OCR 常认不出。
    实测：裁剪 + 灰度 + 二值化 后识别率大幅提升。"""
    w, h = b.viewport()
    crop = (0, int(h * 0.85), w, int(h * 0.15))
    r = ocr_mod.ocr(shot, crop=crop, zoom=2.0, grayscale=True, threshold=120, psm=6)
    return r.get("lines", [])


CLOSE_WORDS = ["点击返回", "点击任意", "点击继续", "知道了", "返回", "关闭", "确定", "跳过", "取消"]
CLOSE_GLYPHS = {"×", "X", "x", "╳", "✕", "✖", "✗"}


def try_close(b: Browser, shot: str, lines: list[dict]) -> tuple[str, dict] | None:
    """三层兜底找一个"能关掉弹窗"的东西。返回 (说明, 目标行坐标) 或 None。"""
    # 1) 整屏文字里的关闭词
    for w in CLOSE_WORDS:
        ln = find(lines, w)
        if ln:
            return f"文字「{w}」", ln
    # 2) 底部条带精读（公告页主要靠这层）
    bottom = safe(lambda: ocr_bottom(b, shot), []) or []
    for ln in bottom:
        for w in CLOSE_WORDS:
            if w in (ln.get("text") or ""):
                return f"底部条带「{w}」", ln
    # 3) 关闭符号 ×（整屏或底部）
    for ln in list(lines) + bottom:
        if (ln.get("text") or "").strip() in CLOSE_GLYPHS:
            return "关闭符号 ×", ln
    return None


def click_line(b: Browser, line: dict) -> None:
    b.click_at(line["x"] + line["w"] / 2, line["y"] + line["h"] / 2)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--profile", default="profiles/7li.json")
    ap.add_argument("--account", default=os.environ.get("WGB_ACCOUNT", ""))
    ap.add_argument("--password", default=os.environ.get("WGB_PASSWORD", ""))
    ap.add_argument("--url", default=URL_DEFAULT)
    ap.add_argument("--steps", type=int, default=30)
    ap.add_argument("--port", type=int, default=9333)
    ap.add_argument("--max-seconds", type=float, default=300)
    args = ap.parse_args()

    prof = json.loads((HERE / args.profile).read_text(encoding="utf-8"))
    prof_dir = prof.get("profile_dir", ".accounts/acc1")
    profile_path = str((HERE / prof_dir).resolve()) if not Path(prof_dir).is_absolute() else prof_dir
    vp = prof.get("viewport") or [1279, 716, 1.0]

    out = HERE / "outputs" / time.strftime("pages-%Y%m%d-%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    log(f"页面录制开始 → {out}")

    b = Browser(port=args.port, headless=False, profile_dir=profile_path).start()
    pages: list[dict] = []
    seen: dict[str, int] = {}
    try:
        r = b.pin_viewport(int(vp[0]), int(vp[1]), float(vp[2]) if len(vp) > 2 else 1.0)
        log(f"视口锁定: {r}")
        b.goto(args.url, extra_wait=15)
        log(f"已打开 {args.url}")

        t0 = time.time()
        same_count = 0
        for step in range(1, args.steps + 1):
            if time.time() - t0 > args.max_seconds:
                log("超过总时长，停止录制")
                break

            log(f"--- 第 {step} 步 ---")
            dom = safe(lambda: b.text(800), "") or ""
            shot = safe(lambda: b.screenshot(out / f"step-{step:02d}.png"))
            if not shot:
                log("截图失败，停止录制（浏览器可能卡住）")
                break

            t_ocr = time.time()
            lines = safe(lambda: ocr_lines(b, shot), []) or []
            ocr_ms = int((time.time() - t_ocr) * 1000)
            text = "".join(l.get("text", "") for l in lines)
            sig = hashlib.md5((dom[:400] + "|" + text[:400]).encode("utf-8", "ignore")).hexdigest()[:8]

            is_new = sig not in seen
            if is_new:
                idx = len(pages) + 1
                seen[sig] = idx
                d = out / f"page-{idx:02d}-{sig}"
                d.mkdir(exist_ok=True)
                (d / "shot.png").write_bytes(Path(shot).read_bytes())
                (d / "dom.txt").write_text(dom, encoding="utf-8")
                (d / "ocr.json").write_text(json.dumps(lines, ensure_ascii=False, indent=2), encoding="utf-8")
                pages.append({"idx": idx, "sig": sig, "step": step, "dom": dom[:200],
                              "texts": [l["text"] for l in lines][:20], "shot": str(d / "shot.png"),
                              "dir": str(d), "action": ""})
                log(f"  [新页面 #{idx} sig={sig}] OCR {ocr_ms}ms / {len(lines)} 行")
                for l in lines[:8]:
                    log(f"      ({l['x']:.0f},{l['y']:.0f}) {l['text'][:40]}")
                if not lines:
                    log("      (OCR 无文字 → canvas 画面/加载中)")
            else:
                log(f"  回到页面 #{seen[sig]}（sig={sig}）")

            cur = pages[seen[sig] - 1] if is_new else pages[seen[sig] - 1]

            # ---- 决定怎么推进 ----
            action = ""
            if "登录密码" in dom or "七里帐号" in dom:
                action = "登录"
                safe(lambda: b.session.eval_js("(() => { const el = document.querySelectorAll('input')[0]; if (el) { el.focus(); return true; } return false; })()"))
                b.type_text(args.account)
                safe(lambda: b.session.eval_js("(() => { const el = document.querySelector('input[type=password]'); if (el) { el.focus(); return true; } return false; })()"))
                b.type_text(args.password)
                time.sleep(0.3)
                safe(lambda: b.click_text("登录"))
            elif "跳过绑定" in dom:
                action = "跳过绑定"
                safe(lambda: b.click_text("跳过绑定"))
            elif find(lines, "进入游戏"):
                action = "进入游戏"
                # 必须先勾协议：OCR 常把「我已详细阅读并同意」认成乱码，所以用固定坐标兜底
                agree = find(lines, "同意")
                w, h = b.viewport()
                if agree:
                    click_line(b, agree)
                    action += "(OCR点协议)"
                else:
                    b.click_at(int(w * 0.397), int(h * 0.790))   # 协议勾选框（视口锁定后位置固定）
                    action += "(坐标点协议)"
                time.sleep(0.8)
                shot2 = b.screenshot(out / f"step-{step:02d}-b.png")
                ent = find(ocr_lines(b, shot2), "进入游戏") or find(lines, "进入游戏")
                if ent:
                    click_line(b, ent)
                time.sleep(2)
            elif find(lines, "加载"):
                action = "等待加载"
                time.sleep(6)
            else:
                closed = try_close(b, shot, lines)
                if closed:
                    why, ln = closed
                    action = f"关弹窗({why})"
                    click_line(b, ln)
                elif len(lines) >= 5:
                    # 有大量文字但没有关闭词 → 典型的公告/说明面板：兜底点底部中央
                    w, h = b.viewport()
                    action = "兜底点底部中央"
                    b.click_at(int(w * 0.5), int(h * 0.94))
                else:
                    action = "未知页面：等 3 秒再看"
                    time.sleep(3)

            if cur:
                cur["action"] = action
            log(f"  动作：{action}")

            # 卡住检测：同一页面连续 4 步没推进就停，别浪费时间
            if not is_new:
                same_count += 1
                if same_count >= 4:
                    log("同一页面连续 4 步没有推进，停止录制（这一页需要人工分析）")
                    break
            else:
                same_count = 0

            time.sleep(2)

    finally:
        safe(lambda: b.close())

    # ---- 写页面清单 ----
    md = ["# 页面录制清单", "", f"共 {len(pages)} 个不同页面（指纹去重）", "",
          "| # | OCR 文字（前几行） | DOM 片段 | 推进动作 | 截图 |", "| --- | --- | --- | --- | --- |"]
    for p in pages:
        texts = " / ".join(t[:14] for t in p["texts"][:4]) or "（无文字）"
        dom = (p["dom"] or "").replace("\n", " ")[:40] or "（空）"
        md.append(f"| {p['idx']} | {texts} | {dom} | {p['action']} | `{Path(p['shot']).parent.name}/shot.png` |")
    (out / "index.md").write_text("\n".join(md), encoding="utf-8")

    log(f"\n录制完成，共 {len(pages)} 个页面")
    log(f"清单：{out / 'index.md'}")
    for p in pages:
        log(f"  #{p['idx']} {p['action']:<16} {(p['texts'][0] if p['texts'] else '（无文字）')[:40]}")


if __name__ == "__main__":
    main()
