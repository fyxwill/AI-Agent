#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
browser.py —— 零依赖的 Chrome 浏览器驱动（基于 CDP：Chrome DevTools Protocol）

为什么不用 Selenium / Playwright？
  1) 不用装任何第三方库，pip 都不需要；
  2) 直接控制你电脑上已经装好的 Chrome，登录态、插件、字体都是真的；
  3) 原理看得见——Selenium / Playwright 底层发的也是 CDP 命令，你自己发一遍就懂了。

原理三句话：
  ① 用 --remote-debugging-port 启动 Chrome，它会在本机开一个 HTTP 调试端口；
  ② GET http://127.0.0.1:<port>/json/list 能拿到每个标签页的 WebSocket 地址；
  ③ 通过 WebSocket 发 JSON 命令（Page.navigate / Runtime.evaluate / Input.dispatchMouseEvent ...）。

被 game_agent.py 使用，也可以单独 import 用来做别的网页自动化。
"""
from __future__ import annotations

import base64
import json
import os
import socket
import struct
import subprocess
import time
import urllib.request
from pathlib import Path

CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0


# ============================================================================
# 1. 极简 WebSocket 客户端（RFC 6455，只实现客户端需要的部分）
# ============================================================================
class WebSocket:
    def __init__(self, url: str, timeout: float = 60.0) -> None:
        assert url.startswith("ws://"), f"只支持 ws:// 地址：{url}"
        hostport, _, path = url[5:].partition("/")
        host, _, port = hostport.partition(":")
        self.host, self.port = host, int(port or 80)
        self.sock = socket.create_connection((self.host, self.port), timeout=timeout)
        self.sock.settimeout(timeout)
        self._buf = b""
        self._handshake("/" + path)

    def _handshake(self, path: str) -> None:
        key = base64.b64encode(os.urandom(16)).decode()
        req = (
            f"GET {path} HTTP/1.1\r\n"
            f"Host: {self.host}:{self.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        self.sock.sendall(req.encode())
        buf = b""
        while b"\r\n\r\n" not in buf:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("WebSocket 握手失败：连接被关闭")
            buf += chunk
        head, _, self._buf = buf.partition(b"\r\n\r\n")
        if b"101" not in head.split(b"\r\n")[0]:
            raise ConnectionError(f"WebSocket 握手被拒绝：{head[:200]!r}")

    # -- 底层收发 --------------------------------------------------------
    def _recv_exact(self, n: int) -> bytes:
        while len(self._buf) < n:
            chunk = self.sock.recv(65536)
            if not chunk:
                raise ConnectionError("连接被对端关闭")
            self._buf += chunk
        out, self._buf = self._buf[:n], self._buf[n:]
        return out

    def _send_frame(self, opcode: int, data: bytes) -> None:
        header = bytearray([0x80 | opcode])          # FIN=1
        n = len(data)
        if n < 126:
            header.append(0x80 | n)                  # 客户端必须掩码
        elif n < 65536:
            header.append(0x80 | 126)
            header += struct.pack(">H", n)
        else:
            header.append(0x80 | 127)
            header += struct.pack(">Q", n)
        mask = os.urandom(4)
        header += mask
        masked = bytes(b ^ mask[i & 3] for i, b in enumerate(data))
        self.sock.sendall(bytes(header) + masked)

    def send(self, text: str) -> None:
        self._send_frame(0x1, text.encode("utf-8"))

    def recv(self) -> str:
        parts: list[bytes] = []
        while True:
            b1, b2 = self._recv_exact(2)
            fin, opcode = b1 & 0x80, b1 & 0x0F
            masked, n = b2 & 0x80, b2 & 0x7F
            if n == 126:
                n = struct.unpack(">H", self._recv_exact(2))[0]
            elif n == 127:
                n = struct.unpack(">Q", self._recv_exact(8))[0]
            mask = self._recv_exact(4) if masked else b""
            payload = self._recv_exact(n) if n else b""
            if mask:
                payload = bytes(b ^ mask[i & 3] for i, b in enumerate(payload))
            if opcode == 0x8:                        # close
                raise ConnectionError("WebSocket 已关闭")
            if opcode == 0x9:                        # ping -> pong
                self._send_frame(0xA, payload)
                continue
            if opcode == 0xA:                        # pong
                continue
            parts.append(payload)
            if fin:
                return b"".join(parts).decode("utf-8")

    def close(self) -> None:
        try:
            self._send_frame(0x8, b"")
        except Exception:
            pass
        try:
            self.sock.close()
        except Exception:
            pass


# ============================================================================
# 2. CDP 会话：发命令 / 收结果
# ============================================================================
class CDPSession:
    def __init__(self, ws_url: str) -> None:
        self.ws = WebSocket(ws_url)
        self._id = 0
        self.events_seen = 0

    def send(self, method: str, timeout: float | None = None, **params) -> dict:
        """发一条 CDP 命令并等待同 id 的结果。

        ⚠️ 必须支持超时：渲染器繁忙时 Runtime.evaluate 能阻塞几十秒到几分钟
        （实测 skip_bind 一次调用卡到 179 秒），不设超时的代价是整条流程被拖死。
        """
        self._id += 1
        mid = self._id
        old = None
        if timeout is not None:
            old = self.ws.sock.gettimeout()
            self.ws.sock.settimeout(timeout)
        try:
            self.ws.send(json.dumps({"id": mid, "method": method, "params": params}, ensure_ascii=False))
            while True:
                msg = json.loads(self.ws.recv())
                if msg.get("id") == mid:
                    if "error" in msg:
                        raise RuntimeError(f"CDP {method} 失败：{msg['error']}")
                    return msg.get("result", {})
                self.events_seen += 1          # 其它都是事件（网络请求、生命周期等），跳过
        finally:
            if old is not None:
                try:
                    self.ws.sock.settimeout(old)
                except Exception:
                    pass

    def eval_js(self, expression: str, timeout: float = 10.0):
        """在页面里执行 JS，返回其值的 JSON 形式。"""
        res = self.send(
            "Runtime.evaluate",
            timeout=timeout,
            expression=expression,
            returnByValue=True,
            awaitPromise=True,
            userGesture=True,
        )
        if "exceptionDetails" in res:
            raise RuntimeError(f"页面 JS 报错：{res['exceptionDetails']}")
        return res.get("result", {}).get("value")

    def close(self) -> None:
        self.ws.close()


# ============================================================================
# 3. 浏览器：启动 Chrome、开标签页、常用动作
# ============================================================================
def _find_chrome() -> str:
    candidates = [
        os.environ.get("CHROME_PATH", ""),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        "/usr/bin/google-chrome", "/usr/bin/chromium", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    ]
    for p in candidates:
        if p and Path(p).exists():
            return p
    raise FileNotFoundError("找不到 Chrome/Edge，可设置环境变量 CHROME_PATH 指向可执行文件")


class Browser:
    """一个由你代码控制的 Chrome。用完记得 close()。"""

    def __init__(
        self,
        port: int = 9222,
        headless: bool = True,
        profile_dir: str | os.PathLike | None = None,
        window_size: tuple[int, int] = (1280, 860),
        offscreen: bool = False,
        chrome_path: str | None = None,
    ) -> None:
        self.port = port
        self.headless = headless
        # 默认用"固定 profile"：登录一次以后一直有效（临时 profile 每次都要重新登录）
        # ⚠️ 必须转成绝对路径：Chrome 收到相对路径的 --user-data-dir 会忽略它、
        #    转而复用"用户默认配置"，于是报"已在另一个浏览器会话中打开"并直接退出。
        _pd = profile_dir if profile_dir is not None else Path(__file__).resolve().parent / ".profiles" / f"chrome-{port}"
        self.profile_dir = str(Path(_pd).resolve())
        self.window_size = window_size
        self.offscreen = offscreen
        self.chrome_path = chrome_path or _find_chrome()
        self.proc: subprocess.Popen | None = None
        self.session: CDPSession | None = None
        self.last_url: str | None = None

    # -- 生命周期 --------------------------------------------------------
    def _clean_crashpad(self) -> None:
        """删掉 profile 里的 Crashpad 目录：权限损坏时 Chrome 会因 crashpad 起不来而退出。"""
        try:
            import shutil
            for name in ("Crashpad", "crashpad", "SwReporter"):
                d = Path(self.profile_dir) / name
                if d.exists():
                    shutil.rmtree(d, ignore_errors=True)
        except Exception:
            pass

    def start(self, timeout: float = 25.0) -> "Browser":
        Path(self.profile_dir).mkdir(parents=True, exist_ok=True)
        self._clean_crashpad()
        args = [
            self.chrome_path,
            f"--remote-debugging-port={self.port}",
            f"--user-data-dir={self.profile_dir}",
            f"--window-size={self.window_size[0]},{self.window_size[1]}",
            "--no-first-run",
            "--no-default-browser-check",
            "--force-device-scale-factor=1",     # 关键：干掉高分屏 DPI 缩放，否则截图和坐标对不上
            "--disable-background-networking",
            "--disable-features=Translate,MediaRouter",
            "--disable-crash-reporter",          # crashpad 启动失败会导致 Chrome 直接退出
            "--disable-breakpad",
            "--no-crash-upload",
            "--mute-audio",
        ]
        if self.offscreen:
            # 把窗口挪到屏幕外：不抢前台、不弹出，但保持"可见"以便正常渲染和截图
            # 只把窗口挪到屏幕外，不最小化：最小化会让渲染/输入被节流，游戏会卡
            args += ["--window-position=-2400,-2400",
                     "--disable-backgrounding-occluded-windows",   # 关键：屏幕外/被遮挡仍正常渲染
                     "--disable-renderer-backgrounding",
                     "--disable-background-timer-throttling"]
        args += ["about:blank",
        ]
        if self.headless:
            args.insert(1, "--headless=new")
        # Linux 适配：root 下必须 --no-sandbox；容器/云主机 /dev/shm 小，要禁用它
        if os.name != "nt":
            args.append("--disable-dev-shm-usage")
            if hasattr(os, "geteuid") and os.geteuid() == 0:
                args.append("--no-sandbox")
        self._start_once(args, timeout)
        if self.session is not None:
            return self
        # 第一次失败 → 用更保守的参数重试一次（禁用 Chrome 自带沙箱，兼容受限令牌环境）
        print("  [Chrome] 首次启动失败，改用保守参数重试…")
        retry = list(args)
        retry.insert(1, "--no-sandbox")
        retry.insert(2, "--disable-gpu")
        self._start_once(retry, timeout)
        if self.session is not None:
            return self
        raise RuntimeError(self._fail_msg())

    def _fail_msg(self) -> str:
        tail = getattr(self, "_last_tail", "")
        exited = getattr(self, "_last_exited", True)
        # 精确识别几种典型失败
        hint = ""
        if "mojo" in tail and "拒绝访问" in tail:
            hint = (
                "\n  ⚠ 检测到 mojo 通道被拒（0x5）：Chrome 运行在**受限令牌/沙箱**里。\n"
                "     → 请在你自己的系统终端里运行（不要通过 AI 工具、沙箱、计划任务受限账户启动）。\n"
                "     → 或者右键“以管理员身份运行”通常也能解决权限问题。\n"
            )
        elif "crashpad" in tail and "拒绝访问" in tail:
            hint = (
                "\n  ⚠ 检测到 crashpad 被拒（0x5）：安全软件拦了 Chrome 的崩溃上报进程。\n"
                "     → 把 Chrome 与程序目录加入杀毒白名单；本程序已加 --disable-crash-reporter 仍无效时请用系统终端运行。\n"
            )
        elif "已在另一个浏览器会话中打开" in tail:
            hint = (
                "\n  ⚠ profile 被占用：请关闭残留的 chrome.exe（任务管理器），或换一个 profile 目录。\n"
            )
        return (
            "Chrome 调试端口没起来。\n"
            f"  Chrome 进程是否已退出：{exited}\n"
            f"  Chrome 输出（最后几行）：\n{tail}\n"
            "  常见原因与处理：\n"
            "  1) 若出现 'crashpad ... OpenProcess: 拒绝访问' → 安全软件拦截了崩溃上报进程；\n"
            "     本程序已加 --disable-crash-reporter/--disable-breakpad，仍失败请把该目录加入杀毒白名单。\n"
            "  2) 若出现 '已在另一个浏览器会话中打开' → 该 profile 被占用：关掉残留 chrome.exe；\n"
            "  3) 端口被占用 → 换个端口（--port）；\n"
            "  4) 用管理员/受限令牌运行可能失败 → 用普通终端运行，不要放进沙箱。"
            + hint +
            f"\n  完整日志：{getattr(self, '_chrome_log', '')}"
        )

    # -- 内部：启动一次 -------------------------------------------------
    def _start_once(self, args: list[str], timeout: float) -> None:
        self.session = None
        log_dir = Path(__file__).resolve().parent / "logs"
        log_dir.mkdir(exist_ok=True)
        self._chrome_log = log_dir / "chrome-start.log"
        self._chrome_log.write_text(" ".join(args) + "\n", encoding="utf-8")
        self._chrome_fh = self._chrome_log.open("a", encoding="utf-8", errors="replace")
        self.proc = subprocess.Popen(
            args, stdout=self._chrome_fh, stderr=self._chrome_fh, creationflags=CREATE_NO_WINDOW
        )
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                self._http("/json/version")
                target = self._pick_page_target()
                self.session = CDPSession(target["webSocketDebuggerUrl"])
                self.session.send("Page.enable")
                self.session.send("Runtime.enable")
                return True
            except Exception:
                time.sleep(0.3)
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
        except Exception:
            pass
        tail = ""
        try:
            if getattr(self, "_chrome_log", None) and self._chrome_log.exists():
                lines = self._chrome_log.read_text(encoding="utf-8", errors="replace").splitlines()[-8:]
                tail = "\n".join(lines)
        except Exception:
            pass
        exited = self.proc.poll() is not None if self.proc else True
        self._last_tail = tail
        self._last_exited = exited
        return False

    def attach(self, timeout: float = 5.0) -> bool:
        """附着到已经在跑的 Chrome（调试端口可用时），避免重启浏览器 + 重新登录。

        这是把单轮 4~5 分钟降到几十秒的关键：进主城一次后，后续所有任务复用同一个会话。
        """
        try:
            self._http("/json/version")
        except Exception:
            return False
        try:
            target = self._pick_page_target()
            self.session = CDPSession(target["webSocketDebuggerUrl"])
            self.session.send("Page.enable", timeout=timeout)
            self.session.send("Runtime.enable", timeout=timeout)
            print(f"  [附着] 已连接到运行中的 Chrome ({target.get('url', '')[:60]})")
            return True
        except Exception:
            self.session = None
            return False

    def close(self, keep_alive: bool = False) -> None:
        """keep_alive=True 时只断开 CDP 连接、不结束 Chrome 进程（留给下一个脚本复用）。"""
        try:
            if self.session:
                self.session.close()
        except Exception:
            pass
        if keep_alive:
            self.proc = None
            return
        try:
            if self.proc and self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
        except Exception:
            pass

    # -- 内部工具 --------------------------------------------------------
    def _http(self, path: str) -> dict:
        url = f"http://127.0.0.1:{self.port}{path}"
        with urllib.request.urlopen(url, timeout=5) as r:
            return json.loads(r.read().decode("utf-8"))

    def _pick_page_target(self) -> dict:
        targets = self._http("/json/list")
        for t in targets:
            if t.get("type") == "page" and t.get("webSocketDebuggerUrl"):
                return t
        raise RuntimeError("没有可用的页面标签")

    # -- 导航 ------------------------------------------------------------
    def goto(self, url: str, wait: str = "complete", extra_wait: float = 0.8, timeout: float = 30.0) -> None:
        assert self.session
        self.last_url = url
        self.session.send("Page.navigate", url=url)
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                state = self.session.eval_js("document.readyState")
            except Exception:
                state = None
            if state == wait or (wait == "interactive" and state in ("interactive", "complete")):
                break
            time.sleep(0.2)
        time.sleep(extra_wait)          # 给前端框架/H5 游戏渲染留点时间

    def reload(self, extra_wait: float = 1.0) -> None:
        assert self.session
        self.session.send("Page.reload")
        time.sleep(extra_wait)

    def bring_to_front(self) -> None:
        """把窗口拉到最前，让人能看见它在干什么。"""
        try:
            assert self.session
            self.session.send("Page.bringToFront")
        except Exception:
            pass

    def is_connected(self) -> bool:
        """CDP 连接还活着吗？（页面崩溃、浏览器被关掉都会返回 False）"""
        if not self.session:
            return False
        try:
            return self.session.eval_js("1+1", timeout=5) == 2
        except Exception:
            return False

    def ensure(self, timeout: float = 30.0) -> bool:
        """断线自愈：连不上就重启 Chrome 并回到上次的页面。返回是否（重新）就绪。

        这就是"断线重连"的全部内容：探测 → 清场 → 重启 → 回到原页 → 恢复登录态（profile 保留）。
        """
        if self.is_connected():
            return True
        print("  [重连] CDP 连接已断开，重启浏览器…")
        try:
            self.close()
        except Exception:
            pass
        self.proc = None
        self.session = None
        try:
            self.start(timeout=timeout)
            if self.last_url:
                self.goto(self.last_url, extra_wait=2.0)
            print("  [重连] 已恢复")
            return True
        except Exception as e:  # noqa: BLE001
            print(f"  [重连] 失败：{e}")
            return False

    def current_url(self) -> str:
        assert self.session
        return self.session.eval_js("location.href")

    def viewport(self) -> tuple[int, int]:
        """页面可视区尺寸，用于把"相对坐标"换算成像素。"""
        assert self.session
        size = self.session.eval_js("[window.innerWidth, window.innerHeight]") or [1280, 800]
        return int(size[0]), int(size[1])

    # -- 视口锁定（坐标稳定的前提）------------------------------------------
    def pin_viewport(self, width: int, height: int, dsf: float = 1.0) -> dict:
        """把视口锁成固定尺寸。H5 游戏按 innerWidth/Height 等比缩放，视口一变坐标就变。

        三件事一起做才能真的锁死：
          ① 启动参数 --window-size（窗口大小）
          ② 启动参数 --force-device-scale-factor=1（高分屏不缩放）
          ③ Emulation.setDeviceMetricsOverride（最终强制覆盖，连窗口边框影响都抹掉）
        然后回读真实值 —— 不一致就返回 ok=False，让上层报错退出，而不是继续瞎点。
        """
        assert self.session
        self.session.send("Emulation.setDeviceMetricsOverride", width=width, height=height,
                          deviceScaleFactor=dsf, mobile=False)
        time.sleep(0.4)
        actual = self.session.eval_js("[window.innerWidth, window.innerHeight, window.devicePixelRatio]") or [0, 0, 0]
        ok = (int(actual[0]) == width and int(actual[1]) == height and abs(float(actual[2]) - dsf) < 0.01)
        return {"ok": ok, "expected": [width, height, dsf], "actual": actual}

    def screenshot_hash(self) -> str:
        """当前画面指纹（用于判断"动作到底有没有生效"）。"""
        assert self.session
        import hashlib
        import tempfile
        fd, tmp = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            data = self.session.send("Page.captureScreenshot", format="png").get("data", "")
            raw = base64.b64decode(data)
            Path(tmp).write_bytes(raw)
            return hashlib.md5(raw).hexdigest()[:16]
        finally:
            try:
                os.unlink(tmp)
            except OSError:
                pass

    def wait_stable(self, interval: float = 0.4, timeout: float = 10.0) -> dict:
        """等画面稳定（连续两帧指纹相同），再让 OCR 去认字。

        直接 OCR 常常认到"过渡帧"（模糊、半透明、加载中），识别率会掉一半。
        """
        t0 = time.time()
        prev = self.screenshot_hash()
        frames = 1
        while time.time() - t0 < timeout:
            time.sleep(interval)
            cur = self.screenshot_hash()
            frames += 1
            if cur == prev:
                return {"ok": True, "stable_after_s": round(time.time() - t0, 2), "frames": frames}
            prev = cur
        return {"ok": False, "stable_after_s": round(time.time() - t0, 2), "frames": frames}

    # -- 观察 ------------------------------------------------------------
    def text(self, limit: int = 4000) -> str:
        """页面可见文本（含同源 iframe 里的文本；canvas 游戏可能几乎没有文本）。"""
        assert self.session
        raw = self.session.eval_js(
            r"""
(() => {
  const parts = [];
  if (document.body) parts.push(document.body.innerText || '');
  for (const f of document.querySelectorAll('iframe')) {
    try {
      const d = f.contentDocument;
      if (d && d.body) parts.push(d.body.innerText || '');
    } catch (e) {}
  }
  return parts.join('\n');
})()
"""
        ) or ""
        raw = "\n".join(line.strip() for line in raw.splitlines() if line.strip())
        return raw[:limit]

    def buttons(self, limit: int = 60) -> list[dict]:
        """收集页面上"看起来可以点"的元素：文本、中心坐标、是否禁用。

        会同时扫描同源 iframe（很多 H5 游戏把本体放在 iframe 里），坐标换算成顶层页面坐标。
        """
        assert self.session
        js = r"""
(() => {
  const docs = [document];
  for (const f of document.querySelectorAll('iframe')) {
    try { if (f.contentDocument && f.contentDocument.body) docs.push(f.contentDocument); } catch (e) {}
  }
  function absRect(el) {
    const r = el.getBoundingClientRect();
    let ox = 0, oy = 0, d = el.ownerDocument;
    while (d && d !== document) {
      const w = d.defaultView, fe = w && w.frameElement;
      if (!fe) break;
      const fr = fe.getBoundingClientRect();
      ox += fr.left; oy += fr.top;
      d = fe.ownerDocument;
    }
    return {x: r.left + ox, y: r.top + oy, w: r.width, h: r.height};
  }
  const sel = 'button, a, [role="button"], [role="checkbox"], [role="tab"], [role="switch"],' +
              ' input[type="button"], input[type="submit"], .btn, .button,' +
              ' [class*="btn"], [class*="button"], [class*="checkbox"], [onclick]';
  const out = [], seen = new Set();
  for (const doc of docs) {
    const win = doc.defaultView || window;
    for (const el of doc.querySelectorAll(sel)) {
      const r0 = el.getBoundingClientRect();
      if (r0.width < 4 || r0.height < 4) continue;
      const st = win.getComputedStyle(el);
      if (st.visibility === 'hidden' || st.display === 'none' || parseFloat(st.opacity) === 0) continue;
      const a = absRect(el);
      if (a.x + a.w < 0 || a.y + a.h < 0 || a.x > innerWidth || a.y > innerHeight) continue;
      let t = (el.innerText || el.value || el.getAttribute('aria-label') || el.title || '').trim();
      t = t.replace(/\s+/g, '');
      if (!t) t = '(图标/无文字)';
      if (t.length > 30) t = t.slice(0, 30) + '…';
      const key = t + '@' + Math.round(a.x) + ',' + Math.round(a.y);
      if (seen.has(key)) continue;
      seen.add(key);
      out.push({
        text: t, tag: el.tagName.toLowerCase(), id: el.id || '',
        cls: (el.className && typeof el.className === 'string') ? el.className.slice(0, 40) : '',
        x: Math.round(a.x + a.w / 2), y: Math.round(a.y + a.h / 2),
        disabled: !!(el.disabled || el.getAttribute('aria-disabled') === 'true'),
        in_frame: doc !== document
      });
    }
  }
  return out.slice(0, %d);
})()
""" % limit
        return self.session.eval_js(js) or []

    def screenshot(self, path: str | Path, timeout: float = 12.0, retries: int = 2) -> str:
        assert self.session
        # 机器内存紧张时渲染器会卡住：超时给宽一点，并且**自动重试**（实测重试常能成功）
        last = None
        for attempt in range(retries):
            old = self.session.ws.sock.gettimeout()
            try:
                self.session.ws.sock.settimeout(timeout)
                data = self.session.send("Page.captureScreenshot", format="png").get("data", "")
                p = Path(path)
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(base64.b64decode(data))
                return str(p)
            except Exception as e:  # noqa: BLE001
                last = e
                time.sleep(1.0 + attempt)
            finally:
                try:
                    self.session.ws.sock.settimeout(old)
                except Exception:
                    pass
        raise last  # type: ignore[misc]
        return str(p)

    # -- 行动 ------------------------------------------------------------
    def click_at(self, x: float, y: float, timeout: float = 6.0) -> bool:
        """在坐标处模拟真实鼠标点击。出错不抛异常（渲染器卡顿时继续流程）。"""
        try:
            self._click_at(x, y, timeout)
            return True
        except Exception as e:  # noqa: BLE001
            print(f"  [输入] 点击超时/失败：{type(e).__name__}")
            return False

    def _click_at(self, x: float, y: float, timeout: float = 6.0) -> None:
        assert self.session
        s = self.session
        s.send("Input.dispatchMouseEvent", timeout=timeout, type="mouseMoved", x=x, y=y, button="none", clickCount=0)
        time.sleep(0.05)
        s.send("Input.dispatchMouseEvent", timeout=timeout, type="mousePressed", x=x, y=y, button="left", clickCount=1)
        time.sleep(0.05)
        s.send("Input.dispatchMouseEvent", timeout=timeout, type="mouseReleased", x=x, y=y, button="left", clickCount=1)

    def click_text(self, text: str) -> dict:
        """按文本找按钮并点击。匹配顺序：选择器内精确 → 全文精确 → 选择器内包含 → 全文包含。

        同时支持同源 iframe；坐标会换算成顶层页面坐标后再点。
        """
        assert self.session
        js = r"""
(() => {
  const want = %s;
  const norm = s => (s || '').replace(/\s+/g, '').trim();

  const docs = [document];
  for (const f of document.querySelectorAll('iframe')) {
    try { if (f.contentDocument && f.contentDocument.body) docs.push(f.contentDocument); } catch (e) {}
  }
  function absRect(el) {
    const r = el.getBoundingClientRect();
    let ox = 0, oy = 0, d = el.ownerDocument;
    while (d && d !== document) {
      const w = d.defaultView, fe = w && w.frameElement;
      if (!fe) break;
      const fr = fe.getBoundingClientRect();
      ox += fr.left; oy += fr.top;
      d = fe.ownerDocument;
    }
    return {x: r.left + ox, y: r.top + oy, w: r.width, h: r.height};
  }
  function visible(el) {
    const r = el.getBoundingClientRect();
    const st = (el.ownerDocument.defaultView || window).getComputedStyle(el);
    return r.width >= 2 && r.height >= 2 && st.visibility !== 'hidden' &&
           st.display !== 'none' && parseFloat(st.opacity) !== 0;
  }
  const label = el => norm(el.innerText || el.value || el.getAttribute('aria-label') || el.title || '');

  const sel = 'button, a, [role="button"], [role="checkbox"], [role="tab"], [role="switch"],' +
              ' input[type="button"], input[type="submit"], .btn, .button,' +
              ' [class*="btn"], [class*="button"], [class*="checkbox"], [onclick]';

  let els = [];
  for (const doc of docs) {
    for (const el of doc.querySelectorAll(sel)) if (visible(el)) els.push(el);
  }

  const depth = el => el.querySelectorAll('*').length;
  const deepest = arr => arr.sort((a, b) => depth(a) - depth(b));

  let pick = deepest(els.filter(el => label(el) === want))[0];

  if (!pick) {
    const cands = [];
    for (const doc of docs) {
      for (const el of doc.querySelectorAll('body *')) {
        if (!visible(el) || label(el) !== want) continue;
        cands.push(el);
      }
    }
    pick = deepest(cands)[0];
  }
  if (!pick) pick = deepest(els.filter(el => label(el).includes(want)))[0];

  if (!pick) {
    return {ok: false, reason: '找不到文本为 "' + want + '" 的可点元素',
            candidates: els.map(label).filter(Boolean).slice(0, 25)};
  }
  const a = absRect(pick);
  return {ok: true, text: label(pick), tag: pick.tagName.toLowerCase(),
          x: Math.round(a.x + a.w / 2), y: Math.round(a.y + a.h / 2),
          disabled: !!(pick.disabled || pick.getAttribute('aria-disabled') === 'true')};
})()
""" % json.dumps(text, ensure_ascii=False)
        found = self.session.eval_js(js) or {}
        if not found.get("ok"):
            return found
        if found.get("disabled"):
            return {"ok": False, "reason": f"按钮「{found.get('text')}」当前不可用（disabled）"}
        self.click_at(found["x"], found["y"])
        return found

    def type_text(self, text: str) -> None:
        assert self.session
        self.session.send("Input.insertText", text=text)

    def touch_tap(self, x: float, y: float, timeout: float = 6.0) -> bool:
        try:
            self._touch_tap(x, y, timeout)
            return True
        except Exception as e:  # noqa: BLE001
            print(f"  [输入] 触摸超时/失败：{type(e).__name__}")
            return False

    def _touch_tap(self, x: float, y: float, timeout: float = 6.0) -> None:
        """触摸点击（H5 弹窗常常只认 touch 事件）。每个调用都必须带超时：
        渲染器繁忙时无超时的 CDP 调用会阻塞到 socket 默认的 60 秒，三次叠加就是 3 分钟。"""
        assert self.session
        s = self.session
        if not getattr(self, "_touch_enabled", False):
            try:
                s.send("Emulation.setTouchEmulationEnabled", timeout=timeout,
                       enabled=True, maxTouchPoints=1)
                self._touch_enabled = True
            except Exception as e:  # noqa: BLE001
                print(f"  [触摸] 开启触摸模拟失败：{type(e).__name__}")
        s.send("Input.dispatchTouchEvent", timeout=timeout, type="touchStart",
               touchPoints=[{"x": float(x), "y": float(y), "id": 1}])
        time.sleep(0.05)
        s.send("Input.dispatchTouchEvent", timeout=timeout, type="touchEnd", touchPoints=[])

    def press_key(self, key: str = "Enter", timeout: float = 6.0) -> bool:
        try:
            assert self.session
            for t in ("keyDown", "keyUp"):
                self.session.send("Input.dispatchKeyEvent", timeout=timeout, type=t, key=key, code=key,
                                  windowsVirtualKeyCode=13)
            return True
        except Exception as e:  # noqa: BLE001
            print(f"  [输入] 按键超时/失败：{type(e).__name__}")
            return False

    def scroll(self, dy: int = 400, timeout: float = 6.0) -> bool:
        try:
            assert self.session
            self.session.send("Input.dispatchMouseEvent", timeout=timeout, type="mouseWheel",
                              x=640, y=400, deltaX=0, deltaY=dy)
            return True
        except Exception as e:  # noqa: BLE001
            print(f"  [输入] 滚动超时/失败：{type(e).__name__}")
            return False

    def wait_for_text(self, text: str, timeout: float = 15.0) -> bool:
        """等某段文字出现（判断加载完成、奖励弹窗等）。"""
        assert self.session
        deadline = time.time() + timeout
        while time.time() < deadline:
            try:
                if text in (self.text(8000) or ""):
                    return True
            except Exception:
                pass
            time.sleep(0.3)
        return False


def tempfile_dir() -> Path:
    import tempfile

    return Path(tempfile.gettempdir())


def new_browser(headless: bool = True, port: int = 9222, profile: str | None = None) -> Browser:
    return Browser(port=port, headless=headless, profile_dir=profile).start()
