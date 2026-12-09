# GREA 整改方案：代码恢复提速与架构重构

2026-11-10，基线 `v1.1.0.dev2` @ `591fa71`（第 22 批改动未提交）。本文是提案，不改变任务状态；采纳后由 GREA 负责人把各阶段登记进[唯一任务源](lifecycle-roadmap.md)。文中"现状"数字均取自任务源、项目 `RESULT.md` 和本仓库源码的实测，"目标"数字是建议值，须在各线第 0 阶段实测后校准。

## 0. 结论

| 问题 | 判断 | 对策 |
| --- | --- | --- |
| 进度慢 | 两条线都在用"静态计数"当进度：WASM 线看完整匹配数，JS 线看编译错误数。两边正式采用都是 0，行为从未运行过。 | 进度口径改为四列：生成 / 编译 / 行为验证 / 采用。先建行为判据，再谈数量。 |
| 中间拖沓 | 每批都走全量导出、13 程序集发射、三千项测试、合同检查和任务源记账；单批增量已从 +5,126 降到 +101。 | 日常用 100 秒快循环，全量仪式只在里程碑执行；连续两批收益骤降即换杠杆。 |
| 方向跑偏 | WASM 线 11-08 决定"类型化 IR + 改写规则"，实际落成两个各 1,700 行的巨型函数；JS 线四条路线并存，主线是"语法树直接渲染 C#"。两边都按全量分母广度推进，没有可玩切片。 | WASM 线拆成多遍 IR 并引入"假设等级"；JS 线收敛为一条"类型推断 → 兼容层发射"主线；两边都改为"启动到首关"垂直切片优先。 |
| 架构错乱 | `features` 既声明命令又放算法；`recovery`、`development`、`features`、`commands` 之间存在 4 组反向或循环依赖；8 个同名基础模块两边各一份。 | 六层单向依赖 + 一条调用路径；算法回到 `recovery/`、`development/` 的领域子包；公共基础抽成 `kernel/`。 |

需要你裁定的 5 件事见[第 5 节](#5-需要裁定的事项)，其中第 1 件（是否允许沙箱内执行原 WASM/JS 仅做对照）决定行为判据能做到多强。

---

## 1. 现状评估

### 1.1 WASM → C#（WASM 样本工程，`grea:T-wasm-sample-b05-foundation`）

分母 19,616 类型 / 133,490 方法（已排除 520 个小游戏类型）。第 22 批后的构成：

| 状态 | 方法数 | 占非空体 |
| --- | ---: | ---: |
| 完整非空匹配 | 91,239 | 79.1% |
| 部分体（含 `GreaGap`） | 14,289 | 12.4% |
| 未恢复 | 9,881 | 8.6% |
| 原空实现 / 抽象声明 | 14,935 / 3,146 | 不计 |

13 个原程序集可发射，语法和语义错误为 0。**正式采用 0，原生游戏、Player、原 WASM 行为均未运行。**

各批完整非空增量：

| 批 | 04→05 | 06 | 07 | 08 | 09 | 10 | 11 | 12 | 18 | 19 | 20 | 21 | 22 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 增量 | +3,021 | +3,806 | +5,126 | +3,190 | +2,206 | +802 | +314 | +13 | +847 | +843 | +1,936 | +1,553 | +101 |

剩余 24,170 项中 GameLogic 占 17,939。排名靠前的单一根因是：被调函数未唯一绑定 1,052、接收者身份不一致 863、RGCTX 内联体不能证明为转发 613、空布局字段偏移 599、泛型实例布局 553、栈帧局部被改写 550。

### 1.2 JS → C#（JS 样本工程，FR2）

分母 15,924 个索引方法 / 35,719 条函数记录，候选 4,306 份 C#、198,711 行。

| 指标 | 现状 |
| --- | --- |
| 聚合编译错误 | 243,127 → 225,906 → 214,953 → 201,916 → 192,169 → 184,924，每轮约降 4–5% |
| Unity 真实编译 | 退出 1，未进入 Play Mode |
| 宿主归属 | 928 份有字面类归属，3,378 份仍是"未知宿主分组" |
| 最广问题 | 成员绑定 14,785 方法、JS 真值 10,166、逗号表达式 9,414 |
| 类型化闭合发射 | 上限 256 方法的小范围路线，FR1 试点 7 个非空方法 |
| 正式采用 | 0 |

按当前每轮约 -9,000 条的速度，仅"编译通过"还需要约 20 轮，而编译通过仍不等于行为正确。

### 1.3 共性根因

**R1 没有行为判据。** 两条线的每一批都以静态指标收口。WASM 线 91,239 个"完整"方法体从未被执行过，系统性错误要到采用时才会成批暴露。任务验收标准里的"原节点绑定和入口在当前工程原生复验"至今没有一批触及。

**R2 WASM 提升器不是 IR 架构。** 实测 [wasm_state_ir.py](../src/grea/recovery/code/wasm/wasm_state_ir.py)（1.2.0 起位于 `recovery/code/wasm/`） 的 `_lower` 是单个函数：1,570 行、141 KB、48 个关键字参数，内含 792 行的嵌套函数 `seq`，文件里有 188 处 `raise ValueError` 作为证明门；[state_fragments.py](../src/grea/recovery/code/wasm/state_fragments.py)（1.2.0 起位于 `recovery/code/wasm/`） 的 `prepare` 是 1,771 行、144 KB 的单个函数，最长一行 2,757 字符。`Value.text` 直接存 C# 文本，所以不存在可以独立测试、独立开关的"遍"。每修一类惯用法都要在同一个闭包里加分支，这是每批都出现状态回退、边际成本持续上升的直接原因。

**R3 "证明优先"是全有或全无。** 一部分剩余缺口在静态上不可判定：LLVM 把机器码相同的方法折叠成一个函数（`两个同码方法`），或者删掉了未使用的参数。再追多少批也证明不出来。但这两类恰好是**行为中立**的：折叠体无论绑定到哪个同码方法，恢复出的方法体都相同；被删参数在被调方本来就没被读取。缺的是一个"带标注的假设"等级，不是更多证明。

**R4 广度优先，分母不分级。** 13 万方法等权推进。"首关"任务（`grea:T-wasm-sample-first-level-source-gap`）一直排在 `todo`。没有按"启动 → 主界面 → 首关"的可达性排序，所以做了 79% 仍然没有任何一段可以跑。

**R5 JS 线四条路线并存。** `recovery/code_*` 共 34 个文件，同时存在语法草稿渲染（`code_drafts`、`code_draft_render`）、类型化闭合发射（`code_semantics`、`code_emit`、`code_selection`、`code_type_evidence`、`code_host_inference`）、Codex 后处理（`code_postprocess*`、`code_project_postprocess`）和架构优先重写（`code_architecture_*` 10 个文件）。主线实际走的是第一条：把压缩后的 JS 语法树直接渲染成 C#，中间没有类型模型，所以"成员绑定"这种类型问题只能逐个错误码去磨。

**R6 流程开销吃掉了迭代速度。** 单批固定流程是：全量导出（约 10 分钟）、13 程序集编译、约 3,000 项测试、10 项合同与技能检查、生产者 SHA 核对、任务源记账、单独的"Record batch N"提交。任务源文件 133 KB，其中当前任务一个节点 32 KB，已经变成批次日志。

**R7 把"产物约束"误用到了"验证手段"上。** "不引入 WASM 运行时、不执行原 JS"作为产物纯度要求是合理的，但同时也排除了最便宜的正确性判据：原程序本身就是可执行的参考答案。

### 1.4 架构现状

`src/grea` 共 606 个 Python 文件、141,378 行：`recovery/` 315 个文件 93,364 行，`development/` 67 个 20,467 行，`features/` 157 个 20,300 行。跨包导入实测（括号内为函数内延迟导入数）：

| 方向 | 次数 | 性质 |
| --- | ---: | --- |
| features → recovery | 270 (187) | 正常方向，但大量延迟导入说明边界不清 |
| features → development | 164 (95) | 同上 |
| features → commands | 80 (74) | 与下一行构成环 |
| commands → features | 3 | **环**：目录发现依赖功能模块 |
| recovery → features | 4 | **反向**：`recovery/cli.py`、`unity_method_overlay.py` |
| development → features | 4 | **反向**：`development/cli.py` |
| recovery ↔ development | 1 + 1 | **互相依赖**：`unity_method_overlay → development.adoption`，`intake → recovery.layout` |

其他实测问题：

1. **`features` 层放了算法。** `features/code/` 有 34 个文件，包含 WASM 提升器的一半（`state_fragments.py`、`wasm_metadata.py`、`owner_*`），而它自己的文档写着"算法留在 `grea.recovery`"。`state_fragments.py` 还从 `recovery.unity_method_overlay` 导入私有名，后者又反向导入 `features.code`，形成循环。
2. **`recovery/` 平铺。** 单目录 262 个 `.py`，靠前缀分族：`prefab_*` 68、`unity_*` 63、`code_*` 34、`wasm_*` 17、`native_*` 11。
3. **基础模块重复。** `recovery/` 与 `development/` 有 8 个同名模块：`adoption`、`adoption_native`、`candidate_snapshot`、`cli`、`diagnostics`、`io`、`output_limits`、`owned_fs`，以及 `targets/`、`toolkit/` 子包；根目录另有 `safe_paths`、`data_io`、`common`。`features/code/state_fragments.py`（恢复算法）用的是 `development.io`。
4. **分派仍是字符串 if 链。** `features/source/recovery.py` 的 `dispatch` 968 行、`register` 308 行；`features/code/recovery.py` 的 `dispatch` 507 行、`register` 400 行，靠 `ROUTES` 字典把旧名映射到公开名。参数声明与处理函数只靠命令名字符串关联。
5. **入口有五族。** [cli.py](../src/grea/cli.py) 依次尝试：功能路由 → `recover` → `develop` → 核心操作（`CONTRACTS` → `application.dispatch`）→ `legacy` 透传 → `mcp`。三产品时代的 provider 桥接（`tools/`、`integrations/`、`modules.py`、`binary_provider.py`、`grea_recovery_contracts.py`、`grea_development_contracts.py`、三个 `launch*.py`）与仓内实现并存。
6. **跨模块私有名导入 200 处。**
7. **测试按历史命名。** 顶层 117 个测试文件里有 `test_grea_development_fix6` 到 `test_grea_development_fix29` 一类按修复批次命名的文件，无法从名字定位被测模块。
8. **通用工具里有游戏专用件。** 例如 `recovery/code_native_probe.py` 的职责是"为恢复出的单个游戏模块准备原生探针"。

---

## 2. 整改一：代码恢复

### 2.1 四条规则

1. **进度只按验收阶梯报。** 任何批次报告都给出同一分母下的五级数字，不再单报"完整匹配"或"错误数下降"。
2. **切片优先。** 先让 P0（启动 → 主界面 → 首关）端到端跑通，再扩到全量。全量分母保留，不删。
3. **证明不出来就标注假设，不停工。** 行为中立的歧义按确定性规则选定并标注；其余缺口允许模型补全，但等级单列，永远不计入"已证明"。
4. **原程序是参考答案。** 产物里不带运行时、不抄伪代码的约束不变；验证阶段允许在沙箱里运行原程序做对照（待裁定）。

验收阶梯（两条线通用）：

| 级 | 含义 | 判据 |
| --- | --- | --- |
| L0 生成 | 有方法体候选 | 导出索引 |
| L1 编译 | 在原程序集图 / Unity 工程里编译通过 | Roslyn、Unity 退出码 |
| L2 行为验证 | 与原程序差分一致，或在隔离工程实际执行且无缺口命中 | 差分回执、缺口命中遥测 |
| L3 切片可玩 | 所属功能切片在隔离工程跑通脚本化流程 | Play Mode 回放 |
| L4 采用 | 进入正式工程并经验收 | 既有采用事务 |

每个方法另带一个置信等级：`proven`（现有证明门全过）、`assumed`（带类型化假设）、`filled`（模型补全且通过 L1）、`gap`。

### 2.2 WASM → C# 阶段方案

```mermaid
flowchart LR
    W0[W0 止血与分级] --> W1[W1 行为判据]
    W1 --> W2[W2 提升器拆分]
    W2 --> W3[W3 假设等级与 P0 清零]
    W3 --> W4[W4 P0 切片可玩]
    W4 --> W5[W5 IR 化与长尾]
```

#### W0 止血、基线、可达性分级（约 2 天）

- 第 23 批收口后停止"按根因类别全量追补"。提交第 22 批，冻结 `full-candidate-corpus-22-01` 为对照基线。
- 生成 `priority-tiers.json`：从场景与 Prefab 实际挂载的类型（任务源记录的 34 个直接挂载类型 / 997 个声明）和启动入口出发，沿已解析的直接调用、虚表与接口槽求闭包。P0 = 启动到首关 可达；P1 = 其余被场景或 Prefab 引用的可达集；P2 = 剩余。
- 成绩单改为"等级 × 优先级"矩阵。

验收：133,490 个方法都有且仅有一个优先级；P0 清单给出完整 / 部分 / 未恢复三个数；矩阵由一条命令从冻结语料重算，结果可复现。

#### W1 行为判据（约 1 周）

三种判据，按成本从低到高：

**O1 缺口命中遥测（先做，最便宜）。** `GreaGap` 现在只是抛异常。给它加上方法 ID 和缺口序号的记录，把 13 个候选程序集放进隔离 Unity 工程（复用 B02–B04 已采用的场景与资源），运行启动流程，收集"实际被执行到的缺口"和未处理异常。这直接给出按真实执行频度排序的工作清单，替代按静态类别的 `rank_blockers`。

```csharp
// GreaGap.cs（随候选集附带，现有文件扩展）
public static class GreaGap {
    public static event Action<int, int, string> Hit;   // methodId, ordinal, reason
    public static void Unrecovered(int methodId, int ordinal, string reason) {
        Hit?.Invoke(methodId, ordinal, reason);
        throw new GreaGapException(methodId, ordinal, reason);
    }
}
```

**O2 叶方法差分执行（待裁定 D1）。** 对不分配对象、不经元数据初始化守卫、被调全部已解析的方法，在沙箱 WASM 解释器里用原始数据段内存镜像执行原函数，同样的输入喂给编译后的候选 C#，比较返回值和写出的内存。首批对象是定点数学库、协议 `pack`/`print` 程序集和数值公式程序集。可差分的方法数量在 W0 用静态筛选实测，不预设。

```python
# recovery/code/wasm/oracle.py（新）
def differential(method: MethodId, vectors: list[Inputs]) -> DiffReceipt:
    """原函数与候选 C# 在同一组输入上的结果比较；只读原模块，不进入任何产物。"""
    expected = [wasm_sandbox.call(method.function_index, v, memory=image.copy()) for v in vectors]
    actual = csharp_harness.invoke(method.candidate, vectors)       # 复用现有"生成 C# 实际执行"测试夹具
    return DiffReceipt(method, mismatches=[i for i, (e, a) in enumerate(zip(expected, actual)) if e != a])
```

**O3 切片回放。** 用 `features/evidence` 现有的 `compare_events`、`compare_traces` 对比隔离工程与原版录制的事件序列，覆盖启动、主界面和首关。

验收：隔离工程能加载全部 13 个候选程序集并运行到第一个缺口；产出按命中次数排序的 P0 缺口清单；O2 若获准，给出"可差分方法数"实测值和首批差分回执，且**至少用差分发现或排除一类系统性错误**（发现 0 类也要有回执证明覆盖面）。

止损：隔离工程 3 天内无法加载候选程序集，则先只做 O2 和静态可达性，O1 延后到 W4。

#### W2 提升器拆分（约 3–4 天，机械重构，输出逐字节不变）

目的是让后续每一类修复落在一个可单测的文件里，不重写算法。分三步，每步都以"全量语料 `--jobs 8` 导出结果与基线逐字节相同"为门。

1. **格式化与参数对象化。** 用 ruff 格式化两个文件；`_lower` 的 48 个关键字参数收成一个 `Facts` 数据类；闭包变量收成 `LoweringContext`。
2. **嵌套函数提为方法并按主题分文件。** `seq`、`field`、调用绑定、帧处理、分配、泛型、委托各成一个模块。
3. **表达式与文本分离。** `Value.text` 换成表达式节点，C# 文本由独立的打印器生成。

目标包结构（同时完成架构整改的 A3，把 `features/code` 里的算法搬回 `recovery`）：

```
recovery/code/wasm/
  decode.py        # 字节 → 指令（原 wasm_record_structures.instructions）
  cfg.py           # 块树、到达定义网（原 local_webs、tree）
  facts.py         # Facts：布局、调用签名、元数据解析器（原 48 个关键字参数）
  expr.py          # 表达式与语句节点
  lower/           # 每类一个文件：fields.py calls.py frames.py alloc.py generics.py delegates.py control.py
  idioms/          # IL2CPP 惯用法规则，一条规则一个文件，统一接口
  assume.py        # W3：假设规则
  emit.py          # 节点 → C# 文本
  oracle.py        # W1：差分
  prepare/         # 原 state_fragments.prepare 拆分：owners.py members.py bindings.py
```

惯用法规则的统一接口（W2 第 2 步引入，W5 继续把分支迁入）：

```python
# recovery/code/wasm/idioms/base.py
class Idiom(Protocol):
    name: str
    def match(self, at: Cursor, ctx: LoweringContext) -> Match | None: ...
    def rewrite(self, m: Match, ctx: LoweringContext) -> list[Stmt]: ...   # 失败时返回 Gap 节点，不抛异常
    evidence: tuple[str, ...]        # 该规则依赖的事实，进入方法回执

# recovery/code/wasm/idioms/metadata_guard.py
class MetadataGuard:
    """i32.const flag; i32.load8_u; i32.eqz; if … 初始化调用 … end → 无源码对应，整体消除。"""
    name = "metadata-guard"
    evidence = ("initializer-function", "usage-resolver")
    def match(self, at, ctx): ...
    def rewrite(self, m, ctx): return []
```

验收：三步各自的全量导出与基线逐字节相同；拆分后没有超过 150 行的函数、没有超过 120 字符的行；`_lower` 与 `prepare` 两个巨型函数不复存在；现有 3,089 项测试通过；快循环（7 批 23,786 方法样本）仍在约 100 秒内。

止损：某一步无法做到逐字节相同时，定位到具体方法并修到相同为止，不接受"差异可解释"。

#### W3 假设等级与 P0 清零（约 1 周）

把 R3 里行为中立的歧义做成类型化假设规则。每条规则写明适用条件、为什么行为中立、以及产出的标注：

| 假设规则 | 现有根因 | 依据 |
| --- | --- | --- |
| `folded-identical-body` | 多原方法共享一个被调函数 | 候选方法机器码相同，非虚调用时任选其一行为相同；按"调用点静态类型 → 最派生 → 元数据序号最小"确定性选择 |
| `dropped-unused-parameter` | 泛型被调 WASM 签名与源签名不同 | 被调方未读该参数；调用点补 `default`，前提是原调用点没有该实参的求值指令 |
| `unique-by-accessibility` | 接收者身份不一致 | 候选中仅一个在 C# 可访问性与类型兼容规则下合法 |
| `layout-by-usage` | 空布局字段偏移 | 外部类型布局缺失，但偏移、宽度与该类型唯一字段匹配 |

输出示例：

```csharp
[GreaAssumed("folded-identical-body", Candidates = new[] { "Sample.Begin", "Sample.Cancel" }, Function = 48213)]
public void Restart() {
    this.oper.Begin();          // 两个候选在原二进制中是同一个函数
    this.elapsed = 0;
}
```

对 P0 中假设规则仍无法覆盖的缺口，进入有界模型补全：输入是部分体、原指令列表、相关元数据和调用者上下文，输出只替换 `GreaGap` 所在语句，必须通过 L1；可差分的再过 O2。等级记为 `filled`。复用 `code_postprocess` 已有的有界工作进程与预算机制，不新造调度。

验收：P0 内 `gap` 等级方法数为 0；`proven` / `assumed` / `filled` 分别计数并各自可列出清单；每个 `assumed` 方法带规则名和候选集；已有 91,239 个 `proven` 方法状态回退 0；13 程序集仍可发射。

止损：若 P0 中 `filled` 超过 P0 非空方法的 15%，说明提升器在该区域有系统性缺陷，停止补全，回到 W2 的规则层修根因。

#### W4 P0 切片可玩（约 1 周）

把 P0 程序集闭包放入隔离工程，按 O1 遥测逐个消除命中的异常，直到脚本化流程"启动 → 主界面 → 进入首关 → 完成一次升级链"无未处理异常，再用 O3 与原版录制对比。此时才走既有的采用计划事务。

验收：隔离工程 Play Mode 脚本化流程通过，缺口命中 0；与原版事件序列的差异逐项有说明；P0 达到 L3，并形成第一份采用计划（是否执行采用由你验收决定）。

#### W5 IR 化与长尾（持续）

在 P1、P2 上重复"遥测 → 规则 → 假设 → 补全"的循环，同时把 `lower/` 里的分支逐条迁成 `idioms/` 规则，并补上真正的 SSA（解决"帧局部被改写 550""符号局部跨未证合并 427"这类问题）。可以在此阶段评估两件外部能力，各限 1 天试验，以快循环样本的净增量定取舍：用 Binaryen 做提升前的规范化（局部变量 SSA 化、块合并）；用已登记的 Cpp2IL 输出作为调用绑定的第二信源交叉核对。

验收：每个里程碑（建议每 2 周）报告完整矩阵；P1 达到 L3 前不启动 P2 的专项追补。

### 2.3 JS → C# 阶段方案

```mermaid
flowchart LR
    J0[J0 路线收敛] --> J1[J1 结构还原]
    J1 --> J2[J2 类型推断]
    J2 --> J3[J3 兼容层发射到编译通过]
    J3 --> J4[J4 行为对照与切片采用]
```

主线定为：**JS 规范化 → 模块与类结构 → TypeScript 级类型事实 → 语义 IR → 面向"Cocos 兼容层 + JS 语义运行库"的 C#**。先保证语义保真且能编译，再逐步把兼容层调用特化为原生 Unity 写法。

#### J0 路线收敛（约 2 天）

- 四条路线只留一条主线。`code_drafts` / `code_draft_render` 的语法覆盖并入主线的发射器；`code_semantics` 系的类型合同并入类型事实表；`code_architecture_*` 与 `code_project_postprocess` 冻结，不再投入，其有界模型工作进程保留给 J3 的缺口补全。
- 统计全部 15,924 个方法实际用到的 `cc.*` 成员、全局函数和第三方库 API，得到兼容层的范围清单。

验收：公开命令里 JS 代码恢复只有一组主线动作，其余标记为兼容入口；API 使用清单给出"成员 × 引用方法数"，可据此估算兼容层工作量。

#### J1 模块与类结构还原（约 1 周）

Cocos Creator 2.4 的脚本包保留了模块包装和 `cc._RF.push` 注册、`cc.Class({extends, properties})` 或装饰器调用、未被压缩的属性名。按这些结构恢复"模块 → 导出 → 类 → 继承链 → 字段"，替代现在的"未知宿主分组"。字段类型的第二信源是已恢复的 Prefab 与场景序列化值（FR1 已做到 113 个静态字段回读）和 528 份配置表的结构。

验收：未知宿主文件从 3,378 份降到占方法数 5% 以内（建议值）；每个类有继承链和字段表；无法归属的函数单列并说明原因；分母 15,924 / 35,719 不变。

#### J2 类型推断（约 1 周）

把规范化后的 JS 连同 Cocos Creator 2.4.15 自带的 `creator.d.ts` 交给 TypeScript 编译器 API（`allowJs` + `checkJs`），逐标识符、逐成员访问、逐调用取推断类型，写入类型事实表，并标注来源：声明 / 推断 / 序列化数据 / `any`。这是纯静态分析，不执行源码，不违反现有约束。

```js
// recovery/code/js/type-facts.cjs（新）
const program = ts.createProgram(files.concat(creatorTypings), { allowJs: true, checkJs: true, noEmit: true });
const checker = program.getTypeChecker();
visit(sourceFile, node => {
  if (ts.isPropertyAccessExpression(node))
    facts.push({ start: node.getStart(), end: node.getEnd(),
                 receiver: checker.typeToString(checker.getTypeAtLocation(node.expression)),
                 member: node.name.text, declared: !!checker.getSymbolAtLocation(node.name) });
});
```

验收：给出成员访问的解析率（解析到声明成员的比例）和 `any` 残留的模块分布；"成员绑定"问题涉及的 14,785 个方法里，接收者类型已知的比例达到建议值 80%。

#### J3 兼容层发射到编译通过（约 2 周）

两套手写、带单测的 C# 库，一次写好，全部候选共用：

- `Grea.JsRuntime`：`Js.Truthy`、`Js.StrictEq`、`Js.Or`、`undefined` 建模、残留动态值的 `JsValue`。逗号表达式在语义 IR 里做语句提升，不靠运行库。
- `Grea.CocosCompat`：按 J0 清单实现 `cc.Node`、`cc.Component`、事件、`cc.tween`、`cc.find` 等，内部包装 Unity 的 `GameObject`、`RectTransform`。Prefab 已是原生 Unity 资产，兼容层只是访问方式的适配。

示例：

```js
// 原 JS
onLoad() { this.bar.active = !!this.data && (this.count++, this.data.level > 3); }
```

```csharp
// 现状：语法渲染，成员无法绑定、真值与逗号表达式报错
// 目标：语义保真，可编译
public void onLoad() {
    bool t0 = Js.Truthy(this.data);
    if (t0) { this.count++; t0 = this.data.level > 3; }
    this.bar.active = t0;                    // bar: cc.Node（CocosCompat），data: LevelData（J2 推断）
}
```

验收（硬门）：全部 4,306 份候选在隔离 Unity 工程真实编译退出 0；不允许用空实现或抛异常占位换取编译通过，占位数量单列且必须为已知清单；`JsValue` 残留用量按模块报告。

止损：J3 满 2 周仍未编译通过时，按模块切开，先让 P0 切片涉及的模块编译通过并进入 J4，其余模块继续。

#### J4 行为对照与切片采用（持续）

- 纯逻辑模块（随机、数值、棋盘规则）：沙箱 Node 进程执行原函数，与 C# 结果差分（待裁定 D1；FR1 已有"固定原纯函数工厂离线对照"的先例）。
- 表现层：按功能切片在 Play Mode 回放，对照既有四页验收。
- 通过后才进入 `Assets/Game/Scripts`，并把兼容层调用特化为原生写法（可选，逐模块）。

验收：每个切片达到 L3 后提交采用计划；FR2 的进度表以"切片数 × 等级"报告。

### 2.4 节奏与治理

| 规则 | 内容 |
| --- | --- |
| 批次声明 | 每批开工前写三行：目标等级与范围、预期增量、止损条件。 |
| 换杠杆线 | 连续两批的净增量都低于此前三批均值的 30%，下一批必须更换手段，不得继续同类追补。按此规则，WASM 线第 10–12 批（+802、+314、+13）和第 22 批（+101）都应提前触发。 |
| 两级验证 | 日常循环只跑快循环样本和受影响测试；全量导出、13 程序集、全量测试、合同与技能检查只在里程碑执行。 |
| 任务源瘦身 | 任务节点只留：当前状态、下一步、止损条件、最新 `RESULT.md` 链接，建议不超过 30 行。批次明细留在项目 `Analysis/` 的 `RESULT.md` 和 `delivery.json`（已存在），不再复制进任务源，也不再为记账单独提交。 |
| 报告口径 | 所有对外数字都带等级列；"完整""通过"不单独出现。 |

---

## 3. 整改二：架构重构

### 3.1 目标分层

只允许向下依赖；同层的 `recovery` 与 `development` 互不导入，只通过 `contracts` 里的候选清单与回执交接。

```mermaid
flowchart TD
    I["interface/<br/>CLI、MCP、请求解析、回执序列化、命令目录发现"] --> F
    C["compat/<br/>recover / develop 旧 CLI、legacy 透传、provider 桥接"] --> I
    F["features/&lt;模块&gt;/<br/>命令声明 + 用例编排，不放算法"] --> R
    F --> D
    R["recovery/&lt;领域&gt;/<br/>来源解析、候选恢复算法；只写新输出目录"] --> K
    D["development/&lt;领域&gt;/<br/>计划、采用事务、受控写入、回滚"] --> K
    R --> T
    D --> T
    F --> T
    T["contracts/<br/>命令模型、候选清单、回执与 Schema"] --> K
    K["kernel/ + host/<br/>文件、哈希、预算、诊断、平台"]
```

| 层 | 可以依赖 | 不可以 |
| --- | --- | --- |
| `interface/` | 以下全部 | 写业务逻辑、识别恢复或开发后端 |
| `features/` | `recovery`、`development`、`contracts`、`kernel` | 放算法；互相导入其他模块的内部文件（跨模块只走对方 `api.py`） |
| `recovery/` | `contracts`、`kernel`、`host` | 导入 `development`、`features`、`interface`；写目标工程 |
| `development/` | `contracts`、`kernel`、`host` | 导入 `recovery`、`features`、`interface` |
| `contracts/` | `kernel` | 含执行逻辑 |
| `kernel/`、`host/` | 标准库与第三方 | 导入任何上层 |

### 3.2 目标目录

```
src/grea/
  interface/     cli.py  mcp_server.py  application.py  route.py(原 commands/interface.py)
                 catalog.py(原 commands/catalog.py + features/catalog.py 的发现)  runner.py  registry.py
  features/      <14 个模块>/commands.py   # 声明 + 处理函数
                 <模块>/usecases.py         # 跨 recovery/development 的编排（按需）
                 <模块>/api.py              # 供其他模块调用的唯一出口（按需）
  recovery/      source/  package/  asset/  prefab/  layout/  shader/  spine/  unity/
                 code/wasm/  code/js/  code/csharp/  code/llm/
  development/   intake/  adoption/  transaction/  unity/  qa/  build/  server/  config/
  contracts/     command.py(原 commands/model.py + result.py)  candidate.py  receipts.py
                 原根目录 *_contracts.py
  kernel/        io.py  owned_fs.py  output_limits.py  safe_paths.py  hashing.py  diagnostics.py  errors.py
  host/          （不变）
  compat/        recover_cli.py  develop_cli.py  legacy.py  tools/  integrations/  modules.py  binary_provider.py
```

`recovery/` 和 `development/` 的包名保留，原因是固定消费者、实现身份计算（`development/implementation.py`）和测试都按这两个名字锚定，改名的收益小于迁移成本。

### 3.3 调用顺序

**一次命令调用只有一条路径：**

```mermaid
sequenceDiagram
    participant U as CLI argv / MCP run_tool / --request
    participant I as interface.route
    participant C as interface.catalog
    participant H as features.<模块>.commands
    participant A as recovery 或 development 的领域 API
    U->>I: 模块 动作 参数
    I->>C: 查找 (模块, 动作)；旧名经别名表解析到同一条目
    C-->>I: Command(parser, handler)
    I->>I: 解析并校验参数
    I->>H: handler(args)
    H->>A: 调用领域函数（请求对象）
    A-->>H: 候选 / 计划 / 回执
    H-->>I: CommandResult(value, exit_code, diagnostics)
    I-->>U: 序列化一次
```

- `grea recover X`、`grea develop X` 不再各建一棵解析器树和分派函数，而是在 `compat/` 里把旧名经别名表解析成同一个 `Command` 后调用 `interface.route`。
- 核心操作（`CONTRACTS`）已经通过 `core_commands` 注册为命令；`application.dispatch` 只保留 MCP 的 Schema 校验和信封封装。
- MCP 的 `run_tool` 经 `runner` 起隔离进程后，进程内仍是上面这条路径。

**一次完整业务的阶段顺序（以代码线为例），每一步的产物是下一步的唯一输入：**

| 序 | 模块 动作 | 层 | 产物 | 等级 |
| ---: | --- | --- | --- | --- |
| 1 | `source` 获取与解包 | recovery/source | 冻结来源 + 文件清单 | – |
| 2 | `code` 来源索引（WASM 元数据 / JS 结构与类型事实） | recovery/code | 类型、方法、调用索引 | – |
| 3 | `code` 候选导出 | recovery/code | 候选 C# + 逐方法回执 | L0 |
| 4 | `code` 编译审计 | recovery/code/csharp | 审计报告 | L1 |
| 5 | `code` 行为验证（差分 / 缺口遥测） | recovery/code + development/qa | 差分回执、命中清单 | L2 |
| 6 | `qa` 切片回放 | development/qa | 回放与对照证据 | L3 |
| 7 | `project` 采用计划 → 采用 → 冷读复验 | development/intake、adoption | 计划、事务日志、回执 | L4 |
| 8 | `build` | development/build | 制品 | – |

`recovery` 的任何步骤都不写目标工程；从第 7 步起才有受控写入。第 5 步需要隔离 Unity 工程时，由 `features/code/usecases.py` 编排 `recovery` 产出候选、`development/qa` 运行，两个领域包之间不直接调用。

### 3.4 关键模块抽离

| 现在 | 目标 | 说明 |
| --- | --- | --- |
| `recovery/io.py`、`development/io.py`、`safe_paths.py`、`data_io.py`、`common.py`、两份 `owned_fs.py`、两份 `output_limits.py`、两份 `diagnostics.py` | `kernel/` | 合并为一份；差异逐函数比对后取并集，行为不同的保留两个具名函数 |
| 两份 `candidate_snapshot.py`、`recovery/handoff_package.py`、`development/intake_contract.py` 的数据定义 | `contracts/candidate.py` | 候选清单是两个阶段唯一的交接物，定义只能有一份 |
| `commands/model.py`、`commands/result.py` | `contracts/command.py` | 纯数据类型，下沉后 `features → commands → features` 的环消失 |
| `commands/catalog.py`、`commands/interface.py`、`features/catalog.py` 的发现逻辑 | `interface/` | 目录发现是入口层职责 |
| `features/code/` 的 `state_fragments.py`、`wasm_*`、`owner_*`、`method_*`、`generic_declarations.py` 等算法文件 | `recovery/code/wasm/` | 与 W2 同步完成；`features/code/` 只留 `commands.py`、`usecases.py` |
| `recovery/wasm_*.py`（17 个） | `recovery/code/wasm/` | 同上 |
| `recovery/code_*.py`（34 个）与 `*.cjs` | `recovery/code/js/`，模型调用部分进 `recovery/code/llm/` | 与 J0 同步；冻结路线放 `recovery/code/js/legacy/` |
| `recovery/unity_method_overlay.py` | 拆成 `recovery/code/wasm/overlay.py`（来源证据、函数表）和 `development/adoption/method_overlay.py`（写入） | 这是 `recovery ↔ development ↔ features` 三方环的交点 |
| `recovery/layout/` 被 `development/intake.py` 导入的部分 | 布局规范数据进 `contracts/`，算法留原处 | 断开 `development → recovery` |
| `recovery/prefab_*.py`（68 个）、`unity_prefab_*.py` | `recovery/prefab/` 下按 `static/`、`spine/`、`materials/`、`preview/`、`fonts/` 分包 | 纯移动 |
| `recovery/cli.py`、`development/cli.py`、`tools/`、`integrations/`、`modules.py`、`binary_provider.py`、`launch_*.py` 的实现 | `compat/` | 旧入口与三产品时代的 provider 桥接集中一处；根目录 `launch*.py` 留薄壳 |
| `recovery/code_native_probe.py` 等游戏专用件 | 移出到对应游戏工程的 `Tools/`，或泛化后留下 | 按 AGENTS 的"游戏专用 Tools 自包含"处理 |
| `tests/test_grea_development_fix*.py` 等 | `tests/` 镜像 `src/` 结构，按被测模块命名 | 历史批次号留在 Git 历史 |

处理函数的声明方式（替代 `register` + `dispatch` 的 if 链和 `ROUTES` 字典）：

```python
# features/code/commands.py
from grea.contracts.command import action, CommandResult

@action("code", "wasm-candidate", aliases=("recover wasm-code-candidate",),
        help="从 WASM 与元数据导出 C# 候选")
def wasm_candidate(parser):
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--output", "--out", required=True, type=Path)
    parser.add_argument("--jobs", type=int, default=1)
    return _run_wasm_candidate

def _run_wasm_candidate(args) -> CommandResult:
    from grea.recovery.code.wasm import api
    report = api.export_candidates(api.Request(source=args.source, output=args.output, jobs=args.jobs))
    return CommandResult(report.summary(), 0 if report.complete else 1)
```

参数、别名和处理函数在同一处；新增动作不需要改任何中心文件。

### 3.5 迁移步骤

每一步独立可回退，并以命令目录 JSON 的 SHA、CLI/MCP 等价测试和一个固定夹具的候选哈希作为不变量。

| 步 | 内容 | 验收 |
| --- | --- | --- |
| A0 护栏（约 1 天） | 扩展 [test_command_architecture.py](../tests/architecture/test_command_architecture.py)：按 3.1 的规则表用 AST 检查全仓导入；现有违规写入允许清单，清单条目数只许减少。 | 测试在当前代码上通过，允许清单与 1.4 的实测一致；新增任何违规即失败。 |
| A1 `kernel/` 与 `contracts/`（约 2 天） | 合并重复基础模块；下沉命令模型与候选清单定义。 | 同名重复模块从 8 个降到 1 个（`cli` 待 A5 处理）；夹具候选哈希不变；全量测试通过。 |
| A2 断环（约 2 天） | 拆 `unity_method_overlay`；`layout` 规范数据下沉；阶段 CLI 不再被领域包持有。 | `recovery ↔ development`、`recovery → features`、`development → features`、`commands → features` 四组违规清零。 |
| A3 代码域收拢（与 W2、J0 合并执行） | `features/code` 算法搬回 `recovery/code/`。 | `features/code/` 只剩命令与用例文件；`features → recovery` 的私有名导入清零；W2 的逐字节门通过。 |
| A4 `recovery/` 分包（约 2–3 天，纯移动） | `git mv` 加导入改写；有固定外部消费者的旧路径留一行转发模块并登记退休条件。 | `recovery/` 顶层 `.py` 不超过 20 个；全量测试通过；命令目录 SHA 不变。 |
| A5 入口收敛（约 2 天） | `@action` 声明替换 `register`/`dispatch`/`ROUTES`；旧 CLI 与 provider 桥接进 `compat/`。 | `dispatch` if 链删除；`cli.py` 只剩路由、`mcp`、`--version` 三个分支；旧调用经等价测试输出不变。 |
| A6 测试重组（约 1 天） | 测试目录镜像源码结构并改名。 | 测试数量与通过数不变；任一源文件可按路径找到对应测试。 |

排期约束：A0–A2 不改变任何算法文件的字节，可以立即做。A3 必须与 W2 合并成一次改动。A4–A6 会改变实现身份（`development/implementation.py` 以 `development/`、`features/`、`commands/` 的文件为输入），须排在没有在途采用事务的安全点执行，历史计划仍由原固定实现接续。

---

## 4. 排期

单主开发、不启用子 Agent 的前提下按顺序执行。时间是估算，以各阶段验收为准。

| 周 | WASM 样本工程 WASM 线 | JS 样本工程 JS 线 | 架构 |
| --- | --- | --- | --- |
| 第 1 周 | W0、W1（O1 遥测先行） | J0 | A0、A1、A2 |
| 第 2 周 | W2（含 A3） | J1 | A3 |
| 第 3 周 | W3 | J2 | – |
| 第 4 周 | W4：P0 切片可玩 | J3 前半 | – |
| 第 5 周 | W5 开始 | J3：编译通过 | A4、A5、A6（安全点） |
| 第 6 周起 | P1 循环 | J4：切片采用 | – |

两条业务线若仍由同一会话交替推进，建议以周为单位切换，不在一天内来回切。第 4 周末的两个检查点决定后续投入：WASM 样本工程 P0 是否达到 L3，JS 样本工程候选是否在 Unity 编译退出 0。任一未达到，按对应阶段的止损条款处理并向你报告。

## 5. 需要裁定的事项

| 编号 | 事项 | 建议 | 不同意时的影响 |
| --- | --- | --- | --- |
| D1 | 是否允许在无网络、只读输入的沙箱进程内执行原 WASM / 原 JS，仅用于行为对照，产物中不含任何运行时或原码 | 允许 | L2 只能靠隔离工程的缺口遥测与回放，叶方法的数值正确性没有逐方法判据 |
| D2 | `assumed`、`filled` 等级的候选能否进入隔离工程做行为验证（仍不等于采用，采用时逐等级列示） | 允许 | 静态不可判定的缺口（折叠体、被删参数等）永久停在 `gap`，P0 无法清零 |
| D3 | 是否把"13 万方法全量等权推进"改为"P0 切片先到可玩，再扩全量"；全量分母与排除范围不变 | 同意 | 维持现状节奏，第 4 周检查点不成立 |
| D4 | JS 线是否接受"Cocos 兼容层 + JS 语义运行库"作为首个可编译目标，原生 Unity 写法作为后续逐模块特化 | 同意 | 继续逐错误码修语法渲染器，编译通过时间不可预估 |
| D5 | A4–A6 的执行时间窗（会改变实现身份） | 第 5 周，或WASM 样本工程 P0 采用计划冻结之后 | 仅做 A0–A3，目录平铺与入口五族保留 |

## 6. 风险

- **切片可达性分析不全。** 反射、字符串分派和配置驱动的调用不在静态闭包里。用 O1 遥测补：运行时命中的"未在 P0 中的方法"自动升级为 P0。
- **`assumed` 规则引入错误。** 每条规则都要有合成 C# 的反例测试（现有测试夹具已支持生成 C# 的实际执行），并在 O2 可用时做差分抽检。
- **兼容层范围失控。** 以 J0 的 API 使用清单为上限；清单外的 API 不预先实现。
- **重构与在途工作冲突。** 当前工作树有 4 个已修改文件和 2 个未跟踪测试（第 22、23 批），A0–A2 开始前应先提交或收口。
- **本文的局限。** 评估基于源码静态读取、任务源和项目报告，没有重跑全量导出或测试；`assumed` 各规则的实际覆盖量、可差分方法数、兼容层 API 数量都需要第 0 阶段实测，文中相关目标值是建议而非预测。
