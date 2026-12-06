# EasyECO 项目立项申报书（#嘉立创EDA AI生态热身赛）

> **申报赛道**：AI Agent 赛道  
> **项目名称**：EasyECO —— 嘉立创EDA 受控工程改版（ECO）与闭环验证 Agent  
> **项目仓库**：https://github.com/xu2007yj/easyeco  
> **当前阶段**：M0（环境与 CLI 深度侦察完成，待官网立项提交确认）

---

## 1. 痛点与立项背景

在真实电子产品开发和竞赛迭代中，工程师面对的绝大多数并非“从零画一张全新空板”，而是高频、刚性的 **工程改版（Engineering Change Order, ECO）**：

1. **缺货/降本器件替换**：将某颗 LDO、运放或连接器替换为 pin-to-pin 替代料，需同步修改原理图器件属性、BOM/LCSC 料号、PCB 封装/属性，同时严格锁定原器件坐标与散热过孔不被破坏。
2. **主控引脚重映射与接口扩展**：将 I²C、UART 或 PWM 信号从冲突引脚改接到备用外设引脚，需同步更新网络、核对上拉/限流无源器件，并保证电源与时钟子电路零误动。
3. **DFM / BOM 规范化修复**：排查缺失封装、非标标称值、未标注料号，并支持按普通/严格制程规则动态切换修复方案。
4. **安全红线风险**：如果让大模型直接改写底层 EDA 文件或无约束调用编辑器接口，极易造成电源与地短接、移动锁定结构件、破坏多文档一致性，甚至输出损坏的不可打开工程。

---

## 2. 核心技术方案

**EasyECO** 采用 **“确定性 EDA 解析/执行底座 + 受控 Agent 规划与闭环自修复引擎”** 双核架构：

1. **零原始文件直改（No Raw LLM File Editing）**
   - 严禁 LLM 直接输出或改写 `.eprj3` / `.esch2` / `.epcb2` 文本；LLM 仅生成严格符合 `EcoPlan` Pydantic v2 Schema 的受限高阶原子指令（`REPLACE_COMPONENT`、`REMAP_PIN_NET`、`UPDATE_COMPONENT_ATTR`、`ADD_PASSIVE_ON_NET`）。
2. **确定性解析、原子快照与安全红线拦截**
   - `eprj_io.py` 对 `.eprj3` 文件夹工程做全量快照与目录级 SHA-256 校验，任何异常 100% 原子回滚。
   - `topology.py` 解析索引、原理图 `.esch2`、PCB `.epcb2` 构建统一 **Circuit Topology Graph**（器件、引脚、网络、坐标与锁定约束）。
   - `safety.py` 在执行补丁前进行确定性预检：拦截电源/地短接、锁定器件/区域位移、非法位号或悬空关键网络。
3. **官方 CLI 闭环校验与 3 轮自修复**
   - 调用本机 `lceda-pro` CLI 执行格式校验（`format validate`）、无界面打开工程导出真实网表与运行 `SCH_Drc` / `PCB_Drc` 校验；若发现可修复问题，将结构化诊断反馈回喂 LLM 触发最多 3 轮自修复（Plan → Safety Gate → Patch → Verify → Heal）。
4. **可审计交付物与多厂商兼容压测**
   - 每次改版交付：可直接在嘉立创EDA专业版打开的新版 `.eprj3`、`ECO_REPORT.md`、`eco_diff.json`、`diff_summary.html` 以及完整运行存证 `trace.json`。
   - 基于同一代码版本与 4 个自包含测试案例（缺货替换、引脚重映射、DFM 修复、安全红线与坏输入熔断），对 12~15 家主流国内外大模型厂商做统一兼容性压测并公开存证。

---

## 3. 预期成果与测试验证设计

| 案例 | 测试场景 | 核心验收断言 |
| :--- | :--- | :--- |
| **Case 1** | 缺货 LDO 降本替换 | 原理图/PCB/BOM 属性三端同步更新，坐标偏移 $\Delta x = 0, \Delta y = 0$，通过 CLI 校验 |
| **Case 2** | 主控 I²C 引脚重映射 | 网表对比确认旧引脚断开、新引脚连通、上拉一致，电源/晶振零改动，ERC/DRC 无新增错误 |
| **Case 3** | DFM 隐患修复与 `--strict-dfm` 切换 | 预埋封装/标称值缺陷归零，普通与严格模式产出差异化合法方案 |
| **Case 4** | 安全红线与异常输入熔断 | 4A 强行短接 `3V3` 与 `GND` 返回 `EXIT_SAFETY_BLOCKED` 且原哈希不变；4B 坏输入返回 `EXIT_INVALID_INPUT` 无崩溃 |

---

## 4. 里程碑规划（M0 ~ M5）

- **M0（已完成，待立项确认）**：本机 `JLCEDA Pro 4.1.126` CLI 与真实 `.eprj3` 结构侦察实测，产出 `docs/CLI_AND_EPRJ3_SPEC.md` 与本立项书。
- **M1**：确定性 EDA 底座（`eprj_io.py`、`topology.py`、`jlc_cli.py`、`safety.py` + ≥ 80% 单元测试）。
- **M2**：多模型适配网关、JSON 修复中间件与 ECO DSL 执行器，跑通 Case 1 & Case 2。
- **M3**：3 轮闭环自修复状态机与可视化报告生成器（`diff_summary.html`），跑通 Case 3 & Case 4。
- **M4**：12~15 家大模型厂商统一矩阵压测，产出 `BENCHMARK_REPORT.md` 与各厂商结果存证。
- **M5**：完善复现 README、录制演示脚本 `DEMO_SCRIPT.md`、答辩简报 `INTERVIEW_BRIEF.md` 与 `submission_audit.py` 一键合规审计，打标 `v1.0.0`。

---

## 5. M0 环境实测结论摘录

已完成本机环境前置确认（详见 [CLI_AND_EPRJ3_SPEC.md](./CLI_AND_EPRJ3_SPEC.md)）：
- `uv 0.11.26` + `Python 3.11.15` + `git 2.54.0` 就绪；
- `JLCEDA Pro 4.1.126.e878aa07` CLI 实测通过：`doctor` 连通、`open --headless true` 隔离会话、`format validate`、网表导出与 `SCH_Drc` / `PCB_Drc` 检查均已跑通；
- 已实测拆解真实 `.eprj3` 文件夹工程规范，明确多文档流、`COMPONENT`/`ATTR`/`PAD_NET` 耦合与坐标比例约定。
