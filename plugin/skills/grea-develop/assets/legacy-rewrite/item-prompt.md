# 改写项 {{ITEM}}：{{TITLE}}

先读 `GreaRewrite/RULES.md`（共同规则，不可违反），再读本轮的架构说明：{{ARCHITECTURE}}。

## 目标

{{GOAL}}

{{RESIDUE_RULE}}

{{TWEEN_RULE}}

## 范围（只能修改这些路径）

{{SCOPE}}

## 共享路径（任何改写项都可修改，改动保持最小）

{{SHARED}}

## 参考（只读，改写时对照）

{{READ}}

## 交付

1. `{{COMPILE}}` 输出 `Build succeeded.`。
2. 按共同规则写好 `GreaRewrite/REPORT.md`。
3. 结束前运行 `python3 GreaRewrite/self_check.py`：它执行与调度工具相同的检查（编译、范围、残留、类型化、遗留预算、报告），输出“自检通过”才算完成；未通过时按列出的问题修正后再运行。不要为了通过检查而切断接线、搬移逻辑或改名绕过（见共同规则第 9、10、14、15 条）。

最后一条回复只需一句话说明是否完成与编译结果。
