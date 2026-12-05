# Proposal

## Why

战斗里怪物的伤害是一个写死的常量，与怪物本身无关：打什么怪都是同一个数字，星级、技能、威力差异全都体现不出来。配置里其实已有完整的怪物 AI 数据（`config_demon` 的星级 → `action_power` + 技能表，以及 `DemonActionPower` 的技能威力表），但服务端完全没有使用，战斗缺少对抗感。

## What Changes

- **按星级决定强度**：怪物的行动力由其在 `star_info` 中对应星级的数值决定
- **技能轮转**：怪物按自己的技能表逐回合轮转施放，而非每回合重复同一动作
- **威力查表**：每个技能的伤害来自 `DemonActionPower` 中该技能在对应行动力档位的数值
- **接入战斗**：怪物的反击改用上述结果；没有 AI 数据的普通怪仍走原有的固定伤害，保证兼容

## Capabilities

### New Capabilities

（无）

### Modified Capabilities

- `game-server`: 新增怪物行动力、技能轮转与伤害计算的要求，并要求战斗中的怪物反击使用该结果

## Impact

- 数值来源：`config_demon.Demon`（星级 → `action_power` + `skills`）、`DemonActionPower`（技能 → 各档威力）、`DemonKeyValue`（`balance_ratio`）
- 战斗模块的怪物回合改为按 AI 取值，无数据的怪物保持原行为
- 客户端侧无需改动
