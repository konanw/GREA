# Creator 3.x 来源转 Unity：缺口清单（2026-12-15 更新）

GREA 的目标引擎只有 Unity。Creator 3.x 来源统一按 3.8 LTS API 理解（Creator 38 来源基线），序列化按实际小版本解码。转 Cocos Creator 3.8 工程的目标、工具和说明已下线。

本清单以一个 Creator 3.4.1 微信小游戏发布包为样本。样本身份和证据由样本项目保存，这里只写通用能力。样本输入共 12,597 个文件、1,052,433,511 字节，含 933 个节点图（932 个 Prefab 与 1 个场景）和 26,231 个组件。

## 已完成

| 编号 | 内容 | 实跑结果 |
| --- | --- | --- |
| C1 | 3.x `cc.ImageAsset` 声明 ASTC 与 PNG/JPEG 两种编码时，优先读取 PNG/JPEG 原图，只有缺无损编码时才解码 ASTC（策略 `authored-encoding-first-available-v1`）。3.8 有 `fmt` 声明时不再报 `MISSING_OR_AMBIGUOUS_FILE` | 样本 4,936 张图改读原始像素，两种编码尺寸逐张一致。Unity 目标转换约 35 → 23 分钟。已有 Unity 产物的纹理像素会随之改变 |
| C2 | 未选用的编码在资源账本记为 `filtered`，`sourceSelection=alternate-native-encoding` | 未转换输入 1,459 → 1,365；ASTC 3,879 个记为替代编码，其余 1,057 个与已有内容去重 |
| C3 | `sources/creator3_controls.py` 把 3.x `cc.Button`、`cc.BlockInputEvents`、`cc.ScrollView`、`cc.ProgressBar` 及 3.4.1 `cc.LabelOutline` 按 3.x 字段投影到组件 IR，省略字段按引擎声明默认值并逐字段记录 | IR 已带来源颜色、状态精灵、回弹参数等字段；Unity 计划仍作交接，组件可转换性与修改前逐个一致（12,924/26,231） |
| C4 | 发布数据中的空对象 `{}` 引用记为缺口，不再使整份 Prefab 以 `INVALID_REFERENCE` 进入隔离 | 933 个节点图全部规范化 |
| C5 | 下线 Creator 3.8 目标：`source convert --target` 只保留 `unity`/`unity6`，去掉 `both`、`cocos`、`cocos38`、`--creator-editor`、`--cocos-code-language`；`code emit` 去掉语言选项；`plan_workflow` 的 `target_engine` 只接受 `unity`/`none`；`cocos_project`、`cocos_convert` 取消登记；`project native-import` 拒绝 Creator 编辑器；删除 Creator 工程模板与 `Cocos存量工程与目标工具.md` 及各处目标说明 | — |
| C6 | 清理 Creator 3.8 导出器内部代码：删除导出器、只由它写出的 Creator 编辑器扩展脚本、Creator 原生导入、Creator 资源探针（`asset resource-probe --spine`）及对应测试；核心流水线、资源目录、配置表、Spine 闭包、代码发射、行为脚本、静态资源补全去掉 Creator 分支 | 默认 Unity 计划与修改前逐个一致 |
| C7 | 导出工程内嵌 `com.grea.framework` 时跳过其 `Tests/`：游戏工程没有 Unity Test Framework，这些测试让 Unity 6000.6 编译失败 | 修正前候选原生导入因 NUnit 缺失中止（700 余处错误） |
| C8 | `CreatorNamedSpriteAtlas.cs` 装入 `Assets/Game/Scripts/SourcePackage/Unity`：`CreatorLoadedAssets` 所在的 SourcePackage 程序集看不到 Assembly-CSharp；GUID 不变 | 样本默认与原生模式整包工程在 Unity 6000.6.2f1 编译 0 错误 |
| C9 | 整包转换 `--native-unity-controls`：规划前做类继承扫描，3.x 控件与内置组件子类规划为原生 uGUI/TMP，序列化点击事件写成持久调用 | 计划层 17,228/17,606 内置组件原生化、持久调用 56/56；Unity 原生导入见 C10 |
| C10 | 原生模式整包导入能跑通：计划层把 Unity 不允许同节点共存的组合记为缺口（同节点多个可选控件 69、RichText 与其他图形同节点 3、Layout 与自适应 Label 同节点 2、RichText 宽度与节点不符 1），RichText 走已验证的静态投影；编辑器端原生 Toggle 不走静态 Toggle 读回，Prefab 中未 Awake 的 TMP 不做富文本适配，进度条旁的来源运行时 Slider 承载件视为已挂接，读回和代码引用按原生控件找组件 | Unity 6000.6.2f1 `completed_partial`，3,010 秒（机器高负载），932 个 Prefab、23,957 个节点通过 GREA 校验，只剩读回上限提示。原生控件读回：Button 2,054（另 9 个来源禁用）、ScrollRect 542（另 26 个来源禁用）、Toggle 343（另 1）、ToggleGroup 102、RichText 179（另 2）、进度条 78；输入框 37 和进度条 6 原先读回时误找模拟层组件；查找已修正并在 Unity 中编译通过，已保存的 Prefab 中这 43 个组件均存在，修正后的整包读回尚未复跑完 |
| C11 | 默认模式校验：采用阶段在回执之后重存 Prefab，导入结束前按最终文件重算回执哈希；候选清单的命名图集期望值按合并后的 INDEX 重算 | 默认模式 Unity `completed_partial`，1,465 秒，932 个 Prefab、23,957 个节点通过 GREA 校验，只剩读回上限提示（修正前 878 份回执哈希不符、图集读回缺失） |
| C12 | 原生模式补齐：系统字体 Label 按 3.x 字段默认值投影（不再固定 2.4.15）；同节点 Button 与 Toggle 合并过渡和点击事件，冲突记缺口；Slider 子类投影为 `NativeSlider`（手柄位置、拖动、`onValueChanged`）；Toggle 缩放过渡与跨节点缩放目标（`NativeScaleTarget`）；cc.Animation 投影为 Animator 与动画控制器 | 原生模式整包导入 Unity 6000.6.2f1 `completed_partial`，2,261 秒，932 个 Prefab、23,962 个节点通过校验，0 编译错误、0 异常，只剩读回上限提示；存盘 Prefab 中 Slider 19、跨节点缩放 5 等组件数量与计划一致 |
| C13 | Spine 4.3 定为 GREA 标准：无编辑器方案（3.8 二进制直接升级为 4.3 JSON，规则只取自官方编辑器导出与公开文档）与官方编辑器方案（Spine 4.3.26 `--batch`，按文件数设上限、超时整组结束进程）并列，见 Spine 数据升级技能参考 | 样本 771 个骨架两条方案逐项对比：除已登记的已知差异（加权变形边缘值误差 <0.01、3 个网格合并重复顶点、占位尺寸、图片与音频字段）外一致 |
| C14 | GREA 集成 spine-csharp 4.3.45 / spine-unity 4.3.124 运行时：整包转换把 Spine 闭包升级为 `.spine43.bytes`，以 `.creatorspine` 导入器和 4.3 驱动加载；运行时源码放本机 `.private/providers/spine/Spine43`，按清单逐文件校验，不随 Git 分发 | 默认与原生模式各导入 771 个骨架（默认模式用 `87bfe711` 的代码重跑：1,717 秒，932 个 Prefab、23,962 个节点通过校验，0 编译错误，节点、组件与诊断数和改动前一致）；另一个 Creator 2.4.15 项目整包导入 1,776 个骨架（含 14 个 JSON），1,696 个 Prefab 通过校验，860 个 Prefab 引用 4.3 骨架。均为 4.3.26，0 编译错误、0 导入异常。动画播放画面未核对 |
| C15 | 退役 Spine 3.8 静态 Prefab 阶段：删除绑定 3.8 DLL 的阶段模块、C#／着色器模板、3.8 构建配置、附件检查工具与三个命令（`audit-spine-attachments`、`refresh-static-spine-helpers`、`complete-static-spine-defaults`）及其测试；含 `spineNativeStage`／`staticSpineRendering`／`staticSpineContinuation` 的计划在导出时以 `SPINE_38_STAGE_RETIRED` 拒绝，静态续跑不再接受 `spine` 家族 | 全量测试 8,103 通过；架构、签名覆盖、文档与技能闭包检查通过 |
| C16 | 3.8 JSON 骨架读取器 `spine_format/json38.py`，整包转换与 `asset spine-upgrade` 共用；未知字段、引用和类型一律拒绝 | 另一项目的 14 个 JSON 骨架全部转换；官方 3.8.99→4.3.26 能处理其中 12 个，逐项对比只差 12 处接近相等的关键帧标记、1 处官方改动的首帧颜色和音频路径 |
| C17 | 原生模式投影 PageView、PageViewIndicator、MotionStreak、Graphics、Camera、Canvas（R5） | 样本 9 个组件在计划中全部为原生；翻页、指示器、拖尾在 Unity 6000.6.2f1 批处理探针中 22 项通过 |
| C18 | Sprite 用到的 3.x 自定义 2D Effect 转为 uGUI 着色器与材质 | 样本 7 个 Effect 全部转换，Unity 编译通过，离屏渲染逐像素核对 24 项通过；未转换的 Sprite 从 53 降到 20 |
| C19 | 单独导出整包计划能编译：通用模板不再直接引用来源运行时类型，改由 `SourceComponentImporter` 实现可选钩子（R9） | 4 个导出场景用 Unity 参考程序集编译通过 |
| C20 | 3.x `System.register` 模块提取脚本 ID，组件绑定到来源脚本（R8） | 样本 2,067 个模块取得脚本身份，8,625 个自定义组件全部绑定，覆盖 903 个资源（原为 0） |
| C21 | 静态解析超时随脚本大小放宽，仍超时则停止转换 | 修正前，高负载下 11 MB 脚本 30 秒超时，转换丢掉 2,083 个业务模块后继续导出 |
| C22 | 缩放按钮的动画资产按参数复用模板：同一缩放、倍率、时长只由 Unity 生成一次，其余按钮改名并替换剪辑引用后一次导入 | 样本 1,866 个按钮只有 29 组参数；组件阶段刷新从 22,069 次（未完成，42 分钟）降到 5,822 次（22 分钟）。24 组复用结果与 Unity 生成的逐项一致 |

默认值依据两份声明：样本发布包内 3.4.1 引擎的装饰器初始值，以及本机 Creator 3.8.8 的 TypeScript 源码。两者对所列字段一致。测试 `test_declared_defaults_match_creator_388_typescript_sources` 在本机存在 3.8.8 源码时逐字段比对。

## 未完成

| 编号 | 缺口 | 现状与下一步 |
| --- | --- | --- |
| R1 | 剩余的 Creator 死分支 | 动画规划、材质规格、布局规划、覆盖评估中仍有不可达的 `creator` 引擎分支与元数据字段。覆盖评估的通用用例借该引擎名测共用逻辑，契约元数据参与证据哈希，拆除没有功能收益，随相关模块改动时处理 |
| R2 | Unity 原生控件 | 已可用 `--native-unity-controls` 生成并导入原生控件工程；默认模式仍交接，因为来源运行时同时处理输入。系统字体 Label、同节点按钮与开关、Slider 子类、缩放过渡已在 C12 补齐。剩余：56 条持久调用的目标是代码层源类，原生 C# 类型生成前读回为 `PERSISTENT_CALL_TARGET_MISSING`；Player 点击、滚动、输入行为未验证 |
| R3 | 业务脚本组件 | 8,141 个自定义脚本组件属于代码层，现已绑定到来源脚本（C20）。其中 6,489 个 Label 子类的继承关系由类扫描证明，原生模式已投影为 TMP 文本；默认模式仍由来源运行时承担 |
| R4 | Spine | 3.8 二进制与 JSON 骨架都能升级到 4.3（C13、C14、C16）。剩余：排序队列与预览模板中仍有按类型名识别旧 3.8 组件的死代码，不影响编译和功能，留作维护清理 |
| R5 | 内置组件的剩余形状 | 原生模式下仍为缺口：非矩形或反相 Mask 10、Layout 92、Widget 58、同节点多个图形的 RichText 等 5、嵌套实例重复的 UITransform 5；各条原因见计划诊断 |
| R6 | 改动过的发布引擎字段 | 样本引擎给 UITransform 加的 `_dyncBacth2d` 与 `_renderIdx` 是合批优化：标记的子树内，序号大于 0 的节点推迟到最后按序号绘制。Unity 自动合批，不需要它。按该规则推演 4,205 个带值节点，只有 16 个 Prefab 的 32 对重叠图形前后顺序会变，由项目调整节点顺序；字段属于该游戏改过的引擎，GREA 不识别 |
| R7 | 隔离资源 | Spine 图集文本与骨架、命名图集、动画剪辑、二进制资源由各自的整包阶段处理，诊断已说明归宿。没有阶段处理的只剩 RenderPipeline 1 |
| R8 | 入口脚本 | 组件绑定已由 C20 解决。3 个入口脚本本身仍标为部分恢复：其中 7 个匿名模块没有字面身份，1 个启动脚本不是模块表，原文保留 |
