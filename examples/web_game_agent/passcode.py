#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
passcode.py —— 通行证（7兔加速器）自动获取与注入

实测流程（2026-11-19，视口锁定 1279x716）：
    1. 开始游戏页（entry）右上角竖排：公告 / 用户协议 / 通行证
       通行证图标中心 ≈ (850, 195)
    2. 点击后弹出「通行证登录」对话框：
       输入框 ≈ (655, 289)   「取消」≈ (542, 396)   「确认」≈ (720, 402)
    3. 通行证从 https://7tu7tu.com/e?genCode=true 获取：
       页面显示「本次通行证：xxxxxxxx」（8 位十六进制，如 5ce355f5）
       —— 注意是**十六进制**，不要只匹配数字
    4. 填入后点「确认」，页面据称会进入加速版（左侧出现倍速悬浮图标）

用法：
    python passcode.py --apply          # 打开入口页 → 自动取码 → 填入 → 确认
    python passcode.py --fetch-only     # 只取码
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import ocr as ocr_mod  # noqa: E402
from browser import Browser, CDPSession  # noqa: E402

# 视口 1279x716 下的实测坐标
COORD = {
    "passcode_icon": (850, 195),
    "input": (655, 289),
    "confirm": (720, 402),
    "cancel": (542, 396),
}
GENCODE_URL = "https://7tu7tu.com/e?genCode=true"

# ============================================================================
# 加速版 URL 本地缓存（用户要求：token 有一段时间有效，存本地账号里复用）
# ============================================================================
DEFAULT_TTL = 1800          # 保守估计 30 分钟；真过期了由 validate 兜底重新获取


def _cfg_mod():
    """延迟导入 webui/config，避免路径问题。"""
    import importlib.util
    path = HERE / "webui" / "config.py"
    spec = importlib.util.spec_from_file_location("webui_cfg", path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def load_cached_accel(account_key: str) -> dict | None:
    """读取该账号缓存的加速版 URL。返回 {url, at, age} 或 None。"""
    if not account_key:
        return None
    try:
        cfg = _cfg_mod().load()
    except Exception:
        return None
    for a in cfg.get("accounts", []):
        if a.get("name") == account_key or a.get("account") == account_key:
            url = a.get("accel_url") or ""
            at = float(a.get("accel_at") or 0)
            if url:
                return {"url": url, "at": at, "age": time.time() - at}
    return None


def save_accel(account_key: str, url: str) -> bool:
    """把加速版 URL 写进本地账号配置。"""
    if not account_key or not url:
        return False
    try:
        mod = _cfg_mod()
        cfg = mod.load()
        for a in cfg.get("accounts", []):
            if a.get("name") == account_key or a.get("account") == account_key:
                a["accel_url"] = url
                a["accel_at"] = time.time()
                mod.save(cfg)
                log(f"  ✔ 加速版 URL 已缓存到账号「{a.get('name') or a.get('account')}」")
                return True
    except Exception as e:  # noqa: BLE001
        log(f"  缓存失败：{type(e).__name__}: {e}")
    return False


def is_fresh(entry: dict | None, ttl: float = DEFAULT_TTL) -> bool:
    return bool(entry) and entry.get("age", 1e9) < ttl


CODE_PATTERN = re.compile(r"通行证[：:]\s*([0-9a-zA-Z]{6,16})")



# ============================================================================
# 加速器倍速控制（7兔加速器：左侧绿色悬浮标签 #vspBox）
# 实测（视口 1279x716）：
#   主标签 (18,243) 点开/收起面板
#   >> 加速 (18,275)    << 减速 (18,307)    ↻ 重置 (18,339)
#   档位是翻倍序列：1 → 2 → 4 → 8（最高 8 倍）
#   当前倍速： #vspBox_value 的 data-val
# ============================================================================
ACCEL_UI = {"main": (18, 243), "faster": (18, 275), "slower": (18, 307), "reset": (18, 339)}


def log(m: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {m}", flush=True)


class PasscodeHelper:
    def __init__(self, browser: Browser) -> None:
        self.b = browser

    # ---------- 取码 ----------
    def fetch_code(self, timeout: float = 25.0) -> str | None:
        """新开后台标签页读取通行证，读完立刻关闭。"""
        s = self.b.session
        tid = s.send("Target.createTarget", url=GENCODE_URL)["targetId"]
        log(f"  新标签页：{tid[:12]}…")
        try:
            t0 = time.time()
            while time.time() - t0 < timeout:
                targets = json.loads(
                    urllib.request.urlopen(f"http://127.0.0.1:{self.b.port}/json/list", timeout=5).read()
                )
                t = next((x for x in targets if x["id"] == tid), None)
                if t:
                    sess = CDPSession(t["webSocketDebuggerUrl"])
                    try:
                        txt = sess.eval_js("document.body.innerText", timeout=6) or ""
                        m = CODE_PATTERN.search(txt)
                        if m:
                            return m.group(1)
                    except Exception:
                        pass
                    finally:
                        sess.close()
                time.sleep(0.8)
        finally:
            try:
                s.send("Target.closeTarget", targetId=tid)
            except Exception:
                pass
        return None

    # ---------- 弹窗操作 ----------
    def _on_entry_page(self, timeout: float = 30.0) -> bool:
        """主页面是否在「开始游戏」页。

        三种判据：OCR「进入游戏/用户协议」、模板 entry_btn.png、通行证图标区域有内容。
        刚关掉公告/刚加载时页面会有几秒过渡，所以要耐心轮询。
        """
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                shot = self.b.screenshot("outputs/pc-entry.png")
                lines = ocr_mod.ocr(shot, zoom=1.7, psm=11, use_cache=False).get("lines", [])
                text = "".join(l.get("text") or "" for l in lines)
                if "进入游戏" in text or "用户协议" in text:
                    return True
                import matcher
                from pathlib import Path as _P
                r = matcher.find_template(shot, _P("templates/entry_btn.png"), threshold=0.80)
                if r and r.get("ok"):
                    return True
            except Exception:
                pass
            time.sleep(1.5)
        return False

    def dialog_open(self) -> bool:
        lines = ocr_mod.ocr(self.b.screenshot("outputs/pc-check.png"),
                            zoom=1.7, psm=11, use_cache=False).get("lines", [])
        return any("通行证登录" in (l.get("text") or "") for l in lines)

    def open_dialog(self, retries: int = 3) -> bool:
        if self.dialog_open():
            return True
        x, y = COORD["passcode_icon"]
        for i in range(retries):
            self.b.click_at(x, y)
            time.sleep(1.8)
            if self.dialog_open():
                log(f"  弹窗已打开（第 {i+1} 次点击）")
                return True
        return False

    def _clear_input(self) -> None:
        """Ctrl+A 全选 + Delete：弹窗会保留上次输入，必须先清空。"""
        for t in ("keyDown", "keyUp"):
            self.b.session.send("Input.dispatchKeyEvent", type=t, key="a", code="KeyA",
                                windowsVirtualKeyCode=65, modifiers=2)
        time.sleep(0.2)
        for t in ("keyDown", "keyUp"):
            self.b.session.send("Input.dispatchKeyEvent", type=t, key="Delete", code="Delete",
                                windowsVirtualKeyCode=46)
        time.sleep(0.2)

    def type_code(self, code: str) -> None:
        x, y = COORD["input"]
        self.b.click_at(x, y)
        time.sleep(0.4)
        self._clear_input()
        self.b.click_at(x, y)
        time.sleep(0.3)
        self._clear_input()
        self.b.session.send("Input.insertText", text=code)
        time.sleep(0.6)
        log(f"  已输入通行证：{code}")

    def read_input(self) -> str:
        lines = ocr_mod.ocr(self.b.screenshot("outputs/pc-input.png"),
                            zoom=1.7, psm=11, use_cache=False).get("lines", [])
        for l in lines:
            t = (l.get("text") or "").strip()
            if re.fullmatch(r"[0-9a-zA-Z]{6,16}", t):
                return t
        return ""

    def confirm(self) -> bool:
        x, y = COORD["confirm"]
        self.b.click_at(x, y)
        time.sleep(4.0)
        gone = not self.dialog_open()
        log(f"  点确认后弹窗{'已关闭' if gone else '仍在'}")
        return gone


    # ---------- 加速器倍速 ----------
    def read_speed(self) -> int | None:
        """读当前倍速（1/2/4/8）。"""
        try:
            js = self.b.session.eval_js
            v = js("document.getElementById('vspBox_value')?.dataset.val||''")
            if str(v).isdigit():
                return int(v)
            lab = js("document.getElementById('vspBox')?.getAttribute('aria-label')||''") or ""
            m = re.search(r"(\d+)\s*倍速", lab)
            return int(m.group(1)) if m else None
        except Exception:
            return None

    def _wait_accel_ui(self, timeout: float = 25.0) -> bool:
        """等加速器悬浮按钮出现（页面刚加载时是后注入的）。"""
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                ok = self.b.session.eval_js(
                    "(() => {const e=document.getElementById('vspBox'); if(!e) return false;"
                    " const r=e.getBoundingClientRect(); return r.width>0 && r.height>0;})()", timeout=5)
                if ok:
                    return True
            except Exception:
                pass
            time.sleep(1.0)
        return False

    def _panel_open(self) -> bool:
        try:
            return self.b.session.eval_js(
                "document.getElementById('vspBox')?.dataset.qituSpeedIdle === 'false'", timeout=5) is True
        except Exception:
            return False

    def set_speed(self, target: int = 8) -> int | None:
        """设置加速倍速。

        发现：加速器暴露了 API —— window.$hookTimer.backRate(n)，
        调用后界面 #vspBox_value 的 data-val 会同步变化。比点悬浮按钮可靠得多。
        """
        if not self._wait_accel_ui(30.0):
            log("  ⚠ 加速器没出现，跳过倍速设置")
            return None
        cur = self.read_speed()
        log(f"  加速器当前倍速：{cur}")
        if cur is not None and cur >= target:
            return cur
        try:
            r = self.b.session.eval_js(
                f"(() => {{ try {{ window.$hookTimer.backRate({int(target)}); return 'ok'; }} catch(e) {{ return 'ERR ' + e; }} }})()",
                timeout=8)
            log(f"  API backRate({target}) → {r}")
        except Exception as e:  # noqa: BLE001
            log(f"  API 调用异常：{type(e).__name__}")
            r = ""
        time.sleep(1.0)
        final = self.read_speed()
        if final is None or final < target:
            # 兜底：走 UI 点击
            log("  API 未生效 → 退回 UI 点击")
            try:
                self.b.session.eval_js("document.getElementById('vspBox')?.click()", timeout=6)
                time.sleep(0.8)
                for _ in range(10):
                    c = self.read_speed()
                    if c is None or c >= target:
                        break
                    self.b.click_at(*ACCEL_UI["faster"])
                    time.sleep(0.7)
            except Exception:
                pass
            final = self.read_speed()
        log(f"  加速器已调到：{final} 倍速")
        try:
            self.b.session.eval_js("document.getElementById('vspBox')?.click()", timeout=5)
        except Exception:
            pass
        return final

    # ---------- 加速版地址（关键机制） ----------
    def open_code_tab(self) -> tuple[str, "CDPSession"]:
        """打开取码页并保持不动（它稍后会自己跳转到加速版）。"""
        s = self.b.session
        tid = s.send("Target.createTarget", url=GENCODE_URL)["targetId"]
        time.sleep(3.5)
        targets = json.loads(urllib.request.urlopen(f"http://127.0.0.1:{self.b.port}/json/list", timeout=5).read())
        t = next((x for x in targets if x["id"] == tid), None)
        if not t:
            raise RuntimeError("取码页未创建成功")
        sess = CDPSession(t["webSocketDebuggerUrl"])
        return tid, sess

    def read_code(self, sess: "CDPSession", timeout: float = 20.0) -> str | None:
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                txt = sess.eval_js("document.body.innerText", timeout=6) or ""
            except Exception:
                txt = ""
            m = CODE_PATTERN.search(txt)
            if m:
                return m.group(1)
            time.sleep(0.6)
        return None

    def wait_accel_url(self, sess: "CDPSession", timeout: float = 40.0) -> str | None:
        """填完通行证后，取码页会自动跳到 /dldl?...token=...（加速版入口）。"""
        t0 = time.time()
        while time.time() - t0 < timeout:
            try:
                url = sess.eval_js("location.href", timeout=6) or ""
            except Exception:
                url = ""
            if "/dldl" in url:
                return url
            time.sleep(1.0)
        return None

    def validate_accel_url(self, url: str, timeout: float = 25.0) -> bool:
        """在**后台标签页**验证缓存 URL 是否仍有效；不污染主页面状态。

        判定：页面文本出现「进入游戏」= 有效；出现「通行证登录」或长时间无内容 = 过期。
        """
        s = self.b.session
        tid = None
        try:
            tid = s.send("Target.createTarget", url=url)["targetId"]
            t0 = time.time()
            sess = None
            while time.time() - t0 < timeout:
                targets = json.loads(
                    urllib.request.urlopen(f"http://127.0.0.1:{self.b.port}/json/list", timeout=5).read()
                )
                t = next((x for x in targets if x["id"] == tid), None)
                if t and t.get("url", "").startswith("http"):
                    if sess is None:
                        sess = CDPSession(t["webSocketDebuggerUrl"])
                    try:
                        txt = sess.eval_js("document.body.innerText", timeout=6) or ""
                    except Exception:
                        txt = ""
                    if "进入游戏" in txt:
                        return True
                    if "通行证" in txt:
                        return False
                time.sleep(1.2)
        except Exception:
            return False
        finally:
            try:
                if tid:
                    s.send("Target.closeTarget", targetId=tid)
            except Exception:
                pass
        return False

    def get_accel(self, account_key: str = "", ttl: float = DEFAULT_TTL,
                  force_refresh: bool = False, validate: bool = False) -> dict:
        """优先用本地缓存的加速版 URL；过期/无效则重新走通行证流程并更新缓存。"""
        notes: list[str] = []
        if not force_refresh:
            cached = load_cached_accel(account_key)
            if is_fresh(cached, ttl):
                log(f"  使用缓存的加速版 URL（已存放 {cached['age']/60:.1f} 分钟）")
                if not validate or self.validate_accel_url(cached["url"]):
                    return {"ok": True, "accel_url": cached["url"], "code": None,
                            "source": "cache", "notes": notes}
                notes.append("缓存 URL 已失效，重新获取")
                log("  ⚠ 缓存 URL 失效 → 重新走通行证流程")
            elif cached:
                notes.append(f"缓存已超 {cached['age']/60:.0f} 分钟，主动刷新")
                log("  ⚠ 缓存过期 → 重新走通行证流程")
        res = self.prepare_accel()
        if res.get("accel_url"):
            save_accel(account_key, res["accel_url"])
            res["source"] = "fresh"
        res["notes"] = notes + (res.get("notes") or [])
        return res

    def prepare_accel(self) -> dict:
        """完整链路：取码页取码 → 游戏页填码 → 取码页跳转加速版 → 返回加速版 URL。

        返回 {ok, code, accel_url, notes}；调用方负责把主标签页导航到 accel_url。
        """
        notes: list[str] = []
        # 0) 保险：确认主页面在「开始游戏」页（有通行证入口），否则不继续
        if not self._on_entry_page():
            notes.append("主页面不在开始游戏页")
            return {"ok": False, "code": None, "accel_url": None, "notes": notes}
        # 1) 打开取码页
        tid, code_sess = self.open_code_tab()
        try:
            code = self.read_code(code_sess)
            if not code:
                return {"ok": False, "code": None, "accel_url": None, "notes": ["取码失败"]}
            log(f"  通行证：{code}")
            # 2) 游戏页填码
            if not self.open_dialog():
                return {"ok": False, "code": code, "accel_url": None, "notes": ["打不开通行证弹窗"]}
            self.type_code(code)
            typed = self.read_input()
            if typed and typed.lower() != code.lower():
                notes.append(f"输入不一致({typed}), 重试")
                self.type_code(code)
            self.confirm()
            # 3) 等取码页跳到加速版
            log("  等待取码页跳转加速版…")
            # 记录取码页发出的接口（用于以后直接调 API 拿 token，免 UI 操作）
            try:
                res = code_sess.eval_js(
                    "JSON.stringify((performance.getEntriesByType('resource')||[]).map(e=>e.name)"
                    ".filter(n=>/app\\.|getCode|token|dldl|passport|api/i.test(n)).slice(0,12))", timeout=8)
                if res:
                    log(f"  取码页接口：{res[:300]}")
            except Exception:
                pass
            accel = self.wait_accel_url(code_sess)
            if accel:
                log(f"  ✔ 加速版地址已获取（{len(accel)} 字符）")
            else:
                notes.append("取码页未跳转（通行证可能未生效/已过期）")
            return {"ok": bool(accel), "code": code, "accel_url": accel, "notes": notes}
        finally:
            try:
                code_sess.close()
            except Exception:
                pass
            try:
                self.b.session.send("Target.closeTarget", targetId=tid)
            except Exception:
                pass

    # ---------- 完整流程 ----------
    def apply(self) -> dict:
        """入口页 → 弹窗 → 取码 → 填入 → 确认。返回 {ok, code, notes}。"""
        notes: list[str] = []
        if not self.open_dialog():
            return {"ok": False, "code": None, "notes": ["打不开通行证弹窗"]}
        code = self.fetch_code()
        if not code:
            notes.append("取码失败")
            return {"ok": False, "code": None, "notes": notes}
        self.type_code(code)
        typed = self.read_input()
        if typed and typed.lower() != code.lower():
            notes.append(f"输入校验不一致：输入={typed} 期望={code}")
            # 重试一次
            self.type_code(code)
            typed = self.read_input()
        ok = self.confirm()
        return {"ok": ok, "code": code, "typed": typed, "notes": notes}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--apply", action="store_true")
    ap.add_argument("--fetch-only", action="store_true")
    ap.add_argument("--port", type=int, default=9333)
    args = ap.parse_args()

    b = Browser(port=args.port)
    if not b.attach():
        raise SystemExit("没有可附着的 Chrome，请先运行 game_agent.py --flow 到开始游戏页")
    try:
        h = PasscodeHelper(b)
        if args.fetch_only:
            print("通行证：", h.fetch_code())
            return
        res = h.apply()
        print(json.dumps(res, ensure_ascii=False, indent=2))
    finally:
        b.close(keep_alive=True)


if __name__ == "__main__":
    main()
