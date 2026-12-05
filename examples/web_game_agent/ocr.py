#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
ocr.py —— 截图文字识别（跨平台、零第三方依赖，能用的后端自动选）

后端一：Windows 自带 OCR（Windows.Media.Ocr）—— win32 上自动使用，不需要装任何东西
后端二：tesseract —— Linux/Windows 都行，需要 `apt install tesseract-ocr tesseract-ocr-chi-sim`
        裁剪/缩放用 Pillow（apt 的 python3-pil），有就用，没有就只能整图识别

为什么需要它：H5 游戏的本体常常画在 canvas 上、还套在跨域 iframe 里，
DOM 里读不到任何文字。这时候只能"截图 → 认字 → 按坐标点"。

接口（两种后端返回同一结构）：
    ocr.ocr(path, crop=(x,y,w,h), zoom=1.5) -> {
        "ok": bool, "backend": "tesseract" | "windows",
        "text": str, "lines": [{"text","x","y","w","h"}], "ms": int, "error": str
    }
    坐标已换算回**原图**坐标，可直接用于点击。

    ocr.find(lines, "点击返回")   -> 最匹配的一行
    ocr.digits(text)              -> 抽数字
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
PS_SCRIPT = HERE / "ocr.ps1"
SERVER_SCRIPT = HERE / "ocr_server.ps1"
_CACHE: dict[tuple, dict] = {}


# ============================================================================
# 常驻 OCR 服务（Windows 后端提速：2 秒 → 0.2 秒）
# ============================================================================
import atexit  # noqa: E402
import queue  # noqa: E402
import threading  # noqa: E402


class _OcrServer:
    def __init__(self) -> None:
        ps = _powershell()
        if ps is None or not SERVER_SCRIPT.exists():
            raise RuntimeError("没有 powershell 或 ocr_server.ps1")
        self.proc = subprocess.Popen(
            [ps, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(SERVER_SCRIPT)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            text=True, encoding="utf-8", errors="replace", bufsize=1,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.q: queue.Queue = queue.Queue()
        self._id = 0
        threading.Thread(target=self._reader, daemon=True).start()
        ready = self._read(timeout=30)          # 第一行是 {"ready":true}
        if not ready or not ready.get("ready"):
            raise RuntimeError(f"OCR 服务启动失败：{ready}")

    def _reader(self) -> None:
        try:
            for line in self.proc.stdout:      # type: ignore[union-attr]
                line = line.strip()
                if line:
                    self.q.put(line)
        except Exception:
            pass

    def _read(self, timeout: float) -> dict | None:
        try:
            return json.loads(self.q.get(timeout=timeout))
        except queue.Empty:
            return None

    def call(self, payload: dict, timeout: float = 30) -> dict | None:
        self._id += 1
        payload = dict(payload, id=self._id)
        try:
            self.proc.stdin.write(json.dumps(payload, ensure_ascii=False) + "\n")  # type: ignore[union-attr]
            self.proc.stdin.flush()                                                # type: ignore[union-attr]
        except Exception:
            return None
        for _ in range(50):                    # 跳过迟到的旧响应
            resp = self._read(timeout=timeout)
            if resp is None:
                return None
            if resp.get("id") == self._id:
                return resp
        return None

    def alive(self) -> bool:
        return self.proc.poll() is None

    def close(self) -> None:
        try:
            self.proc.kill()
        except Exception:
            pass


_SERVER: _OcrServer | None = None


def _server() -> _OcrServer | None:
    global _SERVER
    if _SERVER is not None and _SERVER.alive():
        return _SERVER
    try:
        _SERVER = _OcrServer()
    except Exception:
        _SERVER = None
    return _SERVER


@atexit.register
def _shutdown() -> None:
    if _SERVER is not None:
        _SERVER.close()


# ============================================================================
# 后端探测
# ============================================================================
def _powershell() -> str | None:
    if os.name != "nt":
        return None
    p = shutil.which("powershell.exe") or os.path.join(
        os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return p if p and Path(p).exists() else None


def _tesseract() -> str | None:
    return shutil.which("tesseract")


_BACKEND: str | None = None


def backend() -> str:
    """当前环境用哪个后端：windows / tesseract / none（结果缓存，探测一次就够）"""
    global _BACKEND
    if _BACKEND is not None:
        return _BACKEND
    result = "none"
    if _powershell() and PS_SCRIPT.exists():
        langs = available_languages()          # 这个调用本身要 1~2 秒，所以必须缓存
        if any(l.startswith("zh") for l in langs):
            result = "windows"
    if result == "none" and _tesseract():
        result = "tesseract"
    _BACKEND = result
    return result


def available() -> bool:
    return backend() != "none"


def _pil():
    try:
        from PIL import Image  # noqa: F401
        return True
    except Exception:
        return False


# ============================================================================
# 后端一：Windows 自带 OCR
# ============================================================================
def _ocr_windows(image_path: Path, crop, zoom, grayscale, threshold, timeout) -> dict:
    fd, out_json = tempfile.mkstemp(suffix=".json")
    os.close(fd)
    cmd = [_powershell(), "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(PS_SCRIPT),
           "-ImagePath", str(image_path), "-OutJson", out_json, "-Zoom", str(zoom)]
    if crop:
        cmd += ["-Crop", ",".join(str(int(v)) for v in crop)]
    if grayscale:
        cmd.append("-Grayscale")
    if threshold:
        cmd += ["-Threshold", str(int(threshold))]
    try:
        subprocess.run(cmd, capture_output=True, timeout=timeout,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        res = json.loads(Path(out_json).read_text(encoding="utf-8"))
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "error": f"{type(e).__name__}: {e}", "lines": [], "text": ""}
    finally:
        try:
            os.unlink(out_json)
        except OSError:
            pass
    res["backend"] = "windows"
    return res


# ============================================================================
# 后端二：tesseract
# ============================================================================
def _prepare_image(image_path: Path, crop, zoom, grayscale, threshold) -> Path:
    """裁剪 + 缩放 + 灰度，返回临时 png 的路径（没有 Pillow 就原样返回）"""
    if not _pil():
        if crop or zoom != 1:
            raise RuntimeError("这个环境没有 Pillow，无法裁剪/缩放；请 apt install python3-pil")
        return image_path

    from PIL import Image

    img = Image.open(image_path)
    if crop:
        x, y, w, h = (int(v) for v in crop)
        x = max(0, x); y = max(0, y)
        w = min(w, img.width - x); h = min(h, img.height - y)
        if w <= 0 or h <= 0:
            raise ValueError(f"裁剪区域无效：{crop}（原图 {img.width}x{img.height}）")
        img = img.crop((x, y, x + w, y + h))
    if zoom and zoom != 1:
        img = img.resize((max(1, int(img.width * zoom)), max(1, int(img.height * zoom))), Image.LANCZOS)
    if grayscale or threshold:
        img = img.convert("L")
    if threshold:
        img = img.point(lambda p: 255 if p >= threshold else 0)

    fd, tmp = tempfile.mkstemp(suffix=".png")
    os.close(fd)
    img.save(tmp)
    return Path(tmp)


def _ocr_tesseract(image_path: Path, crop, zoom, grayscale, threshold, timeout, psm: int = 6) -> dict:
    t0 = time.time()
    tmp = None
    try:
        tmp = _prepare_image(image_path, crop, zoom, grayscale, threshold)
        cmd = [_tesseract(), str(tmp), "stdout", "-l", "chi_sim+eng", "--psm", str(int(psm)), "tsv"]
        out = subprocess.run(cmd, capture_output=True, timeout=timeout)
        tsv = out.stdout.decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "backend": "tesseract", "text": "", "lines": [],
                "error": f"{type(e).__name__}: {e}"}
    finally:
        if tmp and tmp != image_path:
            try:
                tmp.unlink()
            except OSError:
                pass

    ox = int(crop[0]) if crop else 0
    oy = int(crop[1]) if crop else 0
    z = zoom if zoom else 1.0

    rows = [r.split("\t") for r in tsv.splitlines()[1:] if r.count("\t") >= 11]
    words = []
    for r in rows:
        try:
            level = int(r[0])
            if level != 5:                     # 只要词级
                continue
            conf = float(r[10])
            text = r[11].strip()
            if conf < 30 or not text:
                continue
            left, top, w, h = (int(r[6]), int(r[7]), int(r[8]), int(r[9]))
            words.append({
                "text": text,
                "x": left / z + ox, "y": top / z + oy,
                "w": w / z, "h": h / z,
                "line": (r[2], r[3], r[4]),     # block, par, line
            })
        except Exception:
            continue

    # 把词按行合并
    grouped: dict[tuple, list] = {}
    for w_ in words:
        grouped.setdefault(w_["line"], []).append(w_)
    lines = []
    for key, ws in grouped.items():
        ws.sort(key=lambda w_: w_["x"])
        text = "".join(w_["text"] for w_ in ws)
        x0 = min(w_["x"] for w_ in ws)
        y0 = min(w_["y"] for w_ in ws)
        x1 = max(w_["x"] + w_["w"] for w_ in ws)
        y1 = max(w_["y"] + w_["h"] for w_ in ws)
        lines.append({"text": text, "x": round(x0, 1), "y": round(y0, 1),
                      "w": round(x1 - x0, 1), "h": round(y1 - y0, 1)})
    lines.sort(key=lambda l: (round(l["y"] / 8), l["x"]))

    return {"ok": True, "backend": "tesseract", "text": "\n".join(l["text"] for l in lines),
            "lines": lines, "ms": int((time.time() - t0) * 1000), "error": None}


# ============================================================================
# 对外接口
# ============================================================================
def ocr(image_path: str | Path, crop=None, zoom: float = 1.0, grayscale: bool = False,
        threshold: int = 0, timeout: float = 60.0, use_cache: bool = True, psm: int = 6) -> dict:
    p = Path(image_path).resolve()
    if not p.exists():
        return {"ok": False, "error": f"图片不存在：{p}", "lines": [], "text": "", "backend": backend()}

    key = (str(p), p.stat().st_mtime_ns, crop, zoom, grayscale, threshold, psm)
    if use_cache and key in _CACHE:
        return _CACHE[key]

    bk = backend()
    if bk == "windows":
        res = None
        srv = _server()
        if srv is not None:
            r = srv.call({"path": str(p), "crop": list(crop) if crop else None,
                          "zoom": zoom, "grayscale": grayscale, "threshold": threshold},
                         timeout=timeout)
            if r and r.get("ok"):
                res = r
        if res is None:                       # 服务挂了就退回一次性调用
            res = _ocr_windows(p, crop, zoom, grayscale, threshold, timeout)
    elif bk == "tesseract":
        res = _ocr_tesseract(p, crop, zoom, grayscale, threshold, timeout, psm=psm)
    else:
        res = {"ok": False, "error": "没有可用的 OCR 后端（Windows OCR 或 tesseract 都没有）",
               "lines": [], "text": "", "backend": "none"}

    res.setdefault("lines", [])
    res.setdefault("text", "")
    if use_cache:
        _CACHE[key] = res
        if len(_CACHE) > 30:
            _CACHE.pop(next(iter(_CACHE)))
    return res


def brightness(image_path: str | Path, crop=None, timeout: float = 15.0) -> float | None:
    """测一块区域的亮度（0-255）。用来判断"有没有弹出遮罩层/面板"——
    canvas 游戏画面一直在动，截图 hash 不可靠，但弹窗会把背景压暗，亮度会明显变化。"""
    srv = _server()
    if srv is not None:
        r = srv.call({"op": "brightness", "path": str(Path(image_path).resolve()),
                      "crop": list(crop) if crop else None}, timeout=timeout)
        if r and r.get("ok"):
            return float(r.get("brightness"))
    return None


def find(lines: list[dict], want: str) -> dict | None:
    """在一堆 OCR 行里找目标：先精确，再去空格匹配，最后包含匹配。"""
    if not lines:
        return None
    norm = lambda s: re.sub(r"\s+", "", s or "")
    w = norm(want)
    for ln in lines:
        if norm(ln.get("text")) == w:
            return ln
    for ln in lines:
        if w in norm(ln.get("text")):
            return ln
    return None


def digits(text: str) -> list[int]:
    t = (text or "").replace("：", ":").replace("，", ",").replace("。", ".")
    t = t.translate(str.maketrans("０１２３４５６７８９", "0123456789"))
    return [int(x) for x in re.findall(r"-?\d+", t)]


def num_after(text: str, label: str) -> int | None:
    m = re.search(re.escape(label) + r"[\s:：]*(-?\d+)", text or "")
    return int(m.group(1)) if m else None


def available_languages() -> list[str]:
    """Windows OCR 支持的语言（tesseract 后端用 list_tesseract_langs）"""
    ps = _powershell()
    if ps is None:
        return []
    code = (
        "Add-Type -AssemblyName System.Runtime.WindowsRuntime | Out-Null;"
        "$null=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime];"
        "[Windows.Media.Ocr.OcrEngine]::AvailableRecognizerLanguages | ForEach-Object { $_.LanguageTag }"
    )
    try:
        out = subprocess.run([ps, "-NoProfile", "-Command", code], capture_output=True, timeout=20,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return [l.strip() for l in out.stdout.decode("utf-8", "replace").splitlines() if l.strip()]
    except Exception:
        return []


def list_tesseract_langs() -> list[str]:
    t = _tesseract()
    if not t:
        return []
    try:
        out = subprocess.run([t, "--list-langs"], capture_output=True, timeout=15)
        return [l.strip() for l in out.stdout.decode("utf-8", "replace").splitlines()[1:] if l.strip()]
    except Exception:
        return []


if __name__ == "__main__":
    import sys

    if len(sys.argv) < 2:
        print("用法: python ocr.py <图片> [x,y,w,h] [缩放]")
        raise SystemExit(1)
    print("背板:", backend(), "| tesseract 语言:", list_tesseract_langs())
    cr = tuple(int(v) for v in sys.argv[2].split(",")) if len(sys.argv) > 2 else None
    z = float(sys.argv[3]) if len(sys.argv) > 3 else 1.0
    r = ocr(sys.argv[1], crop=cr, zoom=z)
    print(f"ok={r.get('ok')} backend={r.get('backend')} ms={r.get('ms')} err={r.get('error')}")
    for line in r.get("lines", [])[:40]:
        print(f"  [{line['x']:.0f},{line['y']:.0f}] {line['text']}")
