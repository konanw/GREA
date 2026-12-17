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

配置中的 `uuids` 按引擎解码规则读取：只有 22 字符压缩形式被展开，其余字符串（合图包成员使用的短标识、长度不规范的字面标识）即身份本身，原样保留并用于定位 import 与 native 文件；含路径分隔符、空白或超过 64 字符的值仍拒绝。pack 成员只解码所选小节：整包先按 1,600 万节点上限核对一次，再用共享表头解码被选中的小节，其他小节是否可解不影响本次导出。

#### 整包清点

`--config /absolute/bundle/config.hash.json --inventory --output /absolute/new-inventory` 读取一个 bundle 的全部资产（最多 50 万项、累计读取 4 GiB），不接受 `--asset-index`。它回答“这个包里的每项资产，离线读取器能否解码、native 载荷是否在位”，用于恢复前确定分母和读取器缺口：

- `inventory.json`：`totals`（`assets`、`read`、`redirected`、`failed`、`nativeDeclared`、`nativePresent`）、按声明类型的 `byType`、各 pack 的形态与状态、按错误码归并的 `failures`（含类型分布和一个示例）、`redirectedTo`（转向其他 bundle 的数量）、`nativeExtensions` 和序列化类实例数 `classes`（前 500）。
- `assets.jsonl`：每项资产一行，含索引、身份、声明类型与路径、`storage`（`pack`／`single`／`redirect`）、读取形态 `form`、根类 `rootClass`、native 是否在位及扩展名。

pack 的两种编码形状互斥，清点按实际形状识别而不需要选择适配器；未编译的带 `__type__` 对象记为 `cocos-2.4-plain-v1`。单项失败只计数，不中断清点；全部可读且 native 齐备时为 `complete`，否则 `partial`（退出码 1）。字体等以目录保存的 native 取目录内唯一文件。来源归档若把相同载荷只存一份、其余路径做成别名，用 `--alias-root /absolute/ancestor` 显式给出别名可以解析到的上级目录（必须包含该 bundle）；未给出时，指向 bundle 之外的别名按缺失计。

清点只证明 import 记录可离线解码和 native 文件存在。`redirected` 的资产属于依赖 bundle，需在对应 bundle 的清点中核对。它不解码纹理或音频、不生成 Unity 资产，也不表示组件语义已恢复；`classes` 中以压缩标识出现的自定义脚本类仍要由代码恢复确定含义。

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

`grea source inspect` 的 Bundle 读取器也接受 5 位或 6 位小写十六进制子资源后缀。定位 import 文件和解析编译引用时保留完整后缀，因此共享前 5 位的子资源能通过各自的标识查找。

### `cocos_assets`：CCON JSON 与 BIN sidecar

```sh
grea --request - system run-tool <<'JSON'
{"tool_id": "asset", "arguments": ["cocos-assets", "--input", "/absolute/file.json", "--adapter", "cocos-3.4.1-ccon-json-v1", "--output", "/absolute/new-candidate"], "run_dir": "/absolute/new-run"}
JSON
```

仅支持观察到的 CCON JSON version 1、单个 `.bin` sidecar 和 `Uint8Array` 字节范围。JSON 的 `document` 是对象表，`__id__` 保留为数据引用；`TypedArrayRef` 指向经 SHA-256 校验的 BIN 子范围。缺少 BIN、未知版本或构造器、多个 chunk 均明确拒绝。曲线编码、骨骼播放、CCONB 二进制容器和游戏运行不在范围内。

以 `cocos-3.4.1-bundle` 执行 `grea source convert --package` 时，standalone `cc.AnimationClip` 也走相同的 CCON 检查。解码证据保留版本化 JSON、同名 BIN 与每个已引用区间的哈希。嵌套 Prefab 的 RichText 使用已应用实例覆盖的序列化字段。若发布数据的 `_lrot` 为四个 `null`，3.4.1 静态几何按原引擎局部变换矩阵映射为单位旋转，IR 保留原四元数并记录逐节点诊断。

Creator 3.x 的 `cc.ImageAsset` 以 `fmt` 声明多种编码时（如 `7@50_0` 表示 ASTC 与 PNG），整包转换优先读取 PNG/JPEG，其像素即原作图片；只有未提供无损编码时才解码 ASTC。选择记录在 `nativeVariantSelection`，策略为 `authored-encoding-first-available-v1`。未选用的编码在资源账本中为 `filtered`，`sourceSelection=alternate-native-encoding`，并写明 `selectedVariant` 与 `sourceImage`。没有 `fmt` 声明却同时存在多种编码时仍报 `MISSING_OR_AMBIGUOUS_FILE`。

3.x 预制体里的 `cc.Button`、`cc.BlockInputEvents`、`cc.ScrollView`、`cc.ProgressBar` 及 3.4.1 的 `cc.LabelOutline` 按 3.x 序列化字段投影到组件 IR。省略字段使用引擎声明的默认值，如按钮悬停色 211 灰、进度 0.1、描边黑色宽 2，并逐字段记入 `sourceControlProfile.defaults`。字段依据 3.4.1 发布引擎的装饰器初始值和 3.8.8 TypeScript 源码，两者一致。3.8 起 `LabelOutline` 不再自带序列化字段，因此 3.8 来源仍走交接。空对象 `{}` 引用视为未导出资源，记为缺口，不使整份预制体失败。默认的 Unity 转换把这些组件作交接处理，诊断写明 `not yet verified as native Unity controls`，因为来源运行时自己处理输入。整包转换加 `--native-unity-controls` 时，先对恢复出的模块做类继承扫描，再把 3.x 控件和继承内置组件的脚本组件规划为原生 uGUI/TMP 组件，序列化点击事件在导出时写成持久调用，回执记 `nativeUnityControls`。该选项供原生代码路线评估：来源运行时仍会同时处理输入，Player 行为未验证。

### `cocos_modules`：System.register

```sh
grea --request - system run-tool <<'JSON'
{"tool_id": "source", "arguments": ["cocos-modules", "--input", "/absolute/file.js", "--adapter", "system-register-v1", "--output", "/absolute/new-candidate"], "run_dir": "/absolute/new-run"}
JSON
```

使用锁定 Acorn AST 提取 System.register 工厂函数原始字节范围及字面量依赖。动态模块名/依赖和匿名调用保留 unresolved，并将报告标为 partial；重复字面量身份失败。不执行工厂、不求值表达式、不导入游戏模块；语法调用不证明运行时已注册。

已有完整发布脚本时，可用内置的固定版本 Acorn 只清查调用位置。

```sh
grea source cocos-modules --input /absolute/file.js --expected-sha SHA256 --adapter system-register-v1 --scope-only --output /absolute/new-scope
```

只生成 `report.json`。其中记录 `System.register` 调用和工厂函数的字节区间、工厂 SHA-256，以及 `System.import` 调用和可直接读取的字面量参数。位置分为函数外、作为带字面量名称的 `define` 调用第二参数的工厂内、其他函数内。重复名称逐调用保留。`runtime_validation=not_run` 表示仍需在原入口验证动态参数、条件分支和模块调度。

### 证据范围

自有有限夹具覆盖离线解析逻辑，不等同于产品输入完整性。当前项目重放只覆盖 Creator 3.4.1 的一个 CCON 动画描述和两个音频 pack 节，不推广成所有 3.x 内容均受支持。离线读取结果只能支持所列结构与字节范围，不证明动画、骨骼或玩法运行。

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| Cocos Creator | 来源引擎 | <https://www.cocos.com/en/creator> |
| Acorn | JavaScript 语法解析 | <https://github.com/acornjs/acorn> |
| Node.js | JavaScript 静态解析运行时 | <https://nodejs.org/> |

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。

### Creator 24 和 Creator 38 来源基线

常规整包转换从来源配置、发布设置或引擎版本声明识别主版本。Creator 2.x 采用 2.4 LTS API，Creator 3.x 采用 3.8 LTS API。对于不同小版本的资源，转换器按实际序列化结构解码。整包回执的 `creatorEngine.sourceVersion` 是来源版本，`baselineId` 为 `24` 或 `38`，`serializationProfile` 标识使用的资源解码器。可在输入清单或命令行显式声明 `cocos-2.4-bundle`、`cocos-3.8-bundle`，精确补丁号声明须与来源一致。

整包 Unity 导出的 `Analysis/Code/Creator/api-families.json` 按 LTS 文档的 API 所有者汇总方法、原包用点和绑定来源。`package-members.json` 可追到脚本 SHA-256 与字节区间。Creator 24 解析全局 `cc`、词法别名、类原型、单例和 `cc.Class`。默认 Player 将设计分辨率的五种标准策略应用到 Unity Canvas 和相机，并在窗口变化时重算可见区域。

同一文件的 `nodeSystem` 列出 Node 静态成员、原型成员和包内的节点成员用量。通过每份来源的 `nodeReceivers` 可以区分 `.node` 属性、子节点查询和 `cc.find` 的使用次数。自定义脚本也可能定义同名属性，核对脚本 SHA-256、原型扩展和实际组件后再判断接收者。
节点输入由 Unity 的 GraphicRaycaster 命中，按来源节点的捕获、目标和冒泡阶段分派。验收时覆盖带子节点的暂停与恢复、一次性监听器、触点身份和鼠标按键。2.4 的类型入口是 `cc.Event.EventTouch` 与 `cc.Event.EventMouse`，3.8 使用 `EventTouch` 与 `EventMouse`。2.4 节点动作与 Tween 共用 ActionManager，可从节点按标签查询、暂停和停止正在播放的动作。
`NodePool` 的构造器、每个池独立的节点数组和组件处理器随整包安装。`put` 脱离父节点并调用组件 `unuse`，`get` 按后进先出顺序取出原实例。Creator 2.4 将各参数传入 `reuse`，3.8 将本次调用的 `arguments` 作为单个参数传入。验收覆盖按名字和构造器查找脚本组件，以及 `clear` 后的延迟销毁。
组件事件处理器支持脚本构造和导入引用。2.4 的入口为 `cc.Component.EventHandler`，3.8 的 `EventHandler` 与 `Component.EventHandler` 共享身份。Unity 导入时保存目标引用、组件 UUID 或旧组件名、方法名和附加参数，运行时实例化节点后绑定来源回调。重开 Prefab 后用 Unity 按钮点击验证目标和参数。两版均从 Node 和 Component 核对单个、全部及子节点组件查询。
检查 `cc.instantiate` 时，从 Prefab 创建节点，修改原生控件及派生脚本的可序列化属性，再克隆该节点。逐项核对克隆体的当前值、子树内的组件和事件目标、子树外的引用，以及再次克隆后的实例独立性。

节点复核应覆盖场景与普通节点的类型判定、原节点和克隆的 UUID、跨场景常驻节点、组件删除后再次实例化，以及父级变换下的坐标往返。Creator 24 还需检查标量缩放、锚点和内容大小。Creator 38 需检查向量缩放、四元数和局部与世界变换。

Creator 38 识别 `cc` 模块的具名导入、命名空间导入及 `System.register` 的 setter。Unity 绑定和来源方法共用一份 `cc` 导出对象。转换器优先从包内 `cocos-js` 及 `cc.js` 的再导出表定位实现。仅提供业务模块时，可以设置 `GREA_CREATOR38_ENGINE` 指向 Creator 3.8 安装内含 `package.json` 和 `bin/.cache/dev/preview/bundled/index.js` 的引擎目录。macOS 的标准 Creator 3.8.8 安装会自动识别。所用来源及哈希写入 `creator38-modules.json`。

整包也为识别到的项目 CommonJS 工厂生成目标代码并惰性注册，不因覆盖全量而主动执行工厂。`sourceStartup.compiledContainers` 和 `creator38-modules.json` 中的 `compilation` 表示生成结果；`dependencyValidation` 单列静态依赖是否核过，动态或未运行的依赖不能视作可用。归一化后同名或占用 GREA 运行时保留身份的工厂列为 `blocked`，不会覆盖已有模块。`cocos-js` 引擎容器作为引擎提供方记录。Unity 编译、实际加载和平台行为均需分别验证。

对于有直接 `System.import` 入口的模块，可执行该入口及解析到的依赖。对于 Creator 38 标准发布包，启动宿主依据发布设置的预加载 bundle、bundle 配置及别名运行对应脚本，并应用来源设计分辨率。

整包扫描也将文件末尾指向同文件唯一字面量 `define` 工厂的顶层 `require` 记入 `creator38-modules.json` 的 `sourceEntries`，保留调用的字节区间和哈希。包内只有一个可识别的启动入口，且发布脚本的其他有效顶层语句均为已解析的工厂声明、CommonJS 依赖可静态核对时，生成的 Unity 启动器才会调用原工厂，随后推进 Promise 作业。额外的顶层语句（含影响工厂语义的脚本级指令）、动态依赖或入口歧义保留待处理诊断。回调中的 `System.import` 由原工厂的调用链发起。查看 `sourceStartup.startupScope`、`sourceEntries`、`scheduledEntries` 及 `pending` 核对入口身份、调度和阻塞依据。场景、材质、原生 IO、组件实例状态和平台接口各自保留转换与运行证据。未能解析的模块和相互冲突的方法会记入报告。
