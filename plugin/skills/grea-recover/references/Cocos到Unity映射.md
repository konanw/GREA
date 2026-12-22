# Cocos Creator 到 Unity 映射

> **用途**：逐项列出 Cocos Creator 的场景、布局、动画、生命周期、资源与平台概念在 Unity 中的对应实现。  
> **何时阅读**：转换 Cocos Creator 来源时与转换规范配合查阅。  
> **所属技能**：`grea-recover`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

用于 Cocos Creator 2.x（主要按 2.4 发布包整理）到 Unity 原生实现的一次性转换。3.x 的差异见文末。

每一行给出三项：Unity 目标、转换方法、需要对照的结果。表中"对照"指截图、录像、关键帧或规则测试，用来确认 Unity 实现得到相同结果，**不是**在 Unity 中复刻该 Cocos 机制的理由；总原则见 [跨引擎原生转换规范](跨引擎原生转换规范.md)。

具体常量（尺寸、时长、曲线）都从当前包读取。源格式字段名和默认值以实际包的版本为准；本表未覆盖的组件先列入转换缺口清单。

## 场景、节点与坐标

Creator 2.4.15 整包导出读取应用脚本中 `window._CCSettings.launchScene` 的字面值，按 bundle 场景表的索引和 UUID 定位首场景。按资产选择导出时，用 `--evidence-source` 提供含该设置的原始脚本。执行 `grea project native-import` 后，可在 `Assets/Game/Scenes/Source` 编辑首场景。导入器将它设为首个启用的构建场景，并回读保存后的节点引用。入口未解析时，计划会列出相应原因。

Creator 3.4.1 整包导出读取随输入冻结的 `settings.*.json` 中的 `launchScene`。`.scene` 地址必须经 bundle 场景表及显式跨包跳转解析到同一个已读入的 `cc.SceneAsset`。计划记录设置和目标 bundle 配置的 SHA-256。缺失的跳转目标和指向多个场景的声明会分别留下诊断。原生导入沿用首场景保存、重开和构建顺序回读。

整包转换把每个来源场景都保存成 `Assets/Game/Scenes/Source` 下的 Unity 场景，文件名取场景地址，没有地址时取根节点名，重名时加序号。其他 2.4 和 3.8 版本从发布设置的 `launch.launchScene` 认启动场景，认不出时不指定，也不影响场景保存。Creator 2.4 把场景本身存成未激活，运行时才激活；工程没有兼容代码时，GREA 保存的场景直接处于激活状态，打开就能看到内容，计划里用 `sceneRoot` 标出这类根节点。

| Cocos | Unity 目标 | 转换方法 | 对照 |
| --- | --- | --- | --- |
| Scene（.fire）、Canvas、设计分辨率 | Unity Scene；Canvas + CanvasScaler（Scale With Screen Size） | reference resolution 取设计分辨率。fitWidth 对应 match=0，fitHeight 对应 match=1；两者都开（SHOW_ALL）用 Expand，都不开（NO_BORDER）用 Shrink | 多个窗口比例下的整屏截图 |
| cc.Node（UI） | GameObject + RectTransform | anchorMin = anchorMax = 父节点 anchorPoint；pivot = 本节点 anchorPoint；anchoredPosition = (x, y)；sizeDelta = (width, height)。Cocos 的位置相对父节点锚点，这样设置后数值可以直接沿用 | 静态布局截图；父节点尺寸变化后的布局 |
| angle / rotation | localEulerAngles.z | 2.x 的 `angle` 逆时针为正，与 Unity 相同；已废弃的 `rotation` 顺时针为正，取反 | 旋转动画的关键帧 |
| scale（含负值翻转） | localScale | 直接映射 | — |
| opacity | 影响子节点时用 CanvasGroup.alpha；只影响自身时用 Graphic.color.a | 按源版本确认 opacity 是否级联；color 只作用于自身渲染组件 | 半透明父子叠加截图 |
| zIndex、siblingIndex | 同级顺序（sibling order） | 静态顺序在转换时烘焙；运行时调整由 View 调用 SetSiblingIndex | 遮挡顺序截图 |
| skew | 无原生对应 | 列入例外：改用美术资源或小型网格组件 | — |
| group 与碰撞分组、Camera cullingMask | Layer、Camera.cullingMask | 分组表转换为 Layer 表 | — |

Creator 2.4 的独立 Prefab 资源根保存为固定中心锚点 `(0.5, 0.5)`，保留根 pivot 和相对位置。场景和父 Prefab 内的嵌套根按实际父节点锚点记录布局覆盖。Creator 2.4 兼容层动态换父时，固定锚点轴采用新父节点 pivot 并保留本地位置。原生 Unity 调用若使用非中心 pivot 的挂点，应按目标 pivot 设置固定锚点，再写 `anchoredPosition3D`，也可直接写父节点坐标系中的 `localPosition`。

## 布局与 UI 组件

Creator 3.4.1 的非反相矩形遮罩可转成 Unity 的 `RectMask2D`。运行时按需加载的资源图也携带来源版本并保存相同的原生组件绑定；其他遮罩形状保留源字段和差距记录。整包中，嵌套 Prefab 若挂载了目标尚不支持的组件，导出其已解析的节点和字段，并记录具体实例、模板及挂载组件。单项严格转换会报告该挂载缺口。

按资产选择转换 Sprite 或 Spine 时，GREA 会沿 `Texture2D.mipmaps` 的显式 UUID 找到原版 `ImageAsset`。Spine 运行时采用 GREA 标准 Spine 4.3（按清单校验的 spine-csharp / spine-unity 4.3 提供方），恢复的 3.8 骨骼在导入前升级为 4.3 数据；骨架、图集与每页图像的身份照常保存。源资源页完整、Unity 可编辑和实际播放分别核验。

完整归档可用输入集的 `limits.maxDirectoryBytes` 指定单个已展开目录的字节上限，其值须在 `limits.maxInputBytes` 以内。压缩包展开和单文件仍使用各自的预算。大型生成清单通过所有权清单中的长度和 SHA-256 核对。

原版图像解码失败时，整包纹理索引的 `unresolvedTextures` 保存来源路径、资产标识、原始 SHA-256 和错误。可在核实来源后用新的输入集重跑。完整纹理按 `Texture2D` 导入，切出的 Sprite 保留各自的导入设置。

Creator 3.4.1 的 `cc.SpriteAtlas` 以已固定的 TexturePacker format 3 PLIST 核对编译包中的全部帧名，并按 bundle 重定向解析实际 Sprite。Unity 导入后生成 `CreatorNamedSpriteAtlas` 资产，保留原 `getSpriteFrame` 名称供 `GetSpriteFrame(name)` 查询。`Analysis/Readback/named-sprite-atlases.json` 记录保存、重开并逐名核验的图集数、帧数和输入索引哈希。

Unity 汇总回执超过 128 MiB 时，`grea source verify --level editor` 和 `project native-import` 按 Prefab 和场景分批读取同一份回执，每批用同样的规则核对，结论与一次读完相同，不会因为文件大而省略。逐组件的明细写到同目录的 `components.jsonl.gz`，`verification.json` 保留汇总和没通过的项。

没通过的项按原因归类，写在 `project native-import` 的 `result.failures` 和 `workflow to-project` 的后续工作里（后者的代码为 `CHECK_` 加类别），每类带对象数、影响和处理办法。处理时先看对象数多的类别；`ASSET_NOT_RECOVERED` 先确认来源里有没有这个文件，来源缺少的另列为 `SOURCE_ASSETS_MISSING`。出现 `UNEXPECTED` 表示报告还不认识这个代码，应当反馈。

工程没有兼容代码时，没有原生对应的组件由替代组件显示，计划里写在 `substitute`，核对时登记为 `substitute-component`：文字和富文本用 `CreatorText`（继承 uGUI `Text`，按 Creator 的规则换行，数字和单词不拆开；字体是 Unity 自带字体），描边和阴影用对应的效果组件，椭圆、图片和反向矩形遮罩用 `Mask`，`sp.Skeleton` 在有 Spine 4.3 提供方时用 `SkeletonGraphic`，场景里的 `cc.Canvas` 用 `Canvas`，`cc.Camera` 只保留层级顺序。替代组件列在后续工作 `SUBSTITUTE_COMPONENTS` 里，每种都写明和来源的差别。兼容代码播放的粒子和拖尾参数没有逐项核对，列在 `EFFECTS_NOT_COMPARED`。一边超过 8192 像素的图片按比例缩小后导入，显示大小不变，列在 `PICTURES_SCALED_DOWN`。同一节点只能有一个图形，第二个文字会列为没有转出。

Creator 3.8 的贴图指向图片资源，图片可能由另一个资源包提供。精灵和 Spine 都沿这条引用找到唯一的图片；几个包给出不同内容时不猜，按缺少处理。贴图的编码以文件头为准：扩展名是 `.pvr`、内容是 ASTC 的文件按 ASTC 解码，真正的 PVR 还不支持。Creator 3.8.2 起 `cc.LabelOutline` 自己没有数值，只打开文字组件里保存的描边，GREA 把两者当成同一个描边。

有明确客户端读取证据的二进制 JSON 配置可在整包输入集声明 `configJsonFrame`。目前支持 `u32le-xor16-utf8-json`。四字节小端长度按掩码低字节还原，UTF-8 正文按掩码低、高字节交替还原。声明含 `bundle`、`logicalPrefix`（如 `config/`）、可选的额外精确路径 `logicalKeys`、十六位整数 `mask`、尾字节的 `trailerHex` 及 `evidence`。每份 evidence 指明输入集中的 `path`（含根 ID）及原脚本 `sha256`。GREA 核对源代码身份、完整长度和结尾，保留 JSON 原文，并将落盘文件重新编码与原始二进制哈希比对。索引位于 `Analysis/Mappings/config.json`。

来源直接用 URL 加载的二进制配置，可先将原始字节归档到单独的输入根，再在输入集的 `remoteAssets` 中逐项声明精确 `url`、包含根 ID 的 `sourcePath`、`sha256`、`kind: "cc.BufferAsset"` 和可选 `logicalKey`。例如根 ID 为 `remote` 时，文件可声明为 `remote/guide.bin`；URL 包括实际查询参数。`configJsonFrame` 的可选 `additionalBundles: ["remote"]` 明确该根使用同一套已固定的解码证据。转换前会核对路径、唯一身份和源文件哈希；转换不联网。Creator 3 的 Unity 候选可按精确 URL 从本地副本提供原始字节，未声明的 URL 返回错误。JSON 导出、运行时绑定与游戏内使用分别验收。

Creator 3 来源 Label 子类未序列化继承字段时，按来源默认的 `overflow = NONE` 和 `enableWrapText = true` 初始化；更新文字时重新计算自然尺寸。显式裁剪等模式仍按来源值处理。验收应包含文字变长、显式模式切换与原生 Player 画面。

| Cocos | Unity 目标 | 转换方法 | 对照 |
| --- | --- | --- | --- |
| cc.Widget | RectTransform 锚点与偏移 | 按 alignFlags 和边距（absolute 或百分比）烘焙 anchorMin/anchorMax/offset。alignMode 无需映射，锚点始终生效。target 不是父节点时调整层级，使目标成为父节点 | 改变窗口比例后的贴边与拉伸 |
| cc.Layout | Horizontal/Vertical/GridLayoutGroup + ContentSizeFitter | 映射 spacing、padding、方向、startAxis；resizeMode CONTAINER 用 ContentSizeFitter，CHILDREN 用 childControlSize | 子项数量变化后的排布 |
| cc.Sprite type | Image.type | SIMPLE→Simple；SLICED→Sliced（border 写入 Sprite）；TILED→Tiled；FILLED→Filled | — |
| Sprite FILLED 参数 | Image.fillMethod / fillOrigin / fillAmount / fillClockwise | HORIZONTAL/VERTICAL/RADIAL 对应 Horizontal/Vertical/Radial360；fillStart 对应 origin；fillRange 的符号对应方向 | 0%、50%、100% 截图 |
| Sprite sizeMode（CUSTOM/TRIMMED/RAW）与 trim | sizeDelta 加 Sprite 导入 rect、pivot | 转换时算出最终显示尺寸和偏移，烘焙到 sizeDelta 和位置。需要 RAW 时用原图尺寸，需要 trim 偏移时设置 Sprite pivot | 用原图、裁切、作者尺寸互不相同的夹具；还要测运行时换图 |
| SpriteFrame、图集（plist） | TextureImporter Multiple 切图或独立图，再打 SpriteAtlas v2 | 转换器还原旋转帧并写入 rect、border、pivot；按界面或模块建图集；资源按用途命名 | 清晰度、九宫格边缘 |
| cc.Label | TextMeshProUGUI | fontSize 直接映射。lineHeight 是绝对行距，按字体度量换算成 TMP lineSpacing。overflow：NONE 用不换行 + ContentSizeFitter；CLAMP 用 Truncate/Masking；SHRINK 用 Auto Size（最大值取原字号）；RESIZE_HEIGHT 用换行 + 垂直 ContentSizeFitter | 多行、长文本、空格、数字跳动截图 |
| cc.LabelOutline（常规整包） | TMP 距离场字面和外描边 | 系统字体和 TTF 沿实际字形生成字图，按来源宽度向外扩展描边，单独绘制字面。脚本仍访问原 Label，切换字体时同步到绘制组件。位图字体保留原图集边缘 | 保存重开 Prefab，验证动态添加、改色、字体切换及关闭描边。选取相同文字与原版截图对齐，比对笔画和转角 |
| LabelShadow | TMP Underlay 材质预设 | 同一阴影样式复用材质预设 | 阴影偏移与颜色 |
| BitmapFont（.fnt） | TMP Font Asset 或 TMP Sprite Asset | 由字形图集生成，保留 advance、基线、行高 | 伤害数字等位图字对照 |
| cc.RichText | TMP 富文本 | 转换器改写标签：color、size、b、i、u 直接对应；`<img>` 用 TMP Sprite Asset 的 `<sprite name=…>`；outline 用材质 | 混排截图 |
| cc.EditBox | TMP_InputField | maxLength→characterLimit；inputMode→contentType；单行/多行→lineType；placeholder 换成 TMP 文本 | IME、长度限制、提交 |
| cc.Mask（Creator 2.4.15 整包） | uGUI Mask 配合矩形 Image、椭圆网格或带 alpha 阈值材质的 Image | 按源组件和同步 Prefab 实例分别保存身份。省略材质时核对包内引擎实现及内置材质、Effect。无法确认时在计划中列出受影响的资产及依赖方。 | 保存并重开 Prefab，以开启和关闭同一遮罩的渲染结果核对边界。矩形和图像遮罩支持原生像素读回。 |
| cc.BlockInputEvents | 全屏 Image（raycastTarget 开启、alpha 为 0） | — | 弹窗下层不可点 |
| cc.Button | Button（Selectable） | transition 映射：NONE→None，COLOR→ColorTint，SPRITE→SpriteSwap，SCALE→Animation 过渡（Pressed 缩放 Clip）或小型按压缩放组件。interactable 直接映射；自动置灰用 disabledColor 或灰度材质 | 按下、抬起、拖出、禁用状态 |
| Button clickEvents（EventHandler） | View 中 `button.onClick.AddListener` | 记录原 target、handler 和 customEventData，在 View 代码中写成显式调用和常量参数；不按节点索引或 uuid 动态分派 | 每个按钮的业务结果 |
| cc.Toggle、ToggleContainer | Toggle + ToggleGroup | allowSwitchOff 直接映射；checkMark→graphic | 切换与互斥 |
| cc.Slider、cc.ProgressBar | Slider；或 Filled Image / 不可交互的 Slider | progress、reverse、totalLength 换算为 fill 或 value | 进度条两端与中间截图 |
| cc.ScrollView | ScrollRect + Mask/RectMask2D | elastic→Elastic，inertia→inertia，brake 近似换算为 decelerationRate | 滚动、回弹、惯性录像 |
| cc.PageView | ScrollRect + 分页吸附组件 | 吸附组件是小型 Unity 组件 | 翻页录像 |
| 虚拟列表（项目脚本） | ScrollRect + `ObjectPool<T>` 复用条目 | 条目复位写在 actionOnGet/actionOnRelease 中 | 快速滚动后没有旧数据残留 |

## 动画、补间与特效

Creator 2.4 自动同步 Prefab 的 `cc.Animation` 实例沿用模板组件的剪辑身份。Unity 导入优先绑定实例自己的已转换剪辑，其次按该实例的模板组件身份查找同一来源剪辑。回读时核对默认槽、剪辑顺序及对象引用。

| Cocos | Unity 目标 | 转换方法 | 对照 |
| --- | --- | --- | --- |
| cc.Animation、AnimationClip（.anim） | AnimationClip，配 Animator 或 Animation 组件 | position 的 XY 优先写入 m_AnchoredPosition；有效 Z 与完整 XYZ 写入 m_LocalPosition；2D 节点上等于初始值的 Z 不生成曲线，无法安全表达的稀疏 Z 单列缺口。scale→m_LocalScale；angle→localEulerAnglesRaw.z（`rotation` 取反）；active→m_IsActive。sample→frameRate，首键前保持首键值，常量段用 Constant 切线。帧事件单列来源合同，回调需业务接线。 | 关键帧取样，路径和组件类型，完成回调 |
| 节点 color、opacity、width、height | Graphic 的 RGB、CanvasGroup 的 alpha、RectTransform.sizeDelta | Sprite 使用 Image 的 `m_Color`，Label 使用 TMP 的 `m_fontColor`。节点 RGB 给纹理着色，渲染 alpha 由本节点与父节点的 opacity 决定。实际宽高与 sizeDelta 的差值取自目标 RectTransform。无确定图形或尺寸目标的曲线列为缺口。 | 叠加透明度、图形着色、拉伸锚点 |
| position 关键帧的 `motionPath` | 逐帧线性关键帧 | 按 Creator 的 sampleMotionPaths 在剪辑帧网格上采样：贝塞尔链按弧长参数化，缓动越界时沿首段或末段延伸；路径段只写 x、y | 路径中点与转弯处的节点轨迹 |
| 带 Widget 或父 Layout 的节点的位置曲线 | 同上，导入时加锚点偏移 | Creator 每帧覆盖的轴不转换并留缺口：alignMode 为 ALWAYS 的 Widget 对齐轴，父 Layout 的排列轴（Grid 或开启 alignCross 时两轴）。其他轴保留曲线，导入器按转换后 RectTransform 的 anchoredPosition 与 localPosition 之差平移关键帧，回读记录该偏移 | 对齐节点与列表子项的动画录像 |
| wrapMode、speed、playOnLoad | Loop Time、Animator 状态速度或 Animation.wrapMode；Play On Awake | PingPong/Reverse 用 Animator 状态或 Animation 组件实现 | 循环边界 |
| `animation.play(name)` | `Animator.Play(stateHash)` 或 `Animation.Play(name)` | 状态名用语义名，映射记录在 Analysis | — |
| cc.tween、cc.Action（moveTo、scaleTo、fadeTo、sequence、spawn、delayTime、callFunc、repeat、repeatForever） | DOTween/PrimeTween 的 Sequence | sequence→Append，spawn→Join，delay→AppendInterval，call→AppendCallback，repeat→SetLoops，stop→Kill；用 SetLink 绑定目标生命周期。缓动名映射到插件内置 Ease（如 quadOut→OutQuad），**不搬运 Cocos easing 源码** | 时长、曲线、中途重启、完成回调 |
| Spine（sp.Skeleton） | spine-unity：UI 用 SkeletonGraphic，场景用 SkeletonAnimation | 运行时版本与数据版本一致；premultipliedAlpha 对应材质 PMA 设置；setAnimation、setMix、timeScale、完成监听使用 spine-unity 的 AnimationState API | 动作、混合、加色叠加、完成时机 |
| DragonBones（dragonBones.ArmatureDisplay） | DragonBones Unity 运行时 | 版本匹配 | 同上 |
| cc.ParticleSystem（plist） | ParticleSystem；UI 中使用时需选定 UI 粒子方案并登记 | 转换器近似映射发射率、寿命、速度、重力、颜色区间和混合模式 | 录像对照，允许的差异要记录 |
| cc.MotionStreak | TrailRenderer | — | 录像 |
| cc.Graphics | Sprite、UI 网格组件或 LineRenderer | 按用途选择，并登记 | 截图 |
| Material、.effect、内置置灰 | Unity 材质资产（`.mat`）；Creator 内置 2D 效果用 Unity 自带渲染 | sprite、graphics、label、spine、clear-stencil 用 uGUI 默认材质，不导出材质；内置置灰用 GREA 固定的 `GreaRecovery/GraySprite`；自定义效果转译为 Shader，材质写成引用它的 `.mat` | 截图 |

Creator 2.4 的命名缓动和时间贝塞尔按误差预算展开。时间控制点越界或逆序时，沿用引擎 Cardano 的根选择。混合 Vec2/Vec3 保留 XY，2D 矩阵忽略深度，3D 或未确认的节点单列状态相关的深度缺口。

Unity 动画计划可以通过现有 `--bindings` 接收 `animationBindings` 数组。每项以源剪辑 ID `clip` 和源播放根节点 ID `root` 定位，`clones` 是从运行时相对路径到同一父节点下的模板相对路径的映射。例如 `{"clip":"main:clip","root":"main:view#1","clones":{"Added":"Template"}}`。绑定文件沿用 `sourceManifestSha256`、`evidenceSha256`、`offset`、`bytes` 的来源凭据。用原代码核对实例化、改名、父节点和播放顺序后填写。模板子树用于解析组件和锚点，原路径保留在剪辑中。`animation-module.json` 的 `runtimeBindings` 逐轨列出这类映射。没有模板证据的缺失路径记为 `ANIMATION_SOURCE_PATH_UNBOUND`，同名歧义另列。无静态 Animation 所有者的资产仍可生成独立剪辑，能审阅播放根时可显式填写根节点。独立剪辑的报告记录绑定上下文，播放仍需调用方验证。

自定义 UI 绘制走常规整包导出。2.4 从 `cc.RenderComponent`、材质实例、`cc.Assembler` 和 `cc.RenderFlow` 接收源组件提交的顶点与索引。3.8 从 `cc.UIRenderer` 的材质实例和 `RenderData` 接收提交。两条路径均由 Unity Canvas 绘制，组件停用后清除对应绘制。

2.4 的 `Texture2D.initWithData/update` 和 3.8 的 `Texture2D.reset/uploadData` 接收带偏移的类型化数组，支持 RGBA8888、RGB888、A8 和 RGBA32F。3.8 支持按 mip 层上传。2.4 自定义材质按来源坐标采样解码图片和动态数据纹理。验收时可用非对称像素检查图集方向，用逐帧数据检查顶点和索引的取值。

2.4 的单 Pass GLSL ES 1.00 效果使用本机 `glslangValidator` 与 `spirv-cross` 生成 Unity Shader。导出索引记录材质 UUID、来源载荷与 Shader 资源名。依赖外部扩展、额外 Pass 或未支持渲染状态的效果在 `Analysis/Code/Creator/asset-loads.json` 的 `pendingEffectPasses24` 中记录原因。可在同一帧开关目标绘制，核对真正受影响的像素，再对比不同时刻的图像。

## 生命周期、调度与事件

| Cocos | Unity 目标 | 转换方法 | 对照 |
| --- | --- | --- | --- |
| onLoad、start、onEnable、onDisable、onDestroy、update、lateUpdate | Awake、Start、OnEnable、OnDisable、OnDestroy、Update、LateUpdate | 迁移方法体，不复刻 Cocos 的执行顺序；有依赖的顺序改为 Bootstrap 或 Presenter 中的显式调用，不使用 Script Execution Order 去模拟 executionOrder | 依赖顺序的业务结果 |
| schedule、scheduleOnce、unschedule | Coroutine 或 Awaitable（配 `destroyCancellationToken`），或补间插件的 DelayedCall | 按源版本确认节点停用和组件禁用对定时器的影响，在 OnDisable 中显式停止或保留 | 停用、暂停、切场景后的回调 |
| Promise、async/await | `async Awaitable` 方法 | 不实现微任务队列；会影响规则结果的先后顺序，在 Gameplay 中显式编排 | 规则轨迹 |
| director.loadScene、preloadScene、addPersistRootNode | SceneManager.LoadSceneAsync（allowSceneActivation）、DontDestroyOnLoad | 场景拆成 Boot 加内容场景；常驻节点放在 Boot | 切场景、返回、重进 |
| director 时间缩放与暂停 | 玩法时钟与表现时钟分开；必要时使用 Time.timeScale | 按 [跨引擎契约](跨引擎原生转换规范.md#时钟与状态) 区分时钟 | 倍速与暂停 |
| node.on(TOUCH_START/MOVE/END/CANCEL) | IPointerDown、IDrag、IPointerUp、IPointerClick 等 Handler | 核对两点差别：释放点在节点外时源发 TOUCH_CANCEL，Unity 发 OnPointerUp 但不发 OnPointerClick；冒泡与吞噬由 raycastTarget 和处理者层级决定 | 拖出、取消、连点 |
| node.emit、自定义事件 | C# event、Action，或 Presenter 的直接调用 | 不建立字符串事件总线 | — |
| systemEvent 键盘 | Input System Action | — | 真实按键 |
| cc.game EVENT_HIDE / EVENT_SHOW | OnApplicationPause / OnApplicationFocus | — | 切后台再回来 |

## 资源、存档、音频与平台

整包转换在 `Analysis/Mappings/authored-asset-slots.json` 记录已导出资源图中组件来源字段的引用。每条记录包含组件、字段路径（含数组下标）、来源资源 ID 和解析结果。显式跨包重定向遇到缺失目标或循环时保留缺口。`import_planned` 表示定位到受支持的目标文件；Inspector 引用需由 Editor 保存并回读，成品中的对象和画面需单独验证。

| Cocos | Unity 目标 | 转换方法 | 对照 |
| --- | --- | --- | --- |
| uuid、cc.resources.load、assetManager bundle | 直接序列化引用；动态资源用 YooAsset 包按资源路径或语义地址加载 | uuid 到 GUID 与路径的映射写入 Analysis；整包导出的过渡做法见下节；运行时代码最终不出现 uuid | 动态加载和失败分支 |
| cc.instantiate、node.destroy | Object.Instantiate、Destroy | — | — |
| cc.NodePool（put/get、unuse/reuse） | `ObjectPool<T>` | put 会移出父节点；在 actionOnRelease/actionOnGet 中显式处理 SetActive、父节点、监听和补间的复位 | 回收后再显示 |
| cc.sys.localStorage | 存档端口与文件存储 | 需要兼容原版存档时，由适配器保留原键和编码 | 关闭后重开 |
| cc.audioEngine、cc.AudioSource | AudioSource 池 + AudioMixer 分组 | 音乐和音效分组，音量映射到 Mixer 参数 | 开关、切后台、播放时机 |
| JSON 配置、cc.JsonAsset | UTF-8 JSON → Player强类型DTO | JSON为唯一数值制作源，运行时实际解析；SO仅维护资源引用或JSON TextAsset引用，不复制可编辑数值 | Player解析与坏配置拒绝、规则测试 |
| 物理（PhysicsManager、RigidBody、PhysicsCollider） | Rigidbody2D、Collider2D | 按 PTM_RATIO 换算单位；规则依赖的简单几何判定放在 Domain | 规则轨迹 |
| CollisionManager（非物理碰撞） | Collider2D 触发器，或 Domain 中的几何判定 | — | 命中判定 |
| wx.*、tt.* 平台 API | 平台端口 | 见原生转换规范的平台 SDK 一节 | 不可用时的提示与离线授权路径 |
| JS 数值、排序、取整 | C# 明确类型 | 见 [规则与随机](../../grea-develop/references/玩法规则与随机一致性.md) | oracle 测试 |

### 整包导出的运行时内容

资源索引保留来源包的 `logicalPath`。原生接替代码可用 `CreatorAssetIndex.FindAddress(bundle, kind, address)` 或 `LoadSprite(bundle, address)`，查找与 Unity 文件和目录的命名无关。SpriteFrame 还可在同一来源目录内按帧名查找，精确地址优先，歧义返回空。只有序列化 UUID、没有来源地址的帧仍通过 UUID 或具名图集查找。

Creator 2.4 的自定义 GLSL effect 若已确认其片元 2D 采样使用顶行 `v=0`，而原生接替绑定的是 Unity 导入纹理，可在 input-set JSON 加入 `"fragmentTextureOrigins": {"bundle:effect-uuid": "top-left"}`。键为解码清单中的 effect `sourceId`。生成器在片元 `texture2D` 和 `texture2DLod` 的采样点翻转 V，顶点数据纹理和立方体采样沿用来源坐标。过渡宿主已在绑定时适配纹理坐标，会关闭此片元补偿。同一 effect 的片元采样若使用多种原点，需要提供逐采样器的来源证据并单独处理。

生成的 Creator Sprite 图形在清空 SpriteFrame 时产生空网格，同时保留来源组件的 enabled 值。遮罩专用 Graphic 随 Creator Mask 开关，Unity 侧可用 `SetClippingEnabled` 修改。Creator 2.4 Label 省略 `_fontSize` 时将 40 写入类型化来源字段及原生面；源运行时更新无溢出的 Label 文本时重新测量尺寸。

整包导出时，来源资源管理器加载的每个资源都是 `Assets/Game/Content` 下按类型归类的原生文件，按资源路径寻址。已有原生资产的预制体、音频、动画、字体和场景不再另存来源序列化副本；配置表、效果描述和相同内容的文本、图片直接指向已有原生文件。其余数据按类型放入 `Config/Packs/<包>/`（仍被未转换代码读取的打包配置）、`Animations/MovieClip/`、`Data/<包>/`、`Text/<包>/`，文件名取来源名称。翻译后的着色器放在对应效果目录 `Shaders/<模块>/<效果>/`，按效果或材质命名，内容相同的翻译只写一份。材质写成 `Materials/<包>/…/<名称>.mat`，引用翻译后的着色器并保存来源设定的属性值，运行时实例化该材质，来源脚本读取的属性值从材质读回；Creator 内置 2D 效果不再翻译，sprite、graphics、label、spine、clear-stencil 使用 uGUI 默认材质，内置置灰使用固定的 `Shaders/Builtin/GraySprite.shader`。精灵图集是 `Atlases/<包>/…/<名称>.asset` 的原生 `CreatorNamedSpriteAtlas`，按帧名保存帧图片的 Sprite 引用；完整导入把帧图片导入为 Sprite 后按 `Assets/Game/Editor/Conversion/named-sprite-atlases.json` 保存，并记录在 `Analysis/Readback/named-sprite-atlases.json`。每帧旁保留来源帧 UUID，供仍按 UUID 请求帧的来源脚本使用。包设置、各包清单（以包名命名）和资源索引属于来源资源管理器的配置，放在 `Content/Config/ResourcePackages/`。`Assets/Game` 下出现任何 `Resources` 目录都会使导出失败。

运行时由 `CreatorContent` 加载这些内容。Editor 直接读 AssetDatabase；Player 读离线 YooAsset 包 `GameContent`，只加载被请求的资源。YooAsset 固定为官方 3.0.6 提交 `3b4cfb36cc2e81b9558ab74d65fee2cf2eac2804`，以 UPM Git 依赖写入 `Packages/manifest.json`。资源索引仍按来源包与 UUID 查找，这是代码迁移完成前的过渡；固定引用应由消费组件直接持有。

构建 Player 前，在 Editor 中执行 `Grea.CreatorAssetBuild.BuildContentForActiveTarget`（批处理用 `-executeMethod`）。它在 `Assets/Game/Editor/ResourcePackages/` 写入收集器配置，用 Scriptable Build Pipeline 构建内容包并复制到 `StreamingAssets/yoo/`；缺少内容包时 Player 构建会被拒绝。桌面 Player 在来源包启动前完成包初始化：YooAsset 3.0.6 只从逐帧调度器推进初始化，`CreatorContent` 在内置文件同步读取时直接驱动该调度器；Android、WebGL 等异步读取 StreamingAssets 的平台需要改为异步启动后再加载来源包。运行时的精灵帧和纹理直接加载完整导入生成的 Sprite 与 Texture2D（帧的九宫格边距由导入设置），和其他资源一样从内容包读取，不再向 StreamingAssets 复制原始 PNG。

## Cocos Creator 3.x 差异

- contentSize 与 anchorPoint 在 UITransform 上；opacity 在 UIOpacity 组件上；旋转使用 eulerAngles。
- 可见性由 Node.layer 加 Camera visibility 决定，映射到 Unity Layer 与 cullingMask。
- 触摸事件同样通过 Node.EventType；全局输入使用 `input.on`。
- Tween、director、resources、assetManager 的语义与 2.x 相近，转换方法沿用本表，但字段名要按 3.x 的序列化格式重新确认。
- `cc` 模块和 `cclegacy` 暴露同一个 `Color` 构造器，数值通道、克隆及常用颜色常量使用宿主值类型；`color().fromHEX` 按来源十六进制通道解析。其他 `Color` 方法以实际恢复和运行验证结果为准。
- `Enum` 支持来源枚举更新、反向名称与列表，`CCInteger` 等属性类型标记与对应的短名保持同一身份；`_decorator.type` 通过属性装饰器记录类型。
- `cc.EventTarget` 提供独立实例、监听去重、一次性回调、派发期间增删以及按事件或目标移除；目标对象销毁后的自动失效仍需单独验证。
- `cc.MeshRenderData` 和 `cc.RenderData` 目前仅声明类型及部分方法，允许来源类注册继承；构造或调用未绑定的方法会报告 `HostNotBoundError`，不表示网格渲染已经恢复。
- Creator 3.4.1 的单通道、无剔除和无深度／模板测试 UI 效果可按来源 GFX 枚举及 GLSL 转为 Unity 着色器，并保留材质的来源字段和身份；未绑定的引擎 uniform、实例化、本地变换、状态或属性覆盖等继续报告缺口。资源加载与着色器输出不代表场景图形已绑定，也不代表动态变体已恢复。
- Creator 3.4.1 的单图片 Texture2D 按来源引用解析到唯一图片；相同的缩小／放大过滤、支持的环绕方式以及无 mip／各向异性采样可用于运行时加载，采样状态不同的来源纹理保持独立。其 SpriteAtlas 按来源交替的名称和 UUID 重建帧表，并保留 JavaScript 的键排序；帧资源不全的图集保持待处理。纹理变体和场景中的最终画面仍需分别验证。
- Creator 3 的 Toggle 静态绑定读取 `_isChecked`、`_checkMark`、`_zoomScale` 等来源字段，缺省值依据对应版本的引擎；尚未映射的字段继续作为缺口保留。
- Unity 中 Toggle 依赖的来源图形若尚不可转换，该绑定以阻断状态和具体来源身份进入回读；其他绑定仍可保存核验，阻断项不计为已验证。

## 常规整包导出的原生组件

通过 `grea source convert --source-family cocos --target unity6 --offline --package` 导出时，2.x 采用 2.4 基线，3.x 采用 3.8 基线。按来源节点挂载关系查看 `Analysis/Code/Creator/native-component-usage.json` 的实例数，按 `api-families.json` 的构造、成员、实例状态判断脚本可用范围。

Prefab 和场景保存原生组件、类型化字段和同图引用。来源脚本通过类、注册名或脚本 UUID 查找已有实例，也可在运行时动态添加。自定义组件的继承、同节点查找和控件回调共用这组实例。2.4 的普通和物理多边形碰撞体在 3.8 对应同一个 `PolygonCollider2D` 类型。

自定义组件的序列化字段在同一 Prefab 内所有节点和组件创建后赋值。继承自原生组件的脚本保留来源初值，同图的组件字段和引用数组在实例化时指向当前副本。验收时可重开 Prefab 核对字段，再在 Player 中通过来源脚本改写文字或按钮状态并读取对应的 Unity 组件。

2.4 来源引擎若同时定义 `cc.SortOrder`、`cc.SortRoot` 和对应的 RenderFlow，整包导出会安装这组扩展。`Analysis/Code/creator-engine-api.json` 的 `sourceNativeAdapters` 记录来源工厂的字节身份。Unity 在排序组内按数值和来源遍历顺序绘制，并把点击送回原节点。验收需覆盖运行时改值、启停、嵌套组、遮罩内外及点击命中。

`source convert --package --native-unity-controls` 对 Creator 3.x 来源直接生成原生控件，工程不依赖来源运行时处理输入：

| 来源 | 原生组件 | 说明 |
| --- | --- | --- |
| cc.Button、cc.Toggle、cc.ToggleContainer | Button、Toggle、ToggleGroup | 缩放过渡作用于其他节点时用 `NativeScaleTarget`；同节点的 Button 并入 Toggle |
| cc.ScrollView、cc.PageView | ScrollRect；PageView 另加 `NativePageView` | 按拖动距离或速度翻页，`pageEvents` 写成 `onPageTurning` 持久调用；滚动轴由来源 `direction` 决定 |
| cc.PageViewIndicator | `NativePageIndicator` | 每页一个标记，当前页不透明，其余半透明 |
| cc.Slider、cc.ProgressBar、cc.EditBox、cc.RichText | `NativeSlider`、`NativeProgressBar`、TMP_InputField、TextMeshProUGUI | — |
| cc.Animation | Animator 与控制器 | 每个剪辑一个状态 |
| cc.MotionStreak | `NativeMotionStreak` | 画布网格拖尾；TrailRenderer 在 Overlay 画布上不可见 |
| cc.Graphics | `CreatorDrawing` | 保留线宽与颜色，路径由代码绘制；只支持斜接与平头线型 |
| cc.Camera、cc.Canvas | Camera、Canvas | 来源可见层不映射为 Unity 层，原值留在计划中 |
| Sprite 的自定义 2D Effect | `.shader` 与 `.mat` | 见下文 |

自定义 Effect 只转换标准 2D 精灵形状：顶点阶段仅放置精灵，单技术单 Pass，片元函数只用精灵纹理和材质数值。片元代码改写为 HLSL 并套上 uGUI 的模板、矩形裁剪外壳，保留来源的左上角纹理坐标、预处理条件、混合状态和材质取值。矩阵、额外纹理、`cc_time` 等引擎量会按原因记为 `CUSTOM_MATERIAL_HANDOFF`，不做近似。导入时 Unity 编译失败的着色器不会挂到图片上，记 `SPRITE_EFFECT_UNAVAILABLE`。

整包转换按 `System.register` 模块中的 `_RF.push` 脚本 ID 把自定义组件绑定到来源脚本，结果在 `component-code-bindings.json`。静态解析脚本的时限随文件大小放宽；仍然超时则以 `AST_TIMEOUT` 停止转换，不会丢下该脚本的模块继续导出。

`sp.Skeleton` 使用 GREA 标准 Spine 4.3 运行时。提供方由 `GREA_SPINE43_RUNTIME` 指定，未设置时取 GREA 仓库内的 `.private/providers/spine/Spine43`（不提交）。目录包含 spine-csharp 与 spine-unity 两个 UPM 包和 `manifest.json`：清单的 `sourceVersion` 为 4.3，`packages` 记录两个包的版本，`files` 按相对路径记录每个文件的 SHA-256。整包导出核对清单后把两个包作为内嵌包装入工程 `Packages/`，用无编辑器转换器把恢复的 3.8 骨骼升级为 4.3 JSON（`<名>.spine43.bytes`），再由 GREA 的 `.creatorspine` 导入器生成 `SkeletonDataAsset`；闭包里的 3.8 源文件与 atlas 改用 spine-unity 不会自动导入的扩展名（`.skel38.bytes`、`.json38.bytes`、`.atlas.bytes`）。3.8 JSON 来源暂不升级，回执记为升级失败。资源闭包也可独立导出。缺少提供方时，资源装载回执的 `spineProvider` 记录来源闭包数和待处理身份，固定骨骼字段会标出 `native_spine_provider_missing`。素材目录不能作为 Unity 运行时对象登记；目录中已有唯一的原生 SkeletonDataAsset 时可以直接使用。核对提供方清单和文件 SHA-256 后，用当前闭包重新生成描述文件，再在独立 Editor 进程回读 SkeletonGraphic 的引用及 Player 表。

整包资源清单中的 `spineClosureRepresentations` 可按源字节 SHA-256 关联已导出的骨骼或图集文件；覆盖统计另列匹配的输入数与原处置类型。此关联只证明来源字节与闭包输入一致，图集输出可能因页面命名而不同；原处置状态不会被改写，Unity 原生导入和动画播放仍分别验证。

资源清单中的 `runtimeCandidateRepresentations` 可将纹理、二进制资源、动画候选、Spine 骨骼字节和 Sprite 图集索引关联到来源路径与可核对的内容身份。Spine 项核对运行时描述文件指向的骨骼文件与来源哈希一致，并记录描述文件哈希；不核对图集、纹理页面、原生导入或播放。分离的动画文档与字节分片分别按 `source_document_sha256` 和 `source_payload_sha256` 关联。图集关联只比较帧名、尺寸、偏移和原始尺寸，记录未比较的纹理区域、旋转及像素；其他类型按各条记录的 `match` 说明核对。`coverage.resourceCatalog.runtimeInputEvidence` 汇总匹配的来源输入及其原处置类型。关联和计数不会改变原处置状态，也不能代替 Unity 原生导入、播放或画面对照。

Creator 2.4 的单 Pass 材质从 `_techniqueIndex` 选择 technique，再从 `_techniqueData["0"]` 读取该 technique 第一个 Pass 的宏和属性。整包导出用 `glslangValidator`、`spirv-cross` 转译来源 GLSL。普通 Sprite 的 `texture` 绑定 Unity 主纹理，浮点与向量保留来源属性名供脚本调用。验收采样效果时应向材质传入已知纹理并读回 Player 像素。使用其他顶点流、深度或模板状态的材质须单独核对导出诊断。

Creator 2.4 可用 `RenderTexture.initWithSize` 创建目标，把它赋给 `Camera.targetTexture`，再调用 `Camera.render(node)` 捕获指定子树。2.4 相机默认清除深度和模板，勾选颜色位后使用 `backgroundColor`，初值是不透明黑。运行时 `SpriteFrame` 读取该目标，可作为下一遍材质的输入或最终 Sprite 的画面。Creator 3.8 的标准颜色目标通过 `initialize`、`reset`、`resize` 管理，用 `SpriteFrame.texture` 绑定。2.4 的 `readPixels(data,x,y,w,h)` 与 3.8 的 `readPixels(x,y,w,h,buffer)` 都支持写入已有类型数组的指定视图。验收连续采样时，在下一遍开始前读取上一遍的目标，并核对最终屏幕的方向和像素。Unity 的 `Camera.onPostRender` 回调发生时，uGUI 绘制仍可能在队列中。

## 2.4 包直接运行原版脚本

认得出启动脚本时，整包导出附带兼容代码和由原版脚本翻译出的 C#，`sourceStartup.status` 为 `installed`。启动脚本可以是单独的 `index.js`，可以在分包的 `game.js` 里，也可以和引擎打在同一个文件里。开放数据域是另一个小程序，按 `app-config.json` 的 `openDataContext` 排除。

原版脚本依赖的下列行为按引擎实现，排查问题时先对照：

- 触摸：不吞事件的监听把触摸继续传给后面的节点和控件。滚动视图收得到内部节点的触摸，开始滚动时内部节点收到取消。`targetOff` 传事件名时移除该事件的全部监听。
- 骨骼：只自动播放 `defaultAnimation`。`_animationName` 是编辑器留下的记录，不会播放。缓存模式下还没有播放过的骨骼不显示。
- 相机：`cullingMask` 不含第 0 组的相机显示各自的节点分组，跟随节点移动和缩放，点击也通过该相机换算。
- 场景：`runSceneImmediate`、`runScene` 切换到保存好的 Unity 场景。前一个场景的 `onDestroy` 全部执行完，才执行下一个场景的 `onLoad`。
- 布局：脚本关闭 `cc.Layout` 后，对应的 Unity 布局组件一起停用，由脚本自己摆放节点。
- 按钮：继承 `cc.Button` 的脚本由来源代码处理触摸，直接使用的 `cc.Button` 是 Unity 按钮。

平台接口需要本地替身。换行时不会保持数字完整，“10” 可能拆在两行，发现时调整文本宽度。用 `grea workflow to-player` 出包并检查启动，`PLAYER_SOURCE_ERRORS` 给出原版脚本停下的位置；玩法仍要用步骤场景验证。

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| Cocos Creator | 来源引擎 | <https://www.cocos.com/en/creator> |
| Spine 运行时 | 骨骼动画运行时 | <https://github.com/EsotericSoftware/spine-runtimes> |
| Node.js | JavaScript 静态解析运行时 | <https://nodejs.org/> |
| YooAsset | 整包导出的运行时内容包与加载 | <https://github.com/tuyoogame/YooAsset> |
| Unity Addressables | 资源寻址与加载 | <https://docs.unity3d.com/Packages/com.unity.addressables@latest> |
| DOTween | 补间动画 | <https://dotween.demigiant.com/> |
| TextMeshPro | 文本渲染 | <https://docs.unity3d.com/Packages/com.unity.textmeshpro@latest> |
| Unity Input System | 输入系统 | <https://docs.unity3d.com/Packages/com.unity.inputsystem@latest> |

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。

## 相关文档

- [跨引擎原生转换规范](跨引擎原生转换规范.md)
- [玩法规则与随机一致性](../../grea-develop/references/玩法规则与随机一致性.md)

## 整包的成员声明与 Unity 实测

在安装根执行 `npm ci --ignore-scripts --prefix tools/cocos` 安装锁定的 TypeScript。2.x、3.x 的声明分别采用 Creator 2.4.15 的 `creator.d.ts` 和 3.8.8 的 `cc.d.ts`。可用 `GREA_CREATOR24_DECLARATIONS`、`GREA_CREATOR38_DECLARATIONS` 指定本机官方声明文件。普通整包导出会记录编译器和声明的 SHA256，缺少依赖时逐成员保留原因。

`Analysis/Code/Creator/package-members.json` 将源位置、现有绑定及官方声明关联到同一成员。相应的 `creator24-declarations.json` 或 `creator38-declarations.json` 记录 SDK 的 UTF-8 字节区间、行列、候选签名及源码上推断的接收者和结果类型。通过包内唯一别名查询的声明与源码处直接命中的声明分计。来源脚本内部的 `this` 调用单列声明位置，可变别名保留待判定。

在独立候选工程中以 `Unity -batchmode -nographics -projectPath <project> -executeMethod Grea.Editor.CreatorMemberVerification.Run` 验证。该入口自行退出。在真实节点上分别检查兄弟顺序、动态 Widget 和设计分辨率。逐成员结果保存在 `Analysis/Readback/creator24-member-verification.json` 或 `creator38-member-verification.json`，以成员路径和清单 SHA256 对齐静态报告，并记录实际程序集 SHA256。运行回执区分调用抛错、实际调用成功、Unity 状态断言通过及尚未测试。

回执的 `lookupScope` 和 `lookupState` 记录每个确定成员在当前运行时的查找结果。节点实例和已取得的 Widget 优先使用真实实例，其余静态路径沿 `cc` 命名空间或类原型逐段查属性描述符。`callable`、`data` 和 `accessor` 分别表示查到函数、数据属性和访问器。`absent` 表示已取得接收者并沿原型链查无该成员，`receiver_unavailable` 和 `dynamic_path` 保留未能取得的接收者或需要执行原代码的表达式。只有有参数和独立状态断言的调用才会更新 `csharpCallable` 与 `unityBehavior`。
