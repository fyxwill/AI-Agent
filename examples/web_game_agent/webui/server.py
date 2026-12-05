#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
webui/server.py —— 本地 Web 控制台（零依赖）

功能：
    · 实时日志（SSE）+ 活跃度进度
    · 多账号本地配置（config.json，可保存密码）
    · 定时任务（每天 HH:MM 自动开跑）
    · 历史运行记录 + 截图回看

启动：
    python webui/server.py --open
"""
from __future__ import annotations

import argparse
import json
import queue
import sys
import threading
import time
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

HERE = Path(__file__).resolve().parent
AGENT_DIR = HERE.parent
sys.path.insert(0, str(AGENT_DIR))
sys.path.insert(0, str(HERE))

import config as cfg_mod  # noqa: E402

LOG_FILE = HERE / "run.log"
HISTORY_FILE = HERE / "history.json"
SHOTS_DIR = AGENT_DIR / "outputs"
MAX_LOG = 2000
MAX_HISTORY = 50

STATE: dict = {
    "running": False,
    "activity": None,
    "target": 120,
    "phase": "待启动",
    "error": None,
    "account": "",
    "started_at": None,
    "last_line": "",
    "run_dir": "",
}
LOGS: list[str] = []
SUBS: set[queue.Queue] = set()
LOCK = threading.Lock()
STOP = threading.Event()
WORKER: threading.Thread | None = None
SCHED_LAST: dict[str, str] = {}      # "HH:MM" -> "YYYY-MM-DD" 防重复触发


# ---------------- 基础工具 ----------------
def emit(line: str) -> None:
    with LOCK:
        LOGS.append(line)
        del LOGS[:-MAX_LOG]
        STATE["last_line"] = line
        for q in list(SUBS):
            try:
                q.put_nowait(("log", line))
            except Exception:
                pass
    try:
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def set_state(**kw) -> None:
    with LOCK:
        STATE.update(kw)
        payload = dict(STATE)
        for q in list(SUBS):
            try:
                q.put_nowait(("state", payload))
            except Exception:
                pass


def now() -> str:
    return time.strftime("%H:%M:%S")


def load_history() -> list[dict]:
    if not HISTORY_FILE.exists():
        return []
    try:
        return json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    except Exception:
        return []


def add_history(rec: dict) -> None:
    hist = load_history()
    hist.insert(0, rec)
    hist = hist[:MAX_HISTORY]
    try:
        HISTORY_FILE.write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


# ---------------- 任务执行 ----------------
def _patch_logging() -> None:
    import daily_exec as de

    def web_log(m: str) -> None:
        emit(f"[{now()}] {m}")

    de.log = web_log

    import flow as fl

    def flow_log(self, msg: str) -> None:
        emit(f"[{now()}] {msg}")
        if getattr(self, "log_file", None):
            try:
                with self.log_file.open("a", encoding="utf-8") as f:
                    f.write(f"[{now()}] {msg}\n")
            except Exception:
                pass

    fl.Flow.log = flow_log


def run_bot(account: str, password: str, target: int, account_name: str = "") -> None:
    set_state(running=True, error=None, phase="启动中", started_at=time.time(),
              activity=None, account=account_name or account, run_dir="")
    t_start = time.time()
    emit(f"[{now()}] === Web 控制台启动 === 账号 {account_name or account} 目标 {target}")
    bot = None
    result = {"ok": False, "activity": None, "error": None}
    try:
        _patch_logging()
        from daily_exec import DailyExec
        from game_agent import GameContext

        bot = DailyExec()
        orig_read = bot.read_activity

        def read_wrapped():
            if STOP.is_set():
                raise KeyboardInterrupt
            v = orig_read()
            if v is not None:
                set_state(activity=v)
            return v

        bot.read_activity = read_wrapped

        orig_ensure = bot.ensure_back_to_panel

        def ensure_wrapped():
            if STOP.is_set():
                raise KeyboardInterrupt
            return orig_ensure()

        bot.ensure_back_to_panel = ensure_wrapped

        set_state(phase="打开浏览器")
        bot.runner.open()
        set_state(run_dir=str(bot.out))
        if STOP.is_set():
            raise KeyboardInterrupt

        set_state(phase="登录并进入主城")
        res = bot.runner.run_flow(target="main_city", max_loops=25,
                                  account=account, password=password)
        emit(f"[{now()}] 进入主城：{res.get('ok')} 用时 {res.get('elapsed')}s")
        if not res.get("ok"):
            raise RuntimeError(f"没能进入主城（{res.get('state')}）")

        bot.b = bot.runner.browser
        bot.ctx = GameContext(bot.b, bot.runner.tools, bot.prof, bot.out, verbose=False)

        set_state(phase="状态归零")
        bot.normalize_state()

        set_state(phase="执行日常")
        out = bot.run_plan(target=target)
        act = out.get("activity")
        set_state(activity=act, phase="完成")
        emit(f"[{now()}] === 完成：活跃度 {act} / {target} ===")
        result = {"ok": True, "activity": act, "error": None}
    except KeyboardInterrupt:
        set_state(phase="已停止")
        emit(f"[{now()}] === 用户停止 ===")
        result = {"ok": False, "activity": None, "error": "用户停止"}
    except Exception as e:  # noqa: BLE001
        set_state(phase="出错", error=f"{type(e).__name__}: {e}")
        emit(f"[{now()}] ✘ 出错：{type(e).__name__}: {e}")
        result = {"ok": False, "activity": None, "error": f"{type(e).__name__}: {e}"}
    finally:
        run_dir = STATE.get("run_dir") or ""
        try:
            if bot is not None:
                run_dir = run_dir or str(getattr(bot, "out", ""))
                bot.close(keep_alive=True)
        except Exception:
            pass
        set_state(running=False)
        add_history({
            "started": t_start,
            "ended": time.time(),
            "duration": round(time.time() - t_start, 1),
            "account": account_name or account,
            "target": target,
            "activity": result["activity"],
            "ok": result["ok"],
            "error": result["error"],
            "run_dir": run_dir,
            "shot_dir": Path(run_dir).name if run_dir else "",
            "shots": list_shots(run_dir)[-6:],
        })


def list_shots(run_dir: str) -> list[str]:
    """列出某次运行目录下的截图（相对 outputs 的路径）。"""
    if not run_dir:
        return []
    try:
        d = Path(run_dir)
        if not d.exists():
            return []
        return sorted(p.name for p in d.glob("*.png"))
    except Exception:
        return []


# ---------------- 定时任务 ----------------
def scheduler_loop() -> None:
    while True:
        try:
            cfg = cfg_mod.load()
            sch = cfg.get("schedule") or {}
            if sch.get("enabled") and not STATE["running"]:
                now_hm = time.strftime("%H:%M")
                today = time.strftime("%Y-%m-%d")
                for t in sch.get("times") or []:
                    if t == now_hm and SCHED_LAST.get(t) != today:
                        SCHED_LAST[t] = today
                        acc = sch.get("account") or cfg.get("current") or ""
                        a = cfg_mod.find_account(acc) if acc else None
                        if not a and cfg["accounts"]:
                            a = cfg["accounts"][0]
                        if a:
                            emit(f"[{now()}] ⏰ 定时任务触发（{t}）→ 账号 {a.get('name')}")
                            STOP.clear()
                            global WORKER
                            WORKER = threading.Thread(
                                target=run_bot,
                                args=(a["account"], a["password"], int(cfg.get("target", 120)), a.get("name", "")),
                                daemon=True,
                            )
                            WORKER.start()
                        else:
                            emit(f"[{now()}] ⏰ 定时任务触发，但没有配置账号")
        except Exception as e:  # noqa: BLE001
            emit(f"[{now()}] 定时器异常：{type(e).__name__}")
        time.sleep(20)


# ---------------- HTTP ----------------
class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def _send(self, code: int, body: bytes, ctype: str = "text/plain; charset=utf-8") -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj, ensure_ascii=False).encode(), "application/json; charset=utf-8")

    def do_GET(self):                       # noqa: N802
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            self._send(200, (HERE / "index.html").read_bytes(), "text/html; charset=utf-8")
        elif path == "/api/status":
            with LOCK:
                self._json(dict(STATE))
        elif path == "/api/logs":
            self._sse()
        elif path == "/api/config":
            self._json(cfg_mod.load())
        elif path == "/api/history":
            self._json({"history": load_history()})
        elif path.startswith("/shots/"):
            self._shot(unquote(path[len("/shots/"):]))
        else:
            self._send(404, b"not found")

    def do_POST(self):                      # noqa: N802
        global WORKER
        path = urlparse(self.path).path
        n = int(self.headers.get("Content-Length") or 0)
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except Exception:
            body = {}

        if path == "/api/start":
            if STATE["running"]:
                self._json({"ok": False, "error": "已经在运行"}, 409)
                return
            account = str(body.get("account") or "")
            password = str(body.get("password") or "")
            name = str(body.get("name") or "")
            target = int(body.get("target") or 120)
            if not account or not password:
                self._json({"ok": False, "error": "账号或密码为空"}, 400)
                return
            STOP.clear()
            WORKER = threading.Thread(target=run_bot, args=(account, password, target, name), daemon=True)
            WORKER.start()
            self._json({"ok": True})

        elif path == "/api/stop":
            STOP.set()
            emit(f"[{now()}] >>> 收到停止指令")
            self._json({"ok": True})

        elif path == "/api/config":
            saved = cfg_mod.save(body)
            emit(f"[{now()}] 配置已保存（账号 {len(saved['accounts'])} 个，定时 {'开' if saved['schedule']['enabled'] else '关'}）")
            self._json({"ok": True, "config": saved})

        else:
            self._send(404, b"not found")

    def _shot(self, rel: str) -> None:
        """安全地提供 outputs 下的截图。"""
        try:
            target = (SHOTS_DIR / rel).resolve()
            if not str(target).startswith(str(SHOTS_DIR.resolve())) or not target.is_file():
                self._send(404, b"not found")
                return
            self._send(200, target.read_bytes(), "image/png")
        except Exception:
            self._send(404, b"not found")

    def _sse(self) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.send_header("X-Accel-Buffering", "no")
        self.end_headers()
        q: queue.Queue = queue.Queue()
        with LOCK:
            SUBS.add(q)
            history = list(LOGS[-300:])
            state = dict(STATE)
        try:
            self.wfile.write(f"event: state\ndata: {json.dumps(state, ensure_ascii=False)}\n\n".encode())
            for line in history:
                self.wfile.write(f"event: log\ndata: {json.dumps(line, ensure_ascii=False)}\n\n".encode())
            self.wfile.flush()
            while True:
                try:
                    kind, payload = q.get(timeout=15)
                except queue.Empty:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    continue
                data = json.dumps(payload, ensure_ascii=False)
                self.wfile.write(f"event: {kind}\ndata: {data}\n\n".encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError, OSError):
            pass
        finally:
            with LOCK:
                SUBS.discard(q)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--open", action="store_true")
    args = ap.parse_args()
    url = f"http://127.0.0.1:{args.port}/"
    threading.Thread(target=scheduler_loop, daemon=True).start()
    srv = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"[webui] 控制台已启动：{url}")
    print(f"[webui] 配置文件：{cfg_mod.CFG}")
    print(f"[webui] 日志文件：{LOG_FILE}")
    if args.open:
        threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n[webui] 已退出")


if __name__ == "__main__":
    main()
