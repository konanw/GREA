# Unity 来源工程重建

> **用途**：说明从 Unity 原包全量提取、定位界面与 Prefab、校验类型树与对象身份，到重建可运行工程和代码证据链的流程。  
> **何时阅读**：来源游戏为 Unity 时阅读。  
> **所属技能**：`grea-recover`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 资源提取与引用恢复

工具推荐：AssetRipper/UnityPy提取，Cpp2IL/ILSpy/Ghidra查逻辑，unity_dependency_audit检查引用，audit_numeric_texture检查数值纹理。 入口和限制见 [工具清单](../../grea/references/工具调用与证据契约.md)。

用于 Unity 原工程恢复及其他源引擎向 Unity 的资产接入；旧网页适配只作为来源证据，不默认开展新网页项目。优先复用项目已验证工具，不因可用工具多而重复扫描整个包。

来源是 Unity 或团结引擎的微信小游戏时，先用 `grea workflow to-project` 得到能打开的工程和恢复报告，见[Unity 和团结引擎的小游戏](来源恢复操作手册.md#unity-和团结引擎的小游戏)，再按本页处理它列出的缺口。

### 全量提取基线与分类输出

本页只管理提取、原对象身份和数据保真；导入/代码接入见 [工程重建](#可运行工程重建)，运行显示见 [界面](../../grea-develop/references/Unity界面还原与输入交互.md) 和 [特效](../../grea-develop/references/Unity动画特效与事件时序.md)。

完整恢复的首次提取尽可能全面盘点包体内可访问内容并分类导出；后续按包哈希、工具版本、参数和未决依赖增量重跑，不重复覆盖原始输出。全面盘点/提取不等于无目标地人工反编译所有方法。

优先沿用项目目录；无既有结构时使用 `Analysis/extraction/<run-id>/`，下设 `prefabs-scenes/`、`textures-sprites/`、`spine/`、`audio/`、`shaders-materials/`、`models-meshes/`、`animations/`、`configs-fonts/`、`native-libs/`、`managed-code/`、`il2cpp/`。一个可导入 Unity 导出工程可以单独保留，不为分类破坏 GUID/目录引用；分类索引可指向该工程文件。

- Prefab/场景导出对象树、序列化字段、MonoScript 与组件关系；Sprite 保留图集页、rect、UV/网格、旋转、pivot、PPU 和 border。
- Spine 保留 skeleton、atlas、全部页纹理、材质、版本、动画引用与运行时缩放；音频保留原编码和可播放副本及触发映射。
- Shader/材质保留原始数据、可恢复源码/变体、纹理槽、关键字、混合/深度/stencil/队列；占位 Shader 明确标记，不能计为恢复成功。
- 3D 模型保留网格、法线/UV、骨骼、蒙皮、材质、贴图及动画；配置和字体连同关联数据一起索引。
- 原样保留各 ABI 的 SO、托管程序集及 IL2CPP metadata。为 IL2CPP 输出类型、字段、方法地址、签名、交叉引用和按模块恢复的代码；DummyDLL 仅属类型空壳，伪 C 不是完整可编译 C# 工程。

Android arm64-v8a 的标准 v29 IL2CPP 包可直接批量生成带方法体与来源账本的 C#。输入契约、支持范围和验收见 [Android ARM64 IL2CPP 方法体转 C#](IL2CPP方法体转CSharp.md#android-arm64-il2cpp-方法体转-c)。

每轮清单记录源包哈希、工具/版本/命令参数、对象身份、输出路径/哈希、依赖和恢复状态。各类别分别统计已发现、已提取、可解析、引用完整、运行已验证、失败/缺失；未发现类别也写明检查范围。输出错误日志、未解析引用及下一轮待办，不能以文件数宣称全部解出。

重跑输出新 run-id，比较新增/变化/失败项及引用修复；确认后更新当前索引，保留旧证据。原始导出只读使用，Unity 工程内的兼容修复放工作副本，并记录替代映射。

### 定位界面与 prefab

1. 确认包版本、Unity 版本、资源包清单和目标界面所处状态。检查现有导出索引。
2. 从界面类、组件字段、对象名称或已知资源进入，定位 GameObject/prefab 及脚本引用。打包后不一定存在独立 `.prefab` 文件。
3. 沿 PPtr 的文件引用和 pathID 解析依赖；记录源包和序列化文件，避免跨包 ID 混淆。
4. 导出对象树及实际组件属性，而不只导出一批名称相似的 PNG。模糊名称或图集候选只能辅助搜索，不能证明某图属于该界面。

### 类型树与对象身份的校验

- 来源版本：读取层读到 Unity 6000.7，验证样本来自 2021.3、6000.6 和 6000.7（后两个是自制工程）。6000.7 改了 UnityFS（格式 9）、序列化文件（格式 26）和类型树（格式 33），`[SerializeReference]` 数据也从对象末尾移到最前面；读取前先换回旧的写法，`rawSha256` 等按对象字节算的散列对应换回后的内容。不带类型树的 6000.7 包里，`[SerializeReference]` 字段借用布局也读不出。同样因为没有类型树，6000.7 Player 数据里的 `PlayerSettings`、`GraphicsSettings`、`BuildSettings` 等引擎设置读不出，列为未解析。AssetRipper 2.0.0 只读到格式 22，`source convert` 对 6000.5 起的包先在 `ProviderInput-<序号>` 生成格式 22 副本再导出，副本逐对象核对原始字节、类型树和资源流与原包一致，回执的 `providerInputs` 记录原包与副本散列。更新的格式、类型树存在文件外或读取失败的未验证版本，报 `UNITY_SOURCE_VERSION_UNSUPPORTED` 并写明 Unity 版本与格式号，不要放宽版本号或另写解析器绕过。
- MonoBehaviour 只有基础字段或读取失败时，先区分类型树缺失与资源缺失。可用匹配版本的程序集/IL2CPP 元数据补组件 schema，并加载承载外部 MonoScript 的依赖文件；一个导出器读不出字段，不证明原包没有该组件。
- 补 schema 后同时核验字节完整消费、基础头字段、脚本类型及 PPtr 目标。能读完全部字节仍可能存在对齐错误；异常 fileID、无法解释的 pathID 或字段类型应回查原始头和依赖。关闭严格读取仅可辅助定位，不能作为完整恢复的证明。
- 对象身份包含包、序列化文件和 pathID；PPtr 的 fileID 相对所属文件解析。面向 JavaScript 的清单将 64 位 pathID 写为字符串，在 JSON 解析前保住精度。
- 运行时资源名或路径应优先取实际 getter/加载调用结果。单个路径未命中，只排除该路径，不能据此宣布整个界面资源缺失。保留精确来源和文件校验值，避免把公共内容包、默认主题包、编辑页或另一功能分支混为一体。

裁剪布局通过源字节核验后，可随默认工程转换写回原生对象。逐字段验收使用两个独立的 Editor 进程，检查组件归属、脚本、字段及引用在保存重开后的身份，详见[裁剪类型树的 Unity 字段写回](Unity载荷恢复与资源接回.md#裁剪类型树的-unity-字段写回)。

WASM 导入进入 JavaScript 平台 SDK 时，按原导入表、消息接收对象和回调时序恢复宿主调用。见[从 WASM 导入恢复 JavaScript 宿主回调](历史文件清单复核.md#从-wasm-导入恢复-javascript-宿主回调)。

运行时资源键、包版本和跨包依赖的 Player 重放，以及宿主和程序集的来源核验，见[Unity 动态资源请求与外部依赖](Unity载荷恢复与资源接回.md#unity-动态资源请求与外部依赖)。

恢复原启动链时，将版本目录和程序集读取接到场景原有组件，再从默认入口核对首次资源请求、真实切场景和新场景的首次生命周期。[将资源和程序集接回启动方法](Unity载荷恢复与资源接回.md#将资源和程序集接回启动方法)

### Unity 原工程恢复的显示检查

导出后的画面问题按 [界面显示](../../grea-develop/references/Unity界面还原与输入交互.md#unity-原工程恢复的显示检查)、[Shader/Spine 接入](#shader-与-spine-接入回读)、[特效排错](../../grea-develop/references/Unity动画特效与事件时序.md#特效排错顺序) 处理。本节保留旧锚点作导航；实际规则只在对应专题维护。


当可编辑场景和恢复出的 WASM 代码已分别通过检查，可按原 MonoScript 身份将二者装配到同一个独立工程，并对照装配前后的默认场景与字段引用。[场景与可执行脚本装配合同](WASM全范围候选与全量编译.md#将恢复的脚本装回原-unity-场景)

## 可运行工程重建

工具推荐：unity_dependency_audit、unity_asset_ledger、Unity CLI/Pipeline；包恢复先查grea/.private/backups/unity-packages。 入口和限制见 [工具清单](../../grea/references/工具调用与证据契约.md)。

新增或获准标准化工程时，按 [工程标准 v1](../../grea-develop/references/Unity工程规范与验收.md) 选择目录、依赖和生命周期契约；框架包与受限生成器已经提供，实际范围见 生成与恢复（[Unity 工程生成与制作工具](../../grea-develop/references/Unity工程生成与制作工具.md)）；它们不能代替原版资源恢复。

### 工程路径与版本

先读取局部 AGENTS、ProjectVersion、Packages 与状态入口；新建仅在确认没有目标工程后执行，使用空闲 project-XX。源游戏 Unity 版本与目标编辑器版本分别记录，不能为了“最新”自动升级。用户要求升级时备份 Packages/ProjectSettings，检查脚本、程序集、Shader、Spine 和构建工具引用，再由新编辑器打开验证。

复用另一项目的中间数据时记录源包哈希、源文件路径与哈希、方法证据及验证状态；被移植版本只是参考实现，必须回到原包代码核对。不要把网页近似算法重新写成 C# 就称为 Unity 原版逻辑。

### 原始导出到可运行工程

1. 原始导出保留在 `Analysis/AssetRipperExport` 或既有目录，只读作为依据。工作工程的导入副本与修复副本分开，名称沿用项目约定。
2. 以原场景/Prefab 为根计算 GUID 闭包；保存 `.meta` 与引用身份。审计文本依赖之外，还查 Resources.Load、Addressables、AssetBundle 与代码拼接路径的动态资源。
3. 排除未经核对的导出脚本空壳、重复的 Unity/TMP/Spine 程序集；记录被排除的组件身份与恢复计划，不把所有 Missing Script 直接删掉而丢失序列化证据。
4. 脚本重映射使用原程序集 GUID + fileID + 类型身份 → 目标 MonoScript GUID/fileID；不能凭同名取第一个脚本，DLL 类型 fileID 也不能一律当源脚本的 11500000。映射表项目专用，不能复用其他工程的 GUID 或绑定数值。
5. 通过编辑器 AssetDatabase/PrefabUtility 导入与修复工作副本。活编辑器可连接时禁止外部手改场景/Prefab YAML；导入批处理使用 try/finally 恢复 AssetDatabase 编辑状态。
6. 等待导入与域重载结束，检查 Missing Script、资源引用、纹理、材质、字体与控制组件；先让一个原 Prefab 在真实 Camera/Canvas 下显示，再扩展整个系统。

### 已有工程补充Unity静态Prefab来源

用户明确批准按根Prefab补充来源时，恢复子任务可输出限定静态候选，已有业务继续按开发阶段维护；不把每次补源变成全包重导，也不等完整IL2CPP/WASM方法恢复才交可编辑静态资源。独立候选不能覆盖已有Unity工程，采用/映射/回滚由 GREA 工程采用命令和项目负责人执行。

按开发用途选不同真实根，记录原包版本/hash、container/serialized file/对象ID、跨包依赖与实际导出范围；原包和其他版本交接件分别固定，不用复制状态凑样本。核父子/Transform/RectTransform、节点状态、组件类型与序列化字段、Sprite/字体/材质/Shader、遮罩排序、嵌套及静态姿态；未知类型树、缺源、映射未支持、采用冲突和未接线分别报告。源对象身份到目标GUID/localID/type须可追溯，不能只凭同名或文件数。

DummyDLL只证明类型/字段/schema，保留原禁用状态及未知业务处置，不删除未知组件或用空方法冒称恢复；来源映射、静态可见、原生保存独立重开、代表编辑后变化、目标Player和实际业务分项验。至少一完整开发模块经固定公开链增量采用后才关闭该消费者项；原生静态通过不能外推全包或整游戏通过。

调用能力以当前实际固定provider/CLI合同为准。新版本开发计划不代表GREA已适配；收到精确包/能力/原始正反例后做有限公开调用，不只放宽版本号、不复制解析器。已有生成态、原生保存态和项目采用态分别固定身份；无需为新来源重跑未受影响的既有项目矩阵。

### 代码恢复证据链

| 产物 | 可用于 | 不可声称 |
| --- | --- | --- |
| 原 Mono 程序集有方法体 | 反编译、控制流和常量核对 | 自动等同原项目源代码/注释 |
| DummyDLL / return default 空壳 | 类型、字段、签名与序列化 schema | 原业务实现已恢复 |
| IL2CPP dump/script 索引 | 方法地址、类型、字段、定位 | 任一方法逻辑正确 |
| Ghidra 伪代码/反汇编 | 分支、结构、调用、内存布局的静态依据 | 可直接编译的 C# 或完全准确类型 |
| 跨语言转写 | 经逐项核对的实现 | 原生严格一致，除非已有对照 |

每个恢复模块记录方法签名/地址、原 SO 和 metadata 哈希、入口与调用者、字段与返回值布局、状态写入、随机/时钟、目标实现及验证。先恢复数据模型与执行顺序，再对关卡数值比较；配置相同不证明算法相同。

重点复核值类型返回、打包整数高低位、符号扩展、数组初始化、缺省值、状态机 MoveNext、委托/回调和虚调用。任务经验中，高 32 位曾被误读为“记录存在”而非完成状态；遇到类似结构先查构造与消费者，不依据一个变量名猜语义。原版有条件替换已有记录，不可随意改成 upsert。

Ghidra 优先复用同哈希的现有数据库，以方法地址清单定向恢复。已完成分析的数据库才考虑只读/noanalysis 路线；目标本身未分析时不能禁用分析后将缺失当空方法。脚本应输出方法清单、失败原因、调用关系与代码到新目录，不用循环全库导出掩盖类型问题。

### 运行时和资源兼容

Spine 先读取数据版本再选择运行时，不根据机器已有 Spine41 就用于 3.8 数据。保留上游来源、提交与 LICENSE；修改兼容 API 的工作副本，配置目标 Editor/Library 引用，不硬编码旧编辑器路径。只有 Editor 编译和真实动画播放通过后才算接通。

Shader 同名不保证同实现：以实际资产路径、属性、渲染队列和关键字核验。TMP 字体为空时不要继续访问材质；先修字体引用。SpriteSkin、BoneFollower、遮罩和运行时资源替换是功能组件，不应因为场景暂时可见就忽略。

具体缺图、Spine 页名/尺寸、排序、占位 Shader 的顺序见 [资源逆向恢复](#资源提取与引用恢复)。不要把特定游戏的动画名、骨骼偏移、奖励或费用写成通用默认值。

### 原包与可运行中间版本的区别

已解压H5或前一版网页工程可能含登录屏蔽、平台桥接、自动测试入口或格式化修改。先对原包成员做逐字节哈希，必要时按模块正文比较并解释包装/换行差异；“文件数一致”不证明原逻辑未修改。保留原件、中间版本、目标实现三个层次的来源。源不是Unity时，用原数据重建Unity对象，不称为恢复出原作者Unity源码。具体网格/骨骼/坐标契约见 [跨引擎恢复](跨引擎原生转换规范.md)。

### 加密或热更新代码的定位边界

方法索引存在但磁盘SO缺少可直接定位的方法体时，先区分磁盘文件、运行时解码/映射后的代码、静态注册表和元数据身份。地址槽是“方法身份到代码位置”的定位证据，不是方法体；读取地址表不等于恢复了算法。先复用已有同版本代码捕获，建立模块/类型/token→地址槽→运行地址/RVA→代码段→调用链的可核验映射，不能用相邻地址猜身份或把多个共享泛型地址当多份独立实现。

只有现有授权覆盖时才读取目标游戏的运行时映射或静态表；核对包版本、模块基址、计数、段边界及只读范围。说明为何磁盘SO/metadata不足，以及本次到底读的是代码、地址还是不可变元数据。沿用用户已明确扩大且仍适用的授权，不按历史小批次反复申请；该授权不自动扩展到玩家/账户对象、注入或整个进程导出。原始快照、方法清单、探针和常量继续留项目，不提升为通用解密能力。

### 动态代码与时序

Prefab 不能独自解释运行结果。结合初始化、数据绑定、按钮回调、状态切换、动画事件和销毁流程，恢复真实行为。

IL2CPP 静态分析先用 metadata/类型/方法地址限定范围，再追字段和调用者。方法名、伪 C 代码和单个函数内未出现调用都不是充分结论；必要时查看异步状态机、回调和交叉引用。静态证据与原版行为交叉核对。

动画恢复关注 Clip、Controller、曲线插值、父子变换、active/alpha、事件、声音和完成回调。音频触发可能在 Clip 外，不因找到音频就猜播放时刻。目标运行时不支持的行为必须说明适配边界。

### Shader 与 Spine 接入回读

- Unity 来源的 `source convert --unity-editable-shaders` 在受管 UnityPy 环境中重建，在候选内将有可读 GLES 程序的 Shader YAML 转为 ShaderLab，并按新存储类型重绑引用。分批转换同一源路径时，使用原属性、渲染状态与程序证据生成稳定 GUID。若着色器本身缺程序，仅可使用原始输入中完整 authored form 相同且程序一致的对象。共享 Shader 所在 bundle 必须属于待转换输入。
- 同一选项用原始 Shader 属性类型和 Renderer 曲线的打包绑定恢复可编辑属性名，保留关键帧和数值绑定 ID。核对 `unity-shader-export.json` 内成功与拒绝项，再用目标 Editor 检查 Shader 导入、材质引用和动画采样。已采用工程中的旧 GUID 应以源对象和目标程序证据对应后迁移。

- 遇到 DummyShaderTextExporter 等占位导出，先恢复匹配渲染管线的正式 Shader。先检查 Shader 是否定义目标属性，再改颜色；对没有 `_Color` 的 Shader 反复设颜色不能修引用问题。
- Spine 运行时匹配数据版本；atlas 页名与纹理绑定名、导入后的真实尺寸应一致，检查运行材质非空、旧导出网格与新骨骼渲染是否重复。动画名取原序列化动画引用；骨骼挂载、屏幕定位和标题跟随还需追运行代码。

- UnityEngine.Object 的存活判断使用 Unity 的 null 语义；带失效原生对象的托管包装可能不被 `??` 识别。MissingComponent/空字体问题先查引用和生命周期，不把所有空值都归为这一原因。

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| Spine 运行时 | 骨骼动画运行时 | <https://github.com/EsotericSoftware/spine-runtimes> |
| AssetRipper | Unity 资源导出 | <https://github.com/AssetRipper/AssetRipper> |
| Cpp2IL | IL2CPP 元数据还原 | <https://github.com/SamboyCoding/Cpp2IL> |
| ILSpy | 托管程序集反编译 | <https://github.com/icsharpcode/ILSpy> |
| Ghidra | 原生代码分析 | <https://github.com/NationalSecurityAgency/ghidra> |
| Unity Addressables | 资源寻址与加载 | <https://docs.unity3d.com/Packages/com.unity.addressables@latest> |
| TextMeshPro | 文本渲染 | <https://docs.unity3d.com/Packages/com.unity.textmeshpro@latest> |

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。

## 相关文档

- [工具调用与证据契约](../../grea/references/工具调用与证据契约.md)
- [Unity 界面还原与输入交互](../../grea-develop/references/Unity界面还原与输入交互.md)
- [Unity 动画、特效与事件时序](../../grea-develop/references/Unity动画特效与事件时序.md)
- [Unity 工程规范与验收](../../grea-develop/references/Unity工程规范与验收.md)
- [Unity 工程生成与制作工具](../../grea-develop/references/Unity工程生成与制作工具.md)
- [跨引擎原生转换规范](跨引擎原生转换规范.md)
