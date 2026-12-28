# GREA 命令参考

> **用途**：列出 16 个功能模块的全部公开动作、必填参数与可选参数。  
> **何时阅读**：选定模块后核对参数时查阅；内容由脚本从实际解析器生成，不手工编辑。  
> **所属技能**：`grea`；共同规则见[执行规则与术语](执行规则与术语.md)，调用与回执语义见[工具调用与证据契约](工具调用与证据契约.md)。

此表由实际执行用的参数解析器生成（`scripts/generate_command_reference.py`）。运行 `grea commands 模块 动作` 查看字段帮助和互斥要求，追加 `--json` 可读取类型、默认值及结构化清单。

命令格式为 `grea 模块 动作 [参数]`。也可用 `grea --request 参数文件 模块 动作`，文件内容是一个 JSON 对象，键为去掉前导短横线的参数名；重复参数用数组，开关用布尔值。文件名 `-` 表示标准输入。同一调用选择一种输入方式。

标准回执含 product、version、command、status、exit_code、result 和 diagnostics。result 保留操作自己的材料和原生验证结果。0 表示本次调用成功，1 表示部分完成或有检查发现，2 表示错误，3 表示阻塞；外层退出码继承实际操作。

## 常用命令

`grea commands` 默认列出这些命令，`grea commands --all` 列出全部。清单只影响显示，其余命令照常可用；由其他命令的报告点名的步骤按报告执行。

| 任务 | 命令 | 用途 |
|---|---|---|
| 从原包得到 Unity 工程 | `grea workflow to-project` | 一条命令把 Cocos 原包转成能打开的 Unity 工程 |
| 从原包得到 Unity 工程 | `grea workflow run-status` | 查看一个流程进行到哪一步，或结果如何 |
| 从原包得到 Unity 工程 | `grea workflow run-resume` | 从上次完成的步骤继续一个流程 |
| 从原包得到 Unity 工程 | `grea workflow run-stop` | 停止一个流程和它启动的 Unity，之后可以继续 |
| 从原包得到 Unity 工程 | `grea source unpack-wxapkg` | 解开微信小游戏包 |
| 从原包得到 Unity 工程 | `grea source decrypt-v1mmwx-wxapkg` | 用 AppID 解密有权处理的微信加密包 |
| 从原包得到 Unity 工程 | `grea source unpack-xapk` | 解开 APK 或 XAPK |
| 从原包得到 Unity 工程 | `grea source convert` | 只做转换，支持 Cocos、Unity 等来源和全部选项 |
| 从原包得到 Unity 工程 | `grea source inspect-unity` | 查看一个 Unity 资源文件里的对象 |
| 从原包得到 Unity 工程 | `grea project native-import` | 启动 Unity 导入转换结果并核对 |
| 从原包得到 Unity 工程 | `grea project merge-conversion` | 把多批转换结果合并到工程副本 |
| 从原包得到 Unity 工程 | `grea asset check-conversion` | 检查转换后的工程，并给出对应的修复命令 |
| 从原包得到 Unity 工程 | `grea code draft` | 把来源里的 JavaScript 代码导出为 C# 草稿 |
| 分析材料 | `grea workflow analyze` | 一条命令从原包生成技术栈和量级分析报告 |
| 分析材料 | `grea analyze scan-package` | 识别原包的技术栈、平台信息和量级，结论附证据 |
| 分析材料 | `grea analyze report` | 把原包分析和分析判断汇成一份本地 HTML 报告 |
| 分析材料 | `grea analyze inspect-target` | 清点文件或目录的内容、大小和校验值 |
| 分析材料 | `grea code query-methods` | 在来源代码里查方法 |
| 分析材料 | `grea evidence video-manifest` | 登记录屏文件的校验值、时长和音轨 |
| 分析材料 | `grea evidence video-sheet` | 从录屏抽取带时间的画面拼图 |
| 分析材料 | `grea evidence side-by-side` | 把参照和现在的截图或录屏并排，录屏按同一时刻对齐 |
| 接收和修改工程 | `grea project inspect` | 查看工程的引擎、版本和资源 |
| 接收和修改工程 | `grea project validate-unity-project` | 检查工程的目录、依赖和程序集 |
| 接收和修改工程 | `grea project adopt-plan` | 计划把转换结果并入现有工程 |
| 接收和修改工程 | `grea project adopt-apply` | 执行并入计划，并在 Unity 中核对 |
| 接收和修改工程 | `grea prefab intake-plan` | 计划向现有工程新增 Prefab |
| 接收和修改工程 | `grea prefab intake-apply` | 执行新增 Prefab 的计划 |
| 接收和修改工程 | `grea project compile-check` | 不开 Unity，十几秒查一遍代码编不编得过 |
| 接收和修改工程 | `grea project merge-gate` | 合入一个提交，并行跑项目自己的检查，全过才推进分支 |
| 接收和修改工程 | `grea project unity-plan` | 计划一次 Unity 操作，例如修改 Prefab、移动资源、构建 macOS 包 |
| 接收和修改工程 | `grea project unity-apply` | 执行 Unity 操作计划 |
| 接收和修改工程 | `grea project unity-recover` | 恢复中断的 Unity 操作 |
| 资源、界面和动画 | `grea asset references` | 列出工程里的资源引用 |
| 资源、界面和动画 | `grea art inventory` | 列出工程里要替换的素材：尺寸、用途和分批 |
| 资源、界面和动画 | `grea asset image-compress` | 无损压缩 PNG |
| 资源、界面和动画 | `grea asset spine-upgrade` | 把 Spine 3.8 数据升级到 4.3 |
| 资源、界面和动画 | `grea ui inspect` | 读取 Prefab 的界面结构 |
| 资源、界面和动画 | `grea ui theme-assets` | 检查并打包换皮图片 |
| 资源、界面和动画 | `grea ui visual-audit` | 检查运行画面里的白块、重叠文字和丢失图片 |
| 资源、界面和动画 | `grea anim compare` | 逐帧比较动画与参考数据 |
| 配置和代码 | `grea config schema-validate` | 按格式定义检查配置表 |
| 配置和代码 | `grea config schema-generate` | 按格式定义生成读取配置表的 C# 和 Go 代码 |
| 配置和代码 | `grea config reference-audit` | 找出没有定义的文本编号、错误码和其他编号 |
| 配置和代码 | `grea code style-check` | 按项目自己的规则检查代码写法 |
| 配置和代码 | `grea code rewrite-plan` | 计划一次工程代码重写 |
| 配置和代码 | `grea code rewrite-run` | 运行代码重写任务，可中断后继续 |
| 游戏服务端 | `grea server server-go-project` | 新建 Go 游戏服务端 |
| 游戏服务端 | `grea server framework-sync` | 更新项目里的服务端框架副本 |
| 游戏服务端 | `grea server framework-check` | 确认框架副本没有被改动 |
| 游戏服务端 | `grea server config-build` | 生成服务端与客户端的配置包 |
| 游戏服务端 | `grea server check` | 检查格式、运行测试并试编译 Go 服务端 |
| 游戏服务端 | `grea server local-bundle` | 生成随客户端发布的本地服务 |
| 游戏服务端 | `grea server stack` | 生成开发用的部署包 |
| 测试和验收 | `grea workflow to-player` | 一条命令把 Unity 工程构建成可后台测试的 macOS 包，并检查能否启动 |
| 测试和验收 | `grea workflow acceptance` | 按清单从合并跑到验收，断了能接着跑，只列没过的 |
| 测试和验收 | `grea qa steps-check` | 检查测试步骤写得对不对 |
| 测试和验收 | `grea qa steps-stage` | 生成在游戏内执行测试步骤的组件 |
| 测试和验收 | `grea qa viewport-stage` | 生成后台测试需要的视口组件 |
| 测试和验收 | `grea qa player-run` | 启动构建好的游戏做冒烟测试 |
| 测试和验收 | `grea qa progression-suite` | 按清单在后台批量运行测试，可在三种屏幕上各拍一张 |
| 测试和验收 | `grea qa ui-smoke-run` | 逐个打开窗口做冒烟测试 |
| 测试和验收 | `grea qa report` | 合并测试结果并统计覆盖和误报次数 |
| 测试和验收 | `grea qa text-audit` | 找出显示给玩家的错误文字 |
| 测试和验收 | `grea qa captures-compare` | 比较两次测试的截图 |
| 测试和验收 | `grea qa performance-compare` | 比较两次性能测量 |
| 测试和验收 | `grea evidence compare-traces` | 比较两份有序的事件记录 |
| 测试和验收 | `grea workflow init-case` | 为一项任务建立验收记录 |
| 测试和验收 | `grea evidence add-evidence` | 登记一份证据 |
| 测试和验收 | `grea evidence record-verification` | 记录一项验收结论 |
| 测试和验收 | `grea workflow case-status` | 查看验收结论和缺少的证据 |
| 构建和交付 | `grea build release-build` | 把 Unity 工程构建成网页版、Android 包或 Xcode 工程，并记录来源和体积 |
| 构建和交付 | `grea build release-smoke` | 在后台浏览器或指定的 Android 设备上启动构建并检查 |
| 构建和交付 | `grea build release-size` | 统计网页版或 Android 包的体积、找出最大的资源，并按平台上限判定 |
| 构建和交付 | `grea build payload-verify` | 按清单核对交付文件 |
| 构建和交付 | `grea build release-art` | 检查网页版里还有没有没换掉的原图 |
| 构建和交付 | `grea build package-windows-portable` | 把已构建的 Windows 版本封装成单个文件 |
| 环境和诊断 | `grea system session` | 查看 GREA 的版本、安装位置和能力 |
| 环境和诊断 | `grea system version` | 查看版本号 |
| 环境和诊断 | `grea system doctor` | 检查外部工具是否已安装 |
| 环境和诊断 | `grea system toolchain-check` | 检查恢复和开发功能能否使用 |

## system · 版本、能力、工具发现和环境诊断

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `check-skill` | `--workspace-root` | `--skill-dir` `--json` |
| `command-catalog` | — | `--module` `--action` |
| `describe-tool` | `--tool-id` | — |
| `development-capabilities` | — | — |
| `development-doctor` | — | `--editor-path` |
| `diagnose` | `--source` `--output` | `--evidence…` `--max-issues` `--max-document-bytes` |
| `diagnostics-summarize` | `--input…` `--output` | `--limit` |
| `doctor` | — | `--tool-ids…` `--probe` |
| `list-tools` | — | `--category` |
| `recovery-capabilities` | — | `--json` |
| `recovery-doctor` | `--output` | `--unity-editor` `--creator-editor` `--provider-python` |
| `registry-doctor` | — | `--json` `--output` `--tool…` `--probe` `--verify-frida-pair` |
| `run-tool` | `--tool-id` `--arguments…` `--run-dir` | `--working-directory` `--timeout-seconds` `--max-output-bytes` `--max-inline-bytes` |
| `session` | — | `--skill-dir` |
| `space-preview` | `--root` `--output` | `--protect…` `--max-files` |
| `toolchain-check` | `--output` | — |
| `version` | — | — |

## workflow · 工作流、案例和验收范围

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `acceptance` | `--project` `--config` `--output` | `--take` `--from` `--message` `--segment…` `--previous` `--detach` `--dry-run` |
| `acceptance-step` | `--project` `--config` `--step` `--output` | `--segment…` `--product` `--busy` |
| `analyze` | `--source` `--output` | `--evidence` `--remote…` `--recording…` `--project` `--convert` `--crop` `--exclude…` `--editor-path` `--screens…` `--configs` `--judgments` `--detach` `--dry-run` |
| `case-status` | `--case-dir` | `--revision-id` `--max-hash-bytes` |
| `init-case` | `--project-dir` `--source` `--mode` | `--required-dimensions…` `--source-engine` `--engine-version` `--source-format` `--target-platform` `--acceptance-profile` `--target-engine` `--backend` `--lifecycle-stage` `--work-mode` `--delivery-level` `--change-contract` |
| `plan-workflow` | `--mode` | `--source-engine` `--engine-version` `--source-format` `--target-platform` `--acceptance-profile` `--target-engine` `--backend` `--legacy-steps` `--lifecycle-stage` `--work-mode` `--delivery-level` `--change-contract` |
| `run-resume` | `--run` | `--from` `--editor-path` `--detach` |
| `run-status` | `--run` | `--wait-seconds` |
| `run-stop` | `--run` | — |
| `start-case-revision` | `--case-dir` `--candidate-root` `--candidate-files…` `--platform` `--qa-profile` | `--build-manifest` `--build-id` `--source` `--mode` `--required-dimensions-override…` `--lifecycle-stage` `--work-mode` `--delivery-level` `--change-contract` |
| `to-player` | `--project` `--output` | `--scene…` `--prepare-method…` `--define…` `--viewport` `--suite` `--starter` `--editor-path` `--detach` `--dry-run` |
| `to-project` | `--source` `--output` | `--remote…` `--source-profile` `--editor-path` `--stop-after` `--detach` `--dry-run` |

### `workflow acceptance`

Merge, build, test and accept a project in one run by its own list of steps, continue after an interruption, and name only what did not pass.

**条件**

- The steps are commands written in --config and run with your rights. Review the file first.
- Only one run at a time works in a tree; a second one waits until the first has ended.
- Exit code 0: everything passed. 1: every step ran, but something did not pass. 2: a step failed and the later ones did not run. 3: a person has to settle something first, for example a merge conflict.

**副作用**

- Runs the steps in the tree. Files listed as generated are first set back to the commit; what they held is kept in the output directory. A mergeGate step may merge and move one local branch. Nothing is pushed.

**下一步**

- Read report.md: it lists only what did not pass, with the commit and the package it was for.
- After an interruption or a fix run grea workflow run-resume. Finished steps and passed segments are kept as long as the commit and the package are the same.

### `workflow acceptance-step`

Run one command step of an acceptance chain and read the result of its single tests.

**条件**

- Exit code 0: the command and all its tests passed. 2: something failed, a selected segment has no result, or no test ran.

**副作用**

- Runs one command of the project in the tree, with your rights.

**下一步**

- Use it to try a step while writing the settings; grea workflow acceptance runs all of them.

### `workflow analyze`

Turn an original game package into a local analysis report: technology stack, platform facts and scale, each with its evidence.

**输入产物**

- Unity, Cocos Creator and LayaAir 2.x are counted; Egret is only identified. An encrypted WeChat package stops with the command that decrypts it.
- With --recording, --project or --convert a captures step adds interface pictures and the recording comparison.
- The gameplay step extracts interface text, configs, products and picture statistics; the pictures of the captures step are used like --screens. The judgments are written afterwards and passed with --judgments, in a new run or to analyze report.

**副作用**

- Reads the package where it is and writes the output directory. The package is never unpacked in place or run; interface pictures are rendered in a copy of the project.

**下一步**

- Open product.path from the receipt (report/index.html) in a browser; product.files names report.zip.
- After a failure run grea workflow run-resume; finished steps are not repeated.

### `workflow run-resume`

Continue a workflow run after its last verified step.

**条件**

- A step is reused only with the same GREA version, inputs and result files.

**副作用**

- Runs the remaining steps in the same directory. Earlier attempts are kept.

### `workflow run-status`

Show whether a workflow run is running, at which step, or how it ended.

**条件**

- Exit code 0 means that the status could be read. The result of the run is the field state.
- Through MCP, set timeout_seconds of run_tool above --wait-seconds.

**副作用**

- Reads the run directory. Nothing is changed or started.

**下一步**

- state running: ask again. interrupted or error: read reason, then run the command in next.

### `workflow run-stop`

Stop a workflow run so that run-resume can continue it later.

**条件**

- May take up to two minutes while Unity closes.

**副作用**

- Ends the run and the programs it started, including its Unity. Other programs are not touched.
- Finished steps are kept; the interrupted step starts again with run-resume.

### `workflow to-player`

Turn a Unity project into a macOS Player that is tested in the background: copy, build, package, startup check and an optional test suite.

**条件**

- macOS only. Without --suite only the start of the Player is checked, not the gameplay.
- The step runner and the viewport runtime are added to the copy when the project has none of its own.

**副作用**

- Writes the output directory, starts Unity for a copy of the project and runs the Player in the background. The project itself is not changed.

**下一步**

- Look at the startup screenshot named in the receipt and read report.md.
- After a failure run grea workflow run-resume; after a change of the project start again in a new directory.

### `workflow to-project`

Turn an original Creator package, a LayaAir 2.x game or a Unity mini game into a Unity project that opens: identify, assemble or prepare, convert, import, health check and one report.

**条件**

- Scripts of a Unity game keep their fields but have no method bodies; scripts of a LayaAir game are not converted. Encrypted or rewritten data is reported, never undone.

**输入产物**

- A Creator 2.x or 3.x package or directory, a LayaAir 2.x mini game, or a WeChat mini game made with Unity 2021.2 or newer or Tuanjie 2022.3. Other sources stop with the commands to use instead.
- Most content of Unity and LayaAir mini games is downloaded after start: give the download cache with --remote.

**副作用**

- Writes the output directory and starts Unity for the import. The source and other projects are not changed.

**下一步**

- Open product.path from the receipt in Unity, and read report.md for follow-up work.
- After a failure run grea workflow run-resume; finished steps are not repeated.
- Use --detach when the caller limits the time of one call, for example MCP run_tool.

## analyze · 原包分析、分析证据和分析报告

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `animation-previews` | `--source` `--analysis` `--project` `--output` | `--remote…` `--limit` `--editor-path` |
| `captures` | `--output` | `--analysis` `--source` `--project` `--recording…` `--crop` `--exclude…` `--windows` `--editor-path` |
| `confirm-pairs` | `--pairs` `--decisions` `--output` | — |
| `evidence-report` | `--input` `--output` | — |
| `gameplay-evidence` | `--source` `--analysis` `--output` | `--remote…` `--screens…` `--configs` |
| `inspect-target` | `--path` | `--max-files` `--max-bytes` |
| `matrix` | `--root` `--output` | — |
| `pair-screens` | `--keyframes` `--shots` `--output` | `--top` `--prefilter` |
| `prefab-shots` | `--project` `--output` | `--candidates` `--windows` `--all` `--limit` `--size` `--editor-path` `--timeout` `--keep-copy` |
| `report` | `--output` | `--analysis` `--evidence` `--captures…` `--gameplay` `--animations` `--judgments` |
| `scan-package` | `--source` `--output` | `--remote…` |
| `ui-candidates` | `--project` `--output` | `--code…` `--windows` |
| `video-keyframes` | `--recording…` `--output` | `--crop` `--exclude…` `--sample-fps` `--frame-width` `--min-segment` `--cut` `--drift` `--timeout` |

### `analyze animation-previews`

Play a sample of the Spine skeletons and particle effects offscreen and write them as GIF files for the report.

**条件**

- Exit code 0 means previews were written; 1 means a part was not covered, listed in coverage; 3 means there was nothing to play or Unity could not run.

**输入产物**

- Spine skeletons come from the package; when the project's Spine runtime has another version, from the project's own Spine assets. Particle effects are the project's Prefabs with a ParticleSystem.

**副作用**

- Renders a sample in a copy of the project with Unity in the background, then removes the copy. Writes animations.json and one GIF and one still picture per preview.

**下一步**

- grea analyze report --animations animations.json puts them into the art section.

### `analyze captures`

Interface pictures and recording comparison in one step: candidates, offscreen pictures, keyframes and pairs, as far as covered.

**条件**

- Exit code 1 means a part is missing (not covered, no Editor, or the Editor stopped early); the reason is in captures.json.
- Exit code 3 means nothing could be checked or covered.

**输入产物**

- Interface pictures need a Unity project: given with --project, or converted from a Cocos package. Other engines are marked not covered; the recording part works for any engine.

**副作用**

- Runs ui-candidates, prefab-shots, video-keyframes and pair-screens as far as the inputs allow, each in its own folder.
- Only the chosen main windows are rendered and paired; recorded screens without one are listed as not found.

**下一步**

- grea analyze report --analysis analysis.json --captures captures.json --output DIR

### `analyze confirm-pairs`

Record which interface picture a person (or a model, marked as such) confirmed for each recorded screen.

**条件**

- Decisions made on another pairs.json are refused.

**副作用**

- Records each decision next to the scores; a person's decision is never replaced by a model's.

### `analyze gameplay-evidence`

Extract the evidence for gameplay, progression, monetization and art analysis: interface text, config tables, products, system terms, content counts and picture statistics.

**条件**

- Exit code 0 means everything given was read; 1 means a part was not covered, listed in coverage; 3 means no text or code was found.

**输入产物**

- Cocos Creator and Unity: Prefab and scene text, bundle pictures, config tables and code strings. Other engines: code strings and loose pictures; give screenshots for the art.
- Unity objects are read with UnityPy, which the plugin installs on first use.
- Encoded configs are not decoded; their fields are taken from the code that reads them.

**副作用**

- Reads the package, the remote files, the screenshots and the plain configs where they are. Writes gameplay-evidence.json and one contact sheet per art part below samples/.

**下一步**

- Write the verdict, loops, content, progression, monetization, art, competitors, strengths and weaknesses into judgments.json as the grea-analyze skill describes, then grea analyze report --analysis A --gameplay gameplay-evidence.json --judgments judgments.json --output DIR.

### `analyze pair-screens`

Pair recorded screens with interface pictures by computed similarity, for a person to confirm.

**条件**

- Exit code 3 means there was no recorded screen or no usable picture.

**副作用**

- Scores every recorded screen against the pictures with SSIM, edges, colour and a hash; no model is used.
- Writes pairs.json and compare.html, where a person picks the right picture and exports decisions.json.

**下一步**

- grea analyze confirm-pairs --pairs pairs.json --decisions decisions.json --output DIR

### `analyze prefab-shots`

Render the chosen main windows of a converted project offscreen, in a copy of the project, as transparent pictures.

**条件**

- Exit code 1 means some pictures are missing because the Editor stopped early.
- Exit code 3 with status blocked means no Unity Editor was found.

**输入产物**

- A project converted by GREA (Cocos) or recovered from Unity; other engines are not covered.

**副作用**

- Clones the project into the output directory (APFS clone on macOS), adds the renderer there and runs Unity in batch mode without a window.
- Pictures are transparent outside the interface; a Prefab that fails is recorded and the batch goes on.

**下一步**

- grea analyze pair-screens --keyframes KEYFRAMES --shots prefab-shots.json --output DIR

### `analyze report`

Combine the package analysis and the analyst's evidence into one local HTML report.

**副作用**

- Writes the report folder report/ (index.html with assets/ for styles, script and pictures), the same folder as report.zip, and report.md. The page loads nothing from the network.
- With --captures the interface pictures, recorded screens and compare.html go into the folder too; with --analysis it also writes analysis.json whose sections.captures points at the pairing.

**下一步**

- Open report/index.html in a browser, or pass report.zip on and open index.html after unpacking.

### `analyze scan-package`

Identify the technology stack, platform facts and scale of an original game package, each with its evidence.

**条件**

- Exit code 0 means the analysis is complete; unknown values and their reasons are in the result.
- Exit code 3 means nothing analysable was found, or the package must be prepared first.

**输入产物**

- Unity, Cocos Creator and LayaAir 2.x are counted; Egret and Cocos2d-x are only identified.
- Unity data and Creator bundles that live on a server are counted from --remote; without it they are listed as not covered.
- An encrypted WeChat package stops with the command that decrypts it.

**副作用**

- Reads the package where it is; nothing is unpacked or run. Writes only analysis.json.

**下一步**

- grea analyze report --analysis analysis.json --output DIR writes the HTML report.

### `analyze ui-candidates`

Choose the main window of each feature of a converted Unity project by name, size and references, each reason scored.

**条件**

- Exit code 3 means the project has no interface Prefab.

**副作用**

- Reads Prefab text only; no Editor runs and nothing is written to the project.
- Groups interfaces into features by folder and chooses one main window per feature, only where one is credible; every score lists its reasons.

**下一步**

- grea analyze prefab-shots --project PROJECT --candidates ui-candidates.json --output DIR

### `analyze video-keyframes`

Cut gameplay recordings into scenes and keep one steady keyframe per distinct screen.

**条件**

- Exit code 3 means no scene stayed steady long enough to keep a keyframe.

**输入产物**

- Any engine: the keyframes do not need a converted project.

**副作用**

- Reads each recording once with the locked ffmpeg; writes one keyframe per steady scene and keyframes.json.
- The recordings and keyframes stay in the output directory and are never published.
- Look through frames/ before passing anything on: a recording can show other apps or messages; leave them out with --exclude.

**下一步**

- grea analyze pair-screens --keyframes keyframes.json --shots PICTURES --output DIR

## source · 包体、资源清单、转换和交接

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `assemble-package` | `--source` `--output` | `--remote…` |
| `catalog` | `--source` `--source-profile` `--output` | — |
| `cocos-modules` | `--input` `--output` `--adapter` | `--scope-only` `--expected-sha` |
| `compare-fairygui` | `--source` `--project` `--output` | `--runtime` `--package…` `--unity-editor` `--top` `--budget-seconds` `--keep-project` |
| `convert` | — | `--unity-system-fonts` `--native-unity-controls` `--source` `--format` `--layout` `--source-family` `--provider-python` `--asset-ripper` `--unity-editable-shaders` `--provider-budget-seconds` `--unity-object-value-limit` `--unity-container-value-limit` `--unity-texture-cache` `--unity-quarantine-invalid-textures` `--unity-dependency-manifest` `--unity-export-scope` `--unity-prepared-textures` `--unity-reuse-provider-export` `--unity-reuse-inspection` `--unity-code-evidence` `--unity-schema-manifest` `--code-source` `--module-contract` `--module-selectors` `--configuration-table` `--reuse-candidate` `--expected-candidate` `--numeric-code-contract` `--reuse-source-stages` `--input-set` `--target` `--package` `--out` `--resume` `--recipe` `--offline` `--namespace` `--source-profile` `--asset-index…` `--all-assets` `--dependency-source…` `--evidence-source…` `--bindings` `--animation…` `--native` `--native-out` `--unity-editor` `--native-budget-seconds` `--remote-manifest` `--remote-cache-root` `--acquisition-out` `--remote-budget-seconds` |
| `convert-fairygui` | `--source` `--output` | `--package…` `--font…` `--unity-editor` `--budget-seconds` |
| `convert-laya` | `--source` `--output` | `--name…` `--materials` `--unity-editor` `--budget-seconds` |
| `convert-laya-game` | `--source` `--output` | `--remote…` `--materials` `--font…` |
| `convert-unity-minigame` | `--prepared` `--output` | `--max-files` `--max-bytes` `--budget-seconds` |
| `decode-mono-layouts` | `--manifest` `--expected-manifest` `--output` | — |
| `decrypt-v1mmwx-wxapkg` | `appid` `input` `output` | — |
| `diff` | `--before` `--after` `--output` | — |
| `export` | `--plan` `--output` | `--label-profile` |
| `export-laya` | `--source` `--output` | — |
| `export-unity` | `--source` `--output` | `--dependency…` `--asset-ripper` `--budget-seconds` `--managed-layouts` |
| `export-unity-animation` | `--source` `--output` | `--skeleton` `--fps` |
| `export-unity-assets` | `--source` `--output` | `--resume` `--no-animations` `--fps` `--jobs` `--max-bundle-mb` |
| `export-unity-bulk` | `--prepared` `--output` `--deadline-utc` `--window-end-utc` | `--asset-ripper` `--budget-seconds` |
| `freeze-handoff` | `--candidate` `--native-contract` `--verification` `--expected-manifest` `--output` | `--apply-owned` |
| `freeze-unity-handoff` | `--candidate` `--texture-cache` `--source-manifest` `--source-root` `--expected-manifest` `--output` | — |
| `handoff` | `--candidate` `--output` | `--native-contract` |
| `hydrate-unity` | `--source` `--texture-cache` `--output` | `--selection-manifest` `--provider-python` `--budget-seconds` |
| `index-config-code` | `--source` `--expected-source` `--output` | `--config-getter…` |
| `index-unity` | `--manifest` `--output` | `--provider-python` `--budget-seconds` |
| `inspect` | `--source` `--source-profile` `--asset-index…` `--output` | `--evidence-source…` `--dependency-source…` |
| `inspect-fairygui` | `--source` `--output` | — |
| `inspect-unity` | `--source` `--output` | `--schema-manifest` `--provider-python` `--budget-seconds` `--bundle-manifest` `--unity-object-value-limit` `--unity-container-value-limit` |
| `laya-contract-audit` | `--converter` `--mesh…` | `--global-skin` `--particles` |
| `normalize` | `--manifest` `--output` | — |
| `normalize-tuanjie` | `--source` `--output` | — |
| `plan` | `--ir` `--namespace` `--target-profile` `--output` | `--static-source-bundle` `--expected-static-source-bundle` `--system-font-resolution` `--expected-system-font-resolution` `--static-font-generation` `--expected-static-font-generation` `--bindings` `--animation…` |
| `plan-conversion-batches` | `--manifest` `--expected-manifest` `--output` | — |
| `preflight` | `--candidate` `--output` | `--log` `--progress` |
| `prepare-unity-bulk` | `--inspection` `--texture-cache` `--capture` `--output` | `--provider-python` `--budget-seconds` `--resume` |
| `prepare-unity-minigame` | `--source` `--output` | `--remote…` `--jobs` |
| `reconcile-mappings` | `--manifest` `--expected-manifest` `--project` `--output` | — |
| `report-unity-minigame` | `--prepared` `--conversion` `--output` | `--imported` |
| `run-conversion-batches` | `--manifest` `--expected-manifest` `--output` | `--provider-python` `--asset-ripper` `--prepare-only` `--resume` `--expected-resume` |
| `unpack-wxapkg` | `input` `output` | — |
| `unpack-xapk` | `source` `--output` | `--scope` `--max-files` `--max-bytes` |
| `verify` | `--candidate` `--output` | `--level` `--editor-readback-sha256` `--source-prefabs-readback-sha256` |
| `verify-files` | `--manifest` `--expected-manifest` `--root` `--output` | — |

### `source assemble-package`

Put a game's packages and its downloaded Creator bundles into one source directory.

**条件**

- Only files that are given are used; nothing is downloaded.

**副作用**

- Writes copies to the output directory. The package and the downloads are not changed.

**下一步**

- Convert the folder source/ with grea workflow to-project, which also runs this step itself with --remote.

### `source compare-fairygui`

Draw FairyGUI components with the official runtime and put them beside the converted Prefabs, sorted by the size of the difference.

**条件**

- Exit code 0: everything was drawn on both sides; 1: something failed, was skipped or ran out of time; 3: nothing could be compared.
- It measures and sorts; it does not judge. share is the part of the drawn pixels that differ clearly. Texts always differ a little.
- Still pictures only: animations, scrolling and touches are not compared.

**输入产物**

- Binary packages only: the official runtime does not read the XML packages of early editors.

**副作用**

- Draws every component at its own size, stretched, and on its other pages, in the background. Writes the pairs of pictures, a sheet of the largest differences and comparison.json.

**下一步**

- Look at largest-differences.png from the top; the numbers lead to the rows of comparison.json.
- The pictures show the original game: keep them on this computer.

### `source convert`

Convert local sources into an isolated project candidate. Expanded inputs default to 2048 MiB per batch and 128 MiB per package entry. An explicit input set can set its combined budget.

**条件**

- For a Unity container, pass --source-family unity --source FILE --target unity6 --out NEW_DIR. With auto, a recognized Unity header selects this route. Choose --unity-dependency-manifest or repeat --dependency-source.
- For a Creator package, pass --source PACKAGE --target unity6 --out NEW_DIR, or replace --source with --input-set MANIFEST. Keep slice options for the slice route.
- For a Creator bundle slice, pass --source config.json --target unity --out NEW_DIR --asset-index INDEX (or --all-assets). Supply --source-profile when engineVersion is absent. An editable Creator project.json can omit the slice selection.
- Image resources use --source-family other --source DIRECTORY --target unity6 --out NEW_DIR, with --input-set as an alternative to --source. Choose egret for the supported Egret resource profile.
- Use --recipe RECIPE.json --out NEW_DIR without explicit source, target or slice inputs.
- Use --resume RUN_DIR for a slice, or --resume RUN_DIR --input-set MANIFEST for a package. Reuse the recorded inputs and output.
- To compose a frozen candidate, pass --reuse-candidate ROOT --expected-candidate SHA256 --code-source FILE with --module-contract or --module-selectors, plus --target unity6 --out NEW_DIR.

**输入产物**

- A local container, project, bundle index or resource directory, or a pinned input set/recipe. A resume or candidate reuse requires the original frozen artifacts.

**副作用**

- Writes the isolated candidate and recovery evidence to the output or resumed workspace. Unity conversion can start UnityPy and AssetRipper.
- --native starts the applicable Editor in a separate native workspace. Eligible --remote-manifest routes can download inputs.

**下一步**

- Check conversion-result.json (package/Unity) or manifest.json (slice) and review unresolved dependencies and verification status before native validation or adoption.

### `source convert-fairygui`

Turn FairyGUI interface packages into a Unity project with native Prefabs, states, lists, controls and animations.

**条件**

- Exit code 0: built, and everything has a counterpart; 1: there are gaps, or no Editor was given.
- Analysis/interface-gaps.json lists every feature that was not converted, with the component and object.

**输入产物**

- The same sources as inspect-fairygui. Fonts are copied into the project: use ones you may ship.

**副作用**

- Writes a project with uGUI and TextMesh Pro Prefabs, sprites, atlases, fonts and animations, and no FairyGUI code. The Editor runs twice without a window: once to build, once to look for lost references.

**下一步**

- Go through the gaps, then delete Assets/Game/Editor/Conversion. Views are opened and filled by scripts of your own.

### `source convert-laya`

Turn models, effects, animations and maps of a LayaAir 2.x game into a Unity project with native assets.

**条件**

- Exit code 0: built, and everything has a counterpart; 1: there are gaps, or no Editor was given.
- Analysis/world-gaps.json lists what was not converted.

**输入产物**

- .lh and .ls node trees as JSON, .lm meshes of version 05 and 0501 and .lani animations of version 04, plain or packed, and pictures as PNG, JPEG, KTX or ASTC. A game that keeps them in files of its own must be unpacked first.

**副作用**

- Writes a project for the Universal Render Pipeline with meshes, materials, Prefabs, scenes, particle systems and animations, and no LayaAir code. The Editor runs twice without a window.

**下一步**

- Go through the gaps, then delete Assets/Game/Editor/Conversion. Interfaces are converted with grea source convert-fairygui.

### `source convert-laya-game`

Turn a whole LayaAir 2.x game, its packages and downloads, into one Unity project.

**条件**

- Exit code 0: everything has a counterpart; 1: there are gaps, see UnityProject/Analysis.
- Interfaces of LayaAir itself, .sk skeletons, LayaAir 3.x files and game code are not converted.

**输入产物**

- FairyGUI packages, .lh and .ls trees, LayaAir atlases, pictures, sounds, JSON tables and Spine 3.8. Files may be packed with Brotli.
- Files that a game keeps in containers of its own must be unpacked first.

**副作用**

- Copies the packages and downloads together, then writes one Unity project. Nothing is downloaded and no Editor is started.

**下一步**

- grea project import-laya-game --candidate PROJECT --output DIR builds the assets in Unity. grea workflow to-project runs both.

### `source convert-unity-minigame`

Convert a prepared Unity or Tuanjie mini game into one Unity project.

**条件**

- Needs the managed UnityPy and AssetRipper; they are installed on first use.

**副作用**

- Writes the output directory. Unity is not started.

**下一步**

- Open the project with grea project import-unity-minigame, which also checks it.

### `source export-laya`

Read a LayaAir resource cache and export an AI-readable tree: LAYAMODEL meshes to glb, plus sorted textures, scenes, materials, shaders, animations, interface packages, audio and configuration tables.

**条件**

- Exit code 0 (status ok): every file is accounted for, none failed, every LAYAMODEL mesh was decoded, and every character exported cleanly. KTX textures (including the float KTX that carry baked bone matrices) are copied as-is and listed in ktxTextures; they do not affect the exit code.
- Exit code 1 (status partial): some files failed (failures), some LAYAMODEL meshes could not be decoded (unsupported, e.g. compressed-mesh variants), the file count did not reconcile, or a character has gaps: missing meshes/textures/nested prefabs (missing), dropped skins (skinsDropped), bones fallen back to the root (jointFallbacks), clip problems (clipsMissing/clipsWithoutChannels/clipsFailed), or a prefab with an Animator or renderer that produced no output (charactersDropped). See unsupported, failures and the characters[] report.

**输入产物**

- A directory of LayaAir resources: a runtime cache of hash-named files, or an unpacked resource folder. No code in it is executed; every file is read as bytes and identified by its magic number.

**副作用**

- Reads the source; writes an export tree (models/ images/ scenes/ materials/ shaders/ animations/ interface/ audio/ config/ other/), an index.jsonl and a laya-export.json summary. LAYAMODEL meshes become .glb; config-table archives stored without their leading byte are repaired and unpacked.

**下一步**

- Review laya-export.json; open the .glb models and run grea source convert-fairygui on interface/ packages.

### `source export-unity-animation`

Export animated characters from Unity/Tuanjie packages to glTF-binary: decode streamed, dense and constant transform curves against their skeleton and write the rig, one animation per clip, and the skinned meshes with their main textures. The rig comes from an Avatar or from a prefab.

**条件**

- Exit code 0: every clip found was exported under a skeleton, every bundle-extension file was read, and every skinned mesh, material and main texture that is referred to was found and readable; 1: some packages had clips but no skeleton, a clip, bundle, mesh, material or texture could not be found or decoded, or a bundle-extension file was not readable, see packagesWithoutSkeleton, failures, unresolvedMeshes, meshes, failedTextures and skippedFiles.

**输入产物**

- One Unity/Tuanjie AssetBundle, or a directory tree of them, holding AnimationClip objects and, for the rig, Avatars or the prefabs of the characters. Byte-complete standard UnityFS packages, including a Tuanjie .ab that carries a prefix: the prefix is stripped automatically on read, so no separate normalise step is needed.

**副作用**

- Reads the source; writes one <name>.glb per package (the skeleton as a node hierarchy, one animation per clip, and the package's skinned meshes attached to that skeleton), the main texture of every material as a PNG below images/, and a unity-animation.json report. The .glb files refer to the pictures by relative path, so keep the output directory together. Meshes, materials and textures in other bundles are looked for in the same directory first, then in the whole source. A mesh that no renderer of its package draws is left off as unused when the package draws another one; otherwise it is attached with the materials of the first bundle in its directory that draws it. A mesh whose bones mostly do not match the skeleton is left off as another character's.
- A package without an Avatar, or with one that was not made for its clips, gets its rig from a prefab: the one whose Animator, controller or Animation component plays the clip, otherwise the one that has at least 70 percent of the nodes the clip turns, and of equal ones the closest by directory and name. See prefabRigs: rig, how many clips it plays itself (referenced) and how many rigs fitted (candidates; above 1 they are usually variants of one character). Further rigs of one package are written as <name>~<rig>.glb. Such a file holds the prefab's meshes; a part that is switched off is left off as inactive when others are on, and a second, blended drawing of the same mesh with a pattern that is not its own texture is left off as effectLayer, because glTF would show the glow in place of the body. So is a blended mesh without any main texture when the character has textured ones.
- A mesh, material or texture that cannot be read is recorded, see unresolvedMeshes, the reason of each sub-mesh under meshes, and failedTextures; everything else still exports. In counts, meshesFound = meshesAttached + meshesUnused + meshesOtherSkeleton + meshesInactive + meshesEffectLayer + meshesFailed, submeshes = submeshesTextured + noRenderer + emptyMaterial + noMainTexture + missingReference + materialFailed + textureFailed, and inputFiles = bundles + withoutAnimation (read, but no clip or Avatar) + unreadable + skipped + notBundles. A package that holds clips but no usable skeleton is reported, not skipped; a file with a bundle extension that is not readable UnityFS, or whose recorded size does not match the file, is listed under skippedFiles.
- Transform curves only, of packed and of legacy clips. Of a material only the main texture, its tiling, the way it is blended and the threshold of a cut-out are used; its tint is reported and not applied. Static meshes are not exported. Bringing the clips of several packages into one file is left to the caller.

**下一步**

- Open the .glb files in any glTF viewer; review unity-animation.json for unbound paths, empty clips, quaternion-deviation warnings, meshes that were not attached and any skippedFiles (a cut-off or padded bundle has to be fetched again).

### `source export-unity-assets`

Export everything in Unity/Tuanjie packages to common formats: pictures, models, sounds, prefabs, scenes, materials, controllers and clips, with an account of every file and object.

**条件**

- Exit code 0: every bundle was read, no object failed, and every reference was followed to a file that exists. 1: something failed or is missing, see failedTypes, problems and references; everything else was exported. 3: the source, the output or --resume cannot be used.

**输入产物**

- One Unity/Tuanjie AssetBundle or a directory tree of them, UnityFS and older containers, including a Tuanjie .ab with a prefix and data.unity3d. Loose serialized files of an installed game (level0, *.assets) are not read, use source convert for them. Encrypted packages have to be decrypted first.

**副作用**

- Reads the source; writes one file per asset below <kind>/<path of its bundle>/: textures and sprites as .png, meshes and terrains as .glb, sounds as .wav or as they were stored, videos, texts and fonts as they are, and prefabs, scenes, materials, shaders, animator controllers, clips and data assets as .json. animations/ holds one .glb per bundle with clips, see source export-unity-animation.
- In the .json files a reference is {ref: path of the exported file} or {node: path of a node in the same file}; missing, builtin and unexported say why it leads nowhere. Values stay in Unity's axes, .glb files are in glTF's. A mesh gets the materials of a renderer that draws it, one with a picture in the source first, then one in its own bundle. A skinned mesh is the shape in the pose of its prefab without the skeleton, which is in animations/.
- assets.jsonl has a row per exported file with what it uses; files.jsonl has a row per input file with the result of every class of object. In unity-assets.json, files.input is the sum of the states, and for each class objects = exported + inside (written in a prefab or scene) + read (facts only) + skipped + failed, with the reasons.
- Not exported: compiled shader programs, light probes, navigation meshes and baked light data, cube maps whose faces are crunched into one stream, looks that a script sets while the game runs, and script fields of bundles built without type trees. Lines and points keep their positions only.

**下一步**

- Run asset check-glb on the output, and look at some files of every kind. After an interruption run the same command with --resume.

### `source inspect`

Inspect selected entries in a Creator editable project or serialized bundle profile.

**条件**

- Editable projects do not accept bundle dependency or evidence flags.

**副作用**

- Writes inspection evidence to --out.

**下一步**

- For general file inventory use grea analyze inspect-target. For an explicit Unity file use grea source inspect-unity.

### `source inspect-fairygui`

Find the FairyGUI interface packages of a source and list their components, pictures, dependencies and what is missing.

**条件**

- Exit code 0: every picture and reference was found; 1: something is missing, see atlases and missingItems; 3: no package in the source.

**输入产物**

- Plain, Brotli and zlib packages of version 1 to 7. Their pictures are looked up beside them, through the index of a cache that renamed files, and through config.json of Cocos bundles.

**副作用**

- Reads the source; writes one report.

**下一步**

- grea source convert-fairygui --source DIR --output PROJECT

### `source normalize-tuanjie`

Remove the variable-length prefix from Tuanjie AssetBundles and write byte-complete standard UnityFS packages, so the pinned Unity reader and exporter read them unchanged.

**条件**

- Exit code 0: every file that looked like a bundle became a byte-complete standard UnityFS package; 1: some files carried a UnityFS signature whose recorded size did not match the file, or could not be read, see failures.

**输入产物**

- One Tuanjie AssetBundle, or a directory tree of them. Each file is read as bytes; the random prefix a Tuanjie bundle carries before the UnityFS container is removed by locating the signature and confirming the container's recorded size reaches the end of the file. No key or decryption is used.

**副作用**

- Reads the source; writes a standard UnityFS copy of every bundle under the output directory, keeping the relative paths, plus a tuanjie-normalize.json report. Files that are already standard UnityFS are copied unchanged; files that are not bundles are left out and counted as skipped.

**下一步**

- Read the standard UnityFS copies with any Tuanjie-aware Unity command, for example grea source export-unity or grea source inspect.

### `source prepare-unity-minigame`

Turn a Unity or Tuanjie mini game into plain Unity files: find its data, drop old bundles, put textures and atlases back.

**条件**

- Reads Unity 2021.2 to 6000.x and Tuanjie 2022.3 WebGL builds. Encrypted or rewritten metadata is reported, never undone.

**副作用**

- Writes copies to the output directory. The packages and downloads are not changed, and nothing is downloaded.

**下一步**

- Convert the directory with grea source convert-unity-minigame. grea workflow to-project runs both.

### `source report-unity-minigame`

Write one report of a converted Unity mini game: assets, scripts with fields only, and files that were not given.

**副作用**

- Writes the output directory. The results of the earlier steps are only read.

**下一步**

- Give what the section 没有给出的内容 lists with --remote and convert again.

### `source run-conversion-batches`

Prepare texture caches and run or resume ordered offline Unity conversions

**条件**

- Use --resume and --expected-resume together for a prior run with verified terminal records.

**副作用**

- Writes an isolated batch workspace. Can launch UnityPy and AssetRipper for offline conversions.

## project · 工程上下文、采用、工作区和原生事务

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `adopt-apply` | `--plan` `--expected-plan` `--output` `--editor-path` | `--timeout` |
| `adopt-finalize` | `--transaction` `--editor-path` | `--timeout` `--canonicalize-parent-case` |
| `adopt-plan` | `--candidate` `--target` `--output` | `--baseline` `--sdk-migration` `--expected-sdk-migration` `--lineage` |
| `adopt-rollback` | `--transaction` `--editor-path` | `--timeout` |
| `assemble-unity-runtime` | `--request` `--expected-request` `--editor` `--output` | `--budget-seconds` |
| `assemble-unity-sources` | `--request` `--expected-request` `--output` | `--editor` `--budget-seconds` |
| `batch-apply` | `--plan` `--expected-plan` `--output` `--editor-path` | `--timeout` |
| `batch-plan` | `--project` `--spec` `--output` | — |
| `batch-recover` | `--transaction` `--output` `--editor-path` | `--timeout` `--expected-journal` |
| `compile-check` | `--project` | `--library` `--player` `--output` |
| `forecast-unity-gaps` | `--project` `--output` | `--focus` |
| `freeze-native-selection` | `--candidate` `--prefab…` `--expected-manifest` `--expected-readback` `--output` | — |
| `generate-unity-project` | `--project-root` `--run-dir` `--plan-id` | `--profile` `--timeout-seconds` `--max-output-bytes` `--max-inline-bytes` |
| `hand-over` | `--from` `--project` `--path…` `--output` | `--apply` `--replace` |
| `import-laya-game` | `--candidate` `--output` | `--editor-path` `--budget-seconds` |
| `import-unity-minigame` | `--candidate` `--output` | `--editor-path` `--budget-seconds` `--previews` |
| `inspect` | `--project` | `--assets` |
| `layout-migration` | `--from` `--to` `--output` | — |
| `merge-check` | `--project` | `--changed` `--config` `--run-generators` `--output` |
| `merge-conversion` | `--manifest` `--expected-manifest` `--output` | — |
| `merge-gate` | `--project` `--config` `--output` | `--take` `--from` `--message` `--advance` |
| `native-finish` | `--candidate` `--preparation` `--output` `--editor-path` `--expected-manifest` `--deadline-utc` `--window-end-utc` | `--budget-seconds` `--execute` `--previous-execution` |
| `native-finish-plan` | `--candidate` `--output` | `--exclude-scene…` |
| `native-import` | `--candidate` `--output` `--editor-path` `--expected-manifest` `--deadline-utc` `--window-end-utc` | `--budget-seconds` `--execute` `--render-preview` `--prefab-identity-baseline` `--expected-prefab-identity-baseline` |
| `native-readback` | `--project` `--spec` `--output` `--editor-path` | `--timeout` `--summary` |
| `plan-unity-generation` | `--project-root` | `--profile` `--mode` |
| `plan-unity-project` | `--project-root` | `--profile` `--mode` `--scope…` `--baseline` `--max-files` `--max-bytes` `--expected-plan-id` |
| `production-apply` | `--plan` `--expected-plan` `--output` `--editor-path` | `--timeout` |
| `production-plan` | `--project` `--spec` `--output` | — |
| `production-recover` | `--transaction` `--output` `--editor-path` | `--timeout` `--expected-journal` |
| `project-model` | `--candidate` `--output` | — |
| `recover-native-execution` | `--request` `--expected-request` `--output` | — |
| `recover-unity-generation` | `--project-root` `--run-dir` | `--profile` `--timeout-seconds` `--max-output-bytes` `--max-inline-bytes` |
| `refresh-unity-sources-apply` | `--plan` `--expected-plan` `--output` | — |
| `refresh-unity-sources-plan` | `--request` `--expected-request` `--output` | — |
| `rename-check` | `--config` | `--output` |
| `restore-unity-plan` | `--index` `--expected-index` `--output` | — |
| `scene-check` | — | `--budget` `--project` `--platform` `--measured…` `--output` |
| `shard-unity-plan` | `--plan` `--output` `--expected-manifest` | `--max-new-chunks` |
| `stage-reference-repairs` | `--project` `--spec` `--output` | — |
| `structure-inspect` | `--project` `--output` | `--snapshot` `--exceptions` `--product-root` `--profile` `--summary` |
| `structure-plan` | `--audit` `--mappings` `--output` | `--snapshot` `--consumer-resolutions` `--summary` |
| `unity-apply` | `--plan` `--expected-plan` `--output` | `--editor-path` `--timeout` `--summary` |
| `unity-inspect-move` | `--transaction` `--expected-plan` | — |
| `unity-pilot-clone` | `--snapshot` `--output` | — |
| `unity-pilot-snapshot` | `--source` `--output` | `--unity-root` `--include…` |
| `unity-pilot-verify` | `--snapshot` | `--source` |
| `unity-plan` | `--project` `--spec` `--output` | `--summary` |
| `unity-recover` | `--transaction` `--expected-plan` | `--editor-path` `--timeout` `--summary` |
| `unity-recover-font-source` | `--transaction` `--expected-plan` `--review` `--output` | — |
| `unity-reference-archive` | `--output` | — |
| `unity-reference-prepare` | `--output` | — |
| `unity-reference-restore` | `--archive` `--output` | — |
| `unity-reference-verify` | `--archive` | — |
| `upgrade-native-runtime` | `--candidate` `--expected-manifest` `--output` | — |
| `validate-unity-project` | `--project-root` | `--profile` `--mode` `--scope…` `--baseline` `--max-files` `--max-bytes` |
| `workspace-apply` | `--plan` `--expected-plan` `--output` | — |
| `workspace-inspect` | `--project` | `--profile` |
| `workspace-plan` | `--project` `--spec` `--output` | — |
| `workspace-rebind` | `--project` `--profile` `--expected-profile` `--output` | `--accept-authority-change` `--spec` |

### `project adopt-apply`

Apply an approved adoption plan and verify the changed assets in Unity.

**条件**

- Use an approved conflict-free Unity plan with unchanged candidate bytes and target state. Creator adoption supports preview only.

**输入产物**

- adoption-plan.json and plan-identity.json produced by grea project adopt-plan.

**副作用**

- Writes the target project and transaction directory, and launches Unity to apply, save and independently reopen.

**下一步**

- Use the transaction journal to choose adopt-finalize or adopt-rollback if execution stops before completion.

### `project adopt-finalize`

Complete a pending adoption after native readback of the applied assets.

**副作用**

- May update the target and transaction state and launch Unity for verification.

### `project adopt-plan`

Plan candidate adoption by comparing the frozen baseline, current project and incoming generation.

**条件**

- First adoption into a target without saved adoption state requires --baseline (ADOPT_BASELINE_REQUIRED).
- For a later adoption, saved state supplies the baseline. If supplied explicitly, --baseline must match the last adopted manifest digest.
- --target must be independent of --candidate and --baseline. Supply --sdk-migration and --expected-sdk-migration together for a reviewed SDK change.

**输入产物**

- An incoming candidate and its owning manifest, an existing target, and either a frozen baseline export or matching saved adoption state.

**副作用**

- Writes only the plan, identity and result in --out. Target and source projects are read only.

**下一步**

- Use grea project inspect --project TARGET for a read-only target check. Review conflicts and planSha256 before passing the plan to grea project adopt-apply.

### `project adopt-rollback`

Restore the before-images of an interrupted adoption transaction.

**副作用**

- May write the target project and transaction journal and launch Unity.

### `project batch-apply`

Apply a reviewed Unity asset batch and capture native verification.

**副作用**

- Writes project and transaction files and launches Unity.

### `project batch-plan`

Plan a bounded Unity asset batch and capture its dependencies and write set.

**副作用**

- Writes only the plan directory.

**下一步**

- Review the write set and use its planSha256 with grea project batch-apply.

### `project batch-recover`

Restore an interrupted Unity asset batch from its existing journal.

**副作用**

- May restore project files and launch Unity. Writes recovery evidence to --out.

### `project compile-check`

Compile the scripts of a Unity project in seconds without starting Unity, with the settings of Unity's last compilation.

**条件**

- Unity must have compiled the project once, here or in the copy named by --library, and that Editor must still be installed.
- Exit code 0: everything compiles. 1: there are errors, or something could not be checked, such as a new assembly or a changed package list. 2 or 3: the check could not run.
- Assemblies that Unity itself leaves out for this platform are listed as leftOut and are not a problem.

**副作用**

- Runs the C# compiler and the source generators of the project. Everything is written to a temporary folder; Unity is not started and may be open.

**下一步**

- Use it after a merge and before a build. It does not import assets or run tests.

### `project hand-over`

Bring pictures, models and generated files that Git ignores from the working copy where they were made to the one that merged the code, after checking GUIDs and what would be replaced.

**条件**

- Both folders are Git working copies of the same project, and the commit of the other one is part of this one.
- Only files that Git ignores are taken, with their .meta files. Library, Temp, Logs and the like never are.
- Exit code 0: the list was written, or everything was copied. 3: a GUID belongs to another file, Git keeps a file here, or a file would be replaced without --replace; nothing was copied.

**副作用**

- With --apply the files are copied and compared again; if one fails, all are taken back.

**下一步**

- Look at onlyHere: files below the same paths that the other copy does not have any more. They are not deleted.
- Generate the lists and configuration that name these files again, and look whether Git shows a change.

### `project import-laya-game`

Build the Prefabs, scenes and materials of a converted LayaAir game in Unity and check them.

**条件**

- Exit code 0: everything was built and no reference is lost; 1: see problems in import.json. The pictures are not compared with the original game.

**副作用**

- Starts Unity in the background, up to four times, for a copy of the project; the candidate is not changed.

**下一步**

- Open the project in Unity and go through UnityProject/Analysis for what was not converted.

### `project import-unity-minigame`

Open a converted Unity or Tuanjie mini game in the target Unity version and check what loads.

**条件**

- The pictures show the converted Prefabs. They are not compared with the original game.

**副作用**

- Starts Unity in the background for a copy of the project; the candidate is not changed.
- Generated scripts that do not compile are moved to SourceRecovery/Code/NotCompiled and listed.

**下一步**

- Open the project in Unity and read import.json for files Unity could not use, missing scripts and Shaders with errors.

### `project merge-check`

Find damage in a Unity project that a Git merge left without a conflict: doubled fields and IDs, broken or stale Prefab overrides, markers, .meta files and GUIDs.

**条件**

- After a merge commit use --changed HEAD^1; before committing the merge use --changed HEAD.
- Exit code 0: nothing found. 1: problems. 2 or 3: the check could not run. Generated files that were not compared are listed and do not change the code.
- Assets saved in binary form and files that Unity does not import are not read.

**副作用**

- The project is not changed. --run-generators starts the commands written in --config; review them first.

**下一步**

- Every problem has a file, a line, a reason and a fix. A clean result says nothing about how the game looks or runs.

### `project merge-gate`

Take a commit into a merge tree, run the project's own checks at once, and move a branch forward only when all of them pass.

**条件**

- The checks are commands written in --config and run with your rights. Review the file first, above all when it comes from the branch you merge.
- All checks run at the same time, as many as "parallel" allows. They must not write tracked files; that counts as a failure.
- Exit code 0: every check passed. 2: a check failed or the input is wrong. 3: the merge has conflicts, which stay open in the tree.

**副作用**

- --take adds a merge commit to the tree, which stays there when a check fails. --advance moves one local branch forward. Nothing is pushed.

**下一步**

- After a failure fix the named check, commit in the tree and run again without --take. Put grea project merge-check among the checks of a Unity project.

### `project rename-check`

Find names that were replaced but are still in tables, Prefabs or strings of the code, where a player can see them.

**条件**

- Looks at the values of JSON files, the texts of Prefabs and scenes, string literals of C#, Go and Python, and the lines of other files.
- Exit code 0: no old name is left. 1: old names, or files that could not be read. 2 or 3: the configuration cannot be used, or a place fits no file.

**副作用**

- Files are only read; nothing is renamed.

**下一步**

- Text that is part of a picture is not read: look at the pictures yourself. Put the command among the checks of grea project merge-gate.

### `project scene-check`

Count triangles, draws, materials, texture memory, lights, shadows, effects, transparent things and particles of the 3D scenes and Prefabs of a Unity project, add what a running game measured, and name what is over the budget and what it comes from.

**条件**

- Unity is not started and no build is needed. Scenes, Prefabs and materials must be saved as text (Force Text).
- Everything that stands in a scene and is switched on is added up, near and far. What a camera sees at once, layers of transparent things and frame rates are only known in a running game: measure them with qa progression-suite --scene-budget and add --measured.
- Meshes of Unity, FBX (binary), OBJ and glTF files are counted. Meshes made by code, terrains and other files are listed under notChecked.
- Exit code 0: within the budget, or not more than "allowed". 1: something is over the budget, or a scene could not be read. 2 or 3: nothing could be checked.

**副作用**

- The project is only read. index.html shows the pictures from where they are; it holds no copy.

**下一步**

- Every finding names what it comes from; start with the first. The page explains each kind in plain words.
- To start with a project that is over its budget, copy allowedNow of scene-check.json to "allowed" of the budget and write down the reasons. Lower the values when canLower names them.
- Put the command among the checks of grea project merge-gate.

### `project unity-apply`

Apply a hash-pinned Unity operation plan.

**副作用**

- Writes project and transaction files and launches Unity for native operations.

### `project unity-plan`

Plan exact Unity project operations and capture their input identities.

**副作用**

- Writes the plan to --out without editing the project or starting Unity.

**下一步**

- Review the write set and use its planSha256 with grea project unity-apply.

### `project unity-recover`

Recover an interrupted transaction from unity-apply.

**副作用**

- May restore project files, update the existing journal and launch Unity.

### `project workspace-apply`

Write the workspace binding described by a reviewed setup or rebind plan.

**副作用**

- Writes the development profile in the project and evidence in the transaction directory.

**下一步**

- Read back the binding with grea project workspace-inspect --project PROJECT.

### `project workspace-plan`

Plan a development binding for an existing unbound project.

**副作用**

- Writes only the plan directory.

**下一步**

- Review the binding policy and use planSha256 with grea project workspace-apply.

### `project workspace-rebind`

Plan an explicit binding update when the project, policy or implementation identity changes.

**副作用**

- Writes the rebind plan in --out. The project update takes place in workspace-apply.

**下一步**

- Review authority and policy changes before running grea project workspace-apply.

## prefab · Prefab 恢复、脚本挂载、采用和冷读

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `apply-layout-scale` | `--project` `--plan` `--editor` `--output` | `--dry-run` |
| `audit-presentation` | `--project…` `--selection` `--output` | — |
| `compare-native-identities` | `--before` `--expected-before` `--after` `--expected-after` `--output` | `--fixed-assets` |
| `continue-static-prefabs` | `--request` `--expected-request` `--output` | — |
| `freeze` | `--native-output` `--expected-execution` `--output` | `--input-path-map` `--expected-input-path-map` |
| `inspect-schemas` | `--request` `--expected-request` `--output` | — |
| `intake-apply` | `--plan` `--expected-plan` `--output` `--editor-path` | `--timeout` |
| `intake-bindings-plan` | `--source` `--target` `--output` 任选一项 `--spec` / `--complete-from` | `--spec` `--complete-from` `--expected-candidate` `--dependency-report` |
| `intake-export-bindings` | `--preparation` `--expected-plan` `--native-runtime` `--expected-native-producer` `--output` | — |
| `intake-package-requirements` | `--candidate` `--target` `--source-project` `--editor-path` `--evidence` `--expected-evidence` `--output` | — |
| `intake-plan` | `--candidate` `--target` `--spec` `--output` | `--package-evidence` `--expected-package-evidence` |
| `intake-prepare-bindings` | `--plan` `--expected-plan` `--output` `--editor-path` | `--timeout` |
| `intake-rollback` | `--transaction` `--expected-plan` `--editor-path` | `--timeout` |
| `intake-spec-bindings` | `--candidate` `--target` `--expected-manifest` `--mapping` `--output` | `--policy` `--preparation-receipt` `--reuse-exact-assets` `--asset-evidence…` `--expected-asset-evidence…` `--binding-source` `--dependency-report` `--classify` `--script-target-root` `--runtime-readback` `--source-project` `--dotnet` `--sdk-root` `--package-evidence` `--expected-package-evidence` |
| `link-runtime-references` | `--project` `--plan` `--editor` `--output` | `--dry-run` |
| `prepare-hosts` | `--manifest` `--output` | `--project` |
| `rebuild-assets` | `--request` `--expected-request` `--unity-editor` `--output` | `--budget-seconds` |
| `rebuild-texture-materials` | `--request` `--expected-request` `--unity-editor` `--output` | `--budget-seconds` |
| `recover` | `--request` `--expected-request` `--output` | `--input-path-map` `--expected-input-path-map` |
| `select-presentation` | `--ir` `--output` | `--limit` `--pool` `--exclude` |
| `static-fields` | `--manifest` `--ir` `--output` | — |
| `verify` | `--candidate` `--expected-manifest` `--unity-editor` `--output` | `--headless` `--budget-seconds` `--input-path-map` `--expected-input-path-map` |
| `verify-static-set` | `--project` `--selection` `--expected-selection` `--unity-editor` `--output` | `--budget-seconds` |

### `prefab intake-apply`

Apply a reviewed additive intake plan to the existing Unity project.

**副作用**

- Writes target project and transaction files and launches Unity for native import and readback.

**下一步**

- Check the native receipt and journal before continuing development or choosing intake-rollback.

### `prefab intake-rollback`

Roll back the owned changes in a recorded additive intake transaction.

**副作用**

- May restore target project files, update the transaction and launch Unity.

## asset · 图片、字体、着色器、资源引用和纹理

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `acquire-resources` | `--manifest` `--input-set` `--output` | `--cache-root` `--resume-from` `--offline` `--budget-seconds` `--max-attempts` |
| `acquire-unity-textures` | `--inspection` `--cache-manifest` `--cdn-source` `--cdn-root` `--output` | `--cache-root` `--budget-seconds` `--workers` `--resume` |
| `apply-resource-backend` | `--project` `--manifest` `--expected-manifest` `--output` | — |
| `apply-resource-binding-sources` | `--project` `--manifest` `--expected-manifest` `--output` | — |
| `audit-numeric-texture` | `source` `--width` `--height` `--channels` `--dtype` | `--endian` `--candidate` `--output` |
| `audit-unity-dependencies` | `--run-dir` `--assets` `--roots…` `--output` | `--timeout-seconds` `--max-output-bytes` `--max-inline-bytes` |
| `check-conversion` | `--project` `--output` | `--source-version…` `--bundles…` `--jobs` |
| `check-glb` | `--source` | `--output` |
| `check-sources` | `--project` | — |
| `classify-unity-shaders` | `--project` `--manifest` `--expected-manifest` `--output` | `--source-mapping` `--expected-source-mapping` |
| `cocos-assets` | `--output` 任选一项 `--input` / `--config` | `--input` `--config` `--asset-index…` `--inventory` `--alias-root` `--pack-adapter` `--adapter` `--max-bytes` `--max-output-bytes` |
| `collect-recovered-layout` | `--project` `--output` `--unity-editor` | `--budget-seconds` |
| `complete-native-font` | `--request` `--expected-request` `--output` | — |
| `export-spine` | `--source` `--output` | `--no-parts` `--no-preview` |
| `export-unity-textures` | `--source` `--derivative` `--hydration-report` `--expected-hydration-sha256` `--selection-manifest` `--output` | `--provider-python` `--budget-seconds` |
| `extract-fmod-banks` | `--source` `--output` | — |
| `extract-unity-audio` | `--manifest` `--expected-manifest` `--output` | — |
| `extract-unity-text` | `--manifest` `--expected-manifest` `--output` | — |
| `finish-font-atlas-compaction` | `--stage` `--expected-stage` `--readback` `--expected-readback` `--output` | — |
| `finish-native-font` | `--project` `--expected-stage-manifest` `--readback` `--expected-readback` `--output` | — |
| `freeze-resource-candidate` | `--candidate` `--expected-manifest` `--expected-readback` `--output` | `--expected-source-readback` |
| `generate-source-system-fonts` | `--preparation` `--expected-preparation` `--output` | `--budget-seconds` |
| `image-alpha-audit` | `--images…` `--output` | `--require-transparency` `--expect-size` `--max-colors` `--max-pixels` |
| `image-compress` | `--input` `--output` | `--apply` `--expected-source` |
| `image-contact-sheet` | `--manifest` `--output` | `--font` `--columns` `--cell-size` `--native-size` |
| `image-inspect` | `--input` | — |
| `index-assets` | `--source` `--output` | `--config` `--check` |
| `index-native-sprite-keys` | `--assets` `--sprites` `--output` | — |
| `inspect-aliases` | `--source` `--expected-sha` `--output` | `--member` `--limit` `--alias` `--content-source` `--content-prefix` |
| `inspect-numeric-texture` | `--run-dir` `--source` `--width` `--height` `--channels` `--dtype` | `--timeout-seconds` `--max-output-bytes` `--max-inline-bytes` `--endian` `--candidate` |
| `install-unity-audio` | `--plan` `--expected-plan` `--source` `--project` `--resources-root` `--output` | — |
| `keep-layout-sizes` | `--project` `--output` | `--destination` `--apply` |
| `keep-shader-variants` | `--project` `--output` | `--apply` |
| `keep-spine-border-pixels` | `--project` `--output` | `--apply` |
| `plan-unity-field-defaults` | `--project` `--source-version…` `--output` | `--folder…` `--field…` |
| `prepare-audio-routing` | `--project` `--audio-plan` `--expected-audio-plan` `--mixer-plan` `--expected-mixer-plan` `--spec` `--expected-spec` `--output` | — |
| `prepare-bundle-models` | `--inspections` `--occupied` `--output` | — |
| `prepare-button-material-retry` | `--candidate` `--expected-manifest` `--plan` `--ir` `--output` | — |
| `prepare-curve-data` | `--manifest` `--expected-manifest` `--editor-version` `--output` | — |
| `prepare-font-atlas-compaction` | `--request` `--expected-request` `--output` | — |
| `prepare-resource-backend` | `--project` `--manifest` `--expected-manifest` `--output` | — |
| `prepare-resource-bindings` | `--project` `--manifest` `--expected-manifest` `--output` | — |
| `prepare-source-system-fonts` | `--request` `--expected-request` `--output` | — |
| `prepare-sprite-geometry-repair` | `--request` `--expected-request` `--output` | — |
| `prepare-unity-asset-carriers` | `--request` `--expected-request` `--output` | — |
| `prepare-unity-audio` | `--source` `--receipt` `--expected-receipt` `--ffmpeg` `--expected-ffmpeg` `--editor-version` `--output` | — |
| `prepare-unity-mixer` | `--bundle` `--expected-bundle` `--asset` `--expected-asset` `--output` | — |
| `prepare-unity-resource-replay` | `--request` `--expected-request` `--output` | `--provider-python` |
| `prepare-unity-scenes` | `--manifest` `--expected-manifest` `--project` `--output` | — |
| `prepare-unity-startup-loader` | `--request` `--expected-request` `--output` | — |
| `prepare-unity-text-carriers` | `--request` `--expected-request` `--output` | `--provider-python` |
| `prepare-visual-assets` | `--texture-plan` `--atlas-plan` `--output` | `--font-plan` `--binding-plan` `--packable-sprites` |
| `preview-assets` | `--index` `--assets…` `--output` | `--renderer` `--clip` `--timeout` |
| `rebind-animation-paths` | `--project` `--bundles…` `--output` | `--include` `--jobs` `--apply` |
| `rebind-missing-references` | `--project` `--bundles…` `--output` | `--include` `--jobs` `--renamed…` `--apply` |
| `rebuild-serialized-shaders` | `--assets` `--output` | `--bundle…` |
| `reconstruct-gles-shader` | `--source` `--output` | — |
| `recover-unity-editable-consumers` | `--request` `--expected-request` `--unity-editor` `--output` | `--budget-seconds` |
| `recover-unity-scenes` | `--project` `--plan` `--expected-plan` `--unity-editor` `--output` `--phase` | `--budget-seconds` |
| `references` | `--project` `--output` | `--cache` `--text-budget-gib` |
| `repair-trimmed-sprites` | `--project` `--bundles…` `--output` | `--include` `--jobs` `--allow-beyond-atlas` `--apply` |
| `repair-unity-visuals` | `--project` `--sources` `--pool` | `--fetch-base` |
| `resource-image-inspect` | `--input` | — |
| `resource-image-produce` | `--input` `--output` `--policy` `--expected-source` | — |
| `resource-probe` | `--candidate` `--expected-manifest` `--shader` `--output` | — |
| `resource-validate-step` | `--project` `--spec` | — |
| `restore-material-curves` | `--project` `--bundles…` `--output` | `--include` `--jobs` `--apply` |
| `search-assets` | `--index` | `--words` `--asset` `--kinds…` `--categories…` `--package` `--textured` `--animated` `--min-triangles` `--max-triangles` `--min-bones` `--min-size` `--max-size` `--min-seconds` `--max-seconds` `--limit` `--offset` |
| `shader-probe` | `source` `--output` | — |
| `snapshot-unity-assets` | `--run-dir` `--assets` `--output` | `--timeout-seconds` `--max-output-bytes` `--max-inline-bytes` |
| `spine-upgrade` | `--input` `--output` | `--format` `--list` `--target-version` |
| `spine-upgrade-official` | `--editor` `--input` `--output` | `--from` `--to` `--format` `--jobs` `--batch` `--list` `--timeout` `--keep-work` |
| `stage-native-font` | `--candidate` `--expected-manifest` `--completion` `--expected-completion` `--output` | — |
| `stage-native-references` | `--project` `--spec` `--output` | — |
| `stage-recovered-layout` | `--project` `--inventory` `--output` | `--addresses` |
| `static-asset-copy` | `--source` `--output` `--map…` | — |
| `take-assets` | `--index` `--assets…` `--output` | — |
| `unity-asset-ledger-check-plan` | `--snapshot` `--plan` `--output` | — |
| `unity-asset-ledger-compare` | `--before` `--after` `--output` | — |
| `unity-asset-ledger-compare-editor` | `--before` `--after` `--output` | — |
| `unity-asset-ledger-snapshot` | `--assets` `--output` | — |
| `unity-asset-ledger-verify-moves` | `--before` `--after` `--plan` `--output` | — |
| `unity-dependency-audit` | `--assets` `--root…` `--output` | `--max-text-mib` |
| `unity-native-assets-prepare` | `--recipe` `--output` | — |
| `unity-native-assets-spine-check` | `--skeleton` `--atlas` `--runtime-line` | — |
| `use-package-tmp-shaders` | `--project` `--output` | `--apply` |
| `verify-audio-routing` | `--project` `--plan` `--expected-plan` `--unity-editor` `--output` `--phase` | `--budget-seconds` |
| `verify-curve-data` | `--project` `--plan` `--expected-plan` `--unity-editor` `--output` `--phase` | `--budget-seconds` |
| `verify-recovered-layout` | `--project` `--inventory` `--output` `--before` `--ledger` | — |
| `verify-unity-audio` | `--project` `--plan` `--expected-plan` `--unity-editor` `--output` `--phase` | `--mixer` `--mixer-plan` `--expected-mixer-plan` `--budget-seconds` |
| `verify-unity-resource-replay` | `--catalog` `--expected-catalog` `--trace…` `--output` | — |
| `verify-visual-assets` | `--project` `--paths` `--unity-editor` `--output` | `--budget-seconds` |
| `web-scene-import` | `--read` `--project` `--name` `--unity-editor` `--output` | `--folder` `--replace-edited` `--timeout` |
| `web-scene-read` | `--site` `--output` | `--page` `--setup` `--size` `--browser` `--timeout` |

### `asset check-glb`

Check that exported .glb files are whole and that the pictures they refer to exist.

**条件**

- Exit code 0: no file has a problem; 1: some files are damaged or miss a picture, see damaged and missingImages; 3: the source holds no .glb file.

**输入产物**

- One .glb file or a directory tree of them, for example the output of source export-unity-animation or source export-laya. Keep the pictures next to the .glb files as they were exported.

**副作用**

- Reads every .glb: whether the file is whole, whether its nodes, meshes, skins, animations and materials refer to parts that exist, whether its data lies inside the file, and whether every picture it refers to is there. The first 40 files of each kind are shown; --output keeps all of them.
- Only the structure is checked. Open a few files in a viewer to see that they look right.

**下一步**

- Export damaged files again. For missing pictures, see failedTextures and the reason of each sub-mesh in the report of the export.

### `asset check-sources`

Check that every asset taken into a project has a maker and a licence on record.

**条件**

- Exit code 0: the source and licence of every taken file are written down. 1: some are missing, see incomplete. 3: there is no record, nothing was checked.
- changed and absent are for information: a taken file may be edited, and one that was moved is not looked for.

**输入产物**

- Every asset-sources.json below the directory, except in the folders Unity makes itself.

**下一步**

- Complete the provenance of the listed files in asset-sources.json: method, creator, license and licenseReference; with method ai also tool and model.

### `asset export-spine`

Export Spine skeletons to JSON of their own version, with the single parts of the atlas and a picture of the setup pose.

**条件**

- Exit code 0: everything was exported; 1: a skeleton failed, or an atlas, page or part is missing, see failed and incomplete; 3: there is no skeleton in the source.
- The preview leaves out constraints, clipping and blend modes; it is no proof of how a game looks. Spine data and runtimes stay under Spine's own licence.

**输入产物**

- Binary skeletons of Spine 3.6, 3.8, 4.1 and 4.2, or JSON of any version. The atlas has the name of the skeleton and ends in .atlas, .atlas.txt or .atlas.bytes; it and its pages are looked up beside the skeleton, then by a name that exists only once in the source.

**副作用**

- Writes <name>.json in the version of the source; nothing is converted. <name>.parts/ holds the parts of the atlas, upright and with their transparent border; <name>.preview.png shows the setup pose with the first skin.
- A binary file only counts as read when the reader arrives exactly at its end.

**下一步**

- To use a 3.8 skeleton in a new project, convert it with asset spine-upgrade.

### `asset extract-fmod-banks`

Extract the sounds of FMOD .bank and .fsb files as named .wav files.

**条件**

- Exit code 0: every sound found was written; 1: a bank or a sound could not be decoded, see failures; an encrypted bank ends up there or under withoutSounds. 3: the source holds no bank.

**输入产物**

- FMOD Studio .bank files or .fsb files that a game ships beside its resource packages. AudioClip objects inside Unity bundles are extracted by asset extract-unity-audio instead.

**副作用**

- Reads the source; writes every sound as a 16-bit .wav below a directory named after its bank, under the name the bank gives it, and a fmod-banks.json report. A bank built without names gives sound_1, sound_2 and so on.
- A bank without sound data, such as the .strings.bank or a bank that only holds events, is listed under withoutSounds. Events, mixing and random choices of FMOD Studio are not restored.

**下一步**

- Listen to a few of the .wav files, and import those the project needs.

### `asset index-assets`

Index a directory of exported assets: kind, name, category, size, faces, bones, clips and the references between files. The directory is only read.

**条件**

- Exit code 0: the index is complete; damaged files are in it with their problem. 1: an assets.jsonl could not be read, or with --check the index is stale. 2: a path or the configuration cannot be used.
- Sizes come from pictures, models, .wav files and what the export says; the length of other sounds and of videos is not known.

**输入产物**

- Any directory of asset files. Of an export of source export-unity-assets the assets.jsonl files are read too: they add the name, package, bones and references.
- The configuration sorts assets into categories with regular expressions that are searched in the path, the name, the package and the path in the original project; the first rule that fits counts, and what no rule fits is 未分类. sources gives the maker and licence of assets in the same way. Without --config the index that is brought up to date keeps its own.

**副作用**

- Reads only the headers of the files and writes one SQLite file. Files with the same size and time as in the earlier index are not read again.

**下一步**

- asset search-assets --index OUTPUT --words with some words.

### `asset preview-assets`

Show up to 40 assets of an index on one sheet: pictures as they are, models from the front and the back, clips at three moments. Models need Blender. Open the returned files to see them.

**条件**

- Exit code 0: every asset is shown. 1: some are not, see notShown; without Blender these are the models, pictures are shown all the same. 2: an asset is not in the index.
- farAway names parts of a model that lie so far off that they were left out of the picture.

**输入产物**

- A prefab, material or sprite is shown by the pictures and models it uses.

**副作用**

- Writes small pictures, one sheet of all of them, and Blender's log. Models are drawn in the background by Blender; it is never installed for this.

**下一步**

- Open sheet/sheet.png. The labels are the numbers of the assets.

### `asset search-assets`

Search an asset index by words, kind, category, size, faces, bones or length. Without a condition: an overview. With asset: all about one.

**条件**

- Exit code 0, also when nothing is found; 2: the index or the directory cannot be used.
- index.state is current, stale (something changed since; run asset index-assets again) or partlyChecked (too many folders to look at all; asset index-assets --check does).
- searchedFor shows the other spellings a word was looked for with.

**输入产物**

- The index of asset index-assets. The indexed directory has to be there.

**副作用**

- Reads the index and looks at the times of the folders for a quarter of a second. Nothing is written.

**下一步**

- Look at the assets with asset preview-assets before using them; a name says little. Then asset take-assets.

### `asset take-assets`

Copy chosen assets with every file they refer to, and record maker and licence. Existing files with other content are never replaced.

**条件**

- Exit code 0: everything was copied and every source is known. 1: copied, but a source, a licence or a file it refers to is missing. 2: nothing was copied.
- GREA checks that a source is written down, not that a licence is valid.

**输入产物**

- The sources in the configuration of the index give the maker and the licence.

**副作用**

- Copies the assets and every file they refer to, at the same relative paths, so that references still work. A file that is there with other content is refused and nothing is copied.
- Writes asset-sources.json next to them (asset-sources.schema.json): content, package, original path, maker and licence of every file. Keep it with the files.

**下一步**

- Fill in what is missing in asset-sources.json, or add it to the configuration and take the files again. asset check-sources tells what is left; build release-build refuses a project with files whose source is not known.

### `asset web-scene-import`

Make a Unity scene with meshes, materials and shaders of a page that was read, and compare both from the same places.

**条件**

- Works with the built-in pipeline and URP, in linear and gamma color. The Editor of the project must be closed, and Unity needs a graphics card for the pictures.
- The materials keep the light of the page as fixed numbers. Only Standard and Physical materials react to the lights of Unity.
- The scene stays at the origin: moving its root moves the light and the shadow picture away from it.
- Exit code 0: imported and every view is close to the page. 1: imported, but a view differs or no picture was taken. 2 or 3: not imported, the project is as before.

**副作用**

- Writes <folder>/<name>/ in the project: a scene, meshes, materials, shaders and pictures. A second import keeps the identity of the files.
- What was changed or added there by hand stops the import; work in a scene or Prefab of your own that uses the files.

**下一步**

- Look at compare/index.html: the page is on the left, Unity on the right.
- Hold the scene against the budget with grea project scene-check. A phone has to be measured on a phone.

### `asset web-scene-read`

Read a scene built with three.js from its page: meshes, places, pictures, lights and the code of its materials, translated into Unity shaders, with pictures to compare.

**条件**

- The page sets window.greaScene = { THREE, scene, camera, renderer } when everything has loaded. step(seconds) is optional and moves the time of the page on; without it everything stands still in Unity. views is optional: [{ name, position: [x, y, z], target: [x, y, z], fov }], the places for the pictures.
- three.js 152 or later with a WebGLRenderer, NoToneMapping, one unit for one meter. Basic, Lambert, Standard, Physical and Shader materials; onBeforeCompile on Basic and Lambert.
- The page runs in an own invisible browser and may load nothing from other computers.
- Exit code 0: everything was read. 1: the page has something that would look different in Unity, listed under problems. 2 or 3: the page was not read.

**副作用**

- The folder of the page is only read.

**下一步**

- Change what problems names on the page and read it again; decide whether the things under notes matter.
- Import the directory with grea asset web-scene-import.

## art · 素材清单、原素材指纹和替换

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `check` | `--request` `--result` `--inventory` `--library` `--output` | `--pick…` `--project` |
| `compare` | `--check` `--contract` `--output` | `--interface…` `--limit` `--project` `--editor-path` `--timeout` |
| `confirm` | `--compare` `--review` `--output` | `--confirmed` |
| `import` | `--check` `--contract` `--output` 任选一项 `--confirmed` / `--unconfirmed` | `--confirmed` `--unconfirmed` `--project` `--editor-path` `--timeout` |
| `inventory` | `--project` `--output` | `--analysis` `--configs…` `--shown…` |
| `library` | `--inventory` `--output` | `--project` |
| `request` | `--inventory` `--style` `--output` | `--batch…` `--interface…` `--item…` `--refused` `--name` `--purposes` `--variants` `--style-reference…` `--confirmed` `--include-originals` `--approved-by` `--project` |
| `rollback` | `--import` `--output` | `--project` `--editor-path` `--timeout` |

### `art check`

Check returned pictures against the originals they replace and say why one is refused.

**条件**

- Exit code 0: every picture asked for passed; 1: some were refused or are missing.
- Refused: another shape, no transparency where the original has it, no provenance or licence, an original sent back.
- Provenance is checked for being there, not for being valid.

**副作用**

- Reads the project only. Writes the accepted pictures at the size of the original, and a page that also shows the originals: keep it local.

**下一步**

- grea art compare --check DIR --contract change-contract.json --output DIR

### `art compare`

Photograph every interface that uses the checked pictures with the old and the new art, side by side.

**条件**

- Exit code 0: every interface was photographed; 1: some were not; 3: none.
- The stills show no animation and nothing the game fills in at run time.

**副作用**

- Works in a copy of the project, which is removed afterwards. Unity runs once, without a window.

**下一步**

- Open index.html, pass or return each interface and export review.json, then: grea art confirm --compare DIR --review review.json --output DIR

### `art confirm`

Record which pictures a person accepted or returned, bound to exactly what they saw.

**条件**

- Exit code 0: every picture is confirmed; 1: some were returned or not looked at.
- A picture returned in one interface is returned, however often it passed elsewhere.
- A confirmation ends when the picture or the project file changes.

**输入产物**

- The decisions must come from a person looking at the page; GREA records the name, it does not judge the pictures.

**副作用**

- Writes the decisions with the hashes of the old file, the new file and both stills, and the provenance of every picture.

**下一步**

- grea art import --check DIR --confirmed confirmations.json --contract change-contract.json --output DIR
- For returned pictures: grea art request --confirmed confirmations.json ...

### `art import`

Replace the pictures a person accepted in the Unity project, all or none.

**条件**

- The project must be closed and saved with the supported Unity version.
- When one picture fails, those already replaced go back to the originals.

**副作用**

- Replaces picture files in the project through its Editor, without a window; .meta files stay as they are.
- Copies two scripts into Assets/GreaArt for the run and removes them again.

**下一步**

- To undo: grea art rollback --import DIR --output DIR

### `art inventory`

List the pictures, Spine skeletons, sounds, fonts and effects of a Unity project once each, with size, use and the batch to replace them in.

**条件**

- Exit code 0: complete; 1: some pictures or Prefabs could not be read; 3: no art was found.
- A picture loaded by name has no reference; its folder and name are given as clues, not as a use.

**输入产物**

- A Unity project whose Prefabs and scenes are saved as text (Force Text).

**副作用**

- Reads files only; no Editor runs. Writes the list, a page to filter it and small pictures. They show the original art: keep them local.

**下一步**

- Before replacing anything: grea art library --inventory inventory.json --output DIR

### `art library`

Record fingerprints of the original art before it is replaced, so that a build can be searched for what is left of it.

**输入产物**

- The project must still hold the original files the inventory lists; changed files are refused.

**副作用**

- Writes two files that belong together. Keep them in the game project's own private repository: they hold a 24x24 likeness of every original.

**下一步**

- After a release build: grea build release-art --build BUILD --library DIR --purpose release

### `art request`

Write one batch of pictures to draw as a folder: sizes, uses and style, without the originals.

**条件**

- Only PNG files imported as one Sprite can be replaced; the others are listed as left out.
- The buttons' pressed and disabled pictures come along with the normal one.

**输入产物**

- The inventory taken before anything was replaced.

**副作用**

- Reads the project only. The request names no path, file or feature of the game and holds no original picture unless a person allowed it.

**下一步**

- Draw the pictures by any means and write result.json, then: grea art check --request DIR --result DIR --inventory DIR --library DIR --output DIR

### `art rollback`

Take an import out of the project again.

**条件**

- A picture that was edited after the import stops the rollback.

**副作用**

- Puts the original files back through the project's Editor.

## code · C#、WASM、程序集和方法恢复

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `apply-reviewed-bodies` | `--manifest` `--expected-manifest` `--output` | — |
| `apply-unity-method-overlay` | `--project` `--manifest` | `--native-signatures` |
| `architecture-module-prepare` | `--architecture` `--module` `--output` | `--dependency…` `--previous` `--expected-previous-manifest` `--supplemental-csharp-spec` `--codex` `--budget-seconds` `--idle-seconds` |
| `architecture-module-recheck` | `--run` | — |
| `architecture-module-recover` | `--run` | — |
| `architecture-module-run` | `--run` | `--session` |
| `architecture-module-status` | `--run` | — |
| `architecture-prepare` | `--candidate` `--expected-manifest` `--output` | `--namespace` `--codex` `--budget-seconds` `--idle-seconds` |
| `architecture-recheck` | `--run` | — |
| `architecture-refine` | `--run` `--output` | `--codex` `--budget-seconds` `--idle-seconds` |
| `architecture-run` | `--run` | `--session` |
| `architecture-status` | `--run` | — |
| `audit-candidate-corpus` | `--manifest` `--expected-manifest` `--output` | — |
| `audit-class-shapes` | `--export-root` `--expected-candidate` `--output` `--purpose` | — |
| `audit-drafts` | `--manifest` `--expected-manifest` `--output` | — |
| `audit-foundation` | `--manifest` `--expected-manifest` `--project` `--output` | — |
| `audit-native-code-dependencies` | `--candidate` `--expected-manifest` `--producer-candidate` `--expected-producer-manifest` `--output` | — |
| `audit-source-inventory` | `--export-root` `--expected-candidate` `--output` `--purpose` | — |
| `bindings-destinations` | `--prepared` `--candidate…` `--output` | `--compatible-prepared…` |
| `bindings-index` | `--ledger` `--output` | — |
| `bindings-prepare` | `--ir` `--bindings` `--code-index` `--source-root` `--output` | — |
| `bindings-stage` | `--source` `--prepared` `--output` `--stage-id` | `--code-region…` `--compile-all-types` |
| `check-owner-candidates` | `--manifest` `--expected-manifest` `--output` | — |
| `close-candidate-corpus` | `--manifest` `--expected-manifest` `--output` | `--timeout-seconds` |
| `collect-reviewed` | `--manifest` `--expected-manifest` `--output` | — |
| `compare-serialized-fields` | `--before` `--expected-before` `--after` `--expected-after` `--output` | — |
| `csharp-inspect` | `--project` `--output` | `--toolchain` |
| `csharp-module` | `--spec` `--output` | — |
| `csharp-registration-layout` | `--source` `--source-type` `--output-type` `--families` `--output` | `--toolchain` |
| `csharp-rename` | `--project` `--spec` `--output` | `--toolchain` |
| `csharp-rename-sequence` | `--project` `--spec` `--output` | `--toolchain` |
| `csharp-rewrite-apply` | `--plan` `--expected-plan` `--output` `--editor-path` | `--timeout` |
| `csharp-rewrite-event-plan` | `--plan` `--expected-plan` `--events` `--expected-events` `--output` `--editor-path` | `--apply-out` |
| `csharp-rewrite-event-verify` | `--plan` `--expected-plan` `--transaction` `--phase` `--output` `--editor-path` | — |
| `csharp-rewrite-plan` | `--workspace` `--expected-workspace` `--output` | — |
| `csharp-rewrite-prepare` | `--project` `--spec` `--output` | `--toolchain` |
| `csharp-rewrite-recover` | `--transaction` `--output` `--editor-path` | `--timeout` |
| `draft` | `--source` `--output` | `--scope-manifest` `--host-profile` `--expected-source` `--reuse-from` `--expected-manifest` |
| `emit` | `--source` `--output` 任选一项 `--code-model` / `--module-contract` / `--module-profile` | `--code-model` `--module-contract` `--module-profile` `--reuse-from` `--expected-manifest` `--configuration-table` `--namespace` `--numeric-field…` |
| `export-candidate-corpus` | `--manifest` `--expected-manifest` `--output` | `--resume` `--jobs` |
| `export-refactor-project` | `--candidate` `--expected-candidate` `--output` `--purpose` 任选一项 `--scaffold-only` / `--runtime-project` | `--scaffold-only` `--runtime-project` |
| `export-scoped-corpus` | `--manifest` `--expected-manifest` `--output` `--type-index…` | `--drop-reviews` `--jobs` |
| `extract-android-il2cpp` | `--package` `--expected-package` `--output` | `--abi` |
| `extract-js-methods` | `--package` `--selection` `--output` | `--expected-index` |
| `gap-families` | `--manifest` `--expected-manifest` `--output` | — |
| `gap-packages` | `--manifest` `--expected-manifest` `--output` | — |
| `handoff` | `--candidate` `--output` | `--expected-manifest` `--apply-owned` `--reuse-facts` `--expected-facts` |
| `infer-hosts` | `--source` `--manifest` `--output` | — |
| `inspect` | `--project` | — |
| `inspect-wasm-functions` | `--manifest` `--expected-manifest` `--output` | `--csharp-view` |
| `inspect-wasm-metadata` | `--manifest` `--expected-manifest` `--output` | — |
| `inventory-unity-methods` | `--manifest` `--output` | `--include-body-bytes` `--exclude-overlay…` |
| `locate-arm64-registrations` | `--binary` `--expected-binary` `--metadata` `--expected-metadata` `--output` | `--provider…` `--unity-version` |
| `lower-cocos-local-methods` | `--source` `--manifest` `--output` | — |
| `model` | `--source` `--output` | `--module-name` `--lexical-graph` `--expected-source` `--method-id…` `--bulk` |
| `native-add-json` | `--candidate` `--expected-manifest` `--spec` `--expected-spec` `--output` | — |
| `native-continue` | `--run` `--output` `--priority…` | `--stop-after` |
| `native-prepare` | `--architecture` `--output` | `--codex` `--budget-seconds` `--idle-seconds` `--external-references-file` `--retained-support-path…` |
| `native-reassemble` | `--run` `--output` | `--allow-incomplete` |
| `native-revise` | `--candidate` `--expected-manifest` `--revision` `--expected-revision` `--output` | — |
| `native-run` | `--run` | — |
| `native-status` | `--run` | — |
| `normalize-il2cpp-metadata` | `--metadata` `--expected-metadata` `--output` | `--recipe` `--expected-recipe` `--binary` `--expected-binary` |
| `overlay-provider-members` | `--manifest` `--expected-manifest` `--unity-editor` `--output` | — |
| `plan-method-batches` | `--manifest` `--expected-manifest` `--output` | — |
| `port-check` | `--plan` | `--system…` `--report` |
| `port-compare` | `--original` `--new` `--output` | `--plan` `--original-state` `--new-state` |
| `port-inventory` | `--source…` `--rules` `--output` | `--project` |
| `port-mark` | `--plan` `--system` `--event` | `--evidence…` `--note` `--by` `--hours` |
| `port-play-client` | `--address` `--scenario` `--start` `--build` `--output` | `--plays` `--adapter…` `--plan` `--system` `--first-seconds` |
| `port-play-original` | `--url` `--scenario` `--start` `--output` | `--adapter…` `--viewport` `--scale` `--build` `--first-seconds` |
| `port-read-player` | `--log` `--scenario` `--start` `--build` `--output` | `--plan` `--system` `--state` |
| `port-status` | `--plan` | — |
| `port-version` | `--plan` `--version` `--event` `--note` | `--build` `--by` `--system…` |
| `postprocess` | `--candidate` `--expected-manifest` `--selected-path…` `--task-file` `--output` | `--evidence-root` `--evidence-file…` `--codex` `--budget-seconds` `--idle-seconds` `--prepare-only` |
| `postprocess-resume` | `--run` `--session` | — |
| `prepare-corpus-replay` | `--manifest` `--expected-manifest` `--output` | — |
| `prepare-draft-validation` | `--audit` `--expected-audit` `--template-project` `--output` | `--dynamic-binder` `--assembly-reference…` |
| `prepare-method-fragments` | `--manifest` `--expected-manifest` `--output` | — |
| `prepare-owner-candidates` | `--manifest` `--expected-manifest` `--output` | — |
| `prepare-owner-overlay` | `--project` `--manifest` `--expected-manifest` `--output` | — |
| `prepare-platform-framework` | `--manifest` `--expected-manifest` `--output` | — |
| `prepare-record-code` | `--manifest` `--expected-manifest` `--output` | — |
| `prepare-record-validation` | `--manifest` `--expected-manifest` `--output` | — |
| `project-configure` | `--run` `--batch-seconds` `--idle-seconds` | — |
| `project-pause` | `--run` | `--after-current-attempt` |
| `project-prepare` | `--candidate` `--expected-manifest` `--output` | `--batch-max-files` `--batch-code-bytes` `--batch-seconds` `--idle-seconds` `--attempts` `--codex` |
| `project-recheck` | `--run` | — |
| `project-resume` | `--run` | `--retry-failed` |
| `project-run` | `--run` | — |
| `project-status` | `--run` | — |
| `publish-arm64-methods` | `--run` `--output` | `--compare` |
| `query-methods` | `--source` `--expected-sha` `--output` | `--member` `--limit` `--type` `--method` `--module` `--function` |
| `read-elf-values` | `elf` `--address…` | `--type` `--count` |
| `rebase-method-overlay` | `--manifest` `--expected-manifest` `--project` `--output` | — |
| `recover-arm64-methods` | `--manifest` `--expected-manifest` `--output` | `--closure` `--diagnose-all-blockers` |
| `recover-arm64-report` | `--run` `--output` | `--baseline` |
| `recover-wasm-host-imports` | `--manifest` `--expected-manifest` `--output` | — |
| `replay-candidate-corpus` | `--manifest` `--expected-manifest` `--output` | `--jobs` `--timeout-seconds` `--compare-to` |
| `rewrite-adopt-carriers` | `--project` `--mapping` | `--root…` `--code…` `--delete-unused` `--report` `--dry-run` |
| `rewrite-apply` | `--run` `--project` | `--dry-run` `--expect-plan` |
| `rewrite-check` | `--run` `--item` | `--work` |
| `rewrite-cut` | `--project` `--manifest` | `--assets…` `--report` `--dry-run` |
| `rewrite-delift` | `--source` `--compilation` `--report` 任选一项 `--output` / `--in-place` / `--dry-run` | `--output` `--in-place` `--dry-run` |
| `rewrite-diagnostics` | `--work` | `--scope…` `--depth` `--report` `--no-refresh` |
| `rewrite-followup` | `--run` `--after` `--id` `--goal-file` | `--title` `--scope…` `--read…` |
| `rewrite-forwarder` | `--work` `--interface` `--resolve` `--class` `--output` | `--public` `--dry-run` |
| `rewrite-layer-move` | `--project` `--compilation` `--editor-compilation` `--standalone-platform` `--rules` `--plan` 任选一项 `--dry-run` / `--output` | `--overrides` `--script-baseline` `--preserve-dependencies` `--transforms` `--coupling-evidence` `--dotnet` `--dry-run` `--output` |
| `rewrite-lifecycle` | `--work` | `--include…` `--report` `--dry-run` |
| `rewrite-lifted-residue` | `--project` | `--scope…` `--rules` `--report` |
| `rewrite-native-runtime` | `--project` | `--root…` `--report` `--dry-run` |
| `rewrite-plan` | `--project` `--output` 任选一项 `--unity-editor` / `--compile-command` | `--source` `--source-root…` `--define…` `--unity-editor` `--compile-command` `--reference…` `--features` `--spec` `--agent` `--model` `--effort` `--jobs` `--timeout-minutes` `--idle-minutes` `--rework-limit` `--max-item-lines` `--min-item-lines` `--common-prefabs` `--tween` `--compile-slots` |
| `rewrite-proto-client` | `--semantics` `--codec` `--config` `--proto-path…` `--proto…` `--output` | `--protoc` |
| `rewrite-prune` | `--project` `--compilation…` `--report` 任选一项 `--plan` / `--apply` | `--keep` `--exclude-editor-roots` `--exclude-test-roots` `--dotnet` `--plan` `--apply` |
| `rewrite-rename` | `--project` `--suite` `--scenario-root` `--map` `--report` 任选一项 `--plan` / `--apply` | `--plan` `--apply` `--suite-path-root` `--review` `--allow-review` `--source-commit` `--resource-prefix` `--domain` `--window-base…` `--navigation-source` `--source` `--compilation…` `--dotnet` |
| `rewrite-report` | `--run` | `--output` |
| `rewrite-reset` | `--run` `--item` | — |
| `rewrite-resolve` | `--run` `--item` `--commit` `--note` | — |
| `rewrite-round` | `--from-run` `--spec` `--output` | `--agent` `--model` `--effort` `--jobs` `--timeout-minutes` `--idle-minutes` `--rework-limit` `--tween` `--compile-slots` `--reference…` `--smoke-command` `--smoke-every` `--smoke-timeout-minutes` |
| `rewrite-roundtrip` | `--source` `--compilation` `--report` 任选一项 `--dry-run` / `--output` / `--in-place` | `--dry-run` `--output` `--in-place` `--marker…` `--local-names` `--exclude-assembly…` `--exclude-glob…` `--allow-errors-in…` `--gap-marker…` `--max-expression-depth` `--max-binary-chain` `--max-statement-depth` |
| `rewrite-run` | `--run` | `--jobs` `--item…` `--limit` `--phase` `--continue-on-failure` |
| `rewrite-serialized-layout` | `--baseline` `--project` | `--unity-editor` `--reference…` `--define…` `--report` |
| `rewrite-status` | `--run` | — |
| `rewrite-takeover` | `--project` | `--root…` `--code…` `--normalized-ir` `--keep-enabled` `--report` `--jobs` `--dry-run` |
| `rewrite-tidy` | `--source` `--compilation` `--report` 任选一项 `--output` / `--in-place` / `--dry-run` | `--name-map` `--enable-rule…` `--disable-rule…` `--max-expression-depth` `--max-binary-chain` `--max-statement-depth` `--output` `--in-place` `--dry-run` |
| `rewrite-verify` | `--run` `--item` | — |
| `rewrite-wiring` | `--project` | `--dry-run` |
| `run-method-validation` | `--project` `--manifest` `--expected-manifest` `--output` | — |
| `select` | `--source` `--selectors` `--output` 任选一项 `--type-evidence` / `--module-profile` | `--type-evidence` `--module-profile` |
| `style-check` | `--config` | `--changed` `--output` |
| `types` | `--source` `--selectors` `--output` | `--type-evidence` `--namespace` |
| `unity-code-candidate` | `--source-report` `--expected-report` `--output` | `--method-id…` |
| `unity-code-model` | `--inspection` `--output` | `--bulk` |
| `unity-code-source` | `--source` `--output` `--expected-source` | `--family` `--provider` `--metadata` `--method-map` `--expected-metadata` `--expected-method-map` |
| `unity-field-plan` | `--candidate` `--trusted` `--trusted-sha256` `--bindings` `--inventory` `--inventory-sha256` `--source` `--metadata` `--target-root` `--output` | — |
| `verify-arm64-methods` | `--manifest` `--expected-manifest` `--run` `--output` 任选一项 `--suite` / `--assembly…` | `--suite` `--assembly…` `--boundary` `--expected-suite` |
| `wasm-code-candidate` | `--source-report…` `--expected-report…` `--method…` `--output` | — |
| `wasm-code-source` | `--source` `--expected-source` `--metadata` `--expected-metadata` `--method-map` `--expected-method-map` `--decoded-segments` `--output` | `--brotli-provider` `--method-id…` |
| `wasm-method-diff` | `--wasm…` `--metadata` `--method-id…` `--vectors` `--output` 任选一项 `--assembly…` / `--source` | `--source-request` `--assembly…` `--source` `--assembly-name` `--reference…` |

### `code port-check`

Check specifications, scenarios, new code and Prefab nodes of a reimplementation, and that every file and message has one owner.

**下一步**

- Correct every finding. A justified exception goes into rules.allowed of the plan, with its reason.

### `code port-compare`

Compare sent messages, window texts and final state of the original and the new client, and rank their pictures for a person.

**条件**

- Both runs need the same scenario file, starting save and viewport.

**下一步**

- Open index.html and look at the pictures; they never decide the result.

### `code port-inventory`

List the modules, messages, tables and prefabs of each system of the original, with everything no system claims, and draft the plan.

**输入产物**

- Published Creator scripts (Browserify table or System.register) and a rules file following schemas/port-inventory-rules.schema.json.

**副作用**

- Reads the scripts as text and runs nothing of them. Writes only the new directory.

**下一步**

- Look through unassigned, shared and contestedMessages in inventory.json, correct the rules, then complete the draft port.json by hand.

### `code port-mark`

Record the next step of a system; refused when an earlier step is missing, evidence is old or the pilots are not finished.

**副作用**

- Appends one event to the state file beside the plan.

### `code port-play-client`

Play a step scenario on a new client that still runs the original's scripts for the systems not written again yet.

**条件**

- --plan and --system go together.

**输入产物**

- A running client that answers on its test port to the lines: js EXPRESSION, touch start|move|end X Y, shot, problems.

### `code port-play-original`

Play a step scenario on the original in an own background browser and record its messages, texts, pictures and state.

**条件**

- Creator 3.x originals. The scenario uses steps, not cases or autoplay.

**输入产物**

- A local web address that already serves the original and its server.

**副作用**

- Starts one headless browser with its own empty profile and ends it. The browser resolves no name besides this computer.

### `code port-read-player`

Turn the log of a Player that played a step scenario into a run that can be compared with the original.

**条件**

- --plan and --system go together.
- Read the log right after the run: the digest kept is that of the code as it is now.

### `code port-version`

Hand finished systems to the user as one version, or record that the user accepted or rejected it.

**条件**

- Every system of the version has to be switched and unchanged since it was played.

**副作用**

- Appends one event to the state file beside the plan.

### `code rewrite-apply`

Preview or apply the merged rewrite and Unity managed-reference migrations from a fixed integration commit.

**条件**

- Apply uses the integration commit selected at invocation and checks touched project files against the last applied commit (or the plan baseline, or the content an earlier apply wrote). Drift blocks the write.
- Preview and apply each select a commit. Pass the preview's planSha256 as --expect-plan so an apply whose operations changed since the review is refused.

**输入产物**

- The run's plan.json, state.json and integration Git history, plus the original target project.

**副作用**

- Both modes lock the run directory and the project (one apply per project across runs) and read committed blobs via Git.
- --dry-run leaves project bytes and application state intact. It lists Git changes and Unity managed-reference assembly migrations in serializedTypes.edits, including assets outside the Git diff.
- Apply runs as a transaction in a new apply-<time>-<id> directory: backups and journal.json first, then each file is checked against its expected original, replaced atomically and read back. A mismatch or failure restores every written file, marks the journal rolled-back and leaves run state unchanged.
- On success it writes receipt.json with every operation's before/after identity and records the applied commit in run state.

**下一步**

- Review --dry-run and unresolved types before applying. After apply, import in Unity and repeat field and call probes against the baseline.

### `code rewrite-plan`

Plan a full rewrite of a Unity project into ordered agent items on a code-only snapshot.

**条件**

- Choose one compile gate. With --source unity, use --unity-editor for the built-in assembly gate.
- --spec, --source-root and --define require --source unity. --spec and --features are mutually exclusive.

**输入产物**

- A Unity project with the GREA Cocos export inventory (default) or restored Unity source assemblies (--source unity).

**副作用**

- Writes only the new run directory. Invokes Git to create the code snapshot and, in Unity source mode, starts the assembly gate to generate compiler projects. Agents start in rewrite-run.

**下一步**

- Review plan.json and use grea code rewrite-status --run RUN before running the first selected item with grea code rewrite-run.

### `code rewrite-reset`

Archive an unmerged item workspace and return the item to pending.

**副作用**

- Moves the item workspace into the run's archive and updates state to pending.

### `code rewrite-run`

Run, verify, rework and merge planned rewrite items with parallel external agents; resumable.

**副作用**

- Updates run state, item workspaces and the integration snapshot. Starts configured external agents and compile gates.

**下一步**

- Use rewrite-status to review item outcomes and rewrite-apply --dry-run to review the merged commit's project changes.

### `code rewrite-verify`

Re-check one item after a manual fix and merge it when every check passes.

**副作用**

- Runs external compile checks and can update run state and merge into the run's integration copy.

### `code style-check`

Check C#, Go, Python and other sources against the project's own limits, unwanted words and forbidden references between parts.

**条件**

- In a Git working tree files that Git ignores are not looked at.
- Functions, statements, strings and imports are told apart for C#, Go and Python; other files only get the rules for lines, names and text.
- Exit code 0: nothing more than "allowed". 1: problems. 2 or 3: the configuration cannot be used, or a group fits no file.

**副作用**

- Files are only read.

**下一步**

- When canLower names a rule, lower the number in "allowed", so that old problems do not come back. Put the command among the checks of grea project merge-gate.

## config · 配置、表结构和生成

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `compatibility-plan` | `--before` `--after` `--output` | `--sample…` |
| `config-preflight` | `--contract` `--output` | — |
| `decode-binary-tables` | `--plan` `--expected-plan` `--output` | — |
| `decode-unity-data` | `--manifest` `--expected-manifest` `--output` | — |
| `export-config-tables` | `bundle` `output` | `--adapter` |
| `generate` | `--schema` `--output` | — |
| `operations-preview-config` | `--before` `--after` `--schema` `--target` `--output` | — |
| `operations-preview-events` | `--input` `--output` `--start` `--end` `--as-of` `--timezone` `--steps` `--data-kind` | `--active-event` `--window-seconds` |
| `organize-tables` | `--manifest` `--expected-manifest` `--output` | `--max-file-mib` `--max-keys-per-file` |
| `prepare-table-runtime` | `--source` `--receipt` `--expected-receipt` `--editor-version` `--output` | `--catalog-name` `--catalog-namespace` `--catalog-asset` |
| `query-tables` | `--output` `--manifest` `--expected-manifest-sha` | `--source` `--member` `--expected-sha` `--limit` `--contains` `--extract` |
| `reference-audit` | `--request` `--output` | — |
| `schema-compare` | `--before-schema` `--after-schema` | `--before-input` `--after-input` |
| `schema-generate` | `--schema` `--output` | `--json` |
| `schema-validate` | `--schema` `--input` | `--tables` `--project` |
| `unity-config-candidate` | `--schema` `--input` `--output` | — |
| `validate` | `--schema` `--input` | — |
| `verify-table-runtime` | `--project` `--plan` `--expected-plan` `--unity-editor` `--output` `--phase` | `--budget-seconds` |

## ui · 界面、布局、节点和事件

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `analyze` | `--snapshot` `--spec` `--output` | — |
| `capture-source-text-reference` | `--preparation` `--expected-preparation` `--browser-executable` `--output` | `--timeout-seconds` |
| `frame-compare` | `--reference` `--test` `--output` | `--reference-region` `--test-region` `--reference-fps` `--test-fps` `--align` `--reference-start` `--test-start` `--search` `--width` `--strip-every` `--top` `--ssim-threshold` |
| `inspect` | `--project` `--spec` `--output` `--editor-path` | `--timeout` |
| `layout-preview` | `--conversion` `--output` | `--layout` |
| `native-layout-audit` | `--candidate` `--expected-manifest` `--output` | — |
| `native-layout-bundle` | `--delta` `--output` | — |
| `native-layout-finish` | `--execution` `--output` | — |
| `native-layout-patch` | `--preparation` `--output` `--editor` `--deadline-utc` `--window-end-utc` | `--budget-seconds` `--execute` |
| `native-layout-prepare` | `--audit` `--output` | `--previous-execution` |
| `prepare-context-preview` | `--project` `--source-manifest` `--parent-id` `--target-id` `--output` | — |
| `prepare-source-text-reference` | `--request` `--expected-request` `--output` | — |
| `presentation-audit` | `--input` `--output` | — |
| `repair-plan` | `--project` `--snapshot` `--spec` `--output` | — |
| `source-parity` | `--tree` `--output` | `--expected` |
| `theme-assets` | `action` `--manifest` `--output` | `--project` `--replacements` |
| `visual-audit` | `--tree` `--output` | `--screenshot` `--source-map` `--exemptions` `--thresholds` `--window` |
| `visual-source-map` | `--ir` `--output` | — |
| `wiring-plan` | `--project` `--snapshot` `--spec` `--output` | — |

## anim · 动画数据采样与逐帧对比

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `compare` | `--reference` `--test` `--output` | `--map` `--root` `--align` `--test-start` `--search` `--clock` `--tolerance` `--position` `--position-mode` `--alpha` `--properties` `--tail` `--test-fps` `--allow-unmapped` `--no-plots` |
| `extract-tweens` | `--js…` `--output` | `--context…` `--method` |
| `reference` | `--output` | `--clip` `--manifest` `--clip-name` `--tweens` `--chain…` `--param…` `--target…` `--root` `--fps` `--duration` `--speed` `--wrap-mode` `--repeat-count` `--clip-start` `--sprite-names` |

## server · Go 服务、协议和迁移

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `build` | `--project` | `--architecture` |
| `build-local` | `--project` `--package` `--output` | — |
| `calibrate` | `--data` `--plan` `--output` | `--simulated` |
| `check` | `--project` | `--package…` |
| `codec-extract` | `--sources…` `--output` | — |
| `codec-go` | `--description` `--output` `--package` `--root…` | `--member…` `--prefix` |
| `codec-proto` | `--description` `--output` `--mapping-out` `--package` `--go-package` `--codec-import` `--root…` | `--member…` `--groups` `--import-prefix` |
| `codec-samples` | `--description` `--sources…` `--spec` `--output` | `--support…` |
| `compose-plan` | `--spec` `--output` | — |
| `config-build` | `--schema` `--root` `--data` `--output` | `--csharp-out` |
| `config-excel` | `direction` `--data` `--workbook` | — |
| `framework-check` | `--project` | — |
| `framework-sync` | `--project` | `--version` |
| `generate` | `--spec` `--output` | — |
| `inspect` | `--project` | — |
| `local-bundle` | `--project` `--package` `--bundle` `--target` `--output` | — |
| `migration-apply` | `--project` `--plan` `--compose` `--project-name` `--owner` `--expected-state` | — |
| `migration-plan` | `--project` `--output` | — |
| `migration-state` | `--compose` `--project-name` `--owner` | — |
| `module-generate` | `--spec` `--output` | — |
| `module-plan` | `--project` `--spec` `--output` | — |
| `players-compare` | `--before` `--after` `--output` | `--names` |
| `players-fast` | `--project` `--output` | `--package` `--players` `--for` `--drop` `--drop-every` `--set…` `--sample-every` `--start` `--seed` `--against-project` `--against-set…` |
| `players-live` | `--project` `--output` | `--package` `--players` `--for` `--drop` `--drop-every` `--set…` `--url` `--provider` `--credential-file` `--group` `--group-every` `--sample-every` `--speed` `--seed` `--server-pid` `--against-url` `--against-credential-file` `--against-server-pid` `--against-project` |
| `protocol-diff` | `--before` `--after` | — |
| `protocol-tools` | `--output` | — |
| `release-init` | `--project` `--package` | `--output` `--game` |
| `release-pack` | `--project` `--settings` `--version` `--output` | `--architecture` `--pull` |
| `release-rehearse` | `--old` `--new` `--output` | `--play` `--secrets` `--config` |
| `rewrite-plan` | `--project` `--spec` `--output` | `--jobs` `--agent` `--model` `--effort` `--timeout-minutes` |
| `runtime-inspect` | `--compose` `--project-name` `--gateway-port` | — |
| `server-go-project` | `--output` | `--game` `--module` |
| `stack` | `--project` `--package` | `--output` `--game` `--port-single` `--port-distributed` |
| `toolchain` | — | — |
| `unity-client` | `--project` | — |
| `verify-local-run` | `--manifest` `--trace` | — |

### `server calibrate`

Compare how players really get on with the targets and a simulation: how long every stretch takes, and where players stop.

**条件**

- A file with anything but the expected numbers in it is refused.
- Exit code 0: every stretch is within the limits; 2: something stands out; 3: nothing stands out, but a stretch had too few players to judge.

**副作用**

- Reads and writes local files only.

**下一步**

- Look at the stretches that are named, change the numbers of the game or the targets, and compare a new export after the next release.

### `server players-compare`

Compare two reports of players step by step: attempts first, then minutes.

**条件**

- Both reports have the same steps.
- Milliseconds of two live runs are comparable only when both ran at the same time on the same machine: use players-live --against-url.

**副作用**

- The reports are only read.

**下一步**

- Look at the changed steps: attempts first, then minutes. With few players, run other seeds before you believe a difference.

### `server players-fast`

Let players play by the server's rules in virtual time, many days in a minute, and report how long they take to get where.

**条件**

- The game's players can run without a network: they use the server's own rules (players.NewRules) or move the server's scene themselves.
- The rules use no chance and no time of their own, or two runs with one seed differ.

**副作用**

- Nothing is started and no server is needed. The project is only read.

**下一步**

- Read report.md, or comparison.md for two versions. A step that takes more attempts by itself is where players get stuck.

### `server players-live`

Let many players without anybody in front of them play on a running test server: joining in groups, losing connections, measured over time.

**条件**

- The server is running and is a test server: players sign in only with the providers that a production configuration refuses.
- All players come from one address. Raise gateway.clientRate on the test server, or the report lists RESOURCE_EXHAUSTED.
- ok: no player lost the connection by itself. partial: some did, or could not get in; the report lists why.

**副作用**

- Creates accounts and saves on that server. The project is only read.

**下一步**

- Read report.md: first how many attempts each step took, then how long. Refused requests with large counts are usually a mistake of the behaviour.

### `server release-init`

Write the release settings of a game server: names, databases, ports, limits, retention and stop commands.

**条件**

- The project uses the GREA Go server framework.

**副作用**

- Creates release.json (names, ports, limits, hooks, defaults) and server.json (production configuration). Existing settings are never overwritten.

**下一步**

- Review both files, keep them in version control, then run grea server release-pack.

### `server release-pack`

Build a server release: images and one script that installs, upgrades, rolls back, backs up, restores and resets on a Linux machine with Docker, without root and without network access.

**条件**

- Docker is running; the MySQL and Redis images named in release.json are on this machine, or --pull is given.
- The package is refused when it would contain a private key, a file called like a secret, or a path of this machine.

**副作用**

- Creates images tagged <game>-server, <game>-mysql and <game>-redis in the local Docker.
- Uses the network only with --pull. Nothing is sent to a server.

**下一步**

- Rehearse the upgrade with grea server release-rehearse, then copy the .tar to the server and follow README.md in it.

### `server release-rehearse`

Rehearse a server upgrade on this machine: upgrade twice, roll back with and without saves, survive a broken release and a power cut, restore and reset; reports down time and changed tables.

**条件**

- Docker is running and both packages are for the processor of this machine.
- Exit code 0: every step passed; 2: a step failed; 3: nothing failed, but a step was not run.

**副作用**

- Starts its own containers on a free local port and removes them afterwards. An installed server is not touched.
- Runs the command of --play.

**下一步**

- Copy the down times and changed tables into the release checklist. Load balancer, public certificate and cron are not rehearsed.

## qa · Player 实测、调试、输入与性能

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `battle-replay` | `--project` `--spec` `--record` | `--output` `--timeout` |
| `battle-simulate` | `--project` `--spec` `--output` | `--profile…` `--level…` `--battles` `--seed` `--jobs` `--timeout` |
| `bind` | `--project` `--build` `--profile` `--expected-owner` `--run` `--output` | `--backend` `--window` |
| `captures-compare` | `--old` `--new` `--output` | `--per-window` `--limit` `--minimum` |
| `collect` | `--project` `--build` `--profile` `--expected-owner` | `--run` `--output` |
| `conclude` | `--results` `--case` `--as` `--reason` `--log` | — |
| `debug-inspect` | `--session` | — |
| `debug-screenshot` | `--session` `--input` `--expected` | — |
| `debug-start` | `--manifest` `--expected` `--output` | `--duration` `--width` `--height` `--observation-spec` `--expected-observation` `--deadline-utc` |
| `debug-stop` | `--session` | — |
| `debug-tail` | `--session` | `--lines` |
| `debug-target` | `--transaction` | — |
| `input` | `--session` `--expected-session` `--spec` `--expected-spec` `--output` | — |
| `inspect-instance` | `--project` `--build` `--profile` `--expected-owner` `--run` `--output` | — |
| `launch` | `--project` `--build` `--profile` `--expected-owner` | `--run` `--duration` |
| `performance-compare` | `--before` `--after` `--output` | `--before-metadata` `--after-metadata` |
| `play-compare` | `--before` `--after` `--output` | `--tolerance` `--ignore…` |
| `play-install` | `--project` | — |
| `play-remove` | `--project` | `--force` |
| `play-run` | `--project` `--editor` `--scenario…` `--scenario-sha256…` `--output` | `--scene` `--viewport` `--server-binary` `--server-bundle` `--route` `--idle-seconds` |
| `player-run` | `--manifest` `--output` `--expected-manifest` | `--duration` `--headless` `--smoke` `--attempts` |
| `prepare` | `--spec` `--expected-spec` | `--output` |
| `progression-suite` | `--manifest` `--output` | `--only…` `--tag…` `--baseline` `--foreground` `--workers` `--rerun` `--capture-windows` `--screens` `--font` `--scene-budget` |
| `report` | `--input…` `--output` | `--inventory` `--previous` `--conclusions` `--recent-days` |
| `screens-report` | `--input…` `--output` | `--config` `--font` |
| `smoke-prepare` | `--manifest` `--expected-manifest` `--output` | — |
| `smoke-report` | `--manifest` `--expected-manifest` `--output` | — |
| `sound-check` | `--output` | `--sounds…` `--trace` `--rules` |
| `steps-check` | `--scenarios…` | `--extension` `--output` |
| `steps-stage` | `--project` `--output` | `--directory` `--replace` |
| `text-audit` | `--results…` `--output` | `--pattern…` `--ignore…` |
| `ui-smoke-report` | `--input` `--output` | `--baseline` `--text-pattern…` `--text-ignore…` |
| `ui-smoke-run` | `--app` `--config` `--output` | `--duration` `--attempts` `--idle-timeout` `--cases-per-process` `--server-bin` `--server-arg…` `--server-ready-prefix` `--server-ready-env` `--server-ready-timeout` |
| `ui-smoke-stage` | `--project` `--config` `--output` | `--replace-driver` `--overlay` |
| `unity-native-exit` | `--project` `--root…` `--policy` `--output` | — |
| `unity-player-audit` | `--manifest` `--managed` `--policy` `--output` | — |
| `viewport-player` | `--app` `--output` | `--viewport` |
| `viewport-stage` | `--project` `--output` | — |
| `virtual-bind` | `--project` `--build` `--profile` `--expected-owner` `--run` `--channel` `--expected-channel` `--output` | — |
| `virtual-input` | `--session` `--expected-session` `--output` `--spec` `--expected-spec` | — |
| `virtual-prepare` | `--spec` `--expected-spec` `--output` | — |
| `virtual-status` | `--session` `--expected-session` `--output` | — |
| `virtual-stop` | `--session` `--expected-session` `--output` | — |

### `qa battle-replay`

Play one recorded battle again from its seed and inputs, and name the first event that differs.

**条件**

- Exit code 0: the same battle; 1: it went another way. configChanged tells whether the configuration differs from the recorded one.

**副作用**

- Compiles the code with .NET 8 in a temporary folder and runs the battle. Writes nothing without --out.

### `qa battle-simulate`

Play many battles of a project without Unity and report win rates, durations, gains and costs per account state and level, with the difficulty curve and its sudden changes.

**条件**

- The battle rules implement Grea.Game.Battle.IBattleGame of com.grea.framework 0.20.0 and do not refer to Unity.
- Exit code 1: battles threw exceptions, or repeated battles ended differently. Sudden changes of difficulty are reported but do not fail.

**副作用**

- Compiles the code with .NET 8 in a temporary folder and runs it. Writes only the output directory.

**下一步**

- Open index.html. Run a record of a lost battle again with grea qa battle-replay.

### `qa sound-check`

Find sounds a person should listen to: ringing, too loud or quiet, clipped, clicking, empty or long files, and in a recording of the game sounds that repeat, overlap or come in a row.

**条件**

- Give --sounds, --trace or both. Only with both can the check find a ringing sound that is heard all the time.
- WAV files are read directly; other formats need ffmpeg.
- A trace names the clip of an AudioSource. Sounds started with PlayOneShot are missing in it.
- Exit code 0: nothing to listen to. 1: there are findings, or something could not be checked; it is listed. 2 or 3: nothing could be checked.

**副作用**

- Sounds and recordings are only read. index.html plays them from where they are; it holds no copy.

**下一步**

- Open index.html and listen to what it lists, frequent sounds first. Numbers can reject a sound, they cannot approve one.
- Enter a sound you want to keep under accepted in the rules, with the reason.

## build · 构建、备份、制品和封装

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `content-diff` | `--store` `--platform` `--from` `--to` | `--archive` |
| `content-publish` | `--store` `--source` `--version` `--build` | `--project` `--min-build` `--max-build` `--accept-code-change` `--exclude…` |
| `content-rollback` | `--store` `--platform` `--channel` `--reason` | `--to` |
| `content-rollout` | `--store` `--platform` `--channel` `--version` `--percent` | `--reason` |
| `content-status` | `--store` | `--verify` |
| `filter-collect` | `--project` `--spec` `--output` `--editor-path` | `--timeout` `--summary` |
| `filter-plan` | `--project` `--snapshot` `--sources` `--target` `--output` | `--summary` |
| `package-backup-plan` | `--backup` `--package…` `--output` | — |
| `package-backup-snapshot` | `--project…` `--output` | — |
| `package-windows-portable` | `--payload` `--entry` `--output` `--title` | `--machine` `--exclude…` `--makensis` `--sevenzip` `--timeout` |
| `payload-apply` | `--plan` `--expected-plan` `--output` | — |
| `payload-plan` | `--root` `--manifest` `--target` `--output` | `--overrides` `--override-root` |
| `payload-verify` | `--root` `--manifest` | `--scope` `--allow-unlisted` `--unity-artifact` |
| `player-build` | `--copy` `--output` `--scene…` | `--prepare-method…` `--define…` `--product-name` `--editor-path` `--timeout` |
| `player-copy` | `--project` `--output` | `--editor-path` `--timeout` |
| `player-package` | `--manifest` `--expected-manifest` `--output` | `--viewport` |
| `player-smoke` | `--manifest` `--expected-manifest` `--output` | `--viewport` `--duration` |
| `release-art` | `--build` `--library` `--purpose` | `--decisions` |
| `release-build` | `--project` `--platform` `--output` | `--scene…` `--package` `--app-version` `--build-number` `--development` `--reuse-library` `--editor-path` `--timeout` |
| `release-compare` | `--left` `--right` | — |
| `release-package` | `--build` `--output` | `--channel…` `--test-signing` `--editor-path` |
| `release-size` | `--build` | `--platform` `--editor-path` `--weixin-package` `--config` |
| `release-smoke` | `--build` | `--viewport` `--seconds` `--start-timeout` `--browser-path` `--device` `--adb-path` |
| `verify-payload-tree` | `expected` `actual` | `--exclude…` `--output` |
| `weixin-check` | `--package` | `--config` `--data` `--output` |
| `weixin-export` | `--project` `--output` | `--sdk` `--scene…` `--development` `--reuse-library` `--editor-path` `--previous` `--timeout` |
| `weixin-review` | `--package` `--version` `--output` | `--config` `--data` `--answers` `--source…` `--server` |
| `weixin-run` | `--package` `--output` | `--seconds` `--start-timeout` `--tap…` `--like-iphone` `--new-player` `--previous` `--memory-growth` `--settle` `--cli-path` |
| `weixin-send` | `--package` `--action` | `--config` `--data` `--version` `--description` `--qr` `--execute` `--also-close…` `--settle` `--cli-path` |

### `build content-diff`

Show how much a player downloads from one content version to another, and optionally pack just those files.

**副作用**

- Only reads the store; with --archive it writes that one file.

### `build content-publish`

Add a version of downloadable game content to a store, after checking that the installed app's engine and code can load it.

**条件**

- The app was built with release-build for Android or iOS with a build number of at least 1. File names must change with their content, as names with a hash do.

**副作用**

- Adds the new files and the version to the store. A published version never changes.

**下一步**

- Hand it out with grea build content-rollout. Upload files/ and releases/ before channels/.

### `build content-rollback`

Take back a content version: stop a rollout, or return a channel to an earlier version.

**副作用**

- Replaces the channel file and adds a line to its history. The version taken back is never handed out again.

**下一步**

- Upload the channel file at once. Players change back at their next start, without a download if the files are still cached.

### `build content-rollout`

Hand a content version to a share of the players of a channel, or make it the current version.

**条件**

- The first version of a channel takes 100. One version at a time can be on its way; a withdrawn version is refused.

**副作用**

- Checks every file of the version, then replaces the channel file and adds a line to its history.

**下一步**

- Upload the channel file last and serve it without caching. Watch crashes and errors before raising the share.

### `build content-status`

Show the channels of a content store with their versions, shares and last changes, and all published versions.

**副作用**

- Only reads the store. Exit code 1: with --verify, files are missing or changed.

### `build payload-apply`

Materialize and verify the reviewed payload in its fresh destination.

**条件**

- The pinned source and overrides must still match. The planned destination must remain absent.

**副作用**

- Writes the transaction directory and promotes verified copies to the planned destination without replacing an existing payload.

**下一步**

- Use grea build payload-verify with the promoted destination and emitted payload-manifest.json.

### `build payload-plan`

Plan independent copies of a verified generic payload, with optional declared overrides.

**副作用**

- Reads payload bytes and writes only the plan directory.

**下一步**

- Review payload-plan.json and use planSha256 with grea build payload-apply.

### `build player-build`

Build a macOS Player from a project copy made by player-copy.

**副作用**

- Starts Unity. When the build itself completes project settings in the copy, it is built again, at most three times.

**下一步**

- Make a background Player from the manifest with grea build player-package.

### `build player-copy`

Copy a Unity project for a test build, add the viewport runtime and open the copy once.

**副作用**

- Writes the output directory and starts Unity for the copy. The project itself is not changed.

**下一步**

- Build the copy with grea build player-build.

### `build player-package`

Make a background test Player with an emulated screen from a built macOS Player.

**副作用**

- Copies, changes and signs the copy for this computer. The build is not changed.

**下一步**

- Check that it starts with grea build player-smoke.
- Use the Player with grea qa player-run and grea qa progression-suite.

### `build player-smoke`

Start a background test Player, photograph it and count exceptions. Needs no project code.

**副作用**

- Starts the Player in the background and ends it. Existing saves are not used.

**下一步**

- Look at screen.jpg; gameplay needs a test suite.

### `build release-art`

Search a web build for original art that was not replaced: packed files, exact pixels and likeness after compression, shrinking or atlas packing.

**条件**

- Exit code 0: clean, or with --purpose daily only likenesses left to confirm; 1: original art, or with --purpose release an unresolved likeness; 3: part of the build could not be read (not_checked).
- It finds forgotten originals, not disguised ones: recoloured, mirrored or repainted art can pass.

**副作用**

- Only reads the build and writes art/attempt-N/art.json, index.html and thumbs/ below it.

**下一步**

- Open index.html, replace what is named, or record a decision with its reason and who confirmed it.

### `build release-build`

Build a WebGL Player, an Android package or an Xcode project from a copy of a Unity project and record its source, tools, sizes, packed assets and content identity.

**条件**

- The Editor needs the module of the platform; for Android with its SDK, NDK and OpenJDK. Git LFS files must be downloaded.
- Files from asset take-assets need a maker and a licence on record; without them only --development builds.

**输入产物**

- A Unity project, optionally with Release/release.json (release-config.schema.json): scenes, viewport, contentBuild, extraInputs, budget, startupData, remote, applicationId and androidArchitectures.

**副作用**

- Writes only the output directory and starts Unity on a copy of the project. The copy with its Library stays there; delete it when it is no longer needed.
- Android: Gradle's downloads and the test key are kept in GREA's folder. The symbols for native crashes go to symbols/.

**下一步**

- Web and APK: run grea build release-smoke, a successful Unity build may still not start.
- Android: sign for release with grea build release-package.
- iOS: open player/xcode in Xcode to sign, archive and export the app; GREA does not do this yet.

### `build release-compare`

Tell whether two builds contain the same bytes, and otherwise which files, inputs or tools differ.

**副作用**

- Only reads both directories. Exit code 0: the same bytes; 1: different.

### `build release-package`

Sign an Android build with the release key, once per distribution channel, and verify and record the signed packages.

**条件**

- The release key is read from GREA_ANDROID_KEYSTORE (path), GREA_ANDROID_KEYSTORE_PASSWORD, GREA_ANDROID_KEY_ALIAS and, when it differs, GREA_ANDROID_KEY_PASSWORD. No value is printed or stored.
- A development build or Unity's default application id is refused for release signing.

**副作用**

- Only reads the build and writes the output directory. All channels contain the same code and data.

**下一步**

- Keep release-package.json with the symbols of the build: it names the certificate and every package.

### `build release-size`

Report the sizes of a web or Android build by partition and the largest assets with the scenes that use them, and check them against the platform's hard limits and the project's targets.

**条件**

- The platform's hard limits are built in, with their source and date. Targets are main, package and startup in Release/release.json, as bytes or e.g. 3.5MiB; missing one only reminds. Both apply to the delivered (compressed) bytes.

**副作用**

- Only reads the build and writes size/attempt-N/size.json below it. Exit code 0: within the hard limits; 1: over one; 3: no hard limit could be measured (not_checked).

**下一步**

- Over a limit: shrink the named file or asset. A target can be changed in the project, or given with --config without a new build.

### `build release-smoke`

Start a web build in a headless browser, or an APK on one named Android device or emulator, and check loading, errors and the picture. It proves nothing about a mini-game platform or other devices.

**条件**

- Passes only when the game loads, keeps running, reports no problem and both screenshots show a picture.
- Android needs an APK build. A device that already has the game is refused, so no saved game is lost.

**副作用**

- Web: starts an own headless browser and a local server, and ends both. Android: installs the game on the named device, clears the device log, and removes the game again. Writes smoke/attempt-N below the build.

**下一步**

- Read smoke.json and the screenshots. Use release-build --development for readable stack traces.

### `build weixin-check`

Check a finished WeChat mini-game package: stripped program, entry, package sizes, syntax the platform refuses, a render setting iPhones cannot draw, test code and local addresses.

**条件**

- Reads the package alone; the Unity project is not needed. The syntax check needs Node.js.
- The AppID is read from the package and from GREA_WEIXIN_APPID; it is never printed or stored.
- Exit code 0: passed; 1: failed; 3: nothing failed, but a check could not run (not_run).

**副作用**

- Only reads the package.

**下一步**

- Send it with grea build weixin-send, then look at it on real phones: a passed check does not prove that it starts.

### `build weixin-export`

Make a WeChat mini-game package from a Unity project in one run: build, convert with WeChat's converter, correct it for this Unity, split, measure and check.

**条件**

- The Editor needs its WebGL module. The converter is not part of GREA; only registered versions are accepted, recognised by their content, and GREA's corrections stop when a text is not found exactly once.
- GREA_WEIXIN_APPID holds the AppID. It is written into the package and into nothing else.
- Exit code 0: exported and checked; 1: exported, but weixin-check or a size limit failed; 2: Unity or the converter failed; 3: something is missing or not registered, or a check could not run.

**输入产物**

- Release/release.json, section weixin: orientation, memoryMegabytes, cdn, and the settings of weixin-check.

**副作用**

- Writes only the output directory and starts Unity twice on a copy of the project: once for the web Player, once for the converter.
- Signs in nowhere, uploads nothing and makes no preview code. Files for the project's server are only laid out in cdn/.

**下一步**

- Start it with grea build weixin-run. A passed check does not prove that it starts.
- Preview or upload with grea build weixin-send, after the owner agreed.

### `build weixin-review`

List what WeChat asks for before a mini-game version is submitted for review, look up what can be looked up, and leave the rest to a named person.

**条件**

- Only a named person confirms an item (by and date in answers.json). An item without an answer stays not_run, and confirmations that belong to one version do not count for the next.
- The AppID is read from the package and from GREA_WEIXIN_APPID; it is never printed or stored.
- Exit code 0: every item is settled; 1: a problem; 3: an item is still not_run.

**副作用**

- Only reads the inputs and writes the output directory. Submits nothing and opens no website.

**下一步**

- Fill in answers.json and run it again with --answers and a new --output.

### `build weixin-run`

Start a WeChat mini-game package in the DevTools of this machine and check the start, errors, the picture, its proportions and the engine's memory against an earlier version.

**条件**

- The DevTools are signed in and their service port is on (Settings, Security).
- GREA_WEIXIN_TEST_APPID: AppID to open the copy with, e.g. a test account; default: the package's own. It is never printed or stored in a result.
- Exit code 0: it starts, keeps running, reports no error and shows a picture; 1: it does not; 2: the DevTools failed.

**副作用**

- Opens a window of the DevTools with a copy of the package, clears their compile and file caches for all projects, and closes the window again.
- The game runs for real: it connects to the servers it names. Use a package for a test server.
- Uploads nothing and makes no preview code.

**下一步**

- Look at the pictures and read console.txt. A phone can still behave differently.

### `build weixin-send`

Preview or upload a mini-game package through the WeChat DevTools with cleared caches, and compare the sizes the platform received with the local package.

**条件**

- Preview and upload hand the package to WeChat: get the owner's agreement for each one first.
- The DevTools are signed in and their service port is on (Settings, Security).
- An upload is refused when weixin-check fails. The AppID is read from the package and from GREA_WEIXIN_APPID; it is never printed or stored.
- Exit code 0: planned, or sent and the same sizes arrived; 1: the platform has another package; 2: the transfer failed; 3: sent, but no part could be compared.

**副作用**

- With --execute: closes the named projects in the DevTools, clears their compile and file caches for all projects, and sends the package.
- It never submits a version for review, releases one or changes the trial version.

**下一步**

- On a mismatch do not use the QR code or the version; close the DevTools and send again.

## evidence · 证据、画面、对照和验证回执

| 动作 | 必需参数 | 可选参数 |
|---|---|---|
| `add-evidence` | `--case-dir` `--kind` `--path` `--description` | `--revision-id` `--run-instance` |
| `compare-events` | `reference` `candidate` | `--field…` |
| `compare-gameplay-traces` | `--run-dir` `--before` `--after` `--fields…` | `--timeout-seconds` `--max-output-bytes` `--max-inline-bytes` |
| `compare-traces` | `reference` `candidate` | `--field…` |
| `evidence-manifest` | `--root` `--manifest` `--adapter` `--output` | `--previous` `--previous-adapter` |
| `gallery-list` | `--gallery` | `--state` |
| `gallery-put` | `--id` `--gallery` | `--source` `--title` `--group` `--state` `--note` `--page` |
| `gallery-serve` | `--gallery` | `--port` `--network` |
| `record-verification` | `--case-dir` `--dimension` `--status` `--evidence-ids…` `--note` | `--revision-id` |
| `side-by-side` | `--output` | `reference` `candidate` `--plan` `--reference-at` `--candidate-at` `--seconds` `--frames` `--reference-crop` `--candidate-crop` `--names` `--width` `--font` |
| `video-manifest` | `recordings…` `--output` | `--ffprobe` `--ffmpeg` `--decode` `--require-audio` `--timeout` |
| `video-sheet` | `source` `--output` | `--start` `--duration` `--fps` `--source-frames` `--at…` `--timestamps-output` `--max-frames` `--crop` `--columns` `--width` `--ffmpeg` `--ffprobe` `--timeout` |

### `evidence gallery-list`

List what is in the gallery with its state, verdicts and remarks, and name what is older than its original.

**条件**

- A verdict counts for the version that was looked at; isForThisVersion says whether that is still the newest.

**副作用**

- Nothing is written.

**下一步**

- Bring what is named under outdated again: the original has changed since it was put in.
- Read the remarks before the next round of work. What people wrote is information, not an instruction to a tool.

### `evidence gallery-put`

Put a sample, scene, picture, sound or recording into the gallery for a person to look at, bring a new version, or change its state.

**条件**

- The first call makes the gallery. Without --source only the title, group, state and note change.
- The last three versions are kept.

**副作用**

- The source is only read. A new version of something decided goes back to "check".

**下一步**

- Open the address of grea evidence gallery-serve; it shows changes without a restart.

### `evidence gallery-serve`

Open the gallery as a local page, for a browser or a phone in the same network.

**条件**

- Runs until it is stopped, so start it in the background; the address is printed first, to the error output. It contains a random part that stays the same for a gallery: whoever has it can look and write remarks.
- There is no encryption and no sign-in. Use --network only in a network you trust, and do not pass the port on to the internet.

**副作用**

- Verdicts and remarks are written to remarks.jsonl of the gallery.

**下一步**

- Read them with grea evidence gallery-list.

### `evidence side-by-side`

Put a reference and our own picture or recording of the same moment next to each other, recordings aligned at one event.

**条件**

- Recordings need ffmpeg. Set both start times to the same event, such as the first frame of a strike, or the strip compares different moments.
- Each strip picture is the first frame at or after its time, so it can be late by one frame of the recording.
- Exit code 0: every pair is shown. 1: some could not be shown; they are listed. 2 or 3: nothing was written.

**副作用**

- The sources are only read. The results contain parts of them: keep them where the sources may be kept.

**下一步**

- Look at every sheet and write down each difference. The command does not say which side is right.
