---
name: grea-test
description: 测试验收。为游戏工程制定验收范围，编写和运行步骤场景、存档功能套件和自动游玩，把工程变成后台测试 Player，用虚拟指针和竖屏视口做冒烟、窗口截图、错误文字检查和原版画面对照，给出通过、失败或未验证的结论。不修复缺陷，不做发布构建。Use whenever the user wants a game project tested or accepted, including step scenarios, save-based progression suites, autoplay, a background test Player driven by a virtual pointer, smoke tests, window screenshots, text audits and visual comparison with the original, with pass, fail or not-verified results; not for fixing the defects found (grea-develop) or for release builds and publishing (grea-release).
---

# GREA · 测试验收

**先读**[测试验收与结果交付](references/测试验收与结果交付.md)和共用的[执行规则与术语](../grea/references/执行规则与术语.md)。本技能负责验收的设计、执行和结果交付：以真实入口、业务结果和适用的持久化/重入/冷启动判断功能是否完成，不替开发阶段改业务代码。

| 任务 | 路由 |
| --- | --- |
| 制定验收范围、证据分层、失效与复用、交付结果 | 本技能，[测试验收与结果交付](references/测试验收与结果交付.md) |
| 工程还没有任何测试，要最快跑通第一段 | 本技能，[工程到后台测试包](references/工程到后台测试包.md#还没有测试清单先跑通第一段)（`workflow to-player --starter`） |
| 给失败标结论（真问题、误报、标准过时），统计每条用例的误报次数 | 本技能，[给失败标结论](references/Player自动化验收与虚拟输入.md#给失败标结论)（`qa conclude`、`qa report --conclusions`） |
| 从合并、打包、单元测试到整套验收一条命令跑完，断了接着跑，只看没过的 | 本技能，[从合并到验收跑成一条](references/从合并到验收跑成一条.md)（`workflow acceptance`） |
| 把工程变成能在后台测试的 macOS Player，做启动冒烟或接着跑测试清单 | 本技能，[工程到后台测试包](references/工程到后台测试包.md)（`workflow to-player`） |
| 编写或运行声明式步骤场景、给项目接入通用执行器 | 本技能，[游戏内步骤执行器](references/游戏内步骤执行器.md)（`qa steps-check`、`qa steps-stage`） |
| 新账号从头玩、推关、按解锁顺序串流程（规则驱动，不写固定步骤） | 本技能，[自动游玩](references/游戏内步骤执行器.md#自动游玩)（场景写 `autoplay`，项目扩展实现流程类型与业务读数） |
| 查玩家自己走不走得通：一下都不碰、只点引导、照红点走；新号时间线；物品来源是不是真能拿到 | 本技能，[按玩家的走法走](references/游戏内步骤执行器.md#按玩家的走法走)（场景写 `walk`） |
| 每个用例独立起服务与 Player、继承存档、冷读与核账 | 本技能，[按清单运行存档功能套件](references/Player自动化验收与虚拟输入.md#按清单运行存档功能套件)（`qa progression-suite`） |
| 失败分类、有限重跑、可控时钟，合并多份结果并统计覆盖 | 本技能，[按清单运行存档功能套件](references/Player自动化验收与虚拟输入.md#按清单运行存档功能套件)、[合并结果与覆盖统计](references/Player自动化验收与虚拟输入.md#合并结果与覆盖统计)（`qa report`） |
| 查界面上的编号、占位符等错误文字，给每个窗口截图，比较改动前后的画面 | 本技能，[玩家不该看到的文字](references/Player自动化验收与虚拟输入.md#玩家不该看到的文字)、[窗口截图与前后对比](references/Player自动化验收与虚拟输入.md#窗口截图与前后对比)（`qa text-audit`、`qa captures-compare`） |
| 量 3D 场景的每一眼：面数、绘制次数、半透明叠几层、阴影，没人碰时跑多少帧 | `qa progression-suite --scene-budget`，写法见[3D 场景体检和画面预算](../grea-develop/references/3D场景体检和画面预算.md#跑起来一眼一眼地量) |
| 查一批声音和一段游戏录音：像铃声、太响、爆音、有咔嗒声的文件，一分钟响太多次、连着响的声音 | 本技能，[声音体检](references/声音体检.md)（`qa sound-check`） |
| 每一页在普通、带刘海、平板三种屏幕上各拍一张拼在一起，挑出压字、出框、露缝和点不到的按钮 | 本技能，[三种屏幕一次拍完](references/Player自动化验收与虚拟输入.md#三种屏幕一次拍完)（`qa progression-suite --screens`、`qa screens-report`） |
| 一段测试里有几个玩家：互相看不看得见、步骤等对方做到哪一步、一起打的归属对不对、断线后回来接不接得上 | 本技能，[几个玩家一起验](references/Player自动化验收与虚拟输入.md#几个玩家一起验)（清单用例写 `players`，步骤写 `waitPlayer`、`tell`） |
| 不开画面批量模拟战斗，问某个养成状态下某关的通关率，找难度突变，重放打输的战斗 | 本技能，[战斗批量模拟与重放](references/战斗批量模拟与重放.md)（`qa battle-simulate`、`qa battle-replay`） |
| 让一批没有人操作的玩家玩服务端：多久走到哪一步、停在哪；断线重连、逐级加人和长跑；虚拟时间快速跑几十天；新旧两版并排 | 本技能，[机器人试玩](references/机器人试玩.md)（`server players-live`、`server players-fast`、`server players-compare`） |
| 应用内虚拟指针、后台或锁屏后继续验收、批处理 Editor 场景 | 本技能，[Player 自动化验收与虚拟输入](references/Player自动化验收与虚拟输入.md) |
| 后台 Player 竖屏视口、界面冒烟与全窗口冒烟 | 本技能，[后台 Player 竖屏视口](references/后台Player竖屏视口.md)、[后台 Player 界面冒烟](references/后台Player界面冒烟.md)、[Unity 全窗口冒烟](references/Unity全窗口冒烟.md) |
| 二次开发的验收标准，先列“玩家不碰会发生什么”给用户看 | [grea-remake 第 7 步](../grea-remake/references/二次开发九步.md#7-验收) |
| 发现缺陷后修复代码、资源或配置 | [grea-develop](../grea-develop/SKILL.md)，修完回到本技能复验 |
| 构建候选、目标 Player 验收的制品身份、封装与发布 | [grea-release](../grea-release/SKILL.md) |

验收按完整功能闭环组织：真实入口、必要前置、业务结果，以及适用的持久化、重入和冷启动。自动输入走应用内虚拟指针，不占用户的系统鼠标与桌面焦点；后台 Player 离屏渲染核对画面。断言按超时轮询，失败保留首条原因、现场截图和日志，不重试到通过后隐藏首次失败。

**何时停下**：工具或脚本返回成功、单元测试通过、静态检查通过，都不能单独证明目标 Player 上的功能验收通过；目标构建、服务端或存档种子缺失时标为未验证并说明缺什么，不用旁路调用业务接口或改测试数据凑出通过。

命令：`grea qa` 模块的各动作，参数见[GREA 命令参考](../grea/references/GREA命令参考.md)。
