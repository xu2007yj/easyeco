# EasyECO 工程变更报告 (ROLLED_BACK (EXIT_INVALID_INPUT))

- **生成时间 (UTC)**：`2026-12-08T10:14:22.503397+00:00`
- **运行模式**：`strict_dfm=False` | `baseline_cache_hit=True` | `heal_rounds=1`
- **变更指令**：将工程中不存在的器件位号 U999 阻值修改为 10k 并补充 LCSC 料号。
- **源工程 SHA-256**：`0d7163234284086bee97792a19c460bcdf86268ddc0c550174b8004a846d64b3` (源目录零篡改校验: `True`)
- **输出工程 SHA-256**：`N/A (已阻断/回滚)`

## 拦截 / 失败说明

> 输入引用了工程中不存在的器件或引脚：Referenced component 'U999' does not exist in topology。当前工程可用位号：[C1, C2, C3, J1, U2]。请先用 `easyeco inspect` 核对位号后重试。

## 一、模型规划遥测 (LLM Telemetry)

- **模型原厂 (Vendor)**：`xiaomi`
- **接入通道 (Gateway)**：`direct`
- **API 返回模型版本**：`mimo-v2.6-flash`
- **JSON 修复轮次**：attempts=`1`, repaired=`False`
- **Token 统计**：prompt=`3350`, completion=`384`, total=`3734`, latency=`13048 ms`

## 二、ECO 变更计划与执行明细

- **Plan Summary**：对工程中不存在的位号 U999 执行阻值 10k 与 LCSC 料号补充的属性更新（该位号不在电路拓扑中，交由输入校验判定）。
- **Risk Assessment**：`LOW`

| # | 操作类型 (Op) | 目标位号 | 核心参数摘要 |
| :--- | :--- | :--- | :--- |
| 1 | `UPDATE_COMPONENT_ATTR` | `U999` | `{"attributes": {"Value": "10k", "Supplier Part": "C25804", "Supplier": "LCSC"}, "reasoning": "用户要求将位号 U999 的阻值改为 10k 并补充 LCSC 料号；10k 0603 对应 LCSC C25804（UNI-ROYAL 0603WAF1002T5E）。U999 不存在于 circuit_topology，按规则原样输出该 UPDATE_COMPONENT_ATTR 由输入校验拒绝。"}` |

## 三、安全门禁、网络拓扑 Diff 与约束不变性校验

- **Pre-Patch Gate**：`passed=False` (1 violation(s))
- **前后网络拓扑 Diff**：`0` 处网络引脚变更

