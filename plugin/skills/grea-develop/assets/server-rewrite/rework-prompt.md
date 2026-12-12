# 改写项 {{ITEM}} 返工：{{TITLE}}

调度器检查本项时发现以下问题，请逐条修正。共同规则见 `GreaRewrite/RULES.md`，范围与目标不变。

{{FAILURES}}

## 范围（只能修改这些路径）

{{SCOPE}}

## 共享路径

{{SHARED}}

修正后再运行 `python3 GreaRewrite/gate.py`，确认输出 `Build succeeded.`，并在 `GreaRewrite/REPORT.md` 中补充本次修正的内容。
