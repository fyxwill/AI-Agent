# 网页游戏自动化智能体 v2（纯 UI 层 · 不碰内存）

把"观察 → 思考 → 行动"的智能体循环，套到浏览器上：**看页面 → 点按钮 → 看结果**。

```
┌──────────────────────────── Runner（game_agent.py）────────────────────────────┐
│                                                                               │
│  profiles/*.json ──▶ 白名单/黑名单/频率限制 ──▶ 护栏（guard.py）                 │
│                              │                                                │
│  Agent 循环：observe ──▶ 决策 ──▶ click / click_xy / ocr ──▶ state_after        │
│                              │                                                │
│  任务调度（scheduler.py）──▶ run_daemon.py ──▶ 到点执行 / 断线重连 / STOP 急停   │
│                              │                                                │
│                     Chrome（browser.py，CDP 协议，零依赖）                       │
└───────────────────────────────────────────────────────────────────────────────┘
```

> **边界**：只操作自己的账号；只做"人也能做的点击"；不读写游戏进程内存、不修改数值、不绕过风控。
> 每步都有人能看见（有界面模式），随时能按 STOP。

## v2 新加了什么（都已实测）

| 能力 | 文件 | 实测结果 |
| --- | --- | --- |
| **OCR / 截图视觉** | `ocr.py` + `ocr.ps1` | Windows 自带引擎，中文可用，离屏 51–107 ms；HUD 数字提取成功 |
| **断线重连** | `browser.py::ensure()` | 运行中杀掉 Chrome → 检测到断开 → 重启 → 回到原页面 → 继续执行任务，全程自动 |
| **任务调度** | `scheduler.py` + `run_daemon.py` | 到点才跑、状态落盘、重启不重复跑；`--once` 跑一轮退出 |
| **护栏** | `guard.py` | 黑名单「充值」→ 拦截；白名单外「开始游戏」→ 拦截；白名单内「领取金币」→ 放行；STOP 文件 → 任务立即中断 |
| **配置驱动** | `profiles/*.json` | 换游戏只改 JSON，不动代码 |

v1 已经验证过的两件事仍然有效：**脚本策略 10 步到 Lv.3（4.2s）**、**真实模型 deepseek-flash 也是 10 步（19.6s）**。

## 快速开始

```powershell
cd "D:\AI Agent\examples\web_game_agent"

# ① 本地假游戏自检（不联网、不花钱）
python game_agent.py
python run_daemon.py --profile profiles/mock.json --once

# ② 探测真实页面：导出可点元素 + 截图 + OCR 结果（先跑这个！）
python game_agent.py --profile profiles/7li.json --probe

# ③ 用真实模型对真实页面跑一次
$env:DEEPSEEK_API_KEY = "sk-..."
python game_agent.py --profile profiles/7li.json --real --visible

# ④ 常驻（按任务表定时跑）
python run_daemon.py --profile profiles/7li.json --real --visible

# ⑤ 任务表 / 急停
python game_agent.py --list-tasks        # 看下次什么时候跑
echo stop > STOP                          # 一键刹车（删掉 STOP 自动恢复）
```

## 配置文件：换游戏只改 JSON

`profiles/7li.json`（真实页面模板）：

```json
{
  "name": "七里 H5 页游",
  "url": "https://game.7li.cn/#/play/179/572",
  "headless": false,                       // 有界面，人能看见它在点
  "profile_dir": ".profiles/7li",          // 固定 profile：登录一次，以后都带登录态
  "mode": "llm",                           // scripted=脚本策略 / llm=大模型决策
  "allow_texts": ["领取", "签到", "扫荡"],   // 白名单：只允许点这些（空=不限制）
  "deny_texts": ["充值", "支付", "购买", "删除", "退出"],  // 黑名单：永远不点
  "max_actions_per_minute": 20,
  "ocr": {
    "enabled": true,
    "regions": {
      "hud": { "crop": [0.05, 0.02, 0.90, 0.12], "zoom": 3, "relative": true }
    }
  },
  "tasks": [
    { "name": "领日常奖励", "goal": "...", "every_minutes": 120, "max_steps": 30 },
    { "name": "清体力",     "goal": "...", "every_minutes": 60,  "max_steps": 40 }
  ]
}
```

关键字段说明：

| 字段 | 作用 | 建议 |
| --- | --- | --- |
| `profile_dir` | Chrome 用户数据目录 | **必须用固定目录**，否则每次都要重新登录 |
| `allow_texts` | 白名单 | 第一次先留空跑 `--probe` 看按钮文字，再逐个加进去 |
| `deny_texts` | 黑名单 | 付钱、删除、退出、解绑，一个都别漏 |
| `max_actions_per_minute` | 频率上限 | 20~30，别更高，像人一样 |
| `ocr.regions[].crop` | 截图区域 | `relative: true` 时用 0~1 比例，换分辨率不用改 |
| `tasks[].every_minutes` | 多久跑一次 | 日常 60~120，清体力 30~60 |

## 三个新能力的实现要点

**① OCR（`ocr.py` / `ocr.ps1`）**
自动选后端：Windows 用自带引擎，Linux 用 `tesseract`（`apt install tesseract-ocr tesseract-ocr-chi-sim python3-pil`）。
三步提升准确率：**只裁需要的区域 + 放大 2~3 倍 + 灰度二值化**。

实测（服务器 2 vCPU，1279×716 截图，chi_sim）：

| 配置 | 耗时 | 效果 |
| --- | --- | --- |
| 整屏 `psm=6`（默认） | 9.1 s | 只认出「公告」 |
| **整屏 `psm=11`** | **3.0 s** | 认出「返回」，适合快速找 UI |
| 底部条带 + 二值化 120 + `psm=6` | 0.49 s | 精准认出「点击返回」 |
| 按钮区 + 二值化 150 + 3x + `psm=6` | 1.4 s | 认出「进入游戏」「我已详细阅读并同意」 |

**重要经验：OCR 在美术背景上很脆。** 同一块区域偏 1px，识别结果可能从「进入游戏」变成乱码。
所以真实策略是混合的：

- **布局固定的按钮 → 直接写坐标点**（最可靠，0 成本）
- **文字密集的面板（公告/商城）→ 区域 OCR + 二值化**
- **实在看不懂的复杂画面 → 视觉大模型**（B 方案）

`look()` 用整屏 `psm=11` 快速扫一遍，`click_text_ocr()` 按文字点坐标，找不到就自动去配置的局部区域精读一遍。

**①.5 视口锁定 + 防死循环（v2.1 新增，解决"点半天没反应"）**

H5 游戏按 `innerWidth/innerHeight` 等比缩放，**视口一变，按钮坐标就变**。所以坐标稳定要三件事一起做：

| 层 | 做法 |
| --- | --- |
| 窗口 | `--window-size=1279,716` |
| DPI | `--force-device-scale-factor=1`（高分屏 125% 会让截图和坐标错位） |
| 视口 | CDP `Emulation.setDeviceMetricsOverride(1279,716,dsf=1)` |

启动后 `pin_viewport()` 会回读 `innerWidth/innerHeight/devicePixelRatio`，**不一致就告警**——宁可报错，也不要带着会漂移的坐标去点。

死循环的根因是"点了没效果但没人发现"。`ProgressGuard` 每步取一次画面指纹（md5），**连续 3 步不变就强制停止**：

```
[卡住] 连续 3 步画面没有任何变化，已强制停止以免死循环。最后动作：click
```

离线单测：画面不变 → 3 步停；画面每步都变 → 不误判，正常跑到 max_steps。

另外 `look()` 默认先 `wait_stable()`（连续两帧一致）再 OCR——直接 OCR 常认到加载中的糊字，识别率掉一半。

**② 断线重连（`browser.py`）**```python
if not browser.is_connected():     # 探活：eval 一次 JS
    browser.ensure()               # 关进程 → 重启 → 打开 last_url → profile 保住登录态
```
守护进程每轮任务前都会调一次，所以浏览器崩了、被手动关了、电脑睡眠唤醒，都能自己恢复。

**③ 任务调度（`scheduler.py` / `run_daemon.py`）**
`scheduler-state.json` 记每个任务的上次运行时间和结果；重启后读回来，没到期就不重复跑。
`run_daemon.py` 的循环：**急停检查 → 重连检查 → 到期任务 → 睡 30 秒**，日志写 `outputs/daemon.log`。

**④ 护栏（`guard.py`）**
护栏在代码里，不在提示词里——模型再"聪明"也绕不过去。`observe` 会给每个按钮标 `allowed` 和 `blocked_reason`，被拦的动作直接返回 `blocked: true`，模型看得见、也点不动。

## 接真实游戏的完整流程

1. **打开并登录**：`python game_agent.py --profile profiles/7li.json --probe`（会打开有界面的 Chrome）。如果弹出登录页，用你**自己的账号**手动登录一次；因为 profile 固定，之后就记住了。
2. **看按钮白名单**：probe 会列出所有可点元素和文本。把真正需要点的（如"领取""签到""开始战斗"）填进 `allow_texts`。注意图标按钮会显示 `(图标/无文字)`，那种用 `click_xy` 或补 DOM 选择器。
3. **调 OCR 区域**：如果是 canvas 游戏，`--probe` 会把截图存到 `outputs/probe-*/page.png`。用画图工具量出 HUD 的像素范围，换算成 0~1 的比例填进 `ocr.regions`。
4. **写任务**：每个任务就是一句"验收标准"，比如"把每日奖励都领完，领完就结束"。目标越像验收标准，模型越不容易乱点。
5. **小步试跑**：`--real --visible --steps 10`，盯着它点。看 `outputs/run-*/trace.json` 复盘它为什么这么点。
6. **确认稳定后再常驻**：`run_daemon.py --real --visible`，先只开一个任务、间隔长一点。

## 目录

| 文件 | 作用 |
| --- | --- |
| `browser.py` | 零依赖 Chrome 驱动（手写 WebSocket + CDP），含断线重连、固定 profile、截图、点击 |
| `ocr.py` / `ocr.ps1` | Windows 自带 OCR 封装（裁剪/放大/灰度），零第三方依赖 |
| `guard.py` | 护栏：白名单、黑名单、频率限制、STOP 急停、动作审计 |
| `scheduler.py` | 任务表 + 状态持久化（到点才跑） |
| `game_agent.py` | 工具层 + Agent 循环 + Runner + 命令行入口 + 页面探测 |
| `run_daemon.py` | 常驻守护：调度 + 重连 + 急停 + 日志 |
| `llm_client.py` | 任何 OpenAI 兼容模型的客户端 |
| `profiles/*.json` | 游戏配置（mock 本地测试 / 7li 真实页面模板） |
| `mock_game.html` | 本地假游戏，验证链路用 |
| `outputs/` | 每次运行的轨迹、截图、日志 |

## 常见问题

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| 按钮全是"图标/无文字" | canvas 游戏 | 用 `ocr` 读画面 + `click_xy` 点坐标 |
| 点了没反应 | 有遮罩层/动画中 | 先 `wait` 或点"确定/关闭"把弹窗清掉 |
| 登录态丢了 | `profile_dir` 用了临时目录 | 固定 `.profiles/xxx` |
| 被风控/封号 | 频率太高、行为太机械 | 降低 `max_actions_per_minute`、加大任务间隔、只用有界面模式 |
| OCR 识别不准 | 字号太小/对比度低 | 缩小 crop 区域、`zoom` 调到 4、开 `grayscale` |
| 想立刻停 | — | 在程序目录建一个 `STOP` 空文件 |

## ⚠️ 使用边界（再说一遍）

- 只操作**你自己的账号**；不要多开、不要代练、不要拿去牟利。
- 网页游戏用户协议通常**禁止任何第三方自动化**，被判定脚本会封号。这个项目是学习自动化技术的示例，风险自担。
- **不读写游戏进程内存、不修改数值、不注入 DLL、不绕过风控**——这些不是"自动化"，是外挂，法律上有明确风险，本示例刻意不做。
- 涉及支付的操作：白名单里永远不要出现，黑名单里必须加上。

---

## v2.2 更新：OCR 常驻服务 + 状态机（2026-11-18）

### OCR 提速（ocr_server.ps1）

Windows 下改成**常驻 OCR 服务**：一个 powershell 进程反复处理请求，省掉每次 1.5~2 秒的进程启动 + WinRT 初始化。

| 场景 | 之前（每张图起进程） | 现在（常驻） |
| --- | --- | --- |
| 整屏 OCR | 1.8–3.5 s | **0.44–0.51 s** |
| 底部条带（找公告按钮） | ~3 s | **0.16–0.19 s** |

两个必须记住的坑：
1. ackend() 里查 OCR 语言包要 1~2 秒 → **必须缓存结果**，否则每个 OCR 调用都白等；
2. 服务端漏了 \PixelOffsetMode\ → 缩放偏半像素 → 小字（「点击返回」）整行认不出。这是最隐蔽的 bug：参数完全一样，结果就是不一样。

### 页面录制（ecord_pages.py）

**状态机不靠猜**：先录制，再写规则。

\\\powershell
python record_pages.py --profile profiles/7li.json --account 账号 --password 密码
\\\

输出 \outputs/pages-时间戳/\：\index.md\（页面清单）+ 每页 \shot.png\ / \ocr.json\ / \dom.txt\。

实测 6 个页面：

| # | 页面 | 识别依据 | 动作 |
| --- | --- | --- | --- |
| 1 | 手机绑定 | DOM「跳过绑定」 | 点跳过绑定 |
| 2 | 空白/加载 | DOM 空 + OCR 无文字 | 等 3 秒 |
| 3 | 公告 | **底部条带 OCR**「点击返回」 | 点它 |
| 4 | 进入界面 | OCR「进入游戏」 | 点协议固定坐标 → 点进入游戏 |
| 5 | 进入过渡 | 只有法律文本 | 等 |
| 6 | 主城 | OCR「经验池/更多/使用」 | 关弹窗 |

### 状态机成果

\\\
[14:49:10] bind_phone   ← DOM 含「跳过绑定」      → skip_bind            ✔
[14:49:26] announcement ← 底部条带含「点击返回」   → close_announcement  ✔
[14:49:33] entry        ← OCR 含「进入游戏」      → agree_and_enter     ✔（重试一次）
[14:50:32] main_city    ← 底部条带含「经验池」
✔ 到达「main_city」，用时 82.0s
\\\

- 日志：\outputs/run-*/flow.log\（带时间戳，卡住时也有心跳）
- 进入游戏**有校验**：点完 6 秒后检查是否还在进入界面，没走就重新勾协议重点