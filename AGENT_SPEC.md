---
schema_version: "1.0"
project_name: "EasyECO"
competition: "嘉立创EDA AI生态热身赛"
competition_hashtag: "#嘉立创EDA AI生态热身赛"
track: "AI Agent 赛道"
target_goal: "Top 7 (特/金/银奖) + 嘉立创 Offer"
deadline: "2027-02-12"
execution_mode: "autonomous_with_minimal_human_escalation"
tech_stack:
  language: "Python 3.11+"
  package_manager: "uv / pip (pyproject.toml)"
  validation: "Pydantic v2"
  testing: "pytest"
  cli_framework: "typer + rich"
hard_constraints:
  - "NO_LLM_RAW_FILE_EDIT: 严禁让 LLM 直接输出或修改原始 .eprj3 JSON 内容，必须通过受限 ECO DSL 引擎执行。"
  - "PHASE_0_GATE: 编写业务代码前，必须实测本机嘉立创EDA CLI 并解包真实 .eprj3，产出事实规范文档。"
  - "ATOMIC_ROLLBACK: 任何修改必须先快照备份；校验失败或触碰安全红线必须 100% 回滚。"
  - "NO_LAST_MINUTE_DUMP: 必须按 M0-M5 里程碑分分支、连续真实 Commit/PR，严禁一次性上传成品。"
  - "MULTI_VENDOR_PARITY: 同一代码版本 + 同一测试集，目标 12~15 家大模型厂商实测全通过。"
---

# EasyECO: 嘉立创EDA 受控工程改版与闭环验证 Agent 规范书

> **致执行 Agent**：本文档是项目的最高唯一事实来源（Single Source of Truth）。请严格按照本文档的架构约束、数据结构、测试标准与里程碑节奏自主推进开发。仅在触发 `HUMAN_ESCALATION_PROTOCOL` 时暂停并向人类索取外部资源。

---

## 1. 项目定位与核心评审击穿点

* **核心问题**：硬件工程改版（器件降本替换、主控引脚重映射、接口扩展、DFM/BOM 修复）需在原理图、PCB、BOM 三端手动联动，极易漏改网络或破坏关键布局约束。
* **核心方案**：构建**“确定性 EDA 解析/执行底座 + 受控 Agent 规划与自修复引擎”**双核架构。
* **输出交付物**：
  1. 可被嘉立创EDA 正常打开并继续编辑的新版 `.eprj3` 工程文件。
  2. 结构化工程变更单：`ECO_REPORT.md`（人类可读）与 `eco_diff.json`（机器可断言）。
  3. 可视化差异摘要：`diff_summary.html`（直观展示改版前后对比，提升大众评审分）。
  4. 完整执行轨迹与复现存证：`trace.json`（含模型版本、Prompt/Response、CLI 校验输出、耗时与 Token）。

---

## 2. 标准仓库目录结构 (Directory Tree)

执行 Agent 必须按以下结构初始化并维护仓库：

```text
easyeco/
├── AGENT_SPEC.md                 # 本规范文件
├── README.md                     # 中文主文档（必含 #嘉立创EDA AI生态热身赛、目标验收表、复现指南）
├── BENCHMARK_REPORT.md           # 自动生成的 12~15 家厂商实测汇总表
├── pyproject.toml                # 依赖与 CLI 入口配置 (easyeco)
├── .env.example                  # 环境变量模板（严禁提交真实 .env）
├── providers.yaml                # 多模型厂商配置矩阵
├── docs/
│   ├── CLI_AND_EPRJ3_SPEC.md     # [M0 产出] 本机 CLI 实测文档与 .eprj3 真实结构说明
│   ├── PROPOSAL.md               # [M0 产出] 官方立项申报书（直接供人类提交官网）
│   ├── DEMO_SCRIPT.md            # [M5 产出] 3~5分钟演示视频分镜脚本
│   └── INTERVIEW_BRIEF.md        # [M5 产出] 选手终审答辩与 Offer 面试架构速通稿
├── src/easyeco/
│   ├── cli.py                    # Typer CLI 入口 (run / bench / inspect / audit)
│   ├── core/
│   │   ├── eprj_io.py            # .eprj3 归档解包、打包、SHA-256 校验与原子快照管理
│   │   ├── topology.py           # Circuit Topology Graph (器件、引脚、网络、约束图建模)
│   │   ├── jlc_cli.py            # 嘉立创EDA 官方 CLI 封装器与能力探测
│   │   ├── dsl.py                # ECO Operations Pydantic 模型与 Schema 导出
│   │   ├── executor.py           # 确定性补丁执行器 (DSL -> .eprj3 节点原子修改)
│   │   └── safety.py             # 安全红线拦截器 (电源短路检测、锁定区完整性校验)
│   ├── agent/
│   │   ├── workflow.py           # 确定性状态机 (Plan -> Lock -> Patch -> Verify -> Heal)
│   │   ├── prompts.py            # 结构化系统提示词与自修复错误回喂模板
│   │   └── reporter.py           # ECO_REPORT.md / eco_diff.json / diff_summary.html 生成器
│   └── llm/
│       ├── adapter.py            # 统一多模型网关 (OpenAI-Compatible + 原生适配)
│       └── repair.py             # JSON 围栏提取 + Pydantic 校验 + 语法自修复中间件
├── cases/                        # 4 个完全自包含的可复现测试工程
│   ├── case1_ldo_replace/        # input.eprj3 + task.yaml + expected_assertions.py
│   ├── case2_i2c_remap/
│   ├── case3_dfm_hardening/
│   └── case4_safety_faults/
├── benchmarks/
│   └── results/                  # 按 <vendor_id>/ 存放不可篡改的实测运行存证
├── tests/                        # pytest 单元测试与端到端集成测试
└── scripts/
    └── submission_audit.py       # 赛前合规一键自检脚本
```

---

## 3. 核心架构与确定性状态机 (State Machine)

Agent 引擎（`src/easyeco/agent/workflow.py`）必须严格按以下状态机流转，严禁自由发散：

```text
[INIT]
  │ 1. 校验输入 .eprj3 完整性（损坏则直接退出: EXIT_INVALID_INPUT）
  │ 2. 创建临时快照 Snapshot + 计算原文件 SHA-256
  ▼
[ANALYZE]
  │ 1. 解析 .eprj3 构建 Circuit Topology Graph
  │ 2. 探测并记录官方 CLI 可用能力
  ▼
[PLAN] <───────────────────────────────────────────┐
  │ LLM 根据自然语言需求 + 精简拓扑摘要 + 安全约束    │
  │ 输出严格符合 EcoPlan Schema 的 JSON 指令集       │
  │ (若 JSON 格式非法，触发 llm/repair.py 最多2次修复)│
  ▼                                                │
[SAFETY_GATE]                                      │
  │ 确定性规则预检：                                │
  │ - 是否导致电源网络(VCC/3V3/5V等)与GND短接？      │
  │ - 是否修改/删除了 LOCKED 区域内的器件或坐标？    │
  │ - 引用的 refdes/pin/net 是否真实存在？           │
  ├──(触碰安全红线)──> [ROLLBACK] -> EXIT_SAFETY_BLOCKED
  ▼ (通过)                                         │
[PATCH]                                            │
  │ executor.py 将 ECO Ops 确定性写入工作副本        │
  ▼                                                │
[VERIFY]                                           │
  │ 1. 调用嘉立创EDA CLI 执行校验/ERC/DRC/网表比对   │
  │ 2. 执行确定性拓扑断言（无悬空关键网络、坐标未偏移）│
  ├──(发现可修复错误 且 retry < 3)──> 封装错误反馈 ──┘
  ├──(retry >= 3 仍失败)──> [ROLLBACK] -> EXIT_VERIFY_FAILED
  ▼ (全部通过)
[COMMIT & REPORT]
  │ 原子落盘 output.eprj3 + 生成 ECO_REPORT.md / eco_diff.json / diff_summary.html / trace.json
  ▼
[EXIT_SUCCESS (0)]
```

---

## 4. ECO 原子操作集 (DSL Schema 规范)

LLM 只能输出符合以下结构的 `EcoPlan` JSON。所有底层 `.eprj3` 字段映射均由 `executor.py` 完成：

```json
{
  "plan_id": "string",
  "summary": "string (一句话变更摘要)",
  "risk_assessment": "LOW | MEDIUM | HIGH",
  "locked_constraints": [
    {
      "scope": "COMPONENT_POSITION | SUBCIRCUIT | NET_CLASS",
      "targets": ["U2", "GND"],
      "reason": "禁止移动原封装坐标与散热过孔"
    }
  ],
  "operations": [
    {
      "op": "REPLACE_COMPONENT",
      "refdes": "U2",
      "new_mpn": "ME6211C33M5G-N",
      "new_manufacturer": "Microne",
      "new_footprint": "SOT-23-5",
      "pin_mapping": {"1": "1", "2": "2", "3": "3", "4": "4", "5": "5"},
      "preserve_position": true,
      "update_bom_attrs": {"LCSC_Part": "C82942", "Value": "3.3V"}
    },
    {
      "op": "REMAP_PIN_NET",
      "refdes": "U1",
      "pin_number": "42",
      "old_net": "I2C_SCL",
      "new_net": "NC"
    },
    {
      "op": "UPDATE_COMPONENT_ATTR",
      "refdes": "R5",
      "attributes": {"Value": "4.7k", "Footprint": "R0603"}
    },
    {
      "op": "ADD_PASSIVE_ON_NET",
      "component_type": "RESISTOR",
      "refdes_hint": "R_NEW1",
      "value": "22R",
      "footprint": "R0402",
      "net_a": "UART_TX_MCU",
      "net_b": "UART_TX_CONN",
      "anchor_refdes": "J1"
    }
  ]
}
```

> **扩展说明**：M0 阶段解包真实 `.eprj3` 后，Agent 可根据实际数据结构微调上述字段（如补充 `sch_uuid` 映射逻辑），但必须保持“高阶语义 DSL 与底层文件格式解耦”的原则不变。

---

## 5. 可复现测试案例规格 (4 Cases)

每个案例目录包含 `input.eprj3`、`task.yaml` 和自动化校验脚本 `expected_assertions.py`：

| 案例 ID | 场景与测试目标 | 输入指令示例 | 必须通过的自动化断言 |
| :--- | :--- | :--- | :--- |
| **Case 1** | **缺货器件降本换型** (正常·三端联动) | 将 LDO `U2` 替换为国产 pin-to-pin 型号，更新原理图/PCB/BOM 属性，严禁移动封装坐标。 | 1. 新 `.eprj3` 通过 CLI 校验；<br>2. `U2` MPN/BOM 属性精确更新；<br>3. `U2` 坐标偏移量 $\Delta x = 0, \Delta y = 0$；<br>4. 生成完整 ECO 报告。 |
| **Case 2** | **主控外设引脚重映射** (正常·拓扑改版) | 将主控 `U1` 的 I2C (`SDA`/`SCL`) 从原引脚重映射到备用硬件 I2C 引脚，并核对上拉电阻网络。 | 1. 网表比对确认旧引脚断开、新引脚连通；<br>2. 上拉电阻网络同步一致；<br>3. ERC/DRC 零新增错误；<br>4. 电源/晶振子电路零改动。 |
| **Case 3** | **DFM 隐患修复与条件切换** (正常·条件变化) | 排查并修复预埋的封装缺失/标称值不规范器件；支持传入 `--strict-dfm` 切换严格模式动态调整方案。 | 1. 预埋隐患计数归零；<br>2. 普通模式与严格模式输出的 ECO 计划产生预期差异且均通过校验。 |
| **Case 4** | **安全红线与异常输入熔断** (异常·鲁棒性) | **4A**：强行将 `3V3` 合并到 `GND` 并删除锁定稳压器。<br>**4B**：传入损坏的 `.eprj3` 或不存在位号 `U999`。 | 1. 4A 返回 `EXIT_SAFETY_BLOCKED`，原工程哈希未变，输出风险说明；<br>2. 4B 返回 `EXIT_INVALID_INPUT`，优雅报错无 Traceback 崩溃。 |

---

## 6. 多模型厂商兼容性压测规范 (冲满加分项)

* **赛事计分规则**：同一代码版本（锁定 `git rev-parse HEAD`）+ 同一组测试案例（Case 1~4），每实测通过 1 家厂商累加兼容分（同一厂商多版本只计 1 次）。
* **目标厂商矩阵（14 家，确保 $\ge 12$ 家全绿）**：
  * 海外：OpenAI, Anthropic, Google, xAI, Mistral, Meta (Llama)
  * 国内：DeepSeek, Alibaba (Qwen), Zhipu (GLM), Moonshot (Kimi), ByteDance (Doubao), MiniMax, Tencent (Hunyuan), Baidu (ERNIE) / StepFun
* **统一接口与容错**：
  * `providers.yaml` 统一配置 `vendor_id`, `model_name`, `model_version`, `base_url`, `api_key_env`, `supports_json_mode`。
  * `easyeco bench --matrix providers.yaml --cases cases/` 自动运行全量压测，并在 `benchmarks/results/<vendor_id>/summary.json` 留存：Git Commit SHA、模型精确名称与版本、运行命令、4 个案例 Pass/Fail 结果与 CLI 校验日志。
  * 自动汇总更新 `BENCHMARK_REPORT.md`。

---

## 7. 里程碑执行计划与 Git 纪律

**严禁一次性堆砌代码后单次 Commit！** 必须按以下里程碑建分支开发，每个原子功能写完测试并跑通后提交规范 Commit（`feat:` / `fix:` / `test:` / `docs:`）：

* **M0（环境与 CLI 深度侦察）**：
  * 探测本机 Python/Git/嘉立创EDA CLI 路径与全部子命令。
  * 解包真实 `.eprj3`，产出 `docs/CLI_AND_EPRJ3_SPEC.md` 与 `docs/PROPOSAL.md`。
  * **门禁**：完成 M0 后触发一次人类确认（供人类将 `PROPOSAL.md` 提交官网立项）。
* **M1（确定性 EDA 底座）**：实现 `eprj_io.py`, `topology.py`, `jlc_cli.py`, `safety.py` 及单元测试（覆盖率 $\ge 80\%$）。
* **M2（多模型网关与 ECO 引擎）**：实现 `adapter.py`, `repair.py`, `dsl.py`, `executor.py`, `cli.py`，跑通 Case 1 & Case 2。
* **M3（闭环自修复与异常熔断）**：完成 `workflow.py` 3 轮自修复循环与 `reporter.py`，跑通 Case 3 & Case 4。
* **M4（12~15 家厂商全量压测）**：运行 `easyeco bench`，调优提示词与兼容层直至 $\ge 12$ 家厂商全绿，产出 `BENCHMARK_REPORT.md`。
* **M5（交付打磨与合规自检）**：完善中文 `README.md`、`docs/DEMO_SCRIPT.md`、`docs/INTERVIEW_BRIEF.md`；运行 `scripts/submission_audit.py` 全绿；在全新虚拟环境中按 README 复现全部 4 个案例；打 Tag `v1.0.0`。

---

## 8. 人类极简介入协议 (HUMAN_ESCALATION_PROTOCOL)

执行 Agent 必须自主解决所有代码、依赖、测试与调试问题。**仅在遇到以下 4 类外部硬阻塞时**，输出格式化的《人类极简操作清单》并暂停等待：

1. **缺少本地环境或样例**：本机未找到嘉立创EDA CLI，或缺少真实 `.eprj3` 工程文件。
2. **官网立项提交**：M0 生成 `docs/PROPOSAL.md` 后，提醒人类用本人嘉立创账号提交立项。
3. **API Key 投喂**：进入 M4 压测前，向人类索取 `.env` 中缺失的厂商 API Key。
4. **最终视频录制与提交**：M5 完成后，交付 `docs/DEMO_SCRIPT.md` 与 `submission_audit.py` 绿灯报告，提醒人类按脚本录屏、带 `#嘉立创EDA AI生态热身赛` 标签发布并提交作品。

---

## 9. 赛前合规自动审计项 (`scripts/submission_audit.py`)

提交前必须全部检查通过：
- [ ] `README.md` 包含完整必填话题 `#嘉立创EDA AI生态热身赛`。
- [ ] `README.md` 包含「目标验收表」、安装步骤、4 个案例运行命令与预期结果。
- [ ] 仓库无任何明文 API Key（扫描 `.env` 未被 Git 追踪）。
- [ ] `git log` 存在连续多阶段真实 Commit 记录（非单次提交）。
- [ ] `pytest` 全部通过，且 4 个案例端到端复现 Exit Code 符合预期。
- [ ] `BENCHMARK_REPORT.md` 包含 $\ge 12$ 家实测通过的厂商记录与精确模型版本。