# 恢复模块的拆分与收敛方案

状态：2026-11-30 起草。第二部分已按用户决定实施（11 个模块删除，2 个文档化 API 保留）；第一部分的两个超大模块已于 2026-11-30 至 12-01 拆分，并补了阶段契约测试和真实样本工程的对照；同样的方法也用于 ARM64 的三个超大单元（见下文“实施记录”）。来源是 2026-11-30 的 GREA 整体评审。这里的每一项改动都会改变恢复检查点签名（见 `tests/architecture/recovery-signature-files.json`），已保存的恢复阶段届时需要重新计算，所以安排在版本边界一次性完成。

## 一、两个超大模块

| 模块 | 体量 | 结构 |
| --- | --- | --- |
| `recovery/code/wasm/state_fragments.py` | 6522 行，478 KB | 4 个顶层函数，其中 `prepare()` 约 6400 行，内部是大量嵌套闭包，共享外层的局部状态 |
| `recovery/code/wasm/wasm_state_ir.py` | 5006 行 | `_lower()` 接收一百多个关键字参数，选项在多层辅助函数之间逐层透传 |

**问题**：在函数内部改动时，无法确定会影响哪些闭包；新增一个选项，要同时改调用方、`_lower()` 和中间各层的透传。测试只能从最外层入口进入，定位失败点很慢。

**为什么不能直接拆文件**：闭包读写的是同一组外层局部变量。把它们直接搬到别的文件，要么变成大量参数，要么改成全局状态，两者都比现在更糟。

**方案**，按顺序进行，每一步都在既有测试全部通过后单独提交：

1. **显式上下文**：
   - 把 `prepare()` 闭包共享的局部状态收拢为一个数据类（例如 `FragmentContext`），闭包改为接收这个上下文的普通函数。行为不变，只是把隐式共享改成显式共享。
   - `_lower()` 的关键字参数按用途分成几个冻结数据类（帧布局、调用解析、对象 ABI、诊断开关等），入口只接收这几个对象。
2. **按阶段拆模块**：
   - 上下文显式化以后，按阶段拆成同一包下的若干模块，例如输入校验、布局推断、片段生成、复核。
   - 原模块保留入口函数作为门面，调用方无需改动。
3. **补阶段级测试**：每个阶段有自己的输入和输出断言，不再只能从最外层入口测试。
4. **签名同步**：拆分后的新文件逐一列入 `recovery-signature-files.json`，`test_stage_signature_coverage` 要求原文件中的代码继续被签名覆盖。

**验收**：
- `tests/recovery` 全量通过；
- 同一组 WASM 样本在拆分前后生成的候选逐字节一致（保存一份拆分前的产物作为对照）。

### 实施记录

实际做法与上面的第 1 步不同：没有另建上下文数据类，而是用 AST 改写工具把超大函数机械地转成类，闭包共享的局部变量成为实例属性，嵌套函数成为方法；每次调用新建一个实例，状态不跨调用保留。转换后再按主题把方法搬到混入类模块。`_lower()` 的关键字参数仍按原样接收，但它们在入口处一次性成为实例属性，方法之间不再逐层透传。

- `state_fragments.prepare()` → `_Prepare` 类，方法拆入 `state_fragment_layouts`、`_types`、`_calls`、`_events`、`_generics` 五个模块。之后 `prepare()` 本身再按阶段拆分：
  - 7 个阶段方法：读取输入、所有者与槽位、运行时辅助、异常、代码注册、逐方法降低、写出；
  - 循环体成为 `lower_method(i)`，其中再分取源码、描述、提升、记录四步，共享每个方法新建的 `_MethodState`；
  - 新模块为 `state_fragment_inputs`、`state_fragment_methods`；`state_fragments.py` 由 6664 行降到 75 行。
- `wasm_state_ir._lower()` → `_Lower` 类：
  - 辅助方法拆入 `wasm_state_ir_calls`、`_fields`、`_locals`，共享值与常量移入 `wasm_state_ir_values`；
  - 指令循环 `seq` 的 54 个分支按类别拆成四个处理方法，分别位于 `wasm_state_ir_stack_ops`、`_call_ops`、`_memory_ops`、`_control_ops`；
  - 循环状态中确实跨分支共享的 6 个变量放在每次 `seq` 调用的 `_SeqState` 上；分支只读的变量在分派前交给它；其余为各分支自己的临时变量。
  - 调用分支原是一条约 1070 行的顺序流水线，拆成 10 个阶段方法，`call_op` 依次执行，任一阶段结束本条指令即返回：
    - `wasm_state_ir_call_ops`：`call_key` 按调用形式解析被调用者（投影、内联接口、上下文、间接/rgctx 槽、直接）；`call_target` 按派发方式确定目标（强制、泛型接口、虚/接口、泛型方法）；`call_arguments`；
    - `wasm_state_ir_call_helpers`：运行时辅助调用，按种类分为分配、异常、内存搬运与清零、类型检查四个阶段；
    - `wasm_state_ir_call_emit`：普通调用的接收者、调用表达式与结果；
    - 跨阶段传递的 14 个名字放在每条调用指令新建的 `_CallState` 上，生命周期与原先的局部变量相同。
  - `wasm_state_ir.py` 由 5006 行降到约 800 行；拆出的模块均不超过 560 行。
- 新模块所在的 `code/wasm` 不在 `recovery-signature-files.json` 的清单中，不需要登记。

同样的方法也用于 ARM64 的三个超大单元（不在原方案范围内）：
- `PlayerFlow`（2282 行）：方法拆入 `player_flow_guards`、`player_flow_memory`；指令循环 `region` 的 38 个分支拆入 4 个 `player_flow_*_steps` 模块；
- `Blocks.body`：52 个分支拆入 4 个 `player_blocks_*_steps` 模块，模块级辅助函数移入 `player_blocks_support`；
- `player_calls.call`（827 行）：拆为特殊目标、框架值、普通调用三个阶段函数。
- 处理方法的返回信号定义在 `player_flow_signals`：`OP_UNHANDLED`、`OP_CONTINUE`、`Return(x)`。

其后又按阶段拆了五个超大函数：
- `components.recover_components`（ARM64，518 行）：拆为 4 个阶段；
- `wasm_state_ir._lower` 的入口准备（519 行）：拆为 6 个阶段方法。未成为属性的选项只传给用到它的阶段；
- `features/source/recovery._convert`（688 行）：拆为 6 个阶段；
- `code_draft_render._Renderer.expr`（624 行）：按节点种类分为 4 组；
- `prefab_component_coverage.assess`（688 行）：拆为 5 个阶段。

后两个文件在恢复检查点签名清单中，其提交标题注明“改变恢复签名”。合入正在续跑转换的分支后，已保存的恢复阶段需要重新计算，宜放在版本边界合入；其余拆分不影响签名。

`runtime_selection.expand`（943 行）也做了机械拆分的试算，没有提交：跨阶段共享的名字多达 109 个，主遍历阶段入口要取约 60 个别名，机械拆分只会把耦合摊开，看不出改进。它需要设计层面的改造：把 23 个已校验的选项收为选项对象，把目录、分派读取器收为各自的对象，之后再按阶段拆分。

拆分工具对行为等价的约束：
- 名字是否跨阶段共享，由定值分析判定；
- 闭包读取、且在其后被重新赋值的名字，一律经状态对象共享；
- 阶段内（含循环内）的 `return` 都改为阶段信号；
- 局部 import 由各阶段重复执行；
- 新增的辅助类插在函数的装饰器之前。

验证方式：
- 测试用例层面：pytest 插件记录拆分前后每一次 `prepare()` / `_lower()` 调用的规范化结果哈希或抛出的异常，逐条比较，并要求 `tests/recovery` 全量通过。`tests/recovery/code/wasm/test_state_ir_stages.py` 检查处理组顺序、调用阶段顺序与提前结束、每条指令的状态对象。
- 真实样本层面（同时有 WASM 与 ARM64 输入的样本工程，以 1.3.0 的输出为基线）：
  - WASM 冻结套件 `frozen-r42`（Player 范围）重放：74,541 个方法 0 变化，9 个程序集二进制逐字节一致；
  - ARM64 Player 路径（`player-request.json`）导出 4,306 个文件逐字节一致。一次导出中，`region` 执行约 21 万次，`Blocks.body`、`call` 各约 3.9 万次；
  - ARM64 全包路径（`request.json`）也一致，但它不经过上述 ARM64 模块，不能作为这些拆分的证据。

  - `_lower` 入口拆分同样经冻结套件重放，结果逐字节一致；`recover_components` 经 ARM64 Player 路径导出，结果逐字节一致。
- `_Renderer.expr`、`render`、`assess` 的 24,604 次最外层调用，结果哈希与拆分前逐条一致。`_convert` 由命令登记在导入时保存了函数对象，跟踪不到，依据是 `tests/recovery` 全量通过。

尚未完成：
- WASM 全包（133,490 个方法）的候选对照；冻结套件只覆盖 Player 范围；
- `runtime_selection.expand` 的设计层面改造（见上）；
- 其余 400 行以上的函数多在签名文件中，例如 `code_drafts._prepare`、`pipeline/package.convert_package`、`targets/unity.plan`；宜与签名变更一并安排。

## 二、只被测试引用的恢复模块（已处置）

2026-11-30 用导入图统计：以下模块没有被产品代码导入，也没有通过 registry、文件路径或动态方式使用，只有测试引用它们。两个以子进程按文件路径启动的 worker（`unity_hydrate_worker`、`unity_prefab_schema_worker`）实际在用，不在此列。

用户 2026-11-30 的决定与处置：

- **删除（连同各自测试，共 11 个）**：
  - 9 个从未接入命令的模块：`code_architecture_bindings`、`prefab_spine_components`、`prefab_pure_lowering`、`prefab_preview_spriteframes`、`prefab_spine_binding`、`prefab_behavior_probe`、`prefab_static_acceptance`、`integer_expressions`、`unity_references`。Git 历史中，它们从未被其他产品代码引用过。
  - 2 个调用方已删除的模块：`prefab_static_font_completion`、`prefab_static_presentation`。
- **保留**：
  - 技能文档作为 API 介绍的 `json_provenance`（`link_tables`）与 `unity_animation_bindings`，供扩展调用。
  - 近期仍在开发、等待接入命令的 `unity_resource_members`、`wasm_memory_paths`、`wasm_host_memory`、`prefab_static_particle`。

## 三、不在本方案内

- `features.system.registry_doctor → application` 这一条跨层依赖保留在允许清单中。它是兼容 helper，职责就是通过应用层输出旧格式的诊断结果，而 helper 必须位于 `grea.features.<模块>` 下才能被发现。
