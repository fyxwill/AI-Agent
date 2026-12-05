#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
matcher.py —— 找图 / 找色（零安装：只用 numpy + Pillow）

为什么自己写：
    OpenCV 的 matchTemplate 是最常用的找图方案，但这里 pip 装不上（沙箱权限），
    而内置 Python 已经有 numpy + Pillow —— 用 FFT 做归一化互相关（NCC），
    效果和 cv2.matchTemplate(TM_CCOEFF_NORMED) 基本等价。

能力：
    find_template(screen, tpl, threshold=0.8)  在整屏里找一张小图，返回中心坐标+匹配度
    find_all(...)                              找所有（多个相同按钮）
    find_color(screen, rgb, tol=12)            找某个颜色（比如红点/血条），返回质心
    capture_region(...)                        从整屏裁一块存成模板（做素材用）

坐标都是**整屏像素坐标**，可以直接喂给 CDP 点击。
"""
from __future__ import annotations

from pathlib import Path

import numpy as np


# ============================================================================
# 图像读取
# ============================================================================
def load_rgb(path: str | Path) -> np.ndarray:
    from PIL import Image

    return np.asarray(Image.open(str(path)).convert("RGB"), dtype=np.float32)


def load_gray(path: str | Path) -> np.ndarray:
    from PIL import Image

    return np.asarray(Image.open(str(path)).convert("L"), dtype=np.float32)


def _to_gray(arr: np.ndarray) -> np.ndarray:
    if arr.ndim == 2:
        return arr
    return arr[..., 0] * 0.299 + arr[..., 1] * 0.587 + arr[..., 2] * 0.114


def _crop(arr: np.ndarray, region) -> tuple[np.ndarray, int, int]:
    if not region:
        return arr, 0, 0
    x, y, w, h = (int(v) for v in region)
    return arr[y:y + h, x:x + w], x, y


# ============================================================================
# 归一化互相关（NCC）
# ============================================================================
def _xcorr_valid(img: np.ndarray, tpl: np.ndarray) -> np.ndarray:
    """img 与 tpl 的 valid 模式**交叉相关**（FFT 实现）。

    ⚠️ 交叉相关不翻转模板：corr = IFFT(FFT(img) * conj(FFT(tpl)))。
       翻转模板得到的是卷积，会让匹配结果完全错位（踩过：所有页都匹配 1.0）。
    """
    H, W = img.shape
    h, w = tpl.shape
    shape = (H + h - 1, W + w - 1)
    fa = np.fft.rfft2(img, s=shape)
    fb = np.fft.rfft2(tpl, s=shape)
    cc = np.fft.irfft2(fa * np.conj(fb), s=shape)
    # 相关（不是卷积）：lag 0 就在 (0,0)，有效区间取左上角块
    return cc[:H - h + 1, :W - w + 1]


def _box_sum(x: np.ndarray, h: int, w: int) -> np.ndarray:
    """窗口和（积分图实现），返回 (H-h+1, W-w+1)。"""
    s = np.cumsum(np.cumsum(x, axis=0), axis=1)
    s = np.pad(s, ((1, 0), (1, 0)))
    return s[h:, w:] - s[:-h, w:] - s[h:, :-w] + s[:-h, :-w]


def _ncc_map(img_gray: np.ndarray, tpl_gray: np.ndarray) -> np.ndarray:
    # 必须用 float64：float32 的积分图累加到 1e8 量级后精度不够，
    # 方差会被算成负数 → 平坦区域（黑色边框）被误判成满分匹配。踩过这个坑。
    img = img_gray.astype(np.float64)
    tpl = tpl_gray.astype(np.float64)
    H, W = img.shape
    h, w = tpl.shape
    if h > H or w > W:
        raise ValueError(f"模板 {w}x{h} 比搜索区域 {W}x{H} 大")

    t = tpl - tpl.mean()
    t_energy = float((t ** 2).sum())
    if t_energy < 1e-6:
        return np.zeros((H - h + 1, W - w + 1), dtype=np.float32)

    num = _xcorr_valid(img, t)

    n = h * w
    s1 = _box_sum(img, h, w)
    s2 = _box_sum(img ** 2, h, w)
    var = s2 - (s1 ** 2) / n
    flat = var <= max(1e-3, n * 1e-4)      # 近似纯色窗口，没有可比对的纹理
    var = np.clip(var, 1e-9, None)
    denom = np.sqrt(var * t_energy)
    ncc = num / denom
    ncc[flat] = -1.0                        # 平坦区域不给分
    return np.clip(ncc, -1.0, 1.0).astype(np.float32)


# ============================================================================
# 对外接口
# ============================================================================
def find_template(screen: str | Path | np.ndarray, template: str | Path,
                  threshold: float = 0.80, region=None) -> dict:
    """在整屏（或指定区域）里找模板，返回最佳匹配。

    返回 {ok, x, y, w, h, score}；x,y 是**中心点**的整屏坐标。
    """
    img = load_gray(screen) if isinstance(screen, (str, Path)) else _to_gray(screen)
    sub, ox, oy = _crop(img, region)
    tpl = load_gray(template)
    ncc = _ncc_map(sub, tpl)
    idx = int(np.argmax(ncc))
    h, w = tpl.shape
    iy, ix = divmod(idx, ncc.shape[1])
    score = float(ncc[iy, ix])
    cx, cy = ox + ix + w // 2, oy + iy + h // 2
    return {"ok": score >= threshold, "x": cx, "y": cy, "w": w, "h": h,
            "score": round(score, 4), "threshold": threshold}


def find_all(screen: str | Path | np.ndarray, template: str | Path,
             threshold: float = 0.80, min_dist: int = 20, limit: int = 10) -> list[dict]:
    """找所有匹配（同一模板出现多次，如列表里的多个"领取"按钮）。"""
    img = load_gray(screen) if isinstance(screen, (str, Path)) else _to_gray(screen)
    tpl = load_gray(template)
    ncc = _ncc_map(img, tpl)
    h, w = tpl.shape
    out: list[dict] = []
    work = ncc.copy()
    for _ in range(limit):
        idx = int(np.argmax(work))
        if work.flat[idx] < threshold:
            break
        iy, ix = divmod(idx, work.shape[1])
        out.append({"ok": True, "x": ix + w // 2, "y": iy + h // 2, "w": w, "h": h,
                    "score": round(float(work[iy, ix]), 4)})
        y0, y1 = max(0, iy - min_dist), min(work.shape[0], iy + min_dist)
        x0, x1 = max(0, ix - min_dist), min(work.shape[1], ix + min_dist)
        work[y0:y1, x0:x1] = -1.0
    return out


def find_color(screen: str | Path | np.ndarray, rgb: tuple[int, int, int],
               tol: int = 12, region=None, min_pixels: int = 30) -> dict:
    """找指定颜色（可容差），返回命中区域的质心坐标和像素数。

    用途：找红点、找血条颜色、判断按钮是否点亮等——比找图更轻，适合状态判断。
    """
    arr = load_rgb(screen) if isinstance(screen, (str, Path)) else screen
    sub, ox, oy = _crop(arr, region)
    r, g, b = sub[..., 0], sub[..., 1], sub[..., 2]
    mask = ((np.abs(r - rgb[0]) <= tol) & (np.abs(g - rgb[1]) <= tol) & (np.abs(b - rgb[2]) <= tol))
    count = int(mask.sum())
    if count < min_pixels:
        return {"ok": False, "count": count, "x": 0, "y": 0}
    ys, xs = np.nonzero(mask)
    return {"ok": True, "count": count,
            "x": int(ox + xs.mean()), "y": int(oy + ys.mean()),
            "bbox": [int(xs.min()) + ox, int(ys.min()) + oy,
                     int(xs.max() - xs.min()) + 1, int(ys.max() - ys.min()) + 1]}


def capture_region(screen: str | Path, x: int, y: int, w: int, h: int, out_path: str | Path) -> str:
    """从整屏裁一块存成模板素材（做找图用的"按钮截图"）。"""
    from PIL import Image

    im = Image.open(str(screen))
    im.crop((x, y, x + w, y + h)).save(str(out_path))
    return str(out_path)


def diff_ratio(a: str | Path, b: str | Path) -> float:
    """两张同尺寸图有多少比例的像素明显不同（0~1）。判断"画面是否变化"用。"""
    ia, ib = load_gray(a), load_gray(b)
    if ia.shape != ib.shape:
        return 1.0
    return float((np.abs(ia - ib) > 18).mean())
