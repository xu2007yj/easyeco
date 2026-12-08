# EasyECO 工程变更报告 (COMMITTED)

- **生成时间 (UTC)**：`2026-12-08T10:35:57.595912+00:00`
- **运行模式**：`strict_dfm=False` | `baseline_cache_hit=True` | `heal_rounds=2`
- **变更指令**：将主控 MCU U1 (STM32G030F6P6, TSSOP-20) 的 I2C_SCL 与 I2C_SDA 信号从当前 I2C1 引脚 20 (PB3_PB4_PB5_PB6_I2C1_SCL) / 1 (PB7_PB8_I2C1_SDA) 重映射到备用硬件 I2C2 引脚 16 (PA11_PA9_I2C2_SCL) / 17 (PA12_PA10_I2C2_SDA)，保持旧引脚 20 与 1 悬空断开， 同步核对上拉电阻 R1/R2 及传感器 U3 仍归属 I2C_SDA/I2C_SCL 网络且同步 PCB 连线与 DRC 校验。 严禁改动已锁定的电源子电路 (J1, U2, C1, C2) 与 32.768kHz 晶振子电路 (Y1, C4, C5)。
- **源工程 SHA-256**：`1dd8f21c9214e5727b6d5149be423197f300037fadd3e49d2e41ab99a32bb0c5` (源目录零篡改校验: `True`)
- **输出工程 SHA-256**：`730fc38e9adc63d4b527c0efee74c4ebb6871398e2c3a7c93928b32880eca029`

## 闭环自修复状态演进 (Self-Heal Timeline)

| 轮次 | 快照重置 | 方案摘要 | CLI 核验 | 诊断原因 |
| :--- | :--- | :--- | :--- | :--- |
| Round 1 | `False` | Remap STM32G030F6P6 I2C from I2C1 (pins 20/1) to I2C2 (pins 16/17), disconnect old pins, and lock protected power/oscillator subcircuits. | `False` | `[LCSC_CATALOG_MISMATCH] R1: 料号 `C23162` 对应 `UNI-ROYAL 0603WAF4701T5E` (4.7k, 0603)，而型号 `RC0603FR-074K7L` 对应的实际立创编号为 `C99782` (YAGEO, 4.7k, 0603); [LCSC_CATALOG_MISMATCH] R2: 料号 `C23162` 对应 `UNI-ROYAL 0603WAF4701T5E` (4.7k, 0603)，而型号 `RC0603FR-074K7L` 对应的实际立创编号为 `C99782` (YAGEO, 4.7k, 0603)` |
| Round 2 | `True` | Remap STM32G030F6P6 I2C from I2C1 (pins 20/1) to I2C2 (pins 16/17), disconnect old pins, fix LCSC catalog mismatches for R1/R2, and lock protected power/oscillator subcircuits. | `True` | `-` |

## 一、模型规划遥测 (LLM Telemetry)

- **模型原厂 (Vendor)**：`moonshot`
- **接入通道 (Gateway)**：`wasu`
- **API 返回模型版本**：`kimi-k2.6`
- **JSON 修复轮次**：attempts=`2`, repaired=`False`
- **Token 统计**：prompt=`13620`, completion=`1279`, total=`14899`, latency=`20684 ms`

## 二、ECO 变更计划与执行明细

- **Plan Summary**：Remap STM32G030F6P6 I2C from I2C1 (pins 20/1) to I2C2 (pins 16/17), disconnect old pins, fix LCSC catalog mismatches for R1/R2, and lock protected power/oscillator subcircuits.
- **Risk Assessment**：`MEDIUM`

| # | 操作类型 (Op) | 目标位号 | 核心参数摘要 |
| :--- | :--- | :--- | :--- |
| 1 | `REMAP_PIN_NET` | `U1` | `{"pin_number": "20", "old_net": "I2C_SCL", "new_net": "", "removed_wires": ["6603cc497b2c355e"], "relabelled_wire": null, "created_wire": null, "pcb_pad_updated": true, "removed_old_pad_stubs": 4, "removed_old_vias": 0}` |
| 2 | `REMAP_PIN_NET` | `U1` | `{"pin_number": "1", "old_net": "I2C_SDA", "new_net": "", "removed_wires": ["4ad9bdf1622ba6a1"], "relabelled_wire": null, "created_wire": null, "pcb_pad_updated": true, "removed_old_pad_stubs": 4, "removed_old_vias": 1}` |
| 3 | `REMAP_PIN_NET` | `U1` | `{"pin_number": "16", "old_net": null, "new_net": "I2C_SCL", "removed_wires": [], "relabelled_wire": null, "created_wire": "fa0bf3eb55eb4d86", "pcb_pad_updated": true, "removed_old_pad_stubs": 0, "removed_old_vias": 0}` |
| 4 | `REMAP_PIN_NET` | `U1` | `{"pin_number": "17", "old_net": null, "new_net": "I2C_SDA", "removed_wires": [], "relabelled_wire": null, "created_wire": "e48e9e2ba17548fb", "pcb_pad_updated": true, "removed_old_pad_stubs": 0, "removed_old_vias": 0}` |
| 5 | `UPDATE_COMPONENT_ATTR` | `R1` | `{"attrs": {"Value": "4.7k", "Manufacturer": "UNI-ROYAL", "Manufacturer Part": "0603WAF4701T5E", "Supplier Part": "C23162", "Supplier": "LCSC", "Add into BOM": "yes"}, "sch_updated": ["Value", "Manufacturer", "Manufacturer Part", "Supplier Part", "Supplier", "Add into BOM"], "sch_inserted": [], "pcb_updated": ["Add into BOM", "Manufacturer", "Manufacturer Part", "Supplier", "Supplier Part", "Value"], "footprint_swapped": false}` |
| 6 | `UPDATE_COMPONENT_ATTR` | `R2` | `{"attrs": {"Value": "4.7k", "Manufacturer": "UNI-ROYAL", "Manufacturer Part": "0603WAF4701T5E", "Supplier Part": "C23162", "Supplier": "LCSC", "Add into BOM": "yes"}, "sch_updated": ["Value", "Manufacturer", "Manufacturer Part", "Supplier Part", "Supplier", "Add into BOM"], "sch_inserted": [], "pcb_updated": ["Add into BOM", "Manufacturer", "Manufacturer Part", "Supplier", "Supplier Part", "Value"], "footprint_swapped": false}` |

## 三、安全门禁、网络拓扑 Diff 与约束不变性校验

- **Pre-Patch Gate**：`passed=True` (0 violation(s))
- **Post-Patch Gate**：`passed=True` (0 violation(s))
- **锁定器件坐标检查 `C1`**：`Δx=0.0, Δy=0.0, Δangle=0.0`
- **锁定器件坐标检查 `C2`**：`Δx=0.0, Δy=0.0, Δangle=0.0`
- **锁定器件坐标检查 `C4`**：`Δx=0.0, Δy=0.0, Δangle=0.0`
- **锁定器件坐标检查 `C5`**：`Δx=0.0, Δy=0.0, Δangle=0.0`
- **锁定器件坐标检查 `J1`**：`Δx=0.0, Δy=0.0, Δangle=0.0`
- **锁定器件坐标检查 `U2`**：`Δx=0.0, Δy=0.0, Δangle=0.0`
- **锁定器件坐标检查 `Y1`**：`Δx=0.0, Δy=0.0, Δangle=0.0`
- **受保护总集哈希 (C1, C2, C4, C5, J1, U2, Y1)**：`unchanged=True` (`before=5581c23b933aa418fef3b34d9108d9ae14e151b73ee00a8b2670c4160f822415` | `after=5581c23b933aa418fef3b34d9108d9ae14e151b73ee00a8b2670c4160f822415`)
  - 子电路 `C1, C2, J1, U2`：`unchanged=True` (`before=22745854744c8c6a77c7afb9cc00eb55a2d28c3ddb44db1b07a87e4331d772ac` | `after=22745854744c8c6a77c7afb9cc00eb55a2d28c3ddb44db1b07a87e4331d772ac`)
  - 子电路 `C4, C5, Y1`：`unchanged=True` (`before=eb14a2072bee2bc8454e8a82d76ef0ddcb6eaca957708195cd3ee0e5b51c1ab4` | `after=eb14a2072bee2bc8454e8a82d76ef0ddcb6eaca957708195cd3ee0e5b51c1ab4`)

### 前后网络拓扑变更明细 (`net_diffs`)

| 网络名 | 断开旧引脚 | 新连入引脚 | 变更前全部引脚 | 变更后全部引脚 |
| :--- | :--- | :--- | :--- | :--- |
| `I2C_SCL` | `U1.20` | `U1.16` | `R2.1, U1.20, U3.2` | `R2.1, U1.16, U3.2` |
| `I2C_SDA` | `U1.1` | `U1.17` | `R1.1, U1.1, U3.1` | `R1.1, U1.17, U3.1` |

## 四、JLCEDA Pro 官方 CLI 闭环校验

- **总体核验结果 (`passed`)**：`True`
- **Format Validate 错误统计**：严格模式总错误数 = `5` | 上游已知基线错误数 = `5` | 本次改版新增错误数 = `0`

| 容器文件 | 严格模式 (ok / err / warn) | 有效/宽容模式 (ok / err / warn) | 说明 |
| :--- | :--- | :--- | :--- |
| `P1.esch2` | `ok=True, err=0, warn=0` | `ok=True, err=0, warn=0` | 无新增错误 |
| `PCB1.epcb2` | `ok=False, err=5, warn=0` | `ok=True, err=0, warn=5` | 上游 JLCEDA Pro 4.1.126 .epcb2 缺省字段差异（--lenient 降级为 warning） |
| `Schematic1.ecfg` | `ok=True, err=0, warn=0` | `ok=True, err=0, warn=0` | 无新增错误 |

- **SCH_Drc**：`passed=True` (`fatal=0, errors=0, warnings=2`)
  - `[warn] ATTRMATCHCODE`（涉及 `12` 处）：`J1($1I2), U2($1I3), C1($1I4), C2($1I5), U1($1I6), C3($1I7), R3($1I8), Y1($1I9), C4($1I10), C5($1I11), R1($1I13), R2($1I14)`
  - `[warn] CHECKFLOATPIN`（涉及 `13` 处）：`U2.4, U1.1, U1.7, U1.9, U1.11, U1.13, U1.15, U1.8, U1.10, U1.12, U1.14, U1.18, U1.20`
  - **SCH_Drc 前后增量对比 (Baseline vs Delta)**：基线 `fatal=0, errors=0, warnings=2` → 改版后 `fatal=0, errors=0, warnings=2` | 基线保留=`23`, 改版消除=`2`, 改版新增=`2`
    - 基线保留：`[warn] ATTRMATCHCODE:C1($1I4)`, `[warn] ATTRMATCHCODE:C2($1I5)`, `[warn] ATTRMATCHCODE:C3($1I7)`, `[warn] ATTRMATCHCODE:C4($1I10)`, `[warn] ATTRMATCHCODE:C5($1I11)`, `[warn] ATTRMATCHCODE:J1($1I2)`, `[warn] ATTRMATCHCODE:R1($1I13)`, `[warn] ATTRMATCHCODE:R2($1I14)`, `[warn] ATTRMATCHCODE:R3($1I8)`, `[warn] ATTRMATCHCODE:U1($1I6)`, `[warn] ATTRMATCHCODE:U2($1I3)`, `[warn] ATTRMATCHCODE:Y1($1I9)`, `[warn] CHECKFLOATPIN:U1.10`, `[warn] CHECKFLOATPIN:U1.11`, `[warn] CHECKFLOATPIN:U1.12`, `[warn] CHECKFLOATPIN:U1.13`, `[warn] CHECKFLOATPIN:U1.14`, `[warn] CHECKFLOATPIN:U1.15`, `[warn] CHECKFLOATPIN:U1.18`, `[warn] CHECKFLOATPIN:U1.7`, `[warn] CHECKFLOATPIN:U1.8`, `[warn] CHECKFLOATPIN:U1.9`, `[warn] CHECKFLOATPIN:U2.4`
    - 改版消除：`[warn] CHECKFLOATPIN:U1.16`, `[warn] CHECKFLOATPIN:U1.17`
    - 改版新增：`[warn] CHECKFLOATPIN:U1.1`（预期悬空：本次改版已断开旧引脚）, `[warn] CHECKFLOATPIN:U1.20`（预期悬空：本次改版已断开旧引脚）
- **PCB_Drc**：`passed=True` (`errors=0, warnings=0`)
  - **PCB_Drc 前后增量对比 (Baseline vs Delta)**：基线 `fatal=0, errors=0, warnings=0` → 改版后 `fatal=0, errors=0, warnings=0` | 基线保留=`0`, 改版消除=`0`, 改版新增=`0`

### 官方 CLI 网表交叉核验 (SCH_NETLIST ↔ PCB_NETLIST)

- **交叉比对结论**：共比对 `8` 条网络 | 一致=`8` | 差异(`mismatch_count`) = `0` | `100% 一致 (SCH_NETLIST == PCB_NETLIST)`

| 网络 (Net) | SCH_NETLIST 节点 | PCB_NETLIST 节点 | 状态 |
|---|---|---|---|
| `I2C_SCL` (改版) | `R2.1, U1.16, U3.2` | `R2.1, U1.16, U3.2` | 一致 (`3` 节点) |
| `I2C_SDA` (改版) | `R1.1, U1.17, U3.1` | `R1.1, U1.17, U3.1` | 一致 (`3` 节点) |
| `3V3` | `C2.1, C3.1, R1.2, R2.2, R3.1, U1.4, U2.5, U3.3` | `C2.1, C3.1, R1.2, R2.2, R3.1, U1.4, U2.5, U3.3` | 一致 (`8` 节点) |
| `GND` | `C1.2, C2.2, C3.2, C4.2, C5.2, J1.2, U1.19, U1.5, U2.2, U3.4, U3.5` | `C1.2, C2.2, C3.2, C4.2, C5.2, J1.2, U1.19, U1.5, U2.2, U3.4, U3.5` | 一致 (`11` 节点) |
| `NRST` | `R3.2, U1.6` | `R3.2, U1.6` | 一致 (`2` 节点) |
| `OSC32_IN` | `C4.1, U1.2, Y1.1` | `C4.1, U1.2, Y1.1` | 一致 (`3` 节点) |
| `OSC32_OUT` | `C5.1, U1.3, Y1.2` | `C5.1, U1.3, Y1.2` | 一致 (`3` 节点) |
| `VIN` | `C1.1, J1.1, U2.1, U2.3` | `C1.1, J1.1, U2.1, U2.3` | 一致 (`4` 节点) |

## 五、官方 BOM 导出抽样核验

- **SCH BOM 行数**：`10`（总位号 Quantity 合计 = `13`） | **PCB BOM 行数**：`10`（总位号 Quantity 合计 = `13`；同料号合并行：C1,C2 (Quantity=2, CL10A106KP8NNNC), C4,C5 (Quantity=2, CC0402JRNPO9BN120), R1,R2 (Quantity=2, 0603WAF4701T5E)）

| Designator | Qty | Comment | Value | Manufacturer | Manufacturer Part | Supplier Part |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| C1,C2 | 2 | CAP_10uF_0603 | 10uF | Samsung | CL10A106KP8NNNC | C19702 |
| C3 | 1 | CAP_100nF_0402 | 100nF | YAGEO | CC0402KRX7R7BB104 | C1525 |
| C4,C5 | 2 | CAP_12pF_0402 | 12pF | YAGEO | CC0402JRNPO9BN120 | C1547 |
| J1 | 1 | PWR_IN | 5V_IN | JST | B2B-XH-A | C157986 |
| R1,R2 | 2 | RES_4.7k_0603 | 4.7k | UNI-ROYAL | 0603WAF4701T5E | C23162 |
| R3 | 1 | RES_10k_0402 | 10k | YAGEO | RC0402FR-0710KL | C25744 |
| U1 | 1 | STM32G030F6P6 | STM32G030F6P6 | STMicroelectronics | STM32G030F6P6 | C529327 |
| U2 | 1 | ME6211C33M5G-N | 3.3V/500mA | Microne | ME6211C33M5G-N | C82942 |
| U3 | 1 | SHT40-AD1B-R2 | SHT40 | Sensirion | SHT40-AD1B-R2 | C2909887 |
| Y1 | 1 | FC-135_32.768KHz | 32.768kHz | Epson | FC-135 32.7680KA-A3 | C32346 |

