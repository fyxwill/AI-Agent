# Electron 加速浏览器壳（方案 B）

一个自带 Chromium 的桌面壳：
- **游戏窗口**：加载斗罗大陆 H5，并开启 CDP 调试端口（Python 自动化直接控制它）
- **控制台窗口**：加载现有的 `webui/` 页面（实时日志、账号、定时、历史）
- **Python 后端**：自动拉起（开发时用 `python webui/server.py`，打包后用 `WebAgent.exe`）

---

## 一、开发运行

```powershell
cd "D:\AI Agent\examples\web_game_agent\electron"
npm install            # 首次需要（下载 electron ~100MB）
npm start
```

启动后：
1. 出现「斗罗大陆 H5 · 加速版」窗口（游戏页面）
2. 几秒后出现「控制台」窗口（http://127.0.0.1:8765/）
3. 控制台里点「开始」→ Python 通过 CDP 控制游戏窗口

**依赖**：
- Node.js 18+
- Python 3.10+ 且装好 `numpy`、`Pillow`
- 首次运行前确保 `python` 在 PATH 里（或设 `WGB_PYTHON` 环境变量指向解释器）

---

## 二、关键机制：附着模式

Electron 窗口本身就是 Chromium，并且已经开了调试端口，所以 Python **不应该再自己启动一个 Chrome**。

Electron 在拉起 Python 时注入两个环境变量：

```js
WGB_CDP_PORT   = 9222    // CDP 端口
WGB_ATTACH_ONLY = '1'    // 只附着，不启动 Chrome
```

`game_agent.py` 里的 `Runner` 会读取它们：

```python
port = int(os.environ.get("WGB_CDP_PORT", port))
self.attach_only = os.environ.get("WGB_ATTACH_ONLY") == "1"
if not (attach and self.browser.attach()):
    if self.attach_only:
        raise RuntimeError("附着模式：需要已运行的浏览器…")
    self.browser.start()
```

这样同一个 Python 后端既能**独立运行**（自己开 Chrome），也能**在 Electron 里运行**（附着到游戏窗口）。

---

## 三、通行证 / 加速版流程

流程已经接进 `flow.py`（`profile.use_accel = true` 时启用）：

```
登录 → 跳过绑定 → 关公告 → 开始游戏页
   → prepare_accel()
        ├─ 有缓存加速URL且有效 → 打开 /dldl 加速版页
        └─ 无/失效 → 取码(7tu7tu) → 填码 → 取 /dldl → 存缓存 → 打开
   → 关加速版公告 → 勾协议 → 点进入游戏 → 主城 → 日常
```

加速版 URL 缓存在 `webui/config.json` 的账号条目里（`accel_url` / `accel_at`），控制台页面可查看和清除。

---

## 四、打包成 exe

### 1. 先打包 Python 后端

```powershell
cd "D:\AI Agent\examples\web_game_agent"
python build.py --zip
```

产出 `dist/WebAgent/`（含 `WebAgent.exe`）。把整个目录放到 `.pybuild\WebAgent`：

```powershell
# 复制成 electron 打包需要的路径（package.json 里配置了 ../.pybuild/WebAgent → resources/python）
robocopy "D:\AI Agent\examples\web_game_agent\dist\WebAgent" "D:\AI Agent\examples\web_game_agent\.pybuild\WebAgent" /E
```

> 如果 `build.py` 生成的目录名不同，改名或调整 `package.json` 里 `extraResources` 的路径。

### 2. 打包 Electron

```powershell
cd electron
npm run build
```

产出 `dist-electron/斗罗加速浏览器 Setup x.y.z.exe`（NSIS 安装包）。

### 3. 安装包结构

```
安装目录/
├── 斗罗加速浏览器.exe          # Electron 外壳
└── resources/
    ├── app.asar
    ├── python/                 # PyInstaller 打包的自动化后端
    ├── webui/                  # 控制台页面
    ├── templates/              # 模板匹配图片
    └── profiles/               # 游戏配置
```

---

## 五、窗口说明

| 窗口 | 内容 | 用途 |
|---|---|---|
| 游戏窗口 | `https://game.7li.cn/#/play/179/572` | 实际游戏（加速版） |
| 控制台窗口 | `http://127.0.0.1:8765/` | 开始/停止、实时日志、账号、定时、历史 |

菜单里可以打开/关闭开发者工具、查看 CDP 端口。

---

## 六、常见问题

| 现象 | 处理 |
|---|---|
| `npm install` 很慢 | 设置 npm 镜像：`npm config set registry https://registry.npmmirror.com` |
| 控制台窗口空白 | Python 后端没起来；看终端里 `[py!]` 的报错（常见是缺 numpy/Pillow） |
| 点开始报「附着模式：需要已运行的浏览器」 | 游戏窗口没起来或 CDP 端口被占用；重启应用 |
| 打包后 Python 找不到 | 检查 `resources/python/WebAgent.exe` 是否存在 |
| 游戏窗口白屏 | 网络问题；菜单「游戏 → 重新加载」 |

---

## 七、与「独立 Chrome 方案」的关系

- 独立运行时：`python webui/server.py`（自带 Chrome 启动逻辑）
- Electron 运行时：同一套 Python 代码，只是 `WGB_ATTACH_ONLY=1` 附着到 Electron 窗口

两种模式共用 `webui/config.json`（账号、加速URL缓存、定时任务）。
