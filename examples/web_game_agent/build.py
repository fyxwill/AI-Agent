#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
build.py —— 把 Web 控制台打包成 Windows 可分发程序（方案⑤）

思路：
    PyInstaller 以 --onedir 打包（比 --onefile 启动快、误报少），
    产出 dist/WebAgent/ 目录，压缩成 zip 发给别人：
        解压 → 双击 WebAgent.exe → 自动打开浏览器控制台

前置：
    pip install pyinstaller

用法：
    python build.py            # 打包
    python build.py --zip      # 打包并压缩

注意：
    - 打包后仍然需要目标机器安装 Chrome（Windows 10/11）
    - OCR 用系统自带 Windows.Media.Ocr，无需额外安装
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent          # examples/web_game_agent
WEBUI = HERE / "webui"
DIST = HERE / "dist"
BUILD = HERE / "build"

# 需要一起打包的资源（模板/配置/脚本）
DATA = [
    (WEBUI / "index.html", "webui"),
    (HERE / "templates", "templates"),
    (HERE / "profiles", "profiles"),
    (HERE / "ocr_server.ps1", "."),
    (HERE / "ocr.ps1", "."),
]


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--zip", action="store_true", help="打包后压缩成 zip")
    ap.add_argument("--name", default="WebAgent")
    args = ap.parse_args()

    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("缺少 PyInstaller，请先执行：pip install pyinstaller")
        sys.exit(1)

    # 入口脚本：转调 webui/server.py 并自动打开浏览器
    entry = BUILD / "entry.py"
    BUILD.mkdir(parents=True, exist_ok=True)
    entry.write_text(
        "import sys, os, threading, webbrowser\n"
        "sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))\n"
        "from webui.server import main\n"
        "threading.Timer(1.0, lambda: webbrowser.open('http://127.0.0.1:8765/')).start()\n"
        "sys.argv = ['server', '--port', '8765']\n"
        "main()\n",
        encoding="utf-8",
    )

    cmd = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean",
        "--onedir",
        "--name", args.name,
        "--distpath", str(DIST),
        "--workpath", str(BUILD / "work"),
        "--specpath", str(BUILD),
    ]
    for src, dst in DATA:
        if src.exists():
            cmd += ["--add-data", f"{src}{';' if os.name == 'nt' else ':'}{dst}"]
    cmd.append(str(entry))

    print("执行：", " ".join(cmd))
    t0 = time.time()
    r = subprocess.run(cmd)
    if r.returncode != 0:
        print("✘ 打包失败")
        sys.exit(r.returncode)
    print(f"✔ 打包完成，用时 {time.time()-t0:.0f}s：{DIST / args.name}")

    if args.zip:
        target = DIST / args.name
        archive = shutil.make_archive(str(target), "zip", root_dir=target.parent, base_dir=args.name)
        size = Path(archive).stat().st_size / 1024 / 1024
        print(f"✔ 已压缩：{archive}（{size:.1f} MB）")


if __name__ == "__main__":
    import os  # noqa: E402

    main()
