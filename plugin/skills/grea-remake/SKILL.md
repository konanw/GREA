---
name: grea-remake
description: 二次开发带路。把恢复出的或已有的游戏做成要上线的新版本时，从定目标一路带到上线以后，共九步，每一步说明现在该交什么、用哪条命令、缺什么就不往下走、什么时候必须停下来问用户，并附可以直接填的表格模板。只带路，具体的分析、恢复、开发、测试和发布由对应技能做。Use whenever the user wants a recovered or existing game carried through to a new released version, such as a remake, a sequel-like adaptation or a new platform with its own look and rules, or asks which step comes next, what must be delivered or decided before going on, or how to keep a multi-week adaptation from being redone; not for a single stage or a single change (grea-analyze, grea-recover, grea-develop, grea-test or grea-release).
---

# GREA · 二次开发

**先读**[二次开发九步](references/二次开发九步.md)里现在这一步，和共用的[执行规则与术语](../grea/references/执行规则与术语.md)。本技能只负责把路串起来，做法在各阶段的技能里，这里不重复。

恢复有标准答案，对不对得上原版可以量；二次开发没有，用户觉得好不好才算数。所以每一步都先拿出能看的东西，再往下做。

## 一句话有两种做法，先写成两种结果让用户选

**这条最要紧，九步里随时适用。** 用户的一句话能做成两种样子时，不要挑一种就开工，也不要问“是这个意思吗”。把两种做法各自**会发生什么**写出来，写到能看见的程度：过几秒、画面上出现什么、花掉什么、谁做的决定。

| 用户说 | 结果一 | 结果二 |
| --- | --- | --- |
| “全自动，别卡住玩家” | 没人点的时候，战斗继续，奖励和按钮一直等着 | 没人点的时候，10 秒后替玩家领奖、花钱、选下一步 |
| “照原版做” | 照参考的那个游戏，它有的都有 | 照我们现在的版本，不加新的 |
| “太慢了” | 人物走得慢，改移动速度 | 动作播得慢，改动画速度 |
| “先不加” | 只有刚才问的这一处不加 | 所有同类的地方都不加 |

- 前后两句话互相冲突时也这样问，不自己折中。
- 选完把原话、选中的结果和日期写进[目标与术语表](references/目标与术语表模板.md)。
- **验收标准从选中的结果来写。** 理解错了，验收会替错的理解作证：标准是“不碰也能走完”，替玩家做得越多就越绿。所以报告除了过没过，还要列出这一趟替玩家做了什么。
- 花钱、替玩家做决定、别人看得见的变化、删存档，没有选过就不做。

## 现在在哪一步

从第一行往下看，**第一个交不出产出的步骤就是现在这一步**，不管代码已经写到哪里。已经做了一半的工程也这样进来，先补缺的产出。

| 步骤 | 产出 | 填哪份模板 | 缺了就停 |
| --- | --- | --- | --- |
| [1 定目标](references/二次开发九步.md#1-定目标) | 平台、画面、做和不做、术语表 | [目标与术语表](references/目标与术语表模板.md) | 用户没有确认 |
| [2 列全集](references/二次开发九步.md#2-列全集) | 功能总表、观感基线 | [功能总表](references/功能总表模板.md)、[观感基线](references/观感基线模板.md) | 只有一个来源 |
| [3 按需恢复](references/二次开发九步.md#3-按需恢复) | 恢复清单和恢复结果 | [功能总表](references/功能总表模板.md)的“恢复清单” | 说不出给谁用 |
| [4 补规则](references/二次开发九步.md#4-补规则) | 规则清单 | [规则清单](references/规则清单模板.md) | “自定”的没列全、没问过 |
| [5 出样品](references/二次开发九步.md#5-出样品) | 全部状态的整屏样品 | [页面状态表](references/页面状态表模板.md) | 用户没有点头 |
| [6 实现](references/二次开发九步.md#6-实现) | 规范、组件、功能 | [页面状态表](references/页面状态表模板.md)的“开工前” | 检查没过 |
| [7 验收](references/二次开发九步.md#7-验收) | 按玩家走法的验收结果 | [不碰会发生什么](references/不碰会发生什么模板.md) | 清单没给用户看过 |
| [8 发布](references/二次开发九步.md#8-发布) | 演练记录和发布清单 | [发布和退回清单](references/发布和退回清单模板.md) | 这一次没有单独同意 |
| [9 上线以后](references/二次开发九步.md#9-上线以后) | 真实数据和目标的对比 | [观感基线](references/观感基线模板.md)的“上线后” | 没有数据就写没有 |

- 产出放在工程自己的文档目录，例如 `Docs/二次开发/`，跟代码一起提交。状态只写 `已确认`、`待确认`、`不适用`、`not_run`，没做的写 `not_run` 并说明缺什么。
- 任务进度照[开发计划与进度管理](../grea/references/开发计划与进度管理.md)维护，不在这里另写一份。
- 目标变了就回到第 1 步改表，再往下看哪些产出作废。几个会话一起做时，先停下受影响的，确认都读到了新的一版再继续。

## 交给哪个技能

| 步骤 | 技能 |
| --- | --- |
| 1、2 | [grea-analyze](../grea-analyze/SKILL.md) |
| 3 | [grea-recover](../grea-recover/SKILL.md) |
| 4、5、6 | [grea-develop](../grea-develop/SKILL.md) |
| 7 | [grea-test](../grea-test/SKILL.md) |
| 8、9 | [grea-release](../grea-release/SKILL.md) |

只修一个缺陷、只加一个功能、只换一批图，直接用对应的技能，不必走九步。

**何时停下**：上表“缺了就停”的一列成立时；同一句话有两种做法时；要对外发布、清空存档或花钱时。工具返回成功不等于用户同意，也不能代替用户在“已确认”里填名字。
