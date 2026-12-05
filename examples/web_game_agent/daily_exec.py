#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
daily_exec.py v2 —— 「每日必做」领取（修好面板开关判断）

v1 的问题：点完等 3 秒 OCR 没看到「每日必做」就再点一次 —— 可这个入口是**开关式**的，
第二次点击把面板又关掉了，于是永远打不开。

v2 的做法：
    1. 用「每日必做」标题模板判断面板是否打开（实测：面板 1.00 / 主城 0.50，区分明显）
    2. 点击后**只轮询等待，不重复点击**（最多点 3 轮，每轮等 5 秒）
    3. 打开后循环点「领取」，直到没有为止；每次点击前后做钻石保护

钻石保护：出现「钻石/充值」→ 点「取消」。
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
PANEL_CLOSE = (856, 30)
GO_TPL = HERE / "templates" / "go_button.png"            # 「前往」按钮模板
SETTLE_TPL = HERE / "templates" / "settle_confirm.png"   # 结算「确认（N）」按钮
WIN_TPL = HERE / "templates" / "battle_win.png"          # 战斗胜利标题


def log(m):
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


def find(lines, w):
    n = lambda s: (s or "").replace(" ", "")
    return next((l for l in lines if n(w) in n(l.get("text", ""))), None)


def find_all(lines, w):
    n = lambda s: (s or "").replace(" ", "")
    return [l for l in lines if n(w) in n(l.get("text", ""))]


class DailyExec:
    # ---------- 日常任务收益表（用户整理，合计 120） ----------
    TARGET_ACTIVITY = 120
    TASK_PLAN = [
        {"name": "每日登录",   "times": 1,  "activity": 10},
        {"name": "特训",       "times": 1,  "activity": 3},
        {"name": "每日礼包",   "times": 1,  "activity": 3},
        {"name": "魂环分解",   "times": 1,  "activity": 2},
        {"name": "强化魂环",   "times": 1,  "activity": 2},
        {"name": "每日强化",   "times": 1,  "activity": 2},
        {"name": "学院试炼",   "times": 2,  "activity": 10},
        {"name": "杀戮之都",   "times": 2,  "activity": 10},
        {"name": "海神九考",   "times": 2,  "activity": 10},
        {"name": "斗魂场",     "times": 10, "activity": 20},
        {"name": "魂兽森林",   "times": 12, "activity": 48},
    ]
    BUFFER_TASK = {"name": "斗罗之路", "times": 1, "activity": 5}


    # 战斗/加载/确认 特征词（录屏还原）
    BATTLE_WORDS = ("倒计", "已耗时", "秒内通关", "副本倒计时", "奖励经验关", "鼓舞一下吧",
                    "VS", "伤害统计")
    LOADING_WORDS = ("正在加载", "加载场景", "加载中")
    CONFIRM_WORDS = ("确定进行特训", "确定要单人进入", "是否继续", "您确定", "是否进入")
    CHALLENGE_WORDS = ("开始挑战", "挑战", "出战", "扫荡", "开始", "进入")

    def __init__(self):
        self.prof = load_profile("profiles/7li.json")
        self.runner = Runner(self.prof, headless=False, port=9333, real=False)
        self.out = self.runner.run_dir
        self.b = None
        self.ctx = None
        self.diamond_blocked = 0
        self.diamond_alert = False   # 一旦检测到花钻石弹窗 → 整轮中止
        self.needs_input: str | None = None      # 遇到未知界面时，保存的截图路径

    # ---------- 基础 ----------
    def shot(self, nm="s"):
        return self.b.screenshot(self.out / f"{nm}.png")

    def ocr(self, nm="ocr", zoom=1.8):
        return ocr_mod.ocr(self.shot(nm), zoom=zoom, psm=11, use_cache=False).get("lines", [])

    def ocr_left_column(self, nm="ocr-left", zoom=2.0):
        """只 OCR 面板左列（任务名/次数），比整屏快 3~4 倍。"""
        try:
            shot = self.shot(nm)
            from PIL import Image
            im = Image.open(shot)
            W, H = im.size
            crop = (int(W * 0.30), int(H * 0.15), int(W * 0.25), int(H * 0.75))
            r = ocr_mod.ocr(shot, crop=crop, zoom=zoom, psm=11, use_cache=False)
            return r.get("lines", [])
        except Exception as e:  # noqa: BLE001
            log(f"  [OCR] 左列裁剪失败 {type(e).__name__}，回退整屏")
            return self.ocr(nm, zoom=1.8)

    def click(self, ln):
        self.b.click_at(ln["x"] + ln["w"] / 2, ln["y"] + ln["h"] / 2)

    def panel_open(self) -> bool:
        """面板是否打开。

        判据：亮度（主城 ~100，面板压暗到 ~50-80）+ 上半部分 OCR 关键词。
        注意：加速版页面里游戏画布只有 537px 宽（居中），面板比官方页窄，
        所以关键词要放宽、区域要覆盖 y 0~30%。
        """
        try:
            shot = self.shot("pi")
            br = ocr_mod.brightness(shot)
            if br is not None and br >= 88:
                return False
            from PIL import Image
            im = Image.open(shot)
            W, H = im.size
            crop = (int(W * 0.28), 0, int(W * 0.44), int(H * 0.30))
            r = ocr_mod.ocr(shot, crop=crop, zoom=2.5, psm=11, use_cache=False)
            text = "".join(l["text"] for l in r.get("lines", []))
            keys = ("必做", "找回", "限时", "活跃", "特训", "魂兽", "学院", "杀戮",
                    "斗魂", "每日", "礼包", "次数")
            if any(k in text for k in keys):
                return True
            # 兜底：底部标签栏（每日必做/限时活动/资源找回）
            r2 = ocr_mod.ocr(shot, crop=(int(W * 0.30), int(H * 0.90), int(W * 0.40), int(H * 0.09)),
                             zoom=2.5, psm=11, use_cache=False)
            t2 = "".join(l["text"] for l in r2.get("lines", []))
            return any(k in t2 for k in ("每日必做", "限时活动", "资源找回"))
        except Exception:
            return False

    # ---------- 钻石保护 ----------
    # 花钱相关关键词：出现就绝对不能点「确定/确认」
    MONEY_KEYS = ("钻石", "元宝", "购买", "充值", "消耗", "不足", "补足", "续费")

    def money_dialog(self, lines=None) -> bool:
        """是否出现"花钻石/买次数"类弹窗。出现就返回 True 并点取消/关闭。"""
        lines = lines if lines is not None else self.ocr("money", zoom=1.7)
        text = "".join(l.get("text") or "" for l in lines)
        risky = ("钻石" in text or "元宝" in text) and any(
            k in text for k in ("购买", "消耗", "充值", "不足", "补足", "续费"))
        if not risky:
            risky = any(k in text for k in ("次数不足", "购买次数", "挑战次数不足"))
        if not risky:
            return False
        log("  ⚠⚠ 检测到「花钻石/买次数」弹窗 → 点取消，并中止本次运行")
        self.diamond_blocked += 1
        self.diamond_alert = True
        for w in ("取消", "关闭", "×", "退出"):
            ln = self._short_button(lines, (w,), y_min=80)
            if ln:
                self.click(ln)
                break
        else:
            self.b.press_key("Escape")
        time.sleep(1.0)
        return True

    def guard(self) -> bool:
        """钻石保护：只有「钻石 + 购买/充值」同时出现才拦截。

        放宽原因：结算/奖励界面也会出现"钻石"字样，之前一律按 Esc 会打断正常流程。
        """
        for _ in range(2):
            lines = self.ocr("guard", zoom=1.7)
            if self.money_dialog(lines):
                return True
            text = "".join(l["text"] for l in lines)
            risky = ("钻石" in text and any(k in text for k in ("购买", "充值", "元宝购买", "消耗")))
            if not risky:
                return False
            cancel = find(lines, "取消") or find(lines, "关闭") or find(lines, "不再提示")
            if cancel:
                log("  ⚠ 钻石/充值购买确认 → 点「取消」")
                self.click(cancel)
            else:
                log("  ⚠ 钻石/充值提示但无取消 → Esc")
                self.b.press_key("Escape")
            self.diamond_blocked += 1
            time.sleep(1.2)
        return True

    def drain_popups(self, rounds=6) -> bool:
        """关闭物品弹窗（用户规则：物品弹窗直接关掉，不用点「使用」）。"""
        quiet = 0
        for i in range(rounds):
            # 先用 Esc（物品弹窗基本都能 Esc 关）
            self.b.press_key("Escape")
            time.sleep(0.8)
            lines = self.ocr(f"drain{i}", zoom=1.6)
            text = "".join(l["text"] for l in lines)
            popup = any(k in text for k in ("使用", "选择宝箱", "魂环", "宝箱", "领取奖励"))
            if not popup:
                quiet += 1
                if quiet >= 2:
                    log(f"  [弹窗] 已清理干净")
                    return True
                continue
            quiet = 0
            # Esc 没关掉 → 找 × / 关闭
            ln = None
            for w in ("×", "关闭"):
                ln = find(lines, w)
                if ln:
                    break
            if ln:
                log(f"  [弹窗] 点「{ln['text'][:6]}」@({ln['x']:.0f},{ln['y']:.0f})")
                self.click(ln)
                time.sleep(1.2)
        return True

    # ---------- 打开面板 ----------
    def reach_panel(self, max_clicks=3) -> bool:
        """打开日常面板。

        视口锁定 1279x716 后布局固定 → 日常图标固定 (86,240)。
        用固定坐标比模板匹配快且稳（模板在动画/遮挡时会掉分）。
        """
        for i in range(max_clicks + 1):
            if self.panel_open():
                log(f"[{i}] ✔ 面板已打开")
                return True
            if i >= max_clicks:
                break
            self.drain_popups()
            log(f"[{i}] 点日常图标 (86,240)")
            self.b.click_at(86, 240)
            for k in range(10):
                time.sleep(2.0)
                if self.panel_open():
                    log(f"[{i}] ✔ 面板打开（等待 {(k+1)*2:.0f}s）")
                    return True
        return self.panel_open()

    # ---------- 标签校正 ----------
    def _tab_ok(self) -> bool:
        """当前是否在「每日必做」标签：面板正文里有任务行（次数/前往）。"""
        try:
            shot = self.shot("tabok")
            from PIL import Image
            im = Image.open(shot)
            W, H = im.size
            # 只读面板正文区域（比整屏 OCR 快很多）
            crop = (int(W * 0.30), int(H * 0.12), int(W * 0.40), int(H * 0.75))
            r = ocr_mod.ocr(shot, crop=crop, zoom=2.0, psm=11, use_cache=False)
            text = "".join(l.get("text") or "" for l in r.get("lines", []))
            # 找回页也有「次数/领取」，必须显式排除
            if "找回" in text:
                return False
            has_row = any(k in text for k in ("次数", "前往", "领取"))
            has_task = any(k in text for k in ("魂兽", "学院", "杀戮", "斗魂", "特训", "礼包"))
            if has_row and has_task:
                return True
            # 找回页：出现「找回」且没有任务行
            if "找回" in text and not has_row:
                return False
            return has_row and has_task
        except Exception:
            return False

    def _tab_pos(self) -> tuple[int, int] | None:
        """在底部标签栏里找「每日必做」的坐标（只读底部条，快）。"""
        try:
            shot = self.shot("tabpos")
            from PIL import Image
            im = Image.open(shot)
            W, H = im.size
            r = ocr_mod.ocr(shot, crop=(0, int(H * 0.88), W, int(H * 0.12)),
                            zoom=2.2, psm=11, use_cache=False)
            for l in r.get("lines", []):
                t = (l.get("text") or "").replace(" ", "")
                if "每日必做" in t or "每日必" in t or "必做" in t:
                    return int(l["x"]), int(l["y"])
        except Exception:
            pass
        return None

    def ensure_daily_tab(self, budget: float = 60.0) -> bool:
        """切到「每日必做」标签（限时预算，避免卡太久）。"""
        t0 = time.time()
        if self._tab_ok():
            return True
        for attempt in range(3):
            if time.time() - t0 > budget:
                break
            if not self.panel_open():
                if not self.reach_panel():
                    break
            pos = self._tab_pos()
            if pos:
                self.b.click_at(*pos)
                log(f"  ✔ 点「每日必做」标签 @{pos}")
            else:
                # 已知坐标兜底：官方 596 / 加速版 573
                for x in (596, 573):
                    self.b.click_at(x, 681)
                    time.sleep(1.0)
                    if self._tab_ok():
                        log(f"  ✔ 固定坐标切标签成功 (x={x})")
                        return True
                continue
            time.sleep(1.5)
            if self._tab_ok():
                log("  ✔ 已在「每日必做」标签")
                return True
        log("  ⚠ 标签切换失败，面板可能仍在其它标签")
        return False

    # ---------- 打开面板 ----------
    def reach_panel(self, max_clicks=3) -> bool:
        """打开日常面板。

        视口锁定 1279x716 后布局固定 → 日常图标固定 (86,240)。
        用固定坐标比模板匹配快且稳（模板在动画/遮挡时会掉分）。
        """
        for i in range(max_clicks + 1):
            if self.panel_open():
                log(f"[{i}] ✔ 面板已打开")
                return True
            if i >= max_clicks:
                break
            self.drain_popups()
            log(f"[{i}] 点日常图标 (86,240)")
            self.b.click_at(86, 240)
            for k in range(10):
                time.sleep(2.0)
                if self.panel_open():
                    log(f"[{i}] ✔ 面板打开（等待 {(k+1)*2:.0f}s）")
                    return True
        return self.panel_open()

    # ---------- 标签校正 ----------
    def _tab_ok(self) -> bool:
        """当前是否在「每日必做」标签：有任务行（次数/前往）且不是找回页。"""
        lines = self.ocr("tab-verify", zoom=1.8)
        text = "".join(l.get("text") or "" for l in lines)
        if "找回" in text and "前往" not in text:
            return False
        has_row = any(k in text for k in ("次数", "前往", "领取"))
        has_task = any(k in text for k in ("魂兽", "学院", "杀戮", "斗魂", "特训", "礼包"))
        return has_row and has_task

    def ensure_daily_tab(self, retries: int = 4) -> bool:
        """切到「每日必做」标签。

        策略：① OCR 找「每日必做」文字，点它的中心；② 找不到就在底部标签栏横向扫描；
        ③ 每次点完都用 _tab_ok() 校验（有任务行 + 不是找回页）。
        """
        if self._tab_ok():
            return True
        # 模板优先（0.1~0.2 秒）
        if self.tpl_click("tab_daily"):
            time.sleep(1.2)
            if self._tab_ok():
                log("  ✔ 模板点「每日必做」成功")
                return True
        for attempt in range(retries):
            lines = self.ocr(f"tab-find{attempt}", zoom=1.9)
            tab = None
            for l in lines:
                t = (l.get("text") or "").replace(" ", "")
                if "每日必做" in t or "每日必" in t:
                    tab = l
                    break
            if tab:
                self.click(tab)
                log(f"  ✔ 点「{tab['text'][:8]}」@({tab['x']:.0f},{tab['y']:.0f})")
                time.sleep(2.0)
                if self._tab_ok():
                    return True
            # 扫描底部标签栏（官方/加速版两种布局都覆盖）
            for x in (600, 573, 640, 660, 560, 690, 710):
                for y in (681, 690, 672):
                    self.b.click_at(x, y)
                    time.sleep(1.2)
                    if self._tab_ok():
                        log(f"  ✔ 扫描切标签成功 @({x},{y})")
                        return True
        log("  ⚠ 标签切换失败，面板可能仍在其它标签")
        return False

    # ---------- 打开面板 ----------
    def reach_panel(self, max_clicks=3) -> bool:
        """打开日常面板。

        视口锁定 1279x716 后布局固定 → 日常图标固定 (86,240)。
        用固定坐标比模板匹配快且稳（模板在动画/遮挡时会掉分）。
        """
        for i in range(max_clicks + 1):
            if self.panel_open():
                log(f"[{i}] ✔ 面板已打开")
                return True
            if i >= max_clicks:
                break
            self.drain_popups()
            log(f"[{i}] 点日常图标 (86,240)")
            self.b.click_at(86, 240)
            for k in range(10):
                time.sleep(2.0)
                if self.panel_open():
                    log(f"[{i}] ✔ 面板打开（等待 {(k+1)*2:.0f}s）")
                    return True
        return self.panel_open()

    # ---------- 逃生：从任何副本/浮层回主城 ----------
    # 右上角图片型退出按钮的候选坐标（副本内退出用；用户说明是"图片按钮"）
    EXIT_ICON_POINTS = [(1082, 40), (1082, 80), (1245, 30), (1215, 32), (1190, 35), (840, 25)]

    def is_settlement(self) -> dict | None:
        """用模板判定是否到了结算界面（比 OCR 可靠，OCR 常把「确认（88）」读成乱码）。"""
        try:
            shot = self.shot("settle")
            r = matcher.find_template(shot, SETTLE_TPL, threshold=0.85)
            return r if r.get("ok") else None
        except Exception:
            return None

    def is_battle_win(self) -> bool:
        try:
            shot = self.shot("win")
            return bool(matcher.find_template(shot, WIN_TPL, threshold=0.85).get("ok"))
        except Exception:
            return False

    def escape_to_main_city(self, rounds: int = 30) -> bool:
        """回到干净主城。

        核心判据（实测）：**面板是暗的（亮度 45~80），主城和战斗是亮的（>85）**。
            - 亮屏 + 主城底栏模板 → 已在主城，回 True
            - 亮屏 + 不是主城 → 在战斗中，等它打完（绝不乱点退出）
            - 暗屏 → 有面板，点「返回/关闭/×」关掉
        """
        for i in range(rounds):
            if self._clean_main_city():
                return True
            # 结算界面（模板）→ 点确认
            settle_tpl = self.is_settlement()
            if settle_tpl:
                log(f"  [逃生] 结算 → 点确认 @({settle_tpl['x']},{settle_tpl['y']})")
                self.b.click_at(settle_tpl["x"], settle_tpl["y"])
                time.sleep(2.5)
                continue
            shot_i = self.shot(f"esc{i}")
            br = ocr_mod.brightness(shot_i)
            # 亮屏但不是主城 = 战斗或入口页，等/处理
            if br is not None and br > 85:
                # 入口页（开始游戏页）也是亮的：不能当战斗一直等，否则永远归不了零
                lines = self.ocr(f"esc-bright{i}", zoom=1.6)
                text = "".join(l.get("text") or "" for l in lines)
                if "进入游戏" in text or "用户协议" in text:
                    log("  [逃生] 检测到入口页 → 尝试点「进入游戏」")
                    ln = find(lines, "进入游戏")
                    if ln:
                        self.click(ln)
                        time.sleep(3.0)
                        continue
                log(f"  [逃生] 亮度 {br:.0f}（战斗/加载中）→ 等待")
                if i >= 8:
                    log("  [逃生] 等待过久 → 重载游戏页")
                    try:
                        self.b.goto("https://game.7li.cn/#/play/179/572", extra_wait=5.0)
                    except Exception:
                        pass
                time.sleep(5.0)
                continue
            # 暗屏 = 面板，找关闭入口
            lines = self.ocr(f"esc-ocr{i}", zoom=1.7)
            back = find(lines, "返回") or find(lines, "关闭") or find(lines, "×")
            if back:
                log(f"  [逃生] 点「{back['text'][:6]}」@({back['x']:.0f},{back['y']:.0f})")
                self.click(back)
                time.sleep(1.8)
                continue
            log("  [逃生] 暗屏但没找到关闭按钮 → 点固定返回 (480,676)")
            self.b.click_at(480, 676)
            time.sleep(1.8)
        return self._clean_main_city()

    def _laya(self):
        """Laya UI 助手（懒加载；加速版页面同源可用，官方页可能不可用）。"""
        if not hasattr(self, "_laya_ui"):
            try:
                from layaui import LayaUI
                self._laya_ui = LayaUI(self.b)
            except Exception:
                self._laya_ui = None
        return self._laya_ui

    def laya_texts(self) -> list[str]:
        """用 Laya 极快读屏幕文字（~10ms）；不可用时返回空列表。"""
        ui = self._laya()
        if not ui or not ui.available():
            return []
        try:
            return ui.list_texts(80)
        except Exception:
            return []

    def main_city_fast(self) -> bool | None:
        """用 Laya 判断是否在主城：True/False，不可用时返回 None（调用方回退 OCR）。"""
        texts = self.laya_texts()
        if not texts:
            return None
        joined = "".join(texts)
        if any(k in joined for k in ("魂师", "魂王", "魂宗", "魂圣", "斗罗")):
            return True
        return False

    # ---------- 模板自动校准（按当前渲染模式裁剪，解决缩放差异） ----------
    TPL_LIVE = HERE / "templates" / "panel_live"
    _calibrated = False

    def _tpl_path(self, name: str):
        """每个模板单独查找：先看校准目录，没有再用预置目录。"""
        live = self.TPL_LIVE / name
        try:
            if live.exists():
                return live
        except Exception:
            pass
        return self.TPL_PANEL / name

    def _save_crop(self, shot, cx, cy, w, h, name) -> bool:
        try:
            from PIL import Image
            self.TPL_LIVE.mkdir(parents=True, exist_ok=True)
            im = Image.open(shot)
            im.crop((int(cx - w / 2), int(cy - h / 2), int(cx + w / 2), int(cy + h / 2))).save(self.TPL_LIVE / name)
            return True
        except Exception as e:  # noqa: BLE001
            log(f"  [校准] 裁剪 {name} 失败 {type(e).__name__}")
            return False

    def calibrate_panel(self) -> bool:
        """在面板打开时，用 OCR 找按钮位置并现场裁剪模板（每种渲染模式一份）。"""
        if getattr(self, "_calibrated", False):
            return True
        shot = self.shot("calib")
        lines = self.ocr("calib-ocr", zoom=1.8)
        done = []
        go = next((l for l in lines if "前往" in (l.get("text") or "")), None)
        if go and self._save_crop(shot, go["x"], go["y"], 68, 26, "go_button.png"):
            done.append("前往")
        back = next((l for l in lines if "返回" in (l.get("text") or "")), None)
        if back and self._save_crop(shot, back["x"], back["y"], 52, 24, "back_button.png"):
            done.append("返回")
        tab = next((l for l in lines if "每日必做" in (l.get("text") or "")), None)
        if tab and self._save_crop(shot, tab["x"], tab["y"], 70, 24, "tab_daily.png"):
            done.append("标签")
        self._calibrated = bool(done)
        if done:
            log(f"  [校准] 面板模板已生成：{done} → {self.TPL_LIVE}")
        return self._calibrated

    def calibrate_hunt(self) -> bool:
        """在魂兽森林页用 OCR 找「挑战」并裁模板。"""
        shot = self.shot("calib-hunt")
        lines = self.ocr("calib-hunt-ocr", zoom=1.8)
        ch = next((l for l in lines if "挑战" in (l.get("text") or "")), None)
        if ch and self._save_crop(shot, ch["x"], ch["y"], 80, 34, "challenge_button.png"):
            log("  [校准] 挑战按钮模板已生成")
            return True
        return False

    # ---------- 模板优先的点击层（比 OCR 快 50~200 倍） ----------
    TPL_PANEL = HERE / "templates" / "panel"

    def tpl_find(self, name: str, threshold: float = 0.82, shot=None) -> dict | None:
        """在当前画面找模板按钮；返回中心坐标。截图偶发超时会重试。"""
        path = self._tpl_path(name)
        if not path.exists():
            return None
        for i in range(3):
            try:
                s = shot or self.shot("tpl")
                r = matcher.find_template(s, path, threshold=threshold)
                return r if r.get("ok") else None
            except Exception as e:  # noqa: BLE001
                log(f"  [模板] find({name}) 失败 {type(e).__name__}，重试 {i+1}")
                time.sleep(0.6)
        return None

    def tpl_find_all(self, name: str, threshold: float = 0.82) -> list[dict]:
        path = self._tpl_path(name)
        if not path.exists():
            return []
        for i in range(3):
            try:
                return matcher.find_all(self.shot("tplall"), path, threshold=threshold, min_dist=15)
            except Exception as e:  # noqa: BLE001
                log(f"  [模板] find_all({name}) 失败 {type(e).__name__}，重试 {i+1}")
                time.sleep(0.6)
        return []

    def tpl_click(self, name: str, threshold: float = 0.82, shot=None) -> bool:
        r = self.tpl_find(name, threshold, shot)
        if not r:
            return False
        self.click({"x": r["x"], "y": r["y"], "w": r.get("w", 10), "h": r.get("h", 10)})
        log(f"  [模板] 点 {name} @({r['x']},{r['y']}) 分={r.get('score'):.2f}")
        return True

    def laya_find(self, texts, exact: bool = False) -> list[dict]:
        """用 Laya 场景树找文字节点（~10ms，比 OCR 快几百倍）。不可用返回空。"""
        ui = self._laya()
        if not ui or not ui.available():
            return []
        try:
            return ui.find_nodes(list(texts), exact=exact)
        except Exception:
            return []

    def laya_click_word(self, texts) -> dict | None:
        """按文字用 Laya 定位并点击；返回被点的节点。"""
        nodes = self.laya_find(texts)
        if not nodes:
            return None
        n = nodes[0]
        try:
            self.click({"x": n["x"], "y": n["y"], "w": n.get("w", 20), "h": n.get("h", 20)})
            return n
        except Exception:
            return None

    def _clean_main_city(self) -> bool:
        """当前是否处于"干净主城"：主城底栏模板命中 + 亮度正常（无遮罩/弹窗）。"""
        try:
            shot = self.shot("clean")
            r = matcher.find_template(shot, HERE / "templates" / "city_hud.png", threshold=0.80)
            if not r["ok"]:
                return False
            br = ocr_mod.brightness(shot)
            return br is None or br >= 85
        except Exception:
            return False

    def close_floating(self, rounds: int = 4) -> bool:
        """关掉所有浮层：聊天频道、弹窗、活动页、非日常面板。

        用户规则：不在日常任务里的页面，打开了就直接关掉。
        """
        for i in range(rounds):
            if self._clean_main_city():
                return True
            self.b.press_key("Escape")          # 大多数浮层 Esc 可关（聊天频道也是）
            time.sleep(1.0)
            if self._clean_main_city():
                return True
            lines = self.ocr(f"cf{i}", zoom=1.6)
            clicked = False
            for w in ("关闭", "×", "取消", "离开", "返回"):
                ln = find(lines, w)
                if ln:
                    log(f"  [归零] 点「{w}」@({ln['x']:.0f},{ln['y']:.0f})")
                    self.click(ln)
                    clicked = True
                    break
            if not clicked:
                self.b.click_at(1250, 20)       # 右上角空白：点空白也能收起部分浮层
            time.sleep(1.0)
        return self._clean_main_city()

    def normalize_state(self) -> bool:
        """附着到长会话后的状态归零：把游戏恢复到"干净主城"。"""
        if self._clean_main_city():
            log("  [归零] 已是干净主城")
            return True
        if self.recover_from_disconnect():
            return True
        log("  [归零] 检测到浮层/副本状态，开始逃生")
        ok = self.escape_to_main_city(30)
        log(f"  [归零] {'✔ 已回到干净主城' if ok else '✘ 未能完全归零'}")
        return ok

    # ---------- 读取活跃度 ----------
    def read_activity(self) -> int | None:
        """读「活跃度」数值（面板左上蓝色圆环里的数字）。

        多次尝试 + 两种裁剪：数字读不到通常是面板还在渲染/OCR 抖动。
        """
        try:
            from PIL import Image
            from collections import Counter
            shot = self.shot("activity")
            im = Image.open(shot)
            W, H = im.size
            crops = [
                (int(W * 0.34), int(H * 0.08), int(W * 0.11), int(H * 0.09)),
                (int(W * 0.30), int(H * 0.02), int(W * 0.32), int(H * 0.18)),
            ]
            votes: Counter = Counter()
            for crop in crops:
                for psm in (7, 8, 6, 11):
                    r = ocr_mod.ocr(shot, crop=crop, zoom=5.0, psm=psm, use_cache=False)
                    for l in r.get("lines", []):
                        t = (l.get("text") or "").strip()
                        digits = "".join(ch for ch in t if ch.isdigit())
                        if 1 <= len(digits) <= 3 and abs(len(t) - len(digits)) <= 3:
                            votes[int(digits)] += 1
            if votes:
                strong = [v for v, c in votes.items() if c >= 2]
                pool = strong or list(votes)
                best = max(pool, key=lambda v: (len(str(v)), votes.get(v, 0)))
                # 活跃度上限 120，读到 370 这种是误读
                if best <= 0 or best > 200:
                    return None
                return best
        except Exception:
            pass
        return None

    def _training_button_text(self) -> str:
        """读「特训」按钮区域的文字（判断是免费还是消耗钻石）。"""
        try:
            from PIL import Image
            shot = self.shot("trainbtn")
            im = Image.open(shot)
            W, H = im.size
            # 按钮区域：面板中下部，按钮宽约 200、高约 44
            crop = (int(W * 0.44), int(H * 0.78), int(W * 0.22), int(H * 0.09))
            r = ocr_mod.ocr(shot, crop=crop, zoom=3.0, psm=7, use_cache=False)
            return "".join(l["text"] for l in r.get("lines", []))
        except Exception:
            return ""

    def do_training(self) -> bool:
        """大师定制特训：**只点免费的**，点完只关一次弹窗。

        ⚠️ 血的教训：不要用固定坐标点 (640,583)！
           在「特训结算」界面，这个位置是「80 特训」= 消耗 80 钻石。
           必须**先读出按钮文字，确认含「免费」才点**；读不出或不是免费就跳过。
        """
        lines = self.ocr("train1", zoom=1.8)
        text = "".join(l["text"] for l in lines)
        if "大师定制" not in text and "特训" not in text:
            return False

        # 1) 若已经是结算界面 → 只处理关闭，不点任何按钮
        if "特训结算" in text or "结算" in text:
            log("  [特训] 已是结算界面 → 只关闭，不点特训按钮（防钻石）")
            self._close_settlement()
            return True

        # 2) 找「免费特训」按钮（OCR 文字），找不到就不点
        free = None
        for l in lines:
            t = (l.get("text") or "").replace(" ", "")
            if "免费" in t and "特训" in t:
                free = l
                break
        if free is None:
            # 再精读按钮区域，确认是"免费"还是"80特训"
            btn_text = self._training_button_text()
            log(f"  [特训] 按钮区域文字＝「{btn_text}」")
            if "免费" not in btn_text:
                log("  [特训] ⚠ 按钮不是「免费特训」（可能是消耗钻石的特训）→ 跳过不点")
                self.b.press_key("Escape")
                time.sleep(1.2)
                return True
            log("  [特训] 按钮已确认是免费 → 点击（区域中心 640,583）")
            self.b.click_at(640, 583)
        else:
            log(f"  [特训] 点「{free['text'][:10]}」@({free['x']:.0f},{free['y']:.0f})")
            self.click(free)
        time.sleep(2.5)

        # 3) 确认按钮
        for i in range(3):
            lines = self.ocr(f"train2-{i}", zoom=1.8)
            confirm = self._short_button(lines, ("确认", "确定"), max_len=8, y_min=120)
            if confirm:
                log(f"  [特训] 点确认「{confirm['text']}」")
                self.click(confirm)
                time.sleep(3.0)
                break
            time.sleep(2.0)

        # 4) 等结算/奖励弹窗 → 只关一次
        time.sleep(3.0)
        self._close_settlement()
        return True

    def _close_settlement(self) -> None:
        """关闭结算/奖励弹窗：优先右上角 ×（模板/固定坐标），只点一次。"""
        try:
            # 结算弹窗的 × 在弹窗右上角（实测约 795,137）
            for pt in ((795, 137), (790, 140), (800, 135)):
                self.b.click_at(*pt)
                time.sleep(1.5)
                shot = self.shot("settle-close")
                br = ocr_mod.brightness(shot)
                lines = self.ocr("settle-close-ocr", zoom=1.7)
                text = "".join(l["text"] for l in lines)
                # 只看「结算」是否消失（背景特训面板本身就含"特训"字样）
                if "结算" not in text:
                    log("  [特训] ✔ 结算弹窗已关闭")
                    return
            log("  [特训] ⚠ 结算弹窗可能还在，按 Esc（不再点击，防误触）")
            self.b.press_key("Escape")
            time.sleep(1.2)
        except Exception:
            pass

    # ---------- 任务调度：按次数逐个打满（用户给的规则） ----------
    TASK_ORDER = ("学院试炼", "杀戮之都", "魂兽森林", "斗魂场", "海神九考", "特训")

    def read_panel_tasks(self, lines=None) -> list[dict]:
        """解析日常面板：每个任务的名字、次数(x/y)、活跃(x/y)、前往按钮。

        面板结构（实测）：
            任务名（如 学院试炼）在左，次数/活跃在其下方，[前往] 按钮在最右列 (x≈726)
        """
        import re as _re
        lines = lines if lines is not None else self.ocr("tasks", zoom=1.8)
        gos = [l for l in lines if "前往" in (l.get("text") or "") and l["x"] > 600]
        tasks = []
        for name in self.TASK_ORDER:
            name_line = next((l for l in lines if name in (l.get("text") or "")), None)
            if not name_line:
                continue
            # 该行附近的「次数 x/y」和「活跃 x/y」
            near = [l for l in lines if 0 <= (l["y"] - name_line["y"]) <= 90]
            counts = []
            activity = None
            for l in near:
                t = (l.get("text") or "").replace(" ", "")
                m = _re.search(r"(\d+)\s*[/／]\s*(\d+)", t)
                if not m:
                    continue
                a, b = int(m.group(1)), int(m.group(2))
                if "活跃" in t:
                    activity = (a, b)
                else:
                    counts.append((a, b))
            # 同行的前往按钮（y 最接近）
            go = None
            if gos:
                go = min(gos, key=lambda g: abs(g["y"] - name_line["y"]))
                if abs(go["y"] - name_line["y"]) > 90:
                    go = None
            cnt = counts[0] if counts else None
            tasks.append({"name": name, "count": cnt, "activity": activity, "go": go})
        return tasks

    def dump_tasks(self) -> str:
        tasks = self.read_panel_tasks()
        out = []
        for t in tasks:
            out.append(f"{t['name']}: 次数={t['count']} 活跃={t['activity']} 前往={ (int(t['go']['x']), int(t['go']['y'])) if t['go'] else None}")
        return " | ".join(out)

    # ---------- 断线恢复（关键） ----------
    def recover_from_disconnect(self) -> bool:
        """处理「您已与服务器断开连接，点击确认刷新游戏」→ 确定 → 重新登录进游戏。

        这是长时间挂机最常见的状态；不处理的话后续所有点击都无效。
        """
        try:
            lines = self.ocr("dc", zoom=1.7)
            text = "".join(l["text"] for l in lines)
            if not any(k in text for k in ("断开连接", "刷新游戏", "重新登录", "连接已断开")):
                return False
            log("  [断线] 检测到掉线提示，点「确定」刷新")
            btn = find(lines, "确定") or find(lines, "确认")
            if btn:
                self.click(btn)
            else:
                self.b.click_at(621, 398)
            time.sleep(8.0)          # 等页面刷新
            res = self.runner.run_flow(target="main_city", max_loops=20,
                                       account="ba21g959", password="a1234567")
            log(f"  [断线] 重新进入：ok={res.get('ok')} 用时={res.get('elapsed')}s")
            return bool(res.get("ok"))
        except Exception as e:  # noqa: BLE001
            log(f"  [断线] 恢复异常：{type(e).__name__}")
            return False

    def escape_dungeon(self, rounds: int = 10) -> bool:
        """从副本里退出来（斗魂场/杀戮之都/海神九考等）。

        用户规则：副本右上角有**图片型**退出按钮；另外结算要确认、弹窗要关。
        目标状态：回到日常面板 或 主城。
        """
        for i in range(rounds):
            if self.panel_open() or self._clean_main_city():
                return True
            # 结算界面先确认
            if self.handle_battle_result():
                continue
            lines = self.ocr(f"dungeon-exit{i}", zoom=1.8)
            text = "".join(l.get("text") or "" for l in lines)
            # 战斗中：等
            if any(w in text for w in self.BATTLE_WORDS):
                time.sleep(3.0)
                continue
            # 文本类退出按钮
            btn = self._short_button(lines, ("返回", "退出", "关闭", "离开", "确定"), y_min=60)
            if btn:
                log(f"  [副本] 点「{btn['text'][:8]}」@({btn['x']:.0f},{btn['y']:.0f})")
                self.click(btn)
                time.sleep(2.2)
                continue
            # 右上角图片型退出按钮（用户说明）
            for (x, y) in self.EXIT_ICON_POINTS:
                self.b.click_at(x, y)
                time.sleep(1.6)
                if self.panel_open() or self._clean_main_city():
                    log(f"  [副本] ✔ 右上角退出 @({x},{y})")
                    return True
                # 出现二次确认框就点掉
                l2 = self.ocr(f"dungeon-confirm{i}", zoom=1.8)
                cf = self._short_button(l2, ("确定", "确认", "离开"), y_min=120)
                if cf:
                    self.click(cf)
                    time.sleep(1.5)
                    if self.panel_open() or self._clean_main_city():
                        log("  [副本] ✔ 确认退出")
                        return True
            self.b.press_key("Escape")
            time.sleep(1.5)
        return self.panel_open() or self._clean_main_city()

    def ensure_back_to_panel(self) -> bool:
        """结算/战斗结束后强制复位：不在面板就逃生回主城再重新打开。

        踩过的坑：打完副本会跳到别的界面（海神九考/斗魂场等），
        如果直接继续做下一个任务，会一路乱点下去。
        """
        if self.panel_open():
            if self.ensure_daily_tab() and self.find_go_buttons():
                return True
            # 标签对了但没按钮 → 再切一次标签
            if self.ensure_daily_tab() and self.find_go_buttons():
                return True
            log("  [复位] 面板在但没有「前往」按钮 → 重开面板")
            self.escape_to_main_city(6)
            if self.reach_panel() and self.ensure_daily_tab():
                return bool(self.find_go_buttons())
        if self.recover_from_disconnect():
            return self.reach_panel()
        log("  [复位] 不在日常面板 → 先试副本退出")
        if self.escape_dungeon(8) and self.panel_open():
            self.ensure_daily_tab()
            return True
        log("  [复位] 副本退出未成功 → 逃生回主城")
        self.escape_to_main_city(8)
        return self.reach_panel()

    def run_daily_by_tasks(self, target: int = 120, max_rounds: int = 40) -> dict:
        """按用户给的规则逐个任务打满：

            斗魂场 10 次、魂兽森林 12 次、学院试炼 2 次（打完一次要等 5 分钟，先做别的）、
            杀戮之都 2 次、海神九考 2 次；日常面板会显示次数；活跃度到 120 即完成。
        """
        log("=== 按任务逐个执行 ===")
        done: list[str] = []
        deferred: list[str] = []
        rounds = 0
        stop = False
        # 第一轮：除了学院试炼，其余按顺序打满
        order = [t for t in self.TASK_ORDER if t != "学院试炼"]
        for task in ["学院试炼"] + order:
            if stop:
                break
            for attempt in range(20):
                if rounds >= max_rounds:
                    stop = True
                    break
                rounds += 1
                if not self.ensure_back_to_panel():
                    log(f"  [{task}] 回不到面板，跳到下一个")
                    break
                act = self.read_activity()
                if act is not None and act >= target:
                    log("  ✔ 活跃度已达标")
                    stop = True
                    break
                tasks = self.read_panel_tasks()
                t = next((x for x in tasks if x["name"] == task), None)
                if not t or not t["go"]:
                    log(f"  [{task}] 面板上没有该任务或没有「前往」")
                    break
                cnt = t["count"]
                log(f"  [{task}] 次数={cnt} 活跃={t['activity']} 活跃度={act}")
                if cnt and cnt[0] >= cnt[1]:
                    log(f"  [{task}] ✔ 次数已满 {cnt[0]}/{cnt[1]}")
                    break
                # 学院试炼：第一次打完要等 5 分钟 → 先做别的
                if task == "学院试炼" and attempt >= 1:
                    log("  [学院试炼] 有 5 分钟冷却，先做其他任务")
                    deferred.append("学院试炼")
                    break
                try:
                    ok = self.do_go_task(t["go"], timeout=150)
                except Exception as e:  # noqa: BLE001
                    log(f"  [{task}] 异常 {type(e).__name__}，尝试逃生")
                    ok = False
                    self.escape_to_main_city(6)
                log(f"  [{task}] 第 {attempt+1} 次：{'✔' if ok else '✘'}")
                done.append(f"{task}{'✔' if ok else '✘'}")
                self.ensure_back_to_panel()
        # 回头补学院试炼
        for task in deferred:
            if not self.ensure_back_to_panel():
                break
            t = next((x for x in self.read_panel_tasks() if x["name"] == task), None)
            if t and t["go"] and t["count"] and t["count"][0] < t["count"][1]:
                log(f"  [补做] {task}")
                try:
                    self.do_go_task(t["go"], timeout=150)
                except Exception:
                    pass
                done.append(f"{task}补")
        return {"done": done, "activity": self.read_activity(), "target": target}

    def needs_input_count(self) -> int:
        self._unknown_n = getattr(self, "_unknown_n", 0) + 1
        return self._unknown_n

    # ---------- 按钮识别助手 ----------
    @staticmethod
    def _short_button(lines, words, max_len=6, y_max=None, y_min=0):
        """只认短文本按钮，避免长句里出现关键词被误匹配。"""
        for w in words:
            cand = [l for l in lines if w in (l.get("text") or "")
                    and len((l.get("text") or "").strip()) <= max_len
                    and l["y"] >= y_min and (y_max is None or l["y"] <= y_max)]
            if cand:
                cand.sort(key=lambda l: (l["y"], l["x"]))
                return cand[0]
        return None

    def _find_challenge(self, lines) -> dict | None:
        cand = [l for l in lines
                if "挑战" in (l.get("text") or "") and len((l.get("text") or "").strip()) <= 6
                and 90 <= l["y"] <= 640]
        cand.sort(key=lambda l: (l["y"], l["x"]))
        return cand[0] if cand else None

    def _button_active(self, line: dict) -> bool:
        """亮色可点 / 灰色不可点。"""
        try:
            import numpy as np
            from PIL import Image
            shot = self.shot("btn")
            im = Image.open(shot).convert("RGB")
            x0 = max(0, int(line["x"])); y0 = max(0, int(line["y"]))
            x1 = min(im.width, x0 + int(max(8, line["w"]))); y1 = min(im.height, y0 + int(max(8, line["h"])))
            arr = np.asarray(im.crop((x0, y0, x1, y1)), dtype=float)
            if arr.size == 0:
                return True
            r, g, b = arr[..., 0].mean(), arr[..., 1].mean(), arr[..., 2].mean()
            lum = 0.299 * r + 0.587 * g + 0.114 * b
            mx, mn = max(r, g, b), min(r, g, b)
            sat = 0 if mx == 0 else (mx - mn) / mx
            return lum > 135 or sat > 0.22
        except Exception:
            return True

    def pair_go_rows(self, lines=None) -> list[dict]:
        """把「前往」按钮和它上方的任务名配对；礼包类任务直接跳过。

        实测：前往按钮的 y ≈ 任务名的 y + 20，所以取上方 100px 内最近的任务名。
        """
        lines = lines if lines is not None else self.ocr("rows", zoom=1.8)
        chat = ['击杀', '掉落', '成功', '合成', '成员', '号外', '获得', '强化至', '购买', '讨伐', '击败', '家族', '门派']
        names = [l for l in lines if (l.get("text") or "").strip() and l["x"] < 620
                 and not any(k in (l.get("text") or "") for k in ("活跃", "次数", "每日5点", "刷新"))
                 and not any(k in (l.get("text") or "") for k in chat)]
        gos = [l for l in lines if "前往" in (l.get("text") or "")]
        pairs = []
        for g in gos:
            cand = [n for n in names if 0 <= (g["y"] - n["y"]) <= 100]
            name = max(cand, key=lambda n: n["y"]) if cand else None
            nm = (name.get("text") if name else "").strip()
            if any(k in nm for k in ("礼包", "购买")):
                log(f"  [跳过] 「{nm}」是礼包任务（0 钻石礼包已领过）")
                continue
            if not self.allowed_task(nm):
                log(f"  [跳过] 「{nm}」不在你给的清单里，不做")
                continue
            pairs.append({"name": nm, "go": g})
        return pairs

    # ---------- 严格按收益表调度（用户指定顺序） ----------
    PLAN_ORDER = ["每日登录", "魂兽森林", "斗魂场", "杀戮之都", "海神九考",
                  "特训", "每日礼包", "魂环分解", "强化魂环", "每日强化"]

    def find_go_buttons(self) -> list[dict]:
        """用图像模板找面板上所有「前往」按钮（OCR 会漏，模板不会）。"""
        try:
            shot = self.shot("gos")
            ms = matcher.find_all(shot, GO_TPL, threshold=0.80, min_dist=20)
            return ms
        except Exception:
            return []

    def allowed_task(self, name: str) -> bool:
        """只做用户明确列出的任务；没列出来的一律不做（用户要求）。"""
        allow = {t["name"] for t in self.TASK_PLAN} | {self.BUFFER_TASK["name"]}
        return any(a in name for a in allow)

    def _find_task_go(self, name: str) -> dict | None:
        # 模板优先：先找所有「前往」按钮，再和任务名配对
        try:
            btns = self.tpl_find_all("go_button", threshold=0.80)
            if btns:
                lines = self.ocr_left_column("findrow-tpl")
                for pr in self.pair_go_rows(lines):
                    if name in pr["name"]:
                        g = pr["go"]
                        cand = [b for b in btns if abs(b["y"] - g["y"]) <= 25]
                        if cand:
                            b0 = cand[0]
                            return {"x": b0["x"], "y": b0["y"], "w": 68, "h": 26, "from": "tpl"}
        except Exception:
            pass
        """按任务名找「前往」按钮。

        优先：图像模板找到所有「前往」→ 与任务名按 y 配对（OCR 漏读也能找到）。
        兜底：任务名 y + 固定列 x=726。
        """
        lines = self.ocr("findrow", zoom=1.8)
        # 优先：把每一行任务名和它自己的「前往」配对（避免"点斗魂场进了礼包商店"）
        try:
            for pr in self.pair_go_rows(lines):
                if name in pr["name"]:
                    g = pr["go"]
                    return {"x": g["x"], "y": g["y"], "w": 68, "h": 26, "from": "pair"}
        except Exception:
            pass
        chat = ("击杀", "掉落", "成功", "合成", "成员", "号外", "获得", "强化至", "购买", "讨伐", "击败", "家族", "门派")
        name_lines = [l for l in lines
                      if name in (l.get("text") or "") and l["x"] < 620 and 100 < l["y"] < 620
                      and not any(k in (l.get("text") or "") for k in chat)]
        # 行标签在 x≈543 的中列；x<520 的多是提示/说明文字，优先排除
        row_labels = [l for l in name_lines if 500 <= l["x"] <= 620]
        if row_labels:
            name_lines = row_labels
        buttons = self.find_go_buttons()
        if name_lines and buttons:
            nl = max(name_lines, key=lambda l: l["y"])
            cand = [b for b in buttons if 0 <= (b["y"] - nl["y"]) <= 70]
            if cand:
                b = min(cand, key=lambda b: abs(b["y"] - nl["y"]))
                return {"x": b["x"], "y": b["y"], "w": 68, "h": 26, "from": "template"}
        if name_lines:
            nl = max(name_lines, key=lambda l: l["y"])
            return {"x": 726, "y": nl["y"] + 21, "w": 60, "h": 30, "from": "name+offset"}
        return None

    def _do_task_times(self, name: str, times: int) -> int:
        """把一个任务打到指定次数，返回实际完成次数。"""
        done = 0
        for i in range(times):
            if getattr(self, "diamond_alert", False):
                log(f"  [{name}] ⛔ 已中止（花钻石保护）")
                break
            if not self.ensure_back_to_panel():
                log(f"  [{name}] 回不到面板，停止")
                break
            go = self._find_task_go(name)
            if not go:
                log(f"  [{name}] 面板上没有「前往」（可能已完成）")
                break
            log(f"  [{name}] 第 {i+1}/{times} 次")
            try:
                ok = self.do_go_task(go, timeout=300)
            except Exception as e:  # noqa: BLE001
                log(f"  [{name}] 异常 {type(e).__name__}，逃生")
                ok = False
                self.escape_to_main_city(6)
            if ok:
                done += 1
            else:
                log(f"  [{name}] 本次失败，停止该任务")
                break
            time.sleep(1.0)
        return done

    # ---------- 魂兽森林专用流程（从上到下逐行选关挑战） ----------
    HUNT_ROW_KEYS = ("边缘", "外围")
    HUNT_LOCK_KEY = "达到"

    def _bright_challenge(self, lines):
        """在画面里找**亮色**的挑战按钮（灰色不可点）。模板优先。"""
        try:
            r = self.tpl_find("challenge_button", threshold=0.92)
            if r:
                return {"x": r["x"], "y": r["y"], "text": "挑战", "score": r.get("score")}
        except Exception:
            pass
        cands = [l for l in lines
                 if "挑战" in (l.get("text") or "") and len((l.get("text") or "").strip()) <= 4
                 and 90 <= l["y"] <= 640]
        cands.sort(key=lambda l: l["y"])
        for c in cands:
            if self._button_active(c):
                return c
        return None

    def _hunt_rows(self, lines):
        """关卡行（从上到下），排除锁定行。"""
        rows = []
        for l in lines:
            t = (l.get("text") or "").strip()
            if not t or any(k not in t for k in self.HUNT_ROW_KEYS):
                continue
            if self.HUNT_LOCK_KEY in t:
                continue
            if not (80 <= l["y"] <= 660):
                continue
            rows.append(l)
        rows.sort(key=lambda l: l["y"])
        return rows

    def _hunt_remain(self, lines=None) -> int | None:
        """读魂兽森林「挑战次数 x/12」，返回剩余次数。"""
        lines = lines if lines is not None else self.ocr("hunt-remain", zoom=1.8)
        for l in lines:
            t = (l.get("text") or "").replace(" ", "")
            import re as _re
            m = _re.search(r"(\d{1,2})\s*/\s*12", t)
            if m:
                return int(m.group(1))
        for l in lines:
            t = (l.get("text") or "").replace(" ", "")
            if "挑战次数" in t:
                import re as _re
                m = _re.search(r"(\d{1,2})", t)
                if m:
                    return int(m.group(1))
        return None

    def _hunt_finish_settle(self, timeout: float = 120.0) -> bool:
        """等战斗结束并点结算确认（高倍速下战斗很快，超时不用太长）。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.handle_battle_result():
                return True
            lines = self.ocr("hunt-wait", zoom=1.6)
            text = "".join(l["text"] for l in lines)
            if any(w in text for w in self.BATTLE_WORDS):
                time.sleep(3.0)
                continue
            if any(w in text for w in self.LOADING_WORDS):
                time.sleep(2.0)
                continue
            # 回到关卡列表（有挑战按钮）也算结束
            if self._bright_challenge(lines) or self._hunt_rows(lines):
                return True
            time.sleep(2.0)
        return False

    def _hunt_open_level_list(self, rounds: int = 3) -> bool:
        """展开魂兽森林的关卡列表。

        实测：关卡列表默认是**折叠**的（显示「落日森林边缘（一）（100年魂兽）^」一行），
        点这一行才会展开出 一/二/三、外围（一/二/三） 等行。
        """
        for i in range(rounds):
            lines = self.ocr(f"hunt-list{i}", zoom=1.8)
            if self._hunt_rows(lines):
                return True
            # 只认 y>60 的关卡行/标题（y<60 是页面标题「魂兽森林」，点了没用）
            cand = [l for l in lines if l["y"] > 60 and
                    any(k in (l.get("text") or "") for k in ("落日", "边缘", "外围", "森林"))]
            cand.sort(key=lambda l: l["y"])
            if cand:
                log(f"  [魂兽森林] 展开关卡列表「{cand[0]['text'][:12]}」@({cand[0]['x']:.0f},{cand[0]['y']:.0f})")
                self.click(cand[0])
                time.sleep(1.8)
                continue
            # 兜底：点折叠行附近的固定位置
            for (x, y) in ((527, 102), (600, 105), (527, 160)):
                self.b.click_at(x, y)
                time.sleep(1.2)
                if self._hunt_rows(self.ocr("hunt-list-fixed", zoom=1.8)):
                    log(f"  [魂兽森林] ✔ 展开成功 @({x},{y})")
                    return True
        return bool(self._hunt_rows(self.ocr("hunt-list-final", zoom=1.8)))

    def _hunt_reenter(self) -> bool:
        """战斗后状态丢失（列表消失/滑没了）时，重新从日常面板「前往」进入关卡列表。"""
        log("  [魂兽森林] 状态丢失 → 先尝试重新打开选关列表")
        if self._hunt_open_level_list(2):
            log("  [魂兽森林] ✔ 选关列表已恢复")
            return True
        # 先试退出按钮（副本标题栏 ×）→ 回面板再重进
        if self.tpl_click("hunt_exit", threshold=0.88):
            time.sleep(2.0)
            log("  [魂兽森林] 退出按钮 → 回面板重进")
        for _ in range(5):
            lines = self.ocr("hunt-exit", zoom=1.6)
            if self._hunt_rows(lines) or self._bright_challenge(lines):
                return True
            btn = self._short_button(lines, ("返回", "关闭", "退出"), y_min=80)
            tpl_back = self.tpl_find("back_button", threshold=0.85) if not btn else None
            if tpl_back:
                btn = {"x": tpl_back["x"], "y": tpl_back["y"], "text": "返回(模板)"}
            if btn:
                self.click(btn)
            else:
                self.b.press_key("Escape")
            time.sleep(2.0)
        if not self.ensure_back_to_panel():
            return False
        go = self._find_task_go("魂兽森林")
        if not go:
            log("  [魂兽森林] 面板上没有「前往」了")
            return False
        self.click(go)
        time.sleep(3.5)
        for _ in range(6):
            lines = self.ocr("hunt-reenter", zoom=1.8)
            if self._hunt_rows(lines) or self._bright_challenge(lines):
                log("  [魂兽森林] ✔ 已重新进入关卡列表")
                return True
            time.sleep(2.0)
        return False

    def do_hunt_forest(self, times: int = 12) -> int:
        """魂兽森林：逐行选关 → 亮的挑战 → 打完再回来。返回完成场次。"""
        done = 0
        log(f"  [魂兽森林] 开始，目标 {times} 场")
        # 等「挑战/关卡行」真正出现（只看 OCR 行数会误判：标题+聊天也算 3 行）
        ready = False
        for _w in range(20):
            lines0 = self.ocr("hunt-wait-load", zoom=1.7)
            text0 = "".join(l.get("text") or "" for l in lines0)
            if self._hunt_rows(lines0) or self._bright_challenge(lines0) or "挑战次数" in text0:
                ready = True
                break
            time.sleep(1.2)
        if not ready:
            log("  [魂兽森林] 关卡列表没加载出来 → 下滑一次再等")
            self.b.scroll(260)
            time.sleep(2.0)
        log(f"  [魂兽森林] 场景就绪={ready}，开始选关")
        # 开局就读挑战次数：0 次直接收工（避免点挑战引发买次数弹窗）
        remain0 = self._hunt_remain(self.ocr("hunt-remain-top", zoom=2.0))
        if remain0 is not None and remain0 <= 0:
            log(f"  [魂兽森林] 挑战次数为 {remain0} → 直接退出，不挑战")
            self.tpl_click("hunt_exit", threshold=0.88)
            time.sleep(1.5)
            return 0
        log(f"  [魂兽森林] 剩余挑战次数={remain0}")
        for i in range(times):
            ok = False
            stuck = 0
            for attempt in range(10):
                lines = self.ocr(f"hunt{i}-{attempt}", zoom=1.8)

                # 1) 有亮的挑战 → 直接打
                ch = self._bright_challenge(lines)
                if ch:
                    # ★ 硬保护：挑战次数为 0 时绝对不能点（会弹花钻石买次数）
                    remain = self._hunt_remain(lines)
                    if remain is not None and remain <= 0:
                        log(f"  [魂兽森林] 挑战次数已用完（{remain}）→ 停止，不买次数")
                        return done
                    if self.money_dialog(lines):
                        log("  [魂兽森林] 出现花钱弹窗 → 停止")
                        return done
                    log(f"  [魂兽森林] 点挑战 @({ch['x']:.0f},{ch['y']:.0f})（剩余次数={remain}）")
                    self.click(ch)
                    # 确认框可能 1~8 秒后才出现：轮询找它（以前只等 2 秒，漏了就白等 5 分钟）
                    clicked_ok = False
                    for _w in range(8):
                        time.sleep(1.0)
                        l2 = self.ocr("hunt-confirm", zoom=1.8)
                        t2 = "".join(l.get("text") or "" for l in l2)
                        cf = self._short_button(l2, ("确定", "确认"), y_min=120)
                        if cf:
                            log(f"  [魂兽森林] 点「{cf['text'][:6]}」")
                            self.click(cf)
                            clicked_ok = True
                            time.sleep(2.0)
                            break
                        # 已经在加载/战斗：说明挑战开始了
                        if any(w in t2 for w in self.LOADING_WORDS) or any(w in t2 for w in self.BATTLE_WORDS):
                            clicked_ok = True
                            break
                        # 倍速高时战斗可能几秒就结束，结算界面已经出来了
                        if self.is_battle_win() or self.is_settlement() or any(
                                k in t2 for k in ("被击败", "战败", "挑战失败")):
                            clicked_ok = True
                            break
                    if not clicked_ok:
                        log("  [魂兽森林] 点挑战后没反应 → 再点一次")
                        self.click(ch)
                        time.sleep(3.0)
                    if self._hunt_finish_settle():
                        ok = True
                        done += 1
                        log(f"  [魂兽森林] ✔ 第 {done} 场完成")
                        time.sleep(2.0)
                    else:
                        stuck += 1
                    break

                # 2) 没亮挑战 → 逐行选关（每次点一行，下一轮再看有没有挑战）
                rows = self._hunt_rows(lines)
                if rows:
                    row = rows[min(attempt, len(rows) - 1)]
                    log(f"  [魂兽森林] 选关「{row['text'][:14]}」@({row['x']:.0f},{row['y']:.0f})")
                    self.click(row)
                    time.sleep(1.8)
                    stuck = 0
                    continue

                # 3) 什么都没有 → 先尝试打开选关列表
                if attempt % 3 == 1 and self._hunt_open_level_list(1):
                    stuck = 0
                    continue
                stuck += 1
                if attempt % 2 == 0:
                    log("  [魂兽森林] 没有关卡行 → 上滑回顶")
                    self.b.scroll(-320)
                else:
                    log("  [魂兽森林] 没有关卡行 → 下滑查找")
                    self.b.scroll(320)
                time.sleep(1.5)
                if stuck >= 3:
                    if self._hunt_reenter():
                        stuck = 0
                        continue
                    break
            if not ok:
                log("  [魂兽森林] 本次没打成功，停止")
                break
        # 退出：优先点副本标题栏的 × （退出按钮），比逃生快很多
        if self.tpl_click("hunt_exit", threshold=0.88):
            time.sleep(2.0)
            log("  [魂兽森林] 已用退出按钮离开副本")
        elif self.tpl_click("back_button", threshold=0.88):
            time.sleep(1.8)
            log("  [魂兽森林] 已点返回离开")
        else:
            back = find(self.ocr("hunt-back", zoom=1.7), "返回")
            if back:
                self.click(back)
                time.sleep(1.5)
        return done

    def run_plan(self, target: int | None = None) -> dict:
        """按用户指定的顺序执行：先进游戏打一次学院试炼，最后差活跃度再补学院试炼。"""
        target = target or self.TARGET_ACTIVITY
        report = []
        if not self.ensure_back_to_panel():
            return {"ok": False, "reason": "打不开日常面板"}

        # 0) 先领奖（每日登录等）
        for _ in range(5):
            lines = self.ocr("claim", zoom=1.8)
            claims = find_all(lines, "领取")
            if not claims:
                break
            claims.sort(key=lambda l: l["y"])
            log(f"  [领奖] 点「领取」@({claims[0]['x']:.0f},{claims[0]['y']:.0f})")
            self.click(claims[0])
            time.sleep(2.0)
        act = self.read_activity()
        log(f"  [计划] 领奖后活跃度={act}")
        report.append(("领奖", act))

        # 1) 先进游戏打一次学院试炼
        n = self._do_task_times("学院试炼", 1)
        report.append(("学院试炼#1", n))

        # 2) 按顺序做其余任务
        for name in self.PLAN_ORDER:
            if name == "每日登录":
                continue
            item = next((t for t in self.TASK_PLAN if t["name"] == name), None)
            if not item:
                continue
            times = item["times"]
            act = self.read_activity()
            if act is not None and act >= target:
                log(f"  ✔ 活跃度 {act} 已达标，停止")
                break
            if name == "每日礼包":
                log("  [跳过] 每日礼包（0 钻石礼包今天已买）")
                report.append((name, "跳过"))
                continue
            if name == "魂兽森林":
                go = self._find_task_go("魂兽森林")
                if go:
                    log(f"  [魂兽森林] 前往 @({go['x']:.0f},{go['y']:.0f})")
                    self.click(go)
                    time.sleep(3.0)
                n = self.do_hunt_forest(times)
                self.ensure_back_to_panel()
            else:
                n = self._do_task_times(name, times)
            report.append((name, n))
            if getattr(self, "diamond_alert", False):
                log("  ⛔ 检测到花钻石操作 → 立即中止整轮运行")
                break

        # 3) 最后若还差活跃度 → 补一次学院试炼
        act = self.read_activity()
        log(f"  [计划] 主任务做完，活跃度={act}")
        if act is None or act < target:
            log("  [补] 还差活跃度 → 补第二次学院试炼")
            n = self._do_task_times("学院试炼", 1)
            report.append(("学院试炼#2", n))
            act = self.read_activity()
        # 4) 仍不达标 → 斗罗之路容错
        if act is None or act < target:
            log("  [补] 仍不达标 → 斗罗之路（容错 +5）")
            n = self._do_task_times("斗罗之路", 1)
            report.append(("斗罗之路", n))
            act = self.read_activity()
        return {"ok": True, "activity": act, "target": target, "report": report}

    def run_by_rows(self, target: int = 120, max_rounds: int = 30) -> dict:
        """按面板行逐个做任务，直到活跃度达标或没有可做的任务。"""
        done = []
        for r in range(max_rounds):
            if not self.ensure_back_to_panel():
                break
            act = self.read_activity()
            log(f"  [调度] 活跃度={act}/{target}（第 {r+1} 轮）")
            if act is not None and act >= target:
                log("  ✔ 活跃度已达标")
                break
            self.guard()
            lines = self.ocr(f"rows{r}", zoom=1.8)
            claims = find_all(lines, "领取")
            if claims:
                claims.sort(key=lambda l: l["y"])
                log(f"  [调度] 领奖 @({claims[0]['x']:.0f},{claims[0]['y']:.0f})")
                self.click(claims[0])
                time.sleep(2.0)
                done.append("领取")
                continue
            pairs = self.pair_go_rows(lines)
            if not pairs:
                log("  [调度] 没有可做的任务了")
                break
            p0 = pairs[0]
            log(f"  [调度] 任务「{p0['name']}」")
            try:
                ok = self.do_go_task(p0["go"], timeout=300)
            except Exception as e:  # noqa: BLE001
                log(f"  [调度] 异常 {type(e).__name__}，逃生")
                ok = False
                self.escape_to_main_city(6)
            done.append(f"{p0['name']}{'✔' if ok else '✘'}")
            time.sleep(1.0)
        return {"done": done, "activity": self.read_activity(), "target": target}

    def handle_battle_result(self) -> bool:
        """处理战斗结算：**胜利**和**失败**都要点确认。

        踩过的坑：只识别「战斗胜利」模板，战斗失败时界面是「您被XX击败了」，
        于是干等 5 分钟超时——实际上那是另一个结算界面。
        """
        win = self.is_battle_win()
        settle = self.is_settlement()
        defeat = False
        lines = []
        # 先用 Laya 极速找「确认」按钮（结算界面通常在场景树里）
        hit = self.laya_click_word(("确认", "确定"))
        if hit:
            log(f"  [结算] Laya 命中「{hit['text'][:6]}」@({hit['x']},{hit['y']}) → 已点击")
            time.sleep(2.0)
            for _ in range(4):
                t = "".join(self.laya_texts())
                if not any(k in t for k in ("确认", "被击败", "战败", "战斗胜利")):
                    log("  [结算] ✔ 已离开结算界面（Laya 校验）")
                    return True
                time.sleep(1.0)
        if not (win or settle):
            lines = self.ocr("result-detect", zoom=1.7)
            text = "".join(l.get("text") or "" for l in lines)
            defeat = any(k in text for k in ("被击败", "战败", "挑战失败", "失败了", "您被"))
            if not defeat:
                return False
            log("  [结算] 检测到战斗失败界面")
        for attempt in range(3):
            if lines and not (win or settle):
                cf = self._short_button(lines, ("确认", "确定"), y_min=200)
                if cf:
                    log(f"  [结算] 点「{cf['text'][:8]}」@({cf['x']:.0f},{cf['y']:.0f})")
                    self.click(cf)
                    time.sleep(2.5)
            else:
                lines = self.ocr(f"result{attempt}", zoom=1.8)
                btn = None
                for w in ("确认", "确定"):
                    cand = [l for l in lines if w in (l.get("text") or "")
                            and len((l.get("text") or "").strip()) <= 10 and l["y"] > 300]
                    if cand:
                        cand.sort(key=lambda l: l["y"])
                        btn = cand[0]
                        break
                if btn:
                    log(f"  [结算] 点「{btn['text'][:8]}」@({btn['x']:.0f},{btn['y']:.0f})")
                    self.click(btn)
                    time.sleep(2.5)
                else:
                    log("  [结算] OCR 没找到确认按钮 → 按 Enter")
                    self.b.press_key("Enter")
                    time.sleep(2.5)
            for _ in range(5):
                if not (self.is_battle_win() or self.is_settlement()):
                    # 失败界面没有模板，用 OCR 再确认一次
                    t = "".join(l.get("text") or "" for l in self.ocr("result-check", zoom=1.6))
                    if not any(k in t for k in ("被击败", "战败", "挑战失败")):
                        log("  [结算] ✔ 已离开结算界面")
                        return True
                time.sleep(1.0)
        return False

    def _confirm_settlement(self, max_try: int = 3) -> bool:
        """点结算「确认」并等画面变化；点一次后不立即重复点（这是之前连点 25 次的根因）。"""
        for i in range(max_try):
            tpl = self.is_settlement()
            if not tpl:
                return True
            log(f"  [结算] 点确认（第 {i+1} 次）@({tpl['x']},{tpl['y']})")
            self.b.click_at(tpl["x"], tpl["y"])
            for _ in range(6):
                time.sleep(1.0)
                if not self.is_settlement():
                    log("  [结算] ✔ 画面已切换")
                    return True
        log("  [结算] 点了 3 次仍未切换 → 试 Enter")
        self.b.press_key("Enter")
        time.sleep(2.0)
        return not self.is_settlement()

    def do_go_task(self, go_line: dict, timeout: float = 300.0) -> bool:
        """执行一个「前往」任务（录屏还原的真实流程）。

        流程：前往 → 选关/挑战 → 确认框 → 自动战斗（约 40 秒）→ 结算「确认（N）」→ 回到面板
        规则：
          - 战斗/加载期间不点任何东西，只等（斗魂场不能退出）
          - 灰色挑战不可点，滑动找亮的
          - 结算用按钮模板判定（OCR 不可靠）
          - 特训只点「免费特训」
          - 不认识且非战斗/加载 → 存截图暂停询问
        """
        log(f"  [前往] 点 ({go_line['x']:.0f},{go_line['y']:.0f})")
        self.click(go_line)
        time.sleep(2.0)
        deadline = time.time() + timeout
        idle = 0
        unknown = 0
        settle_clicks = 0
        while time.time() < deadline and idle < 120:
            # 结算：模板判定最可靠
            if self.is_battle_win() or self.is_settlement():
                if self.handle_battle_result():
                    log("  [前往] 结算处理完成，继续")
                else:
                    path = self.shot(f"unknown-{self.needs_input_count()}")
                    self.needs_input = path
                    log(f"  ❓ 结算界面卡住，已保存截图：{path}")
                    return False
                continue
            self.guard()
            lines = self.ocr("go", zoom=1.8)
            text = "".join(l["text"] for l in lines)
            low = ocr_mod.brightness(self.shot("gob")) or 100

            # 礼包/商城（含钻石购买按钮）→ 立即返回，绝不点击任何购买
            if ("礼包" in text or "特惠" in text) and ("购买" in text or "钻石" in text or "特惠礼包" in text):
                log("  [前往] ⚠ 进入礼包商店 → 直接返回（不碰购买按钮）")
                self.b.click_at(480, 676)
                time.sleep(1.8)
                return False

            # 回到面板 = 完成
            if "每日必做" in text or ("前往" in text and "活跃" in text and "确认" not in text):
                log("  [前往] ✔ 已回到面板")
                return True

            # 强化/打造面板（每日强化）：点一次大「强化」按钮，然后返回
            if any(k in text for k in ("强化属性", "强化等级", "强化规则")):
                big = [l for l in lines if "强化" in (l.get("text") or "")
                       and 500 < l["y"] < 640 and len((l.get("text") or "")) <= 4]
                if big:
                    log(f"  [前往] 强化面板 → 点「强化」一次 @({big[0]['x']:.0f},{big[0]['y']:.0f})")
                    self.click(big[0])
                    time.sleep(2.5)
                back = find(lines, "返回")
                if back:
                    log("  [前往] 强化完 → 返回")
                    self.click(back)
                    time.sleep(1.8)
                return True

            # 特训面板（只点免费）
            if "大师定制" in text or "免费特训" in text or "特训结算" in text:
                log("  [前往] 进入特训面板")
                self.do_training()
                return True

            # 战斗进行中：只等
            if any(w in text for w in self.BATTLE_WORDS):
                idle += 1
                log(f"  [前往] 战斗中…（不点击）")
                time.sleep(3.0)
                continue
            if any(w in text for w in self.LOADING_WORDS):
                log("  [前往] 加载中…")
                time.sleep(2.0)
                continue

            # 斗魂场
            m = self._short_button(lines, ("匹配对手",), max_len=6)
            if m:
                log("  [前往] 斗魂场 → 匹配对手")
                self.click(m)
                # 等匹配中/战斗开始；期间不要再点匹配（否则会取消匹配）
                for _w in range(10):
                    time.sleep(2.0)
                    t2 = "".join(l.get("text") or "" for l in self.ocr("dd-wait", zoom=1.6))
                    if any(k in t2 for k in ("取消匹配", "匹配中", "正在匹配", "倒计时", "对手")):
                        log("  [前往] 匹配已开始 → 等待")
                        break
                    if any(k in t2 for k in self.BATTLE_WORDS) or any(k in t2 for k in ("被击败", "战斗胜利", "确认")):
                        log("  [前往] 已进入战斗/结算")
                        break
                continue

            # 海神九考
            single = self._short_button(lines, ("单人进入",), max_len=6)
            if single:
                log("  [前往] 海神九考 → 单人进入")
                self.click(single)
                time.sleep(2.5)
                continue

            # 魂环分解：一键分解一次
            if "魂环分解" in text or "一键分解" in text:
                one = self._short_button(lines, ("一键分解", "分解"), max_len=8)
                if one:
                    log(f"  [前往] 魂环分解 → 「{one['text']}」（只点一次）")
                    self.click(one)
                    time.sleep(2.5)
                    continue
                back = find(lines, "返回") or find(lines, "关闭")
                if back:
                    self.click(back)
                    time.sleep(1.5)
                    continue

            # 确认框
            if any(w in text for w in self.CONFIRM_WORDS):
                confirm = self._short_button(lines, ("确定", "确认"), y_min=120)
                if confirm:
                    log(f"  [前往] 确认「{confirm['text']}」")
                    self.click(confirm)
                    time.sleep(3.0)
                    continue

            # 结算/胜利的 OCR 兜底
            settle = next((l for l in lines if "确认" in (l.get("text") or "")
                           and len((l.get("text") or "").strip()) <= 10), None)
            if settle and (low < 45 or "经验" in text or "获得" in text or "胜利" in text or "击败" in text):
                log(f"  [前往] 结算（OCR）→ 确认")
                self.click(settle)
                time.sleep(2.5)
                continue

            # 挑战按钮
            ch = self._find_challenge(lines)
            if ch:
                if self._button_active(ch):
                    log(f"  [前往] 挑战 → 点击 @({ch['x']:.0f},{ch['y']:.0f})")
                    self.click(ch)
                    time.sleep(3.0)
                    continue
                log(f"  [前往] 灰色挑战 → 下滑找亮的")
                self.b.scroll(240)
                time.sleep(1.5)
                continue

            # 选关行
            row = None
            for kw in ("落日森林", "森林边缘", "森林外围", "杀戮之都", "斗魂场", "海神九考"):
                row = find(lines, kw)
                if row and row["y"] > 80:
                    break
                row = None
            if row:
                log(f"  [前往] 选关「{row['text'][:12]}」")
                self.click(row)
                time.sleep(2.0)
                continue

            # 顶部退出
            ex = self._short_button(lines, ("退出", "离开"), y_max=140)
            if ex:
                log(f"  [前往] 退出「{ex['text']}」")
                self.click(ex)
                time.sleep(2.0)
                continue

            # 无按钮：亮度正常=战斗中/走路，耐心等（战斗可长达 2~3 分钟）
            if low > 78:
                idle += 1
                if idle % 10 == 0:
                    log(f"  [前往] 战斗中…（已等 {idle*3}s）")
                time.sleep(3.0)
                continue
            # ★ 回到主城 = 任务其实已结束（副本打完会回主城，之前误判成"未知界面"）
            if self._clean_main_city():
                log("  [前往] ✔ 已回到主城（任务结束）")
                return True
            # 回到日常面板也算完成
            if "每日必做" in text or ("前往" in text and "活跃" in text):
                log("  [前往] ✔ 已回到日常面板")
                return True
            unknown += 1
            if unknown >= 6 and unknown % 3 == 0:
                log("  [前往] 长时间无按钮 → 按 Esc 尝试关闭浮层")
                self.b.press_key("Escape")
                time.sleep(1.0)
            if unknown >= 12:
                path = self.shot(f"unknown-{self.needs_input_count()}")
                self.needs_input = path
                log(f"  ❓ 无法识别的界面，已保存截图：{path}")
                return False
            log(f"  [前往] 未识别面板（{unknown}/4），等 2 秒")
            time.sleep(2.0)
        log("  [前往] 超时")
        return self.panel_open()

    def run_to_activity(self, target: int = 120, max_steps: int = 12) -> dict:
        """循环做任务，直到活跃度达到目标（用户要求：做到 120 即可）。"""
        done = []
        for step in range(max_steps):
            if not self.ensure_back_to_panel():
                log("  [活跃度] 无法回到面板，退出循环")
                break
            act = self.read_activity()
            log(f"  [活跃度] 当前 = {act} / 目标 {target}（第 {step+1} 轮）")
            if act is not None and act >= target:
                log("  ✔ 活跃度已达标")
                break
            self.guard()
            lines = self.ocr(f"act{step}", zoom=1.8)
            claims = find_all(lines, "领取")
            if claims:
                claims.sort(key=lambda l: l["y"])
                log(f"  [活跃度] 点「领取」@({claims[0]['x']:.0f},{claims[0]['y']:.0f})")
                self.click(claims[0])
                time.sleep(2.0)
                done.append("领取")
                continue
            gos = find_all(lines, "前往")
            if not gos:
                log("  [活跃度] 面板上没有「前往」了，可能任务都做完了")
                break
            gos.sort(key=lambda l: l["y"])
            ok = self.do_go_task(gos[0], timeout=150)
            done.append("前往" + ("✔" if ok else "✘"))
            # 关键：每个任务后强制复位
            self.ensure_back_to_panel()
            time.sleep(1.0)
        final = self.read_activity()
        return {"steps": done, "activity": final, "target": target}

    # ---------- 主流程 ----------
    def run(self) -> dict:
        self.runner.open()
        res = self.runner.run_flow(target="main_city", max_loops=25,
                                   account="ba21g959", password="a1234567")
        log(f"到主城 ok={res.get('ok')} {res.get('elapsed')}s")
        time.sleep(5)          # 机器慢时给渲染器缓一口气，避免截图超时
        self.b = self.runner.browser
        self.ctx = GameContext(self.b, self.runner.tools, self.prof, self.out, verbose=False)

        self.normalize_state()
        if not self.reach_panel():
            return {"ok": False, "reason": "打不开每日必做面板"}
        self.ensure_daily_tab()
        claimed = self.claim_all()
        after = self.shot("panel-after")
        lines = ocr_mod.ocr(after, zoom=1.8, psm=11, use_cache=False).get("lines", [])
        log("领取后面板内容：")
        for l in lines[:20]:
            print(f"   ({l['x']:4.0f},{l['y']:3.0f}) {l['text'][:26]}")
        back_ok = self.close_panel()
        return {"ok": True, "claimed": len(claimed), "items": claimed,
                "back_to_main_city": back_ok, "diamond_blocked": self.diamond_blocked}

    def close(self, keep_alive: bool = True):
        # 默认保留 Chrome：下一个脚本能直接附着，省掉 1~3 分钟的启动+登录
        self.runner.close(keep_alive=keep_alive)


if __name__ == "__main__":
    bot = DailyExec()
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--close", action="store_true", help="跑完关掉浏览器（默认保留给下一个脚本复用）")
    args = ap.parse_args()
    try:
        print(bot.run())
    finally:
        bot.close(keep_alive=not args.close)
