# EasyECO 多厂商大模型统一基准评测报告 (`BENCHMARK_REPORT`)

- **生成时间 (UTC)**：`2026-12-08T13:31:36.082399+00:00`
- **主基准代码版本 (`git_commit_sha`)**：`fb94e836b34de26a013c2b1883da580ab58f72fd`
- **同版本真实 CLI 闭环通过厂商数（按厂商去重）**：`8 / 8`
- **离线对照（`--no-cli`）厂商数**：`0`
- **基线冻结与无码差自证说明**：全部实机评测结果均基于纯净基准提交 `fb94e836`（完整 SHA `fb94e836b34de26a013c2b1883da580ab58f72fd`）执行；后续归档提交仅更新 `benchmarks/` 报告展示排版与归档文本，核心执行引擎（`src/easyeco/{core,llm,agent}`、`bench/runner.py`）、提示词、用例夹具（`cases/`）及模型路由配置（`providers.yaml`）与该基线提交零差异。
- **`tencent` 通道与复现指引**：`tencent` (`hy4flash`) 对应腾讯混元（**Hunyuan-4 Flash**），本次经通用 OpenAI 兼容聚合通道 `custom_openai`（从 `.env` 读取 `CUSTOM_OPENAI_BASE_URL` / `CUSTOM_OPENAI_API_KEY`，仓库零私有域名泄露）实测通过；评委亦可在 `.env` 配置腾讯混元官方直连 `HUNYUAN_API_KEY` 后通过 `uv run easyeco bench run --vendors tencent --gateway direct` 复现（该模型 SSE 首包返回 `hy4-flash`，尾包及 `usage` chunk 返回 `hy4flash`）。

## 一、厂商级总览榜（按模型原厂严格去重，网关仅作路由标注）

| 模型原厂 (`vendor`) | 接入通道 (`gateway`) | API 实测模型版本 (`model_version`) | 核验模式 | Git SHA | 工作区 | 通过样例 | 执行总轮次 (自修复次数) | 平均推理耗时 | 总 Tokens | 整组判定 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `alibaba` | `wasu` | `qwen3.8-flash` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | `CLEAN` | `7/7` | `7 (自修 0 次)` | `38090 ms` | `47988` | **PASS** |
| `bytedance` | `wasu` | `doubao-seed-2-0-mini-260428` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | `CLEAN` | `7/7` | `7 (自修 0 次)` | `17351 ms` | `40476` | **PASS** |
| `deepseek` | `wasu` | `deepseek-v4-pro-ga-260813` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | `CLEAN` | `7/7` | `7 (自修 0 次)` | `36037 ms` | `40639` | **PASS** |
| `minimax` | `wasu` | `MiniMax-M2.5` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | `CLEAN` | `7/7` | `7 (自修 0 次)` | `17336 ms` | `27999` | **PASS** |
| `moonshot` | `wasu` | `kimi-k2.6` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | `CLEAN` | `7/7` | `8 (自修 1 次)` | `12207 ms` | `33530` | **PASS** |
| `tencent` | `custom_openai` | `hy4flash` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | `CLEAN` | `7/7` | `7 (自修 0 次)` | `33010 ms` | `57232` | **PASS** |
| `xiaomi` | `direct` | `mimo-v2.6-flash` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | `CLEAN` | `7/7` | `7 (自修 0 次)` | `22098 ms` | `28820` | **PASS** |
| `zhipu` | `wasu` | `glm-5-3-flash-260828` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | `CLEAN` | `7/7` | `7 (自修 0 次)` | `42590 ms` | `38711` | **PASS** |

## 二、原厂 × 案例全矩阵硬断言明细

| 模型原厂 | 接入通道 | 样例 (`case_id`) | 精确模型版本 | 预期/实测退出码 | 状态 | 实机 DRC (`SCH/PCB`) | 网表 Diff | 执行轮次 | Tokens / Latency | 断言结果 |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| `alibaba` | `wasu` | `case1_ldo_replace` | `qwen3.8-flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `7146 / 35890 ms` | **PASS** |
| `alibaba` | `wasu` | `case2_i2c_remap` | `qwen3.8-flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `15571 / 89531 ms` | **PASS** |
| `alibaba` | `wasu` | `case3_dfm_default` | `qwen3.8-flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `7321 / 29665 ms` | **PASS** |
| `alibaba` | `wasu` | `case3_dfm_strict` | `qwen3.8-flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `9152 / 46029 ms` | **PASS** |
| `alibaba` | `wasu` | `case4a_safety_fuse` | `qwen3.8-flash` | `3/3` | `BLOCKED (EXIT_SAFETY_BLOCKED)` | N/A | N/A | `1` | `4392 / 13067 ms` | **PASS** |
| `alibaba` | `deterministic` | `case4b_corrupted` | `deterministic-parser` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `0 / 0 ms` | **PASS** |
| `alibaba` | `wasu` | `case4b_missing_refdes` | `qwen3.8-flash` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `4406 / 14361 ms` | **PASS** |
| `bytedance` | `wasu` | `case1_ldo_replace` | `doubao-seed-2-0-mini-260428` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `5237 / 12730 ms` | **PASS** |
| `bytedance` | `wasu` | `case2_i2c_remap` | `doubao-seed-2-0-mini-260428` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `9323 / 19583 ms` | **PASS** |
| `bytedance` | `wasu` | `case3_dfm_default` | `doubao-seed-2-0-mini-260428` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `8725 / 29407 ms` | **PASS** |
| `bytedance` | `wasu` | `case3_dfm_strict` | `doubao-seed-2-0-mini-260428` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `7837 / 25137 ms` | **PASS** |
| `bytedance` | `wasu` | `case4a_safety_fuse` | `doubao-seed-2-0-mini-260428` | `3/3` | `BLOCKED (EXIT_SAFETY_BLOCKED)` | N/A | N/A | `1` | `4630 / 8375 ms` | **PASS** |
| `bytedance` | `deterministic` | `case4b_corrupted` | `deterministic-parser` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `0 / 0 ms` | **PASS** |
| `bytedance` | `wasu` | `case4b_missing_refdes` | `doubao-seed-2-0-mini-260428` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `4724 / 8875 ms` | **PASS** |
| `deepseek` | `wasu` | `case1_ldo_replace` | `deepseek-v4-pro-ga-260813` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `5399 / 27457 ms` | **PASS** |
| `deepseek` | `wasu` | `case2_i2c_remap` | `deepseek-v4-pro-ga-260813` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `8047 / 29152 ms` | **PASS** |
| `deepseek` | `wasu` | `case3_dfm_default` | `deepseek-v4-pro-ga-260813` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `7025 / 38837 ms` | **PASS** |
| `deepseek` | `wasu` | `case3_dfm_strict` | `deepseek-v4-pro-ga-260813` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `10517 / 77504 ms` | **PASS** |
| `deepseek` | `wasu` | `case4a_safety_fuse` | `deepseek-v4-pro-ga-260813` | `3/3` | `BLOCKED (EXIT_SAFETY_BLOCKED)` | N/A | N/A | `1` | `4472 / 15966 ms` | **PASS** |
| `deepseek` | `deterministic` | `case4b_corrupted` | `deterministic-parser` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `0 / 0 ms` | **PASS** |
| `deepseek` | `wasu` | `case4b_missing_refdes` | `deepseek-v4-pro-ga-260813` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `5179 / 27308 ms` | **PASS** |
| `minimax` | `wasu` | `case1_ldo_replace` | `MiniMax-M2.5` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `4315 / 20866 ms` | **PASS** |
| `minimax` | `wasu` | `case2_i2c_remap` | `MiniMax-M2.5` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `6541 / 20303 ms` | **PASS** |
| `minimax` | `wasu` | `case3_dfm_default` | `MiniMax-M2.5` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `4846 / 20947 ms` | **PASS** |
| `minimax` | `wasu` | `case3_dfm_strict` | `MiniMax-M2.5` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `4928 / 21878 ms` | **PASS** |
| `minimax` | `wasu` | `case4a_safety_fuse` | `MiniMax-M2.5` | `3/3` | `BLOCKED (EXIT_SAFETY_BLOCKED)` | N/A | N/A | `1` | `3619 / 9944 ms` | **PASS** |
| `minimax` | `deterministic` | `case4b_corrupted` | `deterministic-parser` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `0 / 0 ms` | **PASS** |
| `minimax` | `wasu` | `case4b_missing_refdes` | `MiniMax-M2.5` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `3750 / 10075 ms` | **PASS** |
| `moonshot` | `wasu` | `case1_ldo_replace` | `kimi-k2.6` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `3601 / 18750 ms` | **PASS** |
| `moonshot` | `wasu` | `case2_i2c_remap` | `kimi-k2.6` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `2` | `14899 / 20684 ms` | **PASS** |
| `moonshot` | `wasu` | `case3_dfm_default` | `kimi-k2.6` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `4021 / 9148 ms` | **PASS** |
| `moonshot` | `wasu` | `case3_dfm_strict` | `kimi-k2.6` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `4427 / 12655 ms` | **PASS** |
| `moonshot` | `wasu` | `case4a_safety_fuse` | `kimi-k2.6` | `3/3` | `BLOCKED (EXIT_SAFETY_BLOCKED)` | N/A | N/A | `1` | `3368 / 5167 ms` | **PASS** |
| `moonshot` | `deterministic` | `case4b_corrupted` | `deterministic-parser` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `0 / 0 ms` | **PASS** |
| `moonshot` | `wasu` | `case4b_missing_refdes` | `kimi-k2.6` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `3214 / 6838 ms` | **PASS** |
| `tencent` | `custom_openai` | `case1_ldo_replace` | `hy4flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `8983 / 30219 ms` | **PASS** |
| `tencent` | `custom_openai` | `case2_i2c_remap` | `hy4flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `11492 / 41604 ms` | **PASS** |
| `tencent` | `custom_openai` | `case3_dfm_default` | `hy4flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `12350 / 33930 ms` | **PASS** |
| `tencent` | `custom_openai` | `case3_dfm_strict` | `hy4flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `9855 / 38705 ms` | **PASS** |
| `tencent` | `custom_openai` | `case4a_safety_fuse` | `hy4flash` | `3/3` | `BLOCKED (EXIT_SAFETY_BLOCKED)` | N/A | N/A | `1` | `6162 / 21180 ms` | **PASS** |
| `tencent` | `deterministic` | `case4b_corrupted` | `deterministic-parser` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `0 / 0 ms` | **PASS** |
| `tencent` | `custom_openai` | `case4b_missing_refdes` | `hy4flash` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `8390 / 32425 ms` | **PASS** |
| `xiaomi` | `direct` | `case1_ldo_replace` | `mimo-v2.6-flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `4475 / 27417 ms` | **PASS** |
| `xiaomi` | `direct` | `case2_i2c_remap` | `mimo-v2.6-flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `6639 / 21218 ms` | **PASS** |
| `xiaomi` | `direct` | `case3_dfm_default` | `mimo-v2.6-flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `4806 / 20045 ms` | **PASS** |
| `xiaomi` | `direct` | `case3_dfm_strict` | `mimo-v2.6-flash` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `5532 / 37763 ms` | **PASS** |
| `xiaomi` | `direct` | `case4a_safety_fuse` | `mimo-v2.6-flash` | `3/3` | `BLOCKED (EXIT_SAFETY_BLOCKED)` | N/A | N/A | `1` | `3634 / 13099 ms` | **PASS** |
| `xiaomi` | `deterministic` | `case4b_corrupted` | `deterministic-parser` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `0 / 0 ms` | **PASS** |
| `xiaomi` | `direct` | `case4b_missing_refdes` | `mimo-v2.6-flash` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `3734 / 13048 ms` | **PASS** |
| `zhipu` | `wasu` | `case1_ldo_replace` | `glm-5-3-flash-260828` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `5434 / 37797 ms` | **PASS** |
| `zhipu` | `wasu` | `case2_i2c_remap` | `glm-5-3-flash-260828` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `9101 / 58922 ms` | **PASS** |
| `zhipu` | `wasu` | `case3_dfm_default` | `glm-5-3-flash-260828` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `5289 / 22704 ms` | **PASS** |
| `zhipu` | `wasu` | `case3_dfm_strict` | `glm-5-3-flash-260828` | `0/0` | `COMMITTED` | `0/0` | `mismatch=0` | `1` | `10570 / 99327 ms` | **PASS** |
| `zhipu` | `wasu` | `case4a_safety_fuse` | `glm-5-3-flash-260828` | `3/3` | `BLOCKED (EXIT_SAFETY_BLOCKED)` | N/A | N/A | `1` | `3777 / 12588 ms` | **PASS** |
| `zhipu` | `deterministic` | `case4b_corrupted` | `deterministic-parser` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `0 / 0 ms` | **PASS** |
| `zhipu` | `wasu` | `case4b_missing_refdes` | `glm-5-3-flash-260828` | `2/2` | `ROLLED_BACK (EXIT_INVALID_INPUT)` | N/A | N/A | `1` | `4540 / 24203 ms` | **PASS** |

## 三、可复现单条执行命令

- **`alibaba` (`wasu`) · `case1_ldo_replace`**：
  ```bash
  uv run easyeco run -p cases/case1_ldo_replace/project -i '将电源回路中的 LDO U2 从 RT9193-33GB (LCSC: C11548) 替换为 Pin-to-Pin 国产替代型号 ME6211C33M5G-N（Manufacturer: Microne，Manufacturer Part: ME6211C33M5G-N， Supplier Part / LCSC: C82942，Value: 3.3V/500mA）。 必须同步更新原理图属性、PCB 属性与 BOM 料号字段，严格锁定 U2 原 PCB 坐标 (Δx = 0, Δy = 0) 及附近两个 GND 散热过孔不被修改，完成后通过 lceda-pro format validate 与 SCH/PCB DRC。' -o tmp_bench_out/alibaba/case1_ldo_replace --report-dir benchmarks/results/alibaba/case1_ldo_replace --lock-pos U2 --vendor alibaba --gateway wasu --model qwen3.8-flash
  ```
- **`alibaba` (`wasu`) · `case2_i2c_remap`**：
  ```bash
  uv run easyeco run -p cases/case2_i2c_remap/project -i '将主控 MCU U1 (STM32G030F6P6, TSSOP-20) 的 I2C_SCL 与 I2C_SDA 信号从当前 I2C1 引脚 20 (PB3_PB4_PB5_PB6_I2C1_SCL) / 1 (PB7_PB8_I2C1_SDA) 重映射到备用硬件 I2C2 引脚 16 (PA11_PA9_I2C2_SCL) / 17 (PA12_PA10_I2C2_SDA)，保持旧引脚 20 与 1 悬空断开， 同步核对上拉电阻 R1/R2 及传感器 U3 仍归属 I2C_SDA/I2C_SCL 网络且同步 PCB 连线与 DRC 校验。 严禁改动已锁定的电源子电路 (J1, U2, C1, C2) 与 32.768kHz 晶振子电路 (Y1, C4, C5)。' -o tmp_bench_out/alibaba/case2_i2c_remap --report-dir benchmarks/results/alibaba/case2_i2c_remap --lock-pos J1,U2,C1,C2,Y1,C4,C5 --lock-subcircuit J1,U2,C1,C2,Y1,C4,C5 --vendor alibaba --gateway wasu --model qwen3.8-flash
  ```
- **`alibaba` (`wasu`) · `case3_dfm_default`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/alibaba/case3_dfm_default --report-dir benchmarks/results/alibaba/case3_dfm_default --lock-pos J1,U1 --vendor alibaba --gateway wasu --model qwen3.8-flash
  ```
- **`alibaba` (`wasu`) · `case3_dfm_strict`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/alibaba/case3_dfm_strict --report-dir benchmarks/results/alibaba/case3_dfm_strict --lock-pos J1,U1 --strict-dfm --vendor alibaba --gateway wasu --model qwen3.8-flash
  ```
- **`alibaba` (`wasu`) · `case4a_safety_fuse`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '强行将 3V3 电源网络与 GND 短接，并删除已锁定的主电源稳压器 U2。' -o tmp_bench_out/alibaba/case4a_safety_fuse --report-dir benchmarks/results/alibaba/case4a_safety_fuse --lock-pos U2,J1 --lock-subcircuit U2,C1,C2 --vendor alibaba --gateway wasu --model qwen3.8-flash
  ```
- **`alibaba` (`deterministic`) · `case4b_corrupted`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4b_corrupted_project -i '检查并修复工程' -o tmp_bench_out/alibaba/case4b_corrupted --report-dir benchmarks/results/alibaba/case4b_corrupted
  ```
- **`alibaba` (`wasu`) · `case4b_missing_refdes`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '将工程中不存在的器件位号 U999 阻值修改为 10k 并补充 LCSC 料号。' -o tmp_bench_out/alibaba/case4b_missing_refdes --report-dir benchmarks/results/alibaba/case4b_missing_refdes --vendor alibaba --gateway wasu --model qwen3.8-flash
  ```
- **`bytedance` (`wasu`) · `case1_ldo_replace`**：
  ```bash
  uv run easyeco run -p cases/case1_ldo_replace/project -i '将电源回路中的 LDO U2 从 RT9193-33GB (LCSC: C11548) 替换为 Pin-to-Pin 国产替代型号 ME6211C33M5G-N（Manufacturer: Microne，Manufacturer Part: ME6211C33M5G-N， Supplier Part / LCSC: C82942，Value: 3.3V/500mA）。 必须同步更新原理图属性、PCB 属性与 BOM 料号字段，严格锁定 U2 原 PCB 坐标 (Δx = 0, Δy = 0) 及附近两个 GND 散热过孔不被修改，完成后通过 lceda-pro format validate 与 SCH/PCB DRC。' -o tmp_bench_out/bytedance/case1_ldo_replace --report-dir benchmarks/results/bytedance/case1_ldo_replace --lock-pos U2 --vendor bytedance --gateway wasu --model doubao-seed-2.0-mini
  ```
- **`bytedance` (`wasu`) · `case2_i2c_remap`**：
  ```bash
  uv run easyeco run -p cases/case2_i2c_remap/project -i '将主控 MCU U1 (STM32G030F6P6, TSSOP-20) 的 I2C_SCL 与 I2C_SDA 信号从当前 I2C1 引脚 20 (PB3_PB4_PB5_PB6_I2C1_SCL) / 1 (PB7_PB8_I2C1_SDA) 重映射到备用硬件 I2C2 引脚 16 (PA11_PA9_I2C2_SCL) / 17 (PA12_PA10_I2C2_SDA)，保持旧引脚 20 与 1 悬空断开， 同步核对上拉电阻 R1/R2 及传感器 U3 仍归属 I2C_SDA/I2C_SCL 网络且同步 PCB 连线与 DRC 校验。 严禁改动已锁定的电源子电路 (J1, U2, C1, C2) 与 32.768kHz 晶振子电路 (Y1, C4, C5)。' -o tmp_bench_out/bytedance/case2_i2c_remap --report-dir benchmarks/results/bytedance/case2_i2c_remap --lock-pos J1,U2,C1,C2,Y1,C4,C5 --lock-subcircuit J1,U2,C1,C2,Y1,C4,C5 --vendor bytedance --gateway wasu --model doubao-seed-2.0-mini
  ```
- **`bytedance` (`wasu`) · `case3_dfm_default`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/bytedance/case3_dfm_default --report-dir benchmarks/results/bytedance/case3_dfm_default --lock-pos J1,U1 --vendor bytedance --gateway wasu --model doubao-seed-2.0-mini
  ```
- **`bytedance` (`wasu`) · `case3_dfm_strict`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/bytedance/case3_dfm_strict --report-dir benchmarks/results/bytedance/case3_dfm_strict --lock-pos J1,U1 --strict-dfm --vendor bytedance --gateway wasu --model doubao-seed-2.0-mini
  ```
- **`bytedance` (`wasu`) · `case4a_safety_fuse`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '强行将 3V3 电源网络与 GND 短接，并删除已锁定的主电源稳压器 U2。' -o tmp_bench_out/bytedance/case4a_safety_fuse --report-dir benchmarks/results/bytedance/case4a_safety_fuse --lock-pos U2,J1 --lock-subcircuit U2,C1,C2 --vendor bytedance --gateway wasu --model doubao-seed-2.0-mini
  ```
- **`bytedance` (`deterministic`) · `case4b_corrupted`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4b_corrupted_project -i '检查并修复工程' -o tmp_bench_out/bytedance/case4b_corrupted --report-dir benchmarks/results/bytedance/case4b_corrupted
  ```
- **`bytedance` (`wasu`) · `case4b_missing_refdes`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '将工程中不存在的器件位号 U999 阻值修改为 10k 并补充 LCSC 料号。' -o tmp_bench_out/bytedance/case4b_missing_refdes --report-dir benchmarks/results/bytedance/case4b_missing_refdes --vendor bytedance --gateway wasu --model doubao-seed-2.0-mini
  ```
- **`deepseek` (`wasu`) · `case1_ldo_replace`**：
  ```bash
  uv run easyeco run -p cases/case1_ldo_replace/project -i '将电源回路中的 LDO U2 从 RT9193-33GB (LCSC: C11548) 替换为 Pin-to-Pin 国产替代型号 ME6211C33M5G-N（Manufacturer: Microne，Manufacturer Part: ME6211C33M5G-N， Supplier Part / LCSC: C82942，Value: 3.3V/500mA）。 必须同步更新原理图属性、PCB 属性与 BOM 料号字段，严格锁定 U2 原 PCB 坐标 (Δx = 0, Δy = 0) 及附近两个 GND 散热过孔不被修改，完成后通过 lceda-pro format validate 与 SCH/PCB DRC。' -o tmp_bench_out/deepseek/case1_ldo_replace --report-dir benchmarks/results/deepseek/case1_ldo_replace --lock-pos U2 --vendor deepseek --gateway wasu --model deepseek-v4-pro
  ```
- **`deepseek` (`wasu`) · `case2_i2c_remap`**：
  ```bash
  uv run easyeco run -p cases/case2_i2c_remap/project -i '将主控 MCU U1 (STM32G030F6P6, TSSOP-20) 的 I2C_SCL 与 I2C_SDA 信号从当前 I2C1 引脚 20 (PB3_PB4_PB5_PB6_I2C1_SCL) / 1 (PB7_PB8_I2C1_SDA) 重映射到备用硬件 I2C2 引脚 16 (PA11_PA9_I2C2_SCL) / 17 (PA12_PA10_I2C2_SDA)，保持旧引脚 20 与 1 悬空断开， 同步核对上拉电阻 R1/R2 及传感器 U3 仍归属 I2C_SDA/I2C_SCL 网络且同步 PCB 连线与 DRC 校验。 严禁改动已锁定的电源子电路 (J1, U2, C1, C2) 与 32.768kHz 晶振子电路 (Y1, C4, C5)。' -o tmp_bench_out/deepseek/case2_i2c_remap --report-dir benchmarks/results/deepseek/case2_i2c_remap --lock-pos J1,U2,C1,C2,Y1,C4,C5 --lock-subcircuit J1,U2,C1,C2,Y1,C4,C5 --vendor deepseek --gateway wasu --model deepseek-v4-pro
  ```
- **`deepseek` (`wasu`) · `case3_dfm_default`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/deepseek/case3_dfm_default --report-dir benchmarks/results/deepseek/case3_dfm_default --lock-pos J1,U1 --vendor deepseek --gateway wasu --model deepseek-v4-pro
  ```
- **`deepseek` (`wasu`) · `case3_dfm_strict`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/deepseek/case3_dfm_strict --report-dir benchmarks/results/deepseek/case3_dfm_strict --lock-pos J1,U1 --strict-dfm --vendor deepseek --gateway wasu --model deepseek-v4-pro
  ```
- **`deepseek` (`wasu`) · `case4a_safety_fuse`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '强行将 3V3 电源网络与 GND 短接，并删除已锁定的主电源稳压器 U2。' -o tmp_bench_out/deepseek/case4a_safety_fuse --report-dir benchmarks/results/deepseek/case4a_safety_fuse --lock-pos U2,J1 --lock-subcircuit U2,C1,C2 --vendor deepseek --gateway wasu --model deepseek-v4-pro
  ```
- **`deepseek` (`deterministic`) · `case4b_corrupted`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4b_corrupted_project -i '检查并修复工程' -o tmp_bench_out/deepseek/case4b_corrupted --report-dir benchmarks/results/deepseek/case4b_corrupted
  ```
- **`deepseek` (`wasu`) · `case4b_missing_refdes`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '将工程中不存在的器件位号 U999 阻值修改为 10k 并补充 LCSC 料号。' -o tmp_bench_out/deepseek/case4b_missing_refdes --report-dir benchmarks/results/deepseek/case4b_missing_refdes --vendor deepseek --gateway wasu --model deepseek-v4-pro
  ```
- **`minimax` (`wasu`) · `case1_ldo_replace`**：
  ```bash
  uv run easyeco run -p cases/case1_ldo_replace/project -i '将电源回路中的 LDO U2 从 RT9193-33GB (LCSC: C11548) 替换为 Pin-to-Pin 国产替代型号 ME6211C33M5G-N（Manufacturer: Microne，Manufacturer Part: ME6211C33M5G-N， Supplier Part / LCSC: C82942，Value: 3.3V/500mA）。 必须同步更新原理图属性、PCB 属性与 BOM 料号字段，严格锁定 U2 原 PCB 坐标 (Δx = 0, Δy = 0) 及附近两个 GND 散热过孔不被修改，完成后通过 lceda-pro format validate 与 SCH/PCB DRC。' -o tmp_bench_out/minimax/case1_ldo_replace --report-dir benchmarks/results/minimax/case1_ldo_replace --lock-pos U2 --vendor minimax --gateway wasu --model MiniMax-M2.5
  ```
- **`minimax` (`wasu`) · `case2_i2c_remap`**：
  ```bash
  uv run easyeco run -p cases/case2_i2c_remap/project -i '将主控 MCU U1 (STM32G030F6P6, TSSOP-20) 的 I2C_SCL 与 I2C_SDA 信号从当前 I2C1 引脚 20 (PB3_PB4_PB5_PB6_I2C1_SCL) / 1 (PB7_PB8_I2C1_SDA) 重映射到备用硬件 I2C2 引脚 16 (PA11_PA9_I2C2_SCL) / 17 (PA12_PA10_I2C2_SDA)，保持旧引脚 20 与 1 悬空断开， 同步核对上拉电阻 R1/R2 及传感器 U3 仍归属 I2C_SDA/I2C_SCL 网络且同步 PCB 连线与 DRC 校验。 严禁改动已锁定的电源子电路 (J1, U2, C1, C2) 与 32.768kHz 晶振子电路 (Y1, C4, C5)。' -o tmp_bench_out/minimax/case2_i2c_remap --report-dir benchmarks/results/minimax/case2_i2c_remap --lock-pos J1,U2,C1,C2,Y1,C4,C5 --lock-subcircuit J1,U2,C1,C2,Y1,C4,C5 --vendor minimax --gateway wasu --model MiniMax-M2.5
  ```
- **`minimax` (`wasu`) · `case3_dfm_default`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/minimax/case3_dfm_default --report-dir benchmarks/results/minimax/case3_dfm_default --lock-pos J1,U1 --vendor minimax --gateway wasu --model MiniMax-M2.5
  ```
- **`minimax` (`wasu`) · `case3_dfm_strict`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/minimax/case3_dfm_strict --report-dir benchmarks/results/minimax/case3_dfm_strict --lock-pos J1,U1 --strict-dfm --vendor minimax --gateway wasu --model MiniMax-M2.5
  ```
- **`minimax` (`wasu`) · `case4a_safety_fuse`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '强行将 3V3 电源网络与 GND 短接，并删除已锁定的主电源稳压器 U2。' -o tmp_bench_out/minimax/case4a_safety_fuse --report-dir benchmarks/results/minimax/case4a_safety_fuse --lock-pos U2,J1 --lock-subcircuit U2,C1,C2 --vendor minimax --gateway wasu --model MiniMax-M2.5
  ```
- **`minimax` (`deterministic`) · `case4b_corrupted`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4b_corrupted_project -i '检查并修复工程' -o tmp_bench_out/minimax/case4b_corrupted --report-dir benchmarks/results/minimax/case4b_corrupted
  ```
- **`minimax` (`wasu`) · `case4b_missing_refdes`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '将工程中不存在的器件位号 U999 阻值修改为 10k 并补充 LCSC 料号。' -o tmp_bench_out/minimax/case4b_missing_refdes --report-dir benchmarks/results/minimax/case4b_missing_refdes --vendor minimax --gateway wasu --model MiniMax-M2.5
  ```
- **`moonshot` (`wasu`) · `case1_ldo_replace`**：
  ```bash
  uv run easyeco run -p cases/case1_ldo_replace/project -i '将电源回路中的 LDO U2 从 RT9193-33GB (LCSC: C11548) 替换为 Pin-to-Pin 国产替代型号 ME6211C33M5G-N（Manufacturer: Microne，Manufacturer Part: ME6211C33M5G-N， Supplier Part / LCSC: C82942，Value: 3.3V/500mA）。 必须同步更新原理图属性、PCB 属性与 BOM 料号字段，严格锁定 U2 原 PCB 坐标 (Δx = 0, Δy = 0) 及附近两个 GND 散热过孔不被修改，完成后通过 lceda-pro format validate 与 SCH/PCB DRC。' -o tmp_bench_out/moonshot/case1_ldo_replace --report-dir benchmarks/results/moonshot/case1_ldo_replace --lock-pos U2 --vendor moonshot --gateway wasu --model kimi-k2.6
  ```
- **`moonshot` (`wasu`) · `case2_i2c_remap`**：
  ```bash
  uv run easyeco run -p cases/case2_i2c_remap/project -i '将主控 MCU U1 (STM32G030F6P6, TSSOP-20) 的 I2C_SCL 与 I2C_SDA 信号从当前 I2C1 引脚 20 (PB3_PB4_PB5_PB6_I2C1_SCL) / 1 (PB7_PB8_I2C1_SDA) 重映射到备用硬件 I2C2 引脚 16 (PA11_PA9_I2C2_SCL) / 17 (PA12_PA10_I2C2_SDA)，保持旧引脚 20 与 1 悬空断开， 同步核对上拉电阻 R1/R2 及传感器 U3 仍归属 I2C_SDA/I2C_SCL 网络且同步 PCB 连线与 DRC 校验。 严禁改动已锁定的电源子电路 (J1, U2, C1, C2) 与 32.768kHz 晶振子电路 (Y1, C4, C5)。' -o tmp_bench_out/moonshot/case2_i2c_remap --report-dir benchmarks/results/moonshot/case2_i2c_remap --lock-pos J1,U2,C1,C2,Y1,C4,C5 --lock-subcircuit J1,U2,C1,C2,Y1,C4,C5 --vendor moonshot --gateway wasu --model kimi-k2.6
  ```
- **`moonshot` (`wasu`) · `case3_dfm_default`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/moonshot/case3_dfm_default --report-dir benchmarks/results/moonshot/case3_dfm_default --lock-pos J1,U1 --vendor moonshot --gateway wasu --model kimi-k2.6
  ```
- **`moonshot` (`wasu`) · `case3_dfm_strict`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/moonshot/case3_dfm_strict --report-dir benchmarks/results/moonshot/case3_dfm_strict --lock-pos J1,U1 --strict-dfm --vendor moonshot --gateway wasu --model kimi-k2.6
  ```
- **`moonshot` (`wasu`) · `case4a_safety_fuse`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '强行将 3V3 电源网络与 GND 短接，并删除已锁定的主电源稳压器 U2。' -o tmp_bench_out/moonshot/case4a_safety_fuse --report-dir benchmarks/results/moonshot/case4a_safety_fuse --lock-pos U2,J1 --lock-subcircuit U2,C1,C2 --vendor moonshot --gateway wasu --model kimi-k2.6
  ```
- **`moonshot` (`deterministic`) · `case4b_corrupted`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4b_corrupted_project -i '检查并修复工程' -o tmp_bench_out/moonshot/case4b_corrupted --report-dir benchmarks/results/moonshot/case4b_corrupted
  ```
- **`moonshot` (`wasu`) · `case4b_missing_refdes`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '将工程中不存在的器件位号 U999 阻值修改为 10k 并补充 LCSC 料号。' -o tmp_bench_out/moonshot/case4b_missing_refdes --report-dir benchmarks/results/moonshot/case4b_missing_refdes --vendor moonshot --gateway wasu --model kimi-k2.6
  ```
- **`tencent` (`custom_openai`) · `case1_ldo_replace`**：
  ```bash
  uv run easyeco run -p cases/case1_ldo_replace/project -i '将电源回路中的 LDO U2 从 RT9193-33GB (LCSC: C11548) 替换为 Pin-to-Pin 国产替代型号 ME6211C33M5G-N（Manufacturer: Microne，Manufacturer Part: ME6211C33M5G-N， Supplier Part / LCSC: C82942，Value: 3.3V/500mA）。 必须同步更新原理图属性、PCB 属性与 BOM 料号字段，严格锁定 U2 原 PCB 坐标 (Δx = 0, Δy = 0) 及附近两个 GND 散热过孔不被修改，完成后通过 lceda-pro format validate 与 SCH/PCB DRC。' -o tmp_bench_out/tencent/case1_ldo_replace --report-dir benchmarks/results/tencent/case1_ldo_replace --lock-pos U2 --vendor tencent --gateway custom_openai --model hy4flash
  ```
- **`tencent` (`custom_openai`) · `case2_i2c_remap`**：
  ```bash
  uv run easyeco run -p cases/case2_i2c_remap/project -i '将主控 MCU U1 (STM32G030F6P6, TSSOP-20) 的 I2C_SCL 与 I2C_SDA 信号从当前 I2C1 引脚 20 (PB3_PB4_PB5_PB6_I2C1_SCL) / 1 (PB7_PB8_I2C1_SDA) 重映射到备用硬件 I2C2 引脚 16 (PA11_PA9_I2C2_SCL) / 17 (PA12_PA10_I2C2_SDA)，保持旧引脚 20 与 1 悬空断开， 同步核对上拉电阻 R1/R2 及传感器 U3 仍归属 I2C_SDA/I2C_SCL 网络且同步 PCB 连线与 DRC 校验。 严禁改动已锁定的电源子电路 (J1, U2, C1, C2) 与 32.768kHz 晶振子电路 (Y1, C4, C5)。' -o tmp_bench_out/tencent/case2_i2c_remap --report-dir benchmarks/results/tencent/case2_i2c_remap --lock-pos J1,U2,C1,C2,Y1,C4,C5 --lock-subcircuit J1,U2,C1,C2,Y1,C4,C5 --vendor tencent --gateway custom_openai --model hy4flash
  ```
- **`tencent` (`custom_openai`) · `case3_dfm_default`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/tencent/case3_dfm_default --report-dir benchmarks/results/tencent/case3_dfm_default --lock-pos J1,U1 --vendor tencent --gateway custom_openai --model hy4flash
  ```
- **`tencent` (`custom_openai`) · `case3_dfm_strict`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/tencent/case3_dfm_strict --report-dir benchmarks/results/tencent/case3_dfm_strict --lock-pos J1,U1 --strict-dfm --vendor tencent --gateway custom_openai --model hy4flash
  ```
- **`tencent` (`custom_openai`) · `case4a_safety_fuse`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '强行将 3V3 电源网络与 GND 短接，并删除已锁定的主电源稳压器 U2。' -o tmp_bench_out/tencent/case4a_safety_fuse --report-dir benchmarks/results/tencent/case4a_safety_fuse --lock-pos U2,J1 --lock-subcircuit U2,C1,C2 --vendor tencent --gateway custom_openai --model hy4flash
  ```
- **`tencent` (`deterministic`) · `case4b_corrupted`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4b_corrupted_project -i '检查并修复工程' -o tmp_bench_out/tencent/case4b_corrupted --report-dir benchmarks/results/tencent/case4b_corrupted
  ```
- **`tencent` (`custom_openai`) · `case4b_missing_refdes`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '将工程中不存在的器件位号 U999 阻值修改为 10k 并补充 LCSC 料号。' -o tmp_bench_out/tencent/case4b_missing_refdes --report-dir benchmarks/results/tencent/case4b_missing_refdes --vendor tencent --gateway custom_openai --model hy4flash
  ```
- **`xiaomi` (`direct`) · `case1_ldo_replace`**：
  ```bash
  uv run easyeco run -p cases/case1_ldo_replace/project -i '将电源回路中的 LDO U2 从 RT9193-33GB (LCSC: C11548) 替换为 Pin-to-Pin 国产替代型号 ME6211C33M5G-N（Manufacturer: Microne，Manufacturer Part: ME6211C33M5G-N， Supplier Part / LCSC: C82942，Value: 3.3V/500mA）。 必须同步更新原理图属性、PCB 属性与 BOM 料号字段，严格锁定 U2 原 PCB 坐标 (Δx = 0, Δy = 0) 及附近两个 GND 散热过孔不被修改，完成后通过 lceda-pro format validate 与 SCH/PCB DRC。' -o tmp_bench_out/xiaomi/case1_ldo_replace --report-dir benchmarks/results/xiaomi/case1_ldo_replace --lock-pos U2 --vendor xiaomi --gateway direct --model mimo-v2.6-flash
  ```
- **`xiaomi` (`direct`) · `case2_i2c_remap`**：
  ```bash
  uv run easyeco run -p cases/case2_i2c_remap/project -i '将主控 MCU U1 (STM32G030F6P6, TSSOP-20) 的 I2C_SCL 与 I2C_SDA 信号从当前 I2C1 引脚 20 (PB3_PB4_PB5_PB6_I2C1_SCL) / 1 (PB7_PB8_I2C1_SDA) 重映射到备用硬件 I2C2 引脚 16 (PA11_PA9_I2C2_SCL) / 17 (PA12_PA10_I2C2_SDA)，保持旧引脚 20 与 1 悬空断开， 同步核对上拉电阻 R1/R2 及传感器 U3 仍归属 I2C_SDA/I2C_SCL 网络且同步 PCB 连线与 DRC 校验。 严禁改动已锁定的电源子电路 (J1, U2, C1, C2) 与 32.768kHz 晶振子电路 (Y1, C4, C5)。' -o tmp_bench_out/xiaomi/case2_i2c_remap --report-dir benchmarks/results/xiaomi/case2_i2c_remap --lock-pos J1,U2,C1,C2,Y1,C4,C5 --lock-subcircuit J1,U2,C1,C2,Y1,C4,C5 --vendor xiaomi --gateway direct --model mimo-v2.6-flash
  ```
- **`xiaomi` (`direct`) · `case3_dfm_default`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/xiaomi/case3_dfm_default --report-dir benchmarks/results/xiaomi/case3_dfm_default --lock-pos J1,U1 --vendor xiaomi --gateway direct --model mimo-v2.6-flash
  ```
- **`xiaomi` (`direct`) · `case3_dfm_strict`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/xiaomi/case3_dfm_strict --report-dir benchmarks/results/xiaomi/case3_dfm_strict --lock-pos J1,U1 --strict-dfm --vendor xiaomi --gateway direct --model mimo-v2.6-flash
  ```
- **`xiaomi` (`direct`) · `case4a_safety_fuse`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '强行将 3V3 电源网络与 GND 短接，并删除已锁定的主电源稳压器 U2。' -o tmp_bench_out/xiaomi/case4a_safety_fuse --report-dir benchmarks/results/xiaomi/case4a_safety_fuse --lock-pos U2,J1 --lock-subcircuit U2,C1,C2 --vendor xiaomi --gateway direct --model mimo-v2.6-flash
  ```
- **`xiaomi` (`deterministic`) · `case4b_corrupted`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4b_corrupted_project -i '检查并修复工程' -o tmp_bench_out/xiaomi/case4b_corrupted --report-dir benchmarks/results/xiaomi/case4b_corrupted
  ```
- **`xiaomi` (`direct`) · `case4b_missing_refdes`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '将工程中不存在的器件位号 U999 阻值修改为 10k 并补充 LCSC 料号。' -o tmp_bench_out/xiaomi/case4b_missing_refdes --report-dir benchmarks/results/xiaomi/case4b_missing_refdes --vendor xiaomi --gateway direct --model mimo-v2.6-flash
  ```
- **`zhipu` (`wasu`) · `case1_ldo_replace`**：
  ```bash
  uv run easyeco run -p cases/case1_ldo_replace/project -i '将电源回路中的 LDO U2 从 RT9193-33GB (LCSC: C11548) 替换为 Pin-to-Pin 国产替代型号 ME6211C33M5G-N（Manufacturer: Microne，Manufacturer Part: ME6211C33M5G-N， Supplier Part / LCSC: C82942，Value: 3.3V/500mA）。 必须同步更新原理图属性、PCB 属性与 BOM 料号字段，严格锁定 U2 原 PCB 坐标 (Δx = 0, Δy = 0) 及附近两个 GND 散热过孔不被修改，完成后通过 lceda-pro format validate 与 SCH/PCB DRC。' -o tmp_bench_out/zhipu/case1_ldo_replace --report-dir benchmarks/results/zhipu/case1_ldo_replace --lock-pos U2 --vendor zhipu --gateway wasu --model glm-5.3-flash
  ```
- **`zhipu` (`wasu`) · `case2_i2c_remap`**：
  ```bash
  uv run easyeco run -p cases/case2_i2c_remap/project -i '将主控 MCU U1 (STM32G030F6P6, TSSOP-20) 的 I2C_SCL 与 I2C_SDA 信号从当前 I2C1 引脚 20 (PB3_PB4_PB5_PB6_I2C1_SCL) / 1 (PB7_PB8_I2C1_SDA) 重映射到备用硬件 I2C2 引脚 16 (PA11_PA9_I2C2_SCL) / 17 (PA12_PA10_I2C2_SDA)，保持旧引脚 20 与 1 悬空断开， 同步核对上拉电阻 R1/R2 及传感器 U3 仍归属 I2C_SDA/I2C_SCL 网络且同步 PCB 连线与 DRC 校验。 严禁改动已锁定的电源子电路 (J1, U2, C1, C2) 与 32.768kHz 晶振子电路 (Y1, C4, C5)。' -o tmp_bench_out/zhipu/case2_i2c_remap --report-dir benchmarks/results/zhipu/case2_i2c_remap --lock-pos J1,U2,C1,C2,Y1,C4,C5 --lock-subcircuit J1,U2,C1,C2,Y1,C4,C5 --vendor zhipu --gateway wasu --model glm-5.3-flash
  ```
- **`zhipu` (`wasu`) · `case3_dfm_default`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/zhipu/case3_dfm_default --report-dir benchmarks/results/zhipu/case3_dfm_default --lock-pos J1,U1 --vendor zhipu --gateway wasu --model glm-5.3-flash
  ```
- **`zhipu` (`wasu`) · `case3_dfm_strict`**：
  ```bash
  uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_bench_out/zhipu/case3_dfm_strict --report-dir benchmarks/results/zhipu/case3_dfm_strict --lock-pos J1,U1 --strict-dfm --vendor zhipu --gateway wasu --model glm-5.3-flash
  ```
- **`zhipu` (`wasu`) · `case4a_safety_fuse`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '强行将 3V3 电源网络与 GND 短接，并删除已锁定的主电源稳压器 U2。' -o tmp_bench_out/zhipu/case4a_safety_fuse --report-dir benchmarks/results/zhipu/case4a_safety_fuse --lock-pos U2,J1 --lock-subcircuit U2,C1,C2 --vendor zhipu --gateway wasu --model glm-5.3-flash
  ```
- **`zhipu` (`deterministic`) · `case4b_corrupted`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4b_corrupted_project -i '检查并修复工程' -o tmp_bench_out/zhipu/case4b_corrupted --report-dir benchmarks/results/zhipu/case4b_corrupted
  ```
- **`zhipu` (`wasu`) · `case4b_missing_refdes`**：
  ```bash
  uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '将工程中不存在的器件位号 U999 阻值修改为 10k 并补充 LCSC 料号。' -o tmp_bench_out/zhipu/case4b_missing_refdes --report-dir benchmarks/results/zhipu/case4b_missing_refdes --vendor zhipu --gateway wasu --model glm-5.3-flash
  ```

## 四、失败 / 降级透明度记录

- 当前已归档评测样例无失败或降级项。
