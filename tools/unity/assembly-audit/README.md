# 实际 Player 程序集元数据读取器

自有 .NET 8 控制台程序，输入由 `unity_player_audit` 编排预检。Mono.Cecil 精确锁定为 0.11.6，MIT，来源 https://www.nuget.org/packages/Mono.Cecil/0.11.6 ，上游 https://github.com/jbevain/cecil 。运行时使用 Deferred 元数据读取、拒绝程序集解析，不加载被检查 DLL。

读取器按需构建到用户工具目录，也可用 `grea install assembly-audit` 预装。[调用方式与验收范围](../../../plugin/skills/grea-recover/references/Unity原生退出检查工具.md)
