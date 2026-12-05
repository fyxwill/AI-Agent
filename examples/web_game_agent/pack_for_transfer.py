#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
pack_for_transfer.py —— 打包成"换电脑可直接运行"的压缩包

只打包运行必需的文件（不含 2GB 的 Chrome 配置和 3GB 的运行截图）。

用法：
    python pack_for_transfer.py
产出：
    dist_transfer/web_game_agent_<日期>.zip
"""
from __future__ import annotations

import time
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
OUT_DIR = HERE / "dist_transfer"

# 需要打包的 python 文件（运行必需的）
PY_FILES = [
    "browser.py", "matcher.py", "ocr.py", "flow.py", "game_agent.py",
    "daily_exec.py", "daily_run.py", "daily_runner.py", "passcode.py",
    "layaui.py", "vision.py", "llm_client.py", "run_daemon.py",
    "scheduler.py", "guard.py", "build.py", "README.md",
    "ocr.ps1", "ocr_server.ps1",
]

DIRS = ["templates", "profiles", "webui", "electron", "deploy"]

EXCLUDE_SUFFIX = {".pyc", ".log"}


def add_tree(zf: zipfile.ZipFile, root: Path, arc_prefix: str) -> int:
    n = 0
    for p in sorted(root.rglob("*")):
        if p.is_dir():
            continue
        if p.suffix in EXCLUDE_SUFFIX or "__pycache__" in p.parts:
            continue
        # webui 里运行期产生的日志/历史不带走
        if p.name in ("run.log", "history.json"):
            continue
        zf.write(p, arc_prefix + "/" + p.relative_to(root).as_posix())
        n += 1
    return n


def main() -> None:
    OUT_DIR.mkdir(exist_ok=True)
    name = f"web_game_agent_{time.strftime('%Y%m%d')}"
    zip_path = OUT_DIR / f"{name}.zip"
    if zip_path.exists():
        zip_path.unlink()

    count = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for f in PY_FILES:
            p = HERE / f
            if p.exists():
                zf.write(p, f"{name}/{f}")
                count += 1
        for d in DIRS:
            root = HERE / d
            if root.exists():
                count += add_tree(zf, root, f"{name}/{d}")
        # 工作文档与规格（放在 _docs 子目录，避免污染代码目录）
        for extra in ("docs", "openspec"):
            root = Path(r"D:\AI Agent") / extra
            if root.exists():
                for f in sorted(root.rglob("*")):
                    if f.is_dir() or "__pycache__" in f.parts:
                        continue
                    # docs 只带 markdown，截图不要（几十 MB 且无关）
                    if extra == "docs" and f.suffix.lower() != ".md":
                        continue
                    zf.write(f, f"{name}/_docs/{extra}/{f.relative_to(root).as_posix()}")
                    count += 1
        # 运行历史
        hist = HERE / "webui" / "history.json"
        if hist.exists():
            zf.write(hist, f"{name}/webui/history.json")
            count += 1
        # 交接说明
        hand = HERE / "项目交接说明.md"
        if hand.exists():
            zf.write(hand, f"{name}/项目交接说明.md")
            count += 1
        # 启动脚本 + 使用说明
        launcher = HERE / "启动控制台.bat"
        if launcher.exists():
            zf.write(launcher, f"{name}/启动控制台.bat")
            count += 1
        guide = HERE / "换电脑使用指南.md"
        if guide.exists():
            zf.write(guide, f"{name}/换电脑使用指南.md")
            count += 1

    size = zip_path.stat().st_size / 1024 / 1024
    print(f"✔ 打包完成：{zip_path}")
    print(f"  文件数 {count}，大小 {size:.1f} MB")
    print("  已排除：.accounts（Chrome 登录态，2.2GB）、outputs（截图，3.3GB）、__pycache__")


if __name__ == "__main__":
    main()
