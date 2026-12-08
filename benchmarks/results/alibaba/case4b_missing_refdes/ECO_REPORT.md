# EasyECO 工程变更报告 (ROLLED_BACK (EXIT_INVALID_INPUT))

- **生成时间 (UTC)**：`2026-12-08T10:21:35.127493+00:00`
- **运行模式**：`strict_dfm=False` | `baseline_cache_hit=True` | `heal_rounds=1`
- **变更指令**：将工程中不存在的器件位号 U999 阻值修改为 10k 并补充 LCSC 料号。
- **源工程 SHA-256**：`0d7163234284086bee97792a19c460bcdf86268ddc0c550174b8004a846d64b3` (源目录零篡改校验: `True`)
- **输出工程 SHA-256**：`N/A (已阻断/回滚)`

## 拦截 / 失败说明

> 输入引用了工程中不存在的器件或引脚：Referenced component 'U999' does not exist in topology。当前工程可用位号：[C1, C2, C3, J1, U2]。请先用 `easyeco inspect` 核对位号后重试。

## 一、模型规划遥测 (LLM Telemetry)

- **模型原厂 (Vendor)**：`alibaba`
- **接入通道 (Gateway)**：`wasu`
- **API 返回模型版本**：`qwen3.8-flash`
- **JSON 修复轮次**：attempts=`1`, repaired=`False`
- **Token 统计**：prompt=`3652`, completion=`754`, total=`4406`, latency=`14361 ms`

## 二、ECO 变更计划与执行明细

- **Plan Summary**：Attempt to update nonexistent designator U999 with 10k value and LCSC part for input validation rejection.
- **Risk Assessment**：`LOW`

| # | 操作类型 (Op) | 目标位号 | 核心参数摘要 |
| :--- | :--- | :--- | :--- |
| 1 | `UPDATE_COMPONENT_ATTR` | `U999` | `{"attributes": {"Value": "10k", "Supplier Part": "C25804"}, "reasoning": "User requested modifying U999 to 10k and adding LCSC part, but U999 is absent from circuit_topology; emit update so deterministic validation can reject invalid designator."}` |

## 三、安全门禁、网络拓扑 Diff 与约束不变性校验

- **Pre-Patch Gate**：`passed=False` (1 violation(s))
- **前后网络拓扑 Diff**：`0` 处网络引脚变更

