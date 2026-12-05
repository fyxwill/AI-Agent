# Proposal

## Why

《斗罗大陆H5》日常自动化已经能自动登录、进入主城、打开「每日必做」并领完两个奖励，但开发过程反复踩**同一类坑**：

- 点「跳过绑定」点了 3 次都没反应（页面里有两个同名节点，点到了大容器中心）
- 鼠标点击、JS `click()` 都点不动弹窗（该弹窗只认触摸事件）
- 点「登录」没反应（点到了外层 `div`，不是真正的 `<button>`）
- 面板"打开又自己关掉"（入口是开关式，重试逻辑把自己关掉了）
- 截图超时 30 秒（机器内存紧张时渲染器卡住，没有重试）

每验证一次要 **80–120 秒**（登录→主城），重复试错成本极高。需要把这些**已验证事实与硬性约束固化成规格**，并用 OpenSpec 管理每次变更，确保同类错误不再出现。

## What Changes

- 新增规格 `h5-game-automation`：把「会话启动 / 页面识别 / 交互注入 / 日常任务 / 安全边界 / 已知缺陷防护」写成可验证的 MUST 要求
- 把 6 类历史坑写成**硬性约束 + 回归检查项**（例如：DOM 点击 MUST 选最小可见节点；H5 弹窗 MUST 先试触摸事件；状态判定 MUST 校验元素可见性）
- 修正现有实现：跳过绑定改触摸 + 最小节点；登录改 JS 点 `<button>`；截图加重试
- 补齐「前往」子流程：学院试炼 / 杀戮之都 / 魂兽森林 / 斗魂场 / 特训（进入后点右上角退出）
- 建立变更记录机制：每个 bug 修复都走 `openspec/changes/`，实施后归档，避免知识散落在对话里

## Capabilities

### New Capabilities

- `h5-game-automation`：用 CDP 驱动浏览器 + 模板匹配 + OCR + 触摸/鼠标事件，在 H5 页游中完成登录、状态识别与日常任务执行；包含安全边界（绝不消耗钻石）与已知缺陷防护约束。

### Modified Capabilities

（无，本项目此前没有规格）

## Impact

- 代码：`examples/web_game_agent/`（`browser.py`、`flow.py`、`game_agent.py`、`daily_exec.py`、`matcher.py`、`vision.py`）
- 资产：`templates/`（页面模板、主城按钮库、面板标题模板）、`profiles/7li.json`
- 流程：新增 `openspec/`（规格与变更管理），后续所有变更按 propose → apply → archive 执行
- 依赖：numpy + Pillow（模板匹配）、本地 OpenSpec CLI（`.tools/openspec`）、Qwen VL（可选视觉定位）
