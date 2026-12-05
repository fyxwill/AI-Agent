#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
label_buttons.py —— 半自动按钮标注（人工给坐标，代码裁模板 + 验证）

为什么半自动：
    盲扫整屏不可靠（弹窗关不干净、动画干扰）。最稳的做法是
    "人看着一张干净截图点坐标" → 代码裁模板 → 自动验证"每个模板只在自己的位置命中"。

用法：
    python label_buttons.py --screen 干净主城.png --labels labels.json --out templates/main_city
    labels.json 格式：[{"name":"武魂","x":542,"y":697,"w":72,"h":56}, ...]

验证：每个模板在整屏上找自己，应当只命中它自己的位置（score≈1，坐标一致）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import matcher  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--screen", required=True, help="干净的主城截图")
    ap.add_argument("--labels", required=True, help="标注 JSON 文件")
    ap.add_argument("--out", default="templates/main_city")
    ap.add_argument("--threshold", type=float, default=0.85)
    args = ap.parse_args()

    screen = Path(args.screen)
    labels = json.loads(Path(args.labels).read_text(encoding="utf-8-sig"))  # 容忍 BOM
    out_dir = HERE / args.out
    out_dir.mkdir(parents=True, exist_ok=True)

    from PIL import Image
    im = Image.open(screen)
    print(f"底图 {screen.name} {im.size}，标注 {len(labels)} 个按钮\n")

    library: dict[str, dict] = {}
    print(f"{'按钮':<12}{'裁剪':<22}{'自匹配':<24}结果")
    for item in labels:
        name = item["name"]
        x, y = int(item["x"]), int(item["y"])
        w = int(item.get("w", 72))
        h = int(item.get("h", 56))
        left, top = max(0, x - w // 2), max(0, y - h // 2)
        left = min(left, im.width - w)
        top = min(top, im.height - h)   # 别裁出边界（PIL 会用黑边填充，模板就废了）
        tpl_path = out_dir / f"{name}.png"
        matcher.capture_region(screen, left, top, w, h, tpl_path)

        r = matcher.find_template(screen, tpl_path, threshold=args.threshold)
        dx, dy = r["x"] - x, r["y"] - y
        ok = r["ok"] and abs(dx) <= 2 and abs(dy) <= 2
        flag = "✓" if ok else "✗"
        print(f"{name:<12}({left},{top},{w}x{h}){'':<4}"
              f"{r['score']:.3f}@({r['x']},{r['y']}){'':<4}{flag} 偏差({dx:+d},{dy:+d})")
        library[name] = {"x": x, "y": y, "w": w, "h": h,
                         "template": f"{Path(args.out).name}/{name}.png",
                         "score": r["score"]}

    (out_dir / "library.json").write_text(json.dumps(library, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\n已写入 {out_dir / 'library.json'}（{len(library)} 个）")

    # 交叉验证：A 的模板不能在 B 的位置命中
    print("\n交叉混淆检查（每个模板在其他按钮位置的得分应 < 阈值）：")
    names = list(library)
    bad = 0
    for a in names:
        tpl = out_dir / f"{a}.png"
        for b in names:
            if a == b:
                continue
            bx, by = library[b]["x"], library[b]["y"]
            rw, rh = 120, 96
            region = (max(0, min(bx - rw // 2, im.width - rw)),
                      max(0, min(by - rh // 2, im.height - rh)), rw, rh)
            r = matcher.find_template(screen, tpl, threshold=args.threshold, region=region)
            if r["score"] >= args.threshold:
                print(f"  ⚠ {a} 在 {b} 的位置也命中 {r['score']:.2f}")
                bad += 1
    print("  没有混淆" if bad == 0 else f"  有 {bad} 处混淆，建议缩小模板尺寸或换更有辨识度的区域")


if __name__ == "__main__":
    main()
