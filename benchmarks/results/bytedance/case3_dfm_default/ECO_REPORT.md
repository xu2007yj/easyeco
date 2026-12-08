# EasyECO 工程变更报告 (COMMITTED)

- **生成时间 (UTC)**：`2026-12-08T10:46:21.226357+00:00`
- **运行模式**：`strict_dfm=False` | `baseline_cache_hit=True` | `heal_rounds=1`
- **变更指令**：排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。
- **源工程 SHA-256**：`bd27fc24df400ac993ec5389a18503ca250c98bec62a0a4d0f763965d3df0bd3` (源目录零篡改校验: `True`)
- **输出工程 SHA-256**：`c8696faa3e87280bb1b4c2fd9ae413cf439943fc581ed0894451323f78ad7a59`

## 一、模型规划遥测 (LLM Telemetry)

- **模型原厂 (Vendor)**：`bytedance`
- **接入通道 (Gateway)**：`wasu`
- **API 返回模型版本**：`doubao-seed-2-0-mini-260428`
- **JSON 修复轮次**：attempts=`1`, repaired=`False`
- **Token 统计**：prompt=`4385`, completion=`4340`, total=`8725`, latency=`29407 ms`

## 二、ECO 变更计划与执行明细

- **Plan Summary**：Normalize non-standard component values (R1:4.85k→4.7k, C2:99nF→100nF, R2:10.3k→10k) and complete missing BOM/LCSC attributes, preserve R2's R0201 footprint as strict_dfm=false, lock positions of J1 and U1.
- **Risk Assessment**：`LOW`

| # | 操作类型 (Op) | 目标位号 | 核心参数摘要 |
| :--- | :--- | :--- | :--- |
| 1 | `REPLACE_COMPONENT` | `R1` | `{"attrs": {"Name": "0603WAF4701T5E", "Value": "4.7k", "Manufacturer": "UNI-ROYAL", "Manufacturer Part": "0603WAF4701T5E", "Supplier Part": "C23162", "Supplier": "LCSC", "Add into BOM": "yes"}, "sch_updated": ["Name", "Value", "Add into BOM"], "sch_inserted": ["Manufacturer", "Manufacturer Part", "Supplier Part", "Supplier"], "pcb_updated": ["Add into BOM", "Manufacturer", "Manufacturer Part", "Name", "Supplier", "Supplier Part", "Value"], "footprint_swapped": false}` |
| 2 | `REPLACE_COMPONENT` | `C2` | `{"attrs": {"Name": "CL05B104KO5NNNC", "Value": "100nF", "Manufacturer": "Samsung", "Manufacturer Part": "CL05B104KO5NNNC", "Supplier Part": "C1525", "Supplier": "LCSC", "Add into BOM": "yes"}, "sch_updated": ["Name", "Value", "Add into BOM"], "sch_inserted": ["Manufacturer", "Manufacturer Part", "Supplier Part", "Supplier"], "pcb_updated": ["Add into BOM", "Manufacturer", "Manufacturer Part", "Name", "Supplier", "Supplier Part", "Value"], "footprint_swapped": false}` |
| 3 | `UPDATE_COMPONENT_ATTR` | `R2` | `{"attrs": {"Value": "10k", "Manufacturer": "YAGEO", "Manufacturer Part": "RC0201FR-0710KL", "Supplier Part": "C106225", "Supplier": "LCSC", "Add into BOM": "yes"}, "sch_updated": ["Value", "Add into BOM"], "sch_inserted": ["Manufacturer", "Manufacturer Part", "Supplier Part", "Supplier"], "pcb_updated": ["Add into BOM", "Manufacturer", "Manufacturer Part", "Supplier", "Supplier Part", "Value"], "footprint_swapped": false}` |

## 三、安全门禁、网络拓扑 Diff 与约束不变性校验

- **Pre-Patch Gate**：`passed=True` (0 violation(s))
- **Post-Patch Gate**：`passed=True` (0 violation(s))
- **锁定器件坐标检查 `J1`**：`Δx=0.0, Δy=0.0, Δangle=0.0`
- **锁定器件坐标检查 `U1`**：`Δx=0.0, Δy=0.0, Δangle=0.0`
- **前后网络拓扑 Diff**：`0` 处网络引脚变更

## 四、JLCEDA Pro 官方 CLI 闭环校验

- **总体核验结果 (`passed`)**：`True`
- **Format Validate 错误统计**：严格模式总错误数 = `5` | 上游已知基线错误数 = `5` | 本次改版新增错误数 = `0`

| 容器文件 | 严格模式 (ok / err / warn) | 有效/宽容模式 (ok / err / warn) | 说明 |
| :--- | :--- | :--- | :--- |
| `P1.esch2` | `ok=True, err=0, warn=1` | `ok=True, err=0, warn=1` | 无新增错误 |
| `PCB1.epcb2` | `ok=False, err=5, warn=0` | `ok=True, err=0, warn=5` | 上游 JLCEDA Pro 4.1.126 .epcb2 缺省字段差异（--lenient 降级为 warning） |
| `Schematic1.ecfg` | `ok=True, err=0, warn=0` | `ok=True, err=0, warn=0` | 无新增错误 |

- **SCH_Drc**：`passed=True` (`fatal=0, errors=0, warnings=2`)
  - `[warn] ATTRMATCHCODE`（涉及 `6` 处）：`J1($1I2), U1($1I3), C1($1I4), C2($1I5), R1($1I6), R2($1I7)`
  - `[warn] CHECKFLOATPIN`（涉及 `1` 处）：`U1.4`
  - **SCH_Drc 前后增量对比 (Baseline vs Delta)**：基线 `fatal=0, errors=0, warnings=2` → 改版后 `fatal=0, errors=0, warnings=2` | 基线保留=`4`, 改版消除=`0`, 改版新增=`3`
    - 基线保留：`[warn] ATTRMATCHCODE:C1($1I4)`, `[warn] ATTRMATCHCODE:J1($1I2)`, `[warn] ATTRMATCHCODE:U1($1I3)`, `[warn] CHECKFLOATPIN:U1.4`
    - 改版新增：`[warn] ATTRMATCHCODE:C2($1I5)`, `[warn] ATTRMATCHCODE:R1($1I6)`, `[warn] ATTRMATCHCODE:R2($1I7)`
- **PCB_Drc**：`passed=True` (`errors=0, warnings=0`)
  - **PCB_Drc 前后增量对比 (Baseline vs Delta)**：基线 `fatal=0, errors=0, warnings=0` → 改版后 `fatal=0, errors=0, warnings=0` | 基线保留=`0`, 改版消除=`0`, 改版新增=`0`

### 官方 CLI 网表交叉核验 (SCH_NETLIST ↔ PCB_NETLIST)

- **交叉比对结论**：共比对 `5` 条网络 | 一致=`5` | 差异(`mismatch_count`) = `0` | `100% 一致 (SCH_NETLIST == PCB_NETLIST)`

| 网络 (Net) | SCH_NETLIST 节点 | PCB_NETLIST 节点 | 状态 |
|---|---|---|---|
| `3V3` | `C2.1, R1.2, R2.2, U1.5` | `C2.1, R1.2, R2.2, U1.5` | 一致 (`4` 节点) |
| `GND` | `C1.2, C2.2, J1.2, U1.2` | `C1.2, C2.2, J1.2, U1.2` | 一致 (`4` 节点) |
| `UART_RX` | `J1.4, R2.1` | `J1.4, R2.1` | 一致 (`2` 节点) |
| `UART_TX` | `J1.3, R1.1` | `J1.3, R1.1` | 一致 (`2` 节点) |
| `VIN` | `C1.1, J1.1, U1.1, U1.3` | `C1.1, J1.1, U1.1, U1.3` | 一致 (`4` 节点) |

## 五、官方 BOM 导出抽样核验

- **SCH BOM 行数**：`6`（总位号 Quantity 合计 = `6`） | **PCB BOM 行数**：`6`（总位号 Quantity 合计 = `6`）

| Designator | Qty | Comment | Value | Manufacturer | Manufacturer Part | Supplier Part |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| C1 | 1 | CAP_10uF_0603 | 10uF | Samsung | CL10A106KP8NNNC | C19702 |
| C2 | 1 | CL05B104KO5NNNC | 100nF | Samsung | CL05B104KO5NNNC | C1525 |
| J1 | 1 | B4B-XH-A | UART_HDR_4P | JST | B4B-XH-A | C158000 |
| R1 | 1 | 0603WAF4701T5E | 4.7k | UNI-ROYAL | 0603WAF4701T5E | C23162 |
| R2 | 1 | RES_10.3k_0201 | 10k | YAGEO | RC0201FR-0710KL | C106225 |
| U1 | 1 | ME6211C33M5G-N | 3.3V/500mA | Microne | ME6211C33M5G-N | C82942 |

