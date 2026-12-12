# Prefab 与视觉资产恢复

> **用途**：说明成组 Prefab 恢复、三层对照、组件续跑，以及可编辑视觉资产的原生计划、执行与采用。  
> **何时阅读**：批量恢复 Prefab 或可编辑视觉资产时阅读。  
> **所属技能**：`grea-recover`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 命令与工具

本页涉及的 GREA 入口如下。“说明”列摘自命令帮助、核心操作合同与工具登记（保留英文原文）；参数以 `grea commands <模块> <动作>` 或 `grea system describe-tool` 的实际输出为准。

| 入口 | 类型 | 说明 |
| --- | --- | --- |
| `grea asset audit-spine-attachments` | 模块命令 | Check pinned Spine 3.8 binary attachments against exported atlas text. |
| `grea asset prepare-bundle-models` | 模块命令 | Prepare pinned static models for native Unity recovery. |
| `grea asset prepare-visual-assets` | 模块命令 | Pin source-derived texture, atlas and dynamic font plans for Unity. |
| `grea asset prepare-sprite-geometry-repair` | 模块命令 | Prepare source-proven logical/trim geometry repair for pinned adopted Sprites; no Editor or project write |
| `grea asset reconstruct-gles-shader` | 模块命令 | Reconstruct editable ShaderLab from serialized GLES source. |
| `grea asset recover-unity-editable-consumers` | 模块命令 | 从原场景的序列化引用恢复可编辑资产，在独立 Unity 候选中保存并冷读。 |
| `grea asset verify-visual-assets` | 模块命令 | Read native visual objects and their persistent references. |
| `grea prefab continue-static-prefabs` | 模块命令 | Continue pinned component families in a fresh plan without rerunning source normalization |
| `grea prefab recover` | 模块命令 | Recover selected Unity-source Prefabs from exact reader/provider caches and structural type evidence |

## 成组 Prefab 恢复与采用

正式入库先执行 [Unity 工程目录与资产归类](../../grea-develop/references/Unity工程目录与资产归类.md#恢复资产正式入库) 的采集、标准目录生成与原生复验。恢复缓存、源包地址和合并分片只保存在工程外的台账。新候选遵循 GREA 目录布局 2.2；冻结的早期候选由各自版本映射读取。


完整页面或同类 Prefab 按组处理。使用 GREA 的 Prefab 和 asset 操作生成有来源身份的候选，在独立工程核查采用结果，再接实际业务。工具负责可重复的转换；原节点、布局、字体和引用的共同问题在工具中修复。

### 批次输入与实际执行

1. 固定来源版本、根对象、容器和依赖。区分子对象、图集/图片、字体、材质和运行时键；未解析引用单列。
2. 确认最新**适用且已固定**的候选及精确提交/制品身份。其他来源路线的新版本不自动适用；默认发现、安装或候选版本登记不证明已经转换或采用。输入原件只读，输出与当前工程分离。
3. 通过 `grea prefab recover` 执行成组恢复并保存实际输入、结果清单、映射和失败原因。按固定清单分块处理，保持来源身份一致。
4. 只导入受影响根与完整必要闭包，不为局部恢复全游戏重导；也不能只拿入口或几个静态子集代替整页。计划、lookup、IR、测试数量、exit0 或保存成功均不作为批量恢复完成。

### 三层对照与共因修复

逐批比较同版本原始 Prefab/画面、GREA 静态候选与项目采用态。核层级、RectTransform、锚点/坐标、图片、文字、字体、材质与组件引用。动态内容必须由真实条目和容器驱动。

输入足够即运行转换；必要的动态模板/布局发现沉淀为通用工具能力，不扩展完整脚本恢复。恢复中间代码、映射、IR、中间 JSON 或 completed=true 都不是实际的 Unity `.prefab`；先消阻断共因并走原生导入，不等全部警告清零或无关打包。

转换问题在恢复实现中修正；工程合并问题在采用实现中修正。按同一入口复验受影响的样本与消费者；保留初始失败及仍待核实的范围。见[故障排查](../../grea/references/故障排查与重试规则.md)。

### 先静态、后业务

采用前由项目主开发保全现有 WIP、GUID、存档和已验业务，停止继续扩展已被否定的自由拼贴作者，并核实际目标引用和[唯一写入来源](../../grea-develop/references/Unity代码分层与生成契约.md#唯一生成源与退役)：旧生成器、集成脚本或构建钩子仍能写同一产物时，先转到唯一入口或退役，避免覆盖新 Prefab。候选到齐后经既有采用入口按来源/目标映射接入，不整库覆盖。原可用成果在新候选完整接入前保留。

完整静态界面达到有据可用状态后，再将现有 Presenter/接口/服务命令绑定到原生完整组件。原奖励槽、排行行、卡片等可由运行时数据动态生成；用户明确的业务规则改变也不授权自由改 UI，必要差异最小化并单列。对象通过序列化引用接线，不把源 ID/节点路径变成 Player 运行时解释器。

四类结果分别记录：纯转换静态恢复、工程采用与保存重开、同版本画面/屏幕适配/正常输入、现有业务接线。构建成功或无 Missing Script 不能替代视觉对照。业务代码和契约未变的已通过结果直接引用；只复验改动影响的 UI、资源和绑定，新绑定确实影响状态/命令时只验受影响路径，不重新练号或全链重跑，测试数据按[运行验收](../../grea/references/测试验收与结果交付.md#运行验收)。共享 Editor/桌面按实际资源所有者与用户优先规则操作；离线恢复不等待无依赖的打包或其他产品开发。

结束须有整批转换与采用身份、通用缺陷的公开入口消除证据、完整静态界面和实际 UI 对照、正常业务接线，以及替代作者不再覆盖成果。工具和项目各自更新既有[权威任务源](../../grea/references/开发计划与进度管理.md#权威任务源与派生记录)，不新建按页竞争台账；总体验收由本次指定负责人完成。工具或规范修正后按[规则与版本分发](../../grea/references/候选采用与工程事务.md#规则与版本分发)核实际消费入口。


### 固定候选的组件续跑

已有规范化 IR、来源清单和计划时，使用 `grea prefab continue-static-prefabs --request REQUEST.json --expected-request SHA256 --output OUT`。请求 schema 为 `grea-recovery-static-prefab-continuation/1`；`plan`、`planManifest`、`ir`、`sourceManifest` 分别提供绝对 `path` 与精确 `sha256`，`families` 显式选取 materials、animation、spine、mask、sort、layout、text、controls。按所选族附加引擎证据与 Spine 运行时固定输入；输出到新目录，再经 source export 与 project native-import 验证，不能改写已验候选。

`controls` 保留 EditBox 静态引用以及 Graphics 已序列化的数据；Unity 支持普通节点和 PrivateNode 的非负有限线宽、32位 packed 描边颜色与未序列化材质状态。未支持的字段、绘制命令或不明材质拒绝，不能补造原始绘制逻辑。生成组件保持禁用；持久化身份、字段与引用必须从所属 Prefab 回读，保留数据通过仍不等于原生绘制/输入行为通过。

需要补齐业务组件静态默认值时，在 `source plan` 提供 `--static-source-bundle` 和 `--expected-static-source-bundle`。只读 AST 识别原构造器，包括有明确基类绑定、仅转发 `Base.apply(this, arguments)` 的零参数构造器。带额外执行语句、未知装饰字段或未闭合基类的情况继续记录缺口；静态默认值不计作 C# 业务方法恢复。

## Unity 可编辑视觉资产恢复

适用已获准的 Unity 来源、已固定包体和独立 Unity 6 候选。按源对象 `(serialized file, pathID, raw SHA-256)` 建账；可寻址根、独立视觉对象和目标物理文件分别计数。复用既有目标必须有原生身份、原始引用或像素/几何证据，不按近似名称认领。

### 公开入口

- `grea asset prepare-bundle-models --inspections 检查目录 --occupied 已占路径.txt --output 新目录`：读取 GREA 批量检查的 `BatchInspection/job.json` 和已固定 typed-objects，复核包体及检查文件哈希，生成 `job.json` 与 `BundleModelRecovery.cs`。只接受 Transform、MeshFilter、MeshRenderer 的静态 FBX 根；外部网格、自定义材质依赖、脚本及骨骼模型明确拒绝。路径由公共 LayoutPlanner 分配。
- `grea asset prepare-visual-assets --texture-plan 纹理.json --atlas-plan 图集.json [--font-plan 动态字体.json] [--binding-plan 材质接线.json] [--packable-sprites] --output 新目录`：固定来源派生的计划与原生脚本，不修改工程。输入数值与成员身份必须已经由源对象证明。
- `grea asset reconstruct-gles-shader --source 源程序目录 --output 新目录`：输入原始 Shader 的 `form.json` 和按 blobIndex 命名的 `.glsl`，输出可编辑 ShaderLab、输入哈希与变体数量。支持 HLSLcc GLES2/GLES3 的非实例化组合程序；原平台剥离的整个 SubShader 使用其原有后续可用 SubShader。部分 Pass 缺程序、未知采样方式或损坏程序不可用其他 Shader 代替。同一 Shader 同时引用 GLES3 与 GLES2 程序时（各平台 blobIndex 独立），GLES2 程序放在 `gles2/` 子目录。
- `grea asset rebuild-serialized-shaders --assets 目录 [--bundle 原包…] --output 新目录`：批量读取目录下文本序列化的 Shader（class 48）`.asset` 及 `.meta`，从自身 `m_ParsedForm` 与压缩程序重建 `.shader`，`.shader.meta` 保留原 GUID 和包名。资产只保留表单、没有程序时，只从 `--bundle` 中“作者字段”（属性、关键字、SubShader/Pass 状态与标签、回退与编辑器）完全一致的同名 Shader 借用程序，按名字近似不接受；仍无程序或翻译失败的逐个写明原因。输出 `shaders.json`（来源哈希、程序来源、变体数、输出哈希）、`sources/<GUID>/` 源程序目录（可再交给 `reconstruct-gles-shader` 复现）和 `install_shaders.py`。安装脚本在工程关闭时执行：原 `.asset` 仍在则须 `--move-assets-to` 移走（不删除），检查 GUID 冲突，再复制，并把 `Assets` 下文本资产对这些 Shader 主对象的引用由存储类型 2 改为 3（GUID 与 localID 不变），逐文件记录前后哈希；`--dry-run` 只报告。
- `grea asset verify-visual-assets --project 工程 --paths 路径.txt --unity-editor Editor可执行文件 --output 新目录`：通过临时原生探针逐资产读取对象、引用身份和指纹，检查缺引用、Shader 错误和未识别动画属性。发现问题返回 partial；不代替源对象对账、截图或 Play Mode 验收。

所有入口的参数由[命令索引](../../grea/references/GREA命令参考.md)生成。准备结果中的 `nativeReadback=not_run` 表示尚未执行 Unity。

### Spine 附件检查

对已有冻结闭包的 Creator 候选，在启动 Unity 前使用本机 .NET 8 SDK 及已取得的 Spine 3.8 运行时检查：

```sh
grea asset audit-spine-attachments --candidate /absolute/UnityProject --expected-manifest CANDIDATE_SHA256 --runtime /absolute/UnityRuntime --expected-runtime RUNTIME_SHA256 --out /absolute/new-audit
grea system diagnose --source /absolute/new-audit --out /absolute/new-diagnostics
```

两个 SHA-256 分别固定候选与 SDK 目录内的 `manifest.json`。命令复核归属清单上的闭包、骨架二进制和 Atlas 文本，以及 SDK 清单中的 `spine-csharp.dll`。默认检查清单上的全部闭包，可重复传入 `--source-id` 只检查指定项。报告记录每项状态及读取失败时遇到的第一个缺失区域和附件名称。任何项阻断或无法检查时返回 `partial` 和退出码 1，保留 `spine-attachment-audit.json`。此检查只解析骨架和 Atlas 文本，Unity 中的图页、材质与实际播放需要另行验收。

### 从场景消费者恢复可编辑资产

已有带完整清单、原件、类型化对象和字段声明的 Unity 来源候选时，执行：

```shell
grea asset recover-unity-editable-consumers --request request.json --expected-request SHA256 --unity-editor /path/to/Unity --out /path/to/new-output
```

请求包含 `schemaVersion: 1`、候选绝对路径 `project`、其 `recovery-manifest.json` 的 `manifestSha256` 和 `scenes`。每个场景用原容器 SHA-256 `container` 与序列化文件名 `file` 选择。对象选择再加十进制字符串 `pathId` 和 `rawSha256`。可选 `--budget-seconds` 为每个 Editor 进程的时限，默认 600 秒。

- **图集与字体**。从 uGUI Image 的 Sprite 引用遍历原图集全部成员，核原始纹理像素、裁切、枢轴、九宫格、PPU 和网格，生成能在 Sprite Editor 中编辑的切片，重接场景并实际打包。已验证单层纹理及当前支持的反射、半转布局。字体沿 Text 的原引用读取嵌入字体文件，逐字符记录可用和缺失的字形。可选 `dynamicFontCaches` 接受空白动态 TMP 字库的原对象身份。Unity 6 使用空白的 1×1 Alpha8 起始页，保留原字体和运行时图集尺寸。
- **Spine 与材质**。当前覆盖 Spine 3.8 二进制与 `SkeletonGraphic`。提供 `spineRuntime.assemblies` 中的两个匹配 SDK 程序集及 `spineRuntime.license`，每个文件固定绝对 `path` 与 `sha256`。骨骼旋转、位移、缩放和倾斜关键帧生成 Unity 可编辑资产，由原骨架数据加载。插值、蒙皮和其他轨道继续从原二进制读取。`shaders` 每项给出原 Shader 对象 `source`、目标平台 ShaderLab 的 `path` 与 `sha256`，同目录依赖列入 `includes`。保留原 Shader GUID 和 Resources 路径，回读材质上的原始值与页纹理。目标 ShaderLab 的来源记录与原编译程序各自保留。
- **配置表**。`tables` 每项给出原 TextAsset 身份 `source`、含 `byteOrder`、`magic`、`version`、`fields` 和文件凭据 `evidence` 的 `wire`、整型 `idField` 与字符串 `textField`。每条 `bindings` 包含原 Text 的 `component`、整数行键 `id` 和支持该接线的源代码凭据 `evidence`（路径与 SHA-256）。整表导出为 JSON 并逐字节编码还原。生成的读取组件通过序列化引用在启用时查表，字段布局与消费者行键都需要显式来源。

通过后交付 `UnityProject/`。该目录保留来源证据和新的恢复清单，可直接用于工程采用计划。工作目录中的 `job.json` 记录源对象与目标映射，`apply.json` 和 `cold.json` 记录独立 Editor 进程的结果，`editable-consumers.json` 记录候选身份。打开候选或做编辑试验时使用副本。Player 中实际采样、动画推进及游戏触发需在消费场景验证。

### 原生计划与执行

只在独立、可写的候选中放入准备输出的 Editor 脚本，由匹配的可信 Unity Editor 调用下列静态方法。执行记录绑定准备目录及脚本哈希；暂存脚本在采用前移除。

| 原生方法 | 环境变量与输入 | 行为 |
|---|---|---|
| `Grea.VisualRecovery.BundleModels.Run` | `GREA_MODEL_JOB`、`GREA_MODEL_SEEDS`（既有 Mesh 路径逐行）、`GREA_MODEL_PHASE=create/read`、`GREA_MODEL_REPORT` | 读取固定原包，保存独立 Prefab、Mesh、Material，或冷读核对；原节点、局部变换和引用逐项验证 |
| `Grea.VisualRecovery.AssetReadback.Prepare` | `GREA_VISUAL_RUN`（准备目录） | 应用源纹理采样参数、创建源成员组成的 SpriteAtlas |
| `Grea.VisualRecovery.SpriteAtlasRecovery.Run(planPath,reportDirectory)` | 显式计划与回执路径；`--packable-sprites` 输出脚本 | 原生可打包制作切片与图集接线；源 Sprite 保持独立 |
| `Grea.VisualRecovery.AssetReadback.Inspect` | `GREA_VISUAL_RUN`、`GREA_VISUAL_PHASE=save/read`、`GREA_VISUAL_REPORT`（文件名），准备目录包含 `new-paths.txt` | 保存或逐资产原生读取；独立退出并重开 Editor 后比较 TSV 指纹 |
| `Grea.VisualRecovery.SourceTextureBindings.Run` | `GREA_BINDING_RUN`、`GREA_BINDING_PHASE=apply/read`、`GREA_BINDING_REPORT` | 按源材质属性名重接拆分纹理；现有引用必须属于已证明像素一致的 GUID 集合 |
| `Grea.VisualRecovery.DynamicFonts.Run` | `GREA_FONT_RUN`、`GREA_FONT_PHASE=create/read`、`GREA_FONT_REPORT` | 仅从存在的原字体创建空动态 TMP 字库、保存源材质参数，并在独立临时字体中测试出字 |

纹理计划为 `{"textures":[...]}`，每项含 `path,w,h,wrapU,wrapV,wrapW,filter,aniso,colorSpace,mips`。`preserveImport=true` 可只修复源采样参数并保留既有导入类型、压缩和尺寸设置。数值取源 Texture2D，尺寸限 1..8192；`colorSpace=1` 对应 sRGB。不可把不同采样参数的纹理仅按像素合并。原图与解码图都保留校验值，颜色通道和上下方向单独核实。

图集计划为 `{"atlases":[...]}`，每项含 `target,tag,members`；每个成员为 `path,guid,local`，必须解析为实际 Sprite。创建后以 Unity 分配的实际 GUID/localID 更新去向账，不能继续用计划中的预设身份。Unity 6 新建 V1 图集还需以实际资产 GUID 设置内部打包身份，并同时显式设置默认和 Standalone 的无损 RGBA32 格式；只设置平台覆盖仍可能以无效 Automatic 格式进入打包。

独立 `.asset` Sprite 可以显示，却未必能提供图集打包所需的原始图像。`--packable-sprites` 额外输出 `SpriteAtlasRecovery.cs`，要求候选先由 Package Manager 安装编辑器自带 `com.unity.2d.sprite@1.0.0`。调用 `Grea.VisualRecovery.SpriteAtlasRecovery.Run(完整图集计划路径,新回执目录)`，经 Sprite Editor Data Provider 的能力检查创建原像素副本和可编辑切片，再接入图集。先撤销源 Sprite 的水平/垂直翻转或 180° 打包旋转，像素与切片矩形同步变换；逐顶点校验源 UV 与该变换吻合，未知旋转或取样变换拒绝。原 Sprite GUID、精确网格和原 Prefab 引用保持不变；新增制作副本位于 `Assets/Game/Content/Sprites/Sheets/`，按源纹理、PPU、源打包翻转和同名冲突分组，身份取源成员集合摘要。已有副本须证明所有权和像素一致，才能读回或继续处理。若升级既有图集制作副本，第三个可选参数传入独立的上一轮回执目录；图集只允许从原成员、已证明的上一轮成员或本轮成员切换，不覆盖陌生引用。

轮廓取原始三角形的并集，使用 Unity Sprite Editor 同一原生多边形接口，并检查当前接口签名。本能力已实际验证的版本是 6000.6.2f1，不声明其他版本兼容。原生导入会重新三角化；回执记录轮廓偏移和必要时的填充面积差异；像素网格容差为半像素对角线，退化细边以原轮廓周长推导的像素量化面积上限检查，超限停止。原独立 Sprite 保留完整原几何。制作副本的原生像素网格量化不冒充源网格逐顶点一致。

打包验收必须监听 Unity Error/Exception 并读取实际成员、尺寸、Pivot、边框和像素；报错后的缓存 `spriteCount` 不能作为成功证据。

字体计划为 `{"fonts":[...]}`。每项含 `key,target,name,fontPath,shaderPath,point,padding,width,height,mode,multi,clear,queue,keywords,probe`；另含源材质 `floats[{name,value}]`、`colors[{name,value:{r,g,b,a}}]`、`textures[{name,scale:{x,y},offset:{x,y}}]`。该入口只用于源字符/字形表为空的动态字库；`_MainTex` 指向原生动态图页，其他纹理必须在来源检查中确认为空。来源无字体文件的字库保留限制，不用系统字体替换。工具可临时提供 TMP 字体工厂上下文，绝不保存成游戏设置。原字体材质里未被当前 Shader 声明的历史属性仍经 SerializedObject 保存和冷读核对。

#### 已生成静态系统字形图集的无损紧凑

`grea asset prepare-font-atlas-compaction --request 请求.json --expected-request SHA256 --out 新暂存目录` 只创建独立候选，不启动 Editor。适用于已由原 `generate-source-system-fonts` 回执固定的单页 RGBA32 静态 SDF；不是补字、重排、缩放、换字体或原包字体导出。保留字形完整 SDF padding，只能裁掉右侧或底部四通道均为零的区域。所有字形、metrics、源字体文件摘要、PostScript 字体身份及原 Prefab 保持；目标尺寸为不大于原尺寸的 2 次幂，至少一个方向缩小。

请求的精确字段如下；`files` 必须列出源工程 `Assets/`、`Packages/`、`ProjectSettings/` 内的全部文件，含 `.meta`，每项精确为 `path,sha256,bytes`；不接受符号链接、额外成员、遗漏文件或大小写冲突。文件数上限十万，单文件 512 MiB、总计 2 GiB。`font` 只接受已保存的 `.asset` 及其真实 GUID。`prefabs` 为 1–16 个真实来源 Prefab 的相对路径。请求、原生成回执、atlas 和 metrics 均以 SHA-256 固定。

```json
{
  "schema": "grea-recovery-font-atlas-compaction/1",
  "projectRoot": "/absolute/source/UnityProject",
  "files": [{"path": "Assets/Example.asset", "sha256": "完整64位摘要", "bytes": 123}],
  "font": {"assetPath": "Assets/Game/Content/Fonts/Static.asset", "guid": "完整32位GUID"},
  "generationReceipt": {"path": "/absolute/generated/generation-receipt.json", "sha256": "完整64位摘要"},
  "target": {"width": 1024, "height": 256},
  "prefabs": ["Assets/Game/Content/Prefabs/Panel.prefab"],
  "renderSize": {"width": 800, "height": 1200},
  "renderComparison": {"maxChannelDelta": 0, "maxDifferentPixels": 0}
}
```

示例 `files` 仅说明单项格式，调用时须填完整清单。`renderSize` 明确实际设计视口，单轴 64–4096、总计不超过 8 MP。`renderComparison` 可省略，默认严格 `0/0`；如果实际GPU因归一化UV与着色器精度产生量化差，调用者须明确提供界限：`maxChannelDelta` 为0–3整数、`maxDifferentPixels` 为非负整数且不得超过固定视口像素的0.01%。这只界定成图量化，不放宽任何glyph RGBA、metrics、字体/材质属性、UV像素对应关系或对象身份检查。准备输出包括 `UnityProject/`、`Inputs/`、`stage.json` 和带哈希的 `native-request.json`。原源工程、生成回执与字形像素均不修改；不要在原工程放入临时脚本。

由匹配且带图形设备的 Editor 分两次独立进程执行同一准备结果；`$UNITY_EDITOR` 必须指向 Editor **可执行文件**。使用 `apply` 保存后退出，随后新进程 `verify` 独立重开；不能使用 `-nographics`：

```bash
"$UNITY_EDITOR" -batchmode -projectPath /absolute/stage/UnityProject \
  -executeMethod Grea.NativeEditor.UnityFontAtlasCompaction.Run \
  -greaRecoveryFontAtlasRequest /absolute/stage/native-request.json \
  -greaRecoveryFontAtlasRequestSha256 原生请求SHA256 \
  -greaRecoveryFontAtlasPhase apply -logFile /absolute/stage/apply.log
```

第二次调用改为 `-greaRecoveryFontAtlasPhase verify` 和新的日志文件。原生 runner 核对单页 atlas、字体/材质/纹理 GUID/localID，保留全部字体属性及 kerning，只更新 atlas 尺寸、材质对应尺寸与 bottom-left glyph rect 的 Y 偏移；任何未知属性快照类型明确拒绝。原生纹理仅支持可读、无mip、Clamp的 RGBA32/ARGB32 两种无损四通道存储，原格式、graphicsFormat、filter、wrap、aniso 必须前后及重开完全相同，不能为了通过把原纹理转换为另一格式。逐glyph RGBA像素、metrics、像素到UV的转换、完整原Prefab字节及文字几何保持零差；全部原字形和实际Prefab的同帧成图按明确的 `renderComparison` 检查。每个探针报告 `exactPixels`、`renderComparisonPassed`、实际最大通道差/不同像素数及声明界限；有差异时不能标成图逐像素保持。截图与观测保留在暂存目录 `renders/`，finish再从PNG重算像素差与摘要。只保存所选字体及其已有子资产，不进行全局 SaveAssets；失败退出时Editor仍可能保存dirty私有资产，须核实际字节，不能一律宣称零写。

`grea asset finish-font-atlas-compaction --stage 暂存目录 --expected-stage stage.json摘要 --readback native-readback.json --expected-readback 摘要 --out 新候选目录` 必须收到 `phase=independent_reopen/status=verified`，两个不同 Editor PID、全部保真项和当前完整输入字节都匹配才输出冻结候选；移除的仅是工具自己的临时 Editor 目录。失败目录、原候选与回执保留，不用同目录重试。该出口证明无损图集紧凑与原生保存/冷读，不证明 Player 平台或游戏功能验收。

材质接线计划为 `{"materials":[...]}`，每项含 `material,property,texture,textureGuid,source,allowed`，其中 allowed 是现有引用允许的 GUID 数组，必须由原像素和尺寸证明。一个目标材质属性不能由不同源对象提出互相矛盾的目标；遇到冲突须先拆分源实例。该方法使用 SerializedObject 保留 Shader 当前未公开的已保存纹理字段。可选 `sprites` 数组包含 `sprite,guid,local,property,texture,textureGuid,source,allowed`，只接收源证据确认的 `m_RD.texture` 槽；不能只修材质而遗漏直接引用同一采样纹理的 Sprite。

### 关键保真规则

原生 Mesh 已解压后必须关闭再次保存压缩。验证全部顶点流、索引、子网格及 Bounds，防止首次内存对象一致但冷读几何变化。静态网格可按名字和完整几何指纹复用，骨骼及 blendshape 不在此静态入口范围。

Shader 从二进制 `.asset` 转为 `.shader`、字体/纹理改为导入文件或资源被纳入子资产后，PPtr 的 GUID、localID **和 storage type** 都要重映射。`unity_asset_references` 依据真实目标类型处理，未知导入类型拒绝；必须在 Unity 中读取实际引用。

动画修复只接受原组件和源层级证明的 CRC 名称、逐槽 MonoScript 身份；`unity_animation_bindings` 不把一份脚本无差别挂到多类型曲线。属性或路径 CRC 无原字符串时保留原值和限制。已恢复键帧不表示每条曲线都已绑定到实际节点。

Shader 验证包括实际源关键词变体，而不仅默认 Pass。源矩阵数组恢复到原生 uniform 名称和布局；深度比较、纹理 bias/LOD、GLES2 扩展与导数运算保持源含义。平台源码恢复及目标 Editor 编译不等于所有目标 GPU、实例化或动态 GPU 蒙皮已验收。

### 采用与验收

原生保存、退出、冷读完成后冻结文件和 `.meta`，依当前采用流程增量接收。正式工程再次运行 `verify-visual-assets`，并核对源对象映射、类型、GUID/localID、字节和命名。保留既有资产身份，不将临时编辑测试副本、脚本、旧资源或整个验证工程复制进正式工程。

至少实际修改并保存代表材质、切片和曲线，冷读检查修改仍在；骨骼姿态、Animator 过渡及粒子时序在 Play Mode 单列记录。主动激活和人工 CrossFade 是验证刺激，不是游戏业务触发证明。源文件本来为空、动态生成、缺原字段或程序不完整时附准确对象与原因，不能用占位图、猜测路径或任意默认 Shader 报通过。

原生指纹版本 2 按持久对象 GUID/localID 绑定字段，排序后计算，ShaderVariantCollection 按 Shader 身份比较其无序键。Sprite 的 `m_AtlasRD` 为图集打包派生的 Editor 缓存，单列 `editor-cache.tsv`，不混入稳定源引用指纹；`m_RD` 原纹理引用仍逐项验证。原始稳定指纹项写入 `object-fingerprints.tsv`。缓存检查不能替代实际图集打包和像素检查。

### 已采用 Sprite 的逻辑尺寸与裁切留白

若图标的原始 `m_Rect` 大于图集裁切区，不能把裁切区当完整逻辑尺寸，也不能靠缩放 Image 猜测修复。已有有效纹理引用的 Sprite 使用 `grea asset prepare-sprite-geometry-repair --request 请求.json --expected-request 请求SHA256 --out 新目录`；它只准备原生任务，不改工程、不启动 Editor，不要求伪造 Prefab 候选。

裁切区加留白的边界按源 Float32 运算核对，保持逻辑尺寸、图集映射与网格的其余精确校验；Python 更高精度相加产生的微小越界不能代替 Unity 端点结果。图集原点核对 `Float32(atlasRectOffset + textureRectOffset)`，不能用对已舍入原点作逆减法要求还原原偏移；正向映射和 UV 仍逐值精确核对。Float32 本身仍越界或映射不符的输入继续拒绝，不使用任意容差或缩放补偿。

请求合同为 `grea-recovery-unity-sprite-geometry-request/1`，`schemaVersion: 1`，字段如下：

- `projectRoot`：现有 Unity 工程绝对路径，当前只验证 6000.6.2f1。
- `source`：`bundle`、`inspection`、`typedObjects` 三项，每项为绝对 `path` 与 `sha256`。检查回执必须来自 `source inspect-unity`，成功退出、原件未变、未执行源代码，typed 文档与回执散列一致。当前只接受 UnityPy 1.25.3、Unity 2021.3.30f1、无外部引用的源对象。
- `sprites`：1–64 个明确选择，每项含源 `file`、`pathId`、`rawSha256`，目标 `assetPath`、`assetSha256`、`metaSha256`，现有纹理 `texturePath`、`textureSha256`、`textureMetaSha256`。目标路径为规范的 `Assets/...`，保留现有绑定；同像素的另一纹理也不能替代。

准备器核对 Sprite→SpriteAtlas→Texture2D 的精确成员和 render key，复用已有未旋转矩形裁切几何校验，固定源网格、逻辑尺寸、trim、pivot、atlas 映射以及当前 GUID/localID 和字节。UV 的乘、加、除每步按 Float32 独立舍入，不能依赖 JIT 中间值精度或放宽位级断言。旋转、未知引用、冲突目标和不适用的裁切资料明确拒绝。

输出 `job.json` 与 `NativeHelpers/` 两个原生脚本。经现有受控工程写入流程临时装入两个脚本，核其 SHA 后，使用固定 Editor 的 `-batchmode -executeMethod GreaRecoveryUnitySource.UnitySpriteGeometryRepair.Run`：

- `GREA_SPRITE_GEOMETRY_JOB`、`GREA_SPRITE_GEOMETRY_JOB_SHA256`：准备任务绝对路径与实际文件 SHA。
- `GREA_SPRITE_GEOMETRY_PHASE=apply`、`GREA_SPRITE_GEOMETRY_REPORT`：应用阶段与准备目录内的新报告路径。原生先核整组全部前像，再仅改源 `m_Rect`、`m_Offset`、`m_Pivot`、`m_RD.textureRectOffset`，保存、卸载、重读并核身份和源网格。
- 独立进程用同一任务与 `PHASE=read`，另给新 `REPORT`，以及 `GREA_SPRITE_GEOMETRY_PRIOR`、`GREA_SPRITE_GEOMETRY_PRIOR_SHA256` 指向通过的 apply 报告；按其实际保存后 SHA 冷读。不重复应用，不覆盖既有报告。

两阶段都核纹理和 `.meta` 字节不变、持久对象身份、几何和 UV。四字段是显式赋值范围；Unity 保存还可能生成 UV、render key、打包标志和 `m_AtlasRD` 缓存，资产文件不是四处文本替换，按原生源几何和保存后 SHA 核验。旧失败及前像保留，临时脚本按所有权清退。这里保留现有 `m_RD` 纹理，没有重新证明原像素身份；`prepared-native-not-run`、原生保存与冷读分别报告。实际界面尺寸、显示、输入和完整业务仍需消费者 Player 验收。

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| Spine 运行时 | 骨骼动画运行时 | <https://github.com/EsotericSoftware/spine-runtimes> |
| TextMeshPro | 文本渲染 | <https://docs.unity3d.com/Packages/com.unity.textmeshpro@latest> |

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。

## 相关文档

- [Unity 工程目录与资产归类](../../grea-develop/references/Unity工程目录与资产归类.md)
- [故障排查与重试规则](../../grea/references/故障排查与重试规则.md)
- [Unity 代码分层与生成契约](../../grea-develop/references/Unity代码分层与生成契约.md)
- [测试验收与结果交付](../../grea/references/测试验收与结果交付.md)
- [开发计划与进度管理](../../grea/references/开发计划与进度管理.md)
- [候选采用与工程事务](../../grea/references/候选采用与工程事务.md)
- [GREA 命令参考](../../grea/references/GREA命令参考.md)

### Cocos 固定字段的原生 Prefab 回读

完整 Unity Editor 导入会在保存全部 Prefab 后读取 `Analysis/Mappings/authored-asset-slots.json`，逐个匹配源组件并在完整导入生成的原生 Prefab 或场景上保存 Unity 原生引用。源对象树（`SourceRecovery/Graphs/*.creatorgraph`）是 `Assets` 之外的转换输入，Unity 不导入也不打包，不从它生成 Prefab；没有原生 Prefab 或场景的字段记为 `native_prefab_missing`。Editor 与 Player 只加载该原生资产；场景随 Player 构建，回读时从保存的场景读取。对已接管的字段重复执行会保留 Inspector 中的更改和清空。

需要独立验证时，在候选路径运行同一版本 Unity Editor 两次。第一次用 `-batchmode -nographics -projectPath <候选路径> -executeMethod Grea.GreaRecoveryImporter.ImportBatchAsync` 完成整包导入，末尾写入 `Analysis/Readback/native-asset-materialization.json`。已完成整包导入的工程只需补写字段时，改用 `Grea.NativeAssetAdoption.Materialize`，它等待本地 TMP Essential Resources 导入完成，生成原始图集和字形支持的位图字体后自行退出。第二次添加 `-quit` 并将方法名换为 `Grea.NativeAssetAdoption.Verify`，读取 `Analysis/Readback/native-asset-readback.json`。回执按组件与字段记录 GUID、local file ID、未解析字段，并对各类已采用字段清空、保存、重开一次。检验 Player 中的渲染、业务操作或冷启动时，另行记录运行结果。

核对跨导出的引用稳定性时，从同一组原始输入分别导出到两个空目录，在每份工程中独立执行上述保存和冷读。按源组件和字段比对实际目标 GUID、local file ID，再从每份工程的 `Analysis/Readback/native-prefab-identities.json` 按路径、节点和组件逐个比对 Prefab 自身的 GUID 及内部对象的 local file ID。Prefab 的对象身份由完整导入确定；再次处理时沿用工程中保存的身份。

业务脚本字段引用的源组件，若其 Unity 组件由运行时绑定才挂上（Spine 骨骼对应 `CreatorSpinePlayback`、Animation 对应 `CreatorAnimationPlayback`，以及标签渲染器、碰撞体等），完整导入在运行时绑定之后补连：只填写仍为空、且字段类型接受该组件的引用，目标取节点 `RecoveredSourceNode` 记录的绑定组件。较早导出的工程这类字段保存为空，运行时读到 `null`。对已导出的工程执行 `grea prefab link-runtime-references --project <工程> --plan <导出时的 plan.json> --editor <Unity> --output <新目录>`，工具把补连步骤装入工程的导入器目录（沿用导入器所在的命名空间），逐个打开计划中的源 Prefab 补连并保存；加 `--dry-run` 只统计不保存。回执列出各组件类型的补连数、仍无法解析的字段，以及节点结构与计划不一致而跳过的 Prefab（`skippedPrefabs`）。

Creator 2.4 把 Layout 的"受缩放影响"序列化为 `_N$affectedByScale`；归一化同时读取它与 `_affectedByScale`。较早导出的计划漏读别名，原生线性排版按子节点原尺寸排列缩放为 0 的子节点，容器被撑宽，而运行时源排版按缩放计算，两者每帧互相覆盖尺寸，滚动视图会把内容弹回。对已导出的工程执行 `grea prefab apply-layout-scale --project <工程> --plan <导出时的 plan.json> --editor <Unity> --output <新目录>`，按计划 `nativeSourceFields` 中的源值为对应线性排版打开按缩放计算；参数与回执同 `link-runtime-references`，节点结构与计划不一致的 Prefab 列入 `skippedPrefabs` 而不改动。

执行 `grea prefab compare-native-identities --fixed-assets --before <工程A> --expected-before <A的manifest.json摘要> --after <工程B> --expected-after <B的manifest.json摘要> --output <新报告目录>`。工具核对固定字段的来源计划、两份冷读、资源当前的 `.meta` 以及 Prefab 实际保存的对象编号，在 `fixed-asset-identity-comparison.json` 单列两侧缺项、身份差异与样例。存在未解决字段或 Inspector 修改时报告部分完成。
