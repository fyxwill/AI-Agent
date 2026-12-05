# Tasks

- [x] 1.1 实现周商店应答，验证：无购买记录时返回空列表，有记录时返回编号与已购数量
- [x] 1.2 实现限时商店应答，验证：返回结构合法的商品列表（可为空）
- [x] 2.1 真机验证商城面板可打开，验证：不再出现 `table.sort` nil 错误，面板正常显示
- [x] 2.2 验证元宝商城仍可购买，验证：能买到商品并扣费入包
- [x] 3.1 复核无解码错位与处理器报错，验证：注入记录中 `MISMATCH` 与 `ERR` 均为 0

## Workflow follow-up

- 已归档，增量合并进 `game-server` 主规格。
- 副本商店、兑换商店、副本商店 2 留作后续。

## 实测结论

### 三个根因（都修好了）

1. **配置用错**：`_shop_cfg()` 原来读 `config_shop.Shop`（26 条**钻石充值**商品，`bid` 恒为 1），
   真正的物品商城在 `config_mall.MallGoods`（111 件，含 `item_bid` 如 25890 定情玉镯）
2. **字段名不符**：`MallGoods` 用 `item_bid` / `pay_type`，代码读的是 `bid` / `buy_type`，
   导致入包物品 bid=0、价格币种全错
3. **时序问题**：商城数据必须先到、`ShopModel.isEnterGame` 必须为 true、`ShopCtrl` 需手动
   `config()+registerProtocals()`，三者缺一都会让 `openView` 崩在 `table.sort(nil)`

### 验证结果

```
SHOP: openView ok=true xs=111        ← 111 件真实商品
CS 12805 {"id": 2003, "num": 1}
SC 12805 {"code": 1, "price": 5}
gold: 9995                            ← 扣费正确
shop_bought: {'2003': 1}              ← 限购记录
背包: [..., (36500, 1)]               ← 洗髓丹入包
ERR: 0
```
