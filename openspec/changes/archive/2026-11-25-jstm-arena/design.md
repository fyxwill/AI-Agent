# Design

## Context

动机见 proposal.md。现状与关键事实：

- `11300` 界面信息：SC 含 `trophy`、`times`、`index_state`、`pk_show[]`（对手）、`pk_record[]`（战绩）
- `11302` 挑战：CS `{id: C}`，SC `{code, msg}`
- `11305` 刷新对手：CS 空，SC `{code, msg}`
- `11308` 五战奖励数据：SC `{win_times, state}`
- `11309` 五战奖励领奖：SC `{code, msg, prize[]}`
- `config_arena_data.ArenaStatic`：`sys_open_lev=30`、`bat_default_count=10`、`default_index=5000`、`show_count_range=4`、`bat_record_limit=50`、`bat_win_cent=10`、`bat_lose_cent=0`
- `config_trophy_arena_data.TrophyArenaRise`：19 档，含 `name`/`trophy`/`show_power`
- 服务端此前没有任何竞技场逻辑

## Goals / Non-Goals

**Goals:**

- 面板能拿到积分、次数与对手
- 挑战能结算胜负与积分，次数正确扣减
- 次数用尽、非法编号被拒绝
- 五战奖励只能领一次

**Non-Goals:**

- 不实现晋级赛（11301/11303）与反击（11306）
- 不实现真实玩家排名与跨服匹配
- 不实现每日 22 点的声望结算邮件

## Decisions

### 决策 1：胜负按双方战力判定，不掺随机

**选择**：对比当前角色战力与对手的 `show_power`，高者胜。

**理由**：战力来自已归档的属性体系，可复现、可测试；随机会让验收不稳定。

### 决策 2：积分的增减幅度取配置的 `bat_win_cent`

**选择**：胜加 `bat_win_cent`、败减 `bat_lose_cent`（当前为 0 则不减）。

**理由**：`bat_win_cent`/`bat_lose_cent` 是配置里唯一直观的增减数值；其确切语义（百分比还是绝对值）记录为 Open Question。

### 决策 3：对手列表由段位配置生成

**选择**：以玩家积分为中心，从 `TrophyArenaRise` 中挑选相邻段位的 `show_power` 生成 `show_count_range` 个对手，名字按段位名 + 序号合成。

**理由**：配置已给出每个段位的参考战力，用它生成对手能保证对手强度随段位变化，而不是凭空虚造。

### 决策 4：挑战次数与积分挂在会话状态，随存档持久化

**选择**：`sess.arena` 保存 `{trophy, times, win_times, reward_state, opponents, records}`。

**理由**：与签到、Buff 一致的做法，重启后仍能继续挑战。

## Risks / Trade-offs

| 风险 | 缓解 |
|---|---|
| `bat_win_cent` 语义未确认 | 只用于积分增减幅度，不影响胜负判定；记入 Open Questions |
| 生成的对手并非真实玩家 | 明确记录，等后续接入真实排名数据 |
| 对手编号（`id`）是列表下标 | 挑战时按当前列表解析，刷新后旧编号失效并按非法处理 |

## Migration Plan

不涉及迁移。顺序：

1. 配置加载与对手生成
2. 界面信息
3. 挑战与刷新
4. 五战奖励
5. 自测与真实客户端验证

## Open Questions

- `bat_win_cent` / `bat_lose_cent` 的确切语义（百分比还是积分绝对值）未确认
- `index_state`、`arena_soul`、`partner_list` 字段的展示含义未确认，当前按 0/空处理
- 每日 22 点的声望奖励结算未实现
