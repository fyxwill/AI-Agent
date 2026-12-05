#!/usr/bin/env bash
# 看护：每 5 分钟跑一次（由 webgamebot-watchdog.timer 触发）
#   1. 记录内存水位
#   2. 内存超过 90% → 重启服务（保整机，防止 SSH 卡死）
#   3. 服务挂了且没有 STOP 文件 → 拉起来
#   4. STOP 文件存在 → 什么都不做（尊重人工急停）
set -u

APP_DIR=/opt/webgamebot
LOG_DIR=/var/log/webgamebot
SVC=webgamebot
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/watchdog.log"

ts() { date '+%F %T'; }
mem_pct=$(free | awk '/Mem:/{printf "%.0f", $3/$2*100}')
avail_mb=$(free -m | awk '/Mem:/{print $7}')
swap_used=$(free -m | awk '/Swap:/{print $3}')

echo "$(ts) mem=${mem_pct}% avail=${avail_mb}MB swap_used=${swap_used}MB" >> "$LOG"

# 人工急停：不动
if [ -f "$APP_DIR/STOP" ]; then
    echo "$(ts) STOP 文件存在，跳过看护" >> "$LOG"
    exit 0
fi

# 内存保护
if [ "$mem_pct" -ge 90 ]; then
    echo "$(ts) 内存 ${mem_pct}% ≥ 90%，重启 $SVC" >> "$LOG"
    systemctl restart "$SVC" 2>/dev/null
    exit 0
fi

# 服务存活
if ! systemctl is-active --quiet "$SVC"; then
    echo "$(ts) $SVC 不在运行，尝试拉起" >> "$LOG"
    systemctl restart "$SVC" 2>/dev/null
    sleep 10
    echo "$(ts) 重启后状态：$(systemctl is-active "$SVC")" >> "$LOG"
fi

# 日志超过 50MB 就截断（服务器只有 30G）
for f in "$LOG_DIR"/daemon.out "$LOG_DIR"/daemon.err; do
    [ -f "$f" ] || continue
    size=$(stat -c%s "$f")
    if [ "$size" -gt 52428800 ]; then
        tail -c 5000000 "$f" > "$f.tmp" && mv "$f.tmp" "$f"
        echo "$(ts) 截断日志 $f（原 ${size} 字节）" >> "$LOG"
    fi
done
