# Cocos 存量工程与目标工具

> **用途**：说明 Cocos 目标的存量兼容边界，以及 cocos_project、cocos_convert 的调用与审计范围。  
> **何时阅读**：维护既有 Cocos Creator 目标工程时阅读；新工程统一使用 Unity。  
> **所属技能**：`grea-develop`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 命令与工具

本页涉及的 GREA 入口如下。“说明”列摘自命令帮助、核心操作合同与工具登记（保留英文原文）；参数以 `grea commands <模块> <动作>` 或 `grea system describe-tool` 的实际输出为准。

| 入口 | 类型 | 说明 |
| --- | --- | --- |
| `describe_tool` | 核心操作 | Read one registered tool contract, effects, command and limitations. |
| `list_tools` | 核心操作 | List the complete registered provider/helper inventory, including unavailable entries. |
| `run_tool` | 核心操作 | Run one exact registered command with explicit argv and a new log directory; preserve nonzero/timeout/partial outcomes. Does not grant approval or assert gam… |
| `session` | 核心操作 | Inspect grea identity, catalog digest and readiness without launching providers; optionally check an installed Skill. |
| `cocos_convert`（`grea system describe-tool`） | 登记工具 | 2.4.15 and 3.8.8 bounded serialized objects, explicit UUID closure; unsupported refuses graph |
| `cocos_project`（`grea system describe-tool`） | 登记工具 | Creator3.8.8 create-only five-layer sample |

## 适用边界

新增游戏工程、转换导出、开发、实图和放行统一使用 Unity。本页只服务于既有 Cocos Creator 目标工程与显式兼容调用：Cocos 原包仍可作为恢复输入，Creator 目标暂停新增开发、主动修复与原生验收。用户明确选择 Creator 目标时，来源版本与目标 Creator 3.8.8 分别记录，有限序列化支持不得推广为全版本转换。

## 存量工程与迁移边界

锁Creator3.8.8。Domain为纯数据/规则；Gameplay用例与端口依Domain；Presentation依Gameplay/只读Domain及cc；Services实现端口，处理网络/配置/存储/平台；Bootstrap只装配/启动/释放。纯层不能依赖cc、具体服务或全局定位器，UI不直连网络/发奖。异步结果检查当前会话/生命周期；pending先存再发、同号重试，渲染失败不触发业务重发。

`cocos_project --output new-project --name Example --width 750 --height 1334`生成五层Signal Counter及JSON运行配置。设计尺寸显式可改，750×1334仅竖屏预设，居中等比/安全区与输入坐标一致，不拉伸、不重复乘DPR。正式数值JSON在运行时解析；源配置与派生公共配置有版本/hash，不能再维护SO或另一份手写数值。

`cocos_convert --input file --source-version 2.4.15 --output new-candidate`处理未编译平面对象数组：SceneAsset/Scene/Prefab/Node及列明的基础UI组件。2.4节点尺寸/锚点迁入UITransform，透明度迁入UIOpacity，保留父子关系、局部变换和组件引用。外部资源通过显式UUID映射与SHA验证的JSON/文本/音频闭包；纹理/SpriteFrame/图集trim/旋转/九宫格、Spine、Mask、动画、自定义脚本、skew和编译格式不自动迁移。无法闭合引用或有未知组件时输出blocked_unsupported和对象索引，不发布删掉组件的“成功”图。3.8同代仅基本类型子集，不等于全工程复制。其他2.x、Egret/Laya目标Cocos目前人工原生TS移植，不能宣传自动转换。

保留原资产UUID→目标UUID映射，不删meta重生。不能把2.4类型名原样塞入3.8就称完成；新增通用模板资产可用自己的确定身份，原资产移动沿Editor原生流程。图集/字体/换行、父缩放、空场景/资源导入、二维动画Z尺度、Mask/生命周期分别验证，未覆盖机制明确留待人工制作。工具暂不支持不阻止独立实现。

Creator官方CLI用于实际可用的导入/构建：[官方命令](https://docs.cocos.com/creator/3.8/manual/en/editor/publish/publish-in-command-line.html)。指定实际Editor `--project PROJECT --build "platform=web-desktop;debug=true"`；成功后浏览器开真实构建，核对渲染/输入/资源与设计尺寸。CLI仍需要桌面环境；先协调窗口，不能抢产品Editor。Funplay仅可选探测，缺少时明确未连接，不自动安装。

模板生成、序列化候选、Editor导入、浏览器输入和原版一致性分别记录。详见 工具说明（[Cocos目标工程工具](#cocos-creator-目标工程工具)）。

强制遵守[测试验收与结果交付](../../grea/references/测试验收与结果交付.md)：核心循环、教学、培养截图和连续录像按当前范围覆盖；静态解析不能代替实玩，修前/修后在真实入口核验。

## Cocos Creator 目标工程工具

当前 GREA 源码已提供 `cocos_project` 与 `cocos_convert` 的有限能力，并有自有合成样例验证；生成/转换结果仍是待验候选，不代表目标工程可运行。实际 Editor 导入、TypeScript 编译、浏览器真实输入和渠道验收分别记录。安装后的当前 session 是否加载该能力，调用前以 `session`、工具清单和描述结果核实。仅在用户明确授权的 Cocos 目标范围内使用。

本页记录显式选择的存量 Cocos 兼容操作。当前 Unity 主线通过 source、Prefab、asset 和 code 模块处理来源。仅在已有固定消费者要求时运行其原接口。

调用前从已安装 GREA 根目录使用 `list-tools`、`describe-tool` 核实当前参数；通过 `run-tool` 写入全新输出目录，输入保持只读。不要依赖源码树路径或假定安装了本机 Editor/Node。

### `cocos_project`

生成全新的 Creator 3.8.8 五层 Signal Counter 工程，可用 `--width`、`--height` 指定设计尺寸。模板使用 JSON 运行时读取；纯逻辑层不依赖 `cc`，输入和生命周期由 Presentation/Bootstrap 装配。它不含原游戏资产。已有输出路径会被拒绝；`grea-generated.json` 记录模板版本与文件摘要。

调用前使用 `grea describe-tool '{"tool_id":"cocos_project"}'` 确认当前参数，再用该 ID 通过 `run-tool` 传入设计尺寸和新输出目录。生成记录不证明 Creator Editor、浏览器或渠道已验收。

### `cocos_convert`

仅转换未编译 Creator 2.4.15 到 3.8.8 的基础对象数组，以及同代 3.8.8 有限对象。输入为 `.fire`、`.scene` 或 `.prefab`；来源脚本不执行。可用 `--asset-map` 提供如下 JSON：

```json
{"assets":[{"source_uuid":"...","target_uuid":"...","source":"relative/to/map","target":"assets/path","sha256":"..."}]}
```

`source` 相对映射文件解析，`target` 必须位于 `assets/` 下。当前仅接受 JSON、文本和音频外部资源。Sprite/SpriteFrame/纹理、外部字体、图集、Mask、动画、自定义脚本等明确返回 unsupported，不静默丢弃。

退出码 0 表示有限序列化候选，1 表示存在明确未支持项或引用闭包问题，2 表示坏输入或 IO 错误；任何结果都不能代替 Creator 导入和运行验证。

### `cocos_project --audit-project`

保守检查五层的字面量 import/export/dynamic-import 引用、反向依赖和循环依赖。计算式加载或外部依赖会标记需审阅；该扫描不是完整 TypeScript 解析器。实际类型检查和浏览器运行另行记录。

### 完整恢复与有限子集的边界

全量恢复须在来源支持范围内执行并记录未恢复项。旧项目生成器生成模板或有限集合不能作为完整还原回执。

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| Cocos Creator | 来源引擎与存量目标引擎 | <https://www.cocos.com/en/creator> |
| Spine 运行时 | 骨骼动画运行时 | <https://github.com/EsotericSoftware/spine-runtimes> |
| Node.js | JavaScript 静态解析运行时 | <https://nodejs.org/> |
| TypeScript | 类型推断与脚本 | <https://github.com/microsoft/TypeScript> |
| LayaAir | 来源引擎 | <https://github.com/layabox/LayaAir> |
| Egret Engine | 来源引擎 | <https://github.com/egret-labs/egret-core> |

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。

## 相关文档

- [测试验收与结果交付](../../grea/references/测试验收与结果交付.md)
