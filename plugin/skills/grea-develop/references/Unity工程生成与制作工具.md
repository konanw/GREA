# Unity 工程生成与制作工具

> **用途**：说明 Unity 项目检查与只读规划、工程生成与恢复、框架与消费者，以及强类型配置、Sprite/动画、Editor 台账与 Spine 的有限制作链。  
> **何时阅读**：生成或检查 Unity 工程、使用 GREA 的 Unity 制作工具时阅读。  
> **所属技能**：`grea-develop`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 命令与工具

本页涉及的 GREA 入口如下。“说明”列摘自命令帮助、核心操作合同与工具登记（保留英文原文）；参数以 `grea commands <模块> <动作>` 或 `grea system describe-tool` 的实际输出为准。

| 入口 | 类型 | 说明 |
| --- | --- | --- |
| `describe_tool` | 核心操作 | Read one registered tool contract, effects, command and limitations. |
| `generate_unity_project` | 核心操作 | Generate a new staged Unity project with Editor-created prefabs, verify and publish. Existing owned projects are verified without overwrites. |
| `plan_unity_project` | 核心操作 | Create a deterministic design-only Unity plan on stdout. No generation or project writes; generationReady is always false for this read-only operation. |
| `recover_unity_generation` | 核心操作 | Resume a specific interrupted generation run after identity checks. Conflicts are retained; no automatic deletion or overwrite. |
| `run_tool` | 核心操作 | Run one exact registered command with explicit argv and a new log directory; preserve nonzero/timeout/partial outcomes. Does not grant approval or assert gam… |
| `validate_unity_project` | 核心操作 | Read-only profile/path/dependency/assembly checks. No Unity launch, writes or runtime acceptance. |
| `unity-export-config`（`grea system describe-tool`） | 登记工具 | Observed TextAsset bytes; generic extraction by default; explicit level-datas-v1 for legacy table checks |
| `unity_config_candidate`（`grea system describe-tool`） | 登记工具 | Closed scalar schema + JSON rows → strongly typed C#/Editor-only importer candidates; no runtime JSON |
| `unity_native_assets`（`grea system describe-tool`） | 登记工具 | Finite Sprite trim/rotation/border and explicit linear Transform clip recipe; Spine closure check only |

## 工程检查、生成与恢复

已有 Unity 工程只交付恢复资产时，可在工程清单使用 `unity-recovered-assets` 1.0.0。该模板使用 `features: ["resources"]`、空的 `modules` 和 `scenes`，用于 adopt 或 refactor 的静态核对。资产工程的原生验收须另存 Prefab 保存、独立冷开、重导和引用回执；后续有正式入口场景时再切换游戏工程配置。


用途：选择 GREA 已有的 Unity 检查、生成、框架与隔离恢复能力。不自动改动已有游戏；目录/生命周期/制作约束以 [Unity标准技能](../SKILL.md)为准。

### 项目检查与只读规划

先读取真实 Editor 版本、局部约定和验收记录。`validate-unity-project` 检查项目配置，`plan-unity-project` 输出只读计划与所有权；配置 Schema（GREA 安装根目录资源 `schemas/unity-project.schema.json`；实际参数先用 `describe-tool`/工具 `--help` 核对）是实际契约，不能把提案 profile 当支持选项。

使用 `describe-tool` 核对正式 ID/旧别名。存在工具、连接到 Editor、导入成功、运行和 Player 实测分别报告；Windows Unity 未经本机原生证据不能借用 Mac 结果。

### 生成、恢复与隔离

使用 `generate-unity-project` 消费已确认计划，输出必须全新；生成器拥有的文件与 seed-once 人工文件分开。修改内容、schema 或实现后 planId/recipeId 可失效，应重新规划。`recover-unity-generation` 从明确锁与输入恢复，不依赖旧 Library 或私有绝对路径。

先对不存在的隔离副本操作，保存源文件指纹；构建也使用新的工作副本，避免 URP/Editor 缓存回写源 Assets。失败保留 staging 与回执，不覆盖既有目录。

### 框架与消费者

三个 UPM 包（GREA 安装根目录资源 `tools/unity/framework/packages`；实际参数先用 `describe-tool`/工具 `--help` 核对）分别承担 Foundation、uGUI 与 Editor。五层 Domain/Gameplay/Presentation/Services/Bootstrap 是业务职责，不是五个通用库；公共包不引用项目业务。

自有可执行示例在 GREA 安装根目录 `tools/unity/templates/framework-samples/`：数值战斗检验待领奖/重复领取，网格益智检验取消/失败保存，两者分别核重开与布局；Counter 装配示例保留在 `tools/unity/templates/counter-composition/`。这些是可选资产样例，实际项目仍按本次批准入口验收，不据历史样例声称复杂背包、Buff或商业广告已实现。

```sh
python scripts/testing/prepare-unity-framework.py --help
python scripts/testing/build-framework-sample.py --help
```

### 有限原生制作与退出检查

显式 Sprite/Clip 配方、配置 schema/codec、Editor 观察与实际 DLL 元数据分别见 [制作契约](#有限-unity-制作链)、[原生退出检查](../../grea-recover/references/Unity原生退出检查工具.md)。生成 C# 或 Prefab 不等于无源引擎残留；源类型名合法出现与实际运行依赖要区分。

正式数值表遵循[DAT-01](Unity代码分层与生成契约.md#生命周期与数据契约)；本工具页只说明 GREA 能力。第三方候选工具对 SO-authoring 的支持不构成正式配置规范或已验证的运行时路径；详见[有限制作链](#强类型配置)。

### 验收边界

先通过原生导入/编译，保存并关闭重开，再验 Play、目标 Player、输入、存档与分发恢复。旧 Mac/Mono 证据不覆盖 Windows/IL2CPP；原生接口事件、OS 键盘、真实鼠标也不是同一层。报告同时保留 not_run 与失败，不用构建成功替代还原完成。

## 有限 Unity 制作链

`unity_config_candidate` 与 `unity_native_assets` 0.1.0 是离线候选制作工具。Editor 伴随脚本通过 Unity API 创建原生资产，仅在授权的隔离工程执行。它们不解析整个源引擎、不提供源节点运行时。候选生成、Editor 导入和目标工程正式采用是不同状态；该配置工具当前输出 SO，不构成正式游戏数值配置的生产路径。

### 强类型配置

```sh
grea --request - system run-tool <<'JSON'
{"tool_id": "config", "arguments": ["unity-config-candidate", "--schema", "/absolute/Enemy.schema.json", "--input", "/absolute/Enemy.rows.json", "--output", "/absolute/new-candidate"], "run_dir": "/absolute/new-run"}
JSON
```

Schema 为 `schemas/unity-config-authoring.schema.json`：显式 namespace、类型名、唯一行 key 和有限字段。首批只支持 int32、bool、string 和可空 string；范围、缺字段、多字段、重复 key、无效 C# 名字全部在写入前拒绝。缺值、null、空串、false、0 不相互代换。Unity 会把序列化 null string 变为空串，因此候选 SO 以“值＋是否有值”的私有序列化字段和强类型只读属性保留可空语义。正式数值运行时路径见[DAT-01](Unity代码分层与生成契约.md#生命周期与数据契约)；候选 SO 与其可空语义不代表正式数据源或Player读取实现。

输出包含强类型 `*Table.cs`、Editor-only 导入器、`authoring.json`、原始语义 `source-rows.json` 与 `generation.json` 哈希清单。将 C# 文件复制至自有工程，Editor 文件放 Editor 编译域；authoring 留 Assets 外。导入方法 `Namespace.Editor.NameImport.Import(authoringAbsolutePath, newAssetsPath)` 只接受生成时锁定的 authoring 字节，并拒绝覆盖现存 SO。候选目录完全相同时重跑返回 unchanged；任何人工改动、额外文件或输入变化都会冲突，选择新目录审查，不自动覆盖。JSON 是这项离线候选工具的输入，不因工具产出 SO 而成为正式运行时数据链。该候选不提供生产 JSON loader、任意项目 codec、Excel 解析或存档迁移；新旧行兼容与 Player 读回按[DAT-01](Unity代码分层与生成契约.md#生命周期与数据契约)在项目中另行实现和验证。

自有两类 schema 和 Editor/Play 验收源码在 `tools/unity/fixtures/native-authoring/`。候选不是已导入的游戏配置；不支持的嵌套字段、Excel、任意源 TextAsset 压缩或游戏分隔方言明确不推断。

### Sprite 与动画

```sh
grea --request - system run-tool <<'JSON'
{"tool_id": "asset", "arguments": ["unity-native-assets-prepare", "--recipe", "/absolute/native.recipe.json", "--output", "/absolute/new-native-candidate"], "run_dir": "/absolute/new-run"}
JSON
```

输入 Schema 为 `schemas/unity-native-assets.schema.json`。Sprite rect、offset 均为源图左上角像素；rotated_cw 表示源裁片顺时针旋转，制作时逆转并恢复原尺寸透明画布；pivot 为原画布左下归一坐标，border 顺序为左、下、右、上。九宫格不得超过原尺寸。PNG 和 request 都进入生成身份，预检图像、总像素/字节、路径、重复名称和人工冲突。

动画只支持显式 Transform 目标、绝对 local position/scale、线性关键帧、明确循环和 `Pulse()` 事件契约。目标初始 scale 不被假定为 1。每条曲线严格覆盖 `[0,duration]`，未知属性/事件、缺目标、重复路径/绑定、非有限值和乱序关键帧拒绝。源引擎曲线、坐标或时间语义需要项目先明确转换为本契约。`Pulse` 接收器由游戏提供；这里不生成通用生命周期层。

将 `tools/unity/audit/NativeAssetImport.cs` 复制到隔离工程 Editor 目录，通过已有 unity_cli provider / Unity CLI 调用：

```sh
unity run /absolute/own-project --timeout 300 --format json -- -executeMethod Grea.Tools.NativeAssetImport.Run -greaNativeRequest /absolute/candidate/native-request.json -greaNativeRoot Assets/NewNative -greaNativeReceipt /absolute/new-receipt.json
```

目标 Assets 目录必须不存在。生成原生 TextureImporter/Sprite、AnimationClip、AnimatorController、Prefab；Player 不读 recipe。导入失败保留部分输出与失败回执，不宣称事务成功，重新执行需新的目标目录。创建后的人工编辑通过 Inspector/API 保存，可直接 Play；再次转换不会覆盖它。删除 Editor 转换器后仍可使用原生资产。通用工具不自动控制 Editor、安装插件或发起构建。

### Editor 台账与回执

`NativeExitEditorAudit.cs` 的独立观察包含 Resources（Assets 下、排除 Editor 段）、preloaded 与显式根的递归依赖。报告对象 GUID/local fileID、实际 Editor 类型/名称、Sprite rect/pivot/border/PPU 和对象依赖身份。Package Resources 须显式传入。Editor 类型始终为 editor_observed，不是 Player 元数据。

既有 `unity_asset_ledger compare-editor --before ... --after ... --output new.json` 比较这些观察，报告新增/消失身份及路径、类型、几何和依赖变化；所有变化都需审查，不自动批准迁移。原有 snapshot/compare/check-plan/verify-moves 不变，字节和 meta 审查仍用原功能。回执含唯一 run ID、请求/源哈希、输出哈希；外层命令成功与业务断言分别保留。规则轨迹继续使用 compare_events/compare_traces。

### Spine 边界

`unity_native_assets spine-check --skeleton ... --atlas ... --runtime-line 3.8` 仅检查有限 text atlas 页闭包、文件哈希和 skeleton major.minor。自有两页和缺页反例有测试；缺页 exit 1，版本不匹配 exit 2。闭包通过不代表 region/渲染或 runtime 许可。不会安装、复制或修改 Spine Runtime。

本机观察到的项目 runtime 包含项目兼容修改，许可证要求单独满足 Spine 授权条件；尚无确认可用于本批独立分发的 pristine 匹配 runtime 与授权证据。因此 Spine 原生导入/Player 渲染保留 not_run，不能把闭包检查写成完整 Spine 转换通过。

自有可见渲染补验使用显式相机与原生 SpriteRenderer：五个动画相位、每相位 25 项颜色/透明边/pivot/九宫格及可见动画像素断言，并另验移除转换器的实际 Player backbuffer。可执行夹具位于 GREA 安装根目录 `tools/unity/fixtures/native-authoring/`，仅在自有隔离工程使用；对自己的候选显式相机、采样阶段和断言另行绑定实际回执。这些是自有有限契约验收，不能替代原游戏画面对照或真实鼠标输入。

### 审计后的导出边界

`unity-export-config` 默认只导出实际观察到的 TextAsset 身份、字节和 JSON；显式 `--adapter level-datas-v1` 才检查旧业务表关系。缺少必需表返回 not_applicable。逻辑路径来自 provider container，缺少时为 null；不会拼造 `Assets/Resources` 路径。

UnityPy 用 surrogateescape 表示非 UTF-8 TextAsset 字节时，导出器按相同编码恢复原 bytes。真实 Unity 6000.6.2f1 的自有无 TypeTree Bundle 已验证二进制和两种 JSON 结构；同版本含 TypeTree 的测试 Bundle 在当前锁定 UnityPy 上解析失败，记录 provider_decode_failed，不宣称已支持。此限制须通过 provider 更新或官方 Editor 读取路线另行解决，不能用零张表伪装成功。

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| Spine 运行时 | 骨骼动画运行时 | <https://github.com/EsotericSoftware/spine-runtimes> |
| UnityPy | Unity 序列化读取（Python） | <https://github.com/K0lb3/UnityPy> |

GREA 仓库脚本（[konanw/GREA](https://github.com/konanw/GREA)，`v2.0.0` 版本）：

- [`scripts/testing/build-framework-sample.py`](https://github.com/konanw/GREA/blob/v2.0.0/scripts/testing/build-framework-sample.py)
- [`scripts/testing/prepare-unity-framework.py`](https://github.com/konanw/GREA/blob/v2.0.0/scripts/testing/prepare-unity-framework.py)
- [`tools/unity/audit/NativeAssetImport.cs`](https://github.com/konanw/GREA/blob/v2.0.0/tools/unity/audit/NativeAssetImport.cs)

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。

## 相关文档

- [skills](../SKILL.md)
- [Unity 原生退出检查工具](../../grea-recover/references/Unity原生退出检查工具.md)
- [Unity 代码分层与生成契约](Unity代码分层与生成契约.md)
