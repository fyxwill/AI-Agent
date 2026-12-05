# Design

## Context

动机见 proposal.md。关键事实：

- 主界面布局 `main_ui.ExportJson` 只有 `container_map` 与 `container_exp`，`Image_1..9` 是经验条分隔线，不含任何功能按钮
- 功能按钮位于 `NavView`，由 `NavCtrl:openView()` 创建
- `NavView.createTop/createBottom/createUp` 各创建一个 `NavFunTab`，其数据来自 `NavCtrl:getData()`（即 `NavData`）
- `NavData.__init` 只建空表；真正的填充在 `NavData:initialize()`，它读取 `Config.OpenFuncLev` 与角色 VO、任务数据
- `NavData:initialize()` 只被 `NavCtrl.registerEvents` 里 `EventId.ROLE_CREATE_SUCCESS` 的回调链触发

## Goals / Non-Goals

**Goals:**

- 进入场景后导航栏出现，功能按钮可见
- 功能按钮随等级与配置出现
- 展开/收起可用

**Non-Goals:**

- 不修改客户端业务代码
- 不实现每个功能按钮背后的完整业务（由各玩法 change 负责）

## Decisions

### 决策 1：显式补齐角色 VO 并触发按钮构建

**选择**：打开导航栏前，先确保 `NavCtrl.role` 有值（取 `GameData:getInstance():getRoleVo()`），再调用 `NavCtrl:updateNavButtons()`，最后 `openView()`。

**理由**：`NavData:initialize()` 依赖角色 VO 读等级；事件不触发时只能手动走这条链路。直接调用比伪造 `ROLE_CREATE_SUCCESS` 事件副作用更小。

**替代方案**：伪造 `ROLE_CREATE_SUCCESS`（会连带触发角色创建相关的其它监听者，风险更大）。

### 决策 2：只做初始化，不干预按钮内容

**选择**：按钮显示哪些功能完全交给客户端按 `Config.OpenFuncLev` 与等级决定，不手工塞按钮。

**理由**：保持与配置一致，等级提升时按钮自然增加。

## Risks / Trade-offs

| 风险 | 缓解 |
|---|---|
| 手动调用顺序不对导致导航数据为空 | 固定顺序：补角色 → 构数据 → 开视图；并在注入记录中标记每步结果 |
| 低等级时按钮过少，看起来像没修好 | 记录「按钮随等级解锁」这一事实，验收时以展开/收起与至少一个入口为准 |
| 展开后按钮位置随分辨率变化，点击坐标不稳 | 验收以「界面发生可见变化」为准，不绑定固定坐标 |

## Migration Plan

不涉及迁移。顺序：

1. 补齐角色 VO
2. 触发导航按钮构建
3. 打开导航栏
4. 验证展开/收起与按钮出现

## Open Questions

- `Config.OpenFuncLev` 的等级分组与实际按钮数量的对应关系需要在更高等级下再次验证
- 各功能按钮的精确点击区域未逐个校准
