# Unity 性能分析与配置表现预检

> **用途**：规定性能基线与测量口径、资源与首屏优化、复测交付，以及 config_preflight、presentation_audit、performance_compare 三项预检工具。  
> **何时阅读**：做性能分析、优化验证或配置/表现预检时阅读。  
> **所属技能**：`grea-develop`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 命令与工具

本页涉及的 GREA 入口如下。“说明”列摘自命令帮助、核心操作合同与工具登记（保留英文原文）；参数以 `grea commands <模块> <动作>` 或 `grea system describe-tool` 的实际输出为准。

| 入口 | 类型 | 说明 |
| --- | --- | --- |
| `config_preflight`（`grea system describe-tool`） | 登记工具 | typed-json-v1 explicit table contracts, JSON exports and reference rules |
| `performance_compare`（`grea system describe-tool`） | 登记工具 | performance-run-v1 fixed workload and measurement identities |
| `presentation_audit`（`grea system describe-tool`） | 登记工具 | presentation-observation-v1 actual per-frame component state |
| `unity_config_candidate`（`grea system describe-tool`） | 登记工具 | Closed scalar schema + JSON rows → strongly typed C#/Editor-only importer candidates; no runtime JSON |

## 性能分析与优化验证

用于本技能适用工程中的加载慢、运行卡顿、动态分配、纹理内存与包体问题。先定位可测瓶颈，再做有边界的优化；不改变玩法、随机顺序、画质或目标FPS来制造性能提升。用户已指定30 FPS等目标时保持不变，不能把限帧本身视作缺陷。项目参数、原值和专用脚本留项目，技能只保留流程。

仅当用户要求性能优化、改动影响性能热点或已有采样指出风险时启动本页基准；普通 UI 修复、目录整理和文档维护不自动执行 N 轮测试。

### 1. 先冻结基线和测量口径

- 记录代码提交及未提交差异、资源清单/哈希、设备、编辑器/SDK版本、渠道宏、构建选项、分辨率、质量档、FPS、场景、存档、随机种子、输入序列和采样时长。连续多轮优化分别保留上一轮版本作为本轮before，不能混用最初基线。
- 优化前后各跑相同N轮，未指定时可先取5轮；预先定义预热、冷/热启动和异常样本处理方法，保留每轮原值与排除理由。5轮适合初步对照，不自动构成统计显著性；波动大时增加样本或改进实验条件。
- 基准期间不并行压图、导入、构建或其他重负载工作。需要不同编辑器测试时，在明确版本差异的隔离副本中统一前后版本；不顺带升级正式工程。测试存档、公司/产品标识与正常玩家数据隔离。
- 先核验夹具实际走到了目标场景和负载；检查旧自动测试、SessionState键、启动钩子是否抢占流程。记录活动对象峰值、生成/回收次数、完成量和剩余量；按影响范围对照事件/状态轨迹，只有汇总数量一致仍不足以证明完整行为等价。
- 分开测量完整启动及下载/解压/编译/SDK/登录/云存档/主页/进入关卡阶段，帧间隔中位数与P95、CPU/GPU耗时、累计分配、GC停顿、纹理/总内存和构建体积。先确认计数器有效；不把不支持接口返回的0当作零分配。

#### 仪器校准、输入资格与正式结论

采样器、业务观察探针及实际载荷共同组成仪器身份；新增观察器即使未改 sampler 文件，也须重新确认 ON/control 扰动和只读边界。资格通过只表示所声明输入可用于后续分析，不自动生成产品性能通过；导出成功、计数器完整或同帧双读未改变已观察状态，不证明全部路径无扰动。

跨进程单调时钟不能直接相减；声明时间桥、漂移与不确定度。外部 RSS 等观察须覆盖完整预热/测量窗口，低频采样峰值不当瞬态峰值。核对实际业务负载、显示尺寸、刷新率、构建与仪器条件；不匹配时记录限制或重新登记实验，不能静默更改预算制造通过。具体热键、负载数、轮次与设备值留项目，按本次性能风险选取，不扩大普通开发验收。

### 2. 图片、字体和图集

先遍历文件与Unity实际导入资源：PNG/JPG/TGA/PSD等、ICO/SVG、内嵌字体纹理、生成图集及平台模板原始图片。结合场景、Resources、动态键、图集和构建报告区分游戏依赖、制作源、文档截图与示例，不能仅凭目录或“未引用”自动删除；依赖边界见[资产治理](Unity重构与资源迁移.md)。

对于移动端小型UI/小游戏，在不破坏批准画质的前提下采用以下候选策略；高清桌面、放大展示、特殊材质等另定标准：

| 类别 | 候选最长边 | 判断依据 |
| --- | --- | --- |
| 小图标、简单装饰、技能底纹 | 128 | 实际显示像素、DPI、边缘和九宫格需求 |
| 小角色、物件材质、中型插画组件 | 256 | 屏幕占比、UV利用率及放大需求 |
| 弹窗、横幅、Logo、较大装饰 | 512 | 文字可读性、描边及拉伸质量 |
| 全屏背景、大幅插画 | 1024 | 目标分辨率下的清晰度与内存代价 |

1. 超过256的图片逐项记录用途、当前/目标尺寸、合理性、依赖和处理结果；保持宽高比、不放大小图，优先选择视觉验收可接受的最小档位。以1024为此策略的默认上限，确需超过时写明原因、导入/运行尺寸和成本，不能静默遗漏。
2. PNG可用pngquant量化，记录工具版本、参数、处理前后字节及哈希；从可恢复的原始全色图生成，避免重复量化已压缩图。检查透明边缘、渐变、描边、文字和切片；不把PNG文件压缩率当作GPU内存或传输收益。法线、数值纹理、LUT和SDF不套用普通调色板压缩；纹理语义优先于扩展名。
3. 源图尺寸、Importer上限、平台格式和实际导入尺寸分开记录。分层PSD可保留制作源并限制导入尺寸；SVG的viewBox是逻辑坐标，核验实际栅格化输出。SDK原始浏览器图片按其消费方式处理，不强行当Unity Sprite导入。
4. 缩图通过Unity Sprite Data Provider同步处理切片矩形、边框、轮廓和适用的PPU，保留GUID和local fileID；对齐整数像素并检查切片未越界。重导入后加载实际引用，检查九宫格、世界尺寸、碰撞轮廓和画面。发现无效引用时对照原文件重导入，区分新增回归与历史缺陷。
5. 按同界面/同类型及共同加载生命周期合图集；明确内置或按需加载，避免无关界面被迫常驻。页尺寸限制1024时预留padding，核对实际页数、格式、读写性、重复收录和打包后尺寸。UGUI及CPU像素读取路径需验证旋转/紧密裁切兼容性；按纹理复用读取缓存，并明确释放生命周期。图集变小不自动证明Draw Call减少。
6. 字体使用原生成器重新排布，不能直接缩小SDF或位图字体像素而保留旧字形坐标。先尝试保持字符集合、采样字号、padding、材质和引用身份，校验缺字、fallback、静态/动态扩图及实际文本显示；装不下或画质不合格时记录例外或另定分图方案，不能为1024硬删字符。
7. 用清单和校验器约束源图、导入物、字体及图集页；生成/构建职责遵循项目资产写入契约和SpriteAtlas技能，不在普通构建中意外重写受保护资产。专项工具按当前可用的Sprite Editor、SpriteAtlas、TMP优化技能路由，项目专用清单和导入器不直接提升为通用工具。

### 3. 动态分配、场景搜索和首屏依赖

只在调用链与采样支持时采用以下做法，不能机械套用：

| 症状 | 优化方向 | 必须保留与验证 |
| --- | --- | --- |
| 高频Instantiate/Destroy | 按资源/材质等兼容键复用完整对象，设置容量和释放策略 | 重置变换、动画、回调、携带/目标状态；租期或版本号隔离旧异步回调；切关/中断回收；比较常驻内存代价 |
| 每次寻路/更新分配数组 | 按容量复用工作区和路径缓存 | 排序、同分次序、随机调用及update order不变；考虑回调重入；需长期保存的结果不能引用下一次会覆盖的临时数组 |
| 拾取时全场查找并猜测对象 | 由任务或事件显式传递执行者/归属，必要时维护生命周期受控索引 | 实际携带者、销毁/归还/切关、空目标及旧任务失效；不能只按“最近对象”替代业务身份 |
| 首屏串行等待 | 列出依赖图，让独立下载、引擎初始化与SDK工作并行；只准备首屏必需数据 | 不绕过账号/云存档核验；临时登录凭证只在内存中短期单次使用，失败/过期回退；记录重试、取消及旧回调隔离 |
| 主页提前建完整关卡 | 分离数据解析/预览和进入关卡时的实例化 | 新玩家、老存档、恢复云档、继续、切关、旧批绘/缓存清理；同时测主页和首次进入关卡，明确延后成本而非宣称成本消失 |

正确性回归覆盖正常完成、失败、中断、复用、重入和切关。池化和缓存可能增大常驻内存，必须同时报告收益和代价。组合优化只支持组合效果；要归因到某一改动，需专项对照或分阶段版本。

### 4. 复测、真实入口与交付

- 按冻结条件重跑N轮，列逐轮原值、中位数、尾部指标、绝对变化与百分比。明确中位数的计算层级和单位；无改善、退步、调度噪声及不支持计数器都如实记录。限帧下平均FPS持平时，不把资源变小改写成FPS提高。
- 同条件构建前后版本，分别报告源文件、Unity data、平台转换包和实际下载字节。冷/热缓存不同不能比较构建或启动耗时；源图片总量包含文档/示例时单列。Editor内存不等于设备RSS，未压缩data不等于CDN传输量。
- 在目标渠道启动实际制品，读取控制台、错误弹窗及网络日志，验证主页出现、真实点击开始、进入关卡和基础交互。**HTTP 200、资源下载、Editor回归、离屏截图或构建成功均不能单独证明可玩。**
- 普通浏览器与微信小游戏是不同运行环境：先检查渠道宏、模板、SDK初始化时序和平台API。需要浏览器预览时明确测试构建边界；不能直接提供微信渠道包后声称浏览器可玩，也不能把模拟登录或广告当作真实服务。修复模板还要检查SDK回调是否早于游戏实例赋值、失败/重试是否能退出等待。
- 真机加载/FPS结论必须有同设备、网络、缓存、温度/电源状态及相同游戏负载的前后记录。仅完成本地测量时，结论限定为本地，列出待验证项，不把用户原先的启动秒数与本机新结果直接相减。
- 交付一份项目报告：基线身份、改动及理由、逐文件策略/例外、N轮原值、构建结果、行为/视觉/真实入口验证、失败记录与剩余风险。原始日志、截图和测试副本留项目输出目录，摘要JSON和报告按项目规则纳管；提交或发布遵循当前授权。

### Memory Profiler 包准备

仅在任务确需 Unity Memory Profiler 包、且本轮授权包含修改项目依赖时使用 `tools/unity/packages/P1MemoryProfilerInstaller.cs`。它没有启动钩子，但显式安装会通过 Package Manager 添加 `com.unity.memoryprofiler@1.1.12`、修改项目依赖并可能下载包；安装前按工作区约定记录包版本、哈希与恢复方法，不把该流程加入普通构建或自动启动。

- **Install**：目标 Unity 二进制以 `-batchmode -executeMethod P1MemoryProfilerInstaller.Install` 调用；不要加 `-quit`。脚本等待异步 Add 请求后自行退出：成功为 0，Package Manager 失败为 1，300 秒超时为 2。失败时保留日志并核对实际包状态，不盲目重复添加。
- **Verify**：`P1MemoryProfilerInstaller.Verify` 同步检查 Package Manager 实际版本及已编译的 MemoryProfiler 程序集，可使用 `-quit`。安装验证不证明 Profiler 能附加目标 Player、采样路径完整或内存结论有效。
- 安装后回读 `Packages/manifest.json`、lock 与包内容身份；卸载/回退需恢复本次改动并在新 Editor 进程回读。包安装、Profiler 可用性、仪器资格和性能结果分属不同证据层。

### 来源与不推广内容

历史性能案例的收益百分比、关卡/种子、池容量、凭证有效期、资源分组和专用脚本均不作为跨项目默认值；只可作为定位线索，当前结论以本工程冻结基线与实际测量为准。

## 配置、表现与性能的有限预检

配置、表现和性能预检见 config、ui 和 qa 模块。工具分析显式数据，不执行源游戏，也不推断实际服务端规则。

### 配置 `config_preflight`

`--contract contract.json --output new-report.json`。契约包含 `schema_version: 1`、`codec: typed-json-v1`、`tables` 和 `references`。

每张表声明唯一 `name/path/authoring/key/fields`。`path` 相对契约文件，不能越过上级；`authoring` 是 `json`、`excel_export` 或 `scriptableobject_export`，后两者表示由该唯一制作源导出的 JSON。工具本身不读取 Excel 公式或 SO 二进制。

字段声明 `name/type`，类型支持 int32、有限 double、bool、string（对应 `int/double/bool/string`）；可选 `array/optional/nullable/min/max`。不将缺失变成 null，不将 null 变成空串，不将大整数偷偷转为损失精度的 double。数组不接受隐式分隔字符串。输出保留原始数值和逐字段 missing/null/value 状态。

只有 `references` 中的 `from_table/field/to_table/key/sentinels` 会触发跨表检查。没有声明的数字不是外键；表达式字符串只是数据，不能执行随机函数来“验证”。本工具与现有 `unity_config_candidate` 的标量原生资源生成器职责不同，不冒充完整业务编译器。

### 表现 `presentation_audit`

`--input capture.json --output new-report.json`。契约包含 `schema_version: 1`、`candidate_sha256`、`run_instance` 和至少两个 `frames`。每帧有递增 `frame`、`phase` 和 `nodes`。阶段为 cold_open/active/closed/reopen/pool_reuse。

Unity Editor 中可在 Play Mode 调用 `Grea.Editor.PresentationSampler.Sample(root, phase, pointer)`，读取真实 Graphic、TMP/legacy 文本、CanvasRenderer mesh/cull、遮罩、raycast、Animator 时间与粒子数。不会强制刷新布局来掩盖首帧问题，也不会重播动画。将多个采样封装为 `PresentationSampler.Capture`，用 JsonUtility 输出到项目证据目录。

节点 ID 包含层级和兄弟索引。动态重排后需由项目适配器提供稳定领域 ID，不能把不同节点硬配成同一对象。`expected_clickable/expected_mask/expected_restart/generation/callback_generation` 是项目明确注入的预期，通用采样器不会猜测。Spine 轨道和项目 Tween 回调需项目适配器补充真实值。

- 检查 active 但 culled、非空文本无 mesh、命中遮挡、缺少预期遮罩、旧生命周期回调、池复用未重播。
- `blend` 默认 unknown。只有明确 alpha 混合才能据 alpha=0 报透明问题；additive/PMA 的 alpha=0 仍可能贡献 RGB。
- 缺失字段表示未观察，不当作 0；节点引用非空和检查无告警不证明屏幕像素正确。
- 最终字体、缩放、动画、交互仍需 Player 截图/逐帧/真实输入验收。采样工具依据 [Unity CanvasRenderer API 源码](https://github.com/Unity-Technologies/UnityCsReference/blob/master/Modules/UI/ScriptBindings/CanvasRenderer.bindings.cs) 读取当前网格，绝不销毁渲染器拥有的网格。

### 性能 `performance_compare`

`--before before.json --after after.json --output new-directory`，输出 JSON 和便于表格查看的 CSV。每个 run 包含 `schema_version: 1`、`candidate_sha256`、`identity`、`samples`、`counters`。

identity 必须含 workload_sha256/device/platform/viewport/quality/seed/input_sha256/measurement；比较时全部一致。每帧声明 frame/phase/focused/valid/frame_ms。phase 为 cold/warmup/steady，分别统计，不能混算。比较要求阶段样本数相同；任何失焦、无效帧、非有限值均拒绝作为优化结论。

counter 使用 `{supported, value, unit}`；不支持的值必须为 null，不能填 0。报告为 mean/p50/p95/p99 和稳态百分比变化，分位数采用 nearest-rank。小样本只描述本次测量，不证明统计显著性。工具不自动认定达标，不降低画质、不限制怪物数、不把不同种子/输入或 QA 配置混成优化前后。

### 当前边界

版本、provider 和现场回读结论以当前 registry 与项目证据为准；本工具不携带项目验收结果。未采集的目标平台和游戏仍是未验证；这些工具不能自动签发游戏验收通过。

CSV 输入使用规范列 `frame,phase,focused,valid,frame_ms`，bool 必须为小写 true/false；用 `--before-metadata` / `--after-metadata` 明确提供各自 JSON 身份和计数器状态。不会自动猜测项目 CSV 的毫秒/纳秒单位和冷启动边界。

<!-- grea:tool config_preflight -->
<!-- grea:tool presentation_audit -->
<!-- grea:tool performance_compare -->
<!-- grea:path tools/unity/framework/packages/com.grea.framework/Editor/PresentationSampler.cs -->

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| Spine 运行时 | 骨骼动画运行时 | <https://github.com/EsotericSoftware/spine-runtimes> |
| TextMeshPro | 文本渲染 | <https://docs.unity3d.com/Packages/com.unity.textmeshpro@latest> |
| Unity Memory Profiler | 内存分析 | <https://docs.unity3d.com/Packages/com.unity.memoryprofiler@latest> |
| pngquant | PNG 量化 | <https://pngquant.org/> |

GREA 仓库脚本（[konanw/GREA](https://github.com/konanw/GREA)，`v2.0.0` 版本）：

- [`tools/unity/framework/packages/com.grea.editor/Editor/PresentationSampler.cs`](https://github.com/konanw/GREA/blob/v2.0.0/tools/unity/framework/packages/com.grea.editor/Editor/PresentationSampler.cs)
- [`tools/unity/packages/P1MemoryProfilerInstaller.cs`](https://github.com/konanw/GREA/blob/v2.0.0/tools/unity/packages/P1MemoryProfilerInstaller.cs)

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。

## 相关文档

- [Unity 重构与资源迁移](Unity重构与资源迁移.md)
