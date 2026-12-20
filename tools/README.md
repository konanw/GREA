# 工具源码与自有验证样例

Python 执行能力在 `src/grea/` 的功能模块内，通过 `bin/grea` 和 [registry.json](../registry.json) 调度；本目录保存其他技术栈的源码、构建输入和跨工具自有验证样例，不建立第二套工具 ID。

| 目录 | 内容 |
| --- | --- |
| cocos | 可选 Acorn AST 解析与依赖锁；Python 编排在 src/grea/features |
| unity/assembly-audit | 可选 .NET/Cecil 元数据读取器源码和锁，不加载被检查 DLL |
| unity/assembly-retarget | 可选 .NET/Cecil 测试 Player 静态属性调用改向器源码和锁 |
| unity/framework | Foundation、uGUI、Editor 包源码、稳定 meta 与包测试 |
| unity/adapters | 可选程序集适配包 |
| unity/templates | 计数器模板、最小工程模板，以及数值战斗和滑块拼图两个示例 |
| unity/audit、unity/packages | Editor 审计和包安装辅助 C# |
| unity/spine | Spine 运行时构建配置与许可；不附带 vendor |
| unity/fixtures | 自动测试用的自制小工程：战斗模拟、资源放量、平台购买、测试步骤和原生制作 |
| unity/profiles | 可选的新版界面组件包和配套资源 |
| unity/server-client | Unity 连接 Go 服务端的客户端包和测试 |
| server-go | Go 服务端框架、新项目模板、协议工具和本地部署模板 |
| dotnet | 托管程序集清理工具源码，以及协议读取代码的样例 |
| unity/lifecycle-sample | 自有原生接续／可玩增量验证输入与Editor API示例 |
| lifecycle-feedback | 合成事件→配置／兼容／回退预览→本地交接调用示例；复用已有工具 |

按任务选工具见 [工具目录](../plugin/skills/grea/references/外部工具与第三方依赖.md)，参数见 [工具说明](../plugin/skills/grea/references/资源制品与规则检查工具.md)，第三方接入见 [providers](../plugin/skills/grea/references/外部工具与第三方依赖.md)。脚本路径不是工具身份；正式调用使用已登记 ID。

来源解析与恢复实现在 `src/grea/recovery/`，工程事务在 `src/grea/development/`；本目录只放非 Python 技术栈的工具源码。
