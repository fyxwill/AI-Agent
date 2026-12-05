# Tasks

- [x] 1.1 新增开发便利开关与满级常量，验证：常量可读且与配置上限一致
- [x] 1.2 新角色按开发便利等级创建，验证：新角色等级等于上限
- [x] 1.3 已有角色登录时补偿等级，验证：低等级存档登录后被提升并收到新的属性与资产
- [x] 1.4 等级提升时同步累计经验，验证：经验条不为负、不为空
- [x] 2.1 初始货币提高到测试量级，验证：三种货币都达到设定值
- [x] 2.2 关闭开关后回落常规值，验证：关闭时不提升等级、货币为常规初始值
- [x] 3.1 真机验证满级与货币，验证：界面显示满级、三种货币充足、功能按钮解锁
- [x] 3.2 复核无解码错位与处理器报错，验证：注入记录中 `MISMATCH` 与 `ERR` 均为 0

## Workflow follow-up

- 已归档，增量合并进 `game-server` 主规格。
- 满级后新暴露的界面问题按路线图逐个处理。

## 实现说明

```
DEV_BOOST   = True      # 开发便利总开关，改 False 即恢复正式体验
DEV_MAX_LEVEL = 119     # config_function 里最高门槛（飞升成神）
DEV_GOLD   = 10_000_000
DEV_COIN   = 100_000_000
DEV_COUPON = 1_000_000
```

`_dev_topup(sess)` 在**创建角色**和**登录**两处调用：
提升等级 → 同步累计经验 → 补足三种货币（只升不降）。

## 实测

```
[开发便利] 等级 1 -> 119
[开发便利] 货币已拉满: gold=10000000 coin=100000000 coupon=1000000
存档: lev=132（后续做任务又涨了） gold=10000999 coin=100000000 coupon=1000000
```

## 遗留问题

HUD 仍然不显示。探测结果：

```
HUD nav style=1 vis=false is_show=true top_tab=true bottom_tab=true
HUD nav forced visible          ← 强制 setVisible(true) 未生效
```

`NavView.root_wnd` 处于不可见状态，`onChangeFight` 里的 `setVisible(false)` 之后
没能恢复；强制设为可见也不生效，需继续查它是被谁再次隐藏。
