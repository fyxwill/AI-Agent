# Spec Delta

## ADDED Requirements

### Requirement: Buff 的生效与属性影响

激活的 buff SHALL 按配置修改角色属性，且这些修改 MUST 计入最终属性与战力；buff 失效后属性 MUST 回到未生效时的数值。

#### Scenario: 激活增益 buff

- **WHEN** 角色激活一个提供属性加成的 buff
- **THEN** 对应属性增加，战力随之提高

#### Scenario: buff 失效

- **WHEN** 该 buff 到期或被移除
- **THEN** 属性回落到未生效时的数值

### Requirement: Buff 的叠加规则

同组 buff SHALL 按配置的层数上限叠加，每层 MUST 按配置的效果叠加计算；达到上限后继续施加 MUST 不增加层数。

#### Scenario: 叠加到上限

- **WHEN** 反复施加同组 buff 直到达到其层数上限
- **THEN** 层数停在上限，属性不再继续增加

#### Scenario: 不同组互不影响

- **WHEN** 同时激活两个不同组的 buff
- **THEN** 两者的层数与效果各自独立计算

### Requirement: Buff 的持续时间

带持续时长的 buff SHALL 在到期后自动失效，不需客户端主动请求。

#### Scenario: 到期自动失效

- **WHEN** 一个带时长的 buff 超过其持续时长
- **THEN** 该 buff 不再出现在激活列表中，其属性加成同时消失

#### Scenario: 永久 buff

- **WHEN** 配置中持续时长为 0 的 buff 被激活
- **THEN** 该 buff 不会因时间到期而消失

### Requirement: Buff 的下发与查询

服务端 SHALL 把激活中的 buff 随角色基础信息下发，并 SHALL 提供 buff 列表查询；列表中的每条 MUST 含 buff 编号与层数。

#### Scenario: 角色信息携带 buff

- **WHEN** 客户端请求角色基础信息且角色有激活中的 buff
- **THEN** 返回结果中包含这些 buff 的编号、剩余时长与层数

#### Scenario: 查询 buff 列表

- **WHEN** 客户端请求 buff 列表
- **THEN** 返回当前激活的 buff 编号与状态
