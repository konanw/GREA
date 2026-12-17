# 后台 Player UI 冒烟

适用于 macOS 独立 QA Player。入口和按钮走旧 Input Manager 的 uGUI `StandaloneInputModule`。窗口巡检可由项目直接打开窗口并观察结果。应用打包为 `LSBackgroundOnly`，运行使用批处理和 Metal。批处理 Player 的 `Screen` 固定为 640 × 480，需要按 750 × 1334 等设计视口排版时，见[后台 Player 竖屏视口](后台Player竖屏视口.md)。验收要求见[Mac App 无窗口后台验收](Player自动化验收与虚拟输入.md#mac-app-无窗口后台验收)。

按窗口生命周期和项目配置批量巡检 uGUI 时，见 [Unity 全窗口冒烟](Unity全窗口冒烟.md)。

## 准备模板

在项目的 `Tools/` 下保存 C# 适配器。将其父级扩展根放入 `GREA_CODE_EXTENSIONS`。多根使用系统路径分隔符。显式引用唯一的相对路径并固定内容 SHA256。已有恢复扩展的配置可继续使用。QA 只读取请求选定的 C# 文件。

```json
{
  "schemaVersion": 1,
  "contract": "grea-qa-smoke-prepare/1",
  "adapter": {
    "path": "project_qa/SmokeAdapter.cs",
    "sha256": "填入适配器文件的64位小写SHA256"
  }
}
```

```sh
grea qa smoke-prepare --manifest prepare.json --expected-manifest <prepare-sha256> --output template
```

将输出的三个 C# 文件纳入 QA 构建同一运行时程序集。使用项目选择的目录和程序集，将适配器自己的依赖一并放入测试构建。若项目自己的 QA 程序集已经编入 `GreaDevelopmentPlayInput.cs`，复用同版本源码。产物 `smoke-template.json` 固定模板、虚拟指针和适配器的 SHA256。模板与编辑器探针是两个独立采用入口。

用 `[RuntimeInitializeOnLoadMethod(RuntimeInitializeLoadType.BeforeSceneLoad)]` 调用 `GreaDevelopment.Smoke.SmokeRunner.Register(new ProjectSmokeAdapter())`。适配器继承 `GreaDevelopment.Smoke.SmokeAdapter`，按以下合同接项目现有逻辑。

| 成员 | 项目提供的行为 |
| --- | --- |
| `IsReady` | 检查入口流程已完成、可进入巡检的业务状态。 |
| `NextEntryButton()` | 在入口尚未就绪时返回下一枚可点击的 uGUI Button。可等待业务事件后返回，或返回 null 继续等待。每个按钮实例最多自动点击一次。 |
| `Buttons()` | 枚举 `new SmokeCase(id, () => ResolveButton(id))`。枚举时固定目标 ID，执行时用回调重新查找节点。 |
| `Windows()` | 枚举 `new SmokeCase(id, () => OpenWindow(id))`。打开后同一 ID 应出现在 `ActiveWindows()`。 |
| `ActiveWindows()` | 返回当前可见窗口的稳定 ID。运行时用前后集合差计算新开的窗口。 |
| `RestoreBaseline(opened)` | 切回本轮巡检的起点，例如关闭新开的窗口。必须能处理空集合。 |
| `MissingResource(message)` | 可选，从项目日志提取缺件 ID。此回调在日志线程执行，只做字符串处理。 |
| `EntryTimeoutSeconds`、`SettleSeconds`、`BetweenCasesSeconds` | 可选，默认 600、3、1 秒。分别等待入口完成、单项观察和恢复基线。 |

ID 在同一模式内唯一，顺序在重启时稳定。入口选择器应返回当前可见、可交互、可射线命中的按钮。运行时检查最上层命中后排队移动、按下和释放，uGUI 按正常输入模块分派。运行层保留提交到虚拟指针的状态数，业务是否到达仍用适配器判定和窗口、日志证据核对。Input System UI 输入模块需另用支持该后端的测试入口。

## 运行后台 Player

```sh
grea qa player-run --manifest build/artifact-manifest.json --expected-manifest <artifact-sha256> \
  --smoke entry --duration 900 --attempts 3 --output smoke-run
```

`--smoke windows` 改用窗口巡检。图形冒烟与 `--headless` 互斥。每次由现有 `PlayerSession` 启动本次拥有的 PID，单独隔离用户目录并核对运行时的存档位置。启动回执记录设备、实际视口、DPI、Unity 构建身份和系统前台 PID。单项证据另有前台采样、Unity 焦点、UTC 时间、日志诊断和离屏截图。

`--duration` 是所有尝试的总预算。图形冒烟支持 1–14400 秒，默认 10 秒，入口长流程应显式设置。退出收尾另有短暂宽限。`--attempts` 默认 1，支持 1–10。如果 Player 在单项进行中异常退出，将该项记作崩溃，重启后用新用户目录走入口，只执行同一清单中尚未尝试的项。超时、适配器终止、未通过启动校验或无法确认中断项时保留证据并结束。

合并后的 `smoke.jsonl` 按清单顺序输出，原始进程、单项观测、截图和 Unity 日志在各 `attempt-NN/`。已完整巡检且发现错误、缺件、跳过或崩溃时返回部分完成。只有持有完成回执、正常退出且覆盖完整清单才标记巡检结束。产品玩法、视觉、存档持久化和冷启动可用性仍按相应用例核验。

## 关联服务端日志

```json
{
  "schemaVersion": 1,
  "contract": "grea-qa-smoke-report/1",
  "results": {
    "path": "smoke-run/smoke.jsonl",
    "sha256": "填入JSONL文件的64位小写SHA256",
    "format": "grea-smoke-v1"
  },
  "gateway": {
    "path": "gateway.jsonl",
    "sha256": "填入网关日志的64位小写SHA256"
  },
  "tailSeconds": 1,
  "ignoreCommands": []
}
```

```sh
grea qa smoke-report --manifest report.json --expected-manifest <report-sha256> --output smoke-report
```

路径可使用绝对路径或相对于清单的路径。网关可省略。提供网关时输入为本次测试对应的 JSONL，`recv` 和 `unserved` 行用 `event`、带 UTC 偏移的 `time` 和整数或字符串 `cmd`。时间窗两端都包含，末端追加 `tailSeconds`（默认 0，最大 60）。一个命令在单项内去重。重叠窗口会各自归入匹配请求，应按时间关联证据解读。未提供网关或无完整时间窗的用例显示未关联。

可指定 `entries-v1` 读取历史 `entries.jsonl`，或指定 `windows-v1` 读取历史 `windows.jsonl`。后者缺少时间戳时仍汇总打开结果、错误、缺件和空图计数。输出 `smoke-report.md` 和 `smoke-report.json`。报告命令的成功状态表示输入固定且报告生成完成。
