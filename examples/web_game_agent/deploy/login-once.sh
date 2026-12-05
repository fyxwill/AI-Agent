#!/usr/bin/env bash
# 一次性人工登录：在服务器上开虚拟屏 + VNC，你连上去手动登录一次。
# 登录态保存在 /opt/webgamebot/.profiles/7li（Chrome 用户目录），之后不用再输密码。
# 用法：bash /opt/webgamebot/deploy/login-once.sh
#       然后在你自己电脑上： ssh -L 5901:127.0.0.1:5901 root@115.29.175.51
#       再用 VNC 客户端连 127.0.0.1:5901，在虚拟屏幕里完成登录
set -euo pipefail

APP_DIR=/opt/webgamebot
PROFILE="$APP_DIR/.profiles/7li"
URL="https://game.7li.cn/#/play/179/572"
DISP=":99"

cleanup() {
    echo
    echo "正在关闭临时登录环境（登录态已保存，不受影响）…"
    pkill -f "x11vnc -display $DISP" 2>/dev/null || true
    pkill -f "google-chrome.*user-data-dir=$PROFILE" 2>/dev/null || true
    pkill -f "Xvfb $DISP" 2>/dev/null || true
    exit 0
}
trap cleanup INT TERM

mkdir -p "$PROFILE"
pkill -f "Xvfb $DISP" 2>/dev/null || true
pkill -f "google-chrome.*user-data-dir=$PROFILE" 2>/dev/null || true
sleep 1

echo "== 1/3 启动虚拟屏 $DISP =="
Xvfb "$DISP" -screen 0 1280x860x24 -nolisten tcp &
sleep 1

echo "== 2/3 启动 Chrome（用户目录：$PROFILE）=="
export DISPLAY="$DISP"
google-chrome \
    --no-first-run --no-default-browser-check --disable-dev-shm-usage \
    --user-data-dir="$PROFILE" --window-size=1280,860 "$URL" \
    >/tmp/chrome-login.log 2>&1 &
sleep 6

echo "== 3/3 启动 VNC（只监听 127.0.0.1:5901）=="
x11vnc -display "$DISP" -forever -shared -nopw -rfbport 5901 -localhost -bg -o /tmp/x11vnc.log
sleep 1

echo
echo "=============================================================="
echo " 在你自己的电脑上执行（另开一个终端）："
echo "   ssh -L 5901:127.0.0.1:5901 -i <你的密钥> root@115.29.175.51"
echo " 然后用 VNC 客户端连： 127.0.0.1:5901"
echo " 在虚拟屏幕里完成登录（扫码/账号密码都行），确认进入游戏主界面后，"
echo " 回到这个终端按 Ctrl+C 结束登录环境。"
echo "=============================================================="
echo
wait
