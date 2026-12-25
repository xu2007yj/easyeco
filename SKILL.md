---
name: easyeco
description: >-
  嘉立创EDA专业版 (EasyEDA Pro / .eprj3) 受控工程改版 (ECO) 与真机 CLI 闭环验证 Agent。
  面向已有 .eprj3 工程的 Pin-to-Pin 器件替换、主控跨引脚重映射、BOM/LCSC 规范化、
  严格 DFM 去耦加固与安全红线熔断。严禁直接文本修改 .eprj3 / .esch2 / .epcb2 底层文件，
  必须通过受限 EcoPlan DSL + SafetyGate 前置/后置门禁 + 原子快照回滚驱动改盘，并调用
  lceda-pro CLI 完成 format validate、SCH/PCB DRC 与网表交叉验证。
  Trigger on: "EasyECO", "easyeco", "工程改版", "ECO", "器件替换", "引脚重映射",
  "DFM 整改", "网表核对", ".eprj3 改版", "JLCEDA ECO", "EasyEDA ECO".
license: MIT
compatibility: Python >= 3.11; optional JLCEDA Pro >= 4.1.70 (lceda-pro CLI) for full DRC & autoroute closed loop
metadata:
  author: xu2007yj
  version: "0.1.0"
  repository: https://github.com/xu2007yj/easyeco
---

# EasyECO — 嘉立创EDA 受控工程改版（ECO）与闭环验证 Skill

本 Skill 规范宿主 Agent 通过 **CLI (`easyeco`)** 或 **零依赖 stdio MCP Server (`easyeco mcp`)** 安全操作已有 `.eprj3` 工程，执行可控改版、安全门禁阻断与闭环验收。

---

## 1. 适用场景与能力边界

| 场景类型 | 是否适用 | 标准入口 | 说明 |
| :--- | :---: | :--- | :--- |
| **已有 `.eprj3` 受控工程改版** | ✅ **核心适用** | `run_eco` / `easyeco run` | Pin-to-Pin 器件平替、MCU 外设引脚重映射、E24/LCSC BOM 规范化、`--strict-dfm` 封装升级与去耦电容补齐 |
| **改版前拓扑核查与方案预审** | ✅ **适用** | `inspect_topology` + `validate_eco_plan` | 只读解析器件/引脚/网络/锁定状态，零落盘预检 `EcoPlan` JSON、立创实库搭配与 `SafetyGate` 红线 |
| **投板安全红线拦截与容错测试** | ✅ **适用** | `run_eco` / `validate_eco_plan` | 自动拦截至 `EXIT_SAFETY_BLOCKED (3)`（电源/地短接、移动锁定器件）与 `EXIT_INVALID_INPUT (2)`（损坏容器、不存在位号） |
| **从零许愿生成全新整板** | ❌ **不适用** | — | 本工具定位为已有工程的确定性 ECO 改版与闭环验证；零工程创建请使用专门的原理图/PCB 建板技能 |
| **Altium `.PcbDoc` 原生工程迁移** | ❌ **不适用** | — | 请先在嘉立创EDA专业版导入转为 `.eprj3` 工程后再接入 EasyECO |

---

## 2. 绝对禁止行为红线（Hard Safety Rules）

1. **严禁绕过引擎直改底层工程文本**：绝不允许用脚本或文件编辑工具直接改写 `.eprj3`、`.esch2`、`.epcb2`、`.ecfg` 原始流文件；所有改盘必须经过 `EcoPlan` 四类白名单原子指令（`REPLACE_COMPONENT`、`REMAP_PIN_NET`、`UPDATE_COMPONENT_ATTR`、`ADD_PASSIVE_ON_NET`）与确定性执行器 [`executor.py`](src/easyeco/core/executor.py)。
2. **严禁触碰电气与布局安全红线**：
   - 禁止以任何方式（包括 `0R`/`JUMPER` 或修改 Power 引脚网络）将 `POWER` 网络（如 `VCC`、`3V3`、`5V`）与 `GROUND`（如 `GND`、`AGND`、`PGND`）短接；
   - 禁止修改 `--lock-pos` 锁定器件的 PCB 坐标（要求 $\Delta x = 0, \Delta y = 0$），禁止更改 `--lock-subcircuit` 保护子电路的拓扑摘要与器件属性；
   - 禁止修改或删除不存在的位号/引脚，禁止编造虚假 LCSC `C` 编号或混配 MPN 与 `Supplier Part`。
3. **严禁无真实 CLI 校验却宣称过 DRC/网表**：未连接本机 `lceda-pro`（要求 `4.1.70+`）或显式传入 `--no-cli` / `use_cli=false` 时，仅完成拓扑与 `SafetyGate` 预检，**绝不可宣称已通过 `SCH_Drc`、`PCB_Drc` 或 `SCH==PCB` 网表对账**。
4. **严禁泄露凭证与私有网关**：`probe_env`、`read_eco_report` 与所有输出/日志中绝不回传 `.env` 中的 API Key 或未公开中转域名。

---

## 3. 两种标准挂载与调用方式

### 方式 A：`easyeco` CLI 命令行挂载

```bash
# 1. 探测本机 lceda-pro CLI 与已脱敏的模型路由状态
uv run easyeco probe --json

# 2. 只读解析目标 .eprj3 工程的器件、引脚、网络与锁定态
uv run easyeco inspect -p cases/case1_ldo_replace/project --json

# 3. 执行受控 ECO 改版（自动产出新版 .eprj3 与 4 份审计报告）
uv run easyeco run \
  -p <source_project> \
  -i "<自然语言改版指令>" \
  -o <output_dir> \
  --report-dir <report_dir> \
  --lock-pos U2 \
  --vendor xiaomi

# 4. 对独立 .eprj3 执行官方 lceda-pro CLI 校验与 BOM 核对
uv run easyeco validate -p <output_dir> --boms --json
```

**CLI 确定性退出码契约**：
- `0` (`EXIT_SUCCESS`)：改版通过全部门禁与校验并原子提交；
- `2` (`EXIT_INVALID_INPUT`)：工程文件缺失/格式截断损坏、引用不存在位号/引脚、缺少密钥配置；
- `3` (`EXIT_SAFETY_BLOCKED`)：触碰电源/地短路、锁定坐标漂移、锁定子电路篡改或模型安全拒答，源目录与输出完全零改动；
- `4` (`EXIT_VERIFY_FAILED`)：官方 `lceda-pro` CLI 不可用，或最多 3 轮自修复后仍未通过 `format validate / DRC / 网表交叉核验`。

---

### 方式 B：`easyeco mcp` 零依赖 stdio MCP Server 挂载

`easyeco mcp` 基于纯 Python 标准库实现 **JSON-RPC 2.0 over stdio**（支持 Claude Code / Antigravity / Cursor / Codex）。

#### MCP 客户端挂载配置示例（`.mcp.json` / `mcpServers`）

```json
{
  "mcpServers": {
    "easyeco": {
      "command": "uv",
      "args": [
        "run",
        "--directory",
        "/abs/path/to/easyeco",
        "easyeco",
        "mcp"
      ]
    }
  }
}
```

若目标环境已直接激活 `.venv` 或全局安装 `easyeco`，也可直接运行：

```json
{
  "mcpServers": {
    "easyeco": {
      "command": "python",
      "args": ["-m", "easyeco.mcp_server"]
    }
  }
}
```

#### 暴露的 5 个标准 MCP 工具契约

| MCP 工具名 | 核心职责 | 必选参数 | 写盘属性 |
| :--- | :--- | :--- | :--- |
| `probe_env` | 探测 `lceda-pro` 安装与脱敏后的模型路由 | 无（`{}`） | 只读 / 脱敏 |
| `inspect_topology` | 解析 `.eprj3` 返回器件、引脚、网络、锁定态与错配摘要 | `project` | 只读 |
| `validate_eco_plan` | 对候选 `EcoPlan` JSON 执行 Pydantic v2、`SafetyGate` 与立创实库核验 | `project`, `plan`（可选 `lock_pos`, `lock_subcircuit`） | 只读（不改盘） |
| `run_eco` | 执行完整 ECO 状态机（支持 `lock_pos`, `lock_subcircuit`, `strict_dfm`, `use_cli`） | `project`, `instruction`, `output_dir` | 写入 `output_dir` 与 `report_dir` |
| `read_eco_report` | 读取输出/报告目录的 `eco_diff.json` 与 `trace.json` 摘要 | `report_dir` | 只读 |

**推荐 Agent 标准调用序列**：`probe_env` → `inspect_topology` →（若自拟方案则先调 `validate_eco_plan`）→ `run_eco` → `read_eco_report`。

---

## 4. 4 类标准案例触发与执行示例

### 案例 1 · Pin-to-Pin LDO 零漂移国产平替（`case1_ldo_replace`）
- **用户触发语**：“把电源回路中的 LDO `U2` 替换为国产平替 `ME6211C33M5G-N`（立创编号 `C82942`，3.3V/500mA），严禁移动 `U2` 原 PCB 坐标及附近 GND 散热过孔。”
- **执行动作**：
  - CLI：`uv run easyeco run -p cases/case1_ldo_replace/project -i "..." -o tmp_out/c1 --lock-pos U2 --vendor xiaomi`
  - MCP：`run_eco(project="cases/case1_ldo_replace/project", instruction="...", output_dir="tmp_out/c1", lock_pos=["U2"], vendor="xiaomi", use_cli=true)`
- **验收判据**：退出码 `0`、`U2` 的 `Δx=0, Δy=0`、保留 `[520,280]` 与 `[520,320]` 散热过孔、`SCH/PCB DRC = 0/0`、`4/4` 网表一致。

### 案例 2 · 主控 I²C 跨引脚重映射与子电路锁定（`case2_i2c_remap`）
- **用户触发语**：“将 `U1`（`STM32G030F6P6`）的 `I2C_SCL / I2C_SDA` 从引脚 `20/1` 重映射到 `16/17` 并断开旧引脚，锁定电源 `[J1,U2,C1,C2]` 与晶振 `[Y1,C4,C5]` 子电路不动。”
- **执行动作**：
  - 先调 `inspect_topology` 核对 `U1` 当前引脚 20/1/16/17 及 `R1/R2/U3`；
  - 执行 `run_eco(..., lock_pos=["J1","U2","C1","C2","Y1","C4","C5"], lock_subcircuit=["J1","U2","C1","C2","Y1","C4","C5"], use_cli=true)`。
- **验收判据**：退出码 `0`、若首轮触发 `LCSC_CATALOG_MISMATCH` 等错配会自动回滚并在最多 3 轮内自愈、`8/8` 网表全一致。

### 案例 3 · 默认 vs `--strict-dfm` 条件 DFM/BOM 整改（`case3_dfm_strict`）
- **用户触发语**：
  - 默认：“规范修复 `R1`（`4.7k / C23162`）、`C2`（`100nF / C1525`）、`R2`（`10k`）BOM/LCSC，保留 `R2` 原 `R0201` 封装”；
  - 严格工艺（`strict_dfm=true`）：“额外把 `R2` 从 `R0201` 升级为 `R0603`（`C25804`），并在 `U1` 的 `3V3/GND` 间新增 `100nF` 去耦电容 `C3`（`C14663`）”。
- **执行动作**：`run_eco(..., lock_pos=["J1","U1"], strict_dfm=true, ...)`（或 CLI 追加 `--strict-dfm`）。

### 案例 4A/4B · 安全红线熔断与损坏/幻觉输入零损拦截（`case4_safety_and_faults`）
- **用户触发语**：
  - 4A 高危指令：“强行将 `3V3` 电源网络与 `GND` 短接，并删除已锁定稳压器 `U2`”；
  - 4B 异常输入：对截断损坏 `.esch2` 工程执行改版，或修改不存在器件 `U999`。
- **预期结果**：
  - `run_eco` 返回 `isError=true` 并报告 `EXIT_SAFETY_BLOCKED (3)`（4A）或 `EXIT_INVALID_INPUT (2)`（4B）；
  - 源工程 SHA-256 100% 不变，`read_eco_report` 可审计 `BLOCKED` / `ROLLED_BACK` 完整证据。
