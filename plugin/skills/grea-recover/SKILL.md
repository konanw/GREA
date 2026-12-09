---
name: grea-recover
description: 游戏恢复阶段：在授权范围内识别和提取原包证据，通过 GREA 将 Unity Mono/IL2CPP 或受支持的 Cocos/Laya/Egret/H5 来源恢复为独立 Unity 候选，核对代码、资源身份与原生交接。只读取证不自动转换；已有可维护工程的功能迭代、换皮和去残留转开发阶段。
---

# GREA · 来源恢复与候选交接

涉及原版游戏画面时，明确向用户索取录屏或截图，复用已交付的材料，按功能提炼并保存可回查的关键证据。见[用户录屏与截图的采集和归档](../grea/references/测试验收与结果交付.md#用户录屏与截图的采集和归档)。

新增游戏工程、转换导出、开发、实图和放行统一使用 Unity。Cocos 原包仍可作为恢复输入；Cocos/Creator 目标仅保留既有显式兼容入口和历史证据，暂停新增开发、主动修复与原生验收。

先读[恢复流程与初版交接](references/恢复流程与初版交接.md)和[执行规则与术语](../grea/references/执行规则与术语.md)。选择只读取证或获准完整恢复；输出范围由当前任务决定，缺少源引擎/目标时先辨识，不猜参数或替换目标。

JS 全量代码恢复采用[完整候选与审计流程](references/JavaScript代码恢复与审计.md)：全量导出、按唯一源方法汇总共性问题、集中修复后全量复验；候选数量与原生采用分别报告。

Cocos 转 Unity 时，先用原 Prefab 的一个代表节点验证目标框架的原生能力和官方包，再评估兼容的成熟插件。GREA 来源恢复将已验字段映射批量生成到候选工程；自定义适配限于最小验例能复现的缺口。见[目标能力选型与批量映射](references/跨引擎原生转换规范.md#目标能力选型与批量映射)。

## 按来源和目标加载

| 任务 | 参考 |
| --- | --- |
| 包体、资源与引用提取（Unity 来源） | [Unity 来源工程重建](references/Unity来源工程重建.md)；补原版体验时读[原版运行与内容取证](../grea-research/references/原版运行与内容取证.md) |
| 从原包完整恢复Prefab、追查源组件/字段/事件遗漏 | [独立对照与源分母](references/恢复流程与初版交接.md#prefab完整恢复的独立对照)；普通已维护Prefab迭代仍转开发阶段 |
| 一组完整页面/Prefab 批量恢复、布局组件图片整改及采用 | [Prefab 与视觉资产恢复](references/Prefab与视觉资产恢复.md)；使用 GREA 的 `prefab` 模块，先静态完整再接既有业务 |
| 模型、纹理、图集、Shader、动态字体和动画可编辑恢复 | [Prefab 与视觉资产恢复](references/Prefab与视觉资产恢复.md) |
| Unity 原包 → Unity 候选 | [Unity 来源工程重建](references/Unity来源工程重建.md)；IL2CPP/DummyDLL/真实源码的可信度分别记录 |
| 非 Unity 来源 → 原生 Unity | [跨引擎原生转换规范](references/跨引擎原生转换规范.md)（含行为一致性）；Cocos 来源另读[Cocos Creator 到 Unity 映射](references/Cocos到Unity映射.md) |
| 查询既有 Cocos 目标兼容契约 | [恢复流程与初版交接：Cocos 目标](references/恢复流程与初版交接.md#cocos目标)；源版本、目标版本和固定provider能力分别核对 |
| Cocos 结构、序列化（含 CCON）与源码证据 | [Cocos 离线解析工具](references/Cocos离线解析工具.md) |
| IL2CPP 辅助解析、Frida、ARM32 Android 旧模拟器、Shader 检查 | [逆向分析辅助工具](references/逆向分析辅助工具.md)；只按需使用 |
| 跨引擎候选的原生出口 | [Unity 原生退出检查工具](references/Unity原生退出检查工具.md)；静态、Editor、Player证据分别记录 |

完整恢复按[恢复流程与初版交接](references/恢复流程与初版交接.md)核来源去向和候选；转换逻辑在 GREA 的来源恢复实现中维护。Unity Prefab/Scene通过原生接口操作，不外部手改YAML。真正原生Unity来源使用原生运行时/资产时，跨引擎原生门可记不适用并说明；WebView/WASM宿主不能据来源名豁免。

本阶段出口是独立候选、源ID到目标资源/代码映射、适用的原生检查和缺口清单。清单、lookup、空壳、IR、exit0或导入成功都不等于完整可玩游戏。缺失业务、界面、服务器或存档接续交[开发阶段](../grea-develop/SKILL.md)；采用与三方合并由GREA 的工程采用命令执行，保护既有工作工程。

来源盘点使用 `grea source inspect`，静态资产和原宿主方法分别进入 Prefab、asset 与 code 模块。见[来源恢复操作手册](../grea/references/来源恢复操作手册.md)。
