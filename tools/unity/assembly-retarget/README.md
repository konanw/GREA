# 托管程序集静态属性调用改向器

自有 .NET 8 控制台程序，由 `grea qa viewport-player` 编排。Mono.Cecil 精确锁定为 0.11.6，MIT，来源 https://www.nuget.org/packages/Mono.Cecil/0.11.6 ，上游 https://github.com/jbevain/cecil 。按规格把选定程序集中对静态只读属性（如 `UnityEngine.Screen.get_width`）的 `call` 改为同签名的垫片 getter，只写出有改动的副本，不执行被修改的代码。

按需构建到用户工具目录。[调用方式与适用范围](../../../plugin/skills/grea-develop/references/后台Player竖屏视口.md)
