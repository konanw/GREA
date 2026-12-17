# Unity Player 批量 UI 验证骨架

已在真实 macOS Development Player 验证的可采用源码，不是自动安装器或新增CLI命令。运行时由项目显式采用并构建；Windows、其他引擎和操作系统原生输入未由此骨架证明。

## 采用边界

- [PlayerScenario.cs](PlayerScenario.cs)与[PlayerScenarioRunner.cs](PlayerScenarioRunner.cs)为通用代码，命名空间`GameValidation`，以`UNITY_EDITOR || DEVELOPMENT_BUILD`隔离，实际执行入口拒绝Editor及非Development Player。
- 放入项目指定的测试运行程序集，引用Unity Input System、uGUI、TextMeshPro；项目已有这些依赖时复用锁定版本。[PlayerScenarioContractTests.cs](PlayerScenarioContractTests.cs)仅放入NUnit EditMode测试程序集，不纳入普通运行程序集。
- 项目自己实现`IPlayerScenarioAdapter`，在`AfterAssembliesLoaded`时设置`PlayerScenarioAdapter.Current`：`Resolve`只返回真实控件的RectTransform；`Read`和`Observe`只读实际UI/业务投影；`ValidateEnvironment`核验隔离实例、账号、服务端和测试权限。任何前置初始化、业务命令、存档写入或奖励注入都不进入适配器。
- 同一场景的选择器应唯一；控件点击通过虚拟鼠标→InputSystem→EventSystem，禁止换成`Button.onClick.Invoke`。运行器将目标区域与视口、父级裁剪区域相交，在可见部分最多检查9个候选点；只有正常射线首命中该目标或其子节点才输入，完全遮挡时失败；点击步骤保持当前视口。需要滚动时使用显式滚动步骤，所有输入均受现有遮罩与命中规则约束。

## 启动前预检

[validate_scenario.py](validate_scenario.py)是只依赖Python标准库的只读预检模块，可与上述运行时一起采用；调用`validate(data)`或运行`python3 validate_scenario.py <scenario.json>`。外层批处理须在启动任何服务或Player之前验证整批用例，启动器应验证并冻结同一份输入字节。步骤ID只允许字母/数字开头，后续字母、数字、下划线或连字符，最多80字符；条件名可含点号，但不能直接用作步骤ID。

点击失败若提示可视范围内没有可命中的点，结果会记录裁剪后中心的屏幕坐标和按 EventSystem 顺序排列的前五个命中对象路径。用它定位整行热区、模态遮罩和内嵌按钮的覆盖关系。在同一业务状态下复测点击，核对详情按钮只打开详情，整行操作仍按原条件提交。窗口内外另查正常输入、返回和持久化结果。

预检拒绝非法/重复ID、非有限时长、越界动作次数和缺少必需字段，保留原字符串大小写，不修改用例。它只验证输入合同，不能证明选择器存在、控件可点击或业务通过；Player继续执行自己的完整运行时校验。该模块与采用版本的`PlayerScenario.cs`一起维护，不静默替换项目已有合同。

按原图把同一滚动列表拆成首页和子页时，在用例生成器中补上实际入口点击、可见页面身份和返回操作。先从首页分别进入受影响的子页，核对选中对象，再走一次产生真实业务结果的分支。返回首页、关闭重入和冷启动时读取玩家可见的计数或领取状态，并与持久结果核账。保留旧构建及其冻结用例，新构建冻结迁移后的用例。原图只覆盖首页时，首页对照图与各子页的业务验证分别登记，子页继续收集同状态画面。

同一长链还须固定外层规划器、持久状态读取器和 SQL 核账器的执行版本与依赖资源。编译工具先从固定源码构建并记录可执行文件哈希；解释工具保存脚本及导入闭包。并行修改工程源码时，在途批次仍调用固定工具。若工具构建或环境读取失败，保存已提交业务前缀及工具失败证据，修正工具后接续；该失败不等于游戏业务失败，也不授权重放已经提交的操作。

多阶段编排可采用[freeze_scenario_batch.py](freeze_scenario_batch.py)。输入为阶段列表、每阶段的场景/附属JSON路径和相应校验函数；校验函数遇非法内容须抛出异常。全部阶段读取和校验后才创建新证据目录，保存原字节、来源及冻结路径和 SHA-256。后续生成器改写来源不会影响在途批次。调用方仍须校验阶段数、各业务字段和目标实例，不能将冻结清单当成实际运行证明。

```python
from freeze_scenario_batch import freeze_batch_inputs
from validate_scenario import validate

batch = freeze_batch_inputs(evidence_dir, phase_files, {"scenario": validate})
for i in range(len(phase_files)):
    inputs = batch.phase(i)  # 启动本阶段前复核全部冻结副本
    executed_copy = launch_and_record(inputs["scenario"])  # 项目启动器
    batch.verify_copy(i, "scenario", executed_copy)
```

如有拒绝请求或原请求重放，把对应字段及验证器显式加入同一调用；使用前通过 `batch.path(i, field)` 取校验后的副本。已消费的业务前缀另行核账，接续须在新的证据目录中生成剩余操作。本模块不启动应用或服务，不处理凭据、发奖或数据库。

冷启动前若有正在计时的物品或任务，记录其正式截止时间。恢复后按服务端时钟和规则计算允许的变化，逐字段核对角色、原回执与资产账。一次正常的到期结算可能推进存档版本。将这次事务和后续无操作同步分别核对，再用原请求重放检查有无重复发放。

验收仓库转盘面等跨容器操作时，可用旧包真实领满格位，并保留仓库余量。升级后通过玩家输入腾位、再次取出，逐笔核对两个容器的余额和每个受影响格位。合成同时记录起点、终点、投入、产物及相邻格变化。重放原请求之后，冷启动逐格比较。若本地待发记录正确而服务拒绝，检查正式网络编码器实际发送的指令字段，再从数据库已提交的位置接续。

将原版资源列为某功能的前置时，沿按钮、请求、回执和开窗调用核对触发条件。同名窗口若属于独立结算流程，保留其原资源追踪与证据，并在当前功能记录实际使用的资源。

限时分阶段活动可以用同一角色验证整轮效果。让实际玩法解除入口限制并产生积分，保留一笔尚在进行的业务和一个空闲对照。每次领取都核对效果作用的对象、原定结束时间、可取用产物和下阶段目标。再用有未领进度的轮次跨过到期时间，检查冷启动后的清零行为；临近外层活动结束时开最后一轮，核对实际截止时间。进度条除检查数值外，应查看零进度和满进度截图，确认素材的填充模式确实随数值变化。

重放拒绝请求时保存两次原始响应，逐字段比较业务结果。若协议为每次 HTTP 交付附上新的服务时间，只将这个明确定义的传输字段排除在相等比较之外，仍校验其格式。用持久化回执 ID、完整角色状态和资产账核对两次响应属于同一次结算。

显式初始化的进度活动应在同一账号上先完成一次真实事件，再初始化并确认初始进度。初始化后重复这类事件，按正式配置复算增量，把事件 ID 与业务回执、奖励行和资产流水对应起来。最高等级规则还需紧跟一次较低等级事件，核对最高值保持。若有只领奖的宽限期，留一档到宽限期内领取，另一档留到截止后重新申请，分别检查回执、资产与冷恢复。

滚动奖励行可见却无法点击时，先保存失败画面和已提交的业务前缀。核查源控件的可射线命中图形、子按钮和零 Z 缩放，再以真实指针复验。对分别有独立库存的奖励，逐一核对各自的数量和流水。验证入仓后还应按验收要求实际放置或消费。

多人排名活动采用同一活动实例、不同真实账号和独立的比赛数据库。先从正式订单与可交付库存算出预期积分，再让两个角色通过各自的 Player 界面交单并查看同一榜单。跨服务结算同时保留玩家资产流水、待投递事件、接收方回执和排名记录。用稳定的事件 ID 串起这些记录；若积分已入账而奖励尚未交付，原事件恢复后应只产生一次资产变动。封榜后分别从两个角色领取、使用名次奖励，再核对后台重放、冷启动后的榜单、结算提示和钱包。

增益缩短计时时，记录业务原定结束时间、服务端预计可用时间、无增益对照和实际取出时间。让真实客户端在这两个截止时间之间重新打开，检查倒计时、可领取状态与服务端一致。检查构建日志和构建进程退出码，构建失败即使完成缓存恢复也必须返回失败。

长列表可以先用 `reveal` 定位，再用单独的 `click` 触发业务。下例最多执行八次实际指针拖动。目标已可点击时记录零次拖动。每次拖动都通过视口的 EventSystem 射线核对归属，重新解析控件并检查屏幕及上级裁剪区域内的可点击位置。

```json
{"id":"find-reward","action":"reveal","target":"rewards.claim.12","destination":"rewards.viewport","maxActions":8,"timeoutSeconds":20}
```

`destination` 须由项目适配器解析为垂直 ScrollRect 的 viewport，`target` 须在该列表 content 下。若目标被遮挡、已禁用、需要横向滚动，或达到拖动次数上限，保留失败截图和实际动作数。接续前核对已提交的业务回执。滚动位置由现有 ScrollRect 响应指针拖动更新。后续点击单独记录。

## 显式启动

匹配源码的Development Player接受`-grea-ui-scenario <绝对JSON路径>`；环境变量`GREA_UI_TEST_OUTPUT`必须是尚不存在的绝对目录。外层启动器还须固定Player可执行文件哈希、冻结输入JSON、隔离账号/profile和目标服务，并设置整进程超时及退出清理。运行器不能代替这些制品与进程边界。

桌面设计和测试默认宽750×高1334竖屏；外层启动参数显式给出`-screen-fullscreen 0 -screen-width 750 -screen-height 1334`，同时记录实际渲染尺寸。

```json
{
  "schemaVersion": 1,
  "id": "feature-loop",
  "steps": [
    {"id":"ready","action":"wait","condition":"ui.ready","equals":"true","timeoutSeconds":30},
    {"id":"scroll","action":"drag","target":"list.visible-item","destination":"list.left-anchor","dragSeconds":1,"endHoldSeconds":0.8,"timeoutSeconds":10},
    {"id":"settled","action":"wait","condition":"list.scrollIdle","equals":"true","stableSeconds":0.3,"timeoutSeconds":10},
    {"id":"open","action":"click","target":"list.target-item","timeoutSeconds":10},
    {"id":"result","action":"assert","condition":"details.open","equals":"true","timeoutSeconds":10},
    {"id":"details","action":"capture","timeoutSeconds":10}
  ]
}
```

示例中的所有选择器和条件须由项目实现，不是内置业务。步骤支持`wait`、`assert`、`check`、`click`、`type`、`drag`、`reveal`、`clickUntil`、`capture`及`if`；整棵步骤树最多500个节点，每步显式期限不超过120秒。输入文字经聚焦后的TMP字符编辑事件，不直接赋值。`clickUntil`必须有明确停止条件和最大次数，可用`readyCondition`等待下一次操作合法。

可选窗口使用显式`if`：只读取一次真实条件，等于`equals`时执行`steps`内的正常操作。条件不成立时，该节点及全部后代记录为`skipped`，后代不读取也不输入。未知条件必须由适配器抛错，不能伪装成未出现；已进入分支的失败也不能降为跳过。最多嵌套三层，ID在整棵树内唯一；子步骤使用自身期限与祖先期限的较早者。跳过不计为功能通过，接续仍以持久化业务前缀为准。

```json
{"id":"optional-offer","action":"if","condition":"offer.open","equals":"true","timeoutSeconds":30,"steps":[{"id":"close-offer","action":"click","target":"offer.close","timeoutSeconds":10},{"id":"offer-closed","action":"wait","condition":"offer.open","equals":"false","timeoutSeconds":10}]}
```

拖动默认保持旧的12帧移动语义；显式`dragSeconds`使用真实经过时间，最长10秒，`endHoldSeconds`在终点按住不动后松手，最长5秒，两者之和须小于步骤期限。惯性列表应再等待实际滚动速度稳定，并选择仍在裁剪区域内的目标，不能只等待服务空闲。滚动完成不是功能完成，继续验证业务最终结果、持久化、幂等和冷启动。

## 证据与失败

输出`result.json`含冻结输入哈希、逐步状态/观察/动作次数，按要求生成截图。异常和超时停止后保留失败现场，释放虚拟设备并恢复原InputActionAsset设备集合、后台运行设置。原生系统鼠标未使用；不要把虚拟输入通过称为原生输入或人工体验。

外层须结合退出码、最后状态及哈希检查结果；失败后先核服务已提交范围，生成剩余步骤续接，不重放已经扣费或发奖的前缀。截图必须实际查看；观察字段与绿色检查不能替代画面、服务回执和数据库核账。

通用骨架已经实测；每个项目仍须完成其自己的真实输入、故意失败留证、清理和完整业务闭环验证，才能声明采用通过。组件契约检查覆盖有界动作、路径、重复上限、稳定等待与拖动时长；项目业务用例与SQL校验器保持在项目仓库。

### 预览、取消与确认

在隔离账号上记录打开前、显示报价、取消后、再次打开和确认到账五个检查点。将实际 Player 输出和冻结的场景交给 [verify_confirmation.py](verify_confirmation.py)，用项目公开的权威版本号核对前四步保持原版本、最后一步只提交一笔事务。运行示例中的字段名和五个步骤 ID 由项目提供。

```sh
python3 verify_confirmation.py scenario.json ui-result/result.json \
  --field revision --steps before quoted cancelled reopened credited
```

涉及以重复物品补足差价时，项目核账器从交易前存档和正式价表独立计算应扣清单、每种保留数量及找余。逐项对照服务回执和同事务流水，再实际使用所得奖励。对已领、余额不足或仅余最后一件的请求，用新操作 ID 验证拒绝，并重放原 ID 比对原回执、余额和库存。涉及跨页图鉴时按系列在 Player 打开每页，逐行核对显示名称、已持有正面或未持有背面以及数量。

### 轮次结算和冷恢复

同一活动模板可以循环使用。先在 Player 领取本轮奖励，保留领奖后的数据库快照；点击进入下一轮，再取提交后和冷启动后的快照。用 [verify_cycle_transition.py](verify_cycle_transition.py) 比对三份导出。项目提供字段契约，`actor`、`state` 是导出根节点下的 JSON Pointer，`serial`、`preserve` 和 `after` 的键相对于 `state`。例如：

```json
{"actor":"/player/id","state":"/player/activity","serial":"/cycleInstance","preserve":["/balance","/history"],"after":{"/rewardClaimed":false,"/currentInventory":{}}}
```

运行 `python3 verify_cycle_transition.py claimed.json advanced.json cold.json contract.json`。三个检查点应属于同一角色，轮次序号恰好加一，保留项逐值相等，重置项达到预期，冷启动读回整个活动存档。项目另核发奖流水、负向请求和跨轮重放。准备隔离前置时，同时核对存档中的 schema、配置版本与数据库用于装载它们的列；保留随机未命中的样本和实际补充材料的来源。

### 新获得提示与分组已读

从实际获得物品的入口进入，用开包或发奖前的库存与实际回执计算首次取得的 ID。把它们按项目配置映射到分组，分别核对总入口、分组和物品上的标记。按原版实际的阅读时点操作；如果离开详情才算已读，就在详情中记录标记，返回后检查只清除了该组，其他组仍有提示。保留一份已查看的物品用于重复获得分支，并核对旧档缺少阅读记录时的显示。

冷启动分别覆盖仍有未读和全部读完的状态。将原取得命令和已读命令一起重放，核对不会重新点亮、重复增加库存或产生资产流水。截图应包含可见的标记与对应物品，检查标记是否贴在物品图像上；可滚动列表中的对象即使存在于层级中，也可能落在视口外。

### 进度条的实机像素

把页面上的计数、服务端的进度和 Player 截图中的填充长度分别核对。引擎的填充属性可以是零，同时绘制组件仍显示模板里的静态长条。在同一构建、相同视口下保留空、部分和满额的 PNG，用 [verify_progress_pixels.py](verify_progress_pixels.py) 读取一条从左到右的水平扫描线。两端取轨道内侧坐标，避开数字、边框、光效和遮挡。填充与底色从来源素材或批准的视觉样板取值。

```json
{"viewport":[750,1334],"scanline":[190,550,1020],"fillRGB":[170,232,59],"trackRGB":[127,71,22],"channelTolerance":55,"fractionTolerance":0.04,"samples":[{"file":"empty.png","expected":0},{"file":"one-of-five.png","expected":0.2},{"file":"full.png","expected":1}]}
```

从任意目录运行 `python3 verify_progress_pixels.py /path/to/contract.json`，需要 Pillow。横向区间左闭右开，图片路径相对合同文件。检查按位置分别识别填充与底色，同时核对可见比例；误差超出约定时退出码为 1。保留一张已知错误的历史截图验证检查能报错，再用修后的同状态实图复验。

对已稳定状态的非阻断偏差使用 `check`，语法与 `assert` 相同。每个不匹配都会留下失败步骤、实际值和截图，后续步骤继续，整轮退出码为失败。导航、扣费、发奖及其他后续步骤所依赖的条件继续使用 `wait` 或 `assert`。

### 同一列表与动态入口

`reveal`接受横向或纵向的单轴 ScrollRect，以真实指针拖动直到目标可命中；同时启用两轴、引导锁住两轴、目标不属该列表或手势被另一控件截获时拒绝。视口应有覆盖空白处的可射线图形，让用户在入口之间也能起拖。组合列表验证从头拖到尾再返回，分别记录入口、每日项目和普通行的坐标变化，确认它们共享同一滚动内容。引导锁住列表期间按引导操作，完成后再验自由滚动。

点击会等待同一个可交互控件跨过一次布局帧，并在真正按下前重新核对控件身份及可见命中位置，避免启动路由或引导推进后沿用旧目标。`reveal`在期限内等候真实目标出现、恢复交互或解除滚动锁，随后才发实际手势；可见目标仍被其他对象盖住时保留失败。等待不跳过遮挡，也不启用被禁用的按钮。

动态演出窗口需在冷启动和页面切换后复查实际层级、遮罩及返回：不能依赖新手流程曾经把演出层置顶。先收集同一功能闭环中的关联问题，统一修复，再用冻结候选跑到最终奖励、下一阶段和冷恢复；已提交前缀核账后接续。源 Prefab 有动画组件不代表采用的变体仍保留它，需追踪来源、变体与运行中实例，保留作者节点与参数。
