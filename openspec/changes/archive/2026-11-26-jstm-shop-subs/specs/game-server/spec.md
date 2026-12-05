# Spec Delta

## ADDED Requirements

### Requirement: 周商店数据

服务端 SHALL 应答周商店请求，返回已购商品的数量列表；没有已购商品时 MUST 返回空列表而不是报错。

#### Scenario: 无购买记录

- **WHEN** 角色从未在周商店购买过商品
- **THEN** 返回空的已购列表，客户端能正常打开商城面板

#### Scenario: 有购买记录

- **WHEN** 角色在周商店购买过商品
- **THEN** 返回这些商品的编号与已购数量

### Requirement: 限时商店数据

服务端 SHALL 应答限时商店请求，返回结构合法的商品列表；没有商品时 MUST 返回空列表。

#### Scenario: 返回商品列表

- **WHEN** 客户端请求限时商店
- **THEN** 返回商品列表（可为空），每项含编号、物品编号、价格与限购数量

### Requirement: 商城面板可打开

补齐子商店数据后，客户端打开商城面板 MUST 不再因数据缺失而中断。

#### Scenario: 打开商城

- **WHEN** 角色打开商城面板
- **THEN** 面板正常显示，不出现排序 nil 错误
