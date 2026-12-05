# Proposal

## Why

打开商城面板会直接崩溃：`game/shop/shop_model.luac: bad argument #1 to 'sort' (table expected, got nil)`。

排查后确认商城不是单一商店，而是一组子商店：

| 消息 | 子商店 | 状态 |
|---|---|---|
| `12801/12803/12805` | 元宝商城 | ✅ 已实现 |
| `12821/12822/12823` | 伙伴商店 | ✅ 已实现 |
| `12831` | 周商店 | ❌ 未实现 |
| `12836` | 限时商店 | ❌ 未实现 |
| `12838` | 副本商店 | ❌ 未实现 |
| `12840` | 兑换商店 | ❌ 未实现 |
| `12842` | 副本商店 2 | ❌ 未实现 |

`ShopModel.updateList()` 在打开面板时会分别对 `weekdayData`、`goods_list`、`guild_list`、
`exChangeList[...]` 排序，任何一个是 nil 就整体失败。缺的子商店数据正是 nil 的来源。

## What Changes

- **补齐子商店应答**：周商店、限时商店至少返回结构合法的（可为空）列表，使面板能打开
- **周商店已购数量**：按角色已购记录返回
- **限时商店商品**：返回结构合法的商品列表
- **面板可打开**：修好后商城面板不再崩溃

## Capabilities

### New Capabilities

（无）

### Modified Capabilities

- `game-server`: 新增「商城子商店数据」要求，保证各子商店返回结构合法的列表

## Impact

- 新增 `12831`、`12836` 两条消息处理
- 复用已有的 `sess.shop_bought` 记录
- 客户端侧无需改动
