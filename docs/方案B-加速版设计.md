# 方案 B 设计（v2）：Electron 加速版浏览器 + 通行证机制（已实测）

> 修正：**加速模式在「获取通行证」的页面（7tu7tu.com）里开启**，不在游戏官方页。
> 本文档已按实测结果重写流程。

## 一、实测确认的完整链路（2026-11-19，视口 1279×716）

```
① 主标签页：https://game.7li.cn/#/play/179/572
   登录 → 跳过绑定 → 关公告 → 到「开始游戏」页
     右上角竖排：公告 / 用户协议 / 通行证
     通行证图标中心 ≈ (850, 195)

② 点通行证 → 弹出「通行证登录」对话框
     输入框 ≈ (655, 289)   [取消] ≈ (542, 396)   [确认] ≈ (720, 402)

③ 另开标签页：https://7tu7tu.com/e?genCode=true
     页面显示「本次通行证：xxxxxxxx」
     ⚠️ 8 位**十六进制**（如 5ce355f5 / 84938168），正则别只匹配数字

④ 把码填进游戏页弹窗 → 点确认 → 弹窗关闭

⑤ ★ 取码页自动跳转 → 变成加速版入口：
     https://7tu7tu.com/dldl?gid=1024587&pid=797
        &token=BASE64...（很长，含签名）
        &time=...&sign=...&isPcLauncher=true

⑥ 用这个 /dldl 地址在**主标签页**打开 → 加速版游戏落地页
     （左侧有加速器悬浮图标，可调倍速）
     后续：关公告 → 勾协议 → 进入游戏 → 主城 → 日常自动化
```

**验证结果**：

| 步骤 | 状态 |
|---|---|
| 通行证按钮定位 (850,195) | ✔ 实测点开弹窗 |
| 弹窗结构（输入框/取消/确认） | ✔ 截图确认 |
| 取码（CDP 新标签 + innerText + 正则） | ✔ 实测拿到 `c517445f`、`12c9e6ad` 等 |
| 填码（点击 + Ctrl+A 清空 + insertText） | ✔ OCR 校验输入正确 |
| 确认 → 取码页跳 /dldl | ✔ 实测拿到完整 token URL |
| /dldl 在主标签打开 | ✔ 加载出加速版落地页 |
| 加速版内进入游戏（待维护结束后验证） | ⏸ 服务器维护中 |

## 二、为什么这个链路对自动化很友好

- **通行证 = 8 位十六进制**，取码全自动，不需要用户复制
- **加速版 URL（/dldl?token=...）可以直接在主标签页打开** → 主标签页就是加速版游戏
- 加速版落地页和官方落地页**结构相同**（同样是 公告/用户协议/通行证 + 进入游戏）
  → 我们已有的 `ann_back` / `entry_btn` 模板大概率可复用

## 三、加速版 URL 的时效性（重要）

URL 里带 `time=` 与 `sign=`，几乎肯定是**限时签名**。因此：

- 取到 URL 后必须**立刻**打开，不能缓存复用
- 每次运行都要重走「取码 → 填码 → 取 /dldl」流程
- 如果 token 过期，重新取码即可

## 四、Electron 壳的设计（在 v1 基础上调整）

```
GameBrowser.exe（Electron）
├─ 主窗口：加速版游戏页
│    · 启动时：打开官方页 → 自动登录 → 开始游戏页
│    · Python 侧：取码 → 填码 → 拿到 /dldl → 主窗口导航到加速版
│    · 保留 --remote-debugging-port=9222（Python 自动化用）
├─ 控制台窗口：现有的 webui 页面（日志 / 账号 / 定时 / 历史）
└─ Python 后端 sidecar（PyInstaller 打包）
```

窗口切换用 `webContents.loadURL(accelUrl)` 即可（同一个窗口，登录态沿用 `partition: 'persist:game'`）。

## 五、状态机接入（flow.py）

```
login → bind_phone → announcement → entry(开始游戏页)
   → apply_passcode（取码+填码，新动作）
   → wait_accel_url（等取码页跳 /dldl）
   → goto_accel（主标签导航到 /dldl）
   → announcement(加速版公告) → entry(加速版开始游戏页)
   → 进入游戏 → main_city → 日常
```

关键实现点：

```python
# 1) 取码页在后台标签（不影响主页面）
tid = session.send("Target.createTarget", url="https://7tu7tu.com/e?genCode=true")["targetId"]

# 2) 主页面填码（复用 PasscodeHelper）

# 3) 等它自己跳转
url = wait_until(lambda: code_sess.eval_js("location.href"), lambda u: "/dldl" in u)

# 4) 关掉后台标签，主页面导航到加速版
session.send("Target.closeTarget", targetId=tid)
browser.goto(url)
```

## 六、已实现的代码

| 文件 | 内容 |
|---|---|
| `examples/web_game_agent/passcode.py` | 通行证全流程：取码 / 填码 / 等跳转 / 返回加速版 URL |
| 方法 | `fetch_code()` `open_dialog()` `type_code()` `confirm()` `open_code_tab()` `read_code()` `wait_accel_url()` `prepare_accel()` |

`prepare_accel()` 返回：
```json
{"ok": true, "code": "12c9e6ad", "accel_url": "https://7tu7tu.com/dldl?gid=...&token=...", "notes": []}
```

## 七、实施阶段（更新）

| 阶段 | 内容 | 状态 |
|---|---|---|
| 1 | 通行证取码 + 填码 + 加速版 URL 获取 | ✅ 已完成并实测 |
| 2 | 接入 flow（apply_passcode → goto_accel → 进主城） | ⏳ 待服务器维护结束验证 |
| 3 | 加速版内跑日常（模板/坐标是否偏移） | ⏳ 依赖阶段 2 |
| 4 | Electron 壳（主窗口 + 控制台 + CDP + spawn Python） | ⏳ |
| 5 | 打包分发（electron-builder + PyInstaller） | ⏳ |

## 八、待确认

1. 加速版落地页需要**重新勾选协议 + 点进入游戏**吗？（大概率需要，和官方页一致）
2. 加速版内游戏界面与官方版是否**完全一致**（模板能否复用）
3. 加速器悬浮图标能否**设置默认倍速**（如果能，自动化前先设一次）

## 九、加速版 URL 本地缓存（v3 新增，用户要求）

token 有时效，所以把 `/dldl?...` 地址**存进本地账号配置**，下一次直接复用；失效后再自动重取。

### 存储位置

`webui/config.json` 的账号条目里新增两个字段：

```json
{
  "name": "1号",
  "account": "ba21g959",
  "password": "a1234567",
  "accel_url": "https://7tu7tu.com/dldl?gid=...&token=...&sign=...",
  "accel_at": 1795079367.04
}
```

### 复用逻辑（`passcode.get_accel()`）

```
有缓存 且 未超 TTL(默认 30 分钟)
   → 打开 URL 验证：能看到「进入游戏」= 有效 → 直接复用（省 30~60 秒）
   → 验证失败（回到需要通行证的状态）→ 重新走通行证流程
无缓存 / 超时
   → 走「取码 → 填码 → 取 /dldl」→ 成功后写回缓存
```

| 能力 | 说明 |
|---|---|
| `load_cached_accel(账号)` | 读缓存，返回 `{url, at, age}` |
| `save_accel(账号, url)` | 写入 `accel_url` / `accel_at` |
| `is_fresh(entry)` | TTL 判断（默认 1800 秒，可调） |
| `validate_accel_url(url)` | 实际打开验证：出现「进入游戏」=有效；出现「通行证」=过期 |
| `get_accel(账号, ttl, force_refresh)` | **主入口**：缓存优先，失效自动刷新并回写 |

### 界面展示

控制台左栏账号卡片下方新增：

```
加速版URL：已缓存（3.2 分钟前获取）
[清除加速URL缓存]
```

清除后下次运行会重新走通行证流程。

### 为什么用"实际打开验证"而不是只看时间

token 的 TTL 官方没写，且可能因服务端策略变化。所以：
- 时间 TTL 只用于**提前刷新**（保守 30 分钟）
- 真正判断靠**打开页面看是否还能进「开始游戏」页**——这是唯一可靠信号
