# Unity 载荷恢复与资源接回

> **用途**：说明 Unity 字段写回、音频、TextAsset、曲线、配置表、Prefab、源码与 Shader、缺失 MonoBehaviour 布局，以及动态资源请求和程序集接回启动方法。  
> **何时阅读**：恢复 Unity 载荷或把资源与程序集接回候选工程前。  
> **所属技能**：`grea-recover`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 裁剪类型树的 Unity 字段写回

用 `grea source convert --source-family unity --target unity6` 转换原容器。通过 `--unity-schema-manifest` 提供固定摘要的同布局供体，或清单内绑定该资源的 IL2CPP 字段元数据。对于序列化文件版本 22，转换器生成派生输入，有可复核布局的脚本写回字段，没有布局的脚本类型只保留组件公共字段并列在缺口里；复查源对象字节、外部文件表、资源流和字段读值，再交给工程导出器。无法覆盖的文件及原因记入 `exportTrees[].gaps`。显式复用旧 provider 导出会沿用其原输入。

追加 `--native --unity-editor <Unity可执行文件> --native-out <新目录>` 可在 Unity 6000.7.1f1 上验收。转换器将匹配的 uGUI 和 TextMeshPro 脚本绑定到固定包，将有元数据证明的自定义字段及继承关系写成可编译声明。Editor 核对场景组件、Prefab 层级与同类型组件序号、独立资产的 GUID 和局部 ID，保存后退出，再启动独立 Editor 进程核对字段、引用及持久监听槽位。

`--native-out` 下的 `UnityProject` 是保存重开的工程。`execution-result.json` 分布局来源统计，`field-verification.json` 逐对象列出结果。`nativeFields` 只计两次读回都完整匹配的顶层字段。`fieldsWithCompatibility` 表示字段含目标版本已移除的标量或空数组，原值随对应 ScriptableObject 的子资产保存。未知引用、数值变化和进程日志诊断单独记录。原方法、监听触发及玩法运行需要各自的证据。

## Unity 音频载荷

`grea asset extract-unity-audio` 接受 `--manifest`、`--expected-manifest` 和全新 `--output`。清单为 `schemaVersion: 1`，`files` 数组中每项包含 `path`、`sha256`、`bytes`；相对路径以清单目录为基准。命令在受管 UnityPy 环境中运行，首次使用时自动安装。单包上限 128 MiB，累计 1 GiB，1 至 2000 个包；清单上限 8 MiB。输入在创建输出目录前核验。

工具按 AudioClip 载荷签名识别 WAV、Ogg、FLAC、MP4/M4A 容器，不采用地址扩展名判断格式；路径由 GREA LayoutPlanner 分配，源对象 ID、哈希、采样率、声道和时长写入 `audio-extraction.json`。多流、空载荷或未知容器保留失败项，返回 partial。这是独立提取候选，Unity 导入、实际播放、Mixer 路由及触发时序均须另行验证，不可仅凭提取成功正式采用。

`grea asset prepare-unity-audio` 使用 `--source` 提取目录、`--receipt`、`--expected-receipt` 固定原载荷，使用 `--ffmpeg`、`--expected-ffmpeg` 固定显式选择的本机解码器，以 `--editor-version` 指定精确 Unity 版本，在全新 `--output` 下生成独立 `Unity/` 工程和 `audio-plan.json`。M4A 在部分 Unity Editor 中只导入为 DefaultAsset，不能凭外部解码成功算 AudioClip 恢复。工具保留原载荷，生成 PCM16 WAV，核对声道、采样率和时长；每文件解码预算 120 秒，输出总量上限 8 GiB。准备回执不声称原生验证成功。

`grea asset install-unity-audio` 用于保留原加载器、按 Resources 键读音频的工程。输入固定的 `--plan`/`--expected-plan`（`prepare-unity-audio` 的 `audio-plan.json`）、其 `--source`（准备输出的 `Unity/`）、目标 `--project`、`--resources-root`（`Assets/.../Resources`）和全新 `--output`。提取回执记录每个 AudioClip 的包内地址 `address`；安装把 `assets/resources/<目录>/<名>.ogg` 写成 `<resources-root>/<目录>/<片段名>.wav`，片段名与地址同名（不分大小写）时保留片段大小写。`.meta` 为 AudioImporter，沿用源 loadType、preload 与后台加载标志，GUID 由源对象身份派生，重跑不改文件。写入前核对全部载荷哈希、同键冲突和同键其他音频格式；已有不同文件一律拒绝覆盖。新建目录附带文件夹 `.meta`。回执 `audio-install.json` 列出 Resources 键、GUID 和源载荷哈希；它不代表 Unity 导入、播放或业务触发已验证，Player 运行时用 `GREA_AUDIO_TRACE` 取证。

`source convert` 和 `project merge-conversion` 已自动完成下面几项修复，规则见[Unity 分批转换与资产合并](Unity分批转换与资产合并.md)。早先转换的工程先运行只读体检，再按报告逐项修复：

```shell
grea asset check-conversion --project /absolute/UnityProject --source-version 2021.3.30f1 --bundles /absolute/source-bundles --output /absolute/new-check
```

`conversion-check.json` 按 `clipPaths`、`materialCurves`、`missingReferences`、`shaderVariants`、`spineTextures`、`tmpShaders`、`layoutLimits`、`fieldDefaults`、`trimmedSprites` 给出状态、文件数、样例和对应的修复命令。这些问题在 Editor 和 Player 里都不报错。字段默认值需要 `--source-version`，图集 Sprite 需要 `--bundles`，文字 Shader 需要工程已解析 ugui 2.x，布局尺寸需要 ugui 2.6 以上；源包读不出来，或 `--bundles` 里没有图集 Sprite 可对照时，图集 Sprite 记为 `not_checked` 并写明原因，不算 `clean`；缺少条件的项目记为 `not_checked`，不算通过。每项的 `examined` 是实际读到的同类内容数量（动画片段、Shader、Spine 图集页、TextMesh Pro Shader 等）；没查的项记为 `not_checked`，`cause` 说明原因的类别：工程里没有这类内容为 `no-content`，缺少需要的输入或条件（`--source-version`、`--bundles`、可识别的版本号、已解析的 ugui 等）为 `needs-input`。`notChecked` 列出全部没查的项，`missingInput` 只列缺少输入的项。工程里没有某类内容不影响整体结论，其余各项都 `clean` 时整体仍是 `clean`；有项目缺少输入或有发现时为 `partial`；一项都没能检查时为 `not_checked`（退出码 3）。全部检查通过也不代表画面正确。

下面带 `--bundles` 的修复命令由受管 UnityPy 读取源包，首次使用时自动安装，GREA 自身环境不需要 UnityPy。回执的 `applied` 表示是否写入工程；有源包没读到时 `status` 为 `partial`，`unreadableBundles` 列出文件和原因，先处理这些包再采用结果。

`grea asset repair-trimmed-sprites` 修复转换时被压成紧凑区域的图集 Sprite。SpriteAtlas 紧凑打包时只保留不透明的 `textureRect`，透明边记在 `textureRectOffset`，Sprite 的 `m_Rect` 仍是完整尺寸；直接指向图集纹理且 `m_Rect = textureRect` 的转换结果丢了透明边，按完整尺寸布局的 Image 会把裁剪后的像素拉满（模糊、比例失真）。命令读取 `--bundles` 目录（可重复，`--include` 按文件名筛选）里的 SpriteAtlas 渲染数据，按 Sprite 名、图集纹理名与图集内坐标匹配 `--project` 中的 Sprite 资产，只改 `m_Rect`（完整矩形放回图集坐标）、`m_Offset`、`m_Pivot` 与 `m_RD.textureRectOffset`，纹理、UV、网格、边框、PPU 与 GUID 不变。支点在图集像素上移动、完整矩形超出图集、旋转打包或匹配不唯一时跳过并计数；`--allow-beyond-atlas` 对已打包（`settingsRaw` 含打包位）的 Sprite 放开越界，这类 Sprite 按 `textureRect` 与留白绘制，不取样 `m_Rect` 位置。默认只写 `--output` 下的 `trimmed-sprites.json` 计划，`--apply` 写回并把原文件留在 `before/`。回执不代表 Editor 导入或画面已验证。

`grea asset rebind-animation-paths` 修复节点改名后失效的动画路径。AnimationClip 按节点路径寻址，正式包里只剩路径的 CRC32；转换保留层级、只改节点名时，这些路径在新层级里不存在，曲线不再播放，也没有报错。导出器查不到路径时写成 `path_0x<CRC>_<后缀>`，这种占位文本即使节点没改名也绑定不到任何节点，命令同样换成真实路径。命令读取 `--bundles` 目录（可重复，`--include` 按文件名筛选）里每个 Animator、Animation 节点的原始层级，算出各 CRC 对应的位置（逐级的子节点序号），再取 `--project` 中同一位置的新路径，同时改写曲线的文本路径和绑定表的数字路径。要求两边层级形状相同、节点名去掉代码风格差异后至少一半一致，且最匹配的各个来源对位置的判断一致。多个使用者把同一节点改成不同名字时，按每个名字各写一条曲线，缺少该路径的层级不会绑定它。新路径若在任一使用者中指向别的节点则不改。未改的路径按 `no-source-hierarchy`、`absent-in-source`、`ambiguous-source`、`reaches-another-node` 记录原因。不展开嵌套 Prefab 实例，这类资产列入 `skippedAssets`。默认只写 `animation-paths.json` 预览，`--apply` 才改写片段，原文件保存在输出目录的 `before/`。只证明路径能绑定到节点，动画画面仍需在 Unity 中核对。

`grea asset restore-material-curves` 修复导出时丢了属性名的材质动画曲线。片段只保存材质属性名的 CRC 和分量编号，导出器查不到名字时写成 `material.path_0x<CRC>_<后缀>`，这样的曲线绑定不到任何属性，特效停在初始画面，也没有报错。占位名里是属性编号时，命令按 `--bundles` 中 Shader 声明的属性直接改名。占位名里是节点路径的 CRC 时，同一节点的多个属性和 x、y、z、w 分量已经并成一条曲线，文本无法再拆开，命令改从源片段重新解码每条曲线的时间、值和前后斜率。源片段须同名、同长度，且每个节点的关键帧总数一致，多个来源的结果也须相同，否则按 `absent-in-source`、`source-differs`、`sources-disagree` 记录并保留原文。没有 Shader 声明的属性不写回，列入 `undeclared`。`--bundles` 应包含全部源目录，漏掉的目录会表现为 `absent-in-source`。默认只写 `material-curves.json` 预览，`--apply` 才改写片段，原文件保存在 `before/`。手动修复时依次运行 `rebind-missing-references`、本命令、`rebind-animation-paths`：控制器引用接回后才能确定片段的使用者，重建的曲线也才会一并接回节点。画面仍需在 Unity 中核对。

`grea asset keep-shader-variants` 让构建保留只由代码打开的 Shader 变体。Unity 构建会剔除没有材质启用的 `shader_feature` 变体，`UNITY_UI_CLIP_RECT` 这类由 RectMask2D 或脚本在运行时打开的关键字因此失效，表现为滚动列表外的特效和图形没有被裁掉。还原的 Shader 用 `#if`、`#elif` 列出源包的全部变体。某个关键字开、关两组变体在其余关键字上完全对应时，源工程必然用 `multi_compile` 声明它，命令把这样的 `shader_feature_local` 改成 `multi_compile_local`，不会引入源包没有的组合。由渲染管线设置的光照、阴影、雾和实例化关键字不改。新导出的 Shader 已按同一规则声明，本命令用于修补早先导出的工程。默认只写 `shader-variants.json` 预览，`--apply` 才改写，原文件保存在 `before/`。变体增多会延长首次构建。

`grea asset keep-spine-border-pixels` 关闭 Spine 图集页的 `alphaIsTransparency`。正式包里的贴图已是最终像素，再次导入时扩散透明边缘会写入新的颜色；Spine 按预乘 alpha 绘制，这些颜色显示为附件周围的方块和条纹。命令从 Spine Atlas 资产列出的材质找到 `_MainTex` 贴图，只改这些 `.meta` 的一个字段，其他图片保留原导入规则。默认只写 `spine-textures.json` 预览，`--apply` 才改写，原文件保存在 `before/`。

`grea asset rebind-missing-references` 接回转换时丢掉的跨包引用。只转换某个包而没带上它依赖的包时，导出器会把指向外部资源的字段写成固定的占位 GUID，Unity 读出来是空，不报错，表现为图片、外观整块不显示。源包仍记着目标所在的档案名和 path ID，目标包给出类型和名称；工程里恰好只有一个同类型、同名的原生资产时，命令把字段接过去。贴图是导入文件，没有序列化名称，改按 `Resources` 以下的原路径匹配。工程改过预制体文件名时，用可重复的 `--renamed 工程后缀=源后缀` 说明，例如 `--renamed Window=UI` 让 `FooWindow.prefab` 也去找 `FooUI.prefab` 的源包；漏掉时记为 `no-source-bundle`。`--bundles` 可重复，须包含被引用的包。同名 GameObject 上的源组件对目标意见不一致、工程里有多个同名资产、引用位于嵌套字段内时只报告不改。默认只预览，加 `--apply` 才写入，原文件保留在 `before/`。从源头避免的办法是转换时把依赖包放进同一批，或在合并清单的 `bundles` 中列出全部源包目录。

`grea asset use-package-tmp-shaders` 把还原的 TextMesh Pro Shader 换成工程当前 TMP 版本自带的同名 Shader。Unity 6 的 TMP（`com.unity.ugui` 2.x）把字形的 SDF 缩放从第二套 UV 的 y 挪到第一套 UV 的 w，从旧版播放器还原的 Shader 仍读旧位置，文字完全看不见且不报错。命令从包内 `TMP Essential Resources.unitypackage` 取出同名 Shader 和它需要的 include，保留原 `.meta`，材质引用不变；包里没有的 TMP 变体只报告。要求工程已由 Unity 6 解析过包。默认只预览，加 `--apply` 才写入，原文件保留在 `before/`。

`grea asset keep-layout-sizes` 关闭 ugui 2.6 新增的最大布局尺寸。新版布局组把子节点尺寸之和当作自己的最大值，并据此截断同一节点上 Image、Text、LayoutElement 的首选尺寸；子节点全部隐藏时，带背景图的一行高度变成 0，多行叠在一起，没有报错。旧界面没有这个概念，命令在 `--destination`（默认 `Assets/GreaCompatibility/`）加入一个 C# 文件，启动时让所有布局元素报告“没有最大值”，恢复旧算法。回执列出受影响的 Prefab、场景和节点数。工程的 ugui 不是 2.6、已有代码处理、有布局元素专门设置了最大值，或没有受影响的节点时不写入，并说明原因。ugui 2.7（Unity 6000.7）不再让没有可见子节点的布局组塌成 0，不需要这个文件；已经加过的可以保留，在 6000.7.1f1 上实测结果相同。启用后整个工程都不能使用 `maxWidth`、`maxHeight` 和 Clamped 模式。默认只预览，加 `--apply` 才写入。该文件按名称改写 ugui 的私有字段，ugui 升级后字段消失会在启动时报错；只在 Mono 的 Editor 和 macOS Player 上验证过，IL2CPP 未验证。

### 引擎升级后会变的行为

工程换到新版 Unity 后，下面的差异不会报错，只表现为画面不对。来源版本早于“从哪个版本起”、目标版本不早于它时才受影响：

| 从哪个版本起 | 变化 | 现象 | 处理 |
| --- | --- | --- | --- |
| Unity 2020.1 至 6000.4，各字段不同 | 序列化格式新增字段，导出器写成 0 | 拖尾贴图被拉成一条、2D 碰撞没有回调等 | `source convert` 自动补；旧工程用 `asset plan-unity-field-defaults` |
| ugui 2.0（Unity 6） | TMP 的 SDF 缩放换了顶点通道 | 还原 Shader 的文字完全看不见 | 合并时自动换；旧工程用 `asset use-package-tmp-shaders` |
| ugui 2.6（2.7 起不再出现） | 布局组新增最大尺寸，并截断首选尺寸 | 带背景的行高度变成 0，互相重叠 | `asset keep-layout-sizes`，不自动写入 |
| ugui 2.7（Unity 6000.7） | 不再带入 physics、physics2d、audio 模块 | 用到这些模块的脚本编译失败，保存的碰撞体、音源组件丢失 | `source convert` 按用到的类型自动声明；自己的工程在 `Packages/manifest.json` 里补上 |

`asset check-conversion` 检查前三项，第四项由转换自动处理。清单只收在真实工程里确认过的差异，没列出的不等于没有变化：升级后仍要用[窗口截图与前后对比](../../grea-test/references/Player自动化验收与虚拟输入.md#窗口截图与前后对比)核对画面。确认新的差异后，在 `unity_conversion_check.py` 增加检查，并在本表补一行。

`grea asset prepare-unity-mixer` 接受源 `--bundle`、`--expected-bundle` 和 provider 已导出的 `--asset`、`--expected-asset`，只支持无插件特效、无暴露参数、无过渡覆盖的 Mixer 子集。逐组核源 GUID、层级、静音/solo、快照音量和音高，按 `Assets/Game/Content/Audio/Mixers/<模块>/<PascalCase>.mixer` 输出原生资产及 `mixer-plan.json`。复制已核对的 provider 资产，不外部生成或修改 YAML。

`grea asset verify-unity-audio` 要求关闭的独立候选 `--project`、固定 `--plan`/`--expected-plan`、已安装 `--unity-editor` 和全新 `--output`。`--phase import` 配置 PCM 导入并读取 AudioClip，`cold` 不改导入设置，`play` 进入实际 Play Mode。每个音频读取最多前 16,384 帧的 PCM，记录持久 GUID/fileID、维度和片段哈希；两轮报告须额外逐项比较，单轮 cold 不自动表示前后相同。指定 `--mixer` 时必须同时固定 `--mixer-plan`/`--expected-mixer-plan`；Play Mode 验证全部分组的原生层级，并每组播放一条测试音频。测试静音，验证播放时钟，不认证实际听感、原业务分组分配或触发逻辑。`--budget-seconds` 为 30 至 7200 秒，默认 1800 秒。原生日志和失败报告留输出；临时 Editor 探针退出后清理。

## 音频设置和运行时绑定

`grea asset prepare-audio-routing` 读取已原生导入的关闭工程 `--project`、固定 `--audio-plan`/`--expected-audio-plan`、`--mixer-plan`/`--expected-mixer-plan` 和 `--spec`/`--expected-spec`，在全新 `--output` 生成独立候选。spec 的 schemaVersion 为 1，clips 提供原 key/identity，routes 提供原 enum/path，settings 保留有依据的音量/音高范围、ClipPaths、MixerGroup、PlayMode、淡入淡出与并发字段；evidence 数组固定来源 path/sha256。键和设置各最多 10,000 项，未知音频键、缺失路由和重复键在生成前拒绝。原空 ClipPath 保留为空槽，不补造资源。

输出 `Assets/Game/Content/Config/Audio/AudioSettings.json` 为唯一可编辑数值源，强类型 DTO 复用 config 模块生成器与共享 JSON 解析运行时。`Services/Audio/AudioCatalog.cs` 仅保存 TextAsset、AudioClip 和 AudioMixerGroup 引用；纯数据 DTO 留在 Domain/Audio。运行时 `Find(key)` 读取设置，`Clip(key)` 查音频，`BindSelected(source,key,index)` 绑定指定槽位和原路由；空槽报错。编辑重导后调用 `Reload()`，坏 JSON 不回退旧数值。该接口没有恢复原随机选择、PlayMode 调度、淡入淡出、并发策略或业务触发，不将显式选槽测试称为原游戏音频逻辑完成。

`grea asset verify-audio-routing` 使用固定 `--plan`/`--expected-plan`、关闭的 `--project`、`--unity-editor`、`--phase import|cold` 与全新 `--output`；预算 30–7200 秒，默认 1800。import 原生创建 AudioCatalog.asset，cold 只读保存后的绑定。进入 Play Mode 比较完整强类型设置、全部键和 Mixer localID，验证编辑重导、缺字段/未知键/空槽拒绝。对每个非空槽位显式选槽并静音循环播放，逐项记录样本/DSP 时钟；这是路由与可播放性验证，不是听感或原调度验证。比较两轮 bindings.tsv 才可报告冷读身份一致。

## Unity TextAsset 载荷

`grea asset extract-unity-text` 使用与音频提取相同的源清单及预算，逐字节提取全部 TextAsset；`text-extraction.json` 保留源对象、包哈希、地址、重复载荷和无地址对象。只读取包内地址声明，不解引用 preload 依赖，避免 UnityPy 自动扫描无关目录。空载荷、空白、JSON、UTF-8 文本与二进制分别计数，不丢弃空表或把同载荷不同身份合并。单对象上限 128 MiB，总输出上限 2 GiB。二进制 `.bytes` 只是保留项；没有格式及原读写方法证据时，不称为可编辑业务表。源 DLL 作为 TextAsset 载荷保留时不能加载执行；源代码和业务配置恢复继续按各自身份验证。

## 独立曲线数据

`grea asset prepare-curve-data` 使用固定 `--manifest`/`--expected-manifest`、精确 `--editor-version` 和新 `--output`，恢复独立 ScriptableObject 曲线数据。源包清单额外列 objects 的 identity/sourceType；只接受完整内嵌 TypeTree、本包 MonoScript、无 GameObject 归属且包含 AnimationCurve 的对象。原曲线完整读写必须与源字节一致；允许附带 float/int/bool/string 字段，PPtr、其他结构、非有限值、未知关键帧字段或重复时间明确拒绝。最多 1,000 个对象、每曲线 100,000 个关键帧，计划上限 64 MiB。类型适配代码位于 Services/RecoveredAssets，资产按统一布局进入 Content/Animations；只恢复数据，不生成原业务方法。

`grea asset verify-curve-data` 使用关闭工程的 `--project`、固定 `--plan`/`--expected-plan`、`--unity-editor`、新 `--output` 和 `--phase import|cold`。import 通过 EditorJsonUtility 和 AssetDatabase 创建原生资产，不手写 YAML；cold 读取已保存资产。逐字段比较源曲线的 float32 位值、切线、权重和内部环绕设置，并在 Play Mode 核对关键点取值；未加权区间另与源切线计算的 Hermite 插值比较，加权区间只检查有限取值。两轮 curves.tsv 应另行对比；不把该测试当作原镜头、技能或 IK 调用验证。曲线仍在 Unity 中按 AnimationCurve 编辑，不作为普通数值配置表拆散。

## 二进制配置表与 JSON 运行时

配置表以 UTF-8 JSON 为可编辑数值源；原二进制和取证文件保留在项目证据目录，资源引用由 Unity 原生资产维护。不得把 TextAsset 中的骨骼、图集、DLL、解码密钥程序或数学查找数据一概转成业务配置表。

`grea config decode-binary-tables` 使用 `--plan`、`--expected-plan` 和全新 `--output`。计划为 `schemaVersion: 1`，包含 `schemas` 字典和 `tables` 数组。schema 必须有 `byteOrder`（big/little）、`magic`、`version`、`fields`、`sourceType` 及 `evidence`（path/sha256）；table 必须有 identity、name、path、sha256、schema、logicalPath，可附 runtimeKey 和 addresses。相对输入路径以计划目录为基准。表头为五个同端序 uint32：magic、完整字节数、version、行数、保留值；其他格式须另加有来源的适配，禁止猜测字段。

field 使用 name、type，固定数组另加 count；支持 uint8/int8/uint16/int16/uint32/int32/int64/uint64/fixed32/float32/float64/string32z/record。string32z 是 uint32 字节长度加 UTF-8/NUL，record 另含 fields。固定数组最多 4096，嵌套最多 16 层，单表最多一百万行；全部字段顺序和数组长度必须来自原读取方法。每张输出 JSON 都重新解析并逆向编码，要求与输入逐字节相同。int64/uint64 使用十进制字符串；fixed32 使用 rawValue 字符串完整保留定点位值，不把低位截断为浮点。失败项保留在 table-export.json，partial 不算全量成功。计划最多 64 MiB、5 万表，单表 128 MiB、输入累计 2 GiB。工具不执行原 JS/WASM/DLL，也不自行解密；已解码输入须附原载荷哈希和解码证据。

`grea config decode-unity-data` 用于带完整内嵌 TypeTree 的独立 Unity 数据对象，使用 `--manifest`、`--expected-manifest` 和全新 `--output`。沿用固定源包清单，额外要求 objects 中的 identity/sourceType/runtimeKey 和 evidence 中的 path/sha256；选择 1–10,000 个确切对象，原加载键必须有使用证据。只接受无 GameObject 归属、可在本包准确解析 MonoScript 身份的 MonoBehaviour 数据；不处理场景组件、未知字段、PPtr 或非有限浮点数。这些内容需要各自的原生适配，不将资产引用改成假字符串。保留原字段名、数组和嵌套结构，int64/uint64 输出十进制字符串；完整 JSON 逆向写回 TypeTree 必须与源对象字节一致。公共结构按布局哈希复用 Schema definitions 和 DTO，不按类名猜布局。单对象 JSON 上限 64 MiB，总计 2 GiB；成功回执可继续 organize-tables/prepare-table-runtime。只证明数据恢复，不代表技能调度或原战斗方法已恢复。

`grea config organize-tables` 使用 `--manifest`、`--expected-manifest` 和全新 `--output`，按原始 `sourceType` 将同类型分片组织成 JSON 文件。manifest 为 `schemaVersion: 1`，`exports` 中逐项固定 source、receipt、sha256（相对 manifest 目录）；只接受成功导出，重复身份/加载键、同名类型的不同布局都会拒绝。默认每文件目标 4 MiB、最多 128 个键，可用 `--max-file-mib`（1–32）和 `--max-keys-per-file`（1–1024）调整。单表不切行，允许超过目标尺寸但不得超过 64 MiB，并在回执标记 oversizeSingleTable。合并文件以 tables 字典保留每个原运行时键和完整行，不将同载荷别名或不同关卡分片去重。回执同时保留原 JSON 哈希和分组文件哈希；逻辑加载键数、类型数与磁盘 JSON 文件数分开报告。

`grea config prepare-table-runtime` 使用 `--source`、`--receipt`、`--expected-receipt`、`--editor-version` 和全新 `--output`，从完整成功的导出产生独立 Unity 工程。每表需唯一 runtimeKey。复用配置模块现有 Schema v2、C# DTO 和 Json.NET 校验运行时；所有表共享一个解析器，按原键加载；兼容 organize-tables 分组回执。分组解析最多缓存 8 个文件，编辑并重新导入 JSON 后显式调用 Reload(key) 清空分组缓存再加载。Unity 适配组件生成在 Services/Configuration/ConfigurationCatalog.cs，纯 DTO 和不依赖 Unity 的校验代码留在 Domain/Configuration。原生验证生成的 TableCatalog.asset 只保存原生 TextAsset 引用和键，数值仍以 JSON 为唯一来源。分批独立目录可同时指定 `--catalog-name`、`--catalog-namespace`（Game.Configuration 下的独立命名空间）和 `--catalog-asset`（Config 下独立资产路径），避免覆盖既有目录；仍复用公共解析器。默认身份保持兼容。Schema 的本地 `$ref` 在运行时解析，缺失和循环引用明确拒绝，字典内默认值也按引用结构处理。现阶段 float32/float64 的 DTO 使用 decimal，共享运行时的 decimal 范围/精度约束仍适用，必须经原生值一致性检查，不能凭代码生成成功声称支持任意 IEEE 浮点载荷。整数文本使用 string + integerEncoding（int64/uint64），Python/C#/Go 都拒绝越界、非规范符号、前导零和非整数文本。

`grea config verify-table-runtime` 要求关闭的独立 `--project`、固定 `--plan`/`--expected-plan`、`--unity-editor` 和全新 `--output`。`--phase import` 原生创建引用目录，`cold` 重新打开已保存目录；预算 30–7200 秒，默认 3600 秒。实际进入 Play Mode，按每个运行时键读取并比较全部类型化行值，记录 GUID/fileID/载荷哈希；含 fixed32 或 `_serializedValue` 定点字段时拒绝六类非法原始值；另验证本地引用、字典默认值、缺失/循环引用和约束拒绝。最后选择根字段或嵌套字段中可通过 Schema 的整数修改 JSON、同步重导、验证加载值变化，再恢复原文件，并验证缺失字段和未知键拒绝。全空表或没有适合编辑字段的集合不宣称编辑测试通过。两轮 tables.tsv 仍须显式比较才可宣称持久身份一致。该验证不等于原业务逻辑、Player 或完整 B04 正式验收。

按源包证据选择模块，不执行原始客户端程序来填补缺失行为。先固定版本、源文件路径/哈希、目标 Unity 版本和预期范围。

| 目的 | 入口 |
|---|---|
| 未确认格式时盘点文件和内容摘要 | `grea analyze inspect-target --path PATH`，只读 |
| 已确认 Creator 工程或 Bundle，检查指定索引 | `grea source inspect --source PATH --source-profile PROFILE --asset-index INDEX --output NEW_DIR` |
| 检查明确的 Unity 序列化文件或容器 | `grea source inspect-unity --source FILE --output NEW_DIR` |
| 固定 Unity 容器集合的索引，形成隔离转换候选 | `grea source index-unity`、`grea source convert` |
| 依据请求恢复、验证并固定 Prefab | `grea prefab recover`、`grea prefab verify`、`grea prefab freeze` |
| 检查现有候选的 Shader 证据 | `grea asset classify-unity-shaders` |
| 盘点方法、固定原宿主、应用有依据的代码 | WABT的类C视图还可能把循环移位写成普通移位、隐藏右移的符号性质；整数恢复必须以对应WAT及固定方法体字节为准。GREA内部的i32表达式转换器仅接受最多16KiB、1024条指令的直线片段：显式int局部、常量、局部临时赋值、加减乘/位运算/移位/循环移位，以及调用方核实的单个int数组字段布局。输出带unchecked的临时变量，数组元素只读一次，未知调用、内存写、控制流和地址运算拒绝。片段边界、整个方法的分支与异常路径、字段偏移和数组头仍需来源审阅，转换器不替代全方法校验，也不执行原WASM。

`grea code inventory-unity-methods`、`grea prefab prepare-hosts`、`grea code apply-unity-method-overlay` |
| 产生代码候选 | `grea code unity-code-candidate`、`grea code wasm-code-candidate` |

所有开发工程以 Unity 为目标。

## Prefab 路径

`grea prefab recover` 要求请求文件、其预期哈希和新输出目录。`grea prefab verify` 要求候选、预期清单哈希、Editor 路径和新输出；`grea prefab freeze` 绑定实际原生输出与执行身份。资源地址与源对象分开计数，共享依赖去重；无地址子对象、运行时创建物和无法进入原生静态候选的部分各自保留。

## 源码与 Shader

元数据声明、可定位的二进制方法体、可编译 C# 和行为验证各自建账。挂载回原节点需要组件身份和序列化引用。Shader 分类需要已冻结工程、清单和预期哈希；分类与实际编译、画面及运行时间序列分别验证。

每个命令的全部字段、可选格式和互斥条件可在[参数索引](../../grea/references/GREA命令参考.md)查询。仅使用工具明确支持的来源/目标组合。

### 从 Unity 序列化事件恢复 C# 回调

1. 使用 `grea code unity-code-model --inspection inspected --output model` 读取已核验的对象快照。`model/unity-code-model.json` 的 `unityEventCalls` 给出同目录 `unity-event-calls.json` 的文件名和 SHA-256。单包与合并输入均按精确 TypeTree 读取组件中的持久事件，保留字段路径、数组下标、监听顺序、调用模式、常量参数以及空槽。接收组件缺完整布局时，原生组件头的脚本指针仍可用于定位 MonoScript。清单的 `coverage` 记录有多少组件可读，以及有多少组件或事件布局仍待恢复。
2. 从同一构建取得 IL2CPP v29 metadata、声明 dump、WASM32 模块及元数据注册表地址，沿用下文 `instance-state-v1` 请求。在请求中以 `"unityEventCalls": {"path": "model/unity-event-calls.json", "sha256": "<清单实际摘要>"}` 代替 `methods`，路径相对请求文件。调用 `grea code prepare-method-fragments --manifest request.json --expected-manifest SHA256 --output fragments-out`。调用方固定资源与代码的构建来源，工具核对文件摘要、脚本程序集及限定类型、原方法签名和 WASM 方法体。
3. 查看 `method-fragments.json` 中的 `eventSelection`。每个活动槽都有选中的方法编号或具体缺口，重复绑定只生成一份方法体。当前支持有实例接收器、返回 void、无参数或固定 int、float、string、bool 参数的精确签名。动态参数、Object 参数、静态接收器和有歧义的签名保留为待核验。已选中方法的 `bodyStatus` 区分 `emitted`、`contains-gaps` 和 `blocked`，片段位于 `fragments/*.cs.txt`。Editor 编译与 Player 中触发实际事件需要单独验证。

## 已导出 Prefab 的成组复验

使用 `grea prefab verify-static-set` 在独立副本中保存、冷读和强制重导。用 `--project` 指定可信 Unity 6 工程，`--selection` 指定 UTF-8 JSONL，`--expected-selection` 固定其 SHA-256。每行需要 assetPath、guid、sha256、sourceNodes，可用 source 记录源地址，用 capture 选择 ui、model 或 effect 抽查。指定同版 Editor 和全新输出目录。逐根结果在 results.jsonl，单色截图和运行时内容单独复核。该操作只验证候选副本。

可编辑模型、纹理、图集、动态字体和 Shader 使用 asset 模块的准备、重建与原生复验入口；输入格式、原生方法和保真边界见[Prefab 与视觉资产恢复](Prefab与视觉资产恢复.md)。

## 缺失 MonoBehaviour 布局与原生场景

原包包含 IL2CPP v29 或 v31 元数据及 wasm32 类型注册时，可直接运行 `grea source inspect-unity --source <原容器> --schema-manifest <清单> --output <新目录>`。适用范围为 Unity 2021.3、2022.3 WebGL 和团结引擎 2022.3 的 v22 序列化文件。`source convert` 接受同一份 `--unity-schema-manifest`。清单使用以下结构，占位值需替换为实际输入的摘要和注册地址。

```json
{
  "schemaVersion": 1,
  "files": [],
  "il2cppLayouts": {
    "resourceSha256": ["<原容器 SHA-256>"],
    "metadata": {"path": "global-metadata.dat", "sha256": "<元数据 SHA-256>"},
    "segments": [{"path": "module.wasm", "sha256": "<模块 SHA-256>"}],
    "metadataRegistrationAddress": 4096
  }
}
```

`files` 可加入固定来源包，内嵌和四项身份均吻合的借用 TypeTree 优先。仅对 `resourceSha256` 指定的容器恢复剩余对象。按加载顺序提供同一构建的 WASM 段；注册表依赖导入内存零区时，补充与方法恢复相同的 `staticMemoryInitialization`，含定义段摘要、逐段导入/导出绑定及固定的原加载器证据。读取原 MonoScript 指针、程序集、类名及属性哈希，沿基类和原始字段顺序检查类型、可见性和序列化特性。支持标量、字符串、按底层宽度编码的枚举、一维数组、List、可序列化的内联结构及 Unity 对象引用。

清单还有两个可选键。`packageLayouts`（`path`、`sha256`）指向公开组件布局表：没有可用元数据时，按脚本类的属性哈希匹配 uGUI 和 TextMeshPro 的字段，成功对象的 `typeTreeSource` 为 `package-layout-table`。`installedAssemblies` 列出目标工程会由安装包提供的程序集，例如 URP，转换器不为它们生成同名声明。`grea source prepare-unity-minigame` 会写好整份清单，并在 WASM 数据段里找到注册地址。

在 `typed-objects.json` 查看 `summary.il2cppLayoutParsed` 与 `il2cppLayoutUnparsed`。成功对象的 `typeTreeSource` 为 `il2cpp-field-metadata`，`fieldByteRanges` 记录每个顶层字段的原始字节范围。`schemaProvenance.declarationId` 指向 `il2cppLayoutEvidence` 中的 IL2CPP 字段声明。两个读取器必须给出一致的字段值，原生组件头必须吻合，整对象须逐字节写回一致。缺口在 `layoutFailure.stage` 和 `detail`，例如脚本身份、字段声明、字节布局或回写差异。`SerializeReference` 动态类型注册、未支持的引擎专用序列化和不完整的字段类型保留为缺口。此结果供源字段、引用和事件分析使用，Unity 工程内的绑定、保存重开和运行需在目标工程验收。

`grea source decode-mono-layouts` 使用固定 `--manifest`/`--expected-manifest` 和全新 `--output`。清单沿用固定源包 files，另列 layouts：requiredSchemaIdentity 为来源解析器的完整布局身份；sourceType 为源 MonoScript 的命名空间和类名；evidence 固定原字段声明文件 path/sha256；fields 按原声明顺序提供 name、kind、declaration，结构另含 fields，数组另含 element。支持 string、pptr、bool、byte、int、uint、float、struct、array；最多128个布局、每层512字段、16层嵌套。证据最多1MiB，输出最多64MiB。要求声明顺序/字段名与固定证据一致、源 MonoScript 类型一致、全部对象二进制读写逐字节往返；已有内嵌布局不覆盖。结果标为“源声明推导布局”，不能冒充精确借用 TypeTree 或原方法恢复；原 JS/WASM/DLL 不执行。

`grea asset prepare-unity-scenes` 接受固定 `--manifest`/`--expected-manifest`、现有依赖 `--project` 和新 `--output`，生成独立 Unity 候选与 scene-plan.json。源清单除 files 外含 scenes（file/name）、bindings（源 file:pathID 到 path/fileId）、componentTypes（原类型到 runtimeType 或已有 scriptPath）；可选 inspections 为固定源解析结果、dataAssets 为源 file/id/runtimeType/target、textAssets 为源 file/id/target、codeDependencies 为已审核的 SDK/代码。对象哈希必须与当前源包一致，不能按同名猜引用。依赖递归按原生 GUID 收集并固定 SHA；已恢复且审核过的代码可复用，未知源 DLL 不作为代码依赖。

场景进入 Assets/Game/Scenes，最小数据承载组件进入 Services/RecoveredScenes，显式环境光适配进入 Services/SceneLighting。schemaCarrier 仅支持有字段证据的最小承载类，字段必须与源布局一致，目前支持字符串、字符串数组及限定 Unity/场景对象引用；不生成原业务回调。独立数据目前支持 TMP 字体/精灵/样式/设置、Spine 骨骼/图集和 PhysicsMaterial2D；TextAsset 原载荷支持 txt/bytes/json，必须在 Content 内，数学查找二进制保留原格式。层级位置来自源 Transform 子列表，组件顺序来自源 GameObject 组件列表；未携带显式根顺序的源包按其对象顺序保留，不声称恢复不存在的根顺序证据。

`grea asset recover-unity-scenes` 使用关闭工程 `--project`、固定 `--plan`/`--expected-plan`、`--unity-editor`、`--phase create|cold`、新 `--output`；原生预算默认1800秒，允许30–7200秒。计划最多128MiB、1–100场景、每场景最多100000对象。create 仅创建不存在的场景，cold 要求场景已存在。Unity 原生接口建立层级、组件、引用、场景设置和数据资产，保存、重开、按源层级/组件位置重新定位，再进入 Play Mode。检查源字段、PPtr、父子/同级顺序、缺脚本、TextAsset载荷、动态字体度量、原环境光系数和2D物理材质；不存在通用“忽略差异”开关。已有依赖必须匹配固定SHA，唯一自动允许的保存归一化是 RenderTexture 根 serializedVersion 键位置改变，仍须核原件SHA且其余字节不变。

Unity版本迁移显式处理 TMP旧自动换行、packed颜色、精灵表/样式缓存、动态字体未指定度量，SpriteRenderer尺寸在绑定Sprite后恢复，旧灯光cookie尺寸转二维。源生成反射Cubemap转可编辑CustomReflection；27项环境光SH由最小运行组件保全并原生复验。非空NavMesh、非空烘焙Lightmap/Enlighten、非默认Spine旧updateMode、不同内容的旧Unicode样式缓存等未支持情形明确失败；引擎派生缓存不冒充业务数据。源音频/曲线/配置仍用各自命令验证。

验证记录源相机 Play Mode 截图；Overlay UI另作临时预览相机截图并恢复场景状态，预览不冒充原Game View或原业务输入。默认关闭的源UI不强制开启，不补造启动流程。运行错误会失败；Unity6000.6已观察到的QuickSearch启动索引异常仅在精确Editor调用栈匹配且无Assets代码栈时单列 editorInfrastructureErrors，其余异常不豁免。原生场景可开/运行通过不等于原启动、UI交互、网络、战斗或完整游戏业务已恢复；正式采用继续使用 project 模块事务与正式工程复验。

## Unity 动态资源请求与外部依赖

`asset prepare-unity-resource-replay` 从固定的来源清单生成独立的 Player 加载目录。来源适配器把原版的包版本表、资源地址表和依赖表整理成下面的 JSON。每行载体重复包的版本键，`origin` 保留实取缓存或历史归档等来源。将原表加入 `evidence`，用完整 SHA-256 固定每个输入。资源键按原字符串精确匹配。路径可相对于请求文件。

```json
{
  "schemaVersion": 1,
  "version": "1.0",
  "evidence": [{"path":"source-index.json","sha256":"SOURCE_SHA256"}],
  "bundles": [{"id":"shared","versionKey":"17","dependencies":[],"carriers":[
    {"path":"shared.bundle","origin":"local-cache","versionKey":"17","bytes":4096,"sha256":"BUNDLE_SHA256"}
  ]}],
  "routes": [{"key":"Tables/Items","bundle":"shared","asset":"assets/resources/tables/items","kind":"asset"}],
  "requests": ["Tables/Items","Tables/Items"]
}
```

`requests` 保留原顺序和重复请求。构建时只复制这些键可达的包，保留跨包边和每个载体的 SHA-256。具有不同字节的同版本载体会返回 `ambiguous-carrier`，有确切来源依据时可在该包写 `selectedSha256`。先匹配包内完整路径，再匹配去扩展名的完整路径。有多个子资产时提供原序列化 `type` 和可选 `name`。场景使用 `kind: "scene"`。TextAsset 另存正文 SHA-256；托管 PE/CLI 和名称类似程序集的未知封装在 `boundaries.json` 中分别记录。

原始启动完成预载后，同一包中的其他成员也可能被同步读取。将这些键填入可选的 `residentRequests`，并在 `routes` 中给出各自的包和成员地址。每个键应唯一，所属包须已被 `requests` 的依赖闭包覆盖。启动目录仍按来源 `requests` 的原顺序做预载。Player 的 `resident-load` 事件记录实际命中的成员和正文 SHA-256。

对于按闭合泛型类型名等运行时值生成的键，可以在同一清单中传入 `residentTraces`，其中每项包含上一次 Player 日志的 `path` 和 `sha256`。将候选源成员列在 `routes` 中，工具从同版本 `GREA-STARTUP` 日志提取同步读取失败的实际键，并和已预载闭包中的源路由逐一匹配。`resource-replay.json` 的 `residentDiscovery` 记录命中的键和来源日志、位于闭包外的键及缺少源路由的键。生成目录后，使用新 Player 的 `resident-load` 记录核对实际成员及内容哈希。

日志按流读取并整份校验哈希，只保留其中的 `GREA-STARTUP` 行，所以几百 MB 的 Player 日志可以直接作为 `residentTraces`，无需先行截取；事件行合计上限 64 MiB。键与成员地址有固定对应关系时，不必逐条列出候选路由：在 `residentRouteRules` 中给出一至多条 `{"assetTemplate": "assets/resources/{key}"}`，工具把日志中没有路由的键代入模板，在已预载闭包各包的成员表中查找（先按完整路径，再按去扩展名路径，均不区分大小写）。恰好落在一个包内的键生成路由并照常检查成员；落在多个包内的键列入 `residentDiscovery.locatedRoutes.ambiguous`，找不到的键仍在 `withoutSourceRoute`。闭包外的包不参与查找。

已有一份核验过的目录、只需补充常驻路由时，清单改用 `baseCatalog`（目录文件的 `path` 和 `sha256`，包字节取其同级 `bundles/`）代替 `bundles` 与 `requests`：版本须一致，原有的请求顺序、包和路由原样保留，新增路由来自 `routes`／`residentRequests` 或上述日志发现，逐条检查后追加，`residentRequests` 接在原列表之后。这种扩展只接受普通资产路由，不重新生成脚本声明与 Editor 链接器（包集合未变）；`resource-replay.json` 记录 `baseCatalogSha256`、`baseRoutes`、`addedRoutes` 和 `addedResidents`。扩展没有新增任何路由时命令失败。

```json
{"schemaVersion": 1, "version": "1.2.3",
 "baseCatalog": {"path": "kit/StreamingAssets/GreaResourceReplay/catalog.json", "sha256": "CATALOG_SHA256"},
 "residentTraces": [{"path": "player-1.log", "sha256": "LOG_SHA256"}],
 "residentRouteRules": [{"assetTemplate": "assets/resources/{key}"}]}
```

扩展还可以在原请求之后追加预加载请求：`requests` 列出新的资源键（不得与原请求或常驻请求重复），每个键在 `routes` 中声明路由；其依赖闭包中原目录没有的包由 `bundles` 提供（格式同完整清单，每个包须有唯一就绪载体，且不得与原目录的包重名）。追加请求的包可以是原目录已有但未预加载的包，此时不需要 `bundles`。只提供 `bundles` 而没有追加请求、新增包不在追加请求的闭包内、闭包中有包缺少就绪载体时命令失败。追加请求的闭包并入预加载集合，同一份清单的常驻路由可以落在其中；报告另记 `addedRequests` 与 `addedBundles`，新增包的脚本声明与 Editor 链接器不重新生成。

```json
{"schemaVersion": 1, "version": "1.2.3",
 "baseCatalog": {"path": "kit/StreamingAssets/GreaResourceReplay/catalog.json", "sha256": "CATALOG_SHA256"},
 "requests": ["UI/Window"],
 "bundles": [{"id": "window.ab", "versionKey": "7", "dependencies": ["shared.ab"],
              "carriers": [{"versionKey": "7", "origin": "cache", "path": "cache/window.ab", "bytes": 1024, "sha256": "BUNDLE_SHA256"}]}],
 "routes": [{"key": "UI/Window", "kind": "asset", "bundle": "window.ab", "asset": "assets/resources/ui/window"}]}
```

原工程在启动完成后才加载的资源（例如某个窗口的预制体）不属于原预加载列表。把它写进 `requests` 会改变预加载列表，启动加载器随后因目录请求与原 `preload` 索引不一致而拒绝。这类键改列在 `onDemandRequests`：声明路由、提供闭包所缺的包，规则与追加请求相同，但目录的 `requests` 保持不变，键另记在目录的 `onDemandRequests` 中（没有这类键的目录不出现该字段），报告记 `addedOnDemandRequests`。按需键的闭包不并入预加载集合，常驻路由不能只落在其中。资产载体换绑时，键在源目录中是预加载、常驻还是按需，目标目录保持同一角色；启动加载器套件要求目标目录的 `onDemandRequests` 等于源目录中已有路由的那部分且顺序相同。运行时由调用方决定何时打开：`GreaStartupLoader.PreloadOnDemand(owner, completed)` 依次打开全部按需键的闭包（事件 `on-demand-preload`），此后同步读取（`LoadResident`）即可取到；不调用时，同步读取报告 `bundle-not-resident`，异步的 `Load` 则在请求时自行打开闭包。

```json
{"schemaVersion": 1, "version": "1.2.3",
 "baseCatalog": {"path": "kit/StreamingAssets/GreaResourceReplay/catalog.json", "sha256": "CATALOG_SHA256"},
 "onDemandRequests": ["UI/Window"],
 "bundles": [{"id": "window.ab", "versionKey": "7", "dependencies": ["shared.ab"],
              "carriers": [{"versionKey": "7", "origin": "cache", "path": "cache/window.ab", "bytes": 1024, "sha256": "BUNDLE_SHA256"}]}],
 "routes": [{"key": "UI/Window", "kind": "asset", "bundle": "window.ab", "asset": "assets/resources/ui/window"}]}
```

目标平台目录的载体是重建出来的，只含已登记的成员。Player 又请求同一个文本包里的其他成员时，按三步重建整包。第一步导出：`prepare-unity-text-carriers` 的清单给出 `buildTarget`（Unity 的 BuildTarget 名）、`sourceCatalog` 和 `targetCatalog`（各含 `path`、`sha256`，源目录的包字节取其同级 `bundles/`），以及要补的键——直接列在 `keys` 中，或用 `residentTraces` 从目标 Player 的日志发现。每个键须是源目录里已就绪的 TextAsset，所属包须是目标目录已预载且无依赖的包；该包已登记的成员必须都是文本，且字节与源目录同键（或其绑定的源键）一致，否则命令失败。产物含 `Assets/GreaTextCarriers/<包>/<成员名>.bytes` 及固定 GUID 的 `.meta`、`Assets/GreaTextCarriers/Editor/GreaTextCarrierBuilder.cs`、计划 `text-carriers.json` 和回执 `text-carriers-report.json`；日志中不是源文本或所属包不在目标闭包内的键只列入回执的 `residentDiscovery`。

第二步构建：把产物的 `Assets/GreaTextCarriers` 放进目标版本 Unity 的工程，以计划的构建目标批处理执行 `GreaTextCarrierBuilder.Run`，环境变量 `GREA_TEXT_CARRIER_PLAN` 指向 `text-carriers.json`，`GREA_TEXT_CARRIER_OUTPUT` 指向一个新目录。构建器为每个包重建全部成员，逐个读回并核对名称和内容哈希，写出 `built.json`。第三步换绑：`prepare-unity-resource-replay` 的清单用 `baseCatalog`（目标目录）、`sourceTextCatalog`（源目录）和 `textCarriers`（`plan` 与 `built` 两个文件的 `path`、`sha256`），不再列路由。工具换入重建的载体，把包内每个成员绑定到源目录记录的字节，已登记成员的内容哈希必须不变，新增成员接到 `residentRequests` 之后；这些成员的 `targetMemberInspection` 为 `player-required`，由 Player 在加载时核对。

```sh
grea asset prepare-unity-text-carriers --request carriers.json --expected-request REQUEST_SHA256 --out carriers
GREA_TEXT_CARRIER_PLAN=carriers/text-carriers.json GREA_TEXT_CARRIER_OUTPUT=built Unity -batchmode -quit -projectPath Project -buildTarget StandaloneOSX -executeMethod GreaTextCarrierBuilder.Run
grea asset prepare-unity-resource-replay --request rebind.json --expected-request REBIND_SHA256 --out target-kit
```

非文本成员（材质、预制体及其依赖）在目标平台不能加载原始载体时，从已恢复的 Unity 工程重建，同样分三步。恢复资产的 `.meta` 保留原始包名作为 AssetBundle 标签，据此定位。第一步备料：`prepare-unity-asset-carriers` 的清单用 `schemaVersion=1`、`buildTarget`、`sourceCatalog`、`targetCatalog`（各含 `path`、`sha256`）、`recoveredProject`（已恢复工程的绝对路径）、`playerProject`（执行构建的工程的绝对路径）和 `keys`（目标目录尚未登记的非文本键；也可由 `residentTraces` 中目标 Player 的日志提供）。可选 `bundleLabelSuffix`（标签比包名多出的后缀，如 `.ab`）、`scriptRoots`（`recovered` 与 `player` 两个工程内相对目录的对应，用于把脚本引用换成构建工程里同路径的脚本）和 `excludeExtensions`（不带入的资产类型，如 `.shadervariants`）。所请求键的预加载闭包中每个包都列入计划，成员是带该包标签的全部恢复资产；它们按 GUID 引用的资产和着色器按路径 `#include` 的文件一并复制，GUID 不变。为源平台编译好的着色器对象（序列化的 Shader）不带入，没有恢复资产的依赖包不重建，两者都记入报告。脚本在构建工程中找不到对应时拒绝。第二步构建：把产物的 `Assets/GreaAssetCarriers` 放进构建工程，批处理执行 `GreaAssetCarrierBuilder.Run`，环境变量 `GREA_ASSET_CARRIER_PLAN` 指向 `asset-carriers.json`，`GREA_ASSET_CARRIER_OUTPUT` 指向一个新目录；构建器核对每个资产的 GUID、导入结果和预制体无缺失脚本，按原始地址读回每个键的成员并核对类型与名称，写出 `built.json`。构建后把 `Assets/GreaAssetCarriers` 移出工程。第三步换绑：`prepare-unity-resource-replay` 的清单用 `baseCatalog`（目标目录）、`sourceCatalog`（源目录）和 `assetCarriers`（`plan` 与 `built`）。每个键保持它在源目录中的角色（预加载请求按源顺序，或常驻查找），路由带 `rebuiltFrom`（`kind=recovered-asset`、资产 GUID 与路径、`comparedWithOriginal=false`）。这一步只证明成员按原地址、类型和名称可读，不比较内容；内容与原件的一致性由恢复工程自身的验收负责，Player 实跑另行报告。

```sh
grea asset prepare-unity-asset-carriers --request carriers.json --expected-request REQUEST_SHA256 --out carriers
GREA_ASSET_CARRIER_PLAN=carriers/asset-carriers.json GREA_ASSET_CARRIER_OUTPUT=built Unity -batchmode -quit -projectPath Project -buildTarget StandaloneOSX -executeMethod GreaAssetCarrierBuilder.Run
grea asset prepare-unity-resource-replay --request rebind.json --expected-request REBIND_SHA256 --out target-kit --provider-python PYTHON
```

可选 `hostSources` 的条目含 `path`、`sha256`、`hostObjects` 和 `serviceCalls`。后两项分别列出来源中已确认的宿主对象和服务 API 全名，例如 `["window.bridge"]`、`["fetch","window.bridge.request"]`。静态语法分析记录调用符号、UTF-8 字节范围和该范围的哈希。目标取决于运行参数时 `literalTarget` 为空。可选 `il2cppLayouts` 沿用固定元数据、WASM 段、注册地址和资源哈希合同。对可达的脚本资产按源 TypeTree 与托管类型生成字段声明，输出位于 `ScriptDeclarations/Assets/Scripts`。将缺少的声明引入隔离工程，已有的恢复程序集可直接提供这些类型。具体未解类型见回执的 `scriptDeclarations.gaps`。

```sh
grea asset prepare-unity-resource-replay --request routes.json --expected-request REQUEST_SHA256 --out kit
grea asset verify-unity-resource-replay --catalog kit/StreamingAssets/GreaResourceReplay/catalog.json --expected-catalog CATALOG_SHA256 --trace cold-1.jsonl --trace cold-2.jsonl --out checked
```

将 kit 中的两个 C# 文件、`Editor/GreaResourceLinker.cs`、`link.xml` 及 `StreamingAssets/GreaResourceReplay` 放入隔离 Unity 工程的 `Assets`。Player 构建目标须能加载来源包。工程需启用 AssetBundle、UnityWebRequest、JSON 相关模块及资产用到的引擎模块。动态包中使用的原生组件须保留在 Player 构建中，可在隔离验证构建关闭 Strip Engine Code。生成的 Editor 链接器通过当前 Unity 的实际类型保留托管包装类。

业务调用方用固定的目录 JSON 字节、预期 SHA-256 和可读 URI 构造 `GreaBundleResolver`，通过协程 `Load(key, (observation, asset) => ...)` 得到实际对象与逐包结果。URI 可指本机文件或同源的 WebGL StreamingAssets。共用会话时复用已校验的包，结束时调用 `Dispose()`。独立重放入口为 `GreaResourceReplay.Run(kitUri, expectedSha256, writeLine, openScenes)`，每行 JSON 直接持久化；长依赖链可能超出控制台的单行限额。`openScenes` 为真时会实际附加打开场景并卸载，需使用隔离工程。两次冷启分别保存完整轨迹。校验命令核对请求次序、包版本、实读字节、缓存来源、资产身份和首次失败，部分加载退出 1，混用目录或残缺轨迹退出 2。原业务入口触发请求和平台服务结果各自需要独立的运行回执。

在另一个平台使用相同的 TextAsset 资源键时，可用 `asset extract-unity-text` 提取源正文，由目标 Unity 构建平台包。目标请求清单另设版本、来源及目标包的 SHA-256，并加入 `"sourceTextCatalog":{"path":"original/catalog.json","sha256":"ORIGINAL_CATALOG_SHA256"}`。目标路由的 `sourceKey` 指向原目录中的键，`asset` 填入构建时采用的完整成员地址，`name` 可指定重命名后的 Unity 对象名。GREA 从原始载体、序列化文件和 pathID 继承期望正文 SHA-256。该路由的 `targetMemberInspection` 为 `player-required`，只有目标 Player 实际加载并返回相同正文才能通过。目标目录和原始目录分别保存各自的平台包哈希。

跨平台重建 Prefab 时，在来源和目标的 GameObject 路由上都指定 `"inspectPrefabGraph": true` 和 `"type": "GameObject"`。GREA 从已固定的包及其依赖读取对象，按子节点顺序和组件序号解析本地引用，按程序集、命名空间和类型解析脚本。已支持的外部 Sprite 要有唯一成员地址。GREA 核对实际纹理像素、采样设置、图集区域与网格。对于以缓存键存储的纹理，在该路由上加 `"textureCaches": [{"key": "WIRE_KEY", "format": "astc", "path": "cache/WIRE_KEY.txt", "sha256": "PAYLOAD_SHA256"}]`。目前支持无独立透明通道的单层 RGBA32 纹理，以及与缓存键匹配的 ASTC 或 DDS 载体。启动目录会逐项比较全部原序列化字段，保留两个平台各自的包身份。实际加载与实例化仍由目标 Player 验证。

## 将资源和程序集接回启动方法

`grea asset prepare-unity-startup-loader --request startup.json --expected-request SHA256 --out NEW_DIR` 生成可由恢复代码直接调用的 Unity 运行时。请求中的文件用 `path` 和完整 `sha256` 固定，相对路径从请求文件所在目录解析。最小请求如下。

```json
{
  "schemaVersion": 1,
  "sourceCatalog": {"path":"web/catalog.json","sha256":"SOURCE_SHA256"},
  "indexes": {
    "versions":{"path":"versions.json","sha256":"VERSION_SHA256"},
    "dependencies":{"path":"dependencies.json","sha256":"DEPENDENCY_SHA256"},
    "preload":{"path":"preload.json","sha256":"PRELOAD_SHA256"}
  },
  "targets":[{"platform":"WebGLPlayer","catalog":{"path":"web/catalog.json","sha256":"SOURCE_SHA256"}}],
  "images":[{"key":"ab/Feature.dll.bytes","name":"Feature","role":"assembly","path":"Feature.dll.bytes","sha256":"IMAGE_SHA256"}]
}
```

当前原表格式为版本表 `{"list":[{"path":"shared.ab","hash":17,"size":4096}]}`、依赖表 `{"shared":["base"]}` 和预载表 `{"list":[{"asset":"Tables/Items"}]}`。可在 `indexes.addresses` 固定原地址表，格式为 `{"shared":["tables_items"]}`。普通资源键转小写、斜杠转下划线后，必须唯一指向原包。场景按目录内的原生成员地址解析。源版本键、依赖顺序和预载次序与来源目录交叉核验。版本表声明长度与实取缓存长度的差异保存在回执。每个实际载体都用固定 SHA-256 和长度核验。

每个 `targets` 条目按 Unity 的 `Application.platform` 取值。原平台使用来源目录。重建平台可选择原清单中能够供应的 TextAsset 和同地址场景，以原次序处理所选键。回执列出每个平台的请求数、版本和目录摘要。目标可以使用独立的构建版本。TextAsset 保留原正文摘要，目标场景与原组件的对应关系需在真实 Player 中核验。

将输出 `Assets` 合入独立工程，或在请求中加入 `project: {path,manifestSha256,files}` 同时生成封存的 `UnityProject`。每项 `files` 包含 `target`（工程内的 `Assets/...`）、`previousSha256`（新增为 null）、`path` 和 `sha256`，用于接回经审阅的来源调用方或补入场景。已有脚本保留其 .meta。新运行时程序集名为 `Grea.Recovery.Startup`。自定义 asmdef 的调用方要引用该程序集。

```csharp
// 写在恢复工程自己的启动协程里。loader 的生命周期覆盖所有仍需留存的包。
yield return loader.Open(typeof(Startup));
if (!loader.Ready) yield break;
bool ready = false;
yield return loader.Preload(typeof(Startup), ok => ready = ok);
if (!ready) yield break;
yield return loader.Load(sceneKey, typeof(Startup), (read, asset) => sceneReady = read.status == "scene-available");
```

`loader` 为 `Grea.Recovery.Resources.GreaStartupLoader` 实例。预载按依赖顺序打开并复用包句柄。异步读取成员使用 `Load`。同步业务方法可在 Unity 主线程调用 `loader.LoadResident(key, requestedType, owner)`。该调用检查整个依赖闭包的驻留句柄，按目录选择成员并核对请求类型；读取 TextAsset 时同时核对内容 SHA-256。缺少句柄时返回 null，事件状态为 `bundle-not-resident`，由调用方决定何时异步预载。场景仍由来源方法异步加载。`Observed` 事件及 `GREA-STARTUP` 日志记录调用类型和成员名、版本、实际请求、包摘要和首次失败。独立重放与从游戏默认入口启动应分别取证。

调用 `LoadImage(key, typeof(Owner), (status, assembly) => ...)` 后，Mono 可装入固定的托管 PE。重复请求复用相同程序集名、版本和 MVID 的已载入实例，同名不同身份报告冲突。具备动态加载能力的其他运行时可在构造时传入 `Func<byte[], Assembly>`，仍须核对返回身份。普通 IL2CPP 在缺少该后端时返回 `dynamic-load-unsupported`。补充元数据声明为 `role: "aot-metadata"`，通过 `ReadMetadata` 获取核验过的原字节，再由工程已接入的 AOT 后端登记。`metadata-read` 表示已取到数据，后端安装结果需单独记录。

对受支持的 CODEPHPY v1 窄索引布局，`image-inventory/<SHA256>.json` 保存经校验的模块身份、MVID、类型及方法 token 和可定位的 IL 指令区间。每个区间保留原字节偏移、长度及摘要。其他布局报告具体解析错误。程序集载入、补充元数据登记和首次游戏生命周期各有独立的回执。
