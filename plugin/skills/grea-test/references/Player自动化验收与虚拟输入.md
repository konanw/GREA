# Player 自动化验收与虚拟输入

> **用途**：规定自动化输入与跨帧验收、应用内虚拟指针、Mac 无窗口后台验收、按清单运行存档功能套件、后台输入框文字、批处理 Editor Play Mode 场景和有界 UI 场景。  
> **何时阅读**：给运行中的 Player 或 Editor 做自动化输入与验收时阅读。  
> **所属技能**：`grea-test`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 自动化输入与跨帧验收

- 桌面自动化（CUA等）可能把按下与松开压进同一帧，拖拽退化为点击。先确认是工具时序问题还是产品缺陷，不在正式代码中为工具加常驻补丁，也不因工具限制长期卡住关键路径。
- 拖拽、长按、多点等跨帧手势的回归可用 Input System 的 `InputTestFixture` 等 PlayMode 测试按帧模拟按下→移动→松开；这是合成层结果，不替代项目已明确的输入路径。正式包同样跑一遍快速拖拽和掉帧场景，防止只在 QA 路径修好。
- 确需且已获授权的验收输入适配只读取真实窗口事件、交给已有公开 UI 模块，放 Editor/Development 程序集并受编译开关与显式环境变量双重保护；退出 Play/进程后恢复，Player 默认不启用，结果与标准输入分开记录。
- 输入路径的选择、证据分层和测试数据按[运行验收](测试验收与结果交付.md#运行验收)。真人几秒能完成且项目允许的步骤，可以请人执行并记为手动结果，不必耗费数小时绕路。
- 拖动滚动列表后，区分控件仍在惯性移动、目标已越出裁切区，以及业务回调未进入。仅等待页面状态不变不能证明滚动稳定。虚拟拖动可在释放前以重复末端点保留一次真实的静止按住阶段，再按实际位置和射线命中继续；不直接写滚动值或关闭正式惯性来迁就测试。已选中的不可重复点击页签可用真实选中状态和内容核验，无需追加无效点击。
- 自动化同时核验步骤、权威结果和目标运行日志。Unity 的 Error、Assert、Exception 须使当前批次失败，保留首条原消息、堆栈、失败画面及已提交前缀；最后一次迭代完成时产生的错误也须检查。普通日志、警告和正常业务拒绝分别记录。原步骤成功但日志尚有错误的结果保留缺口，修复后从真实剩余状态或正常新获得的对象复验，不重发已提交奖励。

## 运行实例与安全绑定

### 应用内虚拟指针与用户桌面并行

仅本次明确授权且显式启用的自有测试实例可接通应用内虚拟输入，普通分发默认关闭。固定后端与入口按[候选采用与工程事务](../../grea/references/候选采用与工程事务.md)核验；尚未交付的后端保持未就绪，不复制私有替代器或用系统鼠标填补。

独立虚拟设备必须经过目标的真实InputAction、EventSystem射线及按下/拖动/松开/滚动生命周期。核当前Input System包版本、UIInputModule设备绑定、玩法读取Mouse.current或Action的路径、屏幕/视口坐标及窗口缩放；只画光标或直接调用Button.onClick、玩法方法、领奖接口均不构成输入通过。不把项目页面名、固定UUID或业务动作写入通用工具。

文本编辑是与虚拟指针分开的显式适配路径：默认 `/1` 配置和现有指针动作保持不变；只有 QA 配置显式 `legacyUiText=true` 才使用 contract `/2`，且宿主必须将指针 companion 与其 `InputField.ProcessEvent` helper 成对采用。`ugui-edit` 场景步骤只接受明确的可见输入框 target 和闭合的动作列表，运行时只调用 `adapter.ugui_edit`，不以 click 或业务回调代替。指针先正常点击并聚焦字段，使用只读观察确认当前选中 `InputField` 的完整 EntityId，再将16位小写hex身份写入请求；处理时仍逐事件重查焦点、选中和字段资格。仅支持 Mac Player、Unicode非代理BMP字符、select-all 与 backspace；不是虚拟 Keyboard，也不包含 OS 键盘、剪贴板或 IME。每字符处理数和请求文本SHA只用于请求关联，不表示字符接受、页面提交或业务成功；须继续用只读显示/结果观察和完整业务出口验收。部分取消保留已处理范围，不自动重放。

用只读场景投影定位移动目标时，同时核投影视口与输入合同的边界：当前虚拟指针接受 `0..width-1`、`0..height-1`，而投影可落在半开视口最外侧的小数像素内。此时等待目标进入有效坐标并重新读取，不能钳制到另一点、放宽合同或把未派发输入当已消费。等待仍受原步骤期限约束；有限数、实例/尺寸身份和最上层射线命中检查保持。

窗口生命周期与虚拟输入分开核授权。用户明确要求打开App时，可正常启动窗口；不能把运行时“不抢焦/不移动系统鼠标”自行扩大为“启动前必须证明窗口绝不激活”，再以此阻塞已授权的窗口化验收。记录首次打开可能激活，后续虚拟输入不靠反复激活/raise或系统鼠标完成。只有用户明确要求启动也不能激活时，才将严格prelaunch nonactivation作为该模式门槛；未经证明就报告该模式不支持，不外推为所有测试路线受阻。

虚拟模式不允许系统光标warp、全局输入、AX激活/raise、焦点切换或HardwareCursor回退；用户在其他App的正常鼠标/焦点变化不是虚拟坐标来源，也不应触发退出。目标失焦时能否继续运行、处理输入与捕帧分别实测，不通过抢焦点凑成功。需要测试专用后台设置或companion时按固定版本可撤销采用，不改正式产品策略来迎合测试。

保留用户主动接管目标测试App的停止策略；不能把主动接管与普通失焦混同。停止、超时、断开、取消拖动均须释放本虚拟设备的按键/接触状态，不动用户物理设备。错进程/实例、旧序号、过期指令与未知设备拒绝；可能已部分执行时先保全实际消费回执，不自动重发或退回原生输入。

应用内虚拟输入与旧native输入分别出结论。用户自然操作其他应用期间，须有目标click/drag/scroll处理回执及可比状态/帧，才能签桌面并行通过；缺少自然样本保留待验，不自动操控无关App伪造。分层记录见[虚拟输入与原生输入分层](测试验收与结果交付.md#虚拟输入与原生输入分层)。

### Mac App 无窗口后台验收

用户指定后台运行、即将锁屏或要求桌面留给自己时，采用获准的独立测试构建，直接从其已验证的 `.app/Contents/MacOS/` 可执行文件启动。QA 构建可使用 `LSBackgroundOnly` 并启用 `Application.runInBackground`，将日志、测试存档和虚拟输入通道绑定到本次自有实例。Unity 运行参数可用 `-batchmode -force-metal -logFile <本次日志>`，实测核对图形设备为 Metal。运行、采样和退出全程不激活窗口、不移动系统指针，也不操作锁屏界面。锁屏后游戏能否运行取决于系统仍处于唤醒状态。锁屏与系统睡眠分别记录。

脚本里用 `grea.development.play_probe.PlayerSession(<.app>, <探针目录>, viewport=(750, 1334), home=<本次用户目录>, env={...})` 启动这样的 Player：它拒绝未打包为 `LSBackgroundOnly` 的应用，并核对批处理、Metal 与视口。给了 `home` 时以 `CFFIXED_USER_HOME` 指向该目录，`persistentDataPath` 和 Unity 自身的缓存（资源系统足迹、统计缓存）都落在其中，不在 `persistentDataPath` 内即拒绝运行；并行运行与用户自己的 Player 因此互不共享目录。游戏自有的存档目录覆盖用 `env` 传入。

Player 侧探针由 `GreaDevelopmentPlayProbe.cs` 改编而来时，须与 `play_probe.RUNTIME_SOURCES` 列出的源文件同程序集编译。其中 `GreaDevelopmentLegacyUiText.cs` 是文本输入适配器，探针按类型名反射绑定它；缺少该文件仍能编译，但文本命令会失败并说明缺件。

#### 按清单运行存档功能套件

Player 内的场景执行用 GREA 通用的[游戏内步骤执行器](游戏内步骤执行器.md)（`runner.player.scenarioEnv` 填 `GREA_STEPS_SCENARIO`），项目只写业务扩展；已有自写驱动的项目也可沿用自己的环境变量。用 `grea qa progression-suite --manifest <suite.json> --out <新目录>` 运行。采用 [套件清单 schema](../assets/qa-progression-suite.schema.json)，固定 `schemaVersion: 1` 和 `contract: "grea-qa-progression-suite/1"`。准备 `LSBackgroundOnly=true` 的专用 `.app`、本地服务器和 profile。用户要在前台观看时加 `--foreground`，使用去掉 `LSBackgroundOnly` 的同一 Player 副本，运行器不加 `-batchmode`，视口画面按比例显示在窗口内，`--workers <N>` 限制同时打开的窗口数。场景、profile、应用及现成种子用绝对路径，或相对清单所在文件夹的路径。服务器命令为参数数组，可在参数中引用 `{profile}`、`{data}`、`{run}` 和 `{scenario}`。

- `runner.server` 等待服务器日志中以 `readyPrefix` 开头的完整行，将行尾 JSON 写入 Player 的 `readyEnv`。省略前缀时，从 `readyEnv` 去掉末尾 `_JSON` 再加一个空格。就绪时间默认 30 秒。
- **只测这次启动的服务器。** 就绪行里的本机地址，监听进程必须属于套件刚启动的进程组。端口被别的进程占用、或同时被别的进程监听时，用例记为 `error`，不启动 Player。服务器自己报告端口被占而退出时，原因也会写明。默认看就绪 JSON 顶层的 `url`、`tcpAddress`、`address`、`addr`、`listen`、`endpoint`、`port`；地址在别处，或其中有不归本服务器的地址时，用 `runner.server.addressPaths` 指明，例如 `["game.ws"]`，指明的每一处都必须核对通过。没有地址可核对时用例照常运行，结果的 `serverNotConfirmed` 和 `summary.md` 会写明没有确认。最省事的做法是让服务器监听端口 0，由系统分配，再把实际地址写进就绪行。
- `runner.player.scenarioEnv` 接收场景绝对路径，`runner.env` 覆盖继承的环境，用例级 `env` 再覆盖 `runner.env`（主场景与冷读共用），用于多账号等身份切换。Player 的 `CFFIXED_USER_HOME` 指向本次私有目录。默认使用批处理、Metal 和 750 × 1334，`args` 可指定项目参数。自定义 `-logFile` 时绑定 `{run}/player.log`。Player 超时默认 180 秒，个别长流程用例（如整局战斗）用用例级 `timeoutSeconds` 放宽，主场景与冷读共用，不改全局快速失败。用 `failFastPatterns` 声明项目记录的终止行子串，匹配后立即失败。用 `diagnosticPatterns` 声明项目驱动的失败原因行子串，失败用例的阻塞行优先取日志中最早匹配的 8 行，未匹配时回退到通用错误关键字和日志尾部。服务器提前退出也会立即结束本场景。默认只尝试一次，`runner.retries: 1` 增加一次从原种子开始的尝试。
- 没有服务端的单机游戏：`runner` 里不写 `server`、`gateway`、`snapshot` 和 `clock`，改写 `save`，例如 `{"file": "Library/Application Support/<应用标识>/save/player/save.v1", "format": "grea-save"}`。`file` 相对 Player 的用户目录，`format` 为 `json`（默认，整个文件是一个 JSON）或 `grea-save`（框架 `FileSaveStore` 写的文件）。此时 `server-data` 就是 Player 的用户目录，种子复制、`ledger` 和冷读的用法不变，`ledger` 直接读存档里的字段；`expect`、用例级 `snapshot` 和 `role: bootstrap` 不可用。`profiles` 仍要写，填任意一个已有目录。
- `runner.gateway` 是相对单次运行目录的 JSONL 路径。`expect` 的 `cmd`、`ret` 匹配 `event=result`，每条匹配结果至少有一个同消息号的 `event=send`。`count` 指定该组合的精确结果次数，省略时至少一次。
- `runner.snapshot` 对 `server-data` 内的 SQLite 执行只读 `query`，从每行首个包含 `jsonColumnKey` 的 JSON 列提取快照。每个 profile 目录可声明一个 `role: "bootstrap"`、`seed: "fresh"` 的建角用例。用 `snapshot.rolePath`（默认 `role`）确认角色已写入，允许建角 Player 退出非零或超时：只要结束后的存档已有角色即判为通过，并在 `playerOutcome` 记录原结果。该 profile 的其他 `fresh` 用例复制建角存档。没有建角用例时，`fresh` 从空目录开始。`case:<id>` 复制通过全部检查的上游主场景存档，也可指定现成的存档目录（路径中要有 `/`）。种子复制排除锁和网关、请求日志。
- `ledger` 接受点号路径和列表过滤，例如 `role.level`、`items[ItemID=17].count`。多账户快照用开头的 `[Key=Value]` 选定唯一记录。`equals` 匹配写后值，`delta` 匹配后减前；`missingAs` 可显式给缺失字段赋比较值。主场景通过后，`cold.scenario` 在写后存档的副本上启动新进程。可给冷读单独配置 `expect`。`cold.ledgerUnchanged: true` 检查账本路径，未声明路径时比较完整快照。
- 依赖当前时间的服务器配置（活动档期、限时机会）写成 profile 模板：`profiles` 的值写 `{"template": "<目录>"}`。每次运行前，按该用例的启动时刻把目录复制到本次运行的证据目录，JSON 字符串中的 `{{now}}`、`{{now+N}}`、`{{now-N}}` 换成 UTC 秒。整串是令牌时写为整数，否则作文本替换。`|secondOfDayUtc` 取当日秒数，`|weekdayUtc` 取星期（周日为 0）。非 JSON 文件原样复制，主场景与冷读共用同一份渲染结果。
- 种子带时效时（例如建档后 30 分钟内有效的机会），给下游设 `seedMaxAgeSeconds`。上游存档就绪后，这类用例优先调度。开始时若存档已超龄，在同一名额内重跑上游主场景（含其检查，不含冷读），生成新种子后再执行，结果记录在 `seedRefresh`。上游的种子不可用或重跑失败时记为 `blocked`。结果中的 `finishedAt` 记录完成时刻，基线缺失该字段时取存档目录的修改时间。
- 种子要靠多账号或服务器命令制作（例如好友、当日礼物）时，给 `role: bootstrap` 且 `seed: fresh` 的用例加 `prepare.command`。Player 启动前先在用例目录执行该命令，占位符 `{data}` 是命令必须新建的存档目录，`{profile}` 是本次渲染的配置，`{run}` 是用例目录，输出写入 `prepare.log`。命令退出非 0、超时（`timeoutSeconds` 默认 300）或没有建出 `{data}` 时，引导用例记为 `error`，下游 `blocked`。下游配 `seedMaxAgeSeconds` 时，重建种子会连同 `prepare` 一起重跑。
- 某些用例要读独立表（公会、房间等）时，给用例加 `snapshot`，只写需要替换的字段（通常是 `query`，也可以是 `jsonColumnKey`、`rolePath` 或 `sqlite`），其余沿用 `runner.snapshot`。主场景、冷读和种子重建都使用这份合并后的配置，各用例的查询互不影响，多个系统可以共用一份清单。
- 从电脑端逐步遥控 Player 的项目（经游戏内探针点击、读树、断言服务端权威状态）用主机驱动模式，不再自写起停服务、隔离档、冷读和汇总。`runner.driver.command` 在服务器就绪、Player 启动后于用例目录运行，Player 一直保持运行，直到驱动结束；驱动退出码 0 为通过，非 0 记为 `failed`，并把 `{run}/driver-result.json`（JSON 对象，可带 `error`）并入结果的 `driver` 字段。驱动负责让 Player 正常退出，结束后 `closeSeconds`（默认 30）内 Player 仍未退出也记为失败；`timeoutSeconds` 默认 600，用例级 `timeoutSeconds` 同时覆盖它。驱动和 Player 都能读到 `GREA_PROGRESSION_RUN`、`GREA_PROGRESSION_PHASE`（`main` 或 `cold`）和服务器的 `readyEnv`，驱动另有 `GREA_PROGRESSION_PLAYER_PID`。Player 启动前需要按就绪回执写路由文件、建探针目录或注入服务器数据时，用 `runner.beforePlayer.command`（输出写 `before-player.log`，`timeoutSeconds` 默认 60，非 0 退出记为 `error` 且不启动 Player）。`runner.player.launcher` 是加在 Player 可执行文件前的命令前缀（如 `sandbox-exec` 策略）。`runner.env` 与用例 `env` 的值可引用 `{run}`、`{data}`、`{profile}`、`{scenario}`、`{phase}`，未知占位符直接报错；客户端存档放在 `{data}` 下即可随种子与冷读一起复制。
- 战斗记录：运行器设置 `GREA_BATTLE_RECORDS`，游戏用框架包的 `BattleRecords.Save` 保存每场战斗；没有打赢的列在结果的 `battles.notWon`，带种子，可以重放，见[战斗批量模拟与重放](战斗批量模拟与重放.md#测试中的战斗失败)。
- 可控时钟：`clock` 写在用例上，或写在 `runner.clock` 作为全部新档用例的默认，让结果不随当天几点跑而变。三种写法：`{"timeOfDay": "10:00", "utcOffset": "+08:00"}`（下一次到达的该时刻；只在特定星期开放的内容加 `"weekdays": ["mon", "tue", "sun"]`）、`{"at": "2026-12-16T00:00:00+08:00"}`、`{"offsetSeconds": 86400}`（在种子存档的时间上再推移，例如隔日签到）。套件把它换算成一个偏移，主场景、冷读和继承该存档的下游共用，时间只向前走；要求倒退的用例直接报 `error`。档期模板的 `{{now}}` 与 `seedMaxAgeSeconds` 也按偏移后的时间计算。结果行记录 `clockOffsetSeconds` 与 `clockStart`。
  `runner.server.clockEnv` 声明服务器读取偏移的环境变量（GREA 服务器框架为 `GREA_QA_CLOCK`，值为 `offset:<秒>s`；只有本机 Companion 接受，`serve` 等命令设置了它会拒绝启动）。服务器须在就绪 JSON 里回报 `clockOffsetSeconds`，没有回报即判 `error`，不会在错误的时间上得出结论。服务器业务时间都取注入的时钟、客户端以服务器时间为准时，两端自然对齐；直接读本机时间的客户端代码不受影响，需要时由项目读同一变量。不提供冻结：限流、租约与重试用同一时钟，冻结会让它们一起停住。
  `runner.rerun.clockProbe` 用同样写法给出参考时刻：重跑后仍失败且没有命中规则的用例，再在该时刻跑一次，通过则归为 `clock`，结果写在 `clockProbe`，用例本身仍算失败。
- 失败分类与有限重跑：`runner.rerun.max`（或命令行 `--rerun N`，0–5）让失败用例在首轮结束后重跑，默认一次只开一个 Player（`rerun.workers`），避免高负载下的偶发失败反复出现；因种子失败而 `blocked` 的下游在上游重跑通过后补跑。重跑证据写在 `rerun-<轮次>/`，被替换的每次失败保留在该行的 `reruns`。每行带 `classification`：
  - `passed`；`flaky`（失败过、重跑才通过，状态为通过但单独列出，首次失败不会消失）。
  - `regression`（基线通过、现在失败）、`existing`（与基线同样方式失败）。
  - `consistent`（多次以相同原因失败）、`unstable`（多次失败但原因不同）、`unclassified`（只跑过一次）、`blocked`。
  - `environment`、`known`、`clock`：由 `runner.failureRules` 声明，每条含 `id`、`class`、对诊断与阻塞行匹配的正则 `pattern`，可用 `cases` 通配符限定用例，`reason` 写明依据；规则优先于基线，`known` 不重跑。只为已查清原因的失败写规则，不用来掩盖未知失败。
  失败指纹 `signature` 去掉时间、路径、标识和数字后取状态加首要失败行，用来判断两次失败是否同一原因。`summary.md` 的 Needs attention 一节按类列出全部未通过和偶发用例。
- 主机共享名额默认上限 6。首个名额固定可用，其余在 1 分钟负载低于核心数的 60% 且空闲内存至少 40% 时开放。用 `runner.workers` 调整。每个用例的写入、冷读及显式重试占同一个名额。
- 结果的 `reached` 写明 `selected`、`executed`、`passed` 和沿用基线的 `reused`；`executed` 只算真正启动过 Player 的。点了名却没有执行的用例算失败，`summary.md` 单独列出。`--only` 点名的用例被 `--tag` 排除、标签写错没有用例使用时，命令直接拒绝，一条都不跑。
- `--only <id...>` 按 ID 筛选。`--tag <tag>` 可重复，同组标签取并集，与 ID 筛选取交集。单独提供 `--baseline <results.json>` 时重跑上次未通过和新增用例。配合筛选时重跑匹配用例。执行所需的上游优先沿用基线的成功存档，缺失时补跑。其余已有结果保留 `source` 与原始证据路径。

`results.json` 记录状态、耗时、核对明细、失败日志和基线来源，`summary.md` 汇总结果。按 `runDir` 查单次日志和 `before.json`、`after.json`。快照不可读时保存 `null` 和对应诊断，未生成的网关轨迹保存为空文件并标记 `gatewayPresent: false`。上游失败的用例记为 `blocked`。用例没有写 `expect`、`ledger`、`cold`，不是 bootstrap，套件也没有主机驱动时，通过只说明 Player 正常退出：这类用例仍记为 `passed`，但带 `noAssertions: true`，`results.json` 的 `noAssertions` 和 `summary.md` 列出它们，回执给出数量。启动冒烟可以这样写；需要证明业务结果的用例补上核对。场景文件里的步骤断言体现在 Player 退出码中，套件不另计。汇总中有未通过的结果时命令返回非零，包括沿用的结果。保留基线输出目录可供后续增量和证据回查。需要前台采样或画面核对时，沿用本节的目标构建验收约定。

#### 给失败标结论

自动分类说明失败怎样重复，不说明谁错了。查清一条就记一条：

```sh
grea qa conclude --results ./suite-out --case shop-buy --as false-alarm --reason "窗口动画没放完就点了" --log ./Tools/QA/conclusions.json
grea qa report --input ./suite-out --conclusions ./Tools/QA/conclusions.json --recent-days 30 --out ./qa-report
```

| `--as` | 用在 |
| --- | --- |
| `defect` | 游戏真的错了 |
| `false-alarm` | 游戏没错，测试不可靠，例如点早了、机器忙 |
| `outdated` | 游戏按新要求改过，测试还在核对旧的 |

- **结论由查看过现场的人或代理给出**，工具不推测、不预填。没有查清就先不标。`--reason` 写看到了什么。
- 重跑后才通过的用例（`flaky`）也失败过一次，同样可以标。被种子挡住的（`blocked`）没有执行过，标它等的那一条。
- 记录文件只增不改，跟着项目保存；对同一次失败再标一次即为更正，以最后一次为准。
- 报告按用例列出最近若干天的误报次数、最近一次误报的日期、真问题和标准过时的次数，并列出 `--input` 里还没有结论的失败。误报多的用例先修测试，不要放宽标准。
- 结论不改变通过与否：标成误报的失败仍是失败，修好测试再跑。

#### 玩家不该看到的文字

用例全过不代表文字正常：标题显示成 `1038900017`、按钮写着「抽{0}次」时，没有断言会去看它。步骤执行器每步都记录观察窗口的文字，文字检查据此找出三类内容：整段是 8–10 位数字（`raw-id`，文本表查不到时常直接显示编号）、未填的占位符 `{0}`（`placeholder`）、程序值如 `NaN`、`System.Int32[]`（`program-value`）。

对已有结果直接检查日志，不用重跑，也不需要新版执行器：

```shell
grea qa text-audit --results /absolute/suite-out --pattern 'missing-text=项目查不到文本时的提示' --ignore '^99991111$' --out /absolute/new-audit
```

结果先说明查到了多少，再说明有没有问题：

| `outcome` | 含义 | 退出码 |
| --- | --- | --- |
| `clean` | 每个用例都读到文字，没有发现问题 | 0 |
| `issues` | 发现问题文字 | 1 |
| `partly_checked` | 读到的文字没有问题，但有用例没有文字可查 | 1 |
| `not_checked` | 一条文字都没读到，等于没检查 | 3 |

`textsRead` 是实际读到的文字条数，`casesChecked` 是读到文字的用例数，`casesTotal` 是用例总数。没查到的用例在 `text-audit.json` 的 `notChecked` 里逐条列出阶段和原因：`no-text-lines`（日志里没有步骤执行器的文字记录）、`windows-without-text`（有记录但窗口没有文字）、`not-run`（没有运行）、`not-counted`（结果里没有记录读到的条数）。只有步骤场景会写 `GREA-STEPS … observe root=… text=…`；主机驱动和自动游玩的用例没有这种记录，需要改用步骤场景，或用[全窗口冒烟](Unity全窗口冒烟.md)检查它们的窗口。

随套件运行时在清单写 `runner.textAudit`：

```json
{"mode": "report", "patterns": [{"id": "missing-text", "pattern": "not in text table"}], "ignore": ["^99991111$"]}
```

`report` 只在 `results.json`、`summary.md` 和 `qa report` 里列出，`fail` 把出现这类文字的用例判为失败。没有文字可查的用例不会因此失败，但会列在 `results.json` 的 `textAudit.notChecked`，`summary.md` 和 `qa report` 也会写明。已有项目先用 `report` 清到零，再改为 `fail`。开启后执行器还会记录全部画布的文字（`GREA_STEPS_SCREEN_TEXT=1`），观察窗口之外的标题、飘字也在检查范围内；旧执行器忽略该变量，只检查观察窗口。长数字也可能是正常数值，确认后加进 `ignore`。没有被步骤打开的窗口不在范围内，用[全窗口冒烟](Unity全窗口冒烟.md)补充；运行前可先用[编号引用的静态核对](../../grea-develop/references/服务器与客户端配置表.md#编号引用的静态核对)找出没有定义的文本编号和错误码。

#### 窗口截图与前后对比

`--capture-windows` 给所选用例打开的每个窗口至少留一张截图。命令复制场景文件，在窗口打开且断言通过的步骤上加 `captureViewport`，原文件不变；只作为点击入口出现的窗口，在点击前插入一个只读步骤。场景副本在 `scenarios/`，保留原文件名和上两级目录名，项目扩展仍可按路径取信息；截图和索引（`index.json`、`index.md`）在 `captures/`。

截图不影响用例结论：

- 插入的步骤与后面那一步用同样的等待时限，等窗口的时间算在那一步里，只有截图本身的耗时另加；场景总时限也按截图数量相应延长。
- 命令加上的截图在场景副本的 `note` 里带 `grea:capture` 标记。拍不到时执行器只记一行 `capture skipped step=… detail=…`，继续执行；清单原有的 `captureViewport` 没有标记，失败仍计为断言失败。
- 某个窗口在整套用例里只有一个不稳定的时机（下一步要看自动弹出的窗口）时，不加等待直接拍，图片行带 `brief: true`，画面可能还在切换。

拍不到的窗口在 `missing` 里写明 `reason` 和 `detail`：`skipped`（在 `skip` 里）、`capture-failed`（执行到了但没拍成，附执行器给出的原因）、`step-not-reached`（场景提前结束）、`no-stable-moment`（没有可拍的步骤，附原因）。

以上要求 Player 内是当前版本的[步骤执行器](游戏内步骤执行器.md)。旧执行器不认识标记，拍不到时仍会让用例失败；这类用例列在 `interrupted`，用 `qa steps-stage --replace` 更新执行器并重新构建 Player 后重跑，不能直接当作缺陷。

`runner.captureWindows` 可选：

| 字段 | 含义 |
| --- | --- |
| `always` | 不带选项也截图，默认 `false` |
| `perWindow` | 每个窗口最多由几个用例拍，默认 2，单个用例失败时仍有图 |
| `window` | 哪些根名算窗口的正则，默认不含 `/`、`@` 的名字 |
| `skip` | 自己会消失的窗口，如飘字；不拍，也不在它前一步拍，避免错过断言 |
| `settleSeconds` | 没有内容断言的步骤截图前至少等待的秒数，默认 2；下一步要看自动弹出的窗口时不加等待，有更好的时机就不在该步拍 |

改动资源、Shader、布局或引擎版本前后各跑一轮同样的用例，再对比：

```shell
grea qa captures-compare --old /absolute/before-out --new /absolute/after-out --out /absolute/new-compare
```

截图按用例、阶段、窗口和步骤配对，`index.html` 左旧右新，按变化像素的占比从大到小排列；任何一个颜色通道变化明显都算变化，按钮只换颜色也能看出来。同一窗口默认最多两对。完整数据在 `captures-compare.json`，`unpaired`、`windowsOnlyInOld` 列出没配上的。两轮都要有截图，一对都配不上时返回 `not_checked`。清单原有的 `captureViewport` 截图同样可用。动画、倒计时和随机内容每轮都不同，差异只说明该看哪几张，由人判断；没看过的不能报告为画面正常。

`--capture-windows` 还会在 Player 日志里记录每个窗口显示了哪些图（步骤组件的 `GREA_STEPS_PICTURES=1`，`pictures window=` 开头的行）。`grea art inventory --shown <套件输出>` 用它补全按名称加载的图的用途。旧版步骤组件不写这些行，清单会报 `ART_SHOWN_MISSING`；用 `qa steps-stage --replace` 更新后重新构建。

#### 三种屏幕一次拍完

一条命令把每个窗口在普通、带刘海、平板三种屏幕上各拍一张，量出文字、按钮和底图的位置，挑出要看的地方，并把三张拼在一起：

```sh
grea qa progression-suite --manifest ./suite.json --out ./suite-screens --screens --font ./MyFont.ttf
```

打开 `suite-screens/screens/index.html` 看图。红框的编号和图下、网页上的说明对应，同一处毛病在几种屏幕上用同一个编号，列表里每一行都有的毛病合成一条；图上压暗的部分是设备会挡住的地方，不是游戏画的。`findings.md` 是文字清单，`screens.json` 是全部数据。`--font` 只用来在拼图上写中文，不给时拼图上用编号，网页不受影响。

| 查什么 | `kind` |
| --- | --- |
| 文字或按钮被刘海、圆角、底部横条压住 | `under-notch` |
| 字压着字；字出屏幕；字超出它所在的底图；格子太小，有字没画出来 | `text-over-text`、`text-off-screen`、`text-out-of-frame`、`text-cut` |
| 底图没有铺到屏幕边；靠近上下边的底图整行变色 | `edge-gap`、`edge-seam` |
| 按钮点不到（被挡或没有能接收点击的图）；太小；出屏幕 | `button-covered`、`button-small`、`button-off-screen` |

每一条都写明页面、屏幕和节点路径。这些是机器量出来、要人看的地方，不是结论，也不改变用例的通过与否。返回的 `status`：`ok` 没有要看的，`review` 有，`partial` 有页面或屏幕没拍到，`not_checked` 一张也没有。没拍到的逐条列在 `missing`，写明原因；`partial` 不能报告为画面正常。

`runner.screens` 可选，不写时用默认的三种屏幕：

| 字段 | 含义 |
| --- | --- |
| `always` | 不带选项也这样拍，默认 `false` |
| `shapes` | 屏幕，每种写 `id`、`width`、`height`，可加 `title`、`safe`（安全区离左、上、右、下边多少像素，游戏读到的 `Screen.safeArea` 就是它）、`corner`（圆角半径）和 `cutouts`（刘海、胶囊按钮的矩形 `[左, 上, 右, 下]`）。给了 `cutouts` 就只算它和圆角，否则安全区以外都算会被挡住。某种屏幕的门槛不同时在它自己的 `limits` 里写，例如平板实物大，同样像素的按钮更好点。默认是 750×1334、750×1624（上 88、下 68、圆角 78）和 750×1000 |
| `pages` | 必须拍到的窗口名，没拍到就列进 `missing` |
| `limits` | 门槛，字段见[清单 schema](../assets/qa-progression-suite.schema.json) 的 `runner.screens.limits`。默认值只是例子，由项目自己定；像素按 750 宽的屏幕写，随宽度放大 |
| `settleSeconds` | 换屏幕后等多久再拍，默认 0.5 |
| `ignore` | 有意这样做的地方：必须写 `reason`，再用 `kind`、`page`、`screen`、`node` 限定，名字可用 `*`。放过几处会写在报告里 |

只改门槛或 `ignore` 时不必重跑游戏：

```sh
grea qa screens-report --input ./suite-screens --config ./screens.json --out ./screens-again
```

使用前要知道：

- Player 里要有当前版本的步骤执行器和[竖屏视口](后台Player竖屏视口.md)，并用 `qa viewport-player` 处理过。旧版本换不了屏幕，报告会写明原因，并把所有页面列为没拍到。
- 屏幕是在游戏运行中切换的，和折叠屏一样。只在启动时读一次屏幕大小或安全区的游戏，要每种屏幕各跑一次：`shapes` 每次只写一种，最后用一份写齐三种的 `--config` 和多个 `--input` 合成一份报告。
- 每页只看它停住时的样子，滑动区里没露出来的按钮和文字不判断。同时开着压暗的小窗时，只看小窗里的按钮。
- 只量画布里的内容。场景模型、`SpriteRenderer` 和画在图里的字不查，人物有没有被挡住仍要看图。铺满画面的底图少于六成时（主界面后面是场景），不查边缘。

#### 几个玩家一起验

一个用例里可以有一个带画面的玩家，加几个不带画面的，连同一个服务器，互相等、互相看。不带画面的玩家是任何说得通游戏协议的程序（测试客户端、机器人），由套件启动和结束：

```json
{"id": "field/wave", "profile": "local", "seed": "fresh", "scenario": "scenarios/wave.json",
 "players": [
   {"id": "ben", "command": ["/absolute/bot", "--name", "Ben"]},
   {"id": "cleo", "command": ["/absolute/bot", "--name", "Cleo"], "env": {"BOT_STYLE": "slow"}}]}
```

服务器就绪后先启动他们，再启动带画面的玩家。命令和 `env` 可以用套件的占位符，另有 `{player}`（编号）和 `{home}`（他自己的文件夹）；连接信息在服务器的就绪变量（`runner.server.readyEnv`）里。带画面的玩家编号固定是 `main`。

**大家怎样说话**：每人在 `GREA_PLAYERS` 指的文件夹里只写自己的 `<编号>.jsonl`，读别人的。编号在 `GREA_PLAYER`，全部编号在 `GREA_PLAYERS_ALL`（逗号分隔）。一行一个 JSON，`at` 是本机时钟的秒数，写完一行就刷新：

| 行 | 什么时候写 |
| --- | --- |
| `{"at": 1.5, "kind": "here", "as": "Ben"}` | 进了游戏，`as` 是别人看到的名字，每人不同 |
| `{"at": 1.6, "kind": "sees", "names": ["Mia"]}` | 现在看得见的所有人，有变化就重写；一个也没有写空数组 |
| `{"at": 2.0, "kind": "did", "name": "waved"}` | 做了一件别人可能在等的事 |
| `{"at": 2.0, "kind": "hit", "target": "stone-1"}` | 在一件要一起做的事上出了力，例如打了首领 |
| `{"at": 3.0, "kind": "fell", "target": "stone-1", "owners": ["Ben"]}` | 游戏告诉他这件事成了、归谁；没有归属写空数组 |
| `{"at": 4.0, "kind": "state", "values": {"x": 1, "health": 80}}` | 自己现在的位置、血量等，写在 `away` 之前和 `back` 之后 |
| `{"at": 4.1, "kind": "away"}`、`{"at": 6.0, "kind": "back"}` | 断线了；连回来，而且自己的画面已经恢复 |
| `{"at": 2.1, "kind": "failed", "detail": "…"}` | 自己发现不对 |
| `{"at": 9.0, "kind": "left"}` | 做完了，要走 |

带画面的玩家由步骤执行器写。项目扩展回答 `PlayerName()`（别人看到的名字，进游戏前返回空）、`SeenPlayers()`（画面上现在有谁）和 `PlayerState()`（位置、血量），并在相应的时候调用 `GreaStepRunner.Hit`、`Fell`、`Away`、`Back`。归属要取自画面上显示的名字。`SeenPlayers()` 要从画出来的人物上取，不要直接返回服务器说的名单，否则漏画的查不出来。步骤怎样等人、告诉人，见[等别的玩家](游戏内步骤执行器.md#等别的玩家)。

**判定**：带画面的玩家通过了，下面任何一条成立，用例仍算失败，并点名是谁：

| 报什么 | 意思 |
| --- | --- |
| A player who was not seen | 同时在场，却从没看见对方；写明谁没看见谁、他看见了谁 |
| A player who never came into the game | 没有写过 `here` |
| A player who was lost on the way | 没写 `left` 程序就结束了；写明退出码和最后做了什么。每人只点名一次 |
| A player who does not say whom it sees | 没有写过 `sees`，无法判断，不当成通过 |
| Two players who were never there together | 在场的时间没有重叠 |
| A player who reports a problem | 写了 `failed` |

| Something they should have done together | 目标没有完成，或有人没出力、出了力服务器没算 |
| A player who was not told | 出过力，却没有被告知目标完成 |
| It belongs to the wrong player | 归属不对，见下面 |
| A player who did not come back | 没连回来、回来太慢，或本该断线却没断 |
| A player who came back changed | 回来后的位置、血量接不上 |
| A lost connection the others saw differently | 断线期间别人看得见或看不见他，和规则不符；或回来后别人看不见他 |

只看过对方一次就算看见。场上本来就互相看不见的用例写 `"seeEachOther": false`。`players.md` 把所有人的记录按时间排成一张表，每个人的输出在 `players/<编号>.log`。

**一起做的事和归属**：在用例里写 `targets`，说明谁该出力、按游戏规则该归谁：

```json
"targets": [{"target": "stone-1", "by": ["main", "ben", "cleo"], "owners": ["cleo"]}],
"referee": {"command": ["/absolute/referee", "{data}"]}
```

- 几个玩家可能一起说错，所以有服务器的结论时以它为准：`referee` 在玩家都走了以后、服务器结束以前运行，从数据库或日志里读出结论，按同样的格式写到 `GREA_PLAYERS` 里的 `server.jsonl`。`fell` 行可以加 `"hits": ["Mia", "Ben"]`，写明服务器算了谁的份；`state` 行加 `"of": "Cleo"`。`at` 写事情发生的时刻。服务端自己也能直接写这个文件。
- 没有服务器的结论时，只比各人说的，`players.md`、`summary.md` 和 `results.json` 的 `notChecked` 都写明没有和服务器核对。
- 服务器也可能算错，写了 `owners` 才查得出来。
- 每个目标的名字只代表一个，同一种再来一个要换名字。

**断线后回来**：在用例里写 `comeBack`：

```json
"comeBack": {"players": ["cleo"], "withinSeconds": 10, "keep": {"x": 1, "health": 0}, "stillSeen": true, "settleSeconds": 2}
```

`players` 是必须断一次线的人；`keep` 是回来后每个数值最多能差多少，有服务器的 `state` 就和它比，否则和断线前比并写进 `notChecked`；`stillSeen` 是断线期间别人该不该还看得见他，不写就只报告各人看到的；断线超过 `settleSeconds` 秒以后才看。别人在那以后才第一次写 `sees`（例如玩家名单要打开窗口才看得到），就不判他，写进 `notChecked`。断线期间目标完成了，归属照样按 `targets` 查。

步骤可以等这些事：`did` 写 `hit stone-1`、`fell stone-1`、`away` 或 `back`。

- 不带画面的玩家可以断线重连而不结束程序，重连后再写一次 `here` 也可以，以第一次为准。一个程序里有多个玩家时，每人写各自的文件；清单里只有一个编号的程序，只算一个玩家。
- 用服务端框架的 `players` 包当别的玩家：每个玩家启动一个程序，参数写 `live -players=1` 和各自的 `-account`、`-seed`。包一层原来的行为就够：`Join` 和 `Act` 之后写 `sees`，在 `Close` 里写 `away`（自己玩完了写 `left`），下一次 `Join` 成功后写 `back`。断线用 `-drop=1 -drop-every=15s`。
- 带画面的玩家结束后，其余的人有 10 秒自己收尾，之后由套件结束，不算缺陷。
- 每个用例有自己的运行目录、存档和玩家文件夹；几段同时跑时，服务器要自己挑空闲端口（监听 0 号端口），不要写死。
- 冷读（`cold`）只启动带画面的玩家。没有服务器的游戏（`runner.save`）不能用 `players`。

#### 合并结果与覆盖统计

```sh
grea qa report --input ./suite-out --input ./smoke-out --inventory ./qa-inventory.json --previous ./last/report.json --out ./qa-report
```

`--input` 可重复，接受套件 `results.json`、`GREA_STEPS_RESULT` 写出的步骤与自动游玩结果、`ui-smoke-report` 的 `report.json`，也可给所在目录；按各自的 `contract` 识别，其他格式拒绝。输出 `report.json`（`grea-qa-report/1`）与 `report.md`：各来源通过数、失败分类、需关注用例、最慢用例和覆盖。

- 覆盖只计入通过的证据：失败用例想打开的窗口不算覆盖。窗口取自场景步骤的 `root`、`observe`、`waitClickRoot`；自动游玩取实际触发的规则与关掉的未知窗口；冒烟取没有发现问题的窗口。协议命令取网关轨迹里的 `result` 事件，另列出只返回过错误的命令。标签取自套件清单。
- 清单 `--inventory` 遵循 [清单 schema](../assets/qa-inventory.schema.json)（`grea-qa-inventory/1`），`groups` 下写 `windows`、`commands`、`tags`，每项是名称或 `{"id", "label", "aliases", "excluded"}`。`aliases` 收旧窗口名与 Prefab 名；`excluded` 写明不在验收范围的原因，单独列出、不算缺失。清单最好由项目脚本从窗口注册表和协议表生成，避免手工维护漏项。没有清单时只给出触达数量，不给百分比。
- `textAudit` 汇总各套件读到多少文字、哪些用例没查；冒烟来源里没有观测到的窗口列在该来源的 `unobserved`。来源里一行结果都没有时返回 `not_checked`，不算通过。
- `--previous` 给出上一份报告时，列出新失败、已修复、新增与移除的用例，以及覆盖率变化和不再覆盖的项；两次的 `--input` 顺序须一致。

覆盖率说明走到过，不说明验证充分；某项是否验收通过仍看对应用例的断言与证据。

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

记录启动参数、构建与测试档身份、实际 PID、输入回执和前台进程采样。以系统前台进程身份判断是否抢焦点，Unity 的 `Application.isFocused` 单独记录。只有取得系统锁屏状态与同一时段的 Player 帧或输入回执才记为锁屏期间通过。无法启动图形设备、抓不到有效游戏帧或虚拟输入无回执时，保留阻塞证据。用实际入口完成相关引导、玩法和领奖，正常退出后用新 PID 重启同一隔离档并核对持久化与重复发奖。证据要求见[虚拟输入与原生输入分层](测试验收与结果交付.md#虚拟输入与原生输入分层)。

### 批处理 Editor 的 Play Mode 场景

对仍使用旧 Input Manager（`StandaloneInputModule`）的 uGUI 工程，或需要在每次改动后快速复验、不想为一次检查构建 Player 时，用 `grea qa play-install`、`play-run`、`play-compare` 等命令：

- **安装与移除：** `play-install` 把探针放进 `Assets/GreaDevelopmentPlayProbe/`。它的运行时程序集带 `UNITY_EDITOR` 定义约束，不进入 Player；`play-remove` 只删除本版本的文件，其他内容须加 `--force`。
- **运行：** `play-run` 用保留图形设备的批处理 Editor（不加 `-nographics`）进入 Play Mode，并以 `--viewport`（默认 750x1334）设定渲染分辨率。回执中 `screen` 是相机实际渲染尺寸，`hostScreen` 是 Editor 宿主窗口尺寸，两者可能不同；坐标、截图与快照都使用 `screen`。
- **输入：** 指针经 `BaseInput` 覆盖进入各输入模块，不移动系统指针、不夺焦点。批处理 Editor 没有焦点，探针会把 EventSystem 标为已聚焦，否则 uGUI 会丢弃事件。
- **场景：** 沿用版本 1 场景格式，`target` 与条件里的路径都是层级路径（同名兄弟节点用 `名称#序号` 区分）。条件写作 `exists:`、`active:`、`text:`、`interactable:`、`topHit:` 加路径。`capture` 同时保存 PNG 与整棵可见层级的快照（路径、屏幕矩形、文本、图片名、有效透明度、可交互）。
- **存档与重启：** 多个场景依次运行，每个场景都是新的 Editor 进程，共用一个隔离的 `persistentDataPath`；运行前原有存档移入输出目录，运行后归还。后一个场景即前一个场景存档上的冷启动。运行期间，存档目录旁的 `.grea-lock` 锁目录记录本次进程号和输出目录。进程被强制结束后，下一次运行发现锁的主人已不在，会把原有存档从上次的输出目录归还原位，把那次运行留下的存档移到其输出目录的 `storage-interrupted`，然后接管锁；锁的主人仍在运行，或锁里没有主人记录，则仍拒绝运行。
- **本地服务端：** `--server-binary` 和 `--server-bundle` 为每个场景启动 GREA 服务端的本地形态（`companion`，读取 `GREA_SERVER_READY` 行）。`--route` 是项目提供的路由说明（凭据头名、允许的 HTTP 与 WebSocket 路径），探针在 Play Mode 中经恢复客户端的 `SetApplicationTransport` 把这些请求接到本地服务；路由之外的请求保持不连通，不访问原线上地址。
- **对比：** `play-compare` 按相同路径配对两次运行的快照，报告可见节点增减、位移、文本与图片变化、文本与图片的多重集差异，以及像素差异比例。只在其中一次运行里有的快照列在 `unpaired`、`onlyInAfter`，有这类快照就不算 `same`；一对都没有时返回 `not_checked`。

探针另有只用于诊断的 `inspect`（组件与 Graphic 渲染状态）、`raycheck`（节点自身 `Raycast` 与祖先射线过滤器的结果）和 `set-active`。`set-active` 只用来验证假设，不进入录制的场景。点击无效时，先看 `pointer` 回执里落点处的射线命中顺序，再用 `raycheck` 查最上层目标为何被跳过。

项目可提供 QA 钩子，让场景直接到达某个界面或准备状态，例如按窗口编号打开界面、关闭全部窗口、列出当前窗口。钩子是项目代码中的 `public static` 方法，参数全为 `string`，返回值可以是字符串、其他值或 `Task`。场景步骤 `{"action":"invoke","target":"命名空间.类型.方法","args":[...]}` 经探针 `invoke` 调用它。探针等待 `Task` 完成，回执 `result` 记在该步骤的 `result` 中；钩子抛出异常时步骤失败。参数最多 8 个，每个不超过 4096 字符。adapter 没有 `invoke` 方法时步骤失败。钩子只用于界面巡检与前置准备，不能代替真实入口：功能闭环验收仍须从真实入口点击进入。

界面与原版的组件对照用探针 `inspect-tree`：`name` 给窗口根节点的完整层级路径，返回其下全部节点（含未激活）的激活状态、组件（丢失脚本记为 `(missing script)`）、文本、Image 精灵，以及转换时记录的原版组件与对应 Unity 组件。把结果交给 `grea ui source-parity --tree <节点列表> --out <目录> [--expected <原版类型→类名>]`：原版组件的 Unity 组件在运行时不存在、脚本丢失、仍由静态字段载体承担、或类名与 `--expected` 不符，记为组件错误；启用状态不同、原版为 Sprite 的活动节点没有精灵，记为警告，需结合截图判断。节点里没有任何原版组件记录时返回 `not_checked`。组件对照不证明画面正确：外观字段交给 `grea ui visual-audit`（见下文“界面视觉属性检查”），画面仍按截图与原版录屏核对。

通用 `grea qa player-run --headless` 使用 `-nographics`，适用于有界启动检查。需要画面和输入时使用已采用并验证的图形后台入口。两种运行的适用范围见[macOS 测试运行目录](../../grea-release/references/游戏构建与版本发布.md#macos测试运行目录与文稿访问)。

自动通过入口、逐个点击按钮或打开窗口时，使用[后台 Player UI 冒烟](后台Player界面冒烟.md)准备运行模板、执行后台巡检并关联服务端日志。

启动、只读盘点、仅绑定已有实例和发送真实输入分别记录。仅绑定须明确PID、开始时刻、实际exe文件身份、Bundle/build、运行profile及窗口所属PID；同名、同路径字符串或PID单独不足。包装器切换实际exe、别名、多实例、旧会话和退出后重绑都须验证；不存在/歧义/身份变化时拒绝，不选首个同名实例、不静默启动替代App或结束外部进程。

调用前核桌面后端真实API：在当前macOS CUA合同，getApp只接受名称/路径/Bundle ID且必要时会后台启动，未提供PID/windowId/noLaunch/attachOnly选择。Linux/Windows的windowId接口不能套用到macOS。因此string路径、getState后再getApp、重置CUA或输入后检查都不能保证“仅绑定指定已有进程”；不能据此签实例稳定绑定通过。未知/不安全绑定段停止，先使用只读实例证据。

绑定须确认实际 PID、窗口、工程和 profile；输入前再次复核同一实例，不用自动启动替代原有会话。只读 inspect 的结果不等于已取得输入控制。

## 有界 UI 场景与只读项目适配

重复的 Player 回归可用版本化 JSON 描述 wait/assert、click/drag、成对 press/release、capture 和 assert-image。通用执行器只编排步骤、预算和证据；启动/profile 归现有 QA 运行所有权，指针归既有虚拟设备。项目适配仅提供白名单控件定位、只读业务观察和截图，不开放任意反射调用、业务命令或状态写接口。收到输入消费回执后仍须用独立状态断言核验结果；不得重试到成功后隐藏首失败。

若长按过程中目标会移动并弹出选择页，可用 `hold-until`。给出目标选择器、完成条件 `condition/equals`、屏幕像素阈值 `retargetPixels` 和输入上限 `maxInputs`。在 `modal` 中指定弹窗条件、该次选择的身份字段 `identity` 和按偏好排列的按钮选择器 `targets`。适配器通过 `observe` 提供同一 Player 的 `values` 与 `targets`（id、ready、topHit、x、y），通过普通 press/move/release/click 分发输入。

执行器只按住可见且命中的目标，移动超过阈值时更新指针。弹窗出现后先松开，再观察并点击一个可用候选。同一弹窗身份只点击一次，等实际状态改变才恢复瞄准；达到业务条件、超时或输入失败时释放指针。检查步骤回执、业务前后状态和最终截图。固定目标、没有中断的用例仍可使用成对 press/release。

长关卡可给 `modal.stallSeconds` 设置短于该步骤的等待时间。执行器按弹窗身份计时；候选按钮迟迟无法点击，或点击后同一弹窗持续显示时，提前保留错误和现场截图。新弹窗获得独立时间，业务关卡和其他等待步骤继续使用各自预算。

持续输入场景先以 press 按下普通输入目标，再通过 wait/assert/capture 观察保持期间的业务变化，最后 release。协议拒绝重复按下、保持期间发起另一手势、未按下就释放，以及缺少最终释放。失败或按下回执不确定时执行器尝试释放并单列释放失败；目标运行所有者仍负责最终停止设备和进程，不能因用例失败留下按住状态。观察超时不能改成业务调用或伪造成功。

共用 Python 场景执行器已提供协议校验、哈希固定、逐步结果和失败采集，尚无单独公开 CLI/MCP 操作；由实际消费者的测试入口组合既有 QA API。规则单测通过不代表目标 Player 已适配，目标需要分别验证输入模块、只读状态身份/新鲜度、正常退出和设备清理，再记录采用版本。

运行时增加透明输入区域时，检查该 Graphic 实际注册的 Canvas 及其 GraphicRaycaster，不能以场景中已有 EventSystem 或其他页面按钮可点击证明新区域可命中。保留透明交互层所需网格，核对 CanvasRenderer.cullTransparentMesh、实际 cull/depth 与射线结果。业务进入 Running 或对象 active 不代表 Graphic 已完成首帧；目标 ready 应排除 depth=-1/已裁剪状态，用有界等待等待实际就绪，不能靠固定延迟签就绪。不同子 Canvas 的全屏输入层还要核实际 renderMode、GraphicRaycaster 排序优先级和注册范围；Overlay 与 WorldSpace 射线模块不能只比较 sortingOrder。有现成 HUD 时优先把输入背景放到同一已验证 Canvas 的控件下方。完成按压后必须再走暂停、返回等 HUD 操作，防止透明层遮住可见按钮。无任何命中与被其他控件遮挡是不同故障，定位报告应区分；不得绕过射线定位直接调用业务回调。

图像断言使用显式区域和阈值，适合发现黑屏、空白或严重渲染退化；它不等于视觉一致性。选择不含固定 HUD 的区域，用已观察到的失败截图证明断言能失败，再人工查看新实际帧。场景几何检查应使用实例化后的原生资源，读取实际 Renderer 包围盒而不假定 Sprite 深度为零；相机投影须按实际来源平面/朝向核对。

文本事件处理后仍核对实际值、光标和后续连续输入。含单位或格式后缀的数字输入框可能在校验回写时把光标移到后缀后，单字输入与原生静态赋值均可能通过；用连续输入及边界值检验真实控件格式化，修复归控件业务绑定，不能通过输入工具直接改文本或绕过校验。


## 相关文档

- [Unity 界面还原与输入交互](../../grea-develop/references/Unity界面还原与输入交互.md)
- [测试验收与结果交付](测试验收与结果交付.md)
- [游戏内步骤执行器](游戏内步骤执行器.md)
