# Design

## Context

动机见 proposal.md。现状与关键事实：

- 战斗伤害是固定数值，与角色属性脱节
- `config_buff_data.BuffData` 有 363 条结构化 buff：`{bid, name, group, count, duration, time_type, effect}`
  - `group` 是叠加分组，`count` 是同组层数上限，`duration` 是持续秒数，`effect` 是 `{属性: 数值}` 字典
- 属性汇总集中在 `_role_attrs()`（等级基础 + 装备 + 强化 + 宝石 + 属性点）
- `SC 10301` 已有 `buffs` 字段（`bid` / `duration` / `count` / `effect`），客户端会显示

## Goals / Non-Goals

**Goals:**

- buff 能影响属性与战力，取消后属性回落
- 同组按上限叠加，不同组互不影响
- 带时长的 buff 自动到期
- buff 随角色信息下发

**Non-Goals:**

- 不实现「技能 → buff」的自动映射（`config_skill.Skill` 的值是 Lua 表达式字符串，无法作为数据使用）
- 不实现减益的驱散、免疫、优先级
- 不实现战斗内的逐回合 buff 结算（先做到属性层面的持续生效）

## Decisions

### 决策 1：buff 作为属性汇总的又一个来源

**选择**：在 `_role_attrs()` 中新增 buff 来源，按「buff 效果 × 层数」累加。

**理由**：既有汇总函数已经承担了「基础 + 装备 + 强化 + 宝石 + 属性点」，把 buff 接进去就能同时获得战力联动，不需要额外链路。

### 决策 2：用 group 做叠加键，count 做层数上限

**选择**：以 `BuffData[bid].group` 为叠加组，`count` 为上限；同组施加时层数 +1 直到上限。

**理由**：配置里这两个字段正是为此设计的（对应 buff 10000「叠加测试」：group 10000、count 10）。

### 决策 3：按到期时间戳判定失效，不依赖定时器

**选择**：每条激活记录存 `expire_ts`；读取激活列表时剔除已过期的。

**理由**：与签到一致，避免后台定时任务；`duration` 为 0 视为永久。

### 决策 4：buff 通过 `SC 10301.buffs` 下发

**选择**：把激活中的 buff 填进角色基础信息的 `buffs` 字段。

**理由**：该字段协议里已有，客户端会显示；不需要新增消息或改客户端。

## Risks / Trade-offs

| 风险 | 缓解 |
|---|---|
| 激活列表若在每次属性计算时都清理，可能产生隐式写操作 | 清理放在读取激活列表的单一入口，其余处只读 |
| 层数上限大时叠加很快，数值可能失衡 | 严格按配置的 `count` 封顶，不自行放大 |
| 部分 buff 的 `effect` 键不在属性字段表内 | 只累加已知属性键，未知键忽略并保持其余计算正确 |

## Migration Plan

不涉及迁移。顺序：

1. buff 配置加载与激活列表（含到期清理）
2. 接入属性汇总与战力
3. 下发到 `SC 10301.buffs`
4. 查询与激活消息

## Open Questions

- 技能与 buff 的关联无法从 `config_skill` 取得（值是 Lua 表达式），后续需要从客户端代码或其它配置反推
- `time_type` 字段的语义（2 表示什么计时方式）尚未确认，当前只使用 `duration`
