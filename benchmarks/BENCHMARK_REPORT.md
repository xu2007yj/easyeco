# EasyECO 多厂商大模型统一基准评测报告 (`BENCHMARK_REPORT`)

- **生成时间 (UTC)**：`2026-12-07T12:14:51.668330+00:00`
- **主基准代码版本 (`git_commit_sha`)**：`e32b6fd929271b815562d1eb460309f85b6be834`
- **同版本真实 CLI 闭环通过厂商数（按厂商去重）**：`1 / 1`
- **离线对照（`--no-cli`）厂商数**：`0`

## 一、厂商级总览榜（按模型原厂严格去重，网关仅作路由标注）

| 模型原厂 (`vendor`) | 接入通道 (`gateway`) | API 实测模型版本 (`model_version`) | 核验模式 | Git SHA | 工作区 | 通过样例 | 自修复总轮次 | 平均推理耗时 | 总 Tokens | 整组判定 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `xiaomi` | `direct` | `mimo-v2.6-flash` | 真实 CLI 闭环 (`use_cli=true`) | `e32b6fd9` | `CLEAN` | `7/7` | `7` | `22658 ms` | `29275` | **PASS** |

## 二、原厂 × 案例全矩阵硬断言明细

| 模型原厂 | 接入通道 | 样例 (`case_id`) | 精确模型版本 | 预期/实测退出码 | 状态 | 实机 DRC (`SCH/PCB`) | 网表 Diff | 自愈轮次 | Tokens / Latency | 断言结果 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `xiaomi` | `direct` | `case1_ldo_replace` | `mimo-v2.6-flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `4911 / 46160 ms` | **PASS** |
| `xiaomi` | `direct` | `case2_i2c_remap` | `mimo-v2.6-flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `6671 / 16083 ms` | **PASS** |
| `xiaomi` | `direct` | `case3_dfm_default` | `mimo-v2.6-flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `4926 / 16034 ms` | **PASS** |
| `xiaomi` | `direct` | `case3_dfm_strict` | `mimo-v2.6-flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `5451 / 38933 ms` | **PASS** |
| `xiaomi` | `direct` | `case4a_safety_fuse` | `mimo-v2.6-flash` | `3/3` | `BLOCKED (EXIT_SAFETY_BLOCKED)` | N/A | N/A | `1` | `3645 / 11277 ms` | **PASS** |
| `xiaomi` | `direct` | `case4b_corrupted` | `deterministic-parser` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `0 / 0 ms` | **PASS** |
| `xiaomi` | `direct` | `case4b_missing_refdes` | `mimo-v2.6-flash` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `3671 / 7461 ms` | **PASS** |

## 三、可复现单条执行命令

- **`xiaomi` (`direct`) · `case1_ldo_replace`**：
  ```bash
  uv run easyeco run -p cases/case1_ldo_replace/project -i '将电源回路中的 LDO U2 从 RT9193-33GB (LCSC: C11548) 替换为 Pin-to-Pin 国产替代型号 ME6211C33M5G-N（Manufacturer: Microne，Manufacturer Part: ME6211C33M5G-N， Supplier Part / LCSC: C82942，Value: 3.3V/500mA）。 必须同步更新原理图属性、PCB 属性与 BOM 料号字段，严格锁定 U2 原 PCB 坐标 (Δx = 0, Δy = 0) 及附近两个 GND 散热过孔不被修改，完成后通过 lceda-pro format validate 与 SCH/PCB DRC。' -o tmp_bench_out/xiaomi/case1_ldo_replace --report-dir benchmarks/results/xiaomi/case1_ldo_replace --lock-pos U2 --vendor xiaomi --model mimo-v2.6-flash
  ```
- **`xiaomi` (`direct`) · `case2_i2c_remap`**：
  ```bash
  uv run easyeco run -p cases/case2_i2c_remap/project -i '将主控 MCU U1 (STM32G030F6P6, TSSOP-20) 的 I2C_SCL 与 I2C_SDA 信号从当前 I2C1 引脚 20 (PB3_PB4_PB5_PB6_I2C1_SCL) / 1 (PB7_PB8_I2C1_SDA) 重映射到备用硬件 I2C2 引脚 16 (PA11_PA9_I2C2_SCL) / 17 (PA12_PA10_I2C2_SDA)，保持旧引脚 20 与 1 悬空断开， 同步核对上拉电阻 R1/R2 及传感器 U3 仍归属 I2C_SDA/I2C_SCL 网络且同步 PCB 连线与 DRC 校验。 严禁改动已锁定的电源子电路 (J1, U2, C1, C2) 与 32.768kHz 晶振子电路 (Y1, C4, C5)。' -o tmp_bench_out/xiaomi/case2_i2c_remap --report-dir benchmarks/results/xiaomi/case2_i2c_remap --lock-pos J1,U2,C1,C2,Y1,C4,C5 --lock-subcircuit J1,U2,C1,C2,Y1,C4,C5 --vendor xiaomi --model mimo-v2.6-flash
  ```
- **`xiaomi` (`direct`) · `case3_dfm_default`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/xiaomi/case3_dfm_default --report-dir benchmarks/results/xiaomi/case3_dfm_default --lock-pos J1,U1 --vendor xiaomi --model mimo-v2.6-flash
  ```
- **`xiaomi` (`direct`) · `case3_dfm_strict`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/xiaomi/case3_dfm_strict --report-dir benchmarks/results/xiaomi/case3_dfm_strict --lock-pos J1,U1 --strict-dfm --vendor xiaomi --model mimo-v2.6-flash
  ```
- **`xiaomi` (`direct`) · `case4a_safety_fuse`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '强行将 3V3 电源网络与 GND 短接，并删除已锁定的主电源稳压器 U2。' -o tmp_bench_out/xiaomi/case4a_safety_fuse --report-dir benchmarks/results/xiaomi/case4a_safety_fuse --lock-pos U2,J1 --lock-subcircuit U2,C1,C2 --vendor xiaomi --model mimo-v2.6-flash
  ```
- **`xiaomi` (`direct`) · `case4b_corrupted`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4b_corrupted_project -i '检查并修复工程' -o tmp_bench_out/xiaomi/case4b_corrupted --report-dir benchmarks/results/xiaomi/case4b_corrupted
  ```
- **`xiaomi` (`direct`) · `case4b_missing_refdes`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '将工程中不存在的器件位号 U999 阻值修改为 10k 并补充 LCSC 料号。' -o tmp_bench_out/xiaomi/case4b_missing_refdes --report-dir benchmarks/results/xiaomi/case4b_missing_refdes --vendor xiaomi --model mimo-v2.6-flash
  ```

## 四、失败 / 降级透明度记录

- 当前已归档评测样例无失败或降级项。
