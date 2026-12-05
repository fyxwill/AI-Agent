# Design

## Context

动机见 proposal.md。现状与关键事实：

- 战斗模块中怪物反击是固定常量（当前 35），与怪物无关
- `config_demon.Demon`：9 条，每条含 `bid`/`name`/`star_lev`/`nature`/`star_info`
  - `star_info[i]` = `{action_power: 50/60/70/..., skills: [10100, ...]}`
- `config_demon.DemonActionPower`：`{技能id: [第1档威力, 第2档威力, ...]}`，例如 `10100 -> [1,2,3,4,5]`、`11200 -> [3,5,7,9,11]`
- `config_demon.DemonKeyValue`：`action_power_kill=10`、`balance_ratio=1`
- 普通怪（如 20001）只有 `config_drop` 的掉落配置，没有属性表

## Goals / Non-Goals

**Goals:**

- 怪物按星级取行动力
- 技能逐回合轮转
- 伤害由技能威力换算，不同技能不同伤害
- 战斗使用该结果；无数据怪物回落固定伤害

**Non-Goals:**

- 不实现怪物选目标（当前战斗只有单一目标）
- 不实现怪物 AI 的闪避/暴击/抗性
- 不为普通怪凭空造属性表（配置里没有）

## Decisions

### 决策 1：行动力取自 `star_info`，按 1 起始索引

**选择**：`star_info[star_lev - 1]` 给出该星的 `action_power` 与 `skills`；越界时钳到最后一个。

**理由**：配置就是按星排列的数组；钳位避免异常星级导致崩溃。

### 决策 2：技能轮转用回合序号取模

**选择**：第 `n` 回合使用 `skills[n % len(skills)]`。

**理由**：无状态、可复现、易测试；比维护游标更简单，也不会与战斗状态耦合。

### 决策 3：伤害 = 行动力档威力 × (action_power / action_power_kill) × balance_ratio

**选择**：先用 `action_power` 除以 `action_power_kill` 得到档位权重，再乘技能在该档的威力，最后乘 `balance_ratio`。

**理由**：`DemonActionPower` 的数组是「档位威力」，而 `action_power` 是「档位刻度」，`action_power_kill=10` 正好是刻度步长（50/60/70 对应 5/6/7 档附近）。这样星级与技能都参与，且公式只用到配置里的三个数。

**替代方案**：直接把 `action_power` 当伤害（忽略技能差异，无法满足「不同技能不同伤害」）。

### 决策 4：按怪物编号分派，缺失即回落

**选择**：战斗中查 `Demon[bid]`；查到用 AI，查不到用既有固定伤害。

**理由**：保证普通怪战斗不因缺少数据而失效，同时让有配置的怪物立刻获得真实强度。

## Risks / Trade-offs

| 风险 | 缓解 |
|---|---|
| 伤害公式含推断成分（`action_power_kill` 的用法） | 公式只做整数缩放，不引入随机；记入 Open Questions |
| 只有 9 条 demon 配置，覆盖面小 | 明确记录；普通怪仍需另行补属性表 |
| 星级取自配置的 `star_lev`，不随战斗成长 | 当前不做成长，保持整场一致 |

## Migration Plan

不涉及迁移。顺序：

1. demon 配置加载与行动力
2. 技能轮转与威力查表
3. 接入战斗反击
4. 测试与真实客户端验证

## Open Questions

- `action_power_kill`（=10）的确切语义未确认，当前用作档位刻度步长
- 普通怪（20001 等）没有属性表，无法获得真实强度
- 怪物选目标、暴击、抗性未实现
