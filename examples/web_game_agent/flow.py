#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
flow.py —— 状态机 v2（依据实测录制的 6 个页面编写，不靠猜）

录制得到的真实页面（outputs/pages-*/index.md）：

    #1 手机绑定弹窗   DOM 含「跳过绑定」            → 点「跳过绑定」
    #2 空白/加载      DOM 空 + OCR 无文字           → 等 2~3 秒
    #3 公告弹窗       OCR 底部有「点击返回」        → 点它（底部条带精读）/ × / 底部中央
    #4 进入界面       OCR 含「进入游戏」「选服」    → 先点协议勾选框，再点「进入游戏」
    #5 进入过渡       只剩法律文本、没有「进入游戏」 → 等 / 点底部中央
    #6 主城           OCR 含「背包/武魂/人物/经验池」→ 关弹窗（使用/领取/×），完成

设计要点（都是踩坑换来的）：
    1. 公告的「点击返回」整屏 OCR 认不出 → **底部条带 + 灰度 + 二值化** 才认得出
    2. 「我已详细阅读并同意」OCR 常变乱码 → **协议勾选框用固定坐标**（视口已锁定，位置固定）
    3. 空白页不是主城 → 必须有 HUD 特征词（背包/武魂/人物）才算到主城
    4. 等待不算失败；点完必须重新判定状态（动作-验证闭环）
"""
from __future__ import annotations

import json
import threading
import time
from dataclasses import dataclass
from pathlib import Path

HERE_DIR = Path(__file__).resolve().parent

try:
    import matcher as _matcher
except Exception:          # 没装 numpy 时退回纯 OCR
    _matcher = None


# ============================================================================
# 页面规则（顺序 = 优先级）
# ============================================================================
STATE_RULES: list[tuple[str, list[str]]] = [
    ("login",        ["登录密码", "七里帐号", "请输入登录密码"]),
    ("bind_phone",   ["跳过绑定", "绑定您的手机号"]),
    ("announcement", ["点击返回", "点击任意处"]),
    ("entry",        ["进入游戏", "选服"]),
    ("loading",      ["加载游戏", "加载配置", "加载资源", "游戏主程序", "首次加载"]),
    # 主城特征：只用"游戏内 HUD 独有"的词，避免公告正文里出现导致误判
    # （踩过坑：公告正文里有"武魂"，曾把公告页判成主城）
    ("main_city",    ["更多", "使用", "经验池", "充值有礼", "活动福利", "黄色装备宝箱"]),
]

STATE_ACTIONS = {
    "login":        ["do_login"],
    "bind_phone":   ["skip_bind"],
    "announcement": ["close_announcement"],
    "entry":        ["agree_and_enter"],
    "loading":      ["wait_long"],
    "unknown":      ["wait_short"],
    "main_city":    ["dismiss_popup"],
}


@dataclass
class StepRecord:
    loop: int
    state: str
    evidence: str
    action: str
    result: str
    elapsed: float


class Flow:
    # 视口锁定后的固定位置（比例坐标，换分辨率也适用）
    REL_AGREE_BOX = (0.397, 0.790)     # 「我已详细阅读并同意」勾选框
    REL_ENTER_BTN = (0.468, 0.709)     # 「进入游戏」按钮（OCR 找不到时兜底）
    REL_BOTTOM_CENTER = (0.500, 0.940)  # 公告底部「点击返回」
    REL_POPUP_CLOSE = (0.640, 0.278)    # 弹窗右上角 × （按 1279x716 实测标注）

    MAIN_CITY_AFTER_UNKNOWN = 20.0     # 连续无文字画面超过这么久且已进过流程 → 主城
    GAME_STATES = {"entry", "loading", "announcement"}
    WAIT_ACTIONS = {"wait_short", "wait_long"}
    # 主城 HUD 区域（相对坐标）：右上角是元宝/金币数字，左上角是战力
    HUD_REGIONS = [(0.70, 0.00, 0.30, 0.10), (0.00, 0.00, 0.30, 0.09)]
    HUD_MIN_NUMBERS = 2                # 这两个区域里出现 ≥2 个数字，就认为 HUD 已经渲染出来

    def __init__(self, ctx, account: str = "", password: str = "", verbose: bool = True,
                 log_file: Path | None = None, heartbeat: float = 5.0,
                 max_seconds: float = 300.0) -> None:
        self.ctx = ctx
        self.account = account
        self.password = password
        self.verbose = verbose
        self.steps: list[StepRecord] = []
        self.fail_count: dict[str, int] = {}
        self.unknown_since: float | None = None
        self._ocr_cache: tuple[float, list[dict]] = (0.0, [])
        self._bottom_cache: tuple[float, list[dict]] = (0.0, [])
        self._shot: str = ""
        self._shot_at: float = 0.0
        self.visited: list[str] = []
        self.heartbeat = heartbeat
        self.max_seconds = max_seconds
        self._current_action = ""
        self._action_started = 0.0
        self._stop_hb = threading.Event()
        self.log_file = Path(log_file) if log_file else None
        self.tpl_dir = Path(HERE_DIR) / str((getattr(ctx, 'profile', {}) or {}).get('template_dir', 'templates'))
        self.tpl_threshold = float((getattr(ctx, 'profile', {}) or {}).get('template_threshold', 0.85))
        if self.log_file:
            self.log_file.parent.mkdir(parents=True, exist_ok=True)
            self.log_file.write_text("", encoding="utf-8")

    # ------------------------------------------------------------------
    def log(self, msg: str) -> None:
        line = f"[{time.strftime('%H:%M:%S')}] {msg}"
        if self.verbose:
            print(line, flush=True)
        if self.log_file:
            try:
                with self.log_file.open("a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except Exception:
                pass

    def _log(self, msg: str) -> None:
        self.log("  " + msg)

    def _start_heartbeat(self) -> None:
        def beat():
            while not self._stop_hb.wait(self.heartbeat):
                if self._current_action and self._action_started:
                    dur = time.time() - self._action_started
                    if dur >= self.heartbeat:
                        self.log(f"    [心跳] 仍在执行 {self._current_action}（已 {dur:.0f}s）")
        threading.Thread(target=beat, daemon=True).start()

    # ------------------------------------------------------------------
    def _fresh_screenshot(self, force: bool = False) -> str:
        """一次判定周期内复用同一张截图（整屏 OCR 和底部条带 OCR 用同一张，省一次截图）。"""
        now = time.time()
        if not force and self._shot and now - self._shot_at < 1.2:
            return self._shot
        self._shot = self.ctx.screenshot("flow")
        self._shot_at = now
        return self._shot

    def ocr_lines(self, force: bool = False) -> list[dict]:
        now = time.time()
        if not force and self._ocr_cache[1] and now - self._ocr_cache[0] < 1.2:
            return self._ocr_cache[1]
        shot = self._fresh_screenshot(force=force)
        lines = self.ctx.ocr_lines_of(shot) or []
        self._ocr_cache = (time.time(), lines)
        return lines

    def ocr_bottom(self, force: bool = False) -> list[dict]:
        """底部条带精读 —— 公告的「点击返回」靠这个才认得出。"""
        now = time.time()
        if not force and self._bottom_cache[1] and now - self._bottom_cache[0] < 1.2:
            return self._bottom_cache[1]
        shot = self._fresh_screenshot(force=False)   # 复用同一张截图
        lines = self.ctx.ocr_bottom(shot) or []      # 坐标已是整屏坐标（由 ocr() 换算过）
        self._bottom_cache = (time.time(), lines)
        return lines

    # ------------------------------------------------------------------
    def match(self, tpl_name: str) -> dict | None:
        """在当前画面上找模板。返回 {ok,x,y,score} 或 None。"""
        if _matcher is None:
            return None
        path = self.tpl_dir / tpl_name
        if not path.exists():
            return None
        try:
            shot = self._fresh_screenshot()
            return _matcher.find_template(shot, path, threshold=self.tpl_threshold)
        except Exception as e:  # noqa: BLE001
            self.log(f"    [模板] {tpl_name} 出错：{type(e).__name__}: {e}")
            return None

    # ------------------------------------------------------------------
    def _dom_visible(self, key: str) -> bool:
        """DOM 里含 key 的元素是否**真的可见**。

        踩过的坑：登录页 DOM 里带着隐藏的「跳过绑定」节点，直接判断文本会把登录页
        误判成绑定页，然后疯狂点一个不存在的按钮，最后放弃。
        """
        js = """
(() => {
  const want = %s;
  for (const el of document.querySelectorAll('*')) {
    const t = (el.textContent || '').trim();
    if (!t || (t !== want && !(t.includes(want) && t.length < want.length + 30))) continue;
    const st = getComputedStyle(el);
    if (st.display === 'none' || st.visibility === 'hidden' || parseFloat(st.opacity) === 0) continue;
    const r = el.getBoundingClientRect();
    if (r.width > 1 && r.height > 1) return true;
  }
  return false;
})()
""" % json.dumps(key, ensure_ascii=False)
        try:
            return bool(self.ctx.eval_js(js))
        except Exception:
            return True          # 查不了就当可见，保持旧行为

    def detect(self) -> tuple[str, str]:
        dom = (self.ctx.dom_text() or "")
        for name, keys in STATE_RULES:
            hit = next((k for k in keys if k in dom), None)
            if hit and self._dom_visible(hit):
                return name, f"DOM 含「{hit}」(可见)"

        # 模板规则：比 OCR 稳（图标/文字都能匹配），优先于 OCR
        for state, tpls in ((getattr(self.ctx, "profile", {}) or {}).get("state_templates") or {}).items():
            for t in tpls:
                r = self.match(t)
                if r and r.get("ok"):
                    return state, f"模板 {t} 命中 {r['score']:.2f} @({r['x']},{r['y']})"

        lines = self.ocr_lines()
        text = "".join(l["text"] for l in lines)
        for name, keys in STATE_RULES:
            hit = next((k for k in keys if k in text), None)
            if hit:
                return name, f"OCR 含「{hit}」"

        # 整屏没命中 → 底部条带再试一次（公告页专用）
        bottom = self.ocr_bottom()
        btext = "".join(l["text"] for l in bottom)
        for name, keys in STATE_RULES:
            hit = next((k for k in keys if k in btext), None)
            if hit:
                return name, f"底部条带含「{hit}」"

        if not text.strip() and not btext.strip():
            return "unknown", "DOM 空 + OCR 无文字（加载中/纯 canvas）"

        # 最后一道：看 HUD 数字（右上元宝/金币、左上战力）——比等 20 秒超时准得多
        if self._in_game() and self._hud_visible():
            return "main_city", "HUD 区域识别到数字（元宝/金币/战力已渲染）"

        return "unknown", f"有文字（{len(lines)} 行）但无已知标记"

    def _in_game(self) -> bool:
        return bool(self.GAME_STATES & set(self.visited))

    def _hud_visible(self) -> bool:
        """主城 HUD 是否已渲染：看右上/左上区域里有没有数字。"""
        try:
            shot = self._fresh_screenshot()
            nums = 0
            for box in self.HUD_REGIONS:
                for ln in self.ctx.ocr_region(shot, box):
                    nums += sum(ch.isdigit() for ch in ln["text"])
            self.log(f"    [HUD] 区域内数字个数={nums}（阈值 {self.HUD_MIN_NUMBERS}）")
            return nums >= self.HUD_MIN_NUMBERS
        except Exception as e:  # noqa: BLE001
            self.log(f"    [HUD] 识别失败：{type(e).__name__}: {e}")
            return False

    # ------------------------------------------------------------------
    def _maybe_main_city(self, state: str) -> tuple[str, str]:
        if state != "unknown":
            self.unknown_since = None
            return state, ""
        if self.unknown_since is None:
            self.unknown_since = time.time()
            return state, ""
        waited = time.time() - self.unknown_since
        in_game = bool(self.GAME_STATES & set(self.visited))
        if waited >= self.MAIN_CITY_AFTER_UNKNOWN and in_game:
            return "main_city", f"无文字画面持续 {waited:.0f}s，且已进过游戏流程"
        return state, ""

    # ------------------------------------------------------------------
    def run(self, target: str = "main_city", max_loops: int = 40,
            task_after: dict | None = None, daily: bool = False) -> dict:
        t0 = time.time()
        self._start_heartbeat()
        self.log(f"=== 状态机启动 | 目标={target} | 最多 {max_loops} 轮 | 超时 {self.max_seconds:.0f}s ===")
        try:
            return self._run_loop(target, max_loops, task_after, t0, daily)
        finally:
            self._stop_hb.set()

    def _run_loop(self, target: str, max_loops: int, task_after: dict | None, t0: float,
                  daily: bool = False) -> dict:
        for loop in range(1, max_loops + 1):
            if time.time() - t0 > self.max_seconds:
                self.log(f"✘ 超过总时长 {self.max_seconds:.0f}s，停止")
                return {"ok": False, "state": "timeout", "reason": "超过总时长",
                        "visited": self.visited, "steps": [s.__dict__ for s in self.steps]}

            self.log(f"--- 第 {loop} 轮 | 已用 {time.time()-t0:.0f}s ---")
            t_det = time.time()
            state, evidence = self.detect()
            if time.time() - t_det > 4:
                self.log(f"    [慢] 状态识别 {time.time()-t_det:.1f}s")
            if target == "main_city":
                mc, why = self._maybe_main_city(state)
                if mc != state:
                    state, evidence = mc, why

            if state not in self.visited:
                self.visited.append(state)
                self._log(f"[状态] {state} ← {evidence}")
            else:
                self._log(f"[状态] {state}")

            if state == target:
                self._log(f"✔ 到达「{target}」，用时 {time.time()-t0:.1f}s")
                res = {"ok": True, "state": state, "elapsed": round(time.time() - t0, 1),
                       "visited": self.visited, "steps": [s.__dict__ for s in self.steps]}
                if daily:
                    self.log("=== 开始主城日常 ===")
                    res["daily"] = self.run_daily()
                if task_after:
                    res["task"] = self.run_task(task_after)
                return res

            # 选动作：同状态同动作最多 2 次
            action = None
            for name in STATE_ACTIONS.get(state, ["wait_short"]):
                if self.fail_count.get(f"{state}:{name}", 0) < 3:
                    action = name
                    break
            if action is None:
                self._log(f"✘ 状态「{state}」可用动作都失败 3 次，放弃")
                return {"ok": False, "state": state, "reason": "动作反复失败",
                        "visited": self.visited, "steps": [s.__dict__ for s in self.steps]}

            self._current_action = action
            self._action_started = time.time()
            s0 = time.time()
            try:
                outcome = getattr(self, f"act_{action}")()
            except Exception as e:  # noqa: BLE001
                outcome = {"ok": False, "msg": f"{type(e).__name__}: {e}"}
            finally:
                self._current_action = ""
            dt = round(time.time() - s0, 1)

            self.ctx.wait(1.2)
            self._ocr_cache = (0.0, [])
            self._bottom_cache = (0.0, [])
            self._shot = ""
            new_state, _ = self.detect()
            if target == "main_city":
                mc, why = self._maybe_main_city(new_state)
                if mc != new_state:
                    new_state = mc

            key = f"{state}:{action}"
            if action in self.WAIT_ACTIONS:
                outcome["msg"] = f"{outcome.get('msg','')}（等待中→{new_state}）"
            elif new_state != state:
                self.fail_count[key] = 0
                outcome["msg"] = f"{outcome.get('msg','')} ✔ {state} → {new_state}"
            else:
                self.fail_count[key] = self.fail_count.get(key, 0) + 1
                outcome["msg"] = f"{outcome.get('msg','')} ✘ 状态没变（第 {self.fail_count[key]} 次）"

            self.steps.append(StepRecord(loop, state, evidence, action,
                                         json.dumps(outcome, ensure_ascii=False)[:140], dt))
            self._log(f"[动作] {action} ({dt}s) {outcome.get('msg','')}")

        return {"ok": False, "state": "timeout", "reason": f"{max_loops} 轮未到达 {target}",
                "visited": self.visited, "steps": [s.__dict__ for s in self.steps]}

    # ------------------------------------------------------------------
    # 动作
    # ------------------------------------------------------------------
    def act_do_login(self) -> dict:
        b = self.ctx.browser
        ticked = self.ctx.eval_js("""
(() => { const norm=s=>(s||'').replace(/\\s+/g,'').trim();
  for (const el of document.querySelectorAll('[role="checkbox"], .van-checkbox, input[type=checkbox]')) {
    const box = el.closest('.van-checkbox, label') || el.parentElement || el;
    if (norm(box.innerText||'').includes('自动登录')) { if (el.getAttribute('aria-checked')!=='true') el.click(); return true; } }
  return false; })()
""")
        ok_a = self.ctx.eval_js("(() => { const el=document.querySelectorAll('input')[0]; if(!el) return false; el.focus(); return true; })()")
        if ok_a:
            b.type_text(self.account)
        ok_p = self.ctx.eval_js("(() => { const el=document.querySelector('input[type=password]'); if(!el) return false; el.focus(); return true; })()")
        if ok_p:
            b.type_text(self.password)
        time.sleep(0.3)
        # 点登录：必须点真正的 <button>。点外层 div（box-button）不会提交表单 —— 踩过这个坑，
        # 表现为"账号密码都填了、点了页面没反应"，一度以为密码错了。
        js_login = """
(() => {
  const b = [...document.querySelectorAll('button')].find(x => (x.innerText || '').replace(/\\s+/g, '').includes('登录'));
  if (!b) return false;
  b.click();
  return true;
})()
"""
        clicked_js = False
        try:
            clicked_js = bool(self.ctx.eval_js(js_login))
        except Exception:
            clicked_js = False
        r = {"ok": clicked_js, "clicked": "button(JS)" if clicked_js else ""}
        if not clicked_js:
            r = self.ctx.click_text("登录")
        return {"ok": bool(r.get("ok")), "msg": f"自动登录={ticked} 账号={ok_a} 密码={ok_p} 点击={r.get('ok')} {r.get('error','')}"}


    # ------------------------------------------------------------------
    # 加速版（通行证）接入
    # ------------------------------------------------------------------
    def _account_key(self) -> str:
        """用于读写加速版 URL 缓存的账号标识。"""
        prof = getattr(self.ctx, "profile", {}) or {}
        return str(prof.get("account") or prof.get("current_account") or "")

    def prepare_accel(self) -> bool:
        """尝试进入加速版：取缓存/取码 → 打开 /dldl 加速版页。

        返回 True 表示已切到加速版页面；False 表示继续用官方页（不影响后续流程）。
        """
        if not (getattr(self.ctx, "profile", {}) or {}).get("use_accel"):
            return False
        if getattr(self, "_accel_done", False):
            return getattr(self, "_accel_ok", False)
        self._accel_done = True
        self._accel_ok = False
        try:
            from passcode import PasscodeHelper
        except Exception as e:  # noqa: BLE001
            self.log(f"  [加速版] 模块不可用：{type(e).__name__}")
            return False
        try:
            helper = PasscodeHelper(self.ctx.browser)
            ttl = int((getattr(self.ctx, "profile", {}) or {}).get("accel_ttl", 1800))
            res = helper.get_accel(account_key=self._account_key(), ttl=ttl, validate=False)
            url = res.get("accel_url")
            if not url:
                self.log(f"  [加速版] 未获取到地址：{res.get('notes')}")
                return False
            self.log(f"  [加速版] 打开加速版页面（来源={res.get('source')}）")
            self.ctx.browser.goto(url, extra_wait=4.0)
            self.ctx.wait(2.5)
            self._shot = ""
            # 设置加速倍速（默认 8 倍；加速器档位是 1/2/4/8 翻倍序列）
            try:
                speed = int((getattr(self.ctx, "profile", {}) or {}).get("accel_speed", 8))
                helper.set_speed(speed)
            except Exception as e:  # noqa: BLE001
                self.log(f"  [加速版] 倍速设置失败：{type(e).__name__}")
            self._accel_ok = True
            return True
        except Exception as e:  # noqa: BLE001
            self.log(f"  [加速版] 失败：{type(e).__name__}: {e}")
            return False

    def _close_accel_announcement(self) -> bool:
        """加速版页面可能直接带公告弹窗，先关掉。"""
        r = self.match("ann_back.png")
        if r and r.get("ok"):
            self.ctx.click_at(r["x"], r["y"])
            self.log("  [加速版] 已关闭公告")
            self.ctx.wait(1.5)
            self._shot = ""
            return True
        return False


    # ------------------------------------------------------------------
    # 加速版过期兜底：过期时点「开始游戏」会弹选服窗 → 刷新加速版 URL 重进
    # ------------------------------------------------------------------
    SERVER_DIALOG_KEYS = ("选择服务器", "选择区服", "推荐服务器", "服务器列表",
                          "换服", "选服", "最近的服务器")

    def _server_dialog_open(self) -> bool:
        """OCR 判断是否弹出了「选择服务器」弹窗。"""
        lines = self.ocr_lines(force=True)
        text = "".join(l.get("text") or "" for l in lines)
        if any(k in text for k in self.SERVER_DIALOG_KEYS):
            return True
        # 兜底：出现「进入游戏」+「服务器」且无加载/战斗迹象
        return "服务器" in text and "进入游戏" in text and not any(w in text for w in self.LOADING_WORDS)

    def refresh_accel_and_retry(self) -> bool:
        """加速版 URL 过期：强制刷新 → 打开新地址 → 调倍速 → 重新点进入游戏。"""
        try:
            from passcode import PasscodeHelper
        except Exception:
            return False
        prof = getattr(self.ctx, "profile", {}) or {}
        self.log("  [加速版] 检测到选服弹窗 → 认为加速版 URL 已过期，重新获取")
        try:
            helper = PasscodeHelper(self.ctx.browser)
            res = helper.get_accel(account_key=self._account_key(), force_refresh=True)
            url = res.get("accel_url")
            if not url:
                self.log(f"  [加速版] 刷新失败：{res.get('notes')}")
                return False
            self.ctx.browser.goto(url, extra_wait=4.0)
            self.ctx.wait(2.5)
            self._shot = ""
            self._close_accel_announcement()
            try:
                helper.set_speed(int(prof.get("accel_speed", 8)))
            except Exception:
                pass
            return True
        except Exception as e:  # noqa: BLE001
            self.log(f"  [加速版] 刷新异常：{type(e).__name__}: {e}")
            return False

    def _wait_entry_gone(self, timeout: float = 8.0) -> bool:
        """点完「进入游戏」后轮询等待离开进入界面（比固定 sleep 6 秒快得多）。"""
        deadline = time.time() + timeout
        while time.time() < deadline:
            r = self.match("entry_btn.png")
            if not r or not r.get("ok"):
                return True
            time.sleep(0.8)
        return False

    def _js_click(self, text: str) -> bool:
        """直接派发 JS click（DOM 按钮最可靠，坐标点击在动画期间会落空）。"""
        js = """
(() => {
  const want = %s;
  const norm = s => (s || '').replace(/\\s+/g, '');
  const els = [...document.querySelectorAll('body *')];
  const hit = els.find(el => norm(el.innerText) === want) ||
              els.find(el => norm(el.innerText).includes(want));
  if (!hit) return false;
  hit.click();
  return true;
})()
""" % json.dumps(text, ensure_ascii=False)
        try:
            return bool(self.ctx.eval_js(js))
        except Exception:
            return False

    def _wait_page_idle(self, timeout: float = 150.0, need: int = 2) -> bool:
        """等页面渲染器真正能响应（连续 need 次探测成功）。

        原因：登录后游戏在加载大量资源，渲染器饱和，此时发送 CDP 输入会超时。
        与其硬点（每个动作卡 6~60 秒），不如先等它就绪。
        """
        t0 = time.time()
        streak = 0
        while time.time() - t0 < timeout:
            try:
                if self.ctx.eval_js("1+1", timeout=4) == 2:
                    streak += 1
                    if streak >= need:
                        self.log(f"  [空闲] 页面已就绪（等待 {time.time()-t0:.0f}s）")
                        return True
                else:
                    streak = 0
            except Exception:
                streak = 0
            time.sleep(1.5)
        self.log(f"  [空闲] 等待 {timeout:.0f}s 仍未就绪")
        return False

    def act_skip_bind(self) -> dict:
        """跳过手机绑定。

        注意：登录后页面还在加载大量资源，渲染器繁忙时 CDP 调用会超时。
        所以这里做成"探测 → 点击 → 等待"的重试循环，而不是一次点死。
        """
        js = """
(() => {
  // 页面上可能有多个「跳过绑定」节点：一个是大容器、一个是真按钮。
  // 取**面积最小**的那个才是可点的（踩过：点大容器中心 = 点偏，怎么点都没反应）
  let best = null;
  for (const el of document.querySelectorAll('*')) {
    const t = (el.textContent || '').trim();
    if (t !== '跳过绑定') continue;
    const r = el.getBoundingClientRect();
    if (r.width < 1 || r.height < 1) continue;
    const area = r.width * r.height;
    if (!best || area < best.area) {
      best = {area, x: Math.round(r.x + r.width / 2), y: Math.round(r.y + r.height / 2)};
    }
  }
  return best ? JSON.stringify({x: best.x, y: best.y}) : '';
})()
"""
        self._wait_page_idle(150.0)
        last_err = ""
        for attempt in range(6):
            # 1) 探测渲染器是否响应（超时说明还在忙，先等）
            try:
                if self.ctx.eval_js("1+1", timeout=6) != 2:
                    last_err = "页面无响应"
                    time.sleep(2.0)
                    continue
            except Exception as e:  # noqa: BLE001
                last_err = f"探测超时({type(e).__name__})"
                time.sleep(2.5)
                continue
            # 2) 找节点
            try:
                raw = self.ctx.eval_js(js, timeout=6)
            except Exception as e:  # noqa: BLE001
                last_err = f"查节点超时({type(e).__name__})"
                time.sleep(2.0)
                continue
            if not raw:
                last_err = "没找到跳过绑定节点"
                time.sleep(1.5)
                continue
            pos = json.loads(raw)

            def gone(wait: float = 2.2) -> bool:
                """点完之后重新校验弹窗是否真的消失（不能想当然）。"""
                time.sleep(wait)
                try:
                    if "跳过绑定" not in (self.ctx.dom_text() or ""):
                        return True
                except Exception:
                    pass
                try:
                    txt = "".join(l.get("text") or "" for l in self.ocr_lines(force=True))
                    return "跳过绑定" not in txt
                except Exception:
                    return False

            # 3) 鼠标点最小节点
            try:
                self.ctx.click_at(pos["x"], pos["y"])
                if gone():
                    return {"ok": True, "msg": f"鼠标点击最小节点 @({pos['x']},{pos['y']}) 第{attempt+1}次"}
            except Exception as e:  # noqa: BLE001
                last_err = f"鼠标点击超时({type(e).__name__})"
            # 4) JS 直接派发 click（DOM 按钮最可靠，不受动画期坐标影响）
            try:
                if self._js_click("跳过绑定") and gone():
                    return {"ok": True, "msg": f"JS click 跳过绑定 第{attempt+1}次"}
            except Exception as e:  # noqa: BLE001
                last_err = f"JS点击异常({type(e).__name__})"
            # 5) 触摸兜底
            try:
                self.ctx.touch_at(pos["x"], pos["y"])
                if gone():
                    return {"ok": True, "msg": f"触摸点击跳过绑定 @({pos['x']},{pos['y']}) 第{attempt+1}次"}
            except Exception as e:  # noqa: BLE001
                last_err = f"触摸超时({type(e).__name__})"
            time.sleep(1.5)
        return {"ok": False, "msg": f"跳过绑定失败：{last_err}"}

    def act_close_announcement(self) -> dict:
        # 0) 模板匹配（最稳）：直接找到「点击返回」按钮并点它的中心
        tpl = (self.ctx.profile.get("click_templates") or {}).get("announcement_close")
        r = self.match(tpl) if tpl else None
        if r and r.get("ok"):
            self.ctx.click_at(r["x"], r["y"])
            return {"ok": True, "msg": f"模板命中 {tpl} {r['score']:.2f} @({r['x']},{r['y']})"}
        # 1) 底部条带精读（实测唯一稳定识别「点击返回」的方式）
        for ln in self.ocr_bottom(force=True):
            if "返回" in ln["text"] or "继续" in ln["text"]:
                self._click_line(ln)
                return {"ok": True, "msg": f"底部条带命中「{ln['text'][:16]}」"}
        # 2) 整屏 OCR 里的关闭词
        for ln in self.ocr_lines(force=True):
            if any(w in ln["text"] for w in ("返回", "关闭", "确定", "×", "X")):
                self._click_line(ln)
                return {"ok": True, "msg": f"整屏命中「{ln['text'][:16]}」"}
        # 3) 固定坐标：底部中央（点击返回的位置）
        w, h = self.ctx.viewport()
        self.ctx.click_at(w * self.REL_BOTTOM_CENTER[0], h * self.REL_BOTTOM_CENTER[1])
        return {"ok": False, "msg": "OCR 未命中，点了底部中央固定坐标"}


    def _agreement_checked(self) -> bool:
        """判断「我已详细阅读并同意」是否已勾选。

        实测：未勾选=深色空框；已勾选=亮绿色对勾。
        所以直接数框里的亮绿色像素，避免"已同意又被点一下变成不同意"。
        """
        try:
            from PIL import Image
            shot = self._shot or self.ctx.screenshot("agree")
            im = Image.open(shot).convert("RGB")
            w, h = im.size
            cx, cy = int(w * self.REL_AGREE_BOX[0]), int(h * self.REL_AGREE_BOX[1])
            box = im.crop((cx - 16, cy - 11, cx + 16, cy + 11))
            green = 0
            for r, g, b in box.getdata():
                if g > 130 and g - max(r, b) > 45:
                    green += 1
            return green >= 20
        except Exception:
            return False

    def _ensure_agreement(self) -> bool:
        """仅当未勾选时才点，避免把已同意点成不同意。"""
        if self._agreement_checked():
            self.log("  [协议] 已勾选，跳过")
            return True
        w, h = self.ctx.viewport()
        self.ctx.click_at(w * self.REL_AGREE_BOX[0], h * self.REL_AGREE_BOX[1])
        time.sleep(0.7)
        self._shot = ""
        ok = self._agreement_checked()
        self.log(f"  [协议] {'勾选成功' if ok else '点击后仍未勾选'}")
        return ok

    def act_agree_and_enter(self) -> dict:
        # 首次进入前先尝试切到加速版（失败则继续官方页）
        if not getattr(self, "_accel_tried", False):
            self._accel_tried = True
            if self.prepare_accel():
                self._close_accel_announcement()
        w, h = self.ctx.viewport()
        # 协议：先判断是否已勾选，只在不勾选时才点（避免点了反成不同意）
        self._ensure_agreement()

        def click_enter() -> bool:
            for ln in self.ocr_lines(force=True):
                if "进入游戏" in ln["text"]:
                    self._click_line(ln)
                    return True
            self.ctx.click_at(w * self.REL_ENTER_BTN[0], h * self.REL_ENTER_BTN[1])
            return False

        # 优先用模板找「进入游戏」按钮（比 OCR 稳）
        tpl = (self.ctx.profile.get("click_templates") or {}).get("enter_game")
        r = self.match(tpl) if tpl else None
        if r and r.get("ok"):
            self.ctx.click_at(r["x"], r["y"])
            gone = self._wait_entry_gone(8.0)
            extra = ""
            # 没进游戏 → 很可能是加速版 URL 过期，弹出了「选服」窗口
            if not gone and self._server_dialog_open():
                if self.refresh_accel_and_retry():
                    self._ensure_agreement()
                    r2 = self.match(tpl) if tpl else None
                    if r2 and r2.get("ok"):
                        self.ctx.click_at(r2["x"], r2["y"])
                    gone = self._wait_entry_gone(8.0)
                    extra = "（已刷新加速版后重试）" if gone else "（刷新加速版后仍停留）"
            return {"ok": gone, "msg": f"模板点进入 {tpl} {r['score']:.2f} @({r['x']},{r['y']})" + ("（已离开）" if gone else "（仍停留）") + extra}

        via_ocr = click_enter()
        gone = self._wait_entry_gone(8.0)

        # 校验：还停留在进入界面吗？（点了没反应通常是协议没勾上）
        still = not gone
        if not still:
            return {"ok": True, "msg": f"已离开进入界面（{'OCR' if via_ocr else '坐标'}点进入）"}

        # 没进游戏 → 检查是否弹出选服窗（加速版过期）
        if self._server_dialog_open():
            if self.refresh_accel_and_retry():
                self._ensure_agreement()
                r3 = self.match(tpl) if tpl else None
                if r3 and r3.get("ok"):
                    self.ctx.click_at(r3["x"], r3["y"])
                g = self._wait_entry_gone(8.0)
                if g:
                    return {"ok": True, "msg": "选服弹窗 → 刷新加速版后进入成功"}
        self.log("    [进入] 没反应，重试：确认协议勾选状态")
        self._ensure_agreement()
        click_enter()
        gone2 = self._wait_entry_gone(8.0)
        return {"ok": gone2, "msg": "重试一次" + ("成功" if gone2 else "仍停在进入界面")}

    def act_wait_long(self) -> dict:
        self.ctx.wait(8)
        return {"ok": True, "msg": "加载中，等 8 秒"}

    def act_wait_short(self) -> dict:
        self.ctx.wait(3)
        return {"ok": True, "msg": "等 3 秒"}

    def act_dismiss_popup(self) -> dict:
        """主城里关掉挡路的弹窗（使用/领取/×），关不掉也算到主城了。"""
        for ln in self.ocr_lines(force=True):
            t = ln["text"]
            if any(w in t for w in ("使用", "领取", "×", "关闭", "确定")):
                self._click_line(ln)
                return {"ok": True, "msg": f"主城点「{t[:12]}」"}
        return {"ok": False, "msg": "主城没找到可点的弹窗（正常）"}

    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    def _click_close(self, line: dict) -> None:
        """点关闭类目标。

        坑：OCR 常把标题和 × 读成一行（如「百亿补×」），点这行中心点的是标题文字，
        根本点不到右上角的 ×。所以凡是行尾带 ×/x 的，一律点**行尾**。
        """
        t = (line.get("text") or "").strip()
        if "×" in t or t.endswith(("x", "X", "✕")):
            self.ctx.click_at(line["x"] + line["w"] - 6, line["y"] + line["h"] / 2)
        else:
            self._click_line(line)

    def dismiss_modals(self, rounds: int = 4) -> int:
        """关掉主城里挡路的模态弹窗（宝箱/活动/公告）。返回关掉的个数。"""
        closed = 0
        for _ in range(rounds):
            self._shot = ""
            lines = self.ocr_lines(force=True)
            target = None
            for word in ("×", "使用", "关闭", "点击返回", "确定", "领取"):
                target = next((l for l in lines if word in (l.get("text") or "")), None)
                if target:
                    self.log(f"  [弹窗] 点「{target['text'][:12]}」（行尾={target['x'] + target['w']:.0f}）")
                    self._click_close(target)
                    self.ctx.wait(1.8)
                    closed += 1
                    break
            if target is None:
                break

        # 兜底：如果画面还暗着（有遮罩），说明文字按钮都没点中 → 点右上角固定位置
        try:
            import ocr as _ocr
            shot = self.ctx.screenshot("dismiss-check")
            b = _ocr.brightness(shot)
            if b is not None and b < 80:
                w, h = self.ctx.viewport()
                self.log(f"  [弹窗] 亮度 {b} 仍偏暗（有遮罩），点右上角固定坐标")
                self.ctx.click_at(w * self.REL_POPUP_CLOSE[0], h * self.REL_POPUP_CLOSE[1])
                self.ctx.wait(1.5)
                closed += 1
        except Exception as e:  # noqa: BLE001
            self.log(f"  [弹窗] 兜底检测失败：{type(e).__name__}")
        return closed

    def run_daily(self, panels: tuple[str, ...] = ("日常", "活动福利")) -> dict:
        """主城日常：先清弹窗 → 按坐标图点开面板 → 能领就领 → 关掉。"""
        self.log("  [日常] 先清理挡路弹窗")
        n = self.dismiss_modals()
        self.log(f"  [日常] 清掉 {n} 个弹窗")

        report = []
        for panel in panels:
            xy = (self.ctx.profile.get("main_city_map") or {}).get(panel)
            if not xy:
                report.append({"panel": panel, "ok": False, "reason": "配置里没有这个按钮坐标"})
                continue

            before = self.ctx.screenshot_hash()
            self.log(f"  [日常] 点「{panel}」@({xy[0]},{xy[1]})")
            self.ctx.click_at(xy[0], xy[1])
            self.ctx.wait(2.5)
            self._shot = ""
            after = self.ctx.screenshot_hash()
            opened = after != before

            lines = self.ocr_lines(force=True)
            claimed = None
            for word in ("一键领取", "全部领取", "领取", "签到", "签到领取"):
                ln = next((l for l in lines if word in (l.get("text") or "")), None)
                if ln:
                    self.log(f"    [日常] 点「{ln['text'][:12]}」")
                    self._click_line(ln)
                    claimed = ln["text"][:16]
                    self.ctx.wait(1.5)
                    break
            self.ctx.screenshot(f"daily-{panel}")
            closed = self.close_top_panel() if opened else "没打开面板"
            self.ctx.wait(1.0)
            self._shot = ""
            report.append({"panel": panel, "ok": opened, "opened": opened,
                           "claimed": claimed, "closed": closed,
                           "reason": "" if opened else "点了但画面没变化（可能被弹窗挡住或坐标不对）"})
        return {"ok": any(r.get("opened") for r in report), "panels": report}

    def close_top_panel(self) -> str:
        """关掉当前面板：优先找关闭类文字，找不到按 Esc。"""
        self._shot = ""
        lines = self.ocr_lines(force=True)
        for word in ("关闭", "返回", "点击返回", "×", "确定"):
            ln = next((l for l in lines if word in (l.get("text") or "")), None)
            if ln:
                self._click_close(ln)
                return f"点「{word}」"
        try:
            self.ctx.browser.press_key("Escape")
            return "按 Esc"
        except Exception:
            return "关不掉"

    def run_task(self, task: dict) -> dict:
        done = []
        for word in task.get("click", []):
            for ln in self.ocr_lines(force=True):
                if word in ln["text"]:
                    self._click_line(ln)
                    done.append(word)
                    time.sleep(1.2)
                    break
        self.ctx.screenshot("task-done")
        return {"ok": bool(done), "clicked": done}

    def _click_line(self, line: dict) -> None:
        self.ctx.click_at(line["x"] + line["w"] / 2, line["y"] + line["h"] / 2)
