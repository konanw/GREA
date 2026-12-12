# Unity 代码分层与生成契约

> **用途**：规定开发框架与程序集依赖方向、生命周期与数据契约、宿主拆分，以及通用脚本与自动生成代码的所有权。  
> **何时阅读**：设计程序集、模块注册或代码生成时阅读。  
> **所属技能**：`grea-develop`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 命令与工具

本页涉及的 GREA 入口如下。“说明”列摘自命令帮助、核心操作合同与工具登记（保留英文原文）；参数以 `grea commands <模块> <动作>` 或 `grea system describe-tool` 的实际输出为准。

| 入口 | 类型 | 说明 |
| --- | --- | --- |
| `generate_unity_project` | 核心操作 | Generate a new staged Unity project with Editor-created prefabs, verify and publish. Existing owned projects are verified without overwrites. |
| `plan_unity_generation` | 核心操作 | Plan create-only recipe or read-only adopt. No Unity process or writes. |
| `plan_unity_project` | 核心操作 | Create a deterministic design-only Unity plan on stdout. No generation or project writes; generationReady is always false for this read-only operation. |
| `recover_unity_generation` | 核心操作 | Resume a specific interrupted generation run after identity checks. Conflicts are retained; no automatic deletion or overwrite. |
| `validate_unity_project` | 核心操作 | Read-only profile/path/dependency/assembly checks. No Unity launch, writes or runtime acceptance. |

## 程序集分层与生命周期

> **何时读**：划分 Domain/Gameplay/Presentation/Services 等程序集、设计启动场景与作用域、处理异步取消、时间与随机、存档和输入事件契约时。
> **读完产出**：asmdef 依赖图、场景与启动契约、作用域与对象生命周期表、数据种类与唯一写入者说明、存档版本与迁移策略。

本篇属于 [工程标准 v1](Unity工程规范与验收.md)（`grea-unity-project` 1.0.0）。目录见 [Unity 工程目录与资产归类](Unity工程目录与资产归类.md)；跨引擎项目的技术选型以 [原生转换规范](../../grea-recover/references/跨引擎原生转换规范.md#技术选型基线) 为准。

### 开发框架与依赖方向

**ARC-01 默认分层**：以业务所有权划分模块，同一模块跨 Domain、Gameplay、Presentation 时沿用同一模块名。小模块可在同一层程序集内分目录，不为每个类建立接口或程序集；纯规则层和 Editor/测试隔离仍须成立。

| 程序集设计名 | 所有者职责 | 允许的直接依赖 |
| --- | --- | --- |
| Grea.Foundation.Contracts | 通用接口、结果、标识；无 Unity 类型 | System 与明确锁定的纯托管依赖 |
| Grea.Foundation.Runtime | Unity 生命周期适配与诊断实现 | Contracts、Unity Runtime |
| Game.Domain | 业务状态、规则、计算；不负责播放或持久化 | System；按需使用纯 Contracts |
| Game.Gameplay | 用例与会话编排、业务端口、事务结果 | Domain、纯 Contracts |
| Game.Services | 存档/资源/设备/平台的具体适配 | Gameplay 的端口、Domain 数据、基础包和相应 SDK |
| Game.Presentation | 输入到请求、状态到视图、动画桥接 | Gameplay、Domain 的只读数据、基础包及选定 UI 包 |
| Game.Diagnostics | 项目专用快照与诊断订阅 | 公开只读契约、基础诊断能力；不反向驱动玩法 |
| Game.Bootstrap | 创建并组合上述实现 | 需要装配的各运行程序集；其他业务层不得引用它 |
| Game.Editor / 测试程序集 | 生成、校验、构建；编辑态或运行态测试 | 被检查/测试的运行程序集；运行代码不得反向引用 |

图中的箭头表示静态引用方向；外部服务实现由 Bootstrap 注入 Gameplay 声明的端口，Gameplay 不引用 Services 的具体实现。

```mermaid
flowchart TD
  B[Bootstrap] --> P[Presentation]
  B --> S[Services]
  B --> G[Gameplay 与业务端口]
  P --> G
  S --> G
  G --> D[Domain]
  G --> C[Foundation Contracts]
  D --> C
```

图省略了表中允许的其余引用，表为完整规则。`Game` 是分层示例占位符。GREA 导出的自有 Unity C# 使用根命名空间 `Grea`，例如 `Grea.Domain.Decisions`。磁盘目录仍为 `Assets/Game/Scripts`。公共包不得反向引用 Game；模块互相通过明确端口或只读结果协作，出现循环依赖先重新划分所有权，不能用全局服务定位器绕过依赖检查。

**ARC-02 编译隔离**：使用 asmdef 实施边界。Domain、Gameplay、Contracts 默认 noEngineReferences；Editor 仅在 Editor 平台编译；测试单独程序集且只在测试构建启用。只建立目录不算完成隔离；反射、预编译 DLL 与代码生成也要进入依赖审查。Unity 包的 Runtime/Editor/测试程序集应显式引用依赖，见 [官方程序集说明](https://docs.unity.com/en-us/engine/6000.0/manual/packages-list/cus-pkg-development/cus-asmdef)。

**ARC-03 接入策略**：v1 默认显式构造函数/初始化参数装配，不强制额外 DI 容器、ECS、响应式库或消息总线。已有框架按获准范围适配；小修复不顺带替换。确需第三方框架时记录版本、许可证、AOT/IL2CPP 与目标平台验证，避免同一工程并存多套初始化和资源生命周期。跨引擎项目的默认插件见 [技术选型基线](../../grea-recover/references/跨引擎原生转换规范.md#技术选型基线)，GREA 组件与这些插件的取舍见 [自研框架与主流插件的关系](Unity通用组件与Prefab.md#自研框架与主流插件的关系)，许可证登记见 [许可证与再分发](../../grea-release/references/许可证与再分发.md#3-第三方包)。

#### 场景与启动契约

默认使用配置声明的 Bootstrap 入口创建应用作用域，再加载实际内容场景；入口场景名称、加载方式和 build 场景清单由项目配置锁定，不靠数组下标或全场搜索推断。持久服务与内容场景对象有明确所有者，切场景不重复创建音频、输入或资源服务。

单独打开内容场景的 Editor 预览必须显式提供预览装配和隔离存档，不能偷偷生成生产全局对象；普通 Player 只沿正式启动链。原工程已有启动场景或固定加载顺序时先登记并适配，不能为了模板改写原初始化时序。

恢复 Unity 来源程序集与序列化类型时，先保留身份并按[目录与资产归类](Unity工程目录与资产归类.md#恢复脚本与严格目录例外)登记；上述五层约束新业务与明确获批的重构，不要求把来源类型批量改名或复制成两套实现。整包导出工程在遗留层运行期间的过渡分层与收敛步骤见[整包导出工程的分层架构](整包导出工程的分层架构.md)。

### 生命周期与数据契约

**LIF-01 作用域**：应用作用域拥有共享服务；会话/关卡作用域拥有玩法状态与任务；界面作用域拥有绑定与表现任务。创建者明确持有并释放资源，子作用域不得长于父作用域。跨作用域借用不得冒充所有权。

| 对象 | 状态及进入条件 | 退出与失败处理 |
| --- | --- | --- |
| 应用服务 | Created → Initializing → Ready | Stopping → Stopped；初始化失败进入 Faulted，并逆序释放已成功初始化项 |
| 玩法会话 | Created → Loading → Running；需要暂停时进入 Paused | 退出先阻止新命令，再取消待执行任务、清理表现并按项目事务规则结束 |
| 界面 | Unbound → Bound → Visible → Hidden → Unbound | 关闭清理本次显示订阅/任务；复用前复位；销毁后旧回调不能再写视图 |
| 池化实例 | Available → Rented → Returning → Available | 租约只允许归还一次；宿主退出清理活跃项，超额/失效对象执行明确销毁策略 |

状态名称是框架语义，不强制替换原游戏已有状态值。Bind/Unbind 与 Show/Hide 的责任必须分开；重复初始化/重复关闭应无副作用或返回明确状态错误，不能重复注册监听、创建服务或结算。Awake/OnEnable 只做局部初始化或绑定；跨模块的顺序由 Bootstrap/会话编排决定，不能依赖未声明的脚本执行顺序。

**LIF-02 取消与回调**：每项异步操作关联 operationId 和所属作用域；界面关闭、换关、对象归还、应用退出均有对应取消策略。晚到结果检查作用域代次与对象有效性；取消不等于成功，不触发完成奖励。业务提交点之前可取消，提交后按幂等结果处理；跨服务事务失败的补偿规则由 Gameplay 定义。动画事件驱动的完成不能被任意固定延迟替换。

清理模型也可能同步发布事件。进入销毁时先关闭新命令/表现回调入口，再取消任务、解除订阅并按所有权依赖释放；用 finally 或等价保障使一项异常不截断其余必要清理，重复释放与迟到回调均不能再次写入视图。Unity 对象已销毁的“假空”与托管引用不等价，不能因此跳过仍持有的托管事件解绑。Tween、Spine、协程和池化对象分别核对自己的注册者与释放者，不规定跨项目共用一个销毁实现。

涉及这些路径的改动，选择一条受影响定向用例及所交付普通包中的活跃任务退出路线，检查完整关闭尾日志和进程状态；开发包测试、场景重建或进程消失不能单独证明清理通过。正常信息日志不当异常，未归因的引擎/供应方警告另记 unknown，不能为消警而修改第三方或关闭检查。

**LIF-03 时间与随机**：区分玩法时钟、表现时钟与真实时间；暂停和后台策略显式配置。恢复工程在玩法规则层（Domain/Gameplay）保留原共享 RNG 的状态、调用顺序和消费关系；表现随机仅在不改变原语义时隔离。表现层的帧阶段、组件生命周期顺序与调度器实现使用 Unity 原生机制，不复刻源引擎；会影响规则结果的顺序在 Gameplay 中显式编排。可注入时钟/RNG用于测试，但生产路径不能偷偷切换种子或时基。

**LIF-04 编辑器重入**：记录进入 Play 的 Domain Reload/Scene Reload 配置；静态缓存、单例持有和事件订阅必须在所选配置下可重置。重复进入/退出 Play、同进程再开一局与真正关闭 Player 后重开分别测试。不能把测试进程重启清空静态状态当作生命周期清理正确的证明。

**DAT-01 数据种类**：正式数值配置、可变运行状态、持久化 DTO、UI 视图数据分别定义。物品、配方、订单、价格、奖励、冷却与关卡/棋盘初值等正式数值以产品内 UTF-8 JSON 为唯一维护源，Player 通过 TextAsset 或项目既有资源加载方式实际解析为强类型数据；SO 可引用 JSON TextAsset 与 ID→Sprite/AudioClip/Prefab，不保留重复可编辑数值表。SO/Prefab/Scene 仍管理 Unity 对象和资源引用，其他明确非数值编辑设置按项目契约维护。配置不保存玩家运行进度；退出 Play 后不能把测试状态写回配置资产。数据必须有唯一写入所有者；View 发出请求，Gameplay 调用规则并提交状态，视图根据结果刷新。

**DAT-02 存档**：定义 schemaVersion、迁移器、备份/恢复与校验失败策略；先写独立临时内容再按目标平台支持的方式提交，验证异常中断恢复。QA 使用独立 save namespace。已有恢复工程通过适配器保留旧存档键、编码和原子性语义，不能因为统一 DTO 自动改写玩家存档；迁移另行确认范围并验证关闭重开。

**DAT-03 输入和事件**：输入设备事件先转成明确业务命令，包含执行者和必要上下文。模块内优先直接调用/类型化订阅；跨模块事件说明发送者、订阅者、顺序、线程、重复与取消语义。禁止 View 在多个回调分支重复扣费、保存或发奖；不要用无边界全局事件总线隐藏控制流。

### 宿主拆分与模块注册

主界面/教学宿主是共享热点。持有数十个视图、单文件上千行时，先由一名负责人一次性抽出注册边界，再按模块并行：

| 层 | 改为 |
| --- | --- |
| 主宿主 | 定义模块接口（初始化、刷新、处理权威应答），模块自行注册；宿主只管会话、命令队列和路由 |
| 教学/引导宿主 | 按步骤类型注册 handler，模块提供目标与 hook |
| 服务端命令分发 | `kind → handler` 注册表，每模块一个文件；共享部分仅注册入口和状态结构 |
| 配置 | 按模块拆分；正式数值与资源引用分工见 DAT-01，版本由 schemaVersion 与内容哈希派生 |
| Prefab | 每模块一个嵌套 Prefab，以 Prefab 资产为准；一次性 `Create*`/`Integrate*` 安装器用完即退役，不重建覆盖人工调整 |

退出条件：新增模块只新建文件并在注册表加一行，不改宿主或命令总分发。拆分属于结构变更，不能与关键路径修复混在同一批；在既有可玩基线后进行，并以 EditMode/PlayMode 测试保护。

## 脚本与生成契约

> **何时读**：编写或命名脚本、划分生成代码与人工代码、设计或执行工程生成（plan/generate/recover）、处理重复生成与人工修改冲突时。
> **读完产出**：脚本角色与所有权表、生成计划与生成清单、冲突与恢复回执。

本篇属于 Unity 工程标准 v1（`grea-unity-project` 1.0.0）；生成后的验收见[Unity 工程规范与验收](Unity工程规范与验收.md)。

### 通用脚本与生成所有权

**SCR-01 脚本角色**：按职责命名，例如 Session、Controller、Presenter、View、Config、Adapter、Validator；名称只作导航，不能用后缀证明分层完成。MonoBehaviour 类型与脚本文件名匹配；命名空间由项目前缀＋层＋模块组成。接口只在替换实现、隔离边界或测试替身确有价值时建立。

| 种类 | 维护者 | 更新方式 |
| --- | --- | --- |
| 框架包实现 | GREA 框架维护者 | 锁定版本升级；项目不直接改安装副本 |
| 模块初始骨架 | 生成器首次创建，随后项目维护者接管 | 清单标记 seed-once；再次生成只能提出迁移建议，不能覆盖 |
| 可再生代码（明确 .g.cs） | 生成器 | 标明生成器/模板版本及所有权；输入未变时内容与 GUID 不变 |
| 人工实现与项目适配器 | 项目维护者 | 不进入再生成写入范围；通过接口、partial 扩展点或组合接入 |
| Editor 校验/构建脚本 | 包或项目对应所有者 | 与 Runtime 编译隔离；构建不能隐式执行生成 |

partial 只用于明确的生成/人工接缝，同一类放同一职责范围；不能把共享全局状态拆成多个 partial 后宣称模块已解耦。类型/字段/程序集迁移须分析 Unity 序列化与反射，按目标版本采用适当迁移方案并在 Editor 回读，不只靠编译。

**SCR-02 执行规则**：Unity API 调用遵循主线程约束；异步任务可观察、可取消，事件订阅成对清理。避免在普通 Update 中做磁盘读写、全场查找或无界分配；是否缓存/池化依实际生命周期与测量决定。UnityEngine.Object 使用 Unity 对象有效性语义，不把已销毁对象的托管包装当有效资源。

`GetComponent<T>()` 的缺失组件也可能带有 Unity 的空对象包装。`??`、`?.` 检查的是 CLR 引用，不能代替 Unity 对象有效性判断；Editor 中出现的 `MissingComponentException` 不能仅凭 Player 中未出现就忽略。确需补组件时使用 Unity 的布尔判断，例如：

```csharp
var canvas = target.GetComponent<Canvas>();
if (!canvas) canvas = target.AddComponent<Canvas>();
```

先判断父层级是否已经提供所需组件。子视图可以继承现有 Canvas 时，不为修空引用额外增加 Canvas 或改变排序。原生预检与实际 Player 分别核对组件取得、层级和渲染；托管事件清理仍按本节前面的所有权规则执行。

**SCR-03 数据与失败**：配置参数集中定义并校验，禁止散落业务魔法值和硬编码资产绝对路径。必需绑定失败返回结构化错误；不要 catch 后静默继续进入“成功”。诊断携带源模块/对象/字段和上下文，不输出凭据和完整用户数据。反射、字符串类型名、原生插件和 IL2CPP/AOT 裁剪路径需列入构建验收。

### 有界语义改写

`grea code csharp-rewrite-prepare --project PROJECT --spec SPEC --output OUT [--toolchain TOOLCHAIN]` 固定原文、编译输入和可写 C# 范围，输出独立改写工作区；`csharp-rewrite-plan` 复验工作区及兼容性。准备和计划不写目标工程，实际应用仍走明确的原生事务。

请求合同 `grea-development-agent-rewrite/1` 的 `scripts` 默认只接受已编译 Unity 对象类型。改写 Editor 静态辅助类须逐项显式设置 `scripts[].kind="editor-static"`，对应文件位于真正的 `Editor` 路径段、编译上下文含 `UNITY_EDITOR`，且 `instances=[]`。此范围只证明编译兼容，不声称原生组件、画面或业务通过；不能将普通运行时类借此放行。

静态类的程序集、完整类型、可见性、类型属性与泛型约束、字段模式、完整公开静态成员和公开嵌套类型契约均须保持；参数默认值、ref、属性访问器、事件、常量及成员属性也参与语义比较。命名空间、字段或资产迁移继续拒绝，源文件/meta/GUID 仍精确固定。未知反射或字符串类型依赖须保持显式失败或经独立来源证明后处理，不能移除输入或用编译通过替代行为还原。

完整静态 API 仅为请求中至多 16 个精确程序集／路径／类型收集，并用 `publicStaticApiCollected=true` 标明；选中的部分类型仍汇总所有声明部分。未选类型继续参与完整编译、字段及依赖分析，但其空 API 列表不构成兼容性证据，普通 `csharp-inspect` 也不因此声称完整静态 API 已核验。

`scripts` 单项示意如下；SHA、GUID 必须替换为对应现有文件的真实身份：

```json
{
  "path": "Assets/Game/Editor/Tools/Preview.cs",
  "sha256": "<source-sha256>",
  "metaSha256": "<metadata-sha256>",
  "guid": "<script-guid>",
  "assembly": "Assembly-CSharp-Editor",
  "fullType": "Tools.Preview",
  "kind": "editor-static"
}
```

### 自动生成契约

本节包含静态规划已实现的只读入口与后续生成设计。**plan_unity_project / validate_unity_project 保持静态规划静态范围；工程生成新增 plan_unity_generation / generate_unity_project / recover_unity_generation，实际限制见[Unity 工程生成与制作工具](Unity工程生成与制作工具.md#生成恢复与隔离)。** 当前 validate 不接收 Editor/PlayMode/Player 层级参数；静态规划 plan 不执行或授权写入，实际范围见[项目检查与只读规划](Unity工程生成与制作工具.md#项目检查与只读规划)。后续实现必须按 统一接口（[工具调用与证据契约](../../grea/references/工具调用与证据契约.md)） 更新 contracts.py、registry.json、schema 和 CLI/MCP 同源分发。

#### 输入与操作边界

| 操作与阶段 | 输入 | 输出和写入范围 |
| --- | --- | --- |
| plan_unity_project（静态规划静态） | 项目根、配置文件、new/adopt/refactor 模式、模块范围、比较基线 | 静态规划返回 stdout 设计计划：new 的 create 意图、adopt 的 preserve、refactor 的 review；实际移动/修改及冲突合并留工程生成 |
| plan_unity_generation | 锁定工程生成配方、new/adopt | 只读文件级 create/preserve 条目、planId 与身份；adopt 不认领资产 |
| generate_unity_project | 工程生成 planId、明确新工程根、Evidence 下的新 run_dir | 隔离 Editor 创建/回读，成功后原子发布新工程；已生成工程只校验保留，不覆盖 |
| recover_unity_generation | 原 run_dir、相同 profile/生成器/包身份 | 只在明确退出且检查点完整时续作；有冲突保留并返回 recovery_required |
| validate_unity_project（静态规划静态；其余待实现） | 静态规划接收项目根、配置、模式和范围；Editor/PlayMode/Player 参数留后续实现 | 分层 findings 与证据；默认报告问题，不自动修复；需运行的层级使用明确目标和前提 |

static 层只读源码；Editor/PlayMode/Player 层会导入、产生缓存/日志或使用隔离 QA 存储，应在执行契约声明这些副作用。使用隔离验证副本或已获准的目标，核对验证前后 Assets/ProjectSettings 指纹；发现隐式修改时单列报告，不称作纯只读检查。

上述为 MCP snake_case 名称；CLI 使用对应 kebab-case，未实现入口不注册。name 只有在实现、schema、错误契约与测试齐备后才可注册；不提前暴露不可执行的占位工具。

new 只允许空的新工程目标，不能覆盖已存在 Unity 工程；adopt 只盘点现状、配置和例外，默认不改资产；refactor 必须有获准的模块范围及行为基线，不能把整理文件自动扩大为 UI/存档/框架替换。调用方已有明确授权时直接在该范围执行，不为每个文件增加人工批准步骤。

#### 计划和生成清单

**GEN-01 可追溯输入**：计划包含 schemaVersion、planId、mode、项目身份、规范/框架/模板/生成器版本与哈希、工具链身份、配置哈希、纳入范围的文件内容/meta/GUID 指纹、依赖锁、旧/新路径、所需 Editor 操作、所有权及冲突。planId 绑定这些输入；执行前重读输入，变化返回 stale_plan 并重新规划，不能继续使用旧清单。

每个计划项至少包含 action、logicalId、source/target、expectedBeforeHash（新文件为不存在）、owner、preserveGuid、requiredBindings、reason、validationIds。所有输出解析后均在授权根内；拒绝绝对路径注入、.. 越界、符号链接逃逸、大小写/Unicode 冲突和 Windows 保留名。历史证据只引用，不改写。

工程生成清单位于 Unity 工程根 `Tools/Generated/manifests/`，记录相对路径、逻辑资产 ID、实际 GUID/必要 fileID、内容及 meta 哈希、seed-once/generated/human/package 所有权、生成版本和前次清单身份。它是项目恢复所需元数据，可按项目规则纳管；运行日志与含机器路径的过程回执放本次项目 Evidence，不随公共 GREA 分发。时间戳和 runId 属于执行回执，不写入每个再生资产造成无意义差异。

**GEN-02 重复生成**：输入和模板版本相同且生成物未变时，第二次执行不改文件内容、不更换 GUID、不增加对象/监听/配置、不新建另一套目录。新资产仅首次生成身份并写入清单；跨全新工程不要求相同 GUID，但归一化结构和绑定应等价。同工程重复运行必须保留已有身份。

**GEN-03 人工修改保护**：先比较当前文件与上次生成清单。人工文件永不覆盖；seed-once 文件只首次创建；已修改的 generated 文件默认报冲突，给出差异和迁移建议。支持字段级合并前不得把整个 Prefab 序列化重写。未知归属文件只报告，不移动、不删除。清单中消失的模板资产只能提出退休候选，不能借重生成自动删除。

#### 唯一生成源与退役

**GEN-06 唯一写入来源**：为仍需生成的窗口/组件沿用项目现有清单，登记“正式入口→Prefab/资产→生成器或人工维护源→模板/样式版本→运行布局写者→负责人”。文件或字段的生成所有权唯一；多个入口调用同一权威实现可以保留，不能分别写同一产物。只修当前实例而源生成器仍会覆盖，不算问题关闭。

核实旧菜单、批处理、集成脚本、构建钩子和运行兜底的实际调用者后，归并有效实现并更新消费者；旧写入口明确拒绝执行或转到唯一实现，保留必要历史源码与证据。不能只改名称或声称“不再使用”，也不能未核用途就盲删。已改为人工维护的资产从生成写集退出；必要兼容入口不能重新启用旧生成逻辑。项目组件的风格与绑定归项目，通用生成/验证机制经实际验证后归入 GREA 对应的工程模块，来源解析错误归入 source 模块。

完成条件是实际运行权威入口，保存重开，再以同输入重复生成：检查 GUID/引用及预期字段没有非预期差异，并在真实宿主中打开、刷新、关闭重开，确认已批准的布局与样式不回退。比较归一化的受维护内容及实际画面，不把时间戳或截图数量当判据；有意生成变更单列。拒绝覆盖人工修改只证明保护生效，不等于生成结果或视觉已验收。页面样式与布局的检查见[界面与输入](Unity界面还原与输入交互.md#布局属性所有权)。

#### 执行阶段与失败恢复

1. **预检**：验证 profile、目标版本组合、依赖、路径和写入范围；定位正在使用工程的 Editor，检测并发修改。不能另开一个 Editor 争用同一 Library。
2. **计划**：生成只读差异、风险和验证项；原资源身份、动态键、行为基线缺失时将相应项标为 blocked，其余独立只读工作可继续。
3. **暂存**：将可确定的源码/配置写入项目内非 Assets 的本次暂存目录，核验内容；记录待写文件的前像与回滚映射。已授权目标外不落临时数据。
4. **Editor 应用**：使用当前已验证 Editor 接口，通过 AssetDatabase/PrefabUtility 创建、移动和绑定。分批处理，导入/编辑锁必须在 finally 中释放；等待真实编译与域重载结束。
5. **回读**：核对生成身份、引用、字段、依赖与编译结果；写入实际状态的清单和回执，不先标完成再等待后台任务。
6. **验收**：执行本次要求的静态、Editor、PlayMode、Player 门槛；清单完成不等于行为等价。

**GEN-04 中断处理**：每步有开始/完成和产物身份。超时后先核对 Editor 是否仍在执行，再决定取消或恢复；不盲目重放整个生成。回滚只针对本次已记录改动，在通过当前指纹确认未被用户修改后，经 Editor 恢复资产与 .meta；不能执行整个工程的 git reset、删除 Library 或覆盖后续人工工作。不能安全自动回滚时标 recovery_required，保留日志、前像、受影响清单和下一步。

**GEN-05 执行失败分类**：至少区分 invalid_profile、unsupported_combination、missing_dependency、path_conflict、ownership_conflict、stale_plan、editor_unavailable、compile_failed、binding_failed、verification_failed、recovery_required。外层仍使用 GREA 现有 ok/partial/error 回执，具体错误码在实施时纳入正式契约；已有 API 不因本文自动变更。

生成不内置支付/广告凭据，不读取项目外私人缓存，不自动下载未知来源包，不把本机 .private 库存作为公开模板必需内容。Editor 连接、安装/许可和依赖恢复遵循既有 [执行路线](Unity编辑器连接与任务执行.md)。

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| Spine 运行时 | 骨骼动画运行时 | <https://github.com/EsotericSoftware/spine-runtimes> |
| Model Context Protocol | 插件工具协议 | <https://modelcontextprotocol.io/> |

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。

## 相关文档

- [Unity 工程规范与验收](Unity工程规范与验收.md)
- [Unity 工程目录与资产归类](Unity工程目录与资产归类.md)
- [跨引擎原生转换规范](../../grea-recover/references/跨引擎原生转换规范.md)
- [Unity 通用组件与 Prefab](Unity通用组件与Prefab.md)
- [许可证与再分发](../../grea-release/references/许可证与再分发.md)
- [Unity 工程生成与制作工具](Unity工程生成与制作工具.md)
- [工具调用与证据契约](../../grea/references/工具调用与证据契约.md)
- [Unity 界面还原与输入交互](Unity界面还原与输入交互.md)
- [Unity 编辑器连接与任务执行](Unity编辑器连接与任务执行.md)
