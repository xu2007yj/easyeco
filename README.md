# EasyECO

> **#嘉立创EDA AI生态热身赛** · AI Agent 赛道参赛项目  
> 嘉立创EDA 受控工程改版（ECO）与闭环验证 Agent —— **确定性 EDA 解析/执行底座 + 受控 Agent 规划与自修复引擎**

---

## 项目简介

硬件工程改版（器件降本替换、主控外设引脚重映射、接口扩展、DFM/BOM 修复）通常需要同步修改原理图、PCB、BOM 三端数据，极易遗漏网络或破坏关键布局与安全约束。

**EasyECO** 严禁让大模型直接输出或修改原始 `.eprj3` 文件内容，而是通过：
1. **确定性底座**：解包并解析 `.eprj3` 文件夹工程建立电路拓扑图（Circuit Topology Graph），将受限 **ECO DSL**（JSON）原子化落盘并做快照回滚；
2. **安全红线门禁**：在写入前拦截电源/地短路、非法修改锁定区域、悬空关键网络与不存在的位号/引脚；
3. **官方 CLI 闭环校验**：调用本机 `lceda-pro` / `easyeda-pro` CLI 进行格式验证（`format validate`）、网表与 ERC/DRC 核对，驱动最多 3 轮自修复；
4. **结构化交付**：输出新版 `.eprj3` 工程、`ECO_REPORT.md`、`eco_diff.json`、`diff_summary.html` 与 `trace.json`。

---

## 目标验收表

| 验收维度 | 目标指标 | 当前状态 |
| :--- | :--- | :--- |
| **M0 环境与 CLI 深度侦察** | 完成本机 CLI 全命令与 `.eprj3` 实测，产出 `CLI_AND_EPRJ3_SPEC.md` 与 `PROPOSAL.md` | ✅ 已完成 |
| **M1 确定性 EDA 底座** | `eprj_io.py` / `topology.py` / `jlc_cli.py` / `safety.py` + 单元测试覆盖率 ≥ 80% | ✅ 已完成（总覆盖率 87%） |
| **M2 多模型网关与 ECO 引擎** | `adapter.py` / `repair.py` / `dsl.py` / `executor.py` / `cli.py`，跑通 Case 1 & Case 2 | 🔄 进行中 |
| **M3 闭环自修复与异常熔断** | `workflow.py`（≤ 3 轮自修复）+ `reporter.py`，跑通 Case 3 & Case 4 | ⏳ 待开发 |
| **M4 多模型厂商兼容性压测** | 同一 Commit 下 12~15 家大模型厂商实测全通过，生成 `BENCHMARK_REPORT.md` | ⏳ 待开发 |
| **M5 交付打磨与合规自检** | 全新环境端到端复现 4 Cases、`submission_audit.py` 全绿、`v1.0.0` Tag | ⏳ 待开发 |

---

## 核心规范与文档

- 最高规范书：[AGENT_SPEC.md](./AGENT_SPEC.md)
- M0 实测规范：[docs/CLI_AND_EPRJ3_SPEC.md](./docs/CLI_AND_EPRJ3_SPEC.md)
- 官方立项申报书：[docs/PROPOSAL.md](./docs/PROPOSAL.md)

---

## 复现环境基线（M0 实测）

- **Python**：3.11+（本机已通过 `uv 0.11.26` 就绪 `Python 3.11.15`）
- **Git**：`git 2.54.0`
- **嘉立创EDA专业版 CLI**：`JLCEDA Pro 4.1.126.e878aa07`（支持 `open`、`session`、`mode`、`invoke`、`doc`、`format validate`、`--mcp`）
