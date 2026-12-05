#!/usr/bin/env bash
# 服务器端一键安装：Xvfb + Google Chrome + 程序目录 + systemd 服务 + 看护脚本
# 目标系统：Ubuntu 22.04 / 24.04（阿里云轻量）
# 用法：把整个 web_game_agent 目录上传到服务器后，在服务器上执行
#       bash deploy/install-server.sh
set -euo pipefail

APP_DIR=/opt/webgamebot
SCREEN="1280x860x24"
LOG_DIR=/var/log/webgamebot

echo "== 1. 安装系统依赖 =="
export DEBIAN_FRONTEND=noninteractive
apt-get update -qq
apt-get install -y --no-install-recommends \
    xvfb x11vnc x11-utils curl ca-certificates \
    fonts-noto-cjk fonts-wqy-zenhei \
    libnss3 libatk1.0-0 libatk-bridge2.0-0 libcups2 libdrm2 libxkbcommon0 \
    libxcomposite1 libxdamage1 libxfixes3 libxrandr2 libgbm1 libasound2t64 \
    libpango-1.0-0 libcairo2 2>/dev/null || true

echo "== 2. 安装 Google Chrome（dl.google.com 可达） =="
if ! command -v google-chrome >/dev/null 2>&1; then
    curl -fsSL -o /tmp/google-chrome.deb \
        https://dl.google.com/linux/direct/google-chrome-stable_current_amd64.deb
    apt-get install -y /tmp/google-chrome.deb
    rm -f /tmp/google-chrome.deb
fi
google-chrome --version

echo "== 3. 部署程序到 $APP_DIR =="
mkdir -p "$APP_DIR"
SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cp -f "$SRC_DIR"/*.py "$APP_DIR"/ 2>/dev/null || true
cp -f "$SRC_DIR"/ocr.ps1 "$APP_DIR"/ 2>/dev/null || true
mkdir -p "$APP_DIR/profiles" "$APP_DIR/outputs"
cp -f "$SRC_DIR"/profiles/*.json "$APP_DIR/profiles/" 2>/dev/null || true
# 服务器是 Linux，没有 Windows OCR：关掉 OCR，改用 DOM 文本
python3 - "$APP_DIR/profiles/7li.json" <<'PY'
import json, sys
p = sys.argv[1]
d = json.load(open(p, encoding="utf-8"))
d.setdefault("ocr", {})["enabled"] = False
json.dump(d, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
print("已关闭 OCR（Linux 上使用 DOM 文本）")
PY

echo "== 4. 目录权限与日志 =="
mkdir -p "$LOG_DIR"
chmod +x "$APP_DIR"/deploy/*.sh 2>/dev/null || true

echo "== 5. 安装 systemd 服务 =="
cp -f "$SRC_DIR/deploy/webgamebot.service" /etc/systemd/system/webgamebot.service
systemctl daemon-reload
systemctl enable webgamebot
echo "（先别启动：需要先做一次人工登录，见 deploy/README-部署.md）"

echo "== 6. 安装看护定时器 =="
cp -f "$SRC_DIR/deploy/webgamebot-watchdog.service" /etc/systemd/system/ 2>/dev/null || true
cp -f "$SRC_DIR/deploy/webgamebot-watchdog.timer" /etc/systemd/system/ 2>/dev/null || true
cp -f "$SRC_DIR/deploy/watchdog.sh" "$APP_DIR"/watchdog.sh
chmod +x "$APP_DIR"/watchdog.sh
systemctl daemon-reload
systemctl enable --now webgamebot-watchdog.timer 2>/dev/null || true

echo
echo "安装完成。下一步："
echo "  1) 启动虚拟屏 + 登录：bash $APP_DIR/deploy/login-once.sh"
echo "  2) 登录完成后：systemctl start webgamebot && systemctl status webgamebot"
echo "  3) 急停：touch $APP_DIR/STOP ；恢复：rm $APP_DIR/STOP"
