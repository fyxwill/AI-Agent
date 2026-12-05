# Proposal

## Why

目前关键能力都已实现并归档，但验证方式是分散的：单元测试是一个个手动执行的脚本，协议覆盖情况只能靠人工翻 `protocol_messages.json` 与 `HANDLERS` 估算。缺少统一的回归入口与可量化的覆盖台账，任何一次改动都可能悄悄弄坏别的东西，也无法回答「还剩多少消息没实现」。

## What Changes

- **统一回归入口**：一条命令跑完全部单元测试，并给出统一汇总与退出码
- **协议覆盖台账**：自动统计服务端已实现的协议消息数、未实现数，并按区间分组输出可读报告
- **覆盖报告可追踪**：报告写入文件，便于对比不同时间的进展

## Capabilities

### New Capabilities

（无）

### Modified Capabilities

- `game-server`: 新增「可验证性」要求：已实现的消息集合必须可被自动统计，且回归测试必须可一键执行并给出明确成败

## Impact

- 新增 `run_tests.py` 与 `gen_coverage.py` 两个工具脚本，不改动服务端运行逻辑
- 覆盖统计依赖 `protocol/protocol_messages.json` 与 `server/server.py` 的 `HANDLERS`
- 不涉及客户端与模拟器
