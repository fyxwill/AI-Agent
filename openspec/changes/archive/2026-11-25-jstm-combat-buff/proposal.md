# Proposal

## Why

战斗目前只有固定伤害：玩家每回合造成固定数值，没有任何增益/减益效果，角色属性与战斗脱节。配置里已有 363 条结构化的 buff 定义（`config_buff_data.BuffData`，含叠加组、层数上限、持续时长与属性效果），但服务端完全没有使用。战斗因此缺少策略维度，也和成长系统割裂。

## What Changes

- **Buff 生效**：激活的 buff 按配置修改角色属性，并计入战力
- **叠加规则**：同组 buff 按配置的层数上限叠加，超过上限不再增加
- **持续时间**：带时长的 buff 到期后自动失效
- **下发**：激活中的 buff 随角色基础信息下发给客户端显示
- **查询与激活**：支持查询 buff 列表与激活指定 buff

## Capabilities

### New Capabilities

（无）

### Modified Capabilities

- `game-server`: 新增 buff 的生效、叠加、到期与下发要求，并把 buff 计入属性与战力

## Impact

- 角色状态新增：激活中的 buff 列表
- 属性汇总新增 buff 来源（已归档的「属性按配置计算」能力扩展到该来源）
- 数值来源：`config_json/config_buff_data.json` 的 `BuffData`（363 条）
- 客户端侧无需改动；buff 通过 `SC 10301` 的 `buffs` 字段显示
