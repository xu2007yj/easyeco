# CLI 与 .eprj3 实测事实规范书（M0 Fact Specification）

> **生成阶段**：M0（Phase 0 Gate）  
> **实测时间**：2026-12-06  
> **实测原则**：本文档全部结论均来自本机实测输出，不依赖记忆或二手转述；后续 M1~M3 解析器、CLI 封装器与校验器必须以本文档为工程实现依据。

---

## 1. 本机基础环境实测

| 组件 | 实测结果 | 备注 |
| :--- | :--- | :--- |
| **操作系统** | Windows (x64) | 路径在传给 CLI/JS 前统一转为正斜杠 `/` |
| **Python 管理器** | `uv 0.11.26 (396ef7ce4 2026-06-30 x86_64-pc-windows-msvc)` | 可直接隔离管理 `.venv` |
| **Python 版本** | `Python 3.11.15`（`uv` 已安装）；另有 `3.14.6` 与系统 `3.9.13` | `EasyECO` 锁定 `uv` + `Python 3.11.15` |
| **Git** | `git version 2.54.0.windows.1` | 已配置远程 `github.com/xu2007yj/easyeco` |
| **嘉立创EDA 专业版** | `JLCEDA Pro 4.1.126.e878aa07`（buildId: `v41.2.1-jlc-sa-win-x64.6`） | 可执行文件：`C:/Users/xu/AppData/Local/Programs/lceda-pro/lceda-pro.exe`（已在 `PATH` 中） |

---

## 2. 嘉立创EDA CLI (`lceda-pro`) 实测能力与踩坑

### 2.1 子命令全集（`lceda-pro --help` 实测）

> **重要语法修正**：帮助树中将命令组写为 `mode/`、`session/`、`doc/`、`format/`，但实际 CLI 调用必须使用**空格分隔**（例如 `lceda-pro mode query`），传入斜杠会报错 `UNKNOWN_COMMAND: Unknown command: mode/query`。

| 命令 | 实测返回 / 行为 | 说明与约束 |
| :--- | :--- | :--- |
| `lceda-pro doctor` | `{"ok":true,"value":{"endpoint":"JLCEDAProeebf38dd","connected":true,"bridgeVersion":"4.1.126.e878aa07","versionMatch":true,"resultChannel":true}}` | 探测本地桥接服务是否在线及版本是否匹配 |
| `lceda-pro mode query` | `{"ok":true,"value":{"mode":"ONLINE"}}` | 查询全局运行模式：`ONLINE` / `OFFLINE` / `HALF_OFFLINE` |
| `lceda-pro mode switch` | — | 仅支持 `offline` ↔ `half_offline`；当前为 `ONLINE` 时不可切换，且切换为全局生效 |
| `lceda-pro session list` | 返回会话列表（含 `sessionId`、`renderId`、`status`、`headless`、`origin`、`path`、`title`） | `origin: "user"` 为用户窗口，**严禁调用 `close`/`abort` 干扰** |
| `lceda-pro open --path <p> --headless true` | `{"ok":true,"value":{"sessionId":"...","renderId":3,"path":"...","headless":true}}` | **实测关键发现**：即使客户端主窗口处于 `ONLINE` 模式，用 `--path <dir/name.eprj3> --headless true` 仍可打开独立半离线会话（`isHalfOfflineMode: true`）且不影响用户 `ONLINE` 窗口 |
| `lceda-pro session close --session <id> --destroy true` | `{"ok":true,"value":{"sessionId":"...","status":"closed","headless":true}}` | 每次 CLI 创建的会话必须在 `finally` 中 `--destroy true` 释放；`session list` 会保留 `status:"closed"` 历史条目 |
| `lceda-pro invoke --session <id> --code-file <js> [--timeout ms]` | 在编辑器命令空间执行异步 JS 函数体，返回 `{"ok":true,"value":...}` | 超过 ~32KB 命令行限制会触发 `ENAMETOOLONG`，**`jlc_cli.py` 必须一律走 `--code-file` 传代码** |
| `lceda-pro doc api [--class-name ...] [--method-name ...] [--search ...]` | 返回编辑器静态 `eda.*` API 权威文档 | `SCH_SourceDrc` 等 `@alpha` 类帮助会报 `DOC_QUERY_FAILED`，是否可用以运行时探测为准 |
| `lceda-pro doc format [--class-name ...] [--search ...]` | 返回 `.eprj3` / `.esch2` / `.epcb2` 权威格式字段表与注释 | 例如 `TMSchComponent`、`TSchAttr`、`TPcbPad`、`TNet`、`TPcbAttr` |
| `lceda-pro format validate --file <path> [--lenient true]` | 校验完整流式文件结构、JSON、头、必填字段与跨记录引用 | **嵌套校验陷阱**：即使存在错误，顶层 `ok` 仍可为 `true`，必须检查 `value.ok` 与 `value.summary.error` |
| `lceda-pro --mcp stdio \| http` | 支持本地 stdio / stateless HTTP MCP 模式 | M1 底座优先走子进程 CLI + JSON envelope 以保证确定性与超时可控 |

### 2.2 Windows / PowerShell 与异步加载关键踩坑（M1 必须封装规避）

1. **PowerShell stdout 捕获陷阱**：
   - 官方 CLI 明确声明 PowerShell 中 `$x = & lceda-pro ...` 会得到空字符串；Python `subprocess.run(..., capture_output=True)` 直接走 OS 管道读取二进制流不受 PowerShell 影响，但在 PowerShell 人工调试时必须使用 `| Out-String` 或重定向文件。
2. **`open --headless true` 异步加载竞态**：
   - **实测发现**：`open` 返回 `sessionId` 时工程树尚未加载完成。在刚打开的会话内立即调用 `await eda.dmt_Project.waitForReady(undefined, 30000)` 实测返回 `{"ready": false}` 且 `getCurrentProjectInfo()` 仍为空（529ms 即返回）。
   - **已验证稳定做法**：进入 `invoke` 后循环轮询 `await eda.dmt_Schematic.getAllSchematicPagesInfo()` / `await eda.dmt_Pcb.getAllPcbsInfo()`（间隔 500~750ms，最多 40 次），待返回非空数组后再执行后续 `openDocument`、`waitForDocumentReady`、`getNetlistFile`、`sch_Drc.check`、`pcb_Drc.check` 与 `save`。
3. **跨窗口输出解析**：
   - `jlc_cli.py` 解析 stdout 时需容错处理前导空白或非 JSON 警告行，精确提取 JSON envelope 并同时校验顶层 `ok` 与 `invoke` 业务返回值 / `format validate` 的 `value.ok`。
4. **实测已跑通的端到端校验能力（在临时 `blink.eprj3` 工程上实测通过）**：
   - `eda.sch_ManufactureData.getNetlistFile('netlist', 'JLCEDA')`：成功导出完整 JSON 网表（3 器件 / 6 引脚 / 3 网络：`CTRL`、`GND`、`LED_A`）。
   - `eda.sch_Drc.check(false, false, false)`：成功返回 `{"passed":true,"counts":{"fatalError":0,"error":0,"warn":0},"total":0,"violations":[]}`。
   - `eda.pcb_Drc.check(true, true, false)` 与 `eda.pcb_Net.getNetlist()`：成功在 headless 会话运行并返回值（`pcbDrc: false`，`pcbNetLen: 3981`）。
   - `eda.sch_Document.save()` / `eda.pcb_Document.save()`：成功落盘回 `.eprj3` 文件夹工程。
   - **`sch_ManufactureData.getBomFile` / `pcb_ManufactureData.getBomFile`（M2 实测修复）**：`doc api` 查明签名为 `getBomFile(fileName, fileType)`；`fileType='csv'` 实际返回 **UTF-16LE（`0xff 0xfe` BOM）制表符分隔 TSV**（含列 `No. | Quantity | Comment | Designator | Footprint | Value | Manufacturer Part | Manufacturer | Supplier Part | Supplier`），读取时必须按 `utf-16le` 解码（M0 初测因误传 `0` 参数报 `o is not iterable` 已查清）。

---

## 3. 真实 `.eprj3` 工程格式结构实测（推翻“单文件归档”假设）

### 3.1 关键架构修正

原规范假设 `.eprj3` 是类似 zip 的压缩归档，但经本机 `JLCEDA Pro 4.1.126` 实测与样例解包确认：

- **`.eprj3` 是“文件夹工程（Folder Project）”**：`open --path <dir>/<name>.eprj3` 指向工程目录中的索引 JSON 文件，编辑器与磁盘目录保持**双向实时同步**。
- 为兼容竞赛可能传入的 `.zip` 打包目录或文件夹工程，M1 `eprj_io.py` 应统一抽象：
  - 若输入是目录（含 `*.eprj3` 索引文件）：直接作为文件夹工程创建临时快照目录并递归计算目录内容级 SHA-256。
  - 若输入是包含 `.eprj3` 文件夹工程的 `.zip` 归档：解包到临时工作区后执行相同操作，并在落盘时输出标准结构（同时支持目录与打包导出）。

### 3.2 真实目录树（以实测 `blink.eprj3` 为例）

```text
<project_dir>/
├── blink.eprj3                   # JSON 索引文件（format: "folder"）
├── sch/
│   └── Schematic1/
│       ├── Schematic1.ecfg       # DOCHEAD(SCH) + META (+ 可选 RULE)
│       ├── Schematic1.evar       # 变量文件（默认可为空文件）
│       └── P1.esch2              # 原理图图页容器（多文档流）
└── pcb/
    └── PCB1.epcb2                # PCB 容器（多文档流）
```

### 3.3 索引文件（`<name>.eprj3`）核心结构

- 顶层包含 `name`、`format: "folder"`、`pcb_count`、`owner_uuid`、`profile` 等字段。
- `profile` 索引映射表：
  - `boards[uuid]` → 板子 `uuid` / `title` / `zIndex`
  - `schematics[uuid]` → 原理图 `uuid` / `name` / `board`
  - `sheets[uuid]` → 图页 `uuid` / `title` / `schematic_uuid` / `zIndex`
  - `pcbs[uuid]` → PCB `uuid` / `title` / `board`
  - `panels` / `blockSymbols` / `simSchematics` / `simulations` / `owner`
- **一致性硬约束**：`profile` 中登记的 `schematic` / `sheet` / `pcb` `uuid` 必须与 `.ecfg` / `.esch2` / `.epcb2` 中主文档 `DOCHEAD.uuid` 严格一致。

### 3.4 容器文件行级流格式（`.esch2` / `.epcb2` / `.ecfg`）

每行一条记录，由 `||` 分隔外层信封与内层实体，行尾以 `|` 结束（空内层写作 `|||`, 尾行可无末尾分隔符）：

```text
{"type":"TYPE","ticket":N,"id":"..."}||{body}|
```

**严禁按所有 `||` 暴力 split**（字符串值内部可能包含 `||`），解析器必须只按**第一个 `||`** 分割：

1. **多文档结构**：一个 `.esch2` / `.epcb2` 文件串联多个子文档，每个子文档以 `DOCHEAD` 行开头：
   - `.esch2`：嵌入的 `SYMBOL` / `DEVICE` / `FOOTPRINT` 文档 → 最后一段是 `SCH_PAGE` 主文档。
   - `.epcb2`：嵌入的 `SYMBOL` / `FOOTPRINT` / `DEVICE` 文档 → 最后一段是 `PCB` 主文档。
   - 因此按 `docType` 解析时必须先按 `DOCHEAD` 切分文档块，只修改目标文档块内的记录，保留其余嵌入式文档块不变或按需联动更新。
2. **`ticket` 与 `id` 规则**：
   - 文档内 `(ticket, id)` 必须唯一；新增记录取当前文档 `max(ticket) + 1`。
   - 单例记录使用固定或键值型 `id`：如 `META`、`CANVAS`、`["NET", "<netName>"]`、`["PAD_NET", "<compId>", "<padNum>", "<padElemId>"]`、`["LAYER", 1]`。
3. **关键记录耦合不变量（`doc format` 权威核实）**：
   - **`COMPONENT` ↔ `ATTR` 生命周期耦合**：在 `SCH_PAGE` 与 `PCB` 中，器件属性（`Designator`、`Name`、`Footprint`、`Manufacturer`、`Supplier Part`、`Unique ID` 等）存在独立 `ATTR` 行上，`ATTR.parentId` 指向所属 `COMPONENT.id`（且在 PCB 中 `TPcbAttr.id` 为 `<父元件 id><属性局部 id>` 复合 ID，并同时兼容 `groupID` 与历史 `groupId`）。增删器件必须成组增删其 `ATTR`（PCB 侧还需同步处理 `PAD_NET`）。
   - **线上 JSON 字符串编码**：`TMSchComponent.attrs` 中的 `DeviceName`、`Devices`、`SymbolName`、`Symbols`、`FootprintName`、`Footprints` 在磁盘行中是**JSON.stringify 后的字符串**，修改后写回必须保持字符串形式而非裸 JSON 对象。
   - **网络拓扑建模**：
     - 原理图侧：引脚连接关系由引脚绝对坐标（`COMPONENT` 位置/旋转/镜像 + `SYMBOL` 内 `PIN` 坐标）与 `WIRE` + `LINE`（`LINE.lineGroup == WIRE.id`）端点重合及导线上的 `ATTR(key="NET")` / 电源网络符号（`docType: 18`）共同决定；**注意原理图坐标单位为 `0.01 inch`（`10 mil`），Y 轴向上（`blink` 中 Y 坐标随编辑器/生成约定可能带正负号，须以实际 `SCH_PAGE` 图元坐标与 `SCH_SourcePin.getGeometry` 实测为准）**。
     - PCB 侧：焊盘网络连接存储在 `PAD_NET` 记录中（`padNet` 必须引用已在 `PCB` 主文档注册的 `NET` 行，且所有命名 `NET` 行必须插在空网络 `["NET",""]` 之后、第一个 `PAD_NET` 之前）；坐标单位为 `1 mil`。
   - **Schema 演进差异与前置清障实测（`JLCEDA Pro 4.1.126` 实证）**：
     - **原理图 `.esch2`**：原 `easyeda-eprj3` 图框模板（`Drawing-Symbol_A4`）带有一个未内联 `BLOB` 的图片占位符 `OBJ id="e727"`（`blob:56eab000776c877d1322f55b5cf782d47e0f458623dfd2bbcc2fb4c34ddd8233`），导致 `format validate` 报错 `REF_DANGLING`（`error: 1`）；同时 `SCH_PAGE` 缺少 `CANVAS` 行报 `COMPANION_MISSING`（`warning: 1`）。清除悬空 `OBJ` 并补齐 `CANVAS` 后，`.esch2` 在**严格模式（无 `--lenient`）**下实测达到 `ok: true, error_count: 0, warning_count: 0`。
     - **PCB `.epcb2`（上游 CLI 自身行为实证）**：在全新隔离会话调用客户端自身 `eda.dmt_Pcb.createPcb()` + `eda.pcb_Document.save()` 生成空白 `PCB2.epcb2`，对其运行不带 `--lenient` 的严格 `format validate` 仍稳定报告相同的 5 个 `SCHEMA_REQUIRED`（`PREFERENCE.preferenceConfig` 及 `PRIMITIVE` `DRC`/`PROHIBITEDREGION`/`BOARDSHAPE`/`PARTITION` 缺 `display`），传入 `--lenient true` 后全部降级为 warning 且 `value.ok == true, error == 0`。证实该 5 项属 `JLCEDA Pro 4.1.126` 上游写盘缺省差异而非样例损坏；Case 1 / Case 2 所有样例均在清理后保证 `--lenient true` 下 `errors: 0`、且 `.esch2` 与 `.ecfg` 严格模式 `errors: 0`。

---

## 4. 对 M1~M3 实现架构的指导结论

1. **双通道互补策略**：
   - **通道 A（确定性磁盘解析 + 补丁执行器）**：解析 `.eprj3` 索引与 `.esch2`/`.epcb2` 多文档流构建精确拓扑图，对器件属性、BOM 字段、网络绑定执行原子级补丁与快照回滚。
   - **通道 B（`lceda-pro` CLI 验证与 Source/Canvas 协同）**：在 M2/M3 执行后通过 `open --headless true` + `invoke` 运行网表导出与 `SCH_Drc`/`PCB_Drc` 校验；对于复杂原理图导线/引脚重映射等操作，可结合经过验证的 `SCH_Source*`（`SCH_SourcePrimitiveComponent` / `SCH_SourcePrimitiveAttribute` + `waitForPersistReady`）或确定性图元修改保证 100% 编辑器一致。
2. **安全门禁落地（`safety.py`）**：
   - 在任何落盘前，基于 `CircuitTopologyGraph` 检查：电源/地短接（含同名网表合并、不同源网合并到 `GND`）、`LOCKED` 区域/器件坐标变化（$\Delta x \neq 0$ 或 $\Delta y \neq 0$）、无效 `refdes`/`pin`/`net` 引用，触线立即阻止写入并回滚快照。
