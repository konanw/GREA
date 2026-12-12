调度工具检查了你在改写项 **{{ITEM}}** 中的结果，下列检查没有通过：

{{FAILURES}}

请在当前目录继续修正，不改变任何行为，也不扩大改写范围。仍须遵守上一轮的全部要求：组件类文件连同 `.meta` 位于 `Presentation/<功能>/` 且 guid 不变；`Domain` 与 `Gameplay` 中不出现 `SourceServices.Current.*` 及其别名；不修改改写项范围之外的类、`Packages/` 与 `Analysis/`；临时文件只放在 `GreaRewrite/.baseline/`。

修正后运行 `{{COMPILE}}`，直到输出 `Build succeeded.`，并更新 `GreaRewrite/REPORT.md`。最后一条回复只需一句话说明是否完成与编译结果。
