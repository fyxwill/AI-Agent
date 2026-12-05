#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
vision.py —— 视觉定位：让多模态模型"看"游戏截图，找出按钮在哪

关键坑：
    直接要像素坐标会错（模型内部会缩放图片，返回的坐标系和原图不一致，
    例如返回 y=948 但图只有 716 高）。正确做法：**要归一化坐标(0~1000)**，
    再按 x/1000*W 换算成像素。

安全：Key 只从环境变量读，不写进代码、不打印。
"""
from __future__ import annotations

import base64
import json
import os
import re
import time
import urllib.request
from pathlib import Path

BASE_URL = os.environ.get("QWEN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")
MODEL = os.environ.get("QWEN_VL_MODEL", "qwen3-vl-plus")


def _key() -> str:
    for name in ("QWEN_API_KEY", "DASHSCOPE_API_KEY"):
        v = os.environ.get(name)
        if v:
            return v
    raise SystemExit("没有 Key：请设置环境变量 QWEN_API_KEY 或 DASHSCOPE_API_KEY")


def ask_text(prompt: str, image: str | Path | None = None, model: str | None = None,
             max_tokens: int = 1200, timeout: float = 120, temperature: float = 0.1) -> str:
    """问模型（可带一张图），返回文本。"""
    content: list[dict] = [{"type": "text", "text": prompt}]
    if image is not None:
        b64 = base64.b64encode(Path(image).read_bytes()).decode()
        content.append({"type": "image_url", "image_url": {"url": f"data:image/png;base64,{b64}"}})
    body = {"model": model or MODEL, "messages": [{"role": "user", "content": content}],
            "max_tokens": max_tokens, "temperature": temperature}
    req = urllib.request.Request(
        f"{BASE_URL}/chat/completions", data=json.dumps(body).encode(),
        headers={"Content-Type": "application/json", "Authorization": "Bearer " + _key()},
        method="POST")
    t0 = time.time()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            d = json.loads(r.read())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"视觉模型 HTTP {e.code}：{e.read().decode('utf-8', 'replace')[:300]}") from e
    msg = d["choices"][0]["message"]
    usage = d.get("usage", {})
    return msg.get("content") or ""


def _extract_json(text: str):
    m = re.search(r"\[.*\]", text, re.S)
    if not m:
        m = re.search(r"\{.*\}", text, re.S)
        if not m:
            return None
        return json.loads(m.group(0))
    return json.loads(m.group(0))


def locate(image: str | Path, targets: list[str], extra_hint: str = "",
           model: str | None = None) -> dict:
    """在一张截图里找若干目标，返回 {名称: {x, y, conf}}（像素坐标）。

    坐标用**归一化 0~1000** 返回再换算，避免模型内部缩放导致的错位。
    """
    from PIL import Image

    im = Image.open(image)
    W, H = im.size
    names = "、".join(targets)
    prompt = (
        f"这是一张游戏界面截图，尺寸 {W}x{H} 像素。\n"
        f"请找出这些功能入口的位置：{names}。{extra_hint}\n"
        "要求：\n"
        "1. 坐标必须用**归一化坐标**表示：左上角是 (0,0)，右下角是 (1000,1000)，"
        "即 x 是 0~1000 的整数，不要用像素；\n"
        "2. 只找能打开的入口（图标/按钮/文字链接），找不到的名称不要输出；\n"
        "3. 只输出 JSON 数组，不要解释："
        '[{"name":"日常","x":50,"y":470,"confidence":0.9}]'
    )
    text = ask_text(prompt, image, model=model)
    data = _extract_json(text)
    out: dict[str, dict] = {}
    if not isinstance(data, list):
        return {"_raw": text, "_error": "模型没返回 JSON 数组"}
    for item in data:
        try:
            name = str(item.get("name", "")).strip()
            nx, ny = float(item.get("x", 0)), float(item.get("y", 0))
            if not (0 <= nx <= 1000 and 0 <= ny <= 1000):
                continue
            out[name] = {"x": int(nx / 1000 * W), "y": int(ny / 1000 * H),
                         "conf": float(item.get("confidence", 0))}
        except Exception:
            continue
    out["_raw"] = text
    return out


def find_one(image: str | Path, name: str, extra_hint: str = "") -> dict | None:
    r = locate(image, [name], extra_hint)
    v = r.get(name)
    if v:
        return {"x": v["x"], "y": v["y"], "score": v["conf"]}
    return None


def annotate(image: str | Path, points: dict, out_path: str | Path) -> str:
    """把定位结果标回截图，用于人工核对。"""
    from PIL import Image, ImageDraw

    im = Image.open(image).convert("RGB")
    d = ImageDraw.Draw(im)
    for name, v in points.items():
        if name.startswith("_") or not isinstance(v, dict):
            continue
        x, y = v["x"], v["y"]
        r = 18
        d.ellipse([x - r, y - r, x + r, y + r], outline=(255, 0, 0), width=3)
        d.line([x - 25, y, x + 25, y], fill=(255, 255, 0), width=1)
        d.line([x, y - 25, x, y + 25], fill=(255, 255, 0), width=1)
        d.text((x + 22, y - 10), name, fill=(255, 255, 0))
    im.save(out_path)
    return str(out_path)


if __name__ == "__main__":
    import sys

    img = sys.argv[1] if len(sys.argv) > 1 else "templates/main_city/_screen.png"
    names = sys.argv[2].split(",") if len(sys.argv) > 2 else ["日常", "签到", "邮件", "背包"]
    r = locate(img, names)
    print(json.dumps({k: v for k, v in r.items() if not k.startswith("_")}, ensure_ascii=False, indent=2))
    print("原文:", (r.get("_raw") or "")[:300])
    print("标注图:", annotate(img, r, "outputs/vision-annotated.png"))
