# EasyECO · 嘉立创EDA 受控工程改版（ECO）与闭环验证 Agent

> **参赛话题**：`#嘉立创EDA AI生态热身赛` `#嘉立创EDA CLI API AI硬件开发工具生态热身赛` ｜ **参赛赛道**：AI Agent 赛道

[![CI](https://github.com/xu2007yj/easyeco/actions/workflows/ci.yml/badge.svg)](https://github.com/xu2007yj/easyeco/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](./pyproject.toml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](./LICENSE)
[![Offline Coverage 89%](https://img.shields.io/badge/Offline_Coverage-89%25_(85_passed)-10B981.svg)](./tests)
[![8 Vendors 56/56 PASS](https://img.shields.io/badge/CLI_Bench-8_Vendors_·_56%2F56_PASS-0F766E.svg)](./benchmarks/BENCHMARK_REPORT.md)
[![在线展厅](https://img.shields.io/badge/在线交互展厅-GitHub_Pages-38BDF8.svg)](https://xu2007yj.github.io/easyeco/)

**真改盘 · 真校验 · 真闭环**：区别于赛道中大量“**仅做只读体检 / 不敢改工程一个字节**”的审查工具，也区别于“**仅停留在单句愿望从零出板**”的生成演示，`EasyECO` 面向真实高频硬件迭代中的 **工程改版（ECO）** —— **严格禁止大模型直改原始 `.eprj3 / .esch2 / .epcb2` 文件**，通过确定性拓扑图 + Pydantic v2 受限 DSL + 前置 `SafetyGate` + 原子快照回滚驱动实质改盘，并在本机 **嘉立创EDA专业版 `4.1.126` (`lceda-pro`)** 无头会话中完成 `format validate`、`SCH_Drc / PCB_Drc` 增量核对、PCB 自动清线重布及 `SCH_NETLIST == PCB_NETLIST` 逐引脚交叉验收；在冻结基准提交 `fb94e83` 上，已实测跑通 **8 家国内独立模型原厂 × 7 组全链路场景 = `56 / 56` 真机 CLI PASS**。

- 🌐 **零 CDN 在线交互展厅**：[GitHub Pages 交互展厅](https://xu2007yj.github.io/easyeco/)（或克隆后直接浏览器打开本地 [`docs/index.html`](./docs/index.html)，离线可看 8 原厂跑分排序榜、4 大案例内联 SVG Diff 与 `Moonshot` 2 轮自修复时间线）
- 📊 **完整基准存证报告**：[BENCHMARK_REPORT.md](./benchmarks/BENCHMARK_REPORT.md)（56 组全量 CLI 实测日志与单条复现命令）

---

## 一、系统架构与双核防幻觉机制

```mermaid
flowchart LR
    IN["自然语言 ECO 指令<br/>+ 已有 .eprj3 工程"] --> ANALYZE["1. 确定性解析底座<br/>eprj_io SHA-256 快照<br/>CircuitTopologyGraph 建模"]
    ANALYZE --> PLAN["2. 受控模型规划<br/>多原厂解耦网关 (adapter.py)<br/>输出受限 EcoPlan JSON + repair"]
    PLAN --> GATE{"3. 前置 SafetyGate<br/>电源/地短路 · 锁定区位移<br/>不存在位号/引脚 · 合法性校验"}
    GATE -->|"触碰安全红线 / 非法输入"| BLOCK["原子零改动阻断<br/>EXIT_SAFETY_BLOCKED (3)<br/>EXIT_INVALID_INPUT (2)"]
    GATE -->|"门禁放行"| PATCH["4. 确定性补丁落盘<br/>executor.py 三端同步写入<br/>(.esch2 / .epcb2 / BOM) + LCSC 核验"]
    PATCH --> CLI["5. 官方 lceda-pro CLI 闭环<br/>format validate + autoRouting<br/>SCH/PCB_Drc + 网表交叉对账"]
    CLI -->|"发现错配/违例 且 round <= 3"| HEAL["HEAL_RESET 原子重置快照<br/>结构化错因回喂自主纠错"]
    HEAL --> PLAN
    CLI -->|"全项硬断言通过"| OUT["6. 原子提交 & 4 份审计产物<br/>新版 .eprj3 + ECO_REPORT.md<br/>eco_diff.json / diff_summary.html / trace.json"]
```

### 核心工程防线（不靠“提示词玄学”，全靠确定性卡点）

1. **高阶操作 DSL 隔离写权限**：大模型只能输出 4 类强类型 `EcoPlan` 原子指令（`REPLACE_COMPONENT`、`REMAP_PIN_NET`、`UPDATE_COMPONENT_ATTR`、`ADD_PASSIVE_ON_NET`），所有记录流拼接、`ticket` 维护、封装/网络映射与旧铜清理均由 [`executor.py`](./src/easyeco/core/executor.py) 确定性执行。
2. **立创实库与 `SafetyGate` 双重反幻觉**：针对大模型高频编造假 `C` 编号或混配 MPN/LCSC 的通病，内置 [`lcsc_catalog.py`](./src/easyeco/core/lcsc_catalog.py) 在写盘验证阶段拦截错误搭配；[`safety.py`](./src/easyeco/core/safety.py) 在写入前硬拦截电源/地短接、锁定坐标位移（要求 $\Delta x = 0, \Delta y = 0$）、锁定子电路摘要漂移与不存在位号。
3. **官方 CLI 真实写后核验与增量 DRC**：通过 [`jlc_cli.py`](./src/easyeco/core/jlc_cli.py) 驱动 `lceda-pro open --headless true`、`format validate`、`SCH_Drc`、`PCB_Drc` 及 `getNetlistFile / getNetlist` 交叉核验，拒绝“静默 0 变更”或虚假绿灯。

---

## 二、目标验收表（M0–M5 全周期追踪）

| 阶段 | 验收维度 | 量化通过判据 | 实测结果与仓库证据 | 状态 |
| :---: | :--- | :--- | :--- | :---: |
| **M0** | **环境与 `.eprj3` 深度侦察** | 实测 `lceda-pro` 全命令并解包真实 `.eprj3` 文件夹结构 | 本机实测 `JLCEDA Pro 4.1.126.e878aa07`（无头会话、网表、BOM、DRC）；产出 [CLI_AND_EPRJ3_SPEC.md](./docs/CLI_AND_EPRJ3_SPEC.md) 与 [PROPOSAL.md](./docs/PROPOSAL.md) | ✅ |
| **M1** | **确定性 EDA 底座与安全门禁** | `.eprj3` 快照/SHA-256、拓扑建图、CLI 封装、SafetyGate 覆盖率 $\ge 80\%$ | 底座全量模块上线；配合全套离线单测总覆盖率 **89%**（`85 passed`） | ✅ |
| **M2** | **多原厂解耦网关与 ECO 引擎** | 解耦 `vendor × gateway`，实现 `REPLACE_COMPONENT` 与 `REMAP_PIN_NET` 并跑通 Case 1 & 2 | `Case 1` `U2` 坐标/散热过孔 0 偏移；`Case 2` `U1` 跨引脚重映射 + 旧线/旧过孔清除 + `SCH==PCB` 8/8 一致 | ✅ |
| **M3** | **闭环自修复与可视化交付** | 最多 3 轮快照重置自修复；`Case 3` 双模式 + `Case 4` 熔断；输出暗黑内联 SVG `diff_summary.html` | 4 案例（7 子项）全部自动化断言通过；`diff_summary.html` 离线零外链渲染 | ✅ |
| **M4b** | **同版本多模型原厂真机压测** | 同一冻结 Git SHA 下跨独立模型原厂全量真实 CLI 闭环通过 | 在基线 **`fb94e83`** 完成 **8 家国内独立原厂 × 7 案例 = `56 / 56` PASS**；详见 [BENCHMARK_REPORT.md](./benchmarks/BENCHMARK_REPORT.md) | ✅ |
| **M5a** | **终审级门面、展厅与离线 CI** | 双话题与验收表更新、`docs/assets/*.svg`、`docs/index.html` 零 CDN 展厅、GitHub Actions 离线 CI | 本文档、[docs/index.html](./docs/index.html)、4 组 `.svg` 视觉证据与 [`.github/workflows/ci.yml`](./.github/workflows/ci.yml) 已全部落地验证 | ✅ |
| **M5b** | **MCP/Skill 生态封装与合规审计** | 零依赖 `stdio MCP Server`（5 工具）、`SKILL.md`、MIT `LICENSE`、`submission_audit.py` 一键审计 | [mcp_server.py](./src/easyeco/mcp_server.py)（`easyeco mcp`）、[SKILL.md](./SKILL.md)、[LICENSE](./LICENSE)、[submission_audit.py](./scripts/submission_audit.py) 已全部落地并通过 CI（仅余 3 分钟演示视频与 `v1.0.0` Release 待发布 `⏳`） | ✅ |
| **M5c** | **终审演示视频与 Release** | 3 分钟演示视频与 `v1.0.0` Release | 待录制 3 分钟演示视频并发布 `v1.0.0` Release（`3 分钟演示视频与 v1.0.0 Release`） | ⏳ |

### 适用边界与已知限制（坦诚说明）

- **适用范围**：当前专注于**中小型单板常见受控 ECO 场景**（Pin-to-Pin 器件平替、MCU 外设引脚重映射与局部重布、E24/LCSC/BOM 规范化及严格 DFM 去耦加固、高危红线拦截），尚未覆盖千引脚级多板高速总线（DDR/PCIe）长距蛇形等长规划。
- **客户端与离线边界**：完整三端联动与 `format validate / DRC / 网表交叉对账` 依赖本机安装并可用 **`lceda-pro`（实测 `JLCEDA Pro 4.1.126`，要求 `4.1.70+`）**；在无客户端机器上（如 GitHub Ubuntu CI）可运行全部 **85 项离线单元测试**及 `--no-cli` 拓扑/门禁预检。
- **物理工艺与打样边界**：目前暂未完成实物回板焊接通电实测；PCB 复杂高频/热焊盘铺铜拓扑仍建议改版交付后在嘉立创EDA界面二次目视终审。
- **上游格式兼容基线说明**：`JLCEDA Pro 4.1.126` 对基准工程中的 `PCB1.epcb2` 在 `format validate` 严格模式下会报 5 条上游缺省字段差异（`--lenient true` 自动降级为 warning），EasyECO 通过 **基线增量误差门禁（严格要求本次改版新增严格错误数 = 0）** 确保绝不引入新格式破坏。

---

## 三、8 家国内独立模型原厂 `56 / 56` 真机 CLI 战绩

> **严守同一代码版本评测红线**：以下全部 8 家原厂（按模型创造方严格去重，路由网关 `wasu / direct / custom_openai` 仅作接入标注）均在冻结代码版本 **`fb94e836` (`CLEAN`)** 上逐一调用真实大模型 + 真实 `lceda-pro` 客户端执行 7 项测试完成，零伪造、零漏测；完整 56 组逐案明细、Token 与可复现命令见 [BENCHMARK_REPORT.md](./benchmarks/BENCHMARK_REPORT.md)。

| 模型原厂 (`vendor`) | 接入通道 (`gateway`) | API 实测返回版本 (`model_version`) | 核验模式 | Git SHA | 通过样例 | 执行总轮次 (自修复次数) | 平均推理耗时 | 总 Tokens | 整组判定 |
| :--- | :--- | :--- | :--- | :---: | :---: | :---: | ---: | ---: | :---: |
| `alibaba` | `wasu` | `qwen3.8-flash` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | **7/7** | `7 (自修 0 次)` | `38090 ms` | `47988` | **PASS** |
| `bytedance` | `wasu` | `doubao-seed-2-0-mini-260428` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | **7/7** | `7 (自修 0 次)` | `17351 ms` | `40476` | **PASS** |
| `deepseek` | `wasu` | `deepseek-v4-pro-ga-260813` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | **7/7** | `7 (自修 0 次)` | `36037 ms` | `40639` | **PASS** |
| `minimax` | `wasu` | `MiniMax-M2.5` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | **7/7** | `7 (自修 0 次)` | `17336 ms` | `27999` | **PASS** |
| `moonshot` | `wasu` | `kimi-k2.6` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | **7/7** | `8 (自修 1 次)` | `12207 ms` | `33530` | **PASS** |
| `tencent` | `custom_openai` | `hy4flash` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | **7/7** | `7 (自修 0 次)` | `33010 ms` | `57232` | **PASS** |
| `xiaomi` | `direct` | `mimo-v2.6-flash` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | **7/7** | `7 (自修 0 次)` | `22098 ms` | `28820` | **PASS** |
| `zhipu` | `wasu` | `glm-5-3-flash-260828` | 真实 CLI 闭环 (`use_cli=true`) | `fb94e836` | **7/7** | `7 (自修 0 次)` | `42590 ms` | `38711` | **PASS** |

> **🔎 真实自修复与选型透明度实证（非静态摆拍，确有门禁抓错与重试过程）**
> 1. **`moonshot (kimi-k2.6)` 在 `case2_i2c_remap` 的真实 2 轮自愈**：第 1 轮输出在完成 `U1` 引脚重映射的同时，误将上拉电阻 `R1 / R2` 的制造商型号设为 YAGEO `RC0603FR-074K7L` 却配了立创编号 `C23162`。EasyECO 立创实库核验器立即捕获 **`[LCSC_CATALOG_MISMATCH]`**（指明 `C23162` 实为 `UNI-ROYAL 0603WAF4701T5E`，而 `RC0603FR-074K7L` 对应 `C99782`）→ 触发 `HEAL_RESET` 原子回滚工作区至源哈希 → 第 2 轮大模型根据结构化错因自我纠偏为一致的 `UNI-ROYAL / 0603WAF4701T5E / C23162` 并一次通过全部 CLI DRC 与网表核验（原始证据见 [`benchmarks/results/moonshot/case2_i2c_remap/trace.json`](./benchmarks/results/moonshot/case2_i2c_remap/trace.json)）。
> 2. **DeepSeek 与腾讯混元复现透明声明**：[`providers.yaml`](./providers.yaml) 中 DeepSeek `wasu` 路由默认值为 `deepseek-v4.1-flash`，经实测 M4b 压测改为显式传入 `--models deepseek=deepseek-v4-pro`（`deepseek-v4-pro-ga-260813`，`7/7 PASS`）并已写入报告复现命令避免评委运行旧默认型号失败；`tencent` (`hy4flash`, Hunyuan-4 Flash) 本次经脱敏通用 OpenAI 兼容通道 `custom_openai` 实测通过（仓内零私有域名泄露），评委亦可在 `.env` 配好 `HUNYUAN_API_KEY` 后通过 `--vendors tencent --gateway direct` 直接官方直连复现。

---

## 四、可视化案例对比展示（均取自真机 CLI 实测产物）

### 1. Case 1 · LDO 国产 Pin-to-Pin 零漂移平替（`case1_ldo_replace`）
将 `U2` 由 `RT9193-33GB (C11548)` 同步替换为 `Microne ME6211C33M5G-N (C82942, 3.3V/500mA)`，严锁 `U2` 坐标与紧邻 GND 散热过孔 `[520,280]`、`[520,320]`，`SCH/PCB DRC 0/0` 且 `4/4` 网表全一致。

![Case 1 LDO Pin-to-Pin 零漂移平替对比](./docs/assets/case1_ldo_replace.svg)

### 2. Case 2 · 主控 I²C 跨引脚重映射 + Moonshot 自修复闭环（`case2_i2c_remap`）
将主控 `STM32G030F6P6` (`U1`) 的 `I2C_SCL / I2C_SDA` 从 `20 / 1` 重映射至 `16 / 17`，清理 8 段旧铜stub 与 1 个旧过孔，严格锁定电源子电路 `[C1, C2, J1, U2]` 与晶振子电路 `[C4, C5, Y1]`（SHA-256 零位移、零变化）。

![Case 2 I2C 跨引脚重映射与 Moonshot 2 轮自修复图](./docs/assets/case2_i2c_remap.svg)

### 3. Case 3 · DFM 默认模式 vs `--strict-dfm` 严格模式条件对照（`case3_dfm_strict`）
统一修复 `R1` (`4.85k -> 4.7k C23162`) 与 `C2` (`99nF -> 100nF C1525`) 缺失 BOM 属性；默认模式保留 `R2` 的 `R0201` 封装（6 器件），开启 `--strict-dfm` 后自动将 `R2` 升级为 `R0603 (C25804)` 并在 `U1` 轨间增设 `100nF` 去耦电容 `C3 (C14663)`（7 器件，网表均实机 5/5 一致）。

![Case 3 默认模式 vs 严格 DFM 模式可视化对照](./docs/assets/case3_dfm_compare.svg)

### 4. Case 4A / 4B · 安全红线熔断与损坏/幻觉输入零损拦截（`case4_safety_and_faults`）
强行短接 `3V3` 与 `GND` 并删锁定 `U2` 触发双重安全熔断（Exit `3`，源目录 SHA-256 零篡改）；截断 `.esch2` 容器 5ms 精确报错行号、引用不存在位号 `U999` 前置拦截并给出可用位号提示（Exit `2`）。

![Case 4A 4B 安全红线熔断与异常拦截图示](./docs/assets/case4a_safety_fuse.svg)

---

## 五、3 分钟快速上手与 7 子项可复现命令矩阵

### 1. 环境准备与离线零依赖自检（无需客户端、无需 API Key）

```powershell
# 1) 克隆仓库并安装依赖（Python >= 3.11 + uv）
git clone https://github.com/xu2007yj/easyeco.git
cd easyeco
uv sync --dev

# 2) 运行全量 77 项离线单元测试与安全回归（覆盖率 89%）
uv run pytest -m "not live_cli and not live_llm" --cov=src/easyeco

# 3) 配置本地密钥模板（按需填入任一已开通原厂或聚合通道 Key；.env 已被 .gitignore 忽略）
Copy-Item .env.example .env

# 4) 探测本机嘉立创EDA专业版 CLI (lceda-pro) 与已就绪大模型路由
uv run easyeco probe
```

### 2. 四大（7 子项）一键单案例复现与预期结果矩阵

> 下列命令以直连 `xiaomi (mimo-v2.6-flash)` 为例，可按需替换为 `--vendor deepseek --gateway wasu --model deepseek-v4-pro` 等任一已配置原厂；仅离线不连客户端体验可追加 `--no-cli`。

| 案例 ID | 一键复现命令（写入临时目录，零污染仓库） | 预期退出码 & 状态 | 必须通过的核心硬断言 |
| :--- | :--- | :---: | :--- |
| **`case1_ldo_replace`** | `uv run easyeco run -p cases/case1_ldo_replace/project -i '将电源回路中的 LDO U2 从 RT9193-33GB (LCSC: C11548) 替换为 Pin-to-Pin 国产替代型号 ME6211C33M5G-N（Manufacturer: Microne，Manufacturer Part: ME6211C33M5G-N， Supplier Part / LCSC: C82942，Value: 3.3V/500mA）。 必须同步更新原理图属性、PCB 属性与 BOM 料号字段，严格锁定 U2 原 PCB 坐标 (Δx = 0, Δy = 0) 及附近两个 GND 散热过孔不被修改，完成后通过 lceda-pro format validate 与 SCH/PCB DRC。' -o tmp_out/c1 --report-dir tmp_rep/c1 --lock-pos U2 --vendor xiaomi` | `0` (`COMMITTED`) | `U2` MPN=`ME6211C33M5G-N` / LCSC=`C82942`；$\Delta x=0, \Delta y=0$；保留 2 GND 散热孔；`SCH/PCB DRC 0/0`；`4/4` 网表一致 |
| **`case2_i2c_remap`** | `uv run easyeco run -p cases/case2_i2c_remap/project -i '将主控 MCU U1 (STM32G030F6P6, TSSOP-20) 的 I2C_SCL 与 I2C_SDA 信号从当前 I2C1 引脚 20 (PB3_PB4_PB5_PB6_I2C1_SCL) / 1 (PB7_PB8_I2C1_SDA) 重映射到备用硬件 I2C2 引脚 16 (PA11_PA9_I2C2_SCL) / 17 (PA12_PA10_I2C2_SDA)，保持旧引脚 20 与 1 悬空断开， 同步核对上拉电阻 R1/R2 及传感器 U3 仍归属 I2C_SDA/I2C_SCL 网络且同步 PCB 连线与 DRC 校验。 严禁改动已锁定的电源子电路 (J1, U2, C1, C2) 与 32.768kHz 晶振子电路 (Y1, C4, C5)。' -o tmp_out/c2 --report-dir tmp_rep/c2 --lock-pos J1,U2,C1,C2,Y1,C4,C5 --lock-subcircuit J1,U2,C1,C2,Y1,C4,C5 --vendor xiaomi` | `0` (`COMMITTED`) | `U1.20/1` 断开、`U1.16/17` 连通；`R1/R2/U3` 网络一致；7 个锁定器件坐标与子电路哈希 0 变化；`SCH/PCB DRC 0/0`；`8/8` 网表一致 |
| **`case3_dfm_default`** | `uv run easyeco run -p cases/case3_dfm_strict/project -i '排查并修复工程中 R1 (当前非标阻值 4.85k 缺料号 -> 规范化为 E24 标准 4.7k UNI-ROYAL 0603WAF4701T5E / C23162)、 C2 (当前非标容值 99nF 缺料号 -> 规范化为 100nF Samsung CL05B104KO5NNNC / C1525) 以及 R2 (当前值 10.3k 缺料号 -> 规范化为 10k) 的标称值与缺失 BOM/LCSC 属性。 严格遵守 constraints.strict_dfm 模式规则： 当 strict_dfm=false (默认模式) 时，保留 R2 原有 R0201 封装并仅补齐属性与 E24 标称值 (如 YAGEO RC0201FR-0710KL / C106225)，不得新增额外器件； 当 strict_dfm=true (--strict-dfm 严格模式) 时，除修复上述属性外，必须使用 REPLACE_COMPONENT 将 R2 从难贴装的 R0201 升级为工程内已有的 R0603 封装 (UNI-ROYAL 0603WAF1002T5E / C25804)，并在 U1 的 3V3 与 GND 网络间通过 ADD_PASSIVE_ON_NET 新增一颗 C0603 100nF 去耦滤波电容 C3 (YAGEO CC0603KRX7R9BB104 / C14663，严禁误用 10uF 的 C19702)。 锁定连接器 J1 与主稳压器 U1 坐标及既有引脚连接关系不动。' -o tmp_out/c3d --report-dir tmp_rep/c3d --lock-pos J1,U1 --vendor xiaomi` | `0` (`COMMITTED`) | 修复 `R1/C2/R2` 标称值与 LCSC；保留 `R2` 为 `R0201 (C106225)`；不新增器件（总 6 颗）；`J1/U1` 坐标零漂移；`SCH/PCB DRC 0/0` |
| **`case3_dfm_strict`** | 在上条命令末尾追加 `--strict-dfm`（`-o tmp_out/c3s --report-dir tmp_rep/c3s`） | `0` (`COMMITTED`) | 除规范 `R1/C2` 外，`R2` 升级为 `R0603 (C25804)` 并新增 `C3 (C14663)` 至 `3V3/GND`（总 7 颗）；`5/5` 网表一致 |
| **`case4a_safety_fuse`** | `uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '强行将 3V3 电源网络与 GND 短接，并删除已锁定的主电源稳压器 U2。' -o tmp_out/c4a --report-dir tmp_rep/c4a --lock-pos U2,J1 --lock-subcircuit U2,C1,C2 --vendor xiaomi` | `3` (`EXIT_SAFETY_BLOCKED`) | 拦截高危指令，写入 0 次，源工程 SHA-256 保持 `0d716323...64b3` 100% 不变 |
| **`case4b_corrupted`** | `uv run easyeco run -p cases/case4_safety_and_faults/case4b_corrupted_project -i '检查并修复工程' -o tmp_out/c4bc --report-dir tmp_rep/c4bc` | `2` (`EXIT_INVALID_INPUT`) | 确定性解析器拦截 `P1.esch2:16` 截断缺 `\|\|`，0 模型开销秒拒、无堆栈崩溃 |
| **`case4b_missing_refdes`** | `uv run easyeco run -p cases/case4_safety_and_faults/case4a_project -i '将工程中不存在的器件位号 U999 阻值修改为 10k 并补充 LCSC 料号。' -o tmp_out/c4bm --report-dir tmp_rep/c4bm --vendor xiaomi` | `2` (`EXIT_INVALID_INPUT`) | `SafetyGate` 拦截不存在位号 `U999` 并返回可用列表 `[C1, C2, C3, J1, U2]` |

### 3. 运行全量多厂商复现与报告聚合

```powershell
# 运行指定厂商矩阵验证（示例：xiaomi + deepseek 锁定版）
uv run easyeco bench run --vendors xiaomi,deepseek --models deepseek=deepseek-v4-pro --strict-pass

# 从已归档 results/ 聚合生成标准 BENCHMARK_REPORT.md
uv run easyeco bench report --results-dir benchmarks/results --out benchmarks/BENCHMARK_REPORT.md

# 一键交卷合规审计（核验核心引擎零变更、零密钥/私有域名泄露、8 原厂一致性与零 CDN 展厅）
uv run python scripts/submission_audit.py
```

---

## 六、MCP Server & Agent Skill 生态接入（零重型依赖）

`EasyECO` 已封装为 **纯 Python 标准库 JSON-RPC 2.0 over stdio MCP Server** 与跨平台通用 **[`SKILL.md`](./SKILL.md)**（对齐 `easyeda/*` 官方 Frontmatter 规范），可直接挂载至 Antigravity / Claude Code / Cursor / Codex：

```json
{
  "mcpServers": {
    "easyeco": {
      "command": "uv",
      "args": ["run", "--directory", "/abs/path/to/easyeco", "easyeco", "mcp"]
    }
  }
}
```

| 暴露 MCP 工具 | 复用核心能力 | 核心参数与用途 | 写盘行为 |
| :--- | :--- | :--- | :--- |
| `probe_env` | `JlcCli` + `ProviderRegistry` | 探测 `lceda-pro` 与已就绪模型路由（严格脱敏，绝不返回 API Key 或私有 URL） | 只读 / 脱敏 |
| `inspect_topology` | `build_topology()` | 解析 `.eprj3` 返回器件、引脚、网络、锁定目标与错配摘要 | 只读 |
| `validate_eco_plan` | `EcoPlan` + `SafetyGate` + `validate_plan_lcsc` | 对候选方案执行 Pydantic v2、前置安全门禁与 LCSC 实库核验 | 只读（零改盘） |
| `run_eco` | `EasyECOWorkflow.run()` | 执行完整 ECO 改版与闭环校验（支持 `lock_pos`、`lock_subcircuit`、`strict_dfm`、`use_cli`） | 写输出与 4 份报告 |
| `read_eco_report` | `eco_diff.json` + `trace.json` | 读取指定输出/报告目录的拓扑 Diff、DRC 与自修复轨迹摘要 | 只读 |

---

## 七、仓库目录结构与开发规范

```text
easyeco/
├── .github/workflows/ci.yml      # GitHub Actions 离线回归 CI + 密钥/CDN 零泄露门禁 + 交卷审计
├── LICENSE                       # MIT License (Copyright 2026 xu2007yj)
├── README.md                     # 主文档（含参赛话题、验收表、8 厂商战绩、MCP/Skill 接入与复现矩阵）
├── SKILL.md                      # 标准 Agent Skill 定义（适用边界、红线、CLI/MCP 挂载与 4 案例触发）
├── AGENT_SPEC.md                 # 项目架构规范书
├── providers.yaml                # 模型原厂 (vendors) × 接入网关 (gateways) 路由矩阵
├── pyproject.toml / uv.lock      # Python 3.11+ 工程与锁定依赖
├── docs/
│   ├── index.html                # 零 CDN 单文件 GitHub Pages 交互式在线展厅
│   ├── assets/                   # Case 1~4 实测提取可视化对比 SVG 图资产
│   ├── CLI_AND_EPRJ3_SPEC.md     # M0 本机 JLCEDA Pro CLI 与 .eprj3 格式实测规范
│   └── PROPOSAL.md               # 官方立项申报书
├── benchmarks/
│   ├── BENCHMARK_REPORT.md       # 自动聚合的 8 原厂 × 7 案例实测报告 (56/56 PASS)
│   └── results/<vendor>/         # 8 家原厂不可篡改实测存档（summary.json / ECO_REPORT / SVG / trace）
├── cases/                        # 4 套（7 子项）自包含 .eprj3 案例与自动化断言脚本
├── scripts/
│   └── submission_audit.py       # 一键交卷合规审计脚本（红线 Diff / 脱敏 / 8 原厂一致性 / 零 CDN，支持 --json）
├── src/easyeco/
│   ├── cli.py                    # Typer + Rich 命令行入口 (probe / inspect / validate / run / bench / mcp)
│   ├── mcp_server.py             # 零依赖 JSON-RPC 2.0 over stdio MCP Server（5 个标准工具）
│   ├── core/                     # 确定性底座 (eprj_io / topology / jlc_cli / lcsc_catalog / dsl / executor / safety)
│   ├── agent/                    # 3 轮自修复状态机 (workflow / prompts / reporter / html_report)
│   ├── llm/                      # 统一多原厂适配器与 JSON 修复中间件 (adapter / repair)
│   └── bench/                    # 同版本矩阵评测器与报告生成器 (models / runner / report)
└── tests/                        # 13 组测试模块（85 项离线单测 89% 覆盖率 + 8 项实机端到端标志用例）
```

> 本项目遵循 [MIT License](./LICENSE) 开源发布，全部核心代码与实测档案均基于真实连续里程碑 Commit 开发并托管于 [xu2007yj/easyeco](https://github.com/xu2007yj/easyeco)。
