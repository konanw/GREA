# Unity 动画、特效与事件时序

> **用途**：规定完整流程与状态调度、奖励表现、播放问题检查链、动画写入所有权、特效排错和材质替换。  
> **何时阅读**：处理动画、特效或事件时序问题时阅读。  
> **所属技能**：`grea-develop`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 命令与工具

本页涉及的 GREA 入口如下。“说明”列摘自命令帮助、核心操作合同与工具登记（保留英文原文）；参数以 `grea commands <模块> <动作>` 或 `grea system describe-tool` 的实际输出为准。

| 入口 | 类型 | 说明 |
| --- | --- | --- |
| `compare_events`（`grea system describe-tool`） | 登记工具 | raw floats / JSONL / explicitly trusted Laya parser |
| `video_sheet`（`grea system describe-tool`） | 登记工具 | See helper --help |
| `grea anim reference` | 模块命令 | Sample source animation data (Cocos Creator 2.x clip, cc.tween/cc.Action timelines) frame by frame |
| `grea anim extract-tweens` | 模块命令 | Extract cc.tween chains and runAction trees from source JavaScript as tween descriptions |
| `grea anim compare` | 模块命令 | Compare a reference series with Player node states (capture-sequence track) frame by frame |

> **何时读**：动画、粒子、Spine 或 Shader 表现与原版不同，特效"导入了但没播放"，或命中、结算、奖励的时序与原版不一致时。
> **读完产出**：从请求到画面的引用链检查记录、事件时序对照（命中 → 表现 → 移除 → 完成）、动画写入所有权说明、按阶段截取的录像或关键帧证据。

工具推荐：`video_sheet` 默认按近似时间抽样；需要逐帧检查时使用 `--source-frames --timestamps-output` 保存解码帧 PTS，与原录像逐帧对照。`compare_events` 对齐已有事件记录中的命中与结束，PTS 不等于输入事件时间；粒子与 Spine 由 Unity 回读和真实画面核验。入口和限制见 [工具清单](../../grea/references/工具调用与证据契约.md)。

本页给出通用检查方法；对象、参数和时长由当前游戏的原代码与录像确定。历史返工案例只作定位线索，不作为当前参数或验收结论。跨引擎项目用 Unity 原生组件（Animator、补间插件、ParticleSystem）得到原版的结果，映射见[Cocos 映射](../../grea-recover/references/Cocos到Unity映射.md#动画补间与特效)。

## 完整流程与状态调度

1. **补全流程证据**：录像覆盖从触发到结算结束的完整过程，记录阶段、轮数和时长。
2. **区分三类问题**：流程（阶段缺失或顺序错）、状态调度（实时推进还是预计算后串行播放）、渲染（画面错）。先判断类别，再决定改参数还是改结构。
3. **对齐生命周期**：可再次触发的对象，同时恢复其生命周期、候选扫描、并发关系和完成条件；退出条件以原代码为准。
4. **结构差异单独修**：原版实时推进而复刻预计算时，修正推进方式本身；调整单个时钟或粒子只解决局部。

动画与补间还要记录原实现使用的时间口径（`deltaTime`、`unscaledDeltaTime`、固定步进或显式时钟）、`timeScale` 变化时的推进方式，以及完成/取消回调由谁拥有。不可为“看起来一样”擅自换时钟或改时间缩放；逐段对照真实轨迹的起点、中间态、终态和中断路径。后台失焦、暂停、切关及退出分别按原行为验证，恢复焦点不应重放已取消的旧操作。

完整检查步骤见 [完整流程与调度检查](开发模式与实施流程.md#完整流程与调度检查)。

## 引导目标、输入与保存时序

- **目标追到原注册对象**：从原逻辑的 UI 注册、恢复 Prefab 节点及实际实例建立对应关系，核对真正接收点击的对象。外观相似的状态图标不能代替操作按钮；动态节点在对应界面渲染后注册，离开时清理。入口和跨界面切换后重新核对目标仍可见、可达且处于正确层级。
- **目的地决定操作归属**：拖到一个具体库存或功能入口时，沿该入口的原意图提交并核对实际目的地。不能仅因物品也符合另一系统资格就隐式改送其他容器；分别验证原入口、替代入口、成功状态及退出恢复。
- **显示不等于就绪**：原逻辑等待的 Promise、补间、遮罩移动和完成后延时都要接到真实完成回调。先安装条件监听并准备点击拦截，再开放输入，不能在只赋值目标或刚开始播放时就确认呈现完成。等待事件不得因快速点击关闭界面而永久丢失。
- **输入门分别拥有**：弹窗自身入场动画与引导准备各自持有输入门，全部就绪才允许操作。一方完成不能覆盖另一方的禁止状态；前往、确认和关闭等真实按钮都要受门控制。以快速点击、正常点击、取消和重入验证，不仅检查遮罩颜色。
- **读取实际窗口状态**：常驻控制器仍激活不代表其窗口打开。无弹窗条件、输入恢复与下一引导应读取实际窗口根或明确的打开状态；逐一验证关闭、场景切换及冷启动，避免误判后长期等待。
- **区分业务空闲与界面停稳**：领取成功或没有待提交命令，不代表延时滚动、重排或惯性已经结束。自动输入应观察原调度任务和滚动速度，等实际布局停稳后再露出并重新定位目标；只读测试观察不改变原回调、滚动位置或奖励行为。
- **覆盖整段引导矩阵**：按正式解锁、可操作材料、关键步、过期条件与下一阶段列出完整路径。配置解析、首个手势或某个后期前置通过，不能证明整段已接通；资源不足要走完提示、返回取得资源、再次进入和最终结果。
- **业务提交与游标保存分别恢复**：两次提交之间退出时，只能依据已确认状态和回执证明该关键步确已完成，再经正常权威入口补存游标；不重放已扣费、产出或领奖命令。原版已有记录的跳过规则与复制端补存分开记录。同一失败状态不反复启动引导或刷日志，等待状态修订或明确重试。

## 奖励表现与流程边界

- **四个量分开**：奖励资格、已确认奖励、屏幕计数和最终存档分别维护。视觉数量从已确认奖励派生，奖励只由业务层发放。
- **动画参数来自事件**：沿实际接受的奖励事件给动画传入来源位置、金额和时间；发射数量追到实际循环和调用参数。
- **飞行闭环逐阶段核对**：散开、转向/加速、终点、逐个计数、声音和完成屏障。进入结果页、跳过、退出和切后台时按原版生命周期收尾，验证不重复到账、不遗留帧循环、等待都能完成。
- **入口分别验证**：首次进入、已有存档、未完成关卡、正常回主页是不同入口；资源不足按"尝试 → 提示 → 返回 → 再次进入"的完整路径验证，失败时不扣资源、不推进任务，重复点击只提交一次。
- **平台回调定义四种结果**：广告、分享、云存档分别定义完成、取消、不可用和重复回调。获授权的离线自动领奖走同一完成入口并标为离线策略，见 [原生转换规范](../../grea-recover/references/跨引擎原生转换规范.md#平台-sdk)。

## "导入了但没播放"的检查链

1. **请求解析到对象**：对照源资源标识、导入后名称、目录与运行注册表；使用显式映射，歧义时报错，关键特效缺失时记录错误。
2. **对象实例化并发射**：记录请求次数、活跃实例、粒子数、发射器启用和生命周期。粒子计数为 0 时，状态记为"未接通"。
3. **关键帧推进**：序列帧区分常量、随机常量、曲线、随机曲线，核对帧数归一化、循环、起始帧和图集方向；size/color/alpha/rotation 曲线、重力、限速和模拟空间分别验证。
4. **消失与命中对齐**：追踪命中 → 表现 → 缩小/碎裂 → 移除 → 计数/完成；原版完成回调晚于命中时，等回调后再隐藏和结算。原代码中的短时补间按其时长恢复。
5. **复用与清理完整**：池化对象在取出前复位粒子、颜色、缩放、旋转、锚点和计时状态；分别证明暂停、切关和销毁后无残留、无重复扣减。

### 动态骨骼模型的运行装配

角色 Prefab 存在不等于已进入战斗。先沿实际角色/外观/武器配置定位模型，再核对实例创建、动画控制器、骨骼数据、挂件绑定点及相机空间。离线开发外观应标明来源选择，不冒充账号默认装备。

Spine 等动态网格组件可能在源 Prefab 中没有 Mesh 或材质，动画控制器也可能由业务运行时赋值。不要仅凭这些空引用判断资源丢失或重导 Prefab：在原生实例上使用已采用运行时初始化，并采样来源动画，检查生成的顶点、材质、拆分渲染器和挂点。拆分渲染器的空段与有内容的段分别判断；保留部件内部排序，在实际画面验证角色与场景排序。

业务权威状态与表现采样分开。手动按战斗时间采样动画时，应明确关闭哪个自动更新者，保留骨骼和挂点所需的更新链，避免动画按帧时间偷偷推进。至少覆盖实际入口中的待机、动作、暂停中间姿态、恢复及退出重入；原生网格检查不能替代 Player 可见性和截图审阅。

把世界骨骼下的挂件改为 Canvas 显示时，先核对来源的完整父链与变换顺序。跟随组件能跟位置和旋转，不代表保留了祖先缩放、反射或剪切；只读本地缩放或无符号世界缩放可能漏掉镜像。采样实际骨骼矩阵及行列式，核对跟随组件的具体选项。需要分解矩阵时，先证实当前动画样本没有未处理的剪切；保留来源父链或等价仿射变换，不能以手调挂件大小近似继承缩放。

挂件基础节点、武器节点和渲染器子链分别应用来源参数，区分来源公式使用的是 `SpriteRenderer.size`、Sprite 逻辑矩形还是保留网格；裁切后的 Sprite 矩形不能代替原渲染器尺寸。世界单位转 Canvas 单位只换算一次，并保留源支点、局部旋转、颜色、网格和 UV。原生读回与实例采样核对装配，实际 Player 再验证外观切换、动作中跟随、枪口或其他事件挂点、业务结果及重入；界面换图不能代替权威状态和实际效果已切换的证据。

移动发射器与静止特效不能默认使用同一种粒子重采样方式。每帧在当前位置从头模拟整个年龄，会把世界空间粒子的历史发射点重置，破坏弹道尾迹。检查来源 simulation space、移动与旋转，再按权威经过时间增量推进需要保留历史的粒子；暂停不推进，重开销毁旧实例。静态点特效可以独立采用绝对年龄采样。原生发射检查、实际飞行截图和原版尾迹一致性分别验收。

## 可打断反馈与动画写入所有权

- **保留稳定基态**：重复触发的缩放/弹跳从稳定基态或专用反馈子节点开始；重播前取消旧反馈并复位，基态随业务状态（升级、动态缩放）更新。
- **用操作代次让旧动画失效**：可并行的连续操作从当前可见姿态续接；用 generation/操作 ID 判断，只有当前操作写最终位置、解除忙态和发完成事件。扣费、领奖等事务回调按事务规则处理，不随表现一起丢弃。
- **一个 Transform 一个写入者**：补位、揭示、上架、翻转等动画可能同时写同一对象；定义当前写入者、交接和取消方式，并检查中段而不只检查终态。
- **外观从同一状态派生**：隐藏、揭示、高亮等状态影响的所有部件（主体、数字、附属件）从同一可见状态派生，并随状态更新。
- **序列帧使用固定画布**：保持稳定的锚点；表现调整不改变一次性采集、奖励与完成回调。
- **中断与失焦可收口**：暂停、失焦、关闭、换关、对象回收和连续新操作分别规定旧动画是暂停、取消还是续接；取消后清除旧回调与循环，只有仍有效的操作代次能提交最终姿态或释放忙态。验证被打断的真实中间姿态及恢复路径，不能只验证最终静止截图。

## 动画数据逐帧对比（无原版录屏）

没有原版录屏时，以原版动画定义为参考做帧级对比：Cocos Creator 2.x 的 AnimationClip、原版脚本里的 `cc.tween` / `cc.Action` 参数。流程分三步：探针逐帧记录 Player 节点状态，`grea anim reference` 按原版运行时语义采样参考序列，`grea anim compare` 对齐并逐帧比较。有录屏时另用 `grea ui frame-compare` 比像素，见[确定性逐帧截取与帧对比](Unity界面还原与输入交互.md#确定性逐帧截取与帧对比)。

### 1. 逐帧节点状态

探针 `capture-sequence` 加 `track` 后，每帧在截图的同一时刻写 `state-NNNNN.json`（序号与 `frame-NNNNN.png` 相同）：

```python
session.capture_sequence('popup-open', frames=90, fps=60,
                         click='Canvas/UIRoot/HUD/ShopButton',       # 可选：探针指针点击，释放被处理的那一帧开始
                         track=['Canvas/UIRoot/WINDOW/ShopWindow'],  # 记录整棵子树；'=<路径>' 只记该节点
                         members=['ImportedAnimationPlayback.CurrentClip.Name'],  # 可选：组件成员（反射读取）
                         images=False,                               # 只记状态，不写 PNG
                         time_scale=1, pace=True)                    # 可选：固定 timeScale；每帧实时至少 1/fps
```

每帧顶层字段：`index`、`frame`、`time`（Time.time）、`unscaledTime`、`real`（realtimeSinceStartup）、`timeScale`、`tweens`（DOTween 正在播放与活动补间数 `[playing, active]`，工程无 DOTween 时为 null）、`nodes`。节点字段（未激活的节点也记录）：

| 字段 | 含义 |
| --- | --- |
| `p` / `on` / `vis` | 路径（同名兄弟加 `#k`）、activeSelf、activeInHierarchy |
| `lp` / `ap` / `sc` | localPosition、anchoredPosition、轴心的屏幕坐标（像素，原点左下） |
| `s` / `rz` / `sz` | localScale、局部 Z 旋转（-180..180，逆时针）、RectTransform 尺寸 |
| `a` / `ea` / `cg` | 自身透明度（节点 CanvasGroup，否则图形或 SpriteRenderer 颜色 alpha）、有效透明度（图形 alpha × CanvasGroup 链）、CanvasGroup alpha |
| `col` / `spr` / `fill` | 图形颜色 RGBA（0–1）、Image/SpriteRenderer 当前 sprite 名、Filled 图片的 fillAmount |
| `anim` / `ctrl` | 旧版 Animation 当前片段、归一化时间与秒；Animator 第 0 层片段、状态哈希、归一化时间、updateMode |
| `tw` / `m` | 以该节点（或其组件、Transform）为目标的播放中 DOTween 数；`members` 的值 |

由代码打开、没有按钮的窗口或特效，用 `invoke='<命名空间.类型.方法>'`（项目 QA 钩子，字符串参数放 `invoke_args`，与 `click` 互斥）代替点击：钩子在首帧前一帧调用，异步钩子不等待完成，回执记录 `invokeCompleted` 与 `invokeResult`。窗口实例名在打开前未知时，`track` 写窗口层容器路径，再在对比时用 `--map` 的 `re:` 匹配。

场景步骤写法：`{"id":"open","action":"capture-sequence","frames":90,"fps":60,"target":"<点击路径>","track":["<窗口路径>"],"images":false,"pace":true}`，可选 `members`、`timeScale`、`unscaledClock`、`invoke` 与 `invokeArgs`（替代 `target`）。

按 unscaled 时间推进的动画：`captureDeltaTime` 只固定游戏时间。写 PNG 时每帧真实耗时约 0.04–0.07 秒，unscaled 驱动的补间、Animator（UnscaledTime）和 Spine 会比游戏时间跑得快。处理办法依次为：

1. `images=False` 加 `pace=True`：不编码图片，每帧真实时长补足到 1/fps，unscaled 时钟平均约等于游戏时钟（实测 60 fps 时 `unscaledDeltaTime` 平均 0.0168 秒，单帧在 0.010–0.035 秒间波动；偏差见各帧 `unscaledTime`）。
2. `unscaled_clock='dotween'`（隐含 pace）：采集期间打开 DOTween 的 `useSmoothDeltaTime`，并把 `maxSmoothUnscaledTime` 设为 1/fps，使忽略时间缩放的 DOTween 补间每帧恰好前进一步；结束后恢复。此时按缩放时间推进的 DOTween 补间改读 `Time.smoothDeltaTime`，它在固定步长下收敛到 1/fps。
3. 对比时用 `--clock unscaled`，按每帧记录的 `unscaledTime` 取参考值，不要求两种时钟一致。

只读 `Time.realtimeSinceStartup`、系统时钟或自行计时的代码不受以上设置影响，记为局限。

### 2. 参考序列

```sh
grea anim reference --out <输出目录> --clip <剪辑.json>
grea anim reference --out <输出目录> --manifest <恢复目录>/source-manifest.json --clip-name Anim/Window/open --root Panel --fps 60 --duration 1.2 --speed 1 --wrap-mode normal --repeat-count 1 --clip-start 0
grea anim extract-tweens --js <原版脚本目录>/Popup.js --context <原版脚本目录>/BaseEffect.js --out <输出目录>
grea anim reference --out <输出目录> --tweens <输出目录>/anim-tweens.json --chain Popup:0 --param this.tweenTime=0.3 --target this.node=. --fps 60
```

- **剪辑输入**：`--clip` 接受剪辑对象、序列化实例数组或 `{instances, root}` 文档；`--manifest` 加 `--clip-name` 从恢复的 `source-manifest.json` 中取剪辑（sourceId、uuid、逻辑路径或其结尾、剪辑名；重名时报出候选），并用其中的 `cc.SpriteFrame` 把 uuid 转成 sprite 名（`--sprite-names` 可补充）。
- **剪辑语义（Creator 2.4 运行时）**：关键帧 `frame` 为秒；`curve` 决定到下一帧的插值：`linear`、`constant`、`cc.easing` 名称、`[x1,y1,x2,y2]` 时间贝塞尔。数值、向量、颜色插值（颜色通道按 8 位截断），active 与 spriteFrame 保持前一帧。`wrapMode`（Normal、Loop、PingPong、Reverse、LoopReverse、PingPongReverse）、repeatCount 和 speed 按 `getWrappedInfo` 计算；事件按时间列出。属性拆成标量：`x`、`y`、`scaleX`、`scaleY`、`angle`（`rotation` 取负）、`opacity`、`color.r/g/b`、`width`、`height`、`active`、`spriteFrame`、`fillRange`；其他组件属性以 `<组件>.<属性>` 列出，读不懂的值记入 `unsupported`。
- **补间描述**：`{"tweens":[{"id","target"|"node","start","initial":{...},"steps":[...]}]}`。步骤包括 `to`、`by`、`set`、`delay`、`call`、`parallel`（`branches`）、`sequence`、`repeat`（`times`）、`repeatForever`、`bezierTo/By`（`c1`、`c2`、`to`）、`jumpTo/By`、`scaleBy`、`rotateTo/By`（与 2.x 一致按顺时针）、`show`、`hide`、`removeSelf`。`easing` 取 `cc.easing` 名称、`cc.ease*` 工厂名，或 `{"fn":"easeIn","rate":2}`、`{"fn":"easeElasticOut","period":0.3}`、`{"fn":"easeBezierAction","p":[...]}`，也可按属性分别给出。`initial` 未给出的属性起点未知，参考值写成 `values + startWeights × S`（`startUnknown`），对比时用 Player 在对齐起点的值求出 S。
- **脚本提取**：`extract-tweens` 读编译或压缩后的单类脚本，识别 `cc.tween(...)` 链与 `runAction(...)` 动作树，记录目标表达式、所在方法、步骤、紧邻其前赋给目标的初值（如 `this.node.scale = ...`、`setScale`、`setPosition`）。字面量、简单算术及 `--js`/`--context` 文件中唯一的类字段默认值会被求值，来源写在 `resolved`（序列化值或调用方传值可能不同）；其余写成 `{"unknown": "<表达式>"}` 并列入 `unknowns`，由 `--param 表达式=值` 填入。`--target 表达式=节点路径` 给补间目标命名；剪辑节点以 `.`（或 `--root`）为根。
- **输出** `anim-reference.json`：`fps`、`frames`、`duration`、`sources`、`tracks`（`node`、`property`、`type`、逐帧 `values`、可选 `startWeights`、`timing` 开始/结束帧）、`events`、`unsupported`、`notes`、`activity`（整体开始与结束秒）。

### 3. 对比

```sh
grea anim compare --reference <参考目录>/anim-reference.json --test <采集目录> --out <输出目录>
grea anim compare --reference <参考目录>/anim-reference.json --test <采集目录> --out <输出目录> --root Canvas/UIRoot/WINDOW/ShopWindow --map '{"Panel/title":"re:/title$"}' --align start --test-start 4 --search 120 --clock game --tolerance position=2,scale=0.02,angle=1,opacity=8 --position local --position-mode relative --alpha own --properties scale,opacity --tail 0.2
```

- **节点映射**：依次使用 `--map`（参考节点 → Player 路径，`re:` 前缀为正则）、`--root`（参考 `.` 即该路径，`a/b` 即 `<root>/a/b`；缺省取采集里唯一的 `track` 根）、按路径结尾唯一匹配（多个候选时取最短并标为 `name-ambiguous`）。
- **对齐**：`--align motion`（默认）让 Player 第一次运动（已映射节点的属性变化超过容差的 1/4，节点出现本身不算）对上参考的第一次运动，只吸收触发延迟，形状与时长差异仍可见；找不到运动时退回 auto。`--align auto` 在 Player 前 `--search` 帧（默认 120）中找归一化偏差最小的起点（会把起点滑到最像的位置，可能掩盖开头的时序错误；结果同时作为 `autoStart` 报出）；`--align start` 由 `--test-start` 指定。Player 第 k 帧在 `--clock` 时钟上距起点的秒数决定配对的参考时刻：`game`（默认，Time.time）、`unscaled`、`real` 或 `index`（帧号 / fps）。参考在两帧之间线性插值，离散值取前一帧。
- **默认容差**：位置 2（节点本地单位）、缩放 0.02、角度 1°、透明度 8（0–255）、颜色 8（0–255）、尺寸 2、fill 0.02、其他 0.01；active 与 sprite 不一致即超差。`--position-mode relative`（默认）先去掉源与 Player 位置的常量偏移（如 Widget 布局造成），偏移写在 `positionOffset`。opacity 默认对节点自身透明度，`--alpha effective` 对有效透明度。
- **输出** `anim-compare.json`：`mapping`、`alignment`（起点、得分、对齐曲线）、`summary`（各状态数、参考与 Player 动画时长及差 `durationDiff`、最差轨道、`playerChangingAtCaptureEnd`；一条轨道都没比上时状态为 `not_checked`，不是 `passed`）、`tracks`（每节点属性的最大偏差及出现帧/时刻、平均偏差、超差帧数、`resolvedStart`、`status`）、`timing`（每节点属性运动开始/结束的参考与 Player 对照，差值以秒和参考帧计，用于发现顺序与时长错误）、`events`；`frames.csv` 为逐帧表；`plots/` 每条轨道一张曲线图（蓝为参考、橙为 Player、浅蓝为容差带、红线为最大偏差处）。有超差、未映射或缺失的轨道时状态为 `issues`；剪辑里指向原版预制体中本就不存在节点的路径（Cocos 运行时静默跳过），核实后用 `--allow-unmapped` 不计入状态。

局限：参考来自动画定义而非画面，父节点透明度级联、Widget/Layout 重排、动画期间其他代码对同一属性的写入、引擎首帧时机（例如动作首帧不推进）都不在参考内，需从时序摘要和曲线判断；补间起点、运行时计算的参数和序列化覆盖值需人工确认；Spine 骨骼动画不在本工具范围内（官方运行时播放，按需另行逐帧核对）；位置以节点本地单位比较，前提是转换保持设计分辨率与节点层级。

## 特效排错顺序

黑块、缺图、错位或节奏错误时，先追完整引用链，再修改效果：

1. 对象是否使用正确的材质、Sprite、图集页、UV/旋转和裁切。
2. alpha 是否保留；原 Shader 是普通透明、预乘还是加法混合。按混合方式修正材质，保留原像素。
3. 像素与世界单位是否混用；父变换、Camera、发射空间是否重复应用；镜像与排序是否正确。
4. burst、delay、lifetime、连续发射、速度、重力、size/color 曲线是否按源数据采样。
5. 父子发射器是否重复遍历；效果是否在正确事件启动、暂停、结束和销毁。

修复使用原始纹理。投影方式与 Unity 材质不同的部分，用实际画面对照确认效果。

预乘（PMA）或加法图集出现透明矩形、条纹时，回读 `TextureImporter.alphaIsTransparency`。该选项会扩散透明像素的 RGB；使用源 RGB 的混合可能把扩散结果画出来。对 Default 纹理保留源 RGBA，先单独关闭颜色扩散并用同一动画帧原生对照，再构建 Player 验证。普通 Sprite 的既有导入规则单独保留。图像导出与静态资源补齐的新 Default `.meta` 默认关闭此选项；已有 `.meta` 不自动迁移，受控重导需保留 GUID、源图哈希和前后设置。记录压缩及色彩空间，不能将源 PNG 未改称作 GPU 像素逐字节一致。

## 材质替换与 UI 粒子合成

- **替换材质或 Shader 前**列出业务实际访问的属性、关键词和机制状态，对当前使用的 Shader 回读，并从每个真实机制入口触发验证。
- **UI 粒子分两段检查**：先确认粒子本身输出正确，再检查 Canvas 合成（激活根节点、Camera/RenderTexture 范围、alpha 混合、色彩空间、遮挡）。原始输出正确而最终被遮挡时，修合成链。
- **挂件按来源分支创建**：沿调用者、配置筛选和实际参数核对界面/战斗、前景/背景及条件创建。模型配置有特效编号，不代表所有场景都应创建；界面预览有挂件，也不能据此给战斗追加特效或伤害。覆盖切换、卸下、重入及独立冷启动，验证适用入口实际播放、排除入口没有残留。
- **空材质节点与绘制节点分别记录**：原 Prefab 可能保留没有材质的粒子节点。先回查原件及子层级，再区分来源空节点、依赖缺失与实际绘制器，不给空节点补默认材质。记录总粒子系统、带材质的绘制器、实际粒子与生成顶点；仅有发射计数不能证明 Canvas 已显示。
- **Canvas 合成保留内部排序与完整变换**：记录挂件相对模型的排序及各渲染器内部顺序。需要独立绘图节点时，将采样网格从来源节点准确换算至目标绘图节点，保留单位、反射、相机、材质及 UV；不要为调整绘制顺序改动原粒子父链。检查源层级/材质保持、动态跟随和实际连续帧，再与同状态原版对照；目标帧有变化不等于原版时序已一致。
- **同帧多事件的音效**：核对去重的作用域与完整事件集合，覆盖不同移除顺序、跨帧连续触发和声音关闭；事件日志、有效样本、可听效果分别报告。

## 音量偏好与播放验证

- 先沿实际 Bootstrap 和已采用资源读取配置。恢复总目录中存在一张表，不代表 Player 的启动目录已经引用它；原生预检使用实际启动目录及其依赖。音频设置键与 clip 路径分别读取，不以设置键的文件名推断实际 clip。
- 从来源确认音乐、普通音效、语音的分类、默认开关、倍率和静音语义。资源倍率与用户倍率分别保存，只应用一次用户倍率；静音保留滑条值。核对现有播放、新建音源和换场景后的音源，不把保存偏好等同于播放已改变。
- 一次完整用例覆盖真实入口、滑条与开关、即时音源状态、关闭重入、实际播放、返回和独立冷启动。冷启动比对偏好字节和旧业务收据，随后用新建音源验证已保存的倍率。原版未恢复的默认项显式留缺，不用候选构造器以外的猜值填齐。
- DSP 样本用于区分该 Player 的有信号与静音，须记录采样位置、阈值和稳定时段，等待已缓冲声音结束。它不能证明用户扬声器、人耳听感或原版音质一致；控件状态、音源参数、DSP、听感分别报告。
- 显示开关只影响表现层。暂停时核对 tick、随机流、射击与命中保持；隐藏数字后恢复游戏，验证实际生命仍减少且没有新增数字，再开启显示观察新命中。分类密度和全隐藏的例外按来源核对，不由一个比例字段猜测抽样、尺寸或并发算法。

## 完成条件

- 每个修复的表现有触发事件、开始/中段/结束三处画面证据，与原版同状态录像对照。
- 事件时序（命中、移除、完成、奖励）与原版轨迹一致，或差异登记为缺口。
- 复用、暂停、切关、销毁后无残留和重复结算。
- 结果按 [分层验收](../../grea-test/references/测试验收与结果交付.md) 记录；跨引擎项目同时通过 [原生可维护门](../../grea-test/references/测试验收与结果交付.md#原生可维护性跨引擎转换)。

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| Spine 运行时 | 骨骼动画运行时 | <https://github.com/EsotericSoftware/spine-runtimes> |

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。

## 相关文档

- [工具调用与证据契约](../../grea/references/工具调用与证据契约.md)
- [Cocos Creator 到 Unity 映射](../../grea-recover/references/Cocos到Unity映射.md)
- [开发模式与实施流程](开发模式与实施流程.md)
- [跨引擎原生转换规范](../../grea-recover/references/跨引擎原生转换规范.md)
- [测试验收与结果交付](../../grea-test/references/测试验收与结果交付.md)
