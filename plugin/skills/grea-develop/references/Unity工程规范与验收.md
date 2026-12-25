# Unity 工程规范与验收

> **用途**：给出 Unity 工程规范的分篇索引、适用范围与升级例外，以及标准采用的验收规则与完成条件。  
> **何时阅读**：建立、整改或验收 Unity 工程时先读。  
> **所属技能**：`grea-develop`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 命令与工具

本页涉及的 GREA 入口如下。“说明”列摘自命令帮助、核心操作合同与工具登记（保留英文原文）；参数以 `grea commands <模块> <动作>` 或 `grea system describe-tool` 的实际输出为准。

| 入口 | 类型 | 说明 |
| --- | --- | --- |
| `plan_unity_project` | 核心操作 | Create a deterministic design-only Unity plan on stdout. No generation or project writes; generationReady is always false for this read-only operation. |
| `validate_unity_project` | 核心操作 | Read-only profile/path/dependency/assembly checks. No Unity launch, writes or runtime acceptance. |
| `plan_unity_project`（`grea system describe-tool`） | 登记工具 | Unity project profile and bounded filesystem inventory |
| `validate_unity_project`（`grea system describe-tool`） | 登记工具 | Unity project profile and bounded filesystem inventory |

## 工程结构与开发规范

> **何时读**：新建恢复或转换工程、为既有工程制定或执行结构标准、判断某项目录/程序集/组件/生成/验收规则出自哪一篇时。先读本篇，再按下表只读需要的分篇。
> **读完产出**：项目根 `grea-project.json` 的选择、项目 `Docs/PROJECT-STRUCTURE.md` 的所有权与例外说明，以及本次范围要读的分篇清单。

规范标识：`grea-unity-project`；规范版本：`1.0.0`；制定日期：2026-10-13。本标准是 GREA 恢复工程的目录、开发框架、组件、Prefab、脚本与生成验收的权威设计。2026-10-16 起按主题拆分，既有规则 ID 保持；资源加载与代码热更新专题补充获准接入时的约束，不自动改变既有工程。

可调用功能、安装步骤和支持范围以工具当前契约及 功能指南（[Unity 工程生成与制作工具](Unity工程生成与制作工具.md)） 为准；规范要求不等于能力已实现。历史交付记录只用于追溯，不改变本次项目的验收状态。

### 分篇索引

| 分篇 | 规则 | 主要内容 |
| --- | --- | --- |
| [Unity 工程目录与资产归类](Unity工程目录与资产归类.md) | STR-01～04 | 标准目录树、通用包位置、类型归类表、动态加载与路径、目录迁移完成条件 |
| [Unity 代码分层与生成契约](Unity代码分层与生成契约.md) | ARC-01～03、LIF-01～04、DAT-01～03 | asmdef 分层与依赖方向、场景与启动契约、作用域、取消、时间与随机、存档、输入事件 |
| [Unity 通用组件与 Prefab](Unity通用组件与Prefab.md) | CMP-01～03、PFB-01～04 | 候选组件契约、自研框架与主流插件的关系、基础 Prefab、绑定与 Variant |
| [Unity 代码分层与生成契约](Unity代码分层与生成契约.md) | SCR-01～03、GEN-01～05 | 脚本角色与所有权、生成操作边界、计划与清单、执行阶段与失败恢复 |
| [Unity 资源加载与代码热更新](Unity资源加载与代码热更新.md) | RES-01～03、HOT-01～02、RES-ACC | 业务接口、资源键、YooAsset句柄、HybridCLR程序集顺序及分层验证 |
| [工程标准验收](#工程标准验收) | ACC-01 | A0–A5 分层验收、必备反例、标准采用完成条件 |

跨引擎项目的技术选型、禁止项和原生可维护门以 [跨引擎原生转换规范](../../grea-recover/references/跨引擎原生转换规范.md) 为准，本标准的组件不与其选型基线并存为第二套同类机制。

### 规范范围与版本

- **必须**：采用本标准的范围必须满足的正确性、身份与可恢复要求；未满足时不能声明该范围符合标准。
- **默认**：新建且选择本标准的恢复工程采用的结构；已有工程可以通过明确例外沿用现状。不能为目录一致而改变玩法、随机、更新顺序、存档或序列化身份。
- **可选**：只有项目有实际需求时引入；未启用的模块不创建空目录、空组件或占位服务。

适用于新增恢复工程、跨引擎恢复和获准的既有工程重构。原创游戏不因本标准扩大 GREA 的适用范围。采用标准、安装包、生成资产、迁移工程和发布游戏是不同的任务范围；遵循当前用户授权，已有明确授权不重复要求批准。既有项目只在当前明确授权范围内迁移，不把隔离试点通过理解为全工程自动转换已可用。

目录与组件约定由本标准各篇维护；原版取证与恢复顺序见[恢复流程与初版交接](../../grea-recover/references/恢复流程与初版交接.md)，资产迁移与行为冻结见[资产治理](Unity重构与资源迁移.md)，UI 框架替换见[UI 迁移](UnityUI框架迁移.md)，构建和发布只服从[构建规范](../../grea-release/references/游戏构建与版本发布.md)。不得另建竞争的构建目录、存档规则或项目状态入口。

#### 版本与适用配置

标准版本、框架包版本、模板版本、生成器版本和游戏发布版本分别锁定。标准的破坏性契约修改升主版本；兼容新增升次版本；不改语义的修正升补丁版本。项目升级必须选择目标版本及迁移说明，不随 GREA 更新自动升级所有项目。

项目根的 `grea-project.json` 保存机器可读选择；项目 `Docs/PROJECT-STRUCTURE.md` 解释实际所有权与例外，引用该配置，不能再手工维护另一套版本值。静态规划已提供 项目 Schema（GREA 安装目录 `schemas/unity-project.schema.json`） 及 静态能力矩阵（GREA 安装目录 `schemas/unity-capabilities.json`），经统一契约生成；新工程生成与恢复使用独立操作和 planId，见 生成与恢复（[Unity 工程生成与制作工具](Unity工程生成与制作工具.md)）。

| 字段组 | 必填内容及约束 |
| --- | --- |
| 身份 | schemaVersion、standardVersion、projectId、合法 C# namespace；不从产品显示名推断稳定身份 |
| 路径 | unityProject、evidenceRoot、buildRoot，均相对项目根；允许既有布局的显式映射；解析后不得越出获准范围 |
| 工具链 | Unity 精确编辑器版本、渲染管线及包版本、UI 方案、输入方案、目标平台/架构/后端 |
| 依赖 | manifest 与 packages-lock 指纹；启用框架包的版本、来源及内容指纹；不含凭据或本机绝对路径 |
| 模块 | 已启用的基础能力与业务模块、场景入口、资源寻址方案、存档适配器、QA 隔离方式 |
| 生成 | templateVersion、generatorVersion、模块清单、生成物归属；执行后关联实际生成清单 |
| 例外 | ruleId、scope、reason、替代约束、验证方法、owner、reviewTrigger；采用前由项目维护者确认 |

先验证所选组合是否在 GREA 安装目录的能力矩阵中。矩阵按精确 Unity/包/平台组合记录当前状态、实际检查层级、证据与限制；至少区分“未实现、已生成、Editor 编译通过、PlayMode 通过、目标 Player 通过”。矩阵状态只对它绑定的版本、输入、范围和证据有效，旧 Player 通过记录不外推到当前项目或其它组合。`validate_unity_project` 和 `plan_unity_project` 是静态检查，不运行 Editor/Player；需要运行验证时读取对应工具与验收参考，不把标准文本或历史结果当作执行证据。

### 升级与例外

**UPG-01 现状盘点**：既有项目可以在明确范围内沿用现状并登记例外，不要求为采用规范先重导或全工程搬迁；结构/身份冻结及迁移步骤统一见[Unity 重构与资源迁移](Unity重构与资源迁移.md)。破坏原版行为不能用“符合新标准”解释。

**UPG-02 兼容迁移**：框架包、模板、生成器、Unity 版本分别升级，一次只改变可独立定位的边界。提供旧/新版本适用范围、破坏性变化、迁移步骤与回退要求；重生成不能代替存档迁移。首个试点通过后才能推广到第二个业务类型，禁止一开始全工作区批量重写。

**UPG-03 例外记录**：每项例外有规则 ID、具体文件/模块、原因、替代约束、验证与负责人；reviewTrigger 可为下一次框架升级、模块迁移或明确日期。平台能力和运行证据不足保持未验证，不能登记一个泛化例外使整套验收失效。

### 官方依据与解释边界

核对日期：2026-10-13。本文的模块命名、目录、包拆分、生成协议和验收门槛是 GREA 的设计选择，并非 Unity 官方唯一工程架构。

- UPM 的包布局依据见 [Package layout](https://docs.unity3d.com/6000.0/Documentation/Manual/cus-layout.html)；只有实际有内容时才建立可选目录。
- 编译边界依据见 [Assembly definition and packages](https://docs.unity.com/en-us/engine/6000.0/manual/packages-list/cus-pkg-development/cus-asmdef)；在具体目标版本验证包依赖与平台设置。
- Prefab 继承/覆盖依据见 [Prefab Variants](https://docs.unity3d.com/6000.0/Documentation/Manual/PrefabVariants.html)；结构变更仍需本项目回归。
- Editor 资产移动入口见 [AssetDatabase.MoveAsset](https://docs.unity3d.com/6000.0/Documentation/ScriptReference/AssetDatabase.MoveAsset.html)；移动 API 成功不证明动态加载键和行为不变。

实施前核对实际版本对应文档和能力；官方功能存在不等于 GREA 生成器、公共组件或目标平台已实测。

## 工程标准验收

> **何时读**：判断某个范围是否符合工程标准 v1，或为生成、迁移、重构任务确定必验层级（A0–A5）与反例时。
> **读完产出**：按 A0–A5 分层的验收记录（pass/fail/not_run/blocked/not_applicable 加证据），以及必备反例的观察结果。

本篇属于 [工程标准 v1](#工程结构与开发规范)（`grea-unity-project` 1.0.0）。原版一致性与原生可维护性另按 [分层验收](../../grea-test/references/测试验收与结果交付.md) 记录，与标准符合性分开报告。

### 验收规则

**ACC-01 分层状态**：每项记录 pass、fail、not_run、blocked 或 not_applicable，以及原因与证据。skip 不算 pass；not_applicable 必须说明不适用条件。最终结论由所选范围的必验项推导，不使用总分或通过测试数量替代门槛。例外只能改变明确范围的结构默认值，不能将未运行的必要行为测试改为通过。

| 层级 / 规则 | 必验内容 | 最低输出 |
| --- | --- | --- |
| A0 配置与结构 / STR、ARC | profile 与依赖锁合法；无越界/空壳模块；所有权明确；程序集无循环或 Runtime→Editor/Tests 反向引用 | 结构清单、依赖图、例外及可定位 findings |
| A1 生成与身份 / GEN、SCR | 两次生成无漂移；GUID/meta 保留；人工改动冲突；输入过期、取消、半途失败和恢复分支 | 前后哈希、计划/生成清单、差异及恢复回执 |
| A2 Editor / PFB | 项目在声明版本导入/编译；Prefab/场景/配置无新增 Missing Script、必需空引用或类型错；动态寻址回读正确 | Editor 身份、编译日志、对象/字段级报告 |
| A3 PlayMode / LIF、DAT、CMP | 启动→界面→进入玩法→暂停/恢复→退出→再进入；关闭期间回调、重复订阅、对象池复位、场景切换清理 | 实际测试结果、关键事件轨迹、资源/任务计数 |
| A4 目标 Player | 声明目标构建可启动；真实输入、UI/音频、存档关闭重开；普通与 QA 隔离；平台和后端差异 | buildId、目标系统、操作记录与证据 |
| A5 既有工程迁移 | 固定输入/状态/设备下受影响玩法、随机消费、时序、资源身份与必要性能对照不退步 | 原基线/新构建、差异、未决项与项目验收结论 |

A5 仅针对获准的既有工程迁移；参考工程不能代替它。无法执行目标平台时保留 not_run，不能凭交叉构建或 Editor PlayMode 宣称 Player 通过。二次进入/关闭重开必须真的经过生命周期，不能通过重新创建测试对象绕过实际清理路径。

#### 必备反例与可观察预期

以下是验收时必须取得的反例证据；具体写入、所有权和恢复规则以列出的 STR/GEN/PFB/LIF/DAT 条款为准，本表不另建一套生成或迁移契约。

| 场景 | 必须观察的结果 |
| --- | --- |
| GEN-02：同一输入连续生成两次 | 核对输出/清单差异；无非预期资产变化，GUID、绑定与逻辑资产数稳定 |
| GEN-03：人工修改 generated 文件后重生成 | 回读冲突报告与文件哈希；人工字节保留，不静默恢复模板 |
| PFB-03：更新基础 Prefab 后 Variant 有覆盖 | 受影响插槽/绑定可定位；合法覆盖保留，冲突不被批量应用到基础 |
| GEN-01：计划后修改输入或并发写入 | 旧计划被判过期或忙碌，不执行过时清单 |
| GEN-01/03：模板越界、未知文件退休或缺平台依赖 | 越界/未知写入被拒绝；文件不丢失，不静默替换平台或提供方 |
| GEN-04：初始化中断或导入失败 | 保留真实失败/残留清单；按所有权恢复，不能把部分产物记成完整成功 |
| LIF-01/02：弹窗反复开关后点击一次 | 只有一次业务请求；关闭后无旧监听/任务，焦点与遮罩符合契约 |
| LIF-02：请求未完成就换关/回收列表项 | 晚到结果不写新作用域/复用实例；取消不变成成功 |
| DAT-02：存档损坏、旧版本迁移、保存中断 | 原存档可恢复，错误明确；QA namespace 与玩家数据隔离 |
| ARC-02 / A4：改程序集/类型名或切换后端 | 回读序列化引用与动态类型；反射/AOT路径在声明目标 Player 验证 |
| STR-04：从独立源码副本恢复 | 不依赖开发机 GREA 路径、私有库存或软链接；锁定依赖按许可恢复 |

示例和测试素材只使用合成数据、自有图形或已明确可分发资源。恢复工程的原版行为仍按 [分层验收](../../grea-test/references/测试验收与结果交付.md) 分别判断，标准符合性与原版一致性在报告中占独立字段。

### 合并以后先检查

几个分支改同一个 Unity 工程时，Git 可能没有报冲突，Prefab 却已经合坏：同一个字段写了两遍、覆盖缺一截、对象被一边删掉而另一边还在用。编译和单元测试都不报，打开页面才出错。合并以后先运行：

```bash
grea project merge-check --project /absolute/UnityProject --changed HEAD^1
```

- 只读，不启动 Unity，不改工程。退出码 0 是没有问题，1 是有问题，2 和 3 是没有查成，可以直接用在提交检查和 CI 里。
- `--changed` 只查和这个版本不同的文件，以及用到这些 Prefab 的其他 Prefab 和场景；合并还没有提交时写 `HEAD`，也可以写范围 `A..B`。读的都是工作目录里现在的内容。不写就查整个工程。
- 每个问题有文件、行号、原因和怎样处理。合坏的 Prefab 不要手工拼：取回其中一方完整的文件，再在 Unity 里重做另一方的改动。

| 规则 | 查什么 |
| --- | --- |
| `conflict` | 留下的冲突标记，包括 `.meta`；Git 还没有解决的文件，包括没有标记的图片等二进制文件 |
| `duplicate-field`、`duplicate-id`、`broken-structure` | 字段写了两遍、对象编号重复、丢了内容或多出半行 |
| `missing-object` | 节点或组件指向文件里已经没有的对象，或在列表里出现两次 |
| `torn-override`、`duplicate-override`、`stale-override` | 覆盖缺一截、同一个属性覆盖两次、覆盖指向来源 Prefab 里已经删除的对象 |
| `broken-meta`、`duplicate-guid`、`meta-without-asset`、`asset-without-meta` | `.meta` 没有 GUID、两个资源用同一个 GUID、资源和 `.meta` 少了一半。被 `.gitignore` 排除的和空文件夹的 `.meta` 不算 |
| `generated-differs`、`generator-failed` | 生成物和重新生成的结果不一致，见下 |

看过、确认没有问题的写进配置，下次不再报。生成物也写在这里，格式见 `schemas/merge-check.schema.json`：

```json
{
  "contract": "grea-merge-check/1",
  "ignore": [{"files": ["Assets/ThirdParty/*"], "rules": ["stale-override"], "reason": "插件自带，不改"}],
  "root": "../..",
  "generated": [
    {"id": "tables", "files": ["Unity/Assets/Config/*.json"], "inputs": ["Tables/**/*", "Tools/export.py"], "command": ["python3", "Tools/export.py"]}
  ]
}
```

生成命令默认不运行，只在结果的 `generatedNotChecked` 里列出；加 `--config 文件 --run-generators` 才运行。它在临时目录里运行，那里只有 `inputs` 列出的文件，目录结构和 `root` 一样，所以生成脚本自己也要列进去。命令来自配置文件，运行别人的配置以前先看一遍。

没有问题只说明文件没有合坏，不说明画面和玩法正确。二进制保存的资源、Unity 不导入的文件（`.` 开头、`~` 结尾）不查；来源是模型或工程外的包时，不判断它的覆盖是否失效。

### 标准采用完成条件

项目声明采用范围、版本与例外；该范围的 A0–A5 必验项有对应证据且通过。只制定规范文本、建立目录或跑通 GREA 静态脚本，均不能标记框架已实现或项目已符合标准。

完成后按 [分层验收](../../grea-test/references/测试验收与结果交付.md) 报告：标准符合性、原版一致性和原生可维护性（跨引擎项目，见 [原生可维护门](../../grea-test/references/测试验收与结果交付.md#原生可维护性跨引擎转换)）是三个独立字段。

### 制作与保存的有限证据链

选当前生产路径的代表性制作源，验证修改并保存→退出保存进程→新 Editor 从磁盘读回→真实消费者生效；适用时由绑定同一输入的实际 Player 读回。Prefab/Scene/Clip 使用原生资产制作；正式数值配置按[DAT-01](Unity代码分层与生成契约.md#生命周期与数据契约)验收，须证明 Player 消费同一 JSON 输入。SO-authoring/表行工具兼容只证明候选格式的有限生成/导入能力，不能代替正式数值路径；见[配置制作工具限制](Unity工程生成与制作工具.md#强类型配置)。样例值与 QA 辅助文件留隔离副本，记录实际改动清单。

已证明且输入未变的样例按影响复用，不重复造同义矩阵。自动 API 制作与实施者自查不等于人工 GUI 制作或独立维护者演练；分别标明各证据实际证明的范围。分层验收细节和原版/原生退出结论仍按通用[测试验收与结果交付](../../grea-test/references/测试验收与结果交付.md)维护，本篇只定义标准符合性证据。

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| HybridCLR | C# 代码热更新 | <https://github.com/focus-creative-games/hybridclr> |
| YooAsset | 资源管理与热更新 | <https://github.com/tuyoogame/YooAsset> |

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。

## 相关文档

- [Unity 工程生成与制作工具](Unity工程生成与制作工具.md)
- [Unity 工程目录与资产归类](Unity工程目录与资产归类.md)
- [Unity 代码分层与生成契约](Unity代码分层与生成契约.md)
- [Unity 通用组件与 Prefab](Unity通用组件与Prefab.md)
- [Unity 资源加载与代码热更新](Unity资源加载与代码热更新.md)
- [跨引擎原生转换规范](../../grea-recover/references/跨引擎原生转换规范.md)
- [恢复流程与初版交接](../../grea-recover/references/恢复流程与初版交接.md)
- [Unity 重构与资源迁移](Unity重构与资源迁移.md)
- [Unity UI 框架迁移](UnityUI框架迁移.md)
- [游戏构建与版本发布](../../grea-release/references/游戏构建与版本发布.md)
- [测试验收与结果交付](../../grea-test/references/测试验收与结果交付.md)

## 用固定重放刷新已装配源码

使用 `grea project refresh-unity-sources-plan` 对照已装配工程、旧重放和新重放。工程内应已有 `assemble-unity-sources` 的装配回执。两份重放须为闭合编译成功的产物，来源元数据和选取范围一致。

- 请求填 `schemaVersion: 1`、`project`、`scriptsRoot`、`assemblies`、`old`、`new`。两份重放各填带 `path` 和 `sha256` 的 `receipt`、`inputs`、`methods`，以及 `candidates` 目录。对应材料是 `replay.json`、工具包的 `replay-inputs.json`、`Corpus/methods.jsonl` 和 `Corpus/Candidates`。候选树、编译闭包和回执中的精简方法台账会按重放的 SHA-256 校验。
- 可用 `localLayer` 固定一份本地层 JSON。其 `schemaVersion` 为 1，`files` 和 `members` 均为数组。每项填相对 `scriptsRoot` 的 `path`、当前文件的 `sha256` 和保留 `reason`。成员额外填 `metadataMethodIndex` 或计划列出的精确 `member` 键。整个文件的保护优先级覆盖重放，同一路径只用一种保护粒度。
- 计划记录源码及 `.meta` 的前后哈希、旧和新重放哈希、分类及成员决定。Roslyn 对照方法、构造函数、字段等成员的语法。两边同时编辑的成员经过唯一绑定且新台账为 `matched_*` 时采用新成员，其余保留本地并记录决定。无法绑定的显式保护、重叠增删、并发的声明结构变化及涉及预处理指令的双边源码变更会生成阻塞计划。
- 存量脚本的 `.meta` 按原字节保留。新增脚本先找原装配使用的隔离脚本槽，槽不存在时用 `grea/unity/editable-assets/1/` 的项目相对路径 GUID。计划和应用时都会检查新增 GUID 是否与工程现有资产冲突。只改选定程序集的脚本及其同名 `.meta`。
- 需要成员级合并或核验成员保护时，计划使用本机 .NET 8 SDK 中的 Roslyn。可先用工程已有的离线编译配置核对计划输出的 `Scripts/`。应用核对计划、当前程序集文件清单、装配回执和 `Scripts/` 的 SHA-256，在独立事务目录保留 before-image 和待写入副本，逐文件原子替换并全量复验。应用失败会尝试回滚。

```sh
grea project refresh-unity-sources-plan --request request.json --expected-request <SHA256> --out refresh-plan
grea project refresh-unity-sources-apply --plan refresh-plan/plan.json --expected-plan <SHA256> --out refresh-transaction
```

`receipt.json` 记录实际安装的文件和成员选择。两条命令都是离线操作。Editor 导入、运行及行为验收使用工程各自的验收入口。

## 裁剪不可达 C# 声明

`grea code rewrite-prune` 使用 `Standalone=…` 和 `Editor=…` 两份 `rewrite-delift` 格式的编译清单分析 Unity 工程。先用 `--plan --report <文件>` 查看每个删除声明、文件和行数，再用相同的输入与 `--apply` 编译两份候选并写入。计划文件放在 Unity 工程外。源文件、编译输入、根规则或删除候选发生变化时重新生成计划。

`--keep` 接收 JSON 根清单。`types` 是含 `name` 的对象数组，可提供 `assembly` 和 `members: true`。`members` 使用 `程序集|Roslyn 文档 ID`，例如 `Example|M:Sample.Controller.OnActivate`。`files` 使用 `Assets/` 下的项目相对路径，`assemblies` 使用程序集名称。

`reflection` 可为已查明来源的动态查询提供保留范围。每项写明 `origin`（调用所在成员的程序集和文档 ID）、`kind`、`reason` 和 `names`，类型查询也可用 `derivedFrom` 指定基类型。计划记录应用的规则和仍未收窄的动态查询。运行时可从外部输入任意新名称的调用应使用默认保守分析。
