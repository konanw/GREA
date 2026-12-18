# 合并改写项 {{ITEM}}：{{TITLE}}

你现在在集成副本中工作。本项的改动已经应用进来，但出现了下列问题：

{{FAILURES}}

请解决冲突和门禁失败。要求：
- 同时保留本项与之前已合并各项的行为；
- 不删除其他项的代码或测试；
- 不改动框架的引用：`go.mod` 里框架的版本不变，不加 `replace`，不建 `go.work`。

完成后运行 `python3 GreaRewrite/gate.py`，确认输出 `Build succeeded.`。共同规则见 `GreaRewrite/RULES.md`。
