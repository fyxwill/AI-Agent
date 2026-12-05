# 服务器部署说明（Ubuntu 22.04 / 24.04）

目标：把 `web_game_agent` 跑在 115.29.175.51 上，7×24 按任务表自动执行。

```
Xvfb 虚拟屏 (:99) ──▶ 有界面的 Chrome（用户目录持久化登录态）
                          │ CDP
                          ▼
                 run_daemon.py（调度 + 护栏 + 断线重连）
                          │
                 systemd 常驻 + 5 分钟看护 + STOP 急停
```

---

## 0. 先看清楚：这台机器的内存账

| 项 | 内存 |
| --- | --- |
| 服务器总内存 | 894 MB |
| 系统已用 | ~345 MB |
| 可用 | ~550 MB |
| 4 GB swap | 有（2 个 swapfile，共 4 GB，慢但能兜底） |
| Chrome + 游戏页面（canvas） | 350–500 MB |
| Python 守护进程 | 40–60 MB |

**结论：能跑，但是"贴着上限跑"。**
- 服务配了 `MemoryMax=700M`：超了会被内核杀掉并自动重启，**保住整机不卡死**（之前 QQ 机器人就是内存不够把 SSH 拖死的）。
- 建议：**升配到 2 GB**。阿里云轻量支持在线升配，重启一次生效。升配后这套东西会稳得多，也能开第二个窗口。

## 1. 安装（服务器上执行）

```bash
# 1) 把整个 web_game_agent 目录传上去
#    在你自己电脑上：
#    scp -i D:\code\QQTestAI\.tmp-key\deploy_key -r "D:\AI Agent\examples\web_game_agent" root@115.29.175.51:/opt/webgamebot-src

# 2) 在服务器上跑安装脚本
cd /opt/webgamebot-src
bash deploy/install-server.sh
```

安装脚本做四件事：装 Xvfb / Chrome / 中文字体、把程序复制到 `/opt/webgamebot`、装 systemd 服务、装 5 分钟看护定时器。

> 服务器上没有 Windows OCR，脚本会自动把 `profiles/7li.json` 里的 `ocr.enabled` 关掉，改用 DOM 文本。如果页面是 canvas，需要在服务器上装 OCR（可选，见文末）。

## 2. 一次性登录（不存密码）

密码**不要**放服务器。用"人工登录一次 + Chrome 用户目录记住登录态"：

```bash
# 服务器上：
bash /opt/webgamebot/deploy/login-once.sh
```

它会起虚拟屏 + Chrome + VNC，然后打印一段命令。在**你自己电脑**上另开终端：

```powershell
ssh -L 5901:127.0.0.1:5901 -i D:\code\QQTestAI\.tmp-key\deploy_key root@115.29.175.51
```

然后用任意 VNC 客户端（TightVNC / RealVNC Viewer / 手机也行）连 `127.0.0.1:5901`，在虚拟屏幕里完成登录（扫码或账号密码都行）。确认进入游戏主界面后，回到服务器终端按 `Ctrl+C` 结束登录环境。

登录态存在 `/opt/webgamebot/.profiles/7li`，之后重启服务也不用重新登录。

## 3. 启动 / 停止 / 急停

```bash
systemctl start webgamebot          # 启动
systemctl status webgamebot         # 看状态
journalctl -u webgamebot -f         # 看日志（或 tail -f /var/log/webgamebot/daemon.out）

touch /opt/webgamebot/STOP          # 急停（看护也会跟着暂停，不会强行拉起）
rm /opt/webgamebot/STOP             # 恢复

systemctl stop webgamebot           # 停服务
systemctl disable webgamebot        # 取消开机自启
```

## 4. 看护在做什么

`webgamebot-watchdog.timer` 每 5 分钟执行 `watchdog.sh`：

| 检查 | 动作 |
| --- | --- |
| 内存 ≥ 90% | 重启 webgamebot（保整机） |
| 服务不在运行 且 没有 STOP | 拉起 |
| 有 STOP 文件 | 什么都不做（尊重人工急停） |
| 日志 > 50 MB | 截断保留末尾 5 MB |

看护日志：`/var/log/webgamebot/watchdog.log`

## 5. 常见问题

| 现象 | 处理 |
| --- | --- |
| `Failed to move to new namespace` / Chrome 起不来 | `--no-sandbox` 一般不需要；先看 `/var/log/webgamebot/daemon.err` |
| 内存一直 90%+ 反复重启 | 必须升配到 2 GB，或者减少任务频率 |
| 页面加载卡在白屏 | H5 资源大，把 `game_agent.py` 里 `open(extra_wait=...)` 调大；服务器带宽也看下 |
| 想远程看它在点什么 | 按第 2 节的方式起 VNC 连上 :99 看实时画面（Chrome 一直在虚拟屏里跑） |
| 登录失效 | 重新执行第 2 节 |

## 6. canvas 游戏需要 OCR 时（可选）

服务器是 Linux，用不了 Windows OCR。两个替代方案：

1. 走 DOM：多数 H5 页游的按钮/数值仍在 DOM 里，用 `--probe` 先确认。
2. 装 tesseract 做中文识别：
   ```bash
   apt-get install -y tesseract-ocr tesseract-ocr-chi-sim
   ```
   然后把 `ocr.py` 的实现换成调用 `tesseract`（接口保持一致即可，`ocr.ocr()` 返回同样的 dict）。

## ⚠️ 三条硬边界（写死在代码和本文档里）

1. **只跑一个账号**：只操作你自己的账号。多账号轮换/批量操作不做——那是工作室行为，违反游戏条款，封号是轻的，法律上性质也不同。
2. **不碰内存**：不读写游戏进程内存、不注入、不修改数值。本项目只有"点按钮"和"读 DOM/截图"。
3. **人能随时接管**：`STOP` 文件一建就停；有界面模式在虚拟屏里跑，VNC 随时能看。
