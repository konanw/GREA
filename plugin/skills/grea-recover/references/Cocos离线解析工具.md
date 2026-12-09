# Cocos 离线解析工具

> **用途**：说明 cocos_assets 与 cocos_modules 对 Creator 2.4/3.x 资源、序列化（含 CCON）和 JavaScript 模块的离线解析范围与报告解释。  
> **何时阅读**：需要离线读取 Cocos Creator 包结构或模块证据时阅读。  
> **所属技能**：`grea-recover`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 命令与工具

本页涉及的 GREA 入口如下。“说明”列摘自命令帮助、核心操作合同与工具登记（保留英文原文）；参数以 `grea commands <模块> <动作>` 或 `grea system describe-tool` 的实际输出为准。

| 入口 | 类型 | 说明 |
| --- | --- | --- |
| `describe_tool` | 核心操作 | Read one registered tool contract, effects, command and limitations. |
| `list_tools` | 核心操作 | List the complete registered provider/helper inventory, including unavailable entries. |
| `run_tool` | 核心操作 | Run one exact registered command with explicit argv and a new log directory; preserve nonzero/timeout/partial outcomes. Does not grant approval or assert gam… |
| `cocos_assets`（`grea system describe-tool`） | 登记工具 | Cocos 2.4 compiled-v1 / explicit pack and selected bundle import assets; explicit Creator 3.4.1 index/CCON JSON v1 (no CCONB or curve execution) |
| `cocos_modules`（`grea system describe-tool`） | 登记工具 | ECMAScript 2020 literal loader tables; obfuscated factory candidates remain partial |

## Cocos 离线结构解析与模块证据

此参考限定 `cocos_assets` 与 `cocos_modules` 的可观察输出。工具只读取明确选择的文件，在完整预检后写入不存在的候选目录；不会运行来源 JavaScript、创建 Unity 资产或证明玩法与渲染一致。原项目脚本和原始证据仍由项目持有。

从已安装 GREA 根目录使用统一执行层。先用 `list-tools` 和 `describe-tool` 确认当前版本、依赖与参数，再通过 `run-tool` 调用工具；安装 Skill 本身不会额外安装 Node：

```sh
grea describe-tool '{"tool_id":"cocos_assets"}'
grea --request - system run-tool <<'JSON'
{"tool_id": "asset", "arguments": ["cocos-assets", "--input", "/absolute/source.json", "--output", "/absolute/new-candidate", "--adapter", "cocos-2.4-compiled-v1"], "run_dir": "/absolute/new-run"}
JSON
```

### `cocos_assets`：Creator 2.4 离线子集

版本 0.1.0 使用 GREA 自带 Python，不增加第三方依赖。仅显式支持 `cocos-2.4-compiled-v1`（header=1、11 段）、共享表 pack 和 Texture2D pack，不承诺兼容所有 Creator 2.4 变体。UUID 只接受标准 36 字符或压缩 22 字符形式；其他身份编码拒绝。自定义 payload/内联值保留类型标签，不表示引擎语义已完整恢复。实例和资源引用保持 `__id__`、`__uuid__` 数据形式，不成为生产运行时对象。

bundle 模式使用 `--config /absolute/bundle/config.hash.json --asset-index N`；索引可重复，最多 64 项。配置中的 import version 精确选择文件；无 version 时仅在唯一匹配时继续。pack 的 `pack_section_ordinal` 与 `asset_index` 分开记录。Texture pack 必须显式指定 `--pack-adapter cocos-2.4-texture-pack-v1`，不会按数组长度猜格式。native 二进制资源不在本工具范围。

### `cocos_modules`：JavaScript 静态语法证据

0.1.0 是可选 AST 工具，需本机 Node 与锁定 Acorn 8.15.0。只有维护或明确采用该工具时，才在已安装 GREA 产品根目录执行：

```sh
npm ci --prefix tools/cocos --ignore-scripts --no-audit --no-fund
grea --request - system run-tool <<'JSON'
{"tool_id": "source", "arguments": ["cocos-modules", "--input", "/absolute/game.js", "--output", "/absolute/new-index", "--adapter", "browserify-table-v1"], "run_dir": "/absolute/new-run"}
JSON
```

| adapter | 可提取范围 |
| --- | --- |
| `browserify-table-v1` | 三参数函数调用的字面量模块表；保留工厂原始字节、依赖和字面量 RF 语法 |
| `define-browserify-v1` | 同类模块表，但位于明确的 define 包裹函数内 |
| `define-factory-candidates-v1` | 动态拼表表达式中的赋值函数候选；不猜名称、表归属、动态依赖或 RF，结果始终为 partial |

Creator 3.4.1 的 `system-register-v1` 与 CCON 独立适配子集见 [Creator 序列化与 CCON 证据](#creator-序列化与-ccon-离线证据)。

### 预算、报告与解释

- 单文件默认读取预算 32 MiB，可显式降低，上限 256 MiB；bundle 每个来源最多 32 MiB、合计 64 MiB。候选数据文件总量最多 64 MiB，可用 `--max-output-bytes` 降低。
- AST 子进程限时 30 秒，V8 堆 256 MiB，且有节点数和深度限制。预算用于可靠性约束，不把 Node VM 当作安全隔离机制。
- 报告包含 schema/tool/implementation 版本、source format、来源 SHA/字节数、选择项、输出 SHA、status、errors/unsupported、scope/effects；候选报告还列 unresolved 与 syntax candidates。
- 退出码 0 表示当前声明范围完整，1 表示 unsupported/partial，2 表示输入、依赖、IO 或预算错误。统一执行层还会保留外层回执、stdout、stderr 和报告。0 不等于原生 Unity 转换验收通过。

不执行初始化器或工厂，不做常量折叠、别名求值、反混淆或源码改写。标为 `literal_syntax` 的 RF 只代表字面语法，不证明调用运行或 `cc` 未被遮蔽；缺少字面 RF 不证明没有脚本类。块作用域、提升和赋值中的标识符保留未解析。输出文件名按 SHA-256 身份生成，避免路径字符替换冲突；区间按 UTF-8 字节计。遇到歧义、未知 loader、重复身份或损坏数据时审查报告，不选 glob 第一项，也不执行 JS 隐藏缺口。

公开 fixtures 是自有合成数据；私有资源回放只是有限格式回归，旧导出来自旧 reader，不是独立 oracle。Creator 2.4 结论不覆盖其他版本。Creator 3.x 必须先有包体版本证据；header 1 可跨版本复用，不能单独证明引擎版本。

## Creator 序列化与 CCON 离线证据

本文说明 Creator 3.4.1 的有限离线读取适配器；先从包体或可靠项目记录取得具体 Creator 版本证据。序列化 header/协议结构可能跨引擎版本复用，单凭 header 1 不能确认引擎版本。通过已安装 GREA 根目录的 `list-tools`、`describe-tool` 核实当前能力，并以 `run-tool` 调用 `cocos_assets` 或 `cocos_modules`。

### `cocos_assets`：bundle 索引

```sh
grea --request - system run-tool <<'JSON'
{"tool_id": "asset", "arguments": ["cocos-assets", "--config", "/absolute/config.json", "--asset-index", "0", "--adapter", "cocos-3.4.1-index-v1", "--output", "/absolute/new-candidate"], "run_dir": "/absolute/new-run"}
JSON
```

调用者明确选择 bundle 索引和配置版本。实现范围包括 UUID 与子资源后缀、短 pack ID、数字或规范十进制字符串成员索引、版本索引、共享 header-1 pack 节序号、选定 standalone import 与 CCON sidecar。适配器复用 header-1 序列化协议解码，不把 Creator 2.4 bundle 适配器整体套用到 3.x。

缺少版本、重复身份、越界、多个 pack 归属或节数不一致时失败；不按 glob 首个结果猜选，也不下载 native 数据。

### `cocos_assets`：CCON JSON 与 BIN sidecar

```sh
grea --request - system run-tool <<'JSON'
{"tool_id": "asset", "arguments": ["cocos-assets", "--input", "/absolute/file.json", "--adapter", "cocos-3.4.1-ccon-json-v1", "--output", "/absolute/new-candidate"], "run_dir": "/absolute/new-run"}
JSON
```

仅支持观察到的 CCON JSON version 1、单个 `.bin` sidecar 和 `Uint8Array` 字节范围。JSON 的 `document` 是对象表，`__id__` 保留为数据引用；`TypedArrayRef` 指向经 SHA-256 校验的 BIN 子范围。缺少 BIN、未知版本或构造器、多个 chunk 均明确拒绝。曲线编码、骨骼播放、CCONB 二进制容器和游戏运行不在范围内。

### `cocos_modules`：System.register

```sh
grea --request - system run-tool <<'JSON'
{"tool_id": "source", "arguments": ["cocos-modules", "--input", "/absolute/file.js", "--adapter", "system-register-v1", "--output", "/absolute/new-candidate"], "run_dir": "/absolute/new-run"}
JSON
```

使用锁定 Acorn AST 提取 System.register 工厂函数原始字节范围及字面量依赖。动态模块名/依赖和匿名调用保留 unresolved，并将报告标为 partial；重复字面量身份失败。不执行工厂、不求值表达式、不导入游戏模块；语法调用不证明运行时已注册。

### 证据范围

自有有限夹具覆盖离线解析逻辑，不等同于产品输入完整性。当前项目重放只覆盖 Creator 3.4.1 的一个 CCON 动画描述和两个音频 pack 节，不推广成所有 3.x 内容均受支持。离线读取结果只能支持所列结构与字节范围，不证明动画、骨骼或玩法运行。

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| Cocos Creator | 来源引擎与存量目标引擎 | <https://www.cocos.com/en/creator> |
| Acorn | JavaScript 语法解析 | <https://github.com/acornjs/acorn> |
| Node.js | JavaScript 静态解析运行时 | <https://nodejs.org/> |

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。
