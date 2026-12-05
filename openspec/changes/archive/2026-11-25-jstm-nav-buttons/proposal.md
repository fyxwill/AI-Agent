# Proposal

## Why

主界面上只有好友、聊天、语音三个固定按钮，没有任何可进入玩法系统的入口。排查后确认：功能按钮位于导航栏 `NavView`，其数据由 `NavData.initialize()` 填充，而该初始化只被 `EventId.ROLE_CREATE_SUCCESS` 事件触发——本地复原流程绕过了创建角色，事件从未发生，导航栏因此从未被创建，按钮数据始终为空。

## What Changes

- 客户端在进入场景后显式初始化导航栏：补齐角色 VO、触发导航按钮数据构建、打开导航栏视图
- 导航栏出现后，功能按钮按等级与配置逐步出现，支持展开/收起

## Capabilities

### New Capabilities

（无）

### Modified Capabilities

- `client-runtime`: 进入场景后 MUST 完成导航栏（功能按钮载体）的初始化与打开，使功能入口可用

## Impact

- 只影响客户端初始化顺序与调用，不改变服务端
- 依赖已归档的 `client-transport`（派发）与 `client-runtime`（注入、主界面）
- 按钮的可见性由 `Config.OpenFuncLev` 与角色等级决定
