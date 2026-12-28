# 数据契约与能力目录

| 文件范围 | 定义与生成入口 |
| --- | --- |
| `operations.json`、`result.schema.json`、`unity-capabilities.json` 及各领域导出的 Schema | `src/grea/contracts/` 保存源码定义，`scripts/generate_contracts.py` 的 `outputs` 和 `skill_assets` 列出完整导出集合与技能副本。 |
| `commands.json`、技能内的 `GREA命令参考.md` | 各模块声明及共用参数解析器提供目录、字段帮助与操作条件。运行 `scripts/generate_command_reference.py`。 |
| `tool-platform-matrix.json` | `registry.json` 提供工具、别名和平台声明。运行 `scripts/generate_platform_matrix.py`。矩阵记录静态声明。 |
| `development/additive-intake-{2,3,4,5}.schema.json` | 历史 Schema 保留各版本的本地结构。`$defs.packageScript` 由 `src/grea/contracts/intake_packages.py` 定义，生成器覆盖并检查这个片段。 |
| `development/`、`recovery/` 其余未登记为导出物的 Schema | 对应开发事务或恢复流程维护本地合同及消费者测试。|

先改定义，再运行相应生成器。三个生成器都支持只读的 `--check`，检查其负责的导出物。`commands.json` 中的 `conditions`、`inputs`、`effects`、`nextSteps` 为可选说明字段，旧调用方可按需读取已知字段；条件必填规则仍由动作执行时校验。

| 文件 | 类型 | 用途与消费者 |
| --- | --- | --- |
| [operations.json](operations.json) | 操作目录，包含输入 Schema | CLI/MCP 集成方查询操作与参数；不是单一 JSON Schema |
| [result.schema.json](result.schema.json) | JSON Schema | 校验统一响应中的状态、错误、证据与限制 |
| [cocos-evidence.schema.json](cocos-evidence.schema.json) | JSON Schema | 离线结构解析的身份、输出和状态；不证明 Unity 运行验收 |
| [unity-native-exit-policy.schema.json](unity-native-exit-policy.schema.json) | JSON Schema | 已知来源机制的退出清单，不能作为豁免 |
| [unity-player-policy.schema.json](unity-player-policy.schema.json) | JSON Schema | 实际 DLL 的明确类型/引用检查项 |
| [unity-player-manifest.schema.json](unity-player-manifest.schema.json) | JSON Schema | build/source/platform/backend 与完整 DLL 集合摘要 |
| [unity-project.schema.json](unity-project.schema.json) | JSON Schema | 项目配置 profile：路径、工具链、模块、存档与例外 |
| [unity-plan.schema.json](unity-plan.schema.json) | JSON Schema | 只读设计计划；不得作为生成执行许可 |
| [unity-generation-plan.schema.json](unity-generation-plan.schema.json) | JSON Schema | 生成器计划：输入身份、所有权、变更及执行前提 |
| [unity-manifest.schema.json](unity-manifest.schema.json) | JSON Schema | 已生成文件的归属、哈希与恢复身份 |
| [unity-report.schema.json](unity-report.schema.json) | JSON Schema | 静态检查结果；通过不等于已运行 Unity |
| [unity-capabilities.json](unity-capabilities.json) | 能力目录 | 声明支持组合与具名参考工程证据；不是 JSON Schema，也不把参考工程结果套到任意项目 |

`port-plan`、`port-inventory-rules` 和 `port-run` 三份 Schema 属于按系统重写流程，由 `src/grea/contracts/port.py` 生成，用法见[以原版为参照按系统重写](../plugin/skills/grea-develop/references/以原版为参照按系统重写.md)。

运行时导入 Python 定义。导出文件供外部集成和人工查阅，各 Schema 和目录均保留稳定文件名与各自的计划语义。

```sh
python3 scripts/generate_contracts.py --check
python3 scripts/generate_command_reference.py --check
python3 scripts/generate_platform_matrix.py --check
python3 scripts/check_skill_closure.py
python3 scripts/check_docs.py
```

实际调用从 [使用指南](../docs/使用指南.md) 开始。项目输入示例见 [静态配置](../tests/fixtures/unity-project-v1.json) 和 [生成配置](../tests/fixtures/unity-generation-v1.json)；先核对各自支持范围。

## 有限制作输入

`unity-config-authoring.schema.json` 定义闭合标量字段表的制作契约；`unity-native-assets.schema.json` 定义明确 Sprite 与 Transform 动画切片。跨字段范围、主键、目标、坐标和生成所有权由工具完整预检。两者由 `src/grea/contracts/authoring.py` 生成，不改变既有操作 Schema；具体边界见 [制作链](../plugin/skills/grea-develop/references/Unity工程生成与制作工具.md)。

`change-contract.schema.json` 的可选 art_production 约束换皮阶段与后置调优；`art-ledger.schema.json` 描述持续选样/资源/设定与Spine生产状态，供 theme_assets validate-ledger 消费。结构/引用声明通过不等于真实媒体、用户批准或Editor/Player验收；使用说明见 [主题映射](../plugin/skills/grea-develop/references/换皮美术与主题资源.md)。

## 生命周期与本地运营数据

change-contract.schema.json以oneOf显式分开旧v1 ui_ux与有界变更v2；operations.json中的stage/work_mode/delivery_level只作合同/规划，不授予权限。art-ledger新增可选provenance，旧记录仍兼容。operations-event.schema.json由lifecycle_data_contracts生成，定义本地只读事件v1；IANA时区、重复ID/回执、窗口等语义由工具检查。参见[兼容及预览](../plugin/skills/grea-develop/references/变更合同与版本兼容.md)。

供使用者编写输入的 analysis-evidence-input、change-contract、theme-map 和 art-ledger Schema 同时生成到相应 Skill 的 `assets/`。这些是同源生成的分发副本，不单独维护；`scripts/generate_contracts.py --check` 同时核对两处，单装整套 Skills 可直接读取字段与示例。`research-input.schema.json` 是 `analysis-evidence-input.schema.json` 的旧文件名，内容相同，只为兼容保留，技能里不再分发。

