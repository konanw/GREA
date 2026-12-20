# Unity 资源加载与代码热更新

> **用途**：规定资源依赖与来源身份、资源键与后端、句柄释放、热更新平台与程序集、更新失败恢复及分层验证。  
> **何时阅读**：设计资源加载或代码热更新时阅读。  
> **所属技能**：`grea-develop`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 命令与工具

本页涉及的 GREA 入口如下。“说明”列摘自命令帮助、核心操作合同与工具登记（保留英文原文）；参数以 `grea commands <模块> <动作>` 或 `grea system describe-tool` 的实际输出为准。

| 入口 | 类型 | 说明 |
| --- | --- | --- |
| `grea asset apply-resource-backend` | 模块命令 | Prepare or stage a pinned YooAsset source-key adapter; native validation and business wiring remain explicit. |
| `grea asset prepare-resource-backend` | 模块命令 | Prepare or stage a pinned YooAsset source-key adapter; native validation and business wiring remain explicit. |

本篇规定获准恢复工程或维护工程的资源后端接入、代码热更新和验证边界。资源加载、资源更新、代码更新分别选择与验收。只有当前任务需要的模块才启用，第三方包存在不代表工程已经接入。

## 技术分工

| 层次 | 默认选择 | 职责与边界 |
| --- | --- | --- |
| 业务资源接口 | 保留工程现行接口与资源键 | 控件/战斗代码不直接依赖下载器和SDK；保留取消、回调、生命周期语义。恢复来源接口与新增适配分别标识。 |
| 本地开发 | Unity原生资产与已验证的键绑定；接入YooAsset后采用其编辑器模拟模式 | 不要求先上传资源或连接原厂服务。资产身份仍由GUID/localID固定，键映射可审计。 |
| 资源构建与分发 | YooAsset官方源码包及项目适配 | 负责资源依赖、包构建、加载、下载缓存及版本清单。优先复用成熟SDK，不在GREA里另写同类下载/包管理框架。 |
| C#代码更新 | 按目标平台启用HybridCLR | 固定启动层与稳定接口留在AOT；获准热更业务分程序集。纯Editor验证不要求安装改造的IL2CPP。 |
| 编排与验收 | GREA | 固定版本、生成/校验映射与适配候选，执行工程采用、原生检查及后续构建验证。SDK本身作为游戏工程依赖，不搬入GREA产品仓库。 |

已有工程只在获准范围内迁移；上表是目标架构，不能据此静默替换所有原加载器。多条来源链同时存在时，分别核对主游戏、子游戏、启动资源与代码包；从程序集名称发现依赖不等于证实其调用范围。涉及来源取证，转[恢复阶段](../../grea-recover/SKILL.md)。

## 内容范围先于技术接入

项目明确排除的独立小游戏与活动小玩法，仅保留来源资料及历史取证，不为其恢复业务、安装专用依赖或接入运行。共享的YooAsset/平台能力可以服务主游戏，须有独立的主游戏用途和验证；不因复用同一SDK恢复被排除的内容。已导出资产与已验方法保持历史身份，正式入口及资源清单是否移除引用另做明确范围检查。方法分母按[来源范围盘点](../../grea-recover/references/来源恢复操作手册.md)保留原始总数并单列用户排除数，不将排除视为完成。

## RES-01 依赖与来源身份

- 先盘点当前资源入口、资源键、源码/包版本、程序集引用、来源加载分支、配置/缓存及原生资产身份。原方法实现、来源声明、第三方提供者和目标适配分别统计。
- 第三方SDK优先采用匹配的官方源码包；核对原API与定制差异后选择固定版本，不把反编译SDK方法数当作业务恢复进度。无法对应的成员保留具体缺口，不能按名称批量宣布提供者已覆盖。
- Unity精确版本、目标平台、后端、UPM来源与commit/tag、manifest/packages-lock指纹形成同一依赖记录。工程内安装与验证，不更换全局Editor或全工作区SDK。
- 现有源码、程序集名、.meta/GUID/localID、字段及序列化绑定保持原身份。确需改变时按[资源迁移](Unity重构与资源迁移.md)逐项建立对应与回退证据。

## RES-02 资源键与后端

- 稳定资源键与物理目录分离；目录遵循[Unity 工程目录与资产归类](Unity工程目录与资产归类.md)。每个键固定来源、目标资产GUID/localID、目标类型及包归属。大小写、分隔符、扩展名规则由明确的现行合同决定，不静默改变。
- 开发与发布使用同一业务入口。后端显式选择本地绑定、编辑器模拟或已初始化的YooAsset资源包；不因某后端失败而暗中切换到另一份同名资产。
- 缺失键、错误类型、失效包、校验失败、取消及未初始化分别表达。错误不得伪造成成功资源；本地恢复资料不连接原厂服务。
- 新资源包从当前可开发工程构建，生成自己的版本清单和分发地址。保留原件取证身份；原包缓存、加密数据或旧清单不等同新工程可直接发布的包。
- 数值配置沿用唯一UTF-8 JSON制作源与运行时强类型读取；资源清单只承担寻址、依赖和发布身份，不复制配置事实。

## RES-03 句柄、取消与释放

- 每次请求的所有权明确，底层YooAsset句柄只由其适配层释放一次。原业务资源句柄与SDK句柄之间建立对应，避免两层分别卸载共享资产。
- 取消后不得向已退出页面回调；晚到的完成结果按对应代次和所有权释放。是否真正取消底层请求、缓存命中是否同步回调，都必须声明并验证。
- 页面/战斗作用域退出释放自身持有项；其他消费者仍在使用时不能卸载共享资源。实例对象销毁、共享资产引用释放、包卸载是不同操作。
- 并发同键请求、失败重试、重复释放、提前退出、场景切换和回调内异常须有行为验证。恢复原版时保留有证据的状态修改顺序；修正来源缺陷作为明确行为变更另记。

## HOT-01 平台与程序集

- 资源更新和代码更新使用不同开关与验收记录。目标平台允许的发行方式先核对官方资料，不能由WebGL可执行能力推断小游戏渠道允许在线替换DLL。
- 固定启动层负责资源后端初始化、兼容检查、失败处理和进入业务；稳定接口与跨程序集数据合同留在AOT。业务热更程序集不被AOT层静态反向引用，不与主包重复编译同名类型。
- 补充所需AOT元数据后，按依赖顺序加载热更程序集，再加载/实例化挂载这些类型的Prefab或Scene。核对程序集名、类型、方法签名、泛型约束和资源序列化身份；不能仅验证Assembly.Load成功。
- 普通工程源码模式与热更程序集模式显式区分，不能在同一运行实例重复加载两份业务类型。恢复源码的Editor编译通过不等于目标IL2CPP/热更通过。
- HybridCLR精确版本须与Unity版本、构建平台和AOT制品共同锁定。引擎/AOT依赖变化时重新生成并验证对应制品；不把运行时加载DLL等同任意修改主包。

## HOT-02 更新与失败恢复

版本记录关联代码包、资源清单、配置版本和兼容基线；成功校验并完成候选检查后才切换当前版本。保留上一可用版本与失败回执，避免部分下载覆盖唯一可运行版本。失联、文件缺损、版本不匹配和初始化失败须有确定出口。资源版本的发布、按比例放量和回滚用 `grea build content-publish`、`grea build content-rollout` 和 `grea build content-rollback`，游戏端用框架包的 `ContentRollout`，见[资源热更、放量与回滚](../../grea-release/references/游戏构建与版本发布.md#资源热更放量与回滚)。构建、上传和正式发布沿[构建与版本发布](../../grea-release/references/游戏构建与版本发布.md)及本期授权执行，接入SDK不自动触发发布。

## RES-ACC 分层验证

| 层次 | 必验内容 |
| --- | --- |
| 来源与静态 | 原调用范围、版本、资源键映射、目标类型、GUID/localID、程序集和约束；来源缺口与适配单列。 |
| Editor编译 | 当前包图可解析、程序集无重复/循环、生成代码与业务入口编译通过。 |
| Play Mode | 实际资源身份；加载/取消/晚回调/共享引用/释放/异常；代表UI与战斗入口原节点运行。模拟服务与真实SDK调用分别报告。 |
| 目标Player | 固定平台的资源包构建、加载/释放、启动与内存；启用代码更新时还须补元数据、加载DLL、实例化Prefab和执行方法。 |
| 更新交付 | 初装/增量/断网/损坏/重试/兼容拒绝/回退；远端更新只在获准环境和发布范围验证。 |

规范条款不代表GREA已经自动生成所有后端。现有键绑定及资源请求候选能力见[来源恢复操作手册](../../grea-recover/references/来源恢复操作手册.md)，实际可调用命令见[GREA 命令参考](../../grea/references/GREA命令参考.md)。新增自动化必须与实现、契约、测试和技能说明同步，未实现能力不得写成可执行命令。

## 当前可执行的资源后端候选

`grea asset prepare-resource-backend --project <Unity根> --manifest <输入JSON> --expected-manifest <SHA256> --output <新候选目录>` 生成源码候选，不修改工程。输入 `schemaVersion:1`、`provider:"yooasset-3.0.6"`、`packageName`；`dependencies` 固定 `manifest.json`、`packages-lock.json` 的 SHA256；`prerequisites` 固定现有 `Assets/Game/Scripts/Services/Resources/GreaAssetBinding.cs` 与 `Grea.ResourceBindings.asmdef` 的 SHA256；`evidence` 是包含 `path/sha256` 的来源证据列表；`bindings` 每项包含 `key/asset/guid/sha256/metaSha256`。

当前适配精确锁定 YooAsset 官方 3.0.6 提交 `3b4cfb36cc2e81b9558ab74d65fee2cf2eac2804`，UPM Git 来源为 `https://github.com/tuyoogame/YooAsset.git?path=Assets/YooAsset#3b4cfb36cc2e81b9558ab74d65fee2cf2eac2804`。工具只验证已安装的依赖，不自动下载安装。版本不同先评估 API 并验证，不绕开校验改版本字符串。

`grea asset apply-resource-backend --project <Unity根> --manifest <候选目录/resource-backend.json> --expected-manifest <计划SHA256> --output <新回执目录>` 先校验依赖、资源和候选指纹，增量写入 `Assets/Game/Scripts/Services/Resources/YooAsset/` 的适配器、键映射及独立程序集；保留现有业务入口。现有不同内容拒绝覆盖，原样重复执行幂等。此动作不安装热更包、不改变业务提供者、不计作源方法恢复。

当前键合同沿用已采用 `GreaAssetLoader.NormalizeKey`：ASCII小写、反斜杠转正斜杠，拒绝空段、点段、冒号。不同原版键合同不能直接套用。映射目标目前只支持 `Assets/Game/Content/` 下的主资产；子资产寻址须另行实现并验证。

更新已有键映射时，输入可提供 `sourceRevisions`，只允许 `Assets/Game/Scripts/Services/Resources/YooAsset/GreaResourceLocations.cs`，其值必须包含旧源码 `sha256` 与旧 `.meta` 的 `metaSha256`；工具只在指纹一致时修订，重复采用保持幂等。原生收集器的对应更新使用 `collectorBefore:{sha256,metaSha256}`；辅助器先核对旧内容及元数据，再用 EditorUtility.CopySerialized 更新原资产，保留GUID。没有显式旧指纹的内容冲突仍拒绝，不据此开放SDK适配器任意覆盖。

候选附带受信原生辅助源码 `ResourceBackendWriter.cs`。在 Unity Editor 编译后调用 `ResourceBackendWriter.Build(计划路径, 计划SHA256, 回读TSV路径)`，完整预检资源与GUID，再通过 AssetDatabase 创建 `Assets/Game/Content/Config/ResourcePackages/GreaBundleCollectorSetting.asset`。已有其它收集器配置或冲突内容会拒绝，不隐式合并。回读记录实际主资产类型及 GUID/localID。业务键经生成的映射转为准确资产路径；资源资产无需搬迁。YooAsset官方编辑器模拟构建、包初始化、清单加载仍由工程启动/验证代码显式执行。

运行时以 `new GreaYooAssetBackend(已就绪资源包, GreaResourceLocations.Create())` 创建作用域，`Load<T>` / `LoadAsync<T>` 返回持有单个 SDK 句柄的 `GreaYooAssetLease<T>`。状态区分加载、成功、失败、取消、已释放；回调可能在缓存命中时同步执行。`Cancel` 仅取消仍在等待的消费者，抑制后续回调并释放其句柄，不承诺取消底层共享下载；`Dispose` 释放作用域/句柄，重复调用安全。共享资产不由适配层 Destroy/UnloadAsset，失败无隐式后端回退。调用须在创建后端的 Unity 主线程；平台下载、网络更新、Player与HybridCLR验证继续按上方分层要求执行。

## 官方依据

- [YooAsset官方仓库](https://github.com/tuyoogame/YooAsset)：资源寻址、引用计数、构建、运行模式和版本管理。
- [YooAsset安装与平台](https://www.yooasset.com/docs/guide-editor/QuickStart)：包安装及支持范围；具体工程仍需原生验证。
- [HybridCLR加载和运行](https://www.hybridclr.cn/docs/basic/runhotupdatecodes)：依赖顺序、程序集加载与挂载脚本Prefab。
- [HybridCLR安装](https://www.hybridclr.cn/docs/basic/install)：版本与工程内IL2CPP依赖。
- [抖音WebGL方案兼容性](https://developer.open-douyin.com/docs/resource/zh-CN/mini-game/develop/guide/game-engine/rd-to-SCgame/unity-game-access/install-connect/access-engine-advice/sc_webgl_compatibility)：平台代码更新限制。执行时重新核对目标平台现行政策。

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| HybridCLR | C# 代码热更新 | <https://github.com/focus-creative-games/hybridclr> |
| YooAsset | 资源管理与热更新 | <https://github.com/tuyoogame/YooAsset> |

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。

## 相关文档

- [skills](../../grea-recover/SKILL.md)
- [来源恢复操作手册](../../grea-recover/references/来源恢复操作手册.md)
- [Unity 重构与资源迁移](Unity重构与资源迁移.md)
- [Unity 工程目录与资产归类](Unity工程目录与资产归类.md)
- [游戏构建与版本发布](../../grea-release/references/游戏构建与版本发布.md)
- [GREA 命令参考](../../grea/references/GREA命令参考.md)
