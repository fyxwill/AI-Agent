#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
game_agent.py —— 网页游戏自动化智能体 v2

和 v1 的区别：
  v1  打开页面 → 模型看 DOM → 点按钮 → 结束
  v2  ┌ 配置文件驱动（profiles/*.json：白名单、黑名单、OCR 区域、任务表）
      ├ 护栏（黑名单/白名单/频率限制/STOP 急停）—— 在代码里，不在提示词里
      ├ OCR（截图 → 裁剪 → 放大 → Windows 自带引擎识别，离线免费）
      ├ 断线重连（CDP 断了自动重启浏览器 + 回到原页面 + 保留登录态）
      └ 任务调度（run_daemon.py：到点才跑，状态落盘，重启不丢）

常用命令：
    python game_agent.py                                   # 用 profiles/mock.json 跑一次（本地假游戏）
    python game_agent.py --real                            # 换真实模型
    python game_agent.py --profile profiles/7li.json --probe          # 探测真实页面：导出可点元素 + 截图 + OCR
    python game_agent.py --profile profiles/7li.json --real           # 对真实页面跑一次
    python game_agent.py --list-tasks                      # 看任务表和下次到期时间
    python run_daemon.py --profile profiles/7li.json --real           # 常驻：按计划反复跑

⚠️ 使用边界：只操作自己的账号；每步都有人能看见、能按 STOP；
   不读写游戏进程内存、不修改数值、不绕过任何风控。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import time
import traceback
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from browser import Browser                                     # noqa: E402
from guard import DEFAULT_DENY, Guard                           # noqa: E402
from llm_client import LLMResponse, ToolCall, build_llm         # noqa: E402
import ocr as ocr_mod                                           # noqa: E402

OUT_DIR = HERE / "outputs"
PROFILE_DIR = HERE / "profiles"
MOCK_URL = (HERE / "mock_game.html").as_uri()


# ============================================================================
# 1. 配置
# ============================================================================
def load_profile(path: str | Path | None = None) -> dict:
    p = Path(path) if path else (PROFILE_DIR / "mock.json")
    if not p.exists():
        raise SystemExit(f"找不到配置文件：{p}\n可用：{', '.join(x.name for x in PROFILE_DIR.glob('*.json'))}")
    prof = json.loads(p.read_text(encoding="utf-8"))
    prof.setdefault("name", p.stem)
    prof.setdefault("url", "mock")
    prof.setdefault("headless", False)
    prof.setdefault("mode", "scripted")          # scripted（脚本策略） | llm（大模型决策）
    prof.setdefault("allow_texts", [])
    prof.setdefault("deny_texts", list(DEFAULT_DENY))
    prof.setdefault("max_actions_per_minute", 30)
    prof.setdefault("ocr", {"enabled": False, "regions": {}})
    prof.setdefault("tasks", [])
    prof.setdefault("max_steps", 25)
    d = prof.get("profile_dir")
    if d and not Path(d).is_absolute():
        prof["profile_dir"] = str(HERE / d)      # 相对路径按程序目录解析
    return prof


def resolve_url(prof: dict) -> str:
    return MOCK_URL if prof.get("url") in ("mock", "", None) else prof["url"]


# ============================================================================
# 2. 工具层：观察 / 点击 / OCR / 截图
# ============================================================================
@dataclass
class Tool:
    name: str
    description: str
    parameters: dict
    func: object

    def schema(self) -> dict:
        return {"type": "function", "function": {"name": self.name, "description": self.description, "parameters": self.parameters}}


class GameTools:
    def __init__(self, browser: Browser, guard: Guard, profile: dict, run_dir: Path) -> None:
        self.b = browser
        self.guard = guard
        self.profile = profile
        self.run_dir = run_dir
        self.last_buttons: list[dict] = []
        self.shots = 0
        self.last_look: dict | None = None
        self.last_look_at: float = 0.0

    # -- 观察 ------------------------------------------------------------
    def observe(self) -> dict:
        text = self.b.text(limit=1600)
        try:
            title = self.b.session.eval_js("document.title")
        except Exception:
            title = ""
        buttons = self.b.buttons(limit=30)
        for i, btn in enumerate(buttons):
            btn["i"] = i
            allowed, why = self.guard.text_allowed(btn.get("text", ""))
            btn["allowed"] = allowed
            if not allowed:
                btn["blocked_reason"] = why
        self.last_buttons = buttons
        return {"url": self.b.current_url(), "title": title, "text": text, "buttons": buttons}

    def _state_after(self) -> dict:
        st = self.observe()
        return {"text": st["text"][:900], "buttons": st["buttons"][:15]}

    # -- OCR -------------------------------------------------------------
    def _abs_crop(self, spec: dict) -> tuple[int, int, int, int] | None:
        crop = spec.get("crop")
        if not crop:
            return None
        if spec.get("relative"):
            w, h = self.b.viewport()
            return (int(crop[0] * w), int(crop[1] * h), int(crop[2] * w), int(crop[3] * h))
        return tuple(int(v) for v in crop)  # type: ignore[return-value]

    def ocr(self, region: str = "") -> dict:
        cfg = self.profile.get("ocr", {})
        if not cfg.get("enabled"):
            return {"ok": False, "error": "配置里没开 OCR（profile.ocr.enabled=false）"}
        regions = cfg.get("regions") or {}
        specs = {region: regions[region]} if region and region in regions else (regions if not region else {})
        if not specs:
            return {"ok": False, "error": f"没有区域「{region}」。可用：{list(regions)}"}

        self.shots += 1
        shot = self.b.screenshot(self.run_dir / f"ocr-{self.shots:03d}.png")
        out: dict = {}
        for name, spec in specs.items():
            r = ocr_mod.ocr(shot, crop=self._abs_crop(spec), zoom=float(spec.get("zoom", 1.5)),
                            psm=int(spec.get("psm", 6)),
                            grayscale=bool(spec.get("grayscale", False)),
                            threshold=int(spec.get("threshold", 0)))
            out[name] = {
                "ok": r.get("ok"),
                "backend": r.get("backend"),
                "text": r.get("text", ""),
                "numbers": ocr_mod.digits(r.get("text", "")),
                "lines": [{"text": l["text"], "x": round(l["x"] + l["w"] / 2), "y": round(l["y"] + l["h"] / 2)}
                          for l in r.get("lines", [])][:40],
                "ms": r.get("ms"),
                "error": r.get("error"),
            }
        return {"ok": True, "shot": shot, "regions": out}

    # -- 看图（canvas 游戏的主要"眼睛"）------------------------------------
    def look(self) -> dict:
        """截图 + 全屏 OCR，返回每行文字及其屏幕坐标（可直接点）。

        默认先等画面稳定（连续两帧一致）再 OCR —— 避免认出加载中/过渡帧的糊字。
        """
        cfg = self.profile.get("ocr", {})
        if not cfg.get("enabled"):
            return {"ok": False, "error": "配置里没开 OCR"}
        if cfg.get("wait_stable", True):
            try:
                self.b.wait_stable(interval=float(cfg.get("stable_interval", 0.35)),
                                   timeout=float(cfg.get("stable_timeout", 6)))
            except Exception:
                pass
        spec = (cfg.get("regions") or {}).get("screen") or {}
        self.shots += 1
        shot = self.b.screenshot(self.run_dir / f"look-{self.shots:03d}.png")
        r = ocr_mod.ocr(shot, crop=self._abs_crop(spec), zoom=float(spec.get("zoom", 1.4)),
                        psm=int(spec.get("psm", 11)),
                        grayscale=bool(spec.get("grayscale", False)),
                        threshold=int(spec.get("threshold", 0)))
        lines = []
        for i, l in enumerate(r.get("lines", [])[:60]):
            lines.append({"i": i, "text": l["text"],
                          "x": round(l["x"] + l["w"] / 2), "y": round(l["y"] + l["h"] / 2)})
        self.last_look = {"shot": shot, "lines": lines, "backend": r.get("backend")}
        self.last_look_at = time.time()
        return {"ok": bool(r.get("ok")), "backend": r.get("backend"), "ms": r.get("ms"),
                "shot": shot, "count": len(lines), "lines": lines, "error": r.get("error")}

    def click_text_ocr(self, text: str) -> dict:
        """在画面上找文字并点它：先查整屏 look 结果，找不到就用配置里的局部区域精读一遍。"""
        if not self.last_look or (time.time() - self.last_look_at) > 10:
            self.look()
        if not self.last_look or not self.last_look.get("lines"):
            return {"ok": False, "error": "没识别到任何文字"}

        line = ocr_mod.find(self.last_look["lines"], text)
        shot = self.last_look.get("shot")

        if line is None:                      # 整屏没找到 → 局部区域精读
            for name, spec in (self.profile.get("ocr", {}).get("regions") or {}).items():
                if name == "screen":
                    continue
                r = ocr_mod.ocr(shot, crop=self._abs_crop(spec), zoom=float(spec.get("zoom", 3)),
                                psm=int(spec.get("psm", 6)),
                                grayscale=bool(spec.get("grayscale", False)),
                                threshold=int(spec.get("threshold", 0)))
                hit = ocr_mod.find(r.get("lines", []), text)
                if hit:
                    line = {"text": hit["text"], "x": round(hit["x"] + hit["w"] / 2),
                            "y": round(hit["y"] + hit["h"] / 2)}
                    break

        if line is None:
            return {"ok": False, "error": f"画面上没找到「{text}」",
                    "candidates": [l["text"] for l in self.last_look["lines"]][:25]}

        ok, why = self.guard.check_click(line["text"])
        if not ok:
            self.guard.record(line["text"], "blocked")
            return {"ok": False, "blocked": True, "error": why}
        self.b.click_at(line["x"], line["y"])
        self.guard.record(line["text"], "ok")
        time.sleep(0.8)
        return {"ok": True, "clicked": line["text"], "at": [line["x"], line["y"]]}

    # -- 画面指纹（防死循环用）-------------------------------------------
    def state_hash(self) -> str:
        """当前画面指纹。用同一个临时文件反复覆盖，开销很小（约 0.1~0.2s）。"""
        p = self.run_dir / "_state.png"
        self.b.screenshot(p)
        import hashlib
        try:
            return hashlib.md5(p.read_bytes()).hexdigest()[:16]
        except Exception:
            return ""

    def screenshot(self) -> dict:
        self.shots += 1
        p = self.b.screenshot(self.run_dir / f"shot-{self.shots:03d}.png")
        return {"ok": True, "path": p}

    # -- 动作（全部过护栏）------------------------------------------------
    def click(self, text: str) -> dict:
        ok, why = self.guard.check_click(text)
        if not ok:
            self.guard.record(text, "blocked")
            return {"ok": False, "blocked": True, "error": why}
        res = self.b.click_text(text)
        if not res.get("ok"):
            self.guard.record(text, "fail")
            return {"ok": False, "error": res.get("reason"), "candidates": res.get("candidates", [])[:12]}
        self.guard.record(res.get("text") or text, "ok")
        time.sleep(0.35)
        return {"ok": True, "clicked": res.get("text"), "state_after": self._state_after()}

    def click_index(self, index: int) -> dict:
        if not self.last_buttons:
            return {"ok": False, "error": "还没有按钮列表，请先 observe"}
        if not (0 <= index < len(self.last_buttons)):
            return {"ok": False, "error": f"序号越界，可用 0..{len(self.last_buttons) - 1}"}
        btn = self.last_buttons[index]
        ok, why = self.guard.check_click(btn.get("text", ""))
        if not ok:
            self.guard.record(btn.get("text", ""), "blocked")
            return {"ok": False, "blocked": True, "error": why}
        if btn.get("disabled"):
            return {"ok": False, "error": f"按钮「{btn['text']}」当前禁用"}
        self.b.click_at(btn["x"], btn["y"])
        self.guard.record(btn.get("text", ""), "ok")
        time.sleep(0.35)
        return {"ok": True, "clicked": btn.get("text"), "state_after": self._state_after()}

    def click_xy(self, x: int, y: int) -> dict:
        if not self.guard.check_rate():
            return {"ok": False, "error": "超过频率限制"}
        self.b.click_at(int(x), int(y))
        self.guard.record(f"坐标({x},{y})", "ok")
        time.sleep(0.35)
        return {"ok": True, "clicked_xy": [int(x), int(y)], "state_after": self._state_after()}

    def wait(self, ms: int = 1000) -> dict:
        time.sleep(max(0, min(int(ms), 15000)) / 1000)
        return {"ok": True, "waited_ms": ms, "state_after": self._state_after()}

    # -- 注册 ------------------------------------------------------------
    def registry(self) -> dict[str, Tool]:
        return {
            "observe": Tool(
                "observe",
                "观察页面：地址、标题、可见文本、可点按钮（i 序号/text 文本/disabled 是否禁用/allowed 护栏是否放行/blocked_reason 被拦原因）。",
                {"type": "object", "properties": {}},
                self.observe,
            ),
            "click": Tool(
                "click", "按文本点击按钮（精确优先，其次包含）。返回 {ok, clicked, state_after}；被护栏拦住时返回 blocked=true。",
                {"type": "object", "properties": {"text": {"type": "string", "description": "按钮文字"}}, "required": ["text"]},
                self.click,
            ),
            "click_index": Tool(
                "click_index", "按 observe 里的 i 序号点击。文本重复或按钮是图标时用它。",
                {"type": "object", "properties": {"index": {"type": "integer"}}, "required": ["index"]},
                self.click_index,
            ),
            "click_xy": Tool(
                "click_xy", "按坐标点击，用于 canvas 游戏（页面上没有真实按钮元素时）。",
                {"type": "object", "properties": {"x": {"type": "integer"}, "y": {"type": "integer"}}, "required": ["x", "y"]},
                self.click_xy,
            ),
            "ocr": Tool(
                "ocr", "对配置好的区域做 OCR，返回文本、数字和带坐标的文字行。region 留空=全部区域。",
                {"type": "object", "properties": {"region": {"type": "string", "description": "区域名，如 hud；留空=全部"}}},
                self.ocr,
            ),
            "look": Tool(
                "look",
                "截图并整屏 OCR，返回画面上每一行文字及其屏幕坐标（x,y 可直接点击）。"
                "canvas 游戏（DOM 读不到内容）必须先 look 再行动。",
                {"type": "object", "properties": {}},
                self.look,
            ),
            "click_text_ocr": Tool(
                "click_text_ocr",
                "在最近一次 look 识别到的文字里找目标并点击它的中心。canvas 游戏的点击方式。"
                "返回 {ok, clicked, at}；找不到时返回 candidates 供你换词。",
                {"type": "object", "properties": {"text": {"type": "string", "description": "要点的文字，如 点击返回、领取"}}, "required": ["text"]},
                self.click_text_ocr,
            ),
            "screenshot": Tool("screenshot", "截屏保存并返回路径。", {"type": "object", "properties": {}}, self.screenshot),
            "wait": Tool(
                "wait", "等待毫秒数（最长 15000），等动画/冷却/加载。",
                {"type": "object", "properties": {"ms": {"type": "integer"}}, "required": ["ms"]},
                self.wait,
            ),
        }


# ============================================================================
# 2.5 状态机的上下文（把浏览器能力包装成 flow.Flow 需要的样子）
# ============================================================================
class GameContext:
    def __init__(self, browser, tools, profile, run_dir: Path, verbose: bool = True) -> None:
        self.browser = browser
        self.tools = tools
        self.profile = profile
        self.run_dir = run_dir
        self.verbose = verbose
        self._n = 0

    def log(self, msg: str) -> None:
        if self.verbose:
            print(msg, flush=True)

    def dom_text(self) -> str:
        try:
            return self.browser.text(1200)
        except Exception:
            return ""

    def eval_js(self, expr: str, timeout: float = 10.0):
        return self.browser.session.eval_js(expr, timeout=timeout)

    def viewport(self) -> tuple[int, int]:
        return self.browser.viewport()

    def ocr_lines_of(self, shot: str) -> list[dict]:
        """整屏 OCR（用于状态判断）。"""
        cfg = self.profile.get("ocr", {})
        spec = (cfg.get("regions") or {}).get("screen") or {}
        if cfg.get("wait_stable", True):
            try:
                self.browser.wait_stable(interval=0.35, timeout=6)
            except Exception:
                pass
        r = ocr_mod.ocr(shot, crop=None, zoom=float(spec.get("zoom", 1.4)),
                        psm=int(spec.get("psm", 11)))
        return [{"text": l["text"], "x": l["x"], "y": l["y"], "w": l["w"], "h": l["h"]}
                for l in r.get("lines", [])]

    def ocr_bottom(self, shot: str) -> list[dict]:
        """底部条带精读（公告的「点击返回」只有这层认得出）。"""
        w, h = self.browser.viewport()
        crop = (0, int(h * 0.85), w, int(h * 0.15))
        r = ocr_mod.ocr(shot, crop=crop, zoom=2.0, grayscale=True, threshold=120, psm=6)
        return [{"text": l["text"], "x": l["x"], "y": l["y"], "w": l["w"], "h": l["h"]}
                for l in r.get("lines", [])]

    def ocr_region(self, shot: str, rel_box: tuple[float, float, float, float],
                   zoom: float = 2.0, grayscale: bool = True, threshold: int = 140) -> list[dict]:
        """按相对坐标裁一块区域做 OCR（坐标已还原成整屏坐标）。用于读 HUD 数字等小区域。"""
        w, h = self.browser.viewport()
        crop = (int(rel_box[0] * w), int(rel_box[1] * h), int(rel_box[2] * w), int(rel_box[3] * h))
        r = ocr_mod.ocr(shot, crop=crop, zoom=zoom, grayscale=grayscale, threshold=threshold, psm=6)
        return [{"text": l["text"], "x": l["x"], "y": l["y"], "w": l["w"], "h": l["h"]}
                for l in r.get("lines", [])]

    def ocr_lines(self, force: bool = False) -> list[dict]:
        """兼容旧接口：截图 + 整屏 OCR。"""
        self._n += 1
        shot = self.browser.screenshot(self.run_dir / f"flow-{self._n:03d}.png")
        return self.ocr_lines_of(shot)

    def click_text(self, text: str) -> dict:
        return self.tools.click(text)

    def touch_at(self, x: float, y: float) -> None:
        self.browser.touch_tap(x, y)

    def click_at(self, x: float, y: float) -> None:
        self.browser.click_at(x, y)

    def screenshot(self, name: str) -> str:
        self._n += 1
        return self.browser.screenshot(self.run_dir / f"{name}-{self._n:03d}.png")

    def state_hash(self) -> str:
        return self.tools.state_hash()

    def screenshot_hash(self) -> str:
        return self.browser.screenshot_hash()

    def wait(self, sec: float) -> None:
        time.sleep(sec)


# ============================================================================
# 3. 智能体主循环
# ============================================================================
class ProgressGuard:
    """防死循环：连续 N 步画面指纹不变 → 判定卡住。

    这是上一版最大的毛病：脚本疯狂点同一个按钮，画面没变，但没人发现。
    现在每步都取一次画面指纹，连续 3 步一样就强制停下并说明卡在哪。
    """

    def __init__(self, window: int = 3) -> None:
        self.window = window
        self.hashes: list[str] = []
        self.static_steps = 0

    def update(self, h: str) -> bool:
        """返回 True 表示"卡住了"。"""
        if not h:
            return False
        if self.hashes and self.hashes[-1] == h:
            self.static_steps += 1
        else:
            self.static_steps = 0
        self.hashes.append(h)
        self.hashes = self.hashes[-self.window:]
        return self.static_steps >= self.window - 1


class Agent:
    def __init__(self, llm, tools: dict[str, Tool], system_prompt: str, max_steps: int = 25,
                 guard: Guard | None = None, verbose: bool = True,
                 fingerprint=None) -> None:
        self.llm = llm
        self.tools = tools
        self.system_prompt = system_prompt
        self.max_steps = max_steps
        self.guard = guard
        self.verbose = verbose
        self.fingerprint = fingerprint          # 可选：返回画面指纹的函数
        self.progress = ProgressGuard()
        self.messages: list[dict] = []
        self.trace: list[dict] = []

    def run(self, goal: str) -> str:
        self.messages = [{"role": "system", "content": self.system_prompt}, {"role": "user", "content": goal}]
        self._log(f"目标：{goal}")

        for step in range(1, self.max_steps + 1):
            if self.guard and self.guard.should_stop():
                return "[已急停] 检测到 STOP 文件，任务中断"

            resp = self.llm.chat(self.messages, [t.schema() for t in self.tools.values()])
            if not resp.tool_calls:
                self._log(f"[第{step}步] 结束：{resp.content}")
                return resp.content or ""

            self.messages.append(resp.as_message())
            for call in resp.tool_calls:
                self._log(f"[第{step}步] {call.name}({json.dumps(call.args, ensure_ascii=False)})")
                result = self._execute(call)
                self.messages.append({"role": "tool", "tool_call_id": call.id or "call_0",
                                      "content": json.dumps(result, ensure_ascii=False)})
                self._log(f"         → {self._short(result)}")
                self.trace.append({"step": step, "tool": call.name, "args": call.args, "result": result})

            # 每步之后检查画面有没有变化
            if self.fingerprint:
                try:
                    h = self.fingerprint()
                    if self.progress.update(h):
                        msg = (f"[卡住] 连续 {self.progress.static_steps + 1} 步画面没有任何变化，"
                               f"已强制停止以免死循环。最后动作：{self.trace[-1]['tool'] if self.trace else '无'}")
                        self._log(msg)
                        return msg
                except Exception as e:  # noqa: BLE001
                    self._log(f"（指纹获取失败，跳过卡住检测：{type(e).__name__}）")

        return f"[未完成] 达到最大步数 {self.max_steps}，已停止。"

    def _execute(self, call: ToolCall):
        tool = self.tools.get(call.name)
        if tool is None:
            return {"ok": False, "error": f"未知工具 {call.name}，可用：{list(self.tools)}"}
        try:
            return tool.func(**call.args)
        except TypeError as e:
            return {"ok": False, "error": f"参数不匹配：{e}。schema={tool.parameters}"}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": f"{type(e).__name__}: {e}"}

    def _short(self, result) -> str:
        s = json.dumps(result, ensure_ascii=False)
        return s if len(s) <= 160 else s[:160] + "…"

    def _log(self, msg: str) -> None:
        if self.verbose:
            print("  " + msg)


# ============================================================================
# 4. 离线模式：脚本策略（只对本地假游戏有意义，用来验证链路）
# ============================================================================
class ScriptedPlayer:
    def __init__(self, target_level: int = 3) -> None:
        self.target = target_level
        self.calls = 0

    @staticmethod
    def _num(text: str, label: str):
        m = re.search(label + r"\s*[:：]?\s*(\d+)", text or "")
        return int(m.group(1)) if m else None

    def _state(self, messages: list[dict]):
        for m in reversed(messages):
            if m.get("role") != "tool":
                continue
            try:
                data = json.loads(m["content"])
            except Exception:
                continue
            if isinstance(data, dict):
                if "buttons" in data:
                    return data
                if isinstance(data.get("state_after"), dict) and "buttons" in data["state_after"]:
                    return data["state_after"]
        return None

    def _tool(self, name: str, **args) -> LLMResponse:
        return LLMResponse(content=None, tool_calls=[ToolCall(name=name, args=args, id=f"m{self.calls}")])

    def chat(self, messages: list[dict], tools: list[dict]) -> LLMResponse:
        self.calls += 1
        st = self._state(messages)
        if st is None:
            return self._tool("observe")
        text = st.get("text", "")
        lv = self._num(text, "等级") or 1
        if lv >= self.target:
            return LLMResponse(content=f"目标达成：角色已到 Lv.{lv}。", tool_calls=[])
        buttons = {b.get("text", ""): b for b in st.get("buttons", [])}

        def usable(prefix: str):
            for label, b in buttons.items():
                if label.startswith(prefix) and not b.get("disabled") and b.get("allowed", True):
                    return b
            return None

        for prefix in ("升级", "讨伐妖兽", "打坐", "领取金币"):
            b = usable(prefix)
            if b is not None:
                return self._tool("click_index", index=b["i"])
        return self._tool("wait", ms=800)


# ============================================================================
# 5. 提示词
# ============================================================================
SYSTEM_PROMPT = """# 角色
你是网页操作智能体。你能观察页面、点击元素、识别截图文字、等待。

# 两种页面，两种打法
## A. 普通网页（DOM 可读）
1. 先 observe：读文本、看按钮（i 序号、text、disabled、allowed）。
2. 用一个动作（click / click_index / click_xy），动作返回里有 state_after。
3. 判断是否生效，再决定下一步。

## B. canvas 游戏（observe 的文本几乎是空的、按钮列表为空）
1. 先 look：它会截图并识别整屏文字，返回每行文字和坐标。
2. 用 click_text_ocr("要点的文字") 点击；找不到就换更短的词（如把「点击返回」换成「返回」）。
3. 点击后再 look 一次，确认画面变了。
4. 任何时候都可以 screenshot 截一张存下来，供人工核查。

# 硬性规则
- 只点 allowed=true 且 disabled=false 的按钮；被护栏拦住（blocked=true）立刻放弃并说明。
- 数字只能来自 observe 的文本或 OCR 结果，禁止凭记忆编造。
- 花钱、充值、删除、退出的按钮，无论如何都不要点。
- 同一动作连续失败两次就换策略；最多 25 步；没进展就停下汇报卡在哪。
"""


# ============================================================================
# 6. Runner：把浏览器 + 工具 + 模型 + 护栏装配起来
# ============================================================================
class Runner:
    def __init__(self, profile: dict, headless: bool | None = None, port: int = 9222,
                 real: bool = False, api_key: str | None = None, api_base: str | None = None,
                 model: str | None = None, verbose: bool = True, attach: bool = True) -> None:
        self.profile = profile
        self.verbose = verbose
        self.run_dir = OUT_DIR / time.strftime("run-%Y%m%d-%H%M%S")
        self.run_dir.mkdir(parents=True, exist_ok=True)

        self.headless = profile.get("headless", False) if headless is None else headless
        # Electron 壳会把 CDP 端口通过环境变量传进来；附着模式下不允许自己启动浏览器
        import os as _os
        port = int(_os.environ.get("WGB_CDP_PORT", port))
        self.attach_only = _os.environ.get("WGB_ATTACH_ONLY") == "1" or bool(profile.get("attach_only"))
        self.browser = Browser(
            port=port,
            headless=self.headless,
            profile_dir=profile.get("profile_dir"),
            window_size=tuple(profile.get("window_size", [1280, 860])),
            offscreen=bool(profile.get("offscreen", False)),
        )
        if not (attach and self.browser.attach()):
            if self.attach_only:
                raise RuntimeError(
                    f"附着模式：需要已运行的浏览器（CDP 端口 {port}），但连接失败。\n"
                    "  这个模式用于 Electron 壳：请先启动 GameBrowser。"
                )
            self.browser.start()

        # 锁视口：坐标稳定的前提。锁不住就直接报错，不带着会漂移的坐标去点。
        vp = profile.get("viewport")
        if vp:
            w, h = int(vp[0]), int(vp[1])
            dsf = float(vp[2]) if len(vp) > 2 else 1.0
            res = self.browser.pin_viewport(w, h, dsf)
            self.viewport_check = res
            if not res["ok"]:
                print(f"  [警告] 视口没锁住：期望 {res['expected']}，实际 {res['actual']}")
            else:
                print(f"  [视口] 已锁定 {w}x{h} @{dsf}x")
        else:
            self.viewport_check = None

        self.guard = Guard(
            allow_texts=profile.get("allow_texts", []),
            deny_texts=profile.get("deny_texts", list(DEFAULT_DENY)),
            max_actions_per_minute=int(profile.get("max_actions_per_minute", 30)),
            workdir=HERE,
        )
        self.tools = GameTools(self.browser, self.guard, profile, self.run_dir)

        use_llm = real or profile.get("mode") == "llm"
        self.use_llm = use_llm
        self._llm_kwargs = {"api_key": api_key, "base_url": api_base, "model": model}
        self.llm = None if use_llm else ScriptedPlayer()   # 懒加载：--flow 模式不需要模型

    def _get_llm(self):
        if self.llm is None:
            self.llm = build_llm(**self._llm_kwargs)
        return self.llm

    # ------------------------------------------------------------------
    def open(self, url: str | None = None, extra_wait: float = 2.0) -> None:
        target = url or resolve_url(self.profile)
        self.browser.goto(target, extra_wait=extra_wait)

    def run_goal(self, goal: str, max_steps: int | None = None) -> tuple[str, Agent]:
        agent = Agent(self._get_llm(), self.tools.registry(), SYSTEM_PROMPT,
                      max_steps=int(max_steps or self.profile.get("max_steps", 25)),
                      guard=self.guard, verbose=self.verbose,
                      fingerprint=self.tools.state_hash)   # 每步取画面指纹，防死循环
        answer = agent.run(goal)
        return answer, agent

    def ensure_alive(self) -> bool:
        """断线重连入口：每次任务开始前调用。"""
        return self.browser.ensure()

    def run_flow(self, target: str = "main_city", max_loops: int = 40,
                 account: str = "", password: str = "", task_after: dict | None = None,
                 daily: bool = False) -> dict:
        if account:
            self.profile["account"] = account       # 供加速版 URL 缓存按账号存取
        """跑状态机：登录 → 跳过绑定 → 关公告 → 进入游戏 → 主城。

        默认不依赖大模型，纯规则；到主城后可以把 task_after 交给它执行（当前支持按文字点）。
        """
        from flow import Flow

        ctx = GameContext(self.browser, self.tools, self.profile, self.run_dir, self.verbose)
        f = Flow(ctx, account=account, password=password, verbose=self.verbose,
                 log_file=self.run_dir / "flow.log")
        res = f.run(target=target, max_loops=max_loops, task_after=task_after, daily=daily)
        (self.run_dir / "flow.json").write_text(
            json.dumps(res, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        return res

    def save_trace(self, goal: str, answer: str, agent: Agent, elapsed: float) -> Path:
        path = self.run_dir / "trace.json"
        path.write_text(json.dumps({
            "goal": goal, "answer": answer, "steps": len(agent.trace),
            "elapsed_s": round(elapsed, 1), "guard": self.guard.stats(),
            "trace": agent.trace, "messages": agent.messages,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        return path

    def close(self, keep_alive: bool = False) -> None:
        self.browser.close(keep_alive=keep_alive)


# ============================================================================
# 7. 探测模式：把页面结构导出来，方便写白名单和 OCR 区域
# ============================================================================
def probe(profile: dict, headless: bool, port: int) -> None:
    r = Runner(profile, headless=headless, port=port)
    try:
        r.open(extra_wait=3.0)
        st = r.tools.observe()
        out_dir = OUT_DIR / time.strftime("probe-%Y%m%d-%H%M%S")
        out_dir.mkdir(parents=True, exist_ok=True)
        shot = r.browser.screenshot(out_dir / "page.png")
        ocr_result = r.tools.ocr() if profile.get("ocr", {}).get("enabled") else None
        (out_dir / "observe.json").write_text(json.dumps(
            {"observe": st, "ocr": ocr_result}, ensure_ascii=False, indent=2), encoding="utf-8")

        w, h = r.browser.viewport()
        print(f"\n标题：{st['title']}")
        print(f"地址：{st['url']}")
        print(f"可视区：{w}x{h}")
        print(f"可见文本（前 400 字）：\n{st['text'][:400]}")
        print(f"\n可点元素 {len(st['buttons'])} 个（allowed=护栏是否放行）：")
        for btn in st["buttons"]:
            flags = []
            if btn.get("disabled"):
                flags.append("禁用")
            if not btn.get("allowed", True):
                flags.append("被拦:" + btn.get("blocked_reason", ""))
            print(f"  [{btn['i']:2d}] {btn['text'][:26]:<28} <{btn['tag']}> @({btn['x']},{btn['y']}) {' '.join(flags)}")
        if ocr_result:
            print("\nOCR：")
            for name, v in (ocr_result.get("regions") or {}).items():
                print(f"  [{name}] ok={v.get('ok')} ms={v.get('ms')} 数字={v.get('numbers')} 文本={v.get('text','')[:60]}")
        print(f"\n已保存：{out_dir}\\observe.json、page.png")
        print("下一步：把想允许的按钮文字填进 profile 的 allow_texts，把 OCR 区域调成你要的位置。")
    finally:
        r.close()


# ============================================================================
# 8. 入口
# ============================================================================
def main() -> None:
    ap = argparse.ArgumentParser(description="网页游戏自动化智能体 v2")
    ap.add_argument("--profile", default=None, help="配置文件，默认 profiles/mock.json")
    ap.add_argument("--real", action="store_true", help="用真实大模型决策")
    ap.add_argument("--probe", action="store_true", help="只探测页面结构，不自动操作")
    ap.add_argument("--list-tasks", action="store_true", help="列出任务表")
    ap.add_argument("--task", default=None, help="只跑指定名字的任务")
    ap.add_argument("--goal", default=None, help="临时覆盖任务目标（不写配置文件）")
    ap.add_argument("--flow", action="store_true", help="跑状态机（登录→绑定→公告→进入游戏→主城），不依赖大模型")
    ap.add_argument("--target", default="main_city", help="状态机目标状态，默认 main_city")
    ap.add_argument("--loops", type=int, default=40, help="状态机最大轮数")
    ap.add_argument("--account", default=None, help="登录账号（仅 --flow 用，不写配置文件）")
    ap.add_argument("--password", default=None, help="登录密码（仅 --flow 用，不写配置文件）")
    ap.add_argument("--daily", action="store_true", help="到主城后执行日常（按坐标图点开面板并领取）")
    ap.add_argument("--url", default=None, help="覆盖配置里的网址")
    ap.add_argument("--steps", type=int, default=None, help="最大步数")
    ap.add_argument("--headless", action="store_true", help="无头模式")
    ap.add_argument("--visible", action="store_true", help="强制有界面（推荐，能看见它在干什么）")
    ap.add_argument("--port", type=int, default=9222)
    ap.add_argument("--api-base", default=None)
    ap.add_argument("--model", default=None)
    ap.add_argument("--api-key", default=None)
    args = ap.parse_args()

    profile = load_profile(args.profile)
    print(f"配置：{profile['name']}  mode={profile.get('mode')}")

    if args.list_tasks:
        from scheduler import Scheduler
        s = Scheduler.from_profile(profile, state_path=OUT_DIR / "scheduler-state.json")
        print("任务表：")
        print(s.describe())
        return

    headless = None
    if args.headless:
        headless = True
    if args.visible:
        headless = False

    if args.probe:
        probe(profile, headless=(headless if headless is not None else False), port=args.port)
        return

    # 选任务
    tasks = profile.get("tasks", [])
    if args.task:
        tasks = [t for t in tasks if t.get("name") == args.task]
        if not tasks:
            raise SystemExit(f"没有叫「{args.task}」的任务")
    if args.goal:
        tasks = [{"name": "临时任务", "goal": args.goal, "max_steps": args.steps or 25}]
    if not tasks:
        tasks = [{"name": "默认任务", "goal": "看看当前页面，如果有关闭/确定按钮就点掉，然后结束。", "max_steps": args.steps or 10}]

    runner = Runner(profile, headless=headless, port=args.port, real=args.real,
                    api_key=args.api_key, api_base=args.api_base, model=args.model)
    try:
        if not runner.ensure_alive():
            raise SystemExit("浏览器无法启动/重连")
        runner.open(args.url)
        print(f"页面：{runner.browser.current_url()}")
        print(f"输出目录：{runner.run_dir}\n")

        # 只跑状态机：登录 → 跳过绑定 → 关公告 → 进入游戏 → 主城
        if args.flow:
            res = runner.run_flow(target=args.target, max_loops=args.loops,
                                  account=args.account or "", password=args.password or "",
                                  daily=args.daily)
            print("\n=== 状态机结果 ===")
            print("日志文件:", runner.run_dir / "flow.log")
            print("成功:", res.get("ok"), "| 到达:", res.get("state"),
                  "| 用时:", res.get("elapsed", "?"), "s")
            print("经过的状态:", " → ".join(res.get("visited", [])))
            print("\n步骤明细：")
            for s in res.get("steps", []):
                print(f"  {s['loop']:>2}. {s['state']:<12} → {s['action']:<18} {s['result'][:70]}")
            if res.get("daily"):
                print("\n=== 日常结果 ===")
                for pnl in res["daily"].get("panels", []):
                    print(f"  {pnl.get('panel')}: 领取={pnl.get('claimed')} 关闭={pnl.get('closed')} {pnl.get('reason','')}")
            if not res.get("ok"):
                print("\n失败原因:", res.get("reason"))
            return

        for task in tasks:
            print(f"=== 任务：{task['name']} ===")
            t0 = time.time()
            answer, agent = runner.run_goal(task["goal"], task.get("max_steps") or args.steps)
            elapsed = time.time() - t0
            print("\n结果：" + answer.strip())
            tp = runner.save_trace(task["goal"], answer, agent, elapsed)
            print(f"\n{len(agent.trace)} 步 / {elapsed:.1f}s ｜ 轨迹：{tp}")
            print(f"护栏：{runner.guard.stats()}")
            runner.tools.screenshot()
    except Exception:
        traceback.print_exc()
        raise SystemExit(1)
    finally:
        runner.close()


if __name__ == "__main__":
    main()
