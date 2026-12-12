# Unity 界面还原与输入交互

> **用途**：规定布局与图片、拼接与列表、高频拖动与事件分发、自动化输入、弹窗与音效生命周期、文本输入和运行实例绑定。  
> **何时阅读**：还原界面或排查输入交互问题时阅读。  
> **所属技能**：`grea-develop`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 命令与工具

本页涉及的 GREA 入口如下。“说明”列摘自命令帮助、核心操作合同与工具登记（保留英文原文）；参数以 `grea commands <模块> <动作>` 或 `grea system describe-tool` 的实际输出为准。

| 入口 | 类型 | 说明 |
| --- | --- | --- |
| `grea ui analyze` | 模块命令 | 见命令帮助 |
| `grea ui inspect` | 模块命令 | 见命令帮助 |
| `grea ui repair-plan` | 模块命令 | 见命令帮助 |
| `grea ui visual-audit` | 模块命令 | 见命令帮助 |
| `grea ui visual-source-map` | 模块命令 | 见命令帮助 |
| `grea ui frame-compare` | 模块命令 | 见命令帮助 |

检查界面使用 `grea ui inspect`、`grea ui analyze` 和 `grea ui repair-plan`。几何快照、修改计划与 Editor 实际执行分开登记，操作条件见[候选采用与工程事务](../../grea/references/候选采用与工程事务.md)。

以下汇总界面恢复的实际返工，用于确定检查方向；对象、参数及规则仍须由当前游戏验证。

原注册表的逻辑窗口类型、来源 Prefab 的路径与 UUID、采用实例的内部名称分别登记。为避免重名而改过的实例名不能替代原逻辑窗口身份；核对原注册映射后按确切类型与资产建立有限映射，保留原值和来源。未知窗口仍停止，不按相似名称自动归类，也不关闭整类身份检查。

## 布局与图片

恢复并映射实际存在的组件：

- UI：Canvas 模式、缩放规则、参考分辨率、RectTransform 锚点/pivot/尺寸/偏移、父级缩放、LayoutGroup、ContentSizeFitter、滚动和遮罩。
- 场景：Transform 父链、Camera 投影、位置和缩放、SpriteRenderer 排序、active/enabled、镜像和颜色透明度。
- 图片：Sprite rect、紧密裁切/旋转打包、pivot、pixels-per-unit、border/九宫格、纹理实际尺寸和透明通道。
- 字体：原字形/字体资产、字号、描边、行距、对齐、换行和自动缩放。不要用拉伸图片掩盖字体布局错误。

不要把隐藏层全部显示，不要将主页建设场景直接当作关卡背景。背景可能由区域配置和运行状态共同选择。

实现源参数到目标平台的映射，保留坐标单位说明。必要的截图校准标为适配值，不标为原始 Camera 参数。旧 HTML/CSS 适配值只能作为历史参考，当前 Unity 的 Camera/Canvas 映射仍需回读验证。

### 布局属性所有权

对发生冲突的 RectTransform，按属性和状态明确写者：锚点/pivot、位置、宽度、高度分别由布局组件、父级适配或业务/动画控制。一个节点可以使用不同组件控制不同属性；同一属性在同一阶段只有一个权威写者，动画与布局接管时点须明确。沿真实父链和刷新顺序核对生成值、LayoutGroup/ContentSizeFitter、项目约束组件及直接坐标写入，不能凭组件存在就认定冲突。

先查是谁在打开、绑定数据、图片就绪、滚动或尺寸变化时覆盖属性，再修权威源或控制关系。保留原版适配、九宫格、滚动和动画依赖；禁止无差别删除布局组件，或仅逐控件挪位置遮盖共因。重复问题先修共有布局/样式的来源，再回归实际受影响页面，生成与旧入口按[唯一生成源](Unity代码分层与生成契约.md#唯一生成源与退役)收口。

由子入口决定父容器是否显示时，使用业务资格与子节点自身的显示意图；不能依赖该父容器影响的最终层级可见性，否则空容器隐藏后第一个入口无法再次出现。动态重挂载同时核对 OnDisable/OnEnable 是否清除了点击、领奖或引导绑定；必要时先确定父容器状态，再迁移子节点。覆盖全部入口消失、首个入口出现、最后入口消失后再次出现，以及上述状态的冷恢复，不能只验已有多个入口的后期存档。

项目按标题、正文、数字、按钮等原版角色维护自己的样式与复合组件，具体边界见[项目样式与视觉组件](Unity通用组件与Prefab.md#项目样式与视觉组件)。涉及底框、描边或状态图层缺失时同时核 Sprite/材质/排序/裁切与实际绑定，不能以文本存在或功能测试通过关闭视觉问题。先用代表性静态弹窗、滚动网格、动态任务列表验证共因，再按本次批准范围推广；这三类只是检查策略，不强制所有游戏建立同名页面。

同页/状态/视口、来源版本差异和缺陷状态统一按[画面对照](../../grea/references/测试验收与结果交付.md#开发与ui对照)记录，不在本页另建一份验收表。

### 映射中容易遗漏的细节

- 同名数值先核来源语义、读取接口和刷新事件，例如长期成长等级、局内技能等级与物品星级可能同时存在。静态初始化读到一个合法数字，不等于绑定了正确状态；沿原 getter、初始化与变化通知接线，分别观察权威运行快照和实际文字/品质图。覆盖真实操作后的更新及新会话恢复初值，不能用界面文字本身作为业务已生效的唯一预期。
- 静态 Prefab 坐标不等于最终画面。动态挂载父节点、屏幕比例分支、运行时换图、滚动内容高度和布局重算应一起追踪。明显屏外的静态投影先记录缺失的运行调整，不靠裁掉溢出或逐控件偏移冒充恢复完成。
- 来源可能把各颜色按钮保留为屏外模板，由控件工厂实例化到实际按钮容器。恢复时沿创建代码和引导目标核对运行时父节点，保留模板并在原容器生成选中实例；只激活模板不能证明按钮已接通。列表模板也可能依赖运行时赋予的宽度。除文字、active 和业务状态外，原生布局重算后须检查实际实例的四角、非零尺寸和视口边界，再在完整 Player 流程中核对画面、射线及正常按下/松开。
- Simple Sprite 按 rect/PPU，Sliced Sprite 按 renderer size 与 border 处理。九宫切片的目标边宽由 border/PPU、父级变换和 Camera 投影决定；两半镜像先各自切片再合成，不能整图拉伸。改变容器尺寸时检查角部与边宽，暴露错误的缩放责任。 同时核对图片语义：封面/卡面不能仅因挂在可点节点上就作为可拉伸按钮底图。采用已有按钮素材时保留其切片边界，同步修复动态模板及制作入口，并在实际长行中核看；这不自动证明整页与来源一致。
- 运行时生成 Sprite 可能使用不同于静态资源的 PPU/pivot；静态 m_Sprite 为空不证明缺图。沿创建/赋值代码恢复参数。
- 换图时保留源尺寸模式：使用图片原尺寸与保留作者自定义尺寸是不同契约，连同帧原尺寸、裁切尺寸及节点锚点核对。不要统一缩小图标；空图片在源引擎中若透明，不能映射成 Unity 默认白块。
- 文字宽度异常先查前后空格、换行、富文本和溢出模式，再决定测量/布局方式。保留源语义需要的空格，不能对所有文本统一 trim 或统一禁用换行。测量结果关联原文本与节点，最终到实际页面复核。
- 跨引擎恢复 Label 时，分别还原内容自适应、固定框换行与框内缩字；源节点的作者宽度和 wrap 字段不能单独决定目标布局。按源 overflow、实际动态文本、字号、行高和描边测量，保留锚点与相邻控件的原几何，避免凭经验加宽或减小字号。原生 Prefab 测试须建立有效 Canvas 并完成文字初始化，核实际字形、行数与相邻控件是否重叠，再对动态长标题的打开、刷新和冷启动画面复核。涉及运行时销毁、逐帧布局或动画的重复刷新在 PlayMode 中等待实际帧验证，不通过吞异常或改业务代码迎合 EditMode。
- 动态姓名等文本的截断先恢复源函数及其计量单位，用原函数核对中英文混排和 UTF-16 代理对等边界。目标服务产生原版未覆盖的长身份时，在原内容框内适配展示，保留原字号、按钮几何和完整复制值；显示省略不得截断持久身份或剪贴板业务值。
- 进度条区分水平、垂直与填充模式，核对总长度、方向、锚点及实际进度，不能默认映射为径向填充；一种模式通过不覆盖其他模式。
- 曲面文字使用字形 advance、bearing、基线、边界、TMP 字号与自动缩放，以及完整父变换链。图片透明 padding 不算字距；曲线位移和切线斜率使用同一坐标单位，不用几个视觉缩放常量补偿缺失的单位转换。
- 原始网格的逐顶点颜色需要插值。放射光等网格不能把每个三角形填成第一个顶点的颜色；同时恢复混合、遮罩与排序。独立展示页的正确效果仍需在真实父节点、比例和生命周期下接入验证。
- 复用选中／未选中图层的页签时，Selectable.targetGraphic 随可见图层切换；不能继续引用已隐藏、depth 无效或被裁剪的 Graphic。保留原布局组件拥有的宽度和间距；把另一容器的零宽文本模板迁入列表时，恢复该模板所需的父级宽度控制，不能凭文本值已写入就签显示正确。

## 资源与界面

- 找到相似 PNG 不等于找到正确界面。主页用户栏、资料编辑页和资料展示页是不同对象；先确认根、加载方法和运行分支，再沿完整引用链导出。
- 服务端辅助 RPC、通用能力字段或同类页面存在按钮，不证明当前原版场景也应有该入口。先核原点击处理、场景/棋盘类型限制及普通操作的自动效果；不能把自动收取解锁改成新按钮，或将主场景付费控件移植到独立玩法。
- 动画曲线可能保留原包已不存在的相对目标。只有精确来源节点、clip 与轨道的缺失在原始图、原 Prefab 和采用实例中一致时，才能记录为原有无效轨道；不添假节点，不忽略其他缺失，真实目标仍逐属性核姿态。
- 静态起帧/末帧也须走目标包支持的动画路径。Editor 能直接采样不证明独立 Player 可用；核实际采样对象的 Animator 和运行时输出，优先共用已验证播放器。重复刷新复用同 clip 的缓存，采样与播放互斥，停用/销毁释放图和私有 clip；在实际目标包检查姿态及错误日志。
- RectTransform 的 localPosition 为零仍可能有 anchoredPosition。只取局部位置会使字体集中或偏移；必须处理锚点、pivot、父变换和运行布局。
- 导出按钮内部绿色底图会遗漏外层金框；检查完整父节点。同一页面的不同条目可能使用不同奖励分支，不能把所有道具排成自拟的一行。
- 多层艺术字不能用同字体的单层文字代替；逐层核对材质颜色、描边、排序、父级锚点和曲面变形。重复出现的标题偏移应回到公共映射修复，再对受影响宿主和状态做回归；结果绑定当前构建与输入，收口边界见[失效、复用与收口](../../grea/references/测试验收与结果交付.md#失效复用与收口)。


## 图片拼接、坐标与列表（后续返工补充）

- 多页正中央出现细黑线时，检查镜像半图和九宫格的共享边界是否落在小数像素。分别取整位置与宽度可能留下半透明采样缝；在最终栅格阶段统一量化共享边界，由边界之差得到尺寸。保留原始世界几何，检查不同设备像素比和缩放，不能用覆盖一条色线掩盖根因。
- 换成灰色、锁定或选中态图片时，连同新 Sprite 的 rect、border、PPU、pivot 一起切换。仅替换 PNG 而沿用旧切片参数，会使边框消失或中心切片尺寸无效；不要人为画边框替代原始切片。
- 场景粒子错位先列清“世界坐标 → Camera/RenderTexture → 裁剪区 → RectTransform → 屏幕像素”的转换链。检查裁剪原点、背景缩放方式、父级 Transform 和 CanvasScaler/AspectRatioFitter；不要先移动发射器去补偿画布被压缩。
- 弹窗内容复用不等于能复用全屏宿主。检查Canvas/RectTransform 的 anchor、offset、pivot、布局重算和居中规则；原版画面居中的内容放入全屏 Canvas 容器后，可能贴到顶部。修正后重拍实际宿主里的截图。
- 恢复原版条件分支时，按当前已解锁的真实配置覆盖最小合法值、阈值两侧与最大值；代表性短列表不能代替长列表、多产物或其他布局分支完成。
- 各分支保留源 Prefab 和原节点的滚动、标签、布局与命中语义，并在目标 Player 用正常输入验证；缺源分支记录待核，不用截断数量或统一模板替代。
- 列表“只有两个场景”分开查：配置总数、实际生成节点数、过滤条件、可滚动高度和遮挡层。恢复有证据的条目；未恢复完整目录时明确数量边界，不用复制占位项制造完整性。
- 滚轮可用不代表触摸或鼠标拖动可用。核对 InputSystem/EventSystem、手势捕获、拖动阈值、ScrollRect 和拖动后误点击；异步图片加载完成后再定位列表，锁定项仍应可随列表滚动。当前区域的初始定位、标题和底栏固定也要验证。
- 虚拟列表改动或有跳页空白反馈时，分开检查逐页滚动、大步长事件、首尾边界、条目回收与关闭重开；记录实际输入幅度。仅回收夹具通过不能关闭另一种输入触发的空白，也不要仅凭相同画面认定同一根因。



## 高频拖动与UI事件分发

- 先分清输入排队延迟与渲染帧耗时。每帧只处理一个移动样本可能落后于高频鼠标；对“当前位置决定结果”的拖动可合并连续move，保留down/up/cancel及多指身份。轨迹绘制、速度积分、手势识别需要中间样本时，不套用丢弃策略。
- 原版若仅在按下时检查起拖区域，捕获后的移动不得继续被起拖边界截断。验证跨区域、窗口外抬起、失焦、切关、快速反向与重复手势；只有拿到手势的对象消费拖动。
- UI框架必须看到正确的按下位置与释放边沿。为逐帧采样框架保留边沿时，模型可用最新位置，UI首帧仍用原按下位置，防止拖到按钮上被误判为从按钮开始点击。不把手动调用onClick当真实按压、gear动画或音效验收。
- 旋转核对源坐标单位、起始姿态、局部/世界轴、四元数乘法顺序、归一化、自动旋转的暂停与恢复。没有原证据时，不加惯性/插值或改灵敏度掩盖事件积压。

## 自动化输入与跨帧验收

- 桌面自动化（CUA等）可能把按下与松开压进同一帧，拖拽退化为点击。先确认是工具时序问题还是产品缺陷，不在正式代码中为工具加常驻补丁，也不因工具限制长期卡住关键路径。
- 拖拽、长按、多点等跨帧手势的回归可用 Input System 的 `InputTestFixture` 等 PlayMode 测试按帧模拟按下→移动→松开；这是合成层结果，不替代项目已明确的输入路径。正式包同样跑一遍快速拖拽和掉帧场景，防止只在 QA 路径修好。
- 确需且已获授权的验收输入适配只读取真实窗口事件、交给已有公开 UI 模块，放 Editor/Development 程序集并受编译开关与显式环境变量双重保护；退出 Play/进程后恢复，Player 默认不启用，结果与标准输入分开记录。
- 输入路径的选择、证据分层和测试数据按[运行验收](../../grea/references/测试验收与结果交付.md#运行验收)。真人几秒能完成且项目允许的步骤，可以请人执行并记为手动结果，不必耗费数小时绕路。
- 拖动滚动列表后，区分控件仍在惯性移动、目标已越出裁切区，以及业务回调未进入。仅等待页面状态不变不能证明滚动稳定。虚拟拖动可在释放前以重复末端点保留一次真实的静止按住阶段，再按实际位置和射线命中继续；不直接写滚动值或关闭正式惯性来迁就测试。已选中的不可重复点击页签可用真实选中状态和内容核验，无需追加无效点击。
- 自动化同时核验步骤、权威结果和目标运行日志。Unity 的 Error、Assert、Exception 须使当前批次失败，保留首条原消息、堆栈、失败画面及已提交前缀；最后一次迭代完成时产生的错误也须检查。普通日志、警告和正常业务拒绝分别记录。原步骤成功但日志尚有错误的结果保留缺口，修复后从真实剩余状态或正常新获得的对象复验，不重发已提交奖励。

## 弹窗、提示与音效生命周期

- 原UI包优先于重建组件。FairyGUI等系统除了pivot数值，还需保留pivotAsAnchor等语义；缩放动画后检查最终位置及关闭重入。
- 通用按钮声音应走真实事件入口并遵循设置；暂停局内音源不能误停同一操作的UI声音。资源存在、AudioSource.isPlaying、可听见与原版混音一致是不同证据。
- 音频开关验收使用原本会发声的业务动作，先核原控件是否绑定声音；不能因按钮安静而给原版无声控件补声。短音效须在播放期间采样，点击步骤返回后的瞬时零值不能证明静音。分别保留音源和混音输出的开启正例、关闭反例及独立冷启动；观察开关只读，不启动播放或修改偏好，实际听音与数字采样分开声明。
- Toast的到期清理不能只依赖会被切关统一取消的协程。给临时UI明确的宿主、时钟、销毁规则，检查显示→自动消失、暂停、重进和切关无残留。

## 点击无响应先分辨入口与资源状态

沿“系统输入→EventSystem/射线→遮挡与interactable→监听绑定→业务资格→下一页面”定位第一处中断。零体力、计时到期、未解锁、空次数与被遮罩挡住不能混为一个点击故障；先读当前普通存档及相关原配置。临时直调回调只能隔离原因，不能替代修复真实按钮。

原版uGUI控件采用后，若曾统一关闭装饰Graphic的射线，须为每个真实按钮重新核对原命中图像、Button绑定及父子事件路由。只恢复来源明确的命中图像，不全树开启射线或绕过遮罩；新建与已存在的绑定分支都必须处理。保存后重新打开原Prefab，在真实Canvas、GraphicRaycaster和裁剪状态下检查首个命中及实际处理器，再由目标Player完成正常点击。interactable为真、目标可见或直接调用onClick均不能证明按钮可点击。

动态克隆的控件还须核对其 Graphic 实际注册到哪个启用的 Canvas。原图片自带子 Canvas 时，面板根 GraphicRaycaster 不会枚举另一个 Canvas 的图形；仅关闭子 Canvas 的 overrideSorting 不会合并注册范围。先回读源组件及父链，再按实际交互职责补接该 Canvas 的 Raycaster，核对有效排序与正常遮罩；关闭态、打开态、奖励格内图标可能分别属于不同的 Canvas 或 Button 宿主，应在同一完整流程中逐一走到。只读探针按实际命中图形及父子事件路由定位，不以奖励格根节点上没有 Button 判定宝石等子图标不可点击。

Metal／RenderTexture 原生预览能证明像素和组件状态；它不自动拥有运行中的 EventSystem 输入上下文。首次绘制前的 depth=-1 与未运行输入上下文时的空射线分别记录，不能把其误判为 Player 故障，也不能改名为输入通过。修复应回到同一目标 Player 的正常入口、点击、结果及重入／冷启动闭环，保留先前失败；原生结构检查与实际输入分别给出结论。

录屏状态的手工视觉快照不能替代正式目录的资源接线检查。打包前从实际运行配置遍历奖励、货币及包装展开后的物品，核对各自使用的真实视觉查询入口；钱包单独引用某图标，不代表背包或奖励页的物品表也有该项。将缺失引用在首次发货前明确拒绝，再由同一 Player 验证真实入口和实际奖励，不从已发货但界面失败的测试档续出通过结论。

原生预览创建的临时 Mesh、材质或 RenderTexture 应随预览释放，区分 Editor 与 Player 生命周期；只释放本次创建的非持久对象，保全导入资产及共享资源。原生进程退出成功仍须核错误日志，不能把 Editor 中错误使用运行时销毁接口的报错当成干净验证。

- 只读 UI 投影从实际 `Canvas.rootCanvas` 取得渲染模式和 `worldCamera`；嵌套排序 Canvas 自身的相机可能为空，不能据此按 Overlay 投影世界坐标。面积型关闭区域的中心若被内容覆盖，可在同一原绑定关闭区域与实际视口的可见交集中选点，逐点核 `RectangleContainsScreenPoint` 和真实 EventSystem 最上层命中。保留实际坐标、视口与拦截结果；不可强制命中通过、借用未绑定关闭的遮罩或直调关闭回调。移动目标仍遵守下文输入坐标边界，不把无效投影钳制到其他目标。
- 将输入命中、业务接受、业务拒绝、预约/占用和最终提交记录为不同状态。按压或命中不等于已接受，动画/提示也不等于事务成功；被拒绝、等待、被其他操作预约、已提交分别按各自的原行为呈现。验证快速重复输入、并发操作、取消、晚到回调和返回后重进，确保预约只由其所有者释放，失败/取消不会伪装成成功或遗留阻塞。
- 点击消费超时或返回 partial 时，核对回调是否已进入、观察帧是否停更及业务是否晚到完成。回调内重复解析大表、构造全量配置或同步加载资源会阻塞主线程，不能据此认定按钮未绑定，也不能重发点击或放宽回执来掩盖卡顿。把可复用的解析/校验移到资源初始化，按钮回调只创建本次可变状态；共享配置与本局状态仍隔离。修复后用新构建和新测试身份重走原输入路径，分别核初次进入、暂停恢复、退出和重进，保留首次失败。
- 检查跨关/重进是否重置按钮可用性；资源权益、倒计时、开关状态和按钮交互分开建模。到期后的行为依据原版或用户明确的离线策略，不能默认永久禁用，也不能自发免费续期。
- 活动入口与购买后关窗须逐项恢复原可用、售完、领完和时钟谓词，分别核对中间态、终态及冷恢复；通用解锁或就绪字段不足以证明原入口仍有效。已付费但未履约的恢复义务单独保留，关闭已完成报价的呈现不得丢失应发奖励，也不得顺带创建下一期。
- 旧档缺少恢复时间时显式迁移并保留不确定性；文件修改时间仅是兼容估算，不能当精确耗尽时刻或服务器时间。存档副本与真实用户档分别验证，禁止靠清档让入口恢复。
- 导航按钮同时检查监听、目标页面、按压/选中/回切状态。选中底座坐标须经过共同父空间转换；布局尚未结算时不能把初始化坐标误报为稳定位置。暂不可用服务显示明确状态，不把空白或禁用按钮当成功接通。

## 文本输入与保存

文本输入组件还需恢复文本/背景引用、可见状态、长度限制、变化与结束编辑事件的参数，以及原保存回调。先激活并观察焦点，再输入和提交，回读结果及重开状态。分别记录键入、输入法组合或粘贴实际覆盖了哪一种；粘贴中文通过不等于输入法已验收，立即输入丢失也不能直接归因于输入法。

获准的 Mac Player QA 可选择性启用 uGUI `InputField.ProcessEvent` 适配器。它是逐键调原字段事件处理的测试输入，不是 Input System `Keyboard`、macOS 键盘或输入法。先用普通虚拟指针点击输入框，再只读观察并绑定当前选中字段的完整 EntityId；再发送限额内的 `text`、`select-all` 或 `backspace` 动作。Unity 6000.6+ EntityId 使用非零16位小写hex；旧版本无法提供完整身份时须阻断。适配器拒绝密码、只读、失活、不可交互、未选中或失焦字段，不读取/回显已有字段正文，不读剪贴板，不支持 IME/粘贴，也不保证字符被字段接受。它只在显式 `legacyUiText=true` 与 config contract `/2` 成对启用，默认 contract `/1` 仍是指针专用；场景动作 `ugui-edit` 必须由 adapter 的显式方法处理，缺少方法就失败，不降级为 click。取消或未知部分执行不得自动重发。

## 按住反馈、焦点与声音

- 用户要求“按下放大、松开提交”时，down 只捕获对象并开始反馈；up 在同一有效目标、UI 未遮挡且业务允许时提交一次。移出、失焦、目标失效、切关或弹窗出现时取消。只接 onClick 或按下直接提交不满足该手感；旧视图销毁前立即关闭碰撞/射线资格。
- 自动化窗口 Raise、指针悬停和应用获得焦点不是同一件事。先读 `Application.isFocused`、输入边沿和截图；必要时经允许的系统 UI 激活已运行 App，再测试。不能为自动化绕过生产失焦门禁，也不能把仅设置后台运行当作点击修复。
- 频繁派发音效先检查触发事件、加载/解码时机、音源数量与叠音。预加载短音效并复用播放器，按用户/原版依据选择声音；不同业务动作各绑定正确事件。真实听音与 AudioSource/日志证据分别记录。
- 按钮正常/按下/禁用状态均检查透明边缘；文字和数量使用同一字体体系及基线。授权换皮的素材流程见 [素材生成与切分流程](换皮美术与主题资源.md)。

## 复合物件的选取与继续捕获

连接部位不好拖动时，分开检查“未选中”“选中了被锁对象”“已捕获但受物理阻挡”，不要先扩大命中框或加插值。核对原射线深度、输入层与物理层、父级处理器、固定导向件向可动物件转交，以及遮挡优先级；物件列表中第一个重叠项不一定是原选取结果。

原版若支持按下未命中/被拒绝后，按住移动继续选取，应恢复该生命周期；新捕获从当前指针建立偏移，避免跳动，并按原规则限制同次手势重复拒绝反馈。若原版只允许按下捕获，则不引入滑入选取。验证空白滑入、连接处起拖、相邻对象、UI覆盖、失焦与释放，不以业务回调直调替代真实输入。

## Unity 原工程恢复的显示检查

- 对象 active、Renderer 存在和 Sprite 有名字/几何都不代表可画。实际检查 `sprite.texture`、图集绑定、UV、网格、相机可见范围及最终截图。同名候选须结合对象身份、图集与引用确认，不能批量按名称盲换。
- uGUI 动态网格可能不维护三维 `Mesh.bounds`；空 bounds 不能单独判不可见。观察器从实际顶点及完整 Transform 链计算屏幕范围，按根 Canvas 的渲染模式选择相机，并与目标 Player 截图交叉核对。若只是观察器错误，不改资源尺寸、动画或材质迎合断言。
- 含透明图集的像素核对同时读取 RGB 与 alpha。先核实际 Graphic 的 Sprite/override、UV、材质和 GPU 读回，再判断是素材、导入还是合成问题；仅看 RGB 看不到图形不等于图集缺图。原逻辑尺寸缺失时保留未知，不能以猜测尺寸覆盖来源元数据。
- 保留原层次职责，不能把整个场景放进 Dialog 排序层。TMP/Spine 的 stencil 和遮罩控制脚本缺失时恢复写入/测试链；临时关闭遮罩只能定位问题，不能当最终一致性方案。
- Prefab 序列化任务 ID 与配置/动画逐项映射，不按列表顺序或中文含义猜对象。恢复存档后的建筑末态应有原状态/动画依据，并实际截图核验。

## 运行实例与安全绑定

### 应用内虚拟指针与用户桌面并行

仅本次明确授权且显式启用的自有测试实例可接通应用内虚拟输入，普通分发默认关闭。固定后端与入口按[候选采用与工程事务](../../grea/references/候选采用与工程事务.md)核验；尚未交付的后端保持未就绪，不复制私有替代器或用系统鼠标填补。

独立虚拟设备必须经过目标的真实InputAction、EventSystem射线及按下/拖动/松开/滚动生命周期。核当前Input System包版本、UIInputModule设备绑定、玩法读取Mouse.current或Action的路径、屏幕/视口坐标及窗口缩放；只画光标或直接调用Button.onClick、玩法方法、领奖接口均不构成输入通过。不把项目页面名、固定UUID或业务动作写入通用工具。

文本编辑是与虚拟指针分开的显式适配路径：默认 `/1` 配置和现有指针动作保持不变；只有 QA 配置显式 `legacyUiText=true` 才使用 contract `/2`，且宿主必须将指针 companion 与其 `InputField.ProcessEvent` helper 成对采用。`ugui-edit` 场景步骤只接受明确的可见输入框 target 和闭合的动作列表，运行时只调用 `adapter.ugui_edit`，不以 click 或业务回调代替。指针先正常点击并聚焦字段，使用只读观察确认当前选中 `InputField` 的完整 EntityId，再将16位小写hex身份写入请求；处理时仍逐事件重查焦点、选中和字段资格。仅支持 Mac Player、Unicode非代理BMP字符、select-all 与 backspace；不是虚拟 Keyboard，也不包含 OS 键盘、剪贴板或 IME。每字符处理数和请求文本SHA只用于请求关联，不表示字符接受、页面提交或业务成功；须继续用只读显示/结果观察和完整业务出口验收。部分取消保留已处理范围，不自动重放。

用只读场景投影定位移动目标时，同时核投影视口与输入合同的边界：当前虚拟指针接受 `0..width-1`、`0..height-1`，而投影可落在半开视口最外侧的小数像素内。此时等待目标进入有效坐标并重新读取，不能钳制到另一点、放宽合同或把未派发输入当已消费。等待仍受原步骤期限约束；有限数、实例/尺寸身份和最上层射线命中检查保持。

窗口生命周期与虚拟输入分开核授权。用户明确要求打开App时，可正常启动窗口；不能把运行时“不抢焦/不移动系统鼠标”自行扩大为“启动前必须证明窗口绝不激活”，再以此阻塞已授权的窗口化验收。记录首次打开可能激活，后续虚拟输入不靠反复激活/raise或系统鼠标完成。只有用户明确要求启动也不能激活时，才将严格prelaunch nonactivation作为该模式门槛；未经证明就报告该模式不支持，不外推为所有测试路线受阻。

虚拟模式不允许系统光标warp、全局输入、AX激活/raise、焦点切换或HardwareCursor回退；用户在其他App的正常鼠标/焦点变化不是虚拟坐标来源，也不应触发退出。目标失焦时能否继续运行、处理输入与捕帧分别实测，不通过抢焦点凑成功。需要测试专用后台设置或companion时按固定版本可撤销采用，不改正式产品策略来迎合测试。

保留用户主动接管目标测试App的停止策略；不能把主动接管与普通失焦混同。停止、超时、断开、取消拖动均须释放本虚拟设备的按键/接触状态，不动用户物理设备。错进程/实例、旧序号、过期指令与未知设备拒绝；可能已部分执行时先保全实际消费回执，不自动重发或退回原生输入。

应用内虚拟输入与旧native输入分别出结论。用户自然操作其他应用期间，须有目标click/drag/scroll处理回执及可比状态/帧，才能签桌面并行通过；缺少自然样本保留待验，不自动操控无关App伪造。分层记录见[虚拟输入与原生输入分层](../../grea/references/测试验收与结果交付.md#虚拟输入与原生输入分层)。

### Mac App 无窗口后台验收

用户指定后台运行、即将锁屏或要求桌面留给自己时，采用获准的独立测试构建，直接从其已验证的 `.app/Contents/MacOS/` 可执行文件启动。QA 构建可使用 `LSBackgroundOnly` 并启用 `Application.runInBackground`，将日志、测试存档和虚拟输入通道绑定到本次自有实例。Unity 运行参数可用 `-batchmode -force-metal -logFile <本次日志>`，实测核对图形设备为 Metal。运行、采样和退出全程不激活窗口、不移动系统指针，也不操作锁屏界面。锁屏后游戏能否运行取决于系统仍处于唤醒状态。锁屏与系统睡眠分别记录。

脚本里用 `grea.development.play_probe.PlayerSession(<.app>, <探针目录>, viewport=(750, 1334), home=<本次用户目录>, env={...})` 启动这样的 Player：它拒绝未打包为 `LSBackgroundOnly` 的应用，并核对批处理、Metal 与视口。给了 `home` 时以 `CFFIXED_USER_HOME` 指向该目录，`persistentDataPath` 和 Unity 自身的缓存（资源系统足迹、统计缓存）都落在其中，不在 `persistentDataPath` 内即拒绝运行；并行运行与用户自己的 Player 因此互不共享目录。游戏自有的存档目录覆盖用 `env` 传入。

Player 侧探针由 `GreaDevelopmentPlayProbe.cs` 改编而来时，须与 `play_probe.RUNTIME_SOURCES` 列出的源文件同程序集编译。其中 `GreaDevelopmentLegacyUiText.cs` 是文本输入适配器，探针按类型名反射绑定它；缺少该文件仍能编译，但文本命令会失败并说明缺件。

#### 按清单运行存档功能套件

项目已有按环境变量读取场景的进程内驱动时，用 `grea qa progression-suite --manifest <suite.json> --out <新目录>` 运行。采用 [套件清单 schema](../assets/qa-progression-suite.schema.json)，固定 `schemaVersion: 1` 和 `contract: "grea-qa-progression-suite/1"`。准备 `LSBackgroundOnly=true` 的专用 `.app`、本地服务器和 profile。场景、profile、应用及现成种子用绝对路径。服务器命令为参数数组，可在参数中引用 `{profile}`、`{data}`、`{run}` 和 `{scenario}`。

- `runner.server` 等待服务器日志中以 `readyPrefix` 开头的完整行，将行尾 JSON 写入 Player 的 `readyEnv`。省略前缀时，从 `readyEnv` 去掉末尾 `_JSON` 再加一个空格。就绪时间默认 30 秒。
- `runner.player.scenarioEnv` 接收场景绝对路径，`runner.env` 覆盖继承的环境，用例级 `env` 再覆盖 `runner.env`（主场景与冷读共用），用于多账号等身份切换。Player 的 `CFFIXED_USER_HOME` 指向本次私有目录。默认使用批处理、Metal 和 750 × 1334，`args` 可指定项目参数。自定义 `-logFile` 时绑定 `{run}/player.log`。Player 超时默认 180 秒，个别长流程用例（如整局战斗）用用例级 `timeoutSeconds` 放宽，主场景与冷读共用，不改全局快速失败。用 `failFastPatterns` 声明项目记录的终止行子串，匹配后立即失败。用 `diagnosticPatterns` 声明项目驱动的失败原因行子串，失败用例的阻塞行优先取日志中最早匹配的 8 行，未匹配时回退到通用错误关键字和日志尾部。服务器提前退出也会立即结束本场景。默认只尝试一次，`runner.retries: 1` 增加一次从原种子开始的尝试。
- `runner.gateway` 是相对单次运行目录的 JSONL 路径。`expect` 的 `cmd`、`ret` 匹配 `event=result`，每条匹配结果至少有一个同消息号的 `event=send`。`count` 指定该组合的精确结果次数，省略时至少一次。
- `runner.snapshot` 对 `server-data` 内的 SQLite 执行只读 `query`，从每行首个包含 `jsonColumnKey` 的 JSON 列提取快照。每个 profile 目录可声明一个 `role: "bootstrap"`、`seed: "fresh"` 的建角用例。用 `snapshot.rolePath`（默认 `role`）确认角色已写入，允许建角 Player 退出非零或超时：只要结束后的存档已有角色即判为通过，并在 `playerOutcome` 记录原结果。该 profile 的其他 `fresh` 用例复制建角存档。没有建角用例时，`fresh` 从空目录开始。`case:<id>` 复制通过全部检查的上游主场景存档，也可指定现成的绝对存档目录。种子复制排除锁和网关、请求日志。
- `ledger` 接受点号路径和列表过滤，例如 `role.level`、`items[ItemID=17].count`。多账户快照用开头的 `[Key=Value]` 选定唯一记录。`equals` 匹配写后值，`delta` 匹配后减前；`missingAs` 可显式给缺失字段赋比较值。主场景通过后，`cold.scenario` 在写后存档的副本上启动新进程。可给冷读单独配置 `expect`。`cold.ledgerUnchanged: true` 检查账本路径，未声明路径时比较完整快照。
- 依赖当前时间的服务器配置（活动档期、限时机会）写成 profile 模板：`profiles` 的值写 `{"template": "<绝对目录>"}`。每次运行前，按该用例的启动时刻把目录复制到本次运行的证据目录，JSON 字符串中的 `{{now}}`、`{{now+N}}`、`{{now-N}}` 换成 UTC 秒。整串是令牌时写为整数，否则作文本替换。`|secondOfDayUtc` 取当日秒数，`|weekdayUtc` 取星期（周日为 0）。非 JSON 文件原样复制，主场景与冷读共用同一份渲染结果。
- 种子带时效时（例如建档后 30 分钟内有效的机会），给下游设 `seedMaxAgeSeconds`。上游存档就绪后，这类用例优先调度。开始时若存档已超龄，在同一名额内重跑上游主场景（含其检查，不含冷读），生成新种子后再执行，结果记录在 `seedRefresh`。上游的种子不可用或重跑失败时记为 `blocked`。结果中的 `finishedAt` 记录完成时刻，基线缺失该字段时取存档目录的修改时间。
- 种子要靠多账号或服务器命令制作（例如好友、当日礼物）时，给 `role: bootstrap` 且 `seed: fresh` 的用例加 `prepare.command`。Player 启动前先在用例目录执行该命令，占位符 `{data}` 是命令必须新建的存档目录，`{profile}` 是本次渲染的配置，`{run}` 是用例目录，输出写入 `prepare.log`。命令退出非 0、超时（`timeoutSeconds` 默认 300）或没有建出 `{data}` 时，引导用例记为 `error`，下游 `blocked`。下游配 `seedMaxAgeSeconds` 时，重建种子会连同 `prepare` 一起重跑。
- 某些用例要读独立表（公会、房间等）时，给用例加 `snapshot`，只写需要替换的字段（通常是 `query`，也可以是 `jsonColumnKey`、`rolePath` 或 `sqlite`），其余沿用 `runner.snapshot`。主场景、冷读和种子重建都使用这份合并后的配置，各用例的查询互不影响，多个系统可以共用一份清单。
- 主机共享名额默认上限 6。首个名额固定可用，其余在 1 分钟负载低于核心数的 60% 且空闲内存至少 40% 时开放。用 `runner.workers` 调整。每个用例的写入、冷读及显式重试占同一个名额。
- `--only <id...>` 按 ID 筛选。`--tag <tag>` 可重复，同组标签取并集，与 ID 筛选取交集。单独提供 `--baseline <results.json>` 时重跑上次未通过和新增用例。配合筛选时重跑匹配用例。执行所需的上游优先沿用基线的成功存档，缺失时补跑。其余已有结果保留 `source` 与原始证据路径。

`results.json` 记录状态、耗时、核对明细、失败日志和基线来源，`summary.md` 汇总结果。按 `runDir` 查单次日志和 `before.json`、`after.json`。快照不可读时保存 `null` 和对应诊断，未生成的网关轨迹保存为空文件并标记 `gatewayPresent: false`。上游失败的用例记为 `blocked`。汇总中有未通过的结果时命令返回非零，包括沿用的结果。保留基线输出目录可供后续增量和证据回查。需要前台采样或画面核对时，沿用本节的目标构建验收约定。

#### 后台 Player 的输入框文字

改名、搜索这类需要输入文字的窗口，用会话方法向 uGUI `InputField` 送按键事件，不在 QA 构建里另加项目私有的输入钩子：

```python
adapter = play_probe.Adapter(session, {"steps": []}, evidence)
adapter.click("<输入框层级路径>", deadline)          # 先用虚拟指针点击，使输入框被选中并获得焦点
session.ui_text_field("<输入框层级路径>")            # 只读：inputField、entityId、selected、focused、readOnly、password、characterLimit、contentType
receipt = session.ui_text("<输入框层级路径>", [{"operation": "select-all"}, {"operation": "backspace"},
                                               {"operation": "text", "text": "新名字"}])
# receipt: status processed|blocked、errorCode、processedEventCount、fieldEntityId、requestTextSha256、frame
session.ui_text_end("<输入框层级路径>")             # 结束编辑：status ended|blocked
```

- **路由：** `ui_text` 先只读读取该路径上 `InputField` 的完整 EntityId（Unity 6000.6 起为 16 位小写十六进制；也可用 `entity_id=` 传入），再按 `grea-development-legacy-ui-text-input/1` 合同组请求，由探针调用字段自身的 `InputField.ProcessEvent`。字符校验、`characterLimit`、`contentType` 与 `onValueChanged` 都走字段原有逻辑。
- **前提与拒绝：** 字段须在 EventSystem 中被选中并已聚焦，处于激活、可交互、非只读、非密码状态，且身份一致；每个事件前都会重新核查，不满足时回执为 `blocked` 并给出 `FIELD_NOT_SELECTED`、`FIELD_NOT_FOCUSED`、`ENTITY_IDENTITY_MISMATCH` 等原因。指针仍按下时探针拒绝执行。输入命令会等已排队的指针状态全部送完，所以点击后可以立即输入。
- **结束编辑：** `ui_text_end` 让 EventSystem 取消选中该字段，与点击空白处效果相同：字段自身的 `OnDeselect` 停用编辑并发出 `onEndEdit`。也可以直接用虚拟指针点击框外。适配器不模拟回车提交，表单提交仍点击界面上的确认按钮。
- **范围：** 只支持 macOS Player；批处理 Editor 的 Play Mode 回执为 `PLATFORM_UNSUPPORTED`。支持非代理 BMP 字符、`select-all`、`backspace`，单个 text 动作不超过 256 个 UTF-16 单元，合计不超过 512 个，最多 64 个动作；控制字符在发送前即被拒绝。不支持 `TMP_InputField`（报错说明，不回退到其他路径），也不支持 IME、剪贴板或 OS 键盘。不切换前台，不移动系统鼠标。
- **回执含义：** `processedEventCount` 只表示完成的 `ProcessEvent` 调用次数，不代表字符被字段接受，也不代表提交成功。回执不含字段文字；请求文字只留下 SHA-256。文字是否显示正确，用 `observe`/`text:` 条件读取输入框的 Text 节点；提交结果、持久化与冷启动另行验收。
- **场景步骤：** 版本 1 场景的 `{"action":"ugui-edit","target":"<层级路径>","actions":[...]}` 经 `Adapter.ugui_edit` 走同一条路径，回执不是 `processed` 时该步骤失败。

将游戏相机和 UI 的最终画面按实际合成顺序输出至离屏 `RenderTexture`，从同一 Player 读回 PNG。按项目约定记录设计分辨率、实际视口和 DPI。先核对一张实际游戏画面，再送达一次进程内虚拟指针操作，通过正常的 Input System 或 uGUI 输入模块处理，核对按下和释放命中、业务产生的变化及下一张画面。使用 Metal 设备且画面能随交互变化才可进入图形验收。截图只来自本次 Player 的渲染目标，不截取桌面或登录界面。

`qa_scenario` 的版本 1 场景可声明 `"viewport":{"width":750,"height":1334}`。观察适配器从本次 Player 返回同一交互坐标空间的实际 `width` 和 `height`。场景在输入前核对尺寸，并在每次验收截图核对 PNG 像素。回执保留尺寸不符的实际观察，避免把视口裁切误判为 UI 遮挡。`wait`、`assert` 和 `hold-until` 保留条件成立的那一帧，用于核对短暂的终局和提交状态。

记录启动参数、构建与测试档身份、实际 PID、输入回执和前台进程采样。以系统前台进程身份判断是否抢焦点，Unity 的 `Application.isFocused` 单独记录。只有取得系统锁屏状态与同一时段的 Player 帧或输入回执才记为锁屏期间通过。无法启动图形设备、抓不到有效游戏帧或虚拟输入无回执时，保留阻塞证据。用实际入口完成相关引导、玩法和领奖，正常退出后用新 PID 重启同一隔离档并核对持久化与重复发奖。证据要求见[虚拟输入与原生输入分层](../../grea/references/测试验收与结果交付.md#虚拟输入与原生输入分层)。

### 批处理 Editor 的 Play Mode 场景

对仍使用旧 Input Manager（`StandaloneInputModule`）的 uGUI 工程，或需要在每次改动后快速复验、不想为一次检查构建 Player 时，用 `grea qa play-install`、`play-run`、`play-compare` 等命令：

- **安装与移除：** `play-install` 把探针放进 `Assets/GreaDevelopmentPlayProbe/`。它的运行时程序集带 `UNITY_EDITOR` 定义约束，不进入 Player；`play-remove` 只删除本版本的文件，其他内容须加 `--force`。
- **运行：** `play-run` 用保留图形设备的批处理 Editor（不加 `-nographics`）进入 Play Mode，并以 `--viewport`（默认 750x1334）设定渲染分辨率。回执中 `screen` 是相机实际渲染尺寸，`hostScreen` 是 Editor 宿主窗口尺寸，两者可能不同；坐标、截图与快照都使用 `screen`。
- **输入：** 指针经 `BaseInput` 覆盖进入各输入模块，不移动系统指针、不夺焦点。批处理 Editor 没有焦点，探针会把 EventSystem 标为已聚焦，否则 uGUI 会丢弃事件。
- **场景：** 沿用版本 1 场景格式，`target` 与条件里的路径都是层级路径（同名兄弟节点用 `名称#序号` 区分）。条件写作 `exists:`、`active:`、`text:`、`interactable:`、`topHit:` 加路径。`capture` 同时保存 PNG 与整棵可见层级的快照（路径、屏幕矩形、文本、图片名、有效透明度、可交互）。
- **存档与重启：** 多个场景依次运行，每个场景都是新的 Editor 进程，共用一个隔离的 `persistentDataPath`；运行前原有存档移入输出目录，运行后归还。后一个场景即前一个场景存档上的冷启动。运行期间，存档目录旁的 `.grea-lock` 锁目录记录本次进程号和输出目录。进程被强制结束后，下一次运行发现锁的主人已不在，会把原有存档从上次的输出目录归还原位，把那次运行留下的存档移到其输出目录的 `storage-interrupted`，然后接管锁；锁的主人仍在运行，或锁里没有主人记录，则仍拒绝运行。
- **本地服务端：** `--server-binary` 和 `--server-bundle` 为每个场景启动 GREA 服务端的本地形态（`companion`，读取 `GREA_SERVER_READY` 行）。`--route` 是项目提供的路由说明（凭据头名、允许的 HTTP 与 WebSocket 路径），探针在 Play Mode 中经恢复客户端的 `SetApplicationTransport` 把这些请求接到本地服务；路由之外的请求保持不连通，不访问原线上地址。
- **对比：** `play-compare` 按相同路径配对两次运行的快照，报告可见节点增减、位移、文本与图片变化、文本与图片的多重集差异，以及像素差异比例。

探针另有只用于诊断的 `inspect`（组件与 Graphic 渲染状态）、`raycheck`（节点自身 `Raycast` 与祖先射线过滤器的结果）和 `set-active`。`set-active` 只用来验证假设，不进入录制的场景。点击无效时，先看 `pointer` 回执里落点处的射线命中顺序，再用 `raycheck` 查最上层目标为何被跳过。

项目可提供 QA 钩子，让场景直接到达某个界面或准备状态，例如按窗口编号打开界面、关闭全部窗口、列出当前窗口。钩子是项目代码中的 `public static` 方法，参数全为 `string`，返回值可以是字符串、其他值或 `Task`。场景步骤 `{"action":"invoke","target":"命名空间.类型.方法","args":[...]}` 经探针 `invoke` 调用它。探针等待 `Task` 完成，回执 `result` 记在该步骤的 `result` 中；钩子抛出异常时步骤失败。参数最多 8 个，每个不超过 4096 字符。adapter 没有 `invoke` 方法时步骤失败。钩子只用于界面巡检与前置准备，不能代替真实入口：功能闭环验收仍须从真实入口点击进入。

界面与原版的组件对照用探针 `inspect-tree`：`name` 给窗口根节点的完整层级路径，返回其下全部节点（含未激活）的激活状态、组件（丢失脚本记为 `(missing script)`）、文本、Image 精灵，以及转换时记录的原版组件与对应 Unity 组件。把结果交给 `grea ui source-parity --tree <节点列表> --out <目录> [--expected <原版类型→类名>]`：原版组件的 Unity 组件在运行时不存在、脚本丢失、仍由静态字段载体承担、或类名与 `--expected` 不符，记为组件错误；启用状态不同、原版为 Sprite 的活动节点没有精灵，记为警告，需结合截图判断。组件对照不证明画面正确：外观字段交给 `grea ui visual-audit`（见下文“界面视觉属性检查”），画面仍按截图与原版录屏核对。

通用 `grea qa player-run --headless` 使用 `-nographics`，适用于有界启动检查。需要画面和输入时使用已采用并验证的图形后台入口。两种运行的适用范围见[macOS 测试运行目录](../../grea-release/references/游戏构建与版本发布.md#macos测试运行目录与文稿访问)。

自动通过入口、逐个点击按钮或打开窗口时，使用[后台 Player UI 冒烟](后台Player界面冒烟.md)准备运行模板、执行后台巡检并关联服务端日志。

启动、只读盘点、仅绑定已有实例和发送真实输入分别记录。仅绑定须明确PID、开始时刻、实际exe文件身份、Bundle/build、运行profile及窗口所属PID；同名、同路径字符串或PID单独不足。包装器切换实际exe、别名、多实例、旧会话和退出后重绑都须验证；不存在/歧义/身份变化时拒绝，不选首个同名实例、不静默启动替代App或结束外部进程。

调用前核桌面后端真实API：在当前macOS CUA合同，getApp只接受名称/路径/Bundle ID且必要时会后台启动，未提供PID/windowId/noLaunch/attachOnly选择。Linux/Windows的windowId接口不能套用到macOS。因此string路径、getState后再getApp、重置CUA或输入后检查都不能保证“仅绑定指定已有进程”；不能据此签实例稳定绑定通过。未知/不安全绑定段停止，先使用只读实例证据。

绑定须确认实际 PID、窗口、工程和 profile；输入前再次复核同一实例，不用自动启动替代原有会话。只读 inspect 的结果不等于已取得输入控制。

### 界面视觉属性检查

组件对照全部通过，画面仍可能出错：背景层渲染成纯白大块、文字比原版小很多、逐字排版的字符挤在一起。`inspect-tree` 对层级中激活的节点另外记录外观字段（均为可选，旧读取方忽略即可），回执顶层另有 `screen`（相机渲染尺寸）：

| 字段 | 含义 |
| --- | --- |
| `r` | 屏幕矩形 `[xMin,yMin,xMax,yMax]`，像素，原点在左下，与 `observe`、快照相同 |
| `sz` | RectTransform 本地尺寸 `[宽,高]`；`r` 与 `sz` 之比即屏幕缩放 |
| `ga` | CanvasGroup 链继承的透明度（含自身），`cg` 为自身 CanvasGroup 的透明度 |
| `img` | Image/RawImage：`k` 类型、`on` 启用、`tex` 有无 sprite/texture、`tn` 实际贴图名（无 sprite 时为 `UnityWhite`）、`ts` 贴图尺寸、`col` RGBA、`mat` 与 `sh` 渲染材质与 shader、`shOk` shader 是否受支持、`ray` 是否接收射线、`type` Image 类型。`emptyMesh` 表示转换的空帧 Sprite 不绘制，`stencilOnly` 与 `stencilColorWrites` 记录遮罩专用图形及其材质颜色写入状态 |
| `txt` | Text/TextMeshPro：`fs` 设定字号、`rs` 实际渲染字号（bestFit/autoSize 之后）、`fit` 是否自动缩放及 `min`/`max`、`al` 对齐、`ho`/`vo` 溢出模式、`pw`/`ph` 首选宽高、`rw`/`rh` 矩形宽高、`sp` 行距（Text）或字符间距（TMP）、`col` 颜色、`font` 字体 |

TextMeshPro 经反射读取，探针不引用 TMP 程序集。只有激活节点做这些读取；约 2000 个节点的窗口一次读取的耗时在一帧量级，`pw`/`ph` 会让文字布局重新计算。

用法：

```sh
grea ui visual-source-map --ir <恢复输出>/normalize/ir.json --out <映射目录>
grea ui visual-audit --tree <节点列表.json> --out <输出目录> --screenshot <同帧截图.png> --source-map <映射目录>/source-visual.json --exemptions <豁免.json> --thresholds <阈值.json> --window <窗口名>
```

第一条可选，生成原版属性映射；第二条只有 `--tree` 与 `--out` 必填。`--tree` 接受节点列表，或含 `nodes`、`screen`、`window` 的对象。`visual-source-map` 读取恢复阶段的规范化 IR（或目标 plan，二者都有以 `sourceId` 为键的 `nodes` 与 `components`），按原版节点 id（即探针 `src.id`）输出原版节点尺寸、颜色与透明度、Label 的 `fontSize`/`lineHeight`/`overflow`/对齐/间距、Sprite 的 `spriteFrame` 与材质。项目也可以自行提供同结构的映射 `{"nodes": {"<原版节点 id>": {"label": {...}, "sprite": {...}, "color": [r,g,b,opacity]}}}`。

规则与默认阈值（`--thresholds` 用同名键覆盖，未知键报错）：

| 规则 | 条件 | 默认阈值 |
| --- | --- | --- |
| `white-block` | 可见 Image/RawImage 覆盖屏幕不少于 `whiteBlockMinArea`、有效透明度不低于 `whiteBlockMinAlpha`，且满足其一：无贴图且颜色各通道不低于 `whiteColorMin`（`untextured-white`）；材质或 shader 缺失、不受支持或为错误 shader（`shader-missing`）；截图中该区域各通道不低于 `whitePixelMin` 的像素占比不低于 `whitePixelFraction`（`screenshot-white`）。有截图且白色占比低于 `whiteUnconfirmedFraction`（几乎被上层完全遮住）时记 `covered`，降为警告；只有截图依据时为警告 | 0.04、0.5、0.85、235、0.9、0.05 |
| `tiny-text` | 可见非空文字：屏幕字号低于 `minFontPixels`（按 `minFontScreenHeight` 与实际屏幕高度等比换算，`below-minimum`）；渲染后的屏幕字号与原版屏幕字号之比低于 `sourceFontRatio`：双方都按字号乘以相对窗口根节点的缩放计算（原版缩放取映射中的 `rootScale`，Unity 侧取节点与根节点各自的屏幕/本地比例），因此转换后字号被改小与节点缩放被改小都能发现；原版为 SHRINK 时不比（`smaller-than-source`，错误）；自动缩放已压到最小值（`auto-size-at-minimum`）；单行文字小于所属按钮（向上 `buttonAncestorLevels` 层内带 Button、屏幕高度不超过 `buttonMaxScreenHeight` 的节点）屏幕高度的 `buttonTextRectRatio`（`small-for-button`）。文字下与其文字相同的描边、阴影副本随原文字判断，不单独报告 | 16 像素 @1334 高、0.75、3 层、0.12、0.25 |
| `text-overlap` | 同一父节点下（每个父节点只有一个文字时，按祖父节点分组，适配逐字包装）两段不同文字的内容框交叠，交叠面积与较小框之比不低于 `overlapRatio`。内容框是首选宽高按对齐放在矩形中的位置；文字相同的叠放视为阴影或描边，不报告 | 0.3，每组最多 200 个 |
| `missing-sprite` | 可见 Image 无 sprite，且原版是 Sprite：原版有 spriteFrame 记错误（`source-frame-lost`）；原版本就没有 frame 记警告（`source-without-frame`，原版不绘制，Image 却画出色块） | — |
| `zero-size-visible` | 有内容的可见 Image/文字本地矩形有尺寸，屏幕宽或高却小于 `zeroSizePixels`（缩放为 0 或父节点被压扁）。同一被压扁的子树只在最上层被压扁的节点报告一次，附 `contentNodes` 与示例路径；本地矩形本身为空的 Image（例如进度为 0 的填充条）不报告 | 1 像素 |
| `color-differs` | 提供原版映射时，Image 或文字颜色与原版节点颜色的最大通道差超过 `colorDifference` | 0.35 |

有效透明度为 `ga` 乘以图形颜色 alpha，低于 `minAlpha`（0.05）的节点不参与；完全在屏幕外的节点不参与；材质名含 `ColorMask:0` 的 Image（隐藏自身图形的 stencil Mask）不绘制颜色，也不参与。列表项复制出的兄弟节点路径可能相同，父子关系按 `inspect-tree` 的先序顺序还原，不按路径字符串查找；树的第一个节点视为窗口根节点。

可见遮罩专用图形若在写颜色，`white-block` 记录 `stencil-graphic-writes-color`，包含面积较小的模板图。空帧网格不计入白块或空帧告警，来源已绑定但 Unity 丢失的 SpriteFrame 仍记录 `source-frame-lost`。

豁免文件为列表或 `{"exemptions": [...]}`，每项 `{"path": "<节点路径 glob>", "window": "<窗口名 glob>", "rules": ["white-block"], "reason": "<原因>"}`，`reason` 必填。被豁免的发现移入 `exemptedFindings`，不计入状态。

结果写入 `ui-visual-audit.json`：`findings` 每项含 `rule`、`severity`、`path` 与证据（原因、屏幕面积、颜色、贴图、shader、字号、原版字号、交叠比例等）。有发现时状态为 `issues`（退出码 1），否则 `passed`。

局限：发现是复核线索，不是结论。运行时代码可能有意改变颜色、尺寸和精灵；只有白块判定读取像素，且只在提供同帧截图时；遮罩、裁剪、旋转、粒子与 Spine 的实际像素不在字段内；`rs` 对 Text 取 `cachedTextGenerator.fontSizeUsedForBestFit` 除以 `pixelsPerUnit`，对 TMP 取当前 `fontSize`（`fs` 取 `fontSizeBase`）；与原版字号比较以节点本地单位计，前提是转换保留了节点缩放。逐窗口巡检可以把每个窗口的 `inspect-tree` 结果与 `snapshot` 截图依次交给本命令，或在 Python 中调用 `grea.development.ui_visual_audit.audit` 汇总。

### 确定性逐帧截取与帧对比

转场、关键动画与特效按帧核对，普通功能按关键帧或秒级截图核对。探针 `capture-sequence` 在 Player（或批处理 Editor）中按固定步长推进游戏时间：设 `Time.captureDeltaTime = 1/fps`，每帧游戏时间恰好前进一步，与离屏渲染和 PNG 编码耗时无关；每帧先刷新 Canvas，再离屏渲染并写入 `<stage>/<名称>/frame-NNNNN.png`，结束或失败时恢复原设置。不切前台、不移动系统指针。

```python
session.capture_sequence('open-shop', frames=60, fps=60,
                         click='Canvas/UIRoot/HUD/ShopButton',   # 可选：经探针指针点击，释放被处理的那一帧开始截取
                         start='Canvas/UIRoot/WINDOW/Shop',      # 可选：该节点激活后再开始（最多 start_frames 帧，默认 600）
                         crop=[0, 0, 750, 1334])                 # 可选：屏幕像素，原点左下，同 inspect-tree 的 r
```

回执是 `sequence.json` 的内容加 `folder`：`fps`、`requestedFrames`、`click` 与点击坐标、`waitedFrames`、`firstFrame`、`realSeconds`，以及逐帧 `index`、`frame`（Time.frameCount）、`time`、`unscaledTime`、`deltaTime`、`unscaledDeltaTime`、`file`、`size`；Python 另算 `intervals`（相邻帧游戏时间间隔的最小与最大值、`unscaledDeltaTime` 范围、帧号不连续的次数）。场景步骤写作 `{"id":"open","action":"capture-sequence","frames":60,"fps":60,"target":"<点击路径>","startPath":"<节点路径>","crop":[...],"timeoutSeconds":60}`，帧序列复制到场景输出的同名目录；帧数 1–3600，帧率 1–240。

加 `track`（节点路径列表）后每帧同时写 `state-NNNNN.json` 节点状态（位置、缩放、旋转、透明度、active、sprite、颜色、Animation/Animator 进度、DOTween 补间数），`images=False` 只记状态；没有原版录屏时用它与原版动画数据逐帧对比，见[动画数据逐帧对比](Unity动画特效与事件时序.md#动画数据逐帧对比无原版录屏)。

由游戏时间（`Time.deltaTime`、`Time.time`）驱动的内容，同一起始状态与输入两次截取逐帧一致。`captureDeltaTime` 不固定 `Time.unscaledDeltaTime`：它仍是真实耗时（离屏渲染与编码时约 0.04–0.07 秒），回执逐帧记录。仍会不一致的来源：按 unscaled 时间更新的动画（例如设为不受时间缩放影响的 Spine 或补间）；异步加载与网络按真实时间完成（用 `start` 以窗口节点激活对齐首帧）；随机种子未固定的粒子；直接读取真实时间（`Time.realtimeSinceStartup`、系统时钟）的代码；点击前背景动画所处的相位。核对确定性时把比较区域限定在受游戏时间驱动的部分，并在差异图中确认剩余差异的来源。

```sh
grea ui frame-compare --reference <参考帧目录> --test <测试帧目录> --out <输出目录>
grea ui frame-compare --reference <参考帧目录> --test <测试帧目录> --out <输出目录> --reference-region fit-width --test-region 0,0,1,1 --reference-fps 30 --test-fps 60 --align auto --search 120 --width 180 --strip-every 6 --top 5 --ssim-threshold 0.8
```

第一条只用必填参数；第二条示意可选参数（`--reference-start`/`--test-start` 用于 `--align start`）。参考帧可以是手机录屏逐帧导出的 PNG（例如 `ffmpeg -i rec.mp4 -vf fps=60 ref/%05d.png`），分辨率与宽高比可与测试帧不同。区域坐标原点在左上，全部不大于 1 时按比例；两侧区域各自裁出后缩放到同一比较尺寸（宽 `--width`，高按测试区域宽高比）。`fit-width` 把参考帧裁成测试区域的宽高比、宽度占满、垂直居中，用于去掉高屏手机多出的安全区与刘海行；`fit-height` 高度占满、水平居中。安全区不对称时直接给出参考区域。配对按时间：测试第 i 帧在 `(i - testStart) / testFps` 秒，对应参考帧 `referenceStart + round(秒 × referenceFps)`。`--align start` 由双方给出起始事件帧（例如点击帧）；`--align auto` 在参考前 `--search` 帧中找与测试开头若干帧平均 SSIM 最高的偏移。测试目录有 `sequence.json` 时帧率取自其中。

输出 `frame-compare.json`（逐帧 `ssim`、`meanAbsDiff`、`changedFraction`，汇总 `meanSsim`、`minSsim`、`identicalPairs`、`belowThreshold`，对齐结果与 SSIM 曲线、宽高比差异）、`strip.png`（每 N 帧一列，自上而下为参考、测试、差异图，最差的帧红框标出）和 `worst-NN-*.png`（最差帧的参考 | 测试 | 差异并排图）。存在低于 `--ssim-threshold` 的帧时状态为 `issues`。SSIM 按比较尺寸上 8×8 像素块的亮度计算；区域宽高比不同会被拉伸，`aspectDifference` 记录差异。

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| Spine 运行时 | 骨骼动画运行时 | <https://github.com/EsotericSoftware/spine-runtimes> |
| TextMeshPro | 文本渲染 | <https://docs.unity3d.com/Packages/com.unity.textmeshpro@latest> |
| Unity Input System | 输入系统 | <https://docs.unity3d.com/Packages/com.unity.inputsystem@latest> |

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。

## 相关文档

- [候选采用与工程事务](../../grea/references/候选采用与工程事务.md)
- [Unity 代码分层与生成契约](Unity代码分层与生成契约.md)
- [Unity 通用组件与 Prefab](Unity通用组件与Prefab.md)
- [测试验收与结果交付](../../grea/references/测试验收与结果交付.md)
- [换皮美术与主题资源](换皮美术与主题资源.md)

### 有界 UI 场景与只读项目适配

重复的 Player 回归可用版本化 JSON 描述 wait/assert、click/drag、成对 press/release、capture 和 assert-image。通用执行器只编排步骤、预算和证据；启动/profile 归现有 QA 运行所有权，指针归既有虚拟设备。项目适配仅提供白名单控件定位、只读业务观察和截图，不开放任意反射调用、业务命令或状态写接口。收到输入消费回执后仍须用独立状态断言核验结果；不得重试到成功后隐藏首失败。

若长按过程中目标会移动并弹出选择页，可用 `hold-until`。给出目标选择器、完成条件 `condition/equals`、屏幕像素阈值 `retargetPixels` 和输入上限 `maxInputs`。在 `modal` 中指定弹窗条件、该次选择的身份字段 `identity` 和按偏好排列的按钮选择器 `targets`。适配器通过 `observe` 提供同一 Player 的 `values` 与 `targets`（id、ready、topHit、x、y），通过普通 press/move/release/click 分发输入。

执行器只按住可见且命中的目标，移动超过阈值时更新指针。弹窗出现后先松开，再观察并点击一个可用候选。同一弹窗身份只点击一次，等实际状态改变才恢复瞄准；达到业务条件、超时或输入失败时释放指针。检查步骤回执、业务前后状态和最终截图。固定目标、没有中断的用例仍可使用成对 press/release。

长关卡可给 `modal.stallSeconds` 设置短于该步骤的等待时间。执行器按弹窗身份计时；候选按钮迟迟无法点击，或点击后同一弹窗持续显示时，提前保留错误和现场截图。新弹窗获得独立时间，业务关卡和其他等待步骤继续使用各自预算。

持续输入场景先以 press 按下普通输入目标，再通过 wait/assert/capture 观察保持期间的业务变化，最后 release。协议拒绝重复按下、保持期间发起另一手势、未按下就释放，以及缺少最终释放。失败或按下回执不确定时执行器尝试释放并单列释放失败；目标运行所有者仍负责最终停止设备和进程，不能因用例失败留下按住状态。观察超时不能改成业务调用或伪造成功。

共用 Python 场景执行器已提供协议校验、哈希固定、逐步结果和失败采集，尚无单独公开 CLI/MCP 操作；由实际消费者的测试入口组合既有 QA API。规则单测通过不代表目标 Player 已适配，目标需要分别验证输入模块、只读状态身份/新鲜度、正常退出和设备清理，再记录采用版本。

运行时增加透明输入区域时，检查该 Graphic 实际注册的 Canvas 及其 GraphicRaycaster，不能以场景中已有 EventSystem 或其他页面按钮可点击证明新区域可命中。保留透明交互层所需网格，核对 CanvasRenderer.cullTransparentMesh、实际 cull/depth 与射线结果。业务进入 Running 或对象 active 不代表 Graphic 已完成首帧；目标 ready 应排除 depth=-1/已裁剪状态，用有界等待等待实际就绪，不能靠固定延迟签就绪。不同子 Canvas 的全屏输入层还要核实际 renderMode、GraphicRaycaster 排序优先级和注册范围；Overlay 与 WorldSpace 射线模块不能只比较 sortingOrder。有现成 HUD 时优先把输入背景放到同一已验证 Canvas 的控件下方。完成按压后必须再走暂停、返回等 HUD 操作，防止透明层遮住可见按钮。无任何命中与被其他控件遮挡是不同故障，定位报告应区分；不得绕过射线定位直接调用业务回调。

图像断言使用显式区域和阈值，适合发现黑屏、空白或严重渲染退化；它不等于视觉一致性。选择不含固定 HUD 的区域，用已观察到的失败截图证明断言能失败，再人工查看新实际帧。场景几何检查应使用实例化后的原生资源，读取实际 Renderer 包围盒而不假定 Sprite 深度为零；相机投影须按实际来源平面/朝向核对。

文本事件处理后仍核对实际值、光标和后续连续输入。含单位或格式后缀的数字输入框可能在校验回写时把光标移到后缀后，单字输入与原生静态赋值均可能通过；用连续输入及边界值检验真实控件格式化，修复归控件业务绑定，不能通过输入工具直接改文本或绕过校验。
