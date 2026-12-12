# WASM 全范围候选与全量编译

> **用途**：说明 WASM 全范围候选先行、声明闭包与整体编译、从可搬迁输入重放全量编译，以及把恢复的脚本装回原 Unity 场景。  
> **何时阅读**：生成全范围候选或重放全量编译前。  
> **所属技能**：`grea-recover`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 全范围候选先行，再按功能修复

方法达到万级时，先使用 `grea code export-candidate-corpus --manifest REQUEST --expected-manifest SHA256 --output CORPUS` 导出一次完整候选集，再按启动、资源、UI、战斗、协议等功能模块闭合依赖和验证。该命令不修改正式工程，不运行原始 WASM，也不增加正式采用数。不得把候选文本、原空操作、声明恢复或第三方接入混算为非空游戏业务恢复。

候选缺口的分族、工作包、审阅回写与固定重放见[WASM 方法缺口与审阅回写](WASM方法缺口与审阅回写.md)。

请求为 `schemaVersion: 1`，包含 `sourceRequest: {path, sha256}`（既有原宿主/方法请求，固定 metadata、dump、segments 和来源 ABI）、`scope: {assemblies, exclusions: {path, sha256}, standardProviders?: {path, sha256}, moduleRules}`。排除资料必须提供 `excludedTypes` 数组，每项保留原 `typeIndex`、完整 `type` 与 `disposition: "archive-only"`；可以明确提供空数组。模块规则按顺序匹配 `assembly` 或 `typePrefix`，输出 `module` 与 `category`；类别仅允许 `game-business`、`third-party-provider`、`platform-basic`、`generated-protocol`。未选程序集作为 `external-provider` 建账，不重新生成系统/引擎库。`standardProviders` 指向逐类型 `{typeIndex, type, provider}` 清单；核对原身份后仅列提供者，不输出代码或原声明副本。`third-party-provider` 规则同样不生成代码。已排除小游戏仅保留索引，不在新导出目录复制其资料。排除优先于模块规则，嵌套类型与外层宿主共同分批，超预算家族保留原声明和缺口。

输出 `Candidates/程序集/命名空间/类型.cs`、`OriginalDeclarations/`、逐方法 `methods.jsonl`、逐宿主 `owners.jsonl`、模块汇总 `corpus.json`、批次回执与 `progress.json`。生成失败不以空实现替代；已匹配但不能渲染宿主的方法与完整候选分别报告。每份候选仍需原程序集编译、功能行为验证和采用回执。第三方优先核版本/许可并接入源码或包，仅对已确认游戏改动做差异修复；共享数值函数的自动绑定只允许原函数、签名、ABI 完全一致且无内存/调用副作用，并保留全部别名证据。

准备固定重放时，导出请求从编译配置取得 `compilationReferences`（`references`）和 `compilationDeclarations`，后者的 `assemblies` 和 `references` 分别对应 `declarationAssemblies` 和 `declarationReferences`。独立导出也可提供这两项。所有 DLL 使用 `{path, sha256}` 固定，路径相对导出请求。`compilationDeclarations` 须与 `compilationReferences` 一起提供，声明引用列表可为空。

恢复器用 Roslyn 按完整元数据名读取固定 DLL，并核对类型种类、成员签名和委托的 `Invoke`。派生调用通过 `this`、`base` 或符合 C# 访问规则的接收者访问受保护成员时，可使用对应签名。编译引用缺少类型时，来源程序集和完整类型名均匹配的固定声明可以作为闭包签名证据。声明闭包仍须编译验证。`methods.jsonl` 中的 `provider_surface_*` 原因可定位具体类型和成员。补齐提供方后重新固定输入并导出。

逐方法状态 `runtime_delegate` 表示 C# 的 `delegate` 声明提供了对应构造或调用。该状态要求源元数据标记为托管运行时实现，构造函数绑定目标与方法，函数表中的适配器符合原 ABI，`Invoke` 按声明次序传递全部参数。宿主候选回执的 `runtimeDelegateMethods` 保留两个方法各自的原函数槽、原字节摘要及委托字段偏移。统计时单列这类方法；目标 Player 中的实际绑定、多播调用及移除行为须由消费工程验证。

全量范围必须复查来源全部程序集。`external-provider` 只表示该请求未选择此程序集，不证明它是标准库；不得仅凭 `Unity`、`Zip`、`SDK` 等名称排除游戏自有代码。标准库本体不作为游戏恢复项，自有包装、资源适配和业务扩展仍纳入；来源不明的依赖单列待核身份。生成期间发现范围遗漏时，可固定新请求在独立目录补导出；汇总按原 metadata 类型与方法 ID 去重，保留各次请求、生成器和回执，不把两份全源索引相加。

功能修复或失败批次补跑可在 `scope` 中提供 `typeIndices`（1–32768 个不重复原始类型 ID），必须属于已选游戏范围；被排除小游戏、标准提供者和未选程序集不能通过此参数重新进入。未选游戏类型记为 `outside-selection`，保留索引而不复制代码。选择嵌套类型时同时纳入其外层宿主，缺失父宿主仍明确列缺口。该选择写入请求哈希；修复生成器后使用新目录，按源 ID 替换旧失败项，不覆写原失败回执。

中断后用相同请求和输出目录增加 `--resume`。请求、来源、生成器身份或已完成批次产物改变时拒绝续跑；修改生成器应新建候选目录。没有退出回执的半成品不计完成，也不覆盖删除；后续尝试写入新的 attempt 目录。批次与模块索引负责定位问题，不是验收证明。

从原始入口验证行为时，用原包场景顺序构建独立 Player，在加载首场景前订阅 Unity 的场景加载和异常事件。记录冷启动时的场景路径、帧号、第一个异常的完整调用栈以及最后到达的场景。用原方法索引回查生成报告。对于有原始 P/Invoke 标记且包装函数可解码的方法，`blockedMethods[].externalCalls` 给出原始函数表槽、包装函数和直接引用的 WASM 导入。每条导入附模块、符号、函数索引与签名。宿主实现和回调时序须另外核对原包的 JavaScript 或原生提供者。使用目标平台适配时须保留原候选的运行回执，并针对适配后的构建重新冷启动。

启动方法中，直接实例调用的接收者若被优化为常量零，恢复器核对所属类型和被调函数对接收者的使用，再生成 C# 调用。遇到同名派生方法时，经绑定的直接基类调用使用 `base`。构造器支持将交错写入的常量重组为完整值类型字段，或以原始静态字段的长度、摘要和元素宽度重建 `RuntimeHelpers.InitializeArray` 的数组。可辨认的基类静态初始化调用保留在实例基类构造之前。遇到缺少组件、重叠写入或身份不明的调用时，报告保留相应缺口。

对象IR失败且诊断根因不超过3个的方法生成部分方法体：其余指令照常还原，每条未还原指令写为 `Grea.Recovery.GreaGap.Unrecovered(n, "root: …"/"cascade: …")`，不可还原的值写为 `GreaGap.I32/I64/F32/F64(n)`，返回或跳转处写为 `throw new Grea.Recovery.GreaGapException(n, …)`；所有成员均抛出，部分方法体永不越过缺口执行。此类方法状态为 `partial_body`，仍属阻塞（不计入 `matched_nonempty`，不可采用），部分方法体随失败记录的 `partialBody` 保存，所有者候选以其代替抛出存根；导出含部分方法体时在 `Candidates/GreaRuntime/GreaGap.cs` 附带支持源码。

全量导出的 `corpus.json.runtimeSupport` 列出完整或部分方法体依赖的辅助源码及哈希（如 `GreaGap.cs`、`GreaWasmFloat32.cs`），文件位于 `Candidates/GreaRuntime/`，需与调用者处于同一编译程序集；辅助源码也纳入生成器续跑身份。辅助文件不增加原方法恢复数量。

原编译器内联一个可访问的调用者后，方法体会直接调用 C# 不可访问（`private`／`internal`）的静态方法，例如内联公开包装方法后剩下的引擎私有实现。这类方法不属于目标版本的稳定接口（同名私有方法的签名可随引擎版本变化），不通过反射调用。函数唯一登记到该方法时，对象 IR 在同一声明类型中寻找可访问、非泛型、签名逐一相同的静态方法，并逐字节符号执行其函数体：每个按值参数（指针传递的值类型按其完整大小）原样交给唯一的一次调用，该调用经直接函数或常量表槽唯一到达被隐藏的方法，结果原样写回调用者缓冲区或返回，没有分支、其他全局或内存写入，私有栈帧已释放。证明成立时调用改写为这个可访问的转发方法，证据记 `forwardedHiddenMethod`（被隐藏方法的索引、槽与函数身份，以及全部通过证明的转发方法）；多个转发方法都成立时取元数据索引最小者。没有这样的转发方法、参数含 `ref`／`out`、值类型超过64字节或转发方法带类初始化检查时，仍按 `callee not accessible from owner` 拒绝。转发方法在目标版本是否可用由回放编译判定。

内联也会让方法体直接调用一个运行时原生函数，而它没有登记到任何方法：`InternalCall` 声明的桩只是经常量表槽调用这个原生实现并丢掉末位 `MethodInfo`。对象 IR 把这类直接调用绑定回登记到该桩的那个 `InternalCall` 声明（证据 `internalCallForwarder`，含表槽、表类型、原生函数签名与身份）。桩的函数可以同时登记给一个正文恰好是同一次调用、被优化器合并的托管方法，此时仍以唯一的 `InternalCall` 声明为身份；无参桩同样适用，前提是它的全部正文就是这一次间接调用。两个 `InternalCall` 声明解析到同一原生函数、表或 ABI 不一致时拒绝。

泛型类的实例方法经引用共享体恢复时，自动属性的后备字段（声明为 `<Name>k__BackingField`）按宿主类型声明它的名字 `recoveredBacking_Name` 读写，模板布局同样接受这种字段名。直接继承 `System.Object` 的泛型类，其无参构造函数走同一条路径：基类调用是普通的 `Object` 构造函数，优化器可能已把这个空调用删掉，所以允许零次或一次基类调用，不记 `baseConstructor`；基类是封闭泛型类时仍要求恰好一次与声明一致的基类构造调用。

泛型类的实例方法把本类的方法注册成回调时（`Events.AddListener(key, new Action(this.OnChanged))`、`SetCallback(new Action<T>(this.OnCreated))`），委托目标取自声明类 RGCTX 的方法槽，读出后不调用，只作为值传给委托构造函数。恢复器在该槽不是类型时再按方法解析：MethodSpec 必须是本类自己的非静态、非虚、非泛型方法，类实参恰为本类的类型形参且顺序一致；在开放类内部，这个方法组就是 `this.M`。经 RGCTX 调用的泛型委托构造函数按委托的唯一运行时形状绑定：委托类型公开、非嵌套，只声明一个 `.ctor(object, IntPtr)`，间接调用签名为四个 `i32` 且无返回值，分配与构造的类实参一致。证明记录为 `shared-instance-context-method-value`，构造函数证据带 `delegate: true`。此类正文常丢弃一个调用的返回值，或只把类上下文当值读取而没有间接调用和字段写入；原有筛选拒绝后才对这两种情形重试一次，重试中的任何拒绝都保持原结论。静态方法、虚方法和其他类的方法作委托目标时仍不恢复。

泛型类的实例方法读写另一个类的非公开字段时（内联进来的无参方法，例如 `Queue.Instance.MarkDirty()` 只剩一次字段写入），共享体首次降级以"字段偏移未证明"被拒后，再经该字段所属类型上生成的 `GreaInstanceField<字段序号>` 引用属性降级一次，条件与非泛型宿主相同：同程序集、字段声明类型非泛型非嵌套、偏移唯一对应一个字段。只有重试后的正文确实登记了 `requiredFieldAccessors` 才采用，否则保持首次拒绝。

导出后用 `grea code audit-candidate-corpus --manifest REQUEST --expected-manifest SHA256 --output AUDIT` 审计候选集。请求为 `schemaVersion: 1`，包含 `corpusRoot`（候选根目录，相对请求文件），`owners`、`methods`（即导出的 `owners.jsonl`、`methods.jsonl`，各为 `{path, sha256}`），以及可选的 `references`（最多 1024 个 `{path, sha256}` 引用程序集）、`supportSources`（最多 1024 个 `{path, sha256}` 辅助 C# 源码）及下述 `assemblyGraph`。这些路径相对请求文件；`supportSources` 必须位于候选根内，不能与所有者文件或彼此重复。可从导出记录的 `runtimeSupport` 选择精确文件生成审计请求，工具不自动扫描补入未固定的源码。其他键一律拒绝。

工具会核对：
- 每份候选文件的哈希，以及源类型 ID、方法 ID 不重复；
- 候选路径必须位于 `corpusRoot` 内；
- 输出目录必须是新目录。

审计会用本机 Roslyn 解析全部候选，报告语法错误文件、类型种类和根类型数量。提供 `references` 时，默认把候选合成一个整体编译；也可提供下述 `assemblyGraph` 分程序集编译。两者均不提供则 `semanticCompilation: "not_run"`。

可选 `assemblyGraph:[{name,projectReferences:[]}]` 明确1–128个不同的原程序集及编译依赖。每个有候选的 owner 必须包含对应 assembly，同一文件不能跨程序集；缺节点、重复、自依赖及环均拒绝。此时 supportSources 可额外指定 `assemblies:[名称]`，未指定时作为各程序集的共同辅助源码；不允许未知、重复或空成员集合。按依赖图分别编译，保留同名类型的原程序集身份，并在无诊断时实际向内存发射程序集，返回 `semanticCompilation:"original_assemblies"`、逐程序集 errorCount、compilation 与 emittedSha256。依赖合同和兼容辅助源码仍单列，不计恢复数量；图中因原跨程序集内联而增加的依赖须显式固定。该模式不运行程序集、不写入游戏工程、不等于 Player 验收。

输出 `audit.json`、`syntax.json`、`toolchain.json` 和 `gap-groups.json`：
- 状态统计分全部方法和已有候选宿主两组。
- `files` 为实际检查的全部文件数，`candidateFiles` 与 `supportFiles` 分开统计；辅助源码不改变源类型/方法分母。
- 恢复率以非抽象方法为分母，分母为 0 时恢复率为 `null`。
- `gap-groups.json` 中，`primary` 按主失败原因排序（优先 `typed-object-ir`）；方法索引里失败原因为空时，回读批次报告的前置门原因。`allAttempts` 列出全部尝试原因。

审计不修改工程，不运行 WASM，也不计入采用。语法或整体编译通过都不证明行为等价、依赖可用或原程序集能编译。

### 候选集的声明闭包与整体编译

候选集只包含选定范围内的宿主。范围外被引用的类型（已排除的玩法、随游戏程序集编入的第三方库、平台 SDK）没有候选源码，整套候选因此无法作为 Unity 脚本编译。`grea code close-candidate-corpus --manifest REQUEST --expected-manifest SHA256 --output CLOSURE` 按原程序集分别编译候选，把缺失类型从固定的声明程序集生成为“仅声明”的 C#：签名与声明程序集一致，所有方法体抛出 `NotSupportedException`。它不恢复、不执行任何方法体，也不采用到工程。

```json
{
  "schemaVersion": 1,
  "assemblies": [{"name": "原程序集名", "roots": ["Candidates/原程序集名"]}],
  "sharedSourceRoots": ["Candidates/GreaRuntime"],
  "references": [{"path": "目标引用程序集.dll", "sha256": "..."}],
  "declarationAssemblies": [{"path": "声明程序集.dll", "sha256": "..."}],
  "declarationReferences": [{"path": "声明程序集自身依赖.dll", "sha256": "..."}]
}
```

- `assemblies`（1–64 个）按原程序集给出候选根目录或文件。程序集名须可用作单个跨平台文件名，且在忽略大小写和 Unicode 规范化后唯一。每个源文件只登记一次，`sharedSourceRoots` 中的源码从同一份快照编入各候选程序集。
- `references` 是目标 Unity 的引擎、框架与真实提供方程序集；由真实包或插件提供的程序集放这里，不放入声明程序集。两者同名时拒绝。
- `declarationAssemblies` 是可以从中生成声明的程序集（例如 IL2CPP 元数据导出的声明程序集中、未由目标引用提供的那部分）；`declarationReferences` 只用于解析这些程序集自身的依赖。全部按 SHA-256 固定。
- 可选 `defines`（最多 64 个）与 `maxIterations`（1–64，默认 16）；`--timeout-seconds` 为工具预算（60–21600，默认 3600）。

工具循环执行“编译→解析缺失名称→生成声明”直到不再产生新声明：缺失类型按所在声明程序集归位，候选集已拥有的类型不重复声明；同名类型优先取引用方自身或其可引用的程序集。声明程序集只记录签名层面的程序集依赖，方法体实际用到的其他程序集记为 `referencesObservedInBodies` 并加入编译引用，成环的引用不添加。输出：

- `DeclarationClosure/<程序集>/<类型>.cs`：生成的声明；整个程序集都没有候选源码的提供方列在 `closureOnlyAssemblies`，要运行其成员须改用真实提供方。
- `AssemblyDefinitions/<程序集>.asmdef`：与诊断编译一致的程序集引用（含实际绑定到的包程序集），供 Unity 工程按原程序集划分脚本。名为 `Assembly-CSharp` 等 Unity 预定义程序集的不生成定义（其源码直接放在 `Assets` 下，回执列出 `requiredReferences`），它们直接引用的定义标为 `autoReferenced`。
- `closure-report.json` 的 `sourceHashes` 记录 Roslyn 实际解析的每个输入文件的 SHA-256。生成 `closure.json` 前逐项复核，文件发生变化时终止。回执汇总这些指纹、工具身份、逐轮错误数及剩余诊断。

把结果放进 Unity 工程时注意三点，均来自实际导入：目录名不能以 `.framework`、`.bundle` 等 Unity 视作原生插件包的后缀结尾（生成的声明目录已把程序集名中的点换成下划线，程序集名本身不变）；`unsafeCode` 为真的程序集需要允许 unsafe 代码（预定义程序集见 `allowUnsafeCodeRequired`）；`deepNesting` 列出花括号嵌套超过 128 层的方法体所在文件，Unity 的编译器栈较小，可能对它们报 CS8078，需要提高编译线程栈（例如启动 Editor 前设置 `DOTNET_DefaultStackSize`）或用当前生成器重新导出：方法体恢复在分支嵌套达到 48 层时把较深的一支平铺到外层语句序列，由另一支用唯一标签跳过，语句、顺序和合并的局部量不变，早先导出的候选不会自动获得这一形态。

### 从可搬迁的原始输入重放全量编译

先为上文的全量导出请求和编译输入编写配方。下例中每个 `sha256` 均填写对应文件的完整 SHA-256。`assemblyGraph` 列出所有待产出的程序集，包括仅提供声明的节点，每条 `projectReferences` 都是直接编译依赖。

```json
{
  "schemaVersion": 1,
  "exportRequest": {"path": "export-request.json", "sha256": "..."},
  "compilation": {
    "assemblyGraph": [{"name": "Game", "projectReferences": ["Core"]}, {"name": "Core", "projectReferences": []}],
    "references": [{"path": "target/Engine.dll", "sha256": "..."}],
    "declarationAssemblies": [{"path": "original/Core.dll", "sha256": "..."}],
    "declarationReferences": [{"path": "original/mscorlib.dll", "sha256": "..."}],
    "supportSources": [{"assembly": "Game", "path": "support/Bridge.cs", "sha256": "..."}]
  }
}
```

已有全量候选时，可在配方顶层加入 `"runtimeSelection":{"corpus":{"path":"full/Corpus/corpus.json","sha256":"..."},"rootMethods":[42],"callDepth":3}`。导出范围需要显式列出基线 `typeIndices` 和允许提供源码的程序集。工具核对原始元数据、WASM 段及注册地址，按固定批次中的直接调用、基类构造和闭合泛型类型参数扩充所属类型及同文件嵌套类型。深度从根方法的 0 起算。

构造依赖可用 `"includeInitializationDependencies":true` 启用。在已选程序集内，工具递归跟随原始构造调用、基类构造和来源中已证明的隐式类型初始化，并纳入被构造类型的静态构造。设 `"callDepth":0` 可单独展开这类依赖。普通调用仍受 `callDepth` 限制。归档类型和外部提供方的依赖记录在边界清单中。

选择过程需要回读旧语料没有记录操作数来源的方法。一次回读的固定开销为数秒，与读取的方法数量基本无关，因此选择器把每次请求与当前层、下一层中预计随后要读的方法合成一批（每批至多 1024 个）。预读到的行只有在与固定的原始正文和已生成文本一致时才被采用，否则该方法照旧单独读取，所以成批读取只改变耗时，不改变选择结果。

只修改恢复规则、不改变选择条件时，选中的类型范围不变，可以不再重跑选择：新配方去掉 `runtimeSelection`，把 `exportRequest` 指向上一次准备目录中的 `export.json`（其中已是展开后的范围和归档绑定），其余字段不变。这样准备阶段只需复制输入，适合连续验证多处规则修复；新恢复的正文可能引出新的调用或构造关系，一批修复收尾时仍应带 `runtimeSelection` 完整运行一次。

不同启动入口需要不同的普通调用深度时，可在 `runtimeSelection` 中设置 `"rootMethods":[42,73],"callDepth":0,"rootCallDepths":{"73":3},"includeInitializationDependencies":true`。方法 42 只跟随初始化依赖，方法 73 还沿原始调用关系跨程序集跟随三层普通调用。多个入口到达同一方法时使用可达的最大剩余深度。`ordinaryCallEdges` 记录两端的方法及程序集，`ordinaryCallBodies` 固定已恢复的被调正文，重放时逐项核验。提供方、未恢复正文与深度边界见同一份选择清单。原始固定样本的恢复率需单独统计。

对于由 Unity 动态创建的组件，在初始化依赖选项旁启用 `"includeComponentConstructors":true`。工具从已恢复的调用指令核对 `UnityEngine.GameObject.AddComponent<T>()` 的 MethodSpec，或 `AddComponent(typeof(T))` 实际消费的原始类型令牌。共享泛型辅助方法内的创建还需把其 RGCTX 槽和外层调用的闭合类型参数对上。只有确认具体类型继承自原始 `MonoBehaviour` 且存在唯一的无参实例构造，才将构造加入初始化依赖。选择清单的 `componentConstructors` 保留调用点、类型、构造和来源绑定。变量传入的运行时类型、多义的旧 MethodInfo 证据以及多层辅助包装均可能留下边界。

对于经 `System.Activator.CreateInstance<T>()` 间接构造的对象，在初始化依赖选项旁启用 `"includeActivatorConstructors":true`。GREA 核对核心程序集的工厂声明、调用指令的 MethodSpec、类或方法 RGCTX 槽和调用方的闭合实参，将具体引用类型唯一的公开无参构造纳入装配，并继续追踪构造内的调用。选择清单的 `activatorConstructors` 记录调用方、共享辅助方法、工厂和目标构造；`initializationEdges` 记录相应的 `activator-constructor` 依赖。在 `rootCorpus` 提供较新的同源导出时，也可为已到达的辅助方法核对其恢复正文。 同时启用接口分派依赖时，恢复器追踪工厂返回值经过局部别名后实际接收的接口调用，用原始闭合类型的接口偏移和虚表槽选出实现，再装入实现引用的类型初始化器。`factoryDispatchTargets` 记录产生返回值与消费返回值的两条指令、闭合 MethodSpec、接收类型及实际实现。

若要让一批新补全的正文自动带入普通调用依赖，`runtimeSelection.rootCorpus` 填本次已导出的语料，`newlyCompleteCallers` 填 `{"baselineCorpus":{"path":"prior/Corpus/corpus.json","sha256":"CORPUS_SHA256"},"callDepth":1}`。选择器比较两份已固定的逐方法记录，将原先部分恢复或缺正文、现在已生成完整非空正文的调用方加入遍历起点。两份记录须指向同一程序集、声明、表项及原 WASM 正文；首次出现在选区的类型不会自动变为根。显式根的原有调用深度优先。准备回执列出新增根及对照语料指纹，普通调用边与程序集成员沿用同一套装配及重放校验。

同一已编译类型还可能包含启动遍历未直接经过的闭合工厂调用。在 `runtimeSelection` 中增加 `"emittedFactoryCallers":{"corpus":{"path":"prior/Corpus/corpus.json","sha256":"CORPUS_SHA256"},"wrapperMethods":[42,73]}`，可一次检查多个已从启动根到达的工厂包装方法。需要同时启用初始化依赖和 `includeActivatorConstructors`。工具从同源语料核对每个调用方的已生成正文、具体 MethodSpec、包装方法消费的泛型参数和原始无参构造。可装配的目标写入 `emittedFactoryConstructors`，调用方的来源指纹写入 `emittedFactoryCallerBodies`，无法证明构造正文的目标及调用者列入 `boundary`。启用该项时，原有普通调用深度继续生效。

当已导出成员含有按分支创建对象的逻辑，可在 `runtimeSelection` 设置 `"includeInitializationDependencies":true` 和 `"emittedConstructorCallers":{"corpus":{"path":"prior/Corpus/corpus.json","sha256":"CORPUS_SHA256"},"methods":[42]}`。每个调用方须属于已选类型，工具核对候选源码、原始函数及重新生成的方法正文，逐个绑定显式构造和被内联的空构造，沿用构造及基类依赖遍历。回执的 `emittedConstructorSites` 记录调用方、指令位置、构造方法及原始函数身份。普通调用深度和启动根集合沿用原配置。

可在同一 `runtimeSelection` 提供 `"constrainedFactoryMethods":[42]`。方法必须已由既有根到达，且原始指令证明它对自身的 `new()` 泛型参数调用 `Activator.CreateInstance<T>()`，并在该返回对象上分派约束接口。此选项依赖 `includeActivatorConstructors`、`includeInitializationDependencies` 和 `includeVirtualDispatchDependencies`。GREA 从已到达的方法中提取实际作为调用或构造操作数使用的闭合 MethodInfo，核验其注册项、参数位置、默认构造约束和同一接口。对满足这些条件的具体类型，回执 `closedParameterDependencies` 记录公共无参构造和实际 vtable 实现，`nestedInterfaceCalls` 记录该实现直接调用的同一接口成员。它们给出程序集应保留的依赖。某一类型在启动时实际创建的次数须由 Player 取证。

批量核实构造正文时，每个声明类型布局、每个方法都独立使用泛型类型展开预算。整批仍共用原始数据读取次数和截止时间。若派生构造只执行基类静态初始化，GREA 可识别经核实的直接函数或间接表槽，并检查类型句柄、调用签名和基类构造的原始正文，保留静态初始化与基类构造的顺序。

从来源程序集补充 C# 声明时，继承的抽象重写保留 `abstract override`。值类型泛型约束同时包含 CLI 的结构体标志、核心库的 `System.ValueType` 标记和枚举等显式约束时，输出 `struct` 并保留显式约束。

装配遍历遇到已在更新语料中验证的 CLR 委托成员或经来源复核的方法时，分别核对声明阶段的原始函数与委托证据，或本轮输入签发的复核正文。程序集、类型、token、原始段、方法字节、生成正文均需吻合。选择清单通过 `runtimeContractMethods` 记录这类依赖，最终重放再次核对导出的状态和正文。

若已固定的旧语料中某个构造仍为部分体或缺失，可在初始化依赖旁启用 `"refreshInitializerBodies":true`。到达该实例或静态构造时，工具从同一份原始输入重新恢复，核对 token、WASM 段、函数和生成正文，再沿确已恢复的基类或嵌套构造继续装配。选择清单在 `refreshedInitializerMethods` 记录此次补入的构造，未能补入的保留在 `boundary`。从未进入依赖链的类型继续按原选择范围导出。

启用构造正文刷新后，工具还核验 C# 编译器隐式插入的基类构造。它沿已到达的实例构造读取原始父类型和闭合泛型实参，逐层确认唯一可访问的无参构造，直至 `System.Object`。每层均须由同源 WASM 证明是空构造。完整链上的调用记录在 `initializationEdges`，类型为 `implicit-empty-base-constructor`。带副作用的构造仍需单独的原始调用证据。

对象分配和构造有时各有一个 WASM 异常保护区。两区相邻、捕获同一类型并跳向同一出口时，恢复器检查构造接收者、参数求值及异常出口的局部变量读取。只有失败路径读不到半构造对象时，才合为一个 C# 受保护的构造表达式。指令证据 `protectedCallSlots` 保留两个原始调用槽。

受保护的委托调用可以从 WASM 局部变量读取函数表槽。恢复器核对异常标志、托管类型匹配、处理分支和调用 ABI，在 `tableSlotLocal` 记录槽的来源，并让原委托按运行时值分派。对于在私有栈帧中按值传递的顺序布局结构，可依据 IL2CPP 登记的长度恢复整值返回、复制和调用。结果只有在抵达读取点的每条路径均已完整写入同一类型和宽度时才能使用。

若运行选择途经旧语料中的部分或缺失普通方法，可启用 `"refreshOrdinaryBodies":true`。工具对已到达的方法从原始 WASM 重新恢复，记录 `refreshedOrdinaryMethods`，并按该调用剩余的深度继续装配。来源段、方法身份或已有的正文指纹发生冲突时停止冻结。较早语料没有函数绑定时，新绑定必须由同源原始输入得到。选择清单保存实际找到的调用边、跨程序集目标及其正文指纹；仍缺失的方法列入 `boundary`。

同时指定 `rootCorpus` 时，已到达的普通方法也可以采用该语料中更新的完整 C# 正文及其调用关系。工具核对原始程序集、类型、方法、WASM 段和函数正文指纹，以及已知的函数索引，再将选中的正文指纹写入装配清单。

泛型类构造的不同值类型和共享引用特化可以共用一份 C#。恢复器逐一绑定来源 MethodSpec 和实际生效的函数表记录，核对隐藏 MethodInfo 所属类的 RGCTX、无参基类构造及各特化的全部托管效果。类型形参经另一泛型类型转传时，还需核对其原始已登记实例。构造在调用基类前写入固定的 `System.Type` 字段时，生成的字段初始化保留源类型令牌、类初始化调用与存储顺序。可以在候选程序集内检查相应字段赋值位于 `base()` 之前。

在 `runtimeSelection.virtualDispatchRoots` 中列出需要跟踪虚调用的根方法，并启用 `includeInitializationDependencies`。例如 `{"rootMethods":[12],"callDepth":0,"includeInitializationDependencies":true,"virtualDispatchRoots":[12]}` 是运行选择的参数片段，还需提供同源 `corpus`。GREA 对已恢复根方法内的游戏虚调用，根据基线类型范围中具体接收者的 vtable、接口偏移和原始 MethodDef / MethodSpec 确认可能实现，并继续装配实现的构造和静态初始化依赖。选择清单的 `virtualDispatchTargets` 记录声明、接收类型、槽和实现。抽象类型、未闭合的泛型接收者和需要闭合实参的泛型接口仍有边界。实际调用了哪个实现，以独立 Player 的运行结果核对。

启用 `"includeVirtualDispatchDependencies":true` 和 `"includeInitializationDependencies":true` 后，已到达的普通方法及新恢复正文中的虚调用也使用相同的接收者范围、接口偏移和虚表证据。实现内的普通调用继续消耗原有深度预算。若找不到基线中的具体接收者，清单保留未解析的声明和槽。

启用 `"includeBaseTypes":true` 后，选择结束时沿每个被选中类型的类继承链向上，把属于所选程序集业务类型的基类连同其同文件类型族一并选入（封闭泛型基类取其定义），直到 `System.Object` 或范围外类型为止。被选中类型的实例必然执行基类构造函数并继承其成员，基类若只是声明占位，每次构造都会失败。此选项需要原始元数据；审计项 `inheritedBaseTypes` 逐条记录被选入的基类及引出它的派生类型，新增类型同样计入 `addedTypeIndices`。归档类型的基类不在此列。

同时启用 `includeActivatorConstructors` 与 `includeArchivedOrdinaryCalls` 时，调用方经带 `new()` 约束的泛型辅助方法创建对象（`Register<Module>()` 内部为 `Activator.CreateInstance<T>()`），而该辅助方法属于归档类型的，选择会在分析调用方之前先读取这些辅助方法的原始正文，再把调用方传入的类型实参及其无参构造函数选入。归档方法原本在遍历到达时才读取，比调用方晚一层，辅助方法内的工厂调用此前因此不可见。每个调用方一次批量读取，整次选择至多 1024 个；正文与归档声明的类型、token 或来源段不符时不采用。

闭合泛型类的实例方法若已内联，调用方可能直接读取接收对象的私有字段，再通过类的 RGCTX 分派。恢复器从已初始化的 MethodInfo 定位该特化实际注册的 WASM 函数，核对完整函数里的字段读取、参数顺序、常量、两次上下文槽读取及间接调用签名。只有调用点使用相同的字段和值、暂存局部没有流出，并且能确定同一实例方法时，才生成对原托管方法的调用。生成代码在求值实参前检查接收对象是否为空，保持原始异常顺序。可在方法证据的 `inlined-generic-field-forwarder` 中追溯函数指纹、表槽、MethodSpec 和字段偏移。

闭合泛型方法被内联时，方法体可能从 MethodInfo 偏移 28 读取方法自己的 RGCTX。恢复时核对两次读取的同一槽、原始 MethodDef 的上下文记录、MVAR 所属容器、闭合 MethodSpec 与间接调用 ABI。值类型数组的成员读取按实际元素步长和原始字段偏移恢复。私有浮点字段可通过经原始函数证实为单次读取的公开 getter 访问。多个控制流分支汇合后再读取字符串时，只有全部到达的地址均属于已初始化的字符串字面量且该局部值只用于解引用，才提升为托管字符串。

字符串和对象的虚调用从核心程序集还原接收类型及其虚表槽。外部私有静态方法存在公开属性入口时，工具核对原始 getter 的全部指令、返回类型、调用目标和隐藏参数，找到唯一等价入口后生成对公开属性的读取。仅含类型初始化和无副作用丢弃读取的方法按原顺序发出 `RuntimeHelpers.RunClassConstructor`，并为所需的静态构造登记依赖。

基类链末端用原始 `object` 类型编码表示时，恢复器从实际接收者的原虚表核对核心程序集 `System.Object` 的公共虚方法。输出通过 `object` 调用保留覆盖分派，并在证据中保存原槽位和 MethodDef。核心程序集的 `System.String` 引用按其注册 TypeDef 与 C# 的 `string` 参数核对。

同一个已在入口解析的元数据地址可以出现在带异常保护的重复初始化保护中。恢复器只消去使用同一原初始化函数、无额外动作的保护，并记录被验证的原调用和标志。异常保护内分配对象后，若连续写入完全匹配已注册构造函数、接收者来自该分配且失败路径先退出，则可在原保护边界内恢复单次构造。低 32 位存储保留截断语义，连续私有写入后的异常标志检查仅在原值没有其他读取时消去。

启动路径确实调用了归档类型的构造时，可同时启用 `"includeArchivedInitializers":true`。工具用固定的元数据、WASM 段和函数登记重新解析所到达的 `.ctor` 或 `.cctor`，逐项核对方法身份、原始字节与 C# 正文，并将证明完整的初始化依赖纳入程序集。核验清单保存在 `runtime-selection.json` 的 `archivedInitializerMethods` 与 `initializationBodies` 中。同类型的其他方法继续按归档统计。固定范围的缺口统计需使用原来的导出请求单独重放。

启用初始化正文刷新后，启动路径遇到已恢复的空构造函数时，GREA 会核对它的直接基类、可访问的无参构造、原始函数槽和指令。若优化器消除了这次基类调用，原始空正文仍可证明依赖，装配器会继续追踪上一层。零条有效指令和仅含 WASM `nop` 的正文使用相同的效果检查。新增构造关系记录在 `initializationEdges`。

若已启用原始泛型工厂构造、虚分派和归档初始化依赖，可设置 `"includeArchivedFactoryDispatch":true`。当有证据表明已构造的具体对象接收接口或类虚方法调用时，GREA 从原始虚表解析该槽的实现，并重新恢复所需正文。冻结请求的 `archivedDispatchBindings` 包含接收类型、分派种类、声明、槽和 MethodDef。独立重放会重新核对接收类型与声明的关系及实际虚表项。选择回执以 `archivedDispatchBodies` 固定方法与原始指令的对应关系。导出清单为通过验证的实现增加 `runtime-dispatch` 记录。

归档类型只生成被到达的成员。它的对象若由启动路径直接构造，再存入基类或接口类型的集合，之后的虚调用没有可证明的接收者（边界清单记为 `no-proved-virtual-receiver`），该类型的覆盖实现就不会生成，运行到这里时只有占位正文。在已启用 `includeArchivedFactoryDispatch` 的选择请求中再设置 `"includeInstantiatedArchivedDispatch":true`：凡由已选正文构造、构造函数已生成的归档类型，对已到达代码中每个由所选程序集业务类型声明的虚调用或接口调用槽，都从原始虚表解析它自己的实现并纳入选择；实现继承自已选基类时跟随到该基类成员。只由归档正文构造的类型不计入，否则选择会沿归档逐类展开。由归档类型自己声明的槽不受此限：凡构造函数已生成的归档类型都应答这类槽，因为归档层级与调用它的归档正文是一起被到达的；这类绑定的声明与实现同属归档类型，独立重放照常按虚表复核。这里不证明哪个对象到达哪个调用点，依据是“类型已被实例化、槽已被调用”。新增关系以 `instantiated-type-dispatch` 记入 `initializationEdges`，回执的 `instantiatedDispatchTargets` 逐条列出调用方、声明、接收类型和实现，归档实现同样写入 `archivedDispatchBindings` 并在独立重放时按虚表复核。无法生成正文的实现留在边界清单，不产生绑定。

归档成员的正文是尽力生成的：它构造的另一个归档类型若构造函数无法生成，且该构造函数的全部调用方都是归档正文，选择不中止，边界清单以 `archived-initializer-unrecovered` 记录这个构造函数及其调用方，运行到该处仍是占位正文。已选正文直接构造的归档类型不在此列，其构造函数无法生成时选择照旧以 `lacks a complete matching source body` 失败。

若普通调用或委托绑定指向归档类型，可在同一选择请求中设置 `"includeArchivedOrdinaryCalls":true`。选择器逐条记录调用方、被调 MethodDef、原始指令位置及调用种类，并在独立重放时从原始 WASM 再次核对。虚调用记录声明，实际覆盖实现仍须有接收者和虚表证据。请求中的 `archivedOrdinaryCallBindings` 与回执中的 `archivedOrdinaryCallBodies` 可用于核对哪些正文进入了本次导出。跨类型调用受各入口的 `callDepth` 或 `rootCallDepths` 限制。附加设置 `"includeSameTypeArchivedCalls":true` 后，已选归档正文在同一 TypeDef 内继续调用的成员可随之装入。生成外层类型时，成员签名引用的编译器闭包类型按原始嵌套关系保留声明。

在带有类型化 catch 的方法中，恢复器用栈帧地址局部变量的唯一定义追踪多次复制，并保留调用结束后在成功与异常路径均执行的局部赋值。跨 WASM 段间接调用已审定的分配或类初始化助手时，恢复器核对链接表、函数签名及转发函数的完整指令，回执的 `runtime-helper-alias` 项记录原槽位与转发路径。

若调用方将泛型工厂的结果传给普通辅助方法，GREA 可沿同一个引用追踪到辅助方法内实际接收虚调用的参数。选择回执中的 `factoryArgumentDispatchTargets` 记录工厂 MethodSpec、实参位置、三处原始指令及具体虚表实现。普通调用的跟踪深度仍由 `callDepth` 和 `rootCallDepths` 决定。

若原始工厂把实例加入当前对象的字典，装配器可将同一字段的枚举结果与虚调用关联。它核对闭合工厂 MethodSpec、框架字典的 `Add`、枚举器的 `Current.Value`、虚调用的接收者和具体类型的虚表槽。`factoryCollectionDispatchTargets` 记录字段、构造来源、读取及分派指令。另一字段、枚举键或无法确定来源的引用会保留在边界记录中。

注册和分派也可以出现在不同方法中。主方法先在自己的实例上调用注册方法，再枚举同一字段，以取出的值调用普通实例方法。若该方法以自身作为虚调用的接收者，装配器逐个核对已注册具体类型的原始虚表。`registrationMethod` 和 `receiverHelper` 标出中间两步。多个子类型可以共享一份原始实现，导出按实际实现去重；安装后可在业务入口核对已注册实例及初始化产生的状态。

归档类型提供已验证的方法时，导出器随外层类型保留原始具名嵌套类型的声明，回执以 `archivedNestedDeclarations` 列出这些类型。只有单个引用参数的普通调用若以零表示空引用，并且有其他可访问的类参数重载可能改变 C# 绑定，恢复器按原 MethodDef 的参数类型生成有类型的空值。

工厂允许在一条分支返回空引用、另一条分支返回新对象。若原始指令先把零写入局部槽，又暂存尚未完成构造的同一个对象，工具在构造完成的位置写入托管引用。重放核对先前到达值均为显式零，其他整型值或未完成构造的对象仍保留诊断。

泛型集合按值传递或返回结构体时，GREA 从登记的有效载荷和顺序布局核对全部字节，再按原字段复制。普通枚举器若在外层块入口清零栈槽，恢复器核对帧指针在该范围内保持稳定、清零支配枚举器的构造且没有其他读取该暂存区的路径，随后保留原始枚举与退出顺序。

对于私有字段中的值类型，GREA 以原始字段偏移、成员布局和读写宽度为依据。同一程序集内可以生成按引用访问原字段的成员，只读字段使用 `ref readonly`。外部公开属性的原始函数若完整复制了同一个值类型，可用该属性读取相应分量。对值类型私有浮点字段的属性读取和写入分别核验原始 getter 和 setter。整数暂存槽保存浮点值时保留位模式，多条控制流路径合并时保留有符号整数的完整取值。

跨程序集内联的实例方法若根据接收对象的私有标志和一个参数决定是否写入一组字段，工具逐条核对原始方法的条件、写入顺序、偏移和宽度。每个实参取自调用位置实际到达的局部定义或常量，并按原始参数类型调用。方法证据中的 `inlined-method-body.source.selectedFieldStores` 记录条件常量、接收对象所在局部槽和每个实参的原始操作数。

若根方法在较新的局部导出中才恢复完整，可同时指定 `"rootCorpus":{"path":"latest/Corpus/corpus.json","sha256":"..."}`。工具核对两份语料的元数据、声明、WASM 段、注册地址及根方法的 token、类型和原始字节摘要，再读取新版根方法的调用证据。普通调用默认从指定的完整语料读取。启用普通方法刷新后，较新语料中已有的完整正文也参与指纹校验。

冻结目录中的 `runtime-selection.json` 记录根方法、构造与静态初始化边、方法体指纹及停止跟踪的依赖。重放会校验已固定的初始化方法和根方法。衡量恢复率时，固定分母的重放与扩充依赖的装配分别统计，并核对两者中共有方法的原始身份、状态和片段。启动验收应使用实际安装的程序集，记录首次进入及重启的第一个业务异常。

`supportSources` 可选，适用于已有来源的补充源码，每份文件明确归属一个选中程序集。导出器生成的运行时辅助源码会自动固定。对目标 SDK 已收窄的公开类型，可在 `compilation.providerSurfaces` 为每个程序集提供 `assembly`、`original` 和 `review` 两个文件指纹，以及完整类型名列表 `types`。工具核验原声明与目标 DLL 的程序集身份、类型形态和公开成员。通过核验的无签名托管 DLL 在输出目录生成单独的编译引用副本，只调整列出的顶层类型可见性并更新模块标识。方法调用或字段访问的 API 适配仍随全量导出的 `targetApiBindings` 及其证据固定。

```sh
grea code prepare-corpus-replay --manifest recipe.json --expected-manifest RECIPE_SHA256 --output frozen
grea code replay-candidate-corpus --manifest frozen/replay-inputs.json --expected-manifest LOCK_SHA256 --jobs 4 --output run-a
grea code replay-candidate-corpus --manifest relocated/replay-inputs.json --expected-manifest LOCK_SHA256 --jobs 4 --output run-b --compare-to run-a/replay.json
```

第一条命令返回 `LOCK_SHA256`。将整个 `frozen` 目录复制到另一位置作为 `relocated`，两次重放分别使用新的输出目录、本机相同版本的 GREA 和匹配的 Roslyn 工具链。输入锁按内容收集 WASM、元数据、运行时绑定证据、适配证据、辅助源码、依赖 DLL 和程序集引用。

通过 MCP 调用时，使用 `run_tool` 并指定 `tool_id` 为 `code`，`arguments` 从动作名起填写。使用绝对输入和输出路径，或通过 `working_directory` 指定基准目录。全量重放超过默认 120 秒时，可显式设置外层 `timeout_seconds`，上限为 3600 秒。

`replay.json` 给出导出批次、方法状态、候选文件数、剩余编译错误、缺失程序集和实际生成的 DLL 摘要。`methods.jsonl` 用原始方法索引对齐 WASM 方法体、生成的 C# 片段与缺口。跨目录比对同时检查候选源码、编译器输入与 `Compilation/Assemblies` 中的 DLL，方法差异逐条写入 `method-differences.jsonl`。仅声明的程序集在 `binaries[].closureOnly` 标明。有未编译的程序集、跳过的类型家族或比对差异时，结果为 `partial`。方法体的运行效果另行通过 Unity 或 Player 验证。


`status: closed` 表示 Roslyn 已将每个程序集成功编译到内存。类型检查或生成 IL 出错时命令返回 `partial`，并列出剩余诊断。行为一致性、Unity 导入和 Player 运行仍需各自验收。

构造恢复须保留字段初始化与基类构造的顺序；常量初始化在唯一原构造的完整宿主中生成为字段初始化器，不移到构造体后执行。共享构造函数仅在模块、函数、字节哈希及 ABI 一致时归并。隐藏 MethodInfo 只有在原函数入口参数未被读取或被确定覆盖后才可忽略；未知跳转/循环仍阻断。有限状态分支可在已证明的公共出口处汇合，不复制落入分支的副作用。

开放泛型类的虚方法没有单独 RVA 时，可沿声明的 vtable 槽查找实际分派到本定义的闭合 MethodSpec，再查泛型实现表和原始 WASM 函数表。引用共享的全部专门化必须有相同的标量 ABI 和可验证的相同效果。当前可恢复返回常量的虚方法或原始空回调。`virtualDispatch` 记录闭合类型及槽位，`sharedSpecifications` 与 `sharedImplementations` 记录对应的实现和原始字节。派生类覆盖的虚方法依其自身的槽单独判定。

原生编译器可能提前求值、拆开一个宽整数，或调换多个字段的写入顺序。恢复器按原始局部定义把每个操作数追溯到消费它的字段，检查这些字段的字节范围互不重叠。按声明顺序重新生成初始化器时，每个可能抛异常、分配对象或读取外部状态的表达式都须按原次序求值一次，每次字段写入与这些求值之间的先后关系也须一致。只有完全确定的字面常量及其别名可以在多个初始化器中各自展开。

基类构造调用之前的常量数组字面量也生成为字段初始化器。数组分配、它的别名和逐元素写入只在以下条件全部成立时折叠为 `new T[] { ... }`：每个元素恰好写入一次且按下标顺序，元素表达式不读实例、参数或局部状态，数组只发布到一个字段，发布后不再写入。任一条件不成立时保留缺口；没有元素写入的数组仍按原分配生成。

多个声明被合并为同一个 WASM 函数时，调用处只按接收者和实参的静态类型选择唯一声明。2026-11-18 用户裁定一项例外：候选全部是非泛型静态方法，名称、参数和返回类型逐项相同，并且登记为同一函数体时，绑定元数据序号最小的一个，回执 `folded-static-alias-selected-by-lowest-index` 列出全部候选及其所属类型。这些声明只有所属类型不同，调用行为相同，但来源写的是哪一个无从得知。名称或签名不同、含实例方法、闭合泛型或经包装函数到达的候选不适用此例外。

调用方直接调用宿主导入函数时，说明编译器内联了 `static extern` 声明的包装体。若来源中只有一个 `static extern` 的登记函数体把全部参数原样、按序转发给该导入并直接返回其结果，调用绑定到这个声明，不带 MethodInfo。各分段按导入的模块名和字段名对应同一宿主函数，下标可以不同。包装体含字符串、委托或结构体编组，或同一导入对应多个声明时保留缺口。声明自身仍由宿主导入流程提供实现。

在共享泛型方法中向普通接口类型的参数、字段或返回值传入开放方法形参时，恢复器核对原方法的泛型容器、形参位置和名字、约束表的注册类型以及目标接口的 TypeDef。仅对已证明为引用的值与该方法声明的同一非泛型接口发出 C# 隐式转换，并把约束的原始类型索引记入操作证据。

泛型类的普通实例方法也可通过声明类的 RGCTX 调用其他构造类型上的成员。GREA 核对开放类型实参、原 MethodSpec、函数签名及接收者，再恢复集合访问和形参约束上的接口调用。对于注册实例均为引用、而声明允许值类型的形参，C# 用 `default(T)` 表达零值。无参构造器还需唯一匹配直接泛型基类的构造调用，按原顺序分别输出字段初始化、基类调用和构造正文。若方法把值暂存于 WASM 私有栈帧后装箱，恢复器会核对栈指针的保存与恢复、每次读写的位置和值类型。

优化器可能把事件编号、临时地址或其他对象填入直接实例调用的接收者参数。GREA 核对原始函数、参数 ABI 和局部变量的到达定义。对于同一程序集内能唯一绑定的普通非虚方法，如果入口接收者从未被读取，还会在原声明类型的作用域内独立恢复一份可静态执行的正文。调用方保留原有的参数求值、异常和类型初始化顺序。生成的嵌套静态入口可以访问原类型的私有字段。方法片段的 `requiredReceiverBodies` 记录原函数和生成正文的摘要。工程装配合并相同入口，额外引入的依赖类型在 `supplementalReceiverOwners` 中单列，固定方法范围的计数保持原口径。

闭合泛型接收者上的直线型方法被内联后，调用方里通常不再有与原方法逐条相同的指令。恢复器改为比较效果：对原方法唯一登记的函数体和调用方中从读取接收者局部量开始的一段直线指令，各自求出“写入哪些字段、写入值如何由进入时的字段值和常量算出、返回什么”，交换律运算的操作数按固定顺序排列后逐项相等，才把这一段还原为一次调用，例如 `List<int>.Clear()` 或 `Dictionary<K,V>.Count`。两侧遇到调用、分支、全局量、经接收者以外指针的访存、对已写字段的窄读或重叠读，或值不来自接收者字段和常量时放弃。原方法须无显式参数、非虚或已封闭、可从调用方访问，且未被更靠近接收者类型的同名成员遮蔽；隐藏的 MethodInfo 槽只有被先写后读（编译器复用为临时量）时才接受。调用方这一段写入的临时局部量，其定义与使用必须全部落在段内。同一段与多个不同方法的效果相同时保留缺口。回执为 `inlined-effect`，记录目标方法、闭合类型实参、函数摘要和覆盖的指令数。单次字段读取仍由访问器规则处理。调用方没有分支、匹配段也没有写字段或写局部量时，可直接恢复唯一匹配的只读属性 getter。

当原实例方法先比较一个参数和同一非公开 32 位字段，再按比较结果将该参数写回时，恢复器核对原方法的可访问性、程序集注册、参数和返回 ABI，以及调用方完整的比较和条件写入。签名与指令均匹配时，C# 恢复为对原方法的调用。若原方法只返回非公开字段与参数的布尔比较，而调用方使用互补条件，则保留有符号或无符号语义，生成对原调用结果取反的表达式。存在直接匹配时优先采用直接匹配，互补候选不唯一时保留缺口。

装箱使用私有帧上的窄标量地址时，IL2CPP 类型登记和装箱辅助函数可以确定槽的类型和宽度。严格重放核对边界、对齐及每条可达路径上的写入。布尔槽只接受布尔值、常量 0 或 1，或全部可达定义均可证明只产生 0 和 1 的整数。取址传入 `out` 的字节和相邻用于装箱的字节按各自偏移独立追踪。

同一字段更新可能对应多个原始方法槽。若可访问候选的声明类型和调用 ABI 相同，且各槽在同一 WASM 段实际指向同一个函数，恢复器可核对该函数的全部指令与调用处的字段读、整数常量运算和同偏移写回。证据保留所有等价原槽及共同函数字节身份；仅凭方法名、相同偏移或相似源码不能合并。

对于访问非公开字段的布尔属性，恢复器可以比对原 getter 的完整短路条件、字段偏移及读取顺序，核对调用方两个分支中写入的是同一个结果局部量，然后生成对唯一可访问原属性的读取。对带局部常量初始化的内联字段重置，也要同时匹配初始化和完整的存储序列。存在多个可用方法时保留缺口。相邻小字段的合并写入可从同一基本块内局部量的确定赋值、整数截断和无符号移位还原，并逐字段核对宽度、偏移及布尔值。

当编译器把同一对象的整数字段拆成多次零写入时，GREA 按原偏移记录每次写入的宽度。只有覆盖字段的每一个字节，才在最后一次覆盖处生成该字段的清零赋值。中间允许写入同一接收者上已识别的普通整数字段，包括随后覆盖部分字节的整字写入。遇到读取、调用、分支、接收者变更或不确定的值时结束匹配。未被原指令覆盖的字段保留原值。

编译器把只在各分支中取值的稠密 `switch` 改写为“无符号上界判断加一次按下标取字”的常量表。当取字是 `if (x <=u K)`（或 `<u`）成立分支的第一条语句、下标是被判断的同一个局部量、表地址为常量、K+1（或 K）个字全部位于同一个初始数据段内且不超过 256 项时，恢复为对常量数组的下标读取，上界判断原样保留。零初始化内存不视为常量表。表项是指针、两条分支各自给同一局部量赋值、其后唯一一次使用是对该局部量解引用时，解引用移入两条分支：表项须全部是本方法元数据守卫已初始化的字符串字面量槽，生成字符串数组；另一分支按普通常量地址读取处理。该局部量另有读取时仍按整数表生成。回执为 `lookup-table`，记录表地址、项数、元素类别和表字节摘要。若 `>=u` 或 `>u` 越界分支直接返回，或经 `br_if` 离开此处，紧随判断的同下标读取也能使用该证明。

若 `select` 在多个字符串常量槽地址间作选择，随后立即解引用，恢复器核对每一个候选槽已由入口的元数据守卫初始化，再将条件选择恢复为 C# 字符串表达式。支持嵌套选择，涉及未知槽、动态地址或带副作用的条件时保留原诊断。

当编译器把入口 MethodInfo 的泛型上下文表指针存入临时局部量时，恢复器沿各条可达分支核对每次读取的定义。确认来自同一原始表后，按登记的槽读取类型或分派泛型方法。若某条路径改写了局部量，后续读取须能证明其来源，混合普通值的读取保留缺口。

闭合泛型分配后若只留下已初始化的构造方法元数据读取及丢弃，恢复器核对确切的 MethodSpec、所属闭合类型、可访问性、无参调用 ABI 和注册函数的空体证明，恢复 `new` 并登记构造依赖。遇到模板的实例字段偏移表全为零时，可用原始字段顺序、闭合实参、自然对齐和已登记基类大小计算 wasm32 实例偏移，再核对每次访存的宽度、类型及访问权限。

非泛型类型上的泛型方法（方法级类型参数）在不属于两种固定读取形状时，按其唯一的引用共享函数体恢复，类型参数保持开放并按源名称拼写。前提逐项核对：方法在泛型方法指针表中登记的全部实例化都以引用类型闭合，且对应同一个函数；每个类型参数或者带 `class` 约束、非接口基类约束，或者源中登记的每一个 MethodSpec 都以已证明的引用类型闭合它。经另一个泛型方法转发的开放实参沿该方法自己的 MethodSpec 递归核对，泛型类的开放参数只接受带引用约束的；带 `struct` 约束、存在值类型实例化或值类型专用函数体时保留缺口。这是与泛型类共享体相同的口径：只检查了引用共享体，值类型实例化的函数体未作比较。

共享体通过隐藏的 MethodInfo 实参读取方法上下文，恢复器只接受三种用法并按方法自己的 RGCTX 表解析：`ctx[k]` 及其方法指针构成的间接调用还原为对该 MethodSpec 的一次调用（调用的 WASM 类型须等于被调方法的托管签名，被调方法不得是可重写的虚方法）；经已审阅类初始化的查找函数取得的类按元数据类型用法处理；直接读取的类型令牌按 `typeof` 处理。MethodInfo 实参的其他任何读取都拒绝；该实参槽在 MethodInfo 失效后被编译器复用为临时量属于普通局部量。引用类型参数的 `default(T)` 被编译为“对帧槽清零后立即读回”，清零函数经证明且该槽没有其他读取或取址时还原为零值；赋给开放类型参数的零值和合流局部量的初值写作 `default(T)` 或 `default`，因为未加引用约束的类型参数不能写 `null`。回执 `genericMethod` 记录各类型参数的引用依据、全部 MethodSpec、实现所在的 MethodSpec 和每一处上下文用法。

引用类型的检查转换（`castclass`）由已审阅的类型测试派生：辅助函数须恰为“空值与测试通过的对象原样返回，否则调用一个不返回的函数”，其中的测试是已审阅的 `isinst`；直接比较对象类指针的变体只在目标类型为 sealed 时视为转换。生成 `((T)x)`；操作数已是目标类型时（`x as T` 在共享泛型代码中编译为类型测试后再转换）不再生成第二次转换，回执标记 `redundant`。对未加引用约束的类型参数只生成 `(T)x`，不生成 `x as T`。转换到值类型（拆箱）不在此列。回执为 `checked-cast`。

拆箱辅助函数按完整函数体识别：对对象做空检查，比较对象的类与目标类的元素类，相等时返回对象地址加对象头，否则调用一个不返回的函数；被调用的空检查函数同样按形状核对。它返回的是装箱值的地址，只有紧接着按该值类型自身的宽度、在偏移 0 读取一次时才还原为 `((T)x)`，T 为基本类型或枚举。地址被保存、按其他宽度或偏移读取，或目标是结构体（需要整体复制）时保留缺口。回执为 `unbox`。

虚方法查找辅助函数（`ldvirtftn`）同样按完整函数体识别：空检查后取对象所属类虚表中指定槽位的 MethodInfo，类未初始化时走的慢路径须返回同一槽位地址。恢复器在接收者的静态类型及其父类中按槽位找到唯一的虚方法声明，结果只能作为委托构造的目标，写作 `new D(x.M)`；构造委托时的目标对象必须就是查找时的对象。接收者静态类型为泛型或接口、槽位没有唯一声明，或结果有其他用途时保留缺口。回执为 `virtual-method-lookup`，记录槽位和方法。

经接口调用辅助函数分派到闭合泛型接口（例如 `IReadOnlyList<T>`、`IReadOnlyCollection<T>`）时，按接口定义的槽位取方法，并以该接口的闭合实参生成参数和返回类型。接收者必须在静态类型上就是这个闭合接口，或经引用可赋值证明可转换到它，后者生成显式转换 `((I<A>)x).M(...)`；仅凭泛型定义相同而实参未核对的接收者不采用。泛型接口方法自身带类型参数、参数或返回值为值类型泛型实参等情形保留缺口。

来源未启用 WASM 原生异常时，`try`/`catch` 被编译为 `invoke_*` 导入、一个全局抛出标志和落地块。方法请求（或 `sourceAdapter`）可提交 `exceptionBindings`：`threwAddress`（抛出标志地址）、`wrapperTypeInfoAddress`（IL2CPP 异常包装类型的 type_info 地址）、`imports`（逐项 `module`、`name`、`role`，`invoke` 另带 `signature` 字母串；其余角色 `find-matching-catch`、`find-cleanup`、`temp-ret`、`type-id`、`begin-catch`、`end-catch`、`resume`、`allocate-exception` 各绑定一次）、`helpers`（`catch-class` 与 `class-assignable` 两个函数的 `sourceHelper` 身份）和 `reviewedEvidence`。发布包的导入名经过压缩，角色须由原 JavaScript 导入表逐项给出；工具只核对 WASM 能确认的部分：导入存在且 ABI 与角色一致（含 64 位值拆成两个 i32 的导入 ABI）、辅助函数哈希与签名一致。

先按一种固定形状恢复：受保护调用只有一个，落地块紧跟在它的抛出标志判断里，依次为包装类型匹配、`begin_catch`、取 catch 类、判断被抛对象的类可赋值、压入活动异常、`end_catch`，处理体内恰有一次活动异常出栈；类不可赋值、辅助调用失败和类型不匹配三个出口必须分别通向重新抛出、清理和 `resume`。满足时生成 `try { 调用 } catch (T) { 处理体 }`，T 取自 catch 类的元数据用途，须为非泛型类；处理体从调用前的状态开始，不得读取调用或落地块写过的局部量，也不得访问异常栈。不符合这一固定形状的方法按下一段的抛出路径规则再试一次；仍不能解释的报 `Exception handling shape is not recovered` 并保留缺口。`finally` 另按其后各段恢复。回执为 `exception-region`，含 catch 类型、表槽和用途地址。

固定形状不满足时，typed catch 按抛出路径恢复，不假设落地块的布局。对每个受保护调用，从其抛出标志为 1 出发用符号执行走完全部路径，每条路径必须恰为下列之一且没有其他副作用：包装类型不匹配后 `resume`；`begin_catch` 后经 `catch-class`、`class-assignable` 两个辅助调用判断，可赋值时把被抛对象压入方法的活动异常并调用 `end_catch`，其后即 C# 处理体；不可赋值时分配新异常、复制被抛对象并重新抛出；任一辅助调用或重新抛出自身抛出时以 `end_catch` 清理后 `resume`（清理再抛出则终止）。一个调用恰有一条到达处理体的路径、一个 catch 类时，它单独成为一个 `try`：原 try 块里能抛出的都是这样的调用，逐个保护与整体保护等价，处理体也因此恰从抛出调用之前的状态开始。catch 子句去往标志判断在标志为 1 时去的地方：判断为“抛出则跳转”时子句以该跳转结束；判断为“未抛出则跳转”时 try 块以该跳转结束、子句落入其后的代码；判断为 `if` 时两臂改写成两层块，子句跳到处理体所在臂的开头，另一臂之后跳到整体末尾。调用位于仅为落地块提供出口而打开的若干层块之前、标志判断是最内层块的开头时，调用先移入该块。标志判断之后，到达处理体的那条路径上落地块自身的指令全部删去，其上的每个判断按该路径的走向折叠，其余路径随之不可达而删除；多个调用共用一个落地块时各自的走向必须一致。处理体内活动异常的出栈（及其初始清零）删去。处理体使用异常对象时，原代码读取活动异常栈顶：catch 子句写成 `catch (T greaCaughtN)` 并把对象赋给一个新增局部量，这些读取改为读取该局部量。catch 类为 `object` 时生成不带类型的 `catch`，此时处理体不得使用异常对象。处理体读取落地块写过的局部量、活动异常栈被以其他方式使用（读取、写入或取地址）、一个 try 有多个 catch 子句、标志判断与调用之间隔有无法证明作用的指令时保留缺口。落地块同时经过外层清理时，恢复器沿源代码传下来的异常对象和类型选择值检查成功、重新抛出与终止各条路径。每条退出路径必须指向同一个帧对象和析构函数，生成的内层 catch 必须处在该外层清理的保护范围内。逐区域的 `enclosingCleanup` 记录帧偏移和析构函数哈希。方法中其余不能解释的受保护调用原样保留，交由后续的 `finally` 恢复或最终拒绝。本规则只在固定形状与 `finally` 恢复都未能完成该方法时启用，已能恢复的方法输出不变。回执 `exception-region` 另带 `handler: "jump"`。

编译器内联调用后，可能留下清零、读回抛出标志以及原有的类型匹配分支。恢复器核对同一基本块中的前后清零，逐项检查中间的局部操作和内存读取，并追踪标志局部量的所有比较。只有该分支在标志为零时不可达、全部标志地址用途均有来源且原有 typed catch 的顺序和数目一致时，才能移除残留的匹配调用。

`try`/`finally` 在同一方案下由 IL2CPP 的 Finally 对象表达：方法帧中构造一个对象（待抛异常槽为零，其后是按地址捕获的局部量），受保护调用同样经 `invoke_*`，析构函数的函数体就是 finally 块，末尾在异常槽非空时重新抛出。恢复器不假设编译器的块布局，而是分别核对两条路径：正常路径把每个抛出标志判断折叠为“未抛出”并删去不可达部分；每个受保护调用的抛出路径用符号执行逐条走完，必须恰为“包装类型匹配、`begin_catch`、把异常存入对象的异常槽、`end_catch`，随后到达唯一的析构调用”，或“经表槽调用同一个析构函数后 `resume`”（外来异常、`end_catch` 自身抛出），或其后再抛出时终止；路径上出现其他副作用即拒绝。满足时生成 `try { … } finally { … }`：try 块从第一条含受保护调用的语句开始、到析构调用为止，对象构造与该语句之间的直线语句没有落地块，留在 try 之前；finally 块取自析构函数体，其经捕获地址的访问改写为本方法的帧槽，末尾的重新抛出即 C# `finally` 的语义。`invoke` 以表槽指明被调函数，槽内是已绑定的分配或类初始化辅助函数（或原样转发到它的函数）时按直接调用处理。受保护调用被编译器替换为不会抛出的代码后，原处仍留有清零与读回抛出标志的指令：自最近一次清零到该读回的所有路径（含分支与循环回边）上没有任何调用时，读回必为零，其后的判断按未抛出折叠；任何调用都使标志重新未知。帧地址写作 `fp - (-k)` 时先规范为 `fp + k`。

一个方法可以含多个区域，以正常路径上的析构调用区分。先后出现的区域各自恢复，它们常复用同一组帧槽，对象的构造取每个槽在其析构调用之前的最后一次写入；构造也可以位于通向析构调用的若干层块之前，其间只允许不含受保护调用的直线语句。嵌套时内层的析构调用本身是外层区域的受保护调用；外来异常以及 `end_catch` 抛出的异常须从调用所在区域起由内向外依次运行各层析构函数后才 `resume`，被存入某一层对象的异常须到达该层的析构调用，顺序不符或跳过任一层即拒绝。析构调用可以是直接调用、经表槽的间接调用（调用前可把槽号写入一个全局量，供另一模块的跳板读取）或上述受保护调用；清理路径上的表槽须解析到同一个函数。析构函数体位于另一模块时，直接调用须在两模块共用的有效函数表中唯一对应到原实现，间接调用须来自常量表槽。工具核对原函数体、签名和调用方的类型索引，在 `relocatedCalls` 中列出每处改写。动态表槽、目标多义或访问了来源模块全局变量时保留缺口。

try 块可以被提前离开。循环内的 `return` 在该处先运行析构函数再转移控制：try 体内多出一处对本区域对象的析构调用，其后的指令只允许传递局部量与常量、恢复栈指针并跳出（不得读写内存或调用），因此这些指令无法观察 finally 块是否已经运行；去掉该析构调用后，它们就是一次跳出 try 块的转移，途中运行 finally 块，分支深度因多出的 try 块加一。反过来，对象的构造位于比析构调用更深的位置（恰在析构调用之前结束的那个块内部）时，该处之后的全部指令是 try 块，所有离开它的分支须落在该块末尾，且不得有其他代码能到达该块末尾，析构调用随之去掉。try 块只被跳转离开而不会顺序落出时，其后仍生成 finally 块，局部量的到达定义按 try 块的每个出口汇入 finally 块。回执 `finally-region` 在有提前离开时带 `earlyExits`。

替换受保护调用的代码可以是内联后的函数体，也可以是对原被调函数的普通调用（直接调用，或经常量表槽的间接调用）：优化器只在被调函数之下没有任何可能抛出的东西时才去掉 `invoke`。恢复器重新核对这一点——从被调函数起沿直接调用和常量表槽调用逐层展开（至多 256 个函数），其中不得出现导入调用、无法确定目标的间接调用或对抛出标志地址的引用——通过后该调用不改变标志，其后的读回按零折叠；核对不过时标志视为未知，方法保留缺口。带 64 位参数或返回值的受保护调用不直接调用导入，而是调用一个包装函数：它把每个 64 位参数拆成低、高两半传给导入，返回值由导入结果与 `temp-ret` 合并。函数体恰为这一形状且签名与导入 ABI 相符的函数按其被调签名视为 `invoke`。经共享表的常量槽调用 64 位包装函数时，逐项核对槽指向的模块、函数体和调用方签名。恢复结果保留内层被调方法的槽号，`invokeWrapper` 记录外层包装函数的身份。按值传递的参数会在清零抛出标志之后、压入槽号与实参之前先复制进帧：清零与调用操作数之间允许出现不含调用、不读标志的语句，它们留在调用之前。

如果析构函数只在待抛异常槽非零时调用清理函数，随后从同一槽重抛，导出为 `try { … } catch { 清理(); throw; }`。恢复器核对捕获的帧地址、清理函数不读取的隐藏参数，以及重抛辅助函数的原始字节。跨模块的常量函数槽还要核对目标签名；存在槽号暂存全局时，核对来源模块的转发函数确实读取该全局。协程的私有清理方法和显式 `IDisposable.Dispose` 与生成的迭代器类型采用同一份成员命名。

提前析构调用之后还有读写内存或调用的指令、落地块运行自己的一份析构调用（正常路径上找不到对应调用）、try 块内有其他离开该块的分支或返回、抛出路径含循环、析构函数自带栈帧或提前返回、捕获的不是帧地址、对象的槽在区域内被其他代码访问、受保护调用直接调用带 64 位值的导入（不经包装函数）时保留缺口，方法仍报 `Exception handling shape is not recovered`。回执为 `finally-region`，每个区域一条，记录对象的帧偏移、受保护调用数、析构函数身份（函数索引，或表槽及其所在模块）、重新抛出函数和捕获地址。

对值类型枚举器的 `foreach`（例如 `List<T>`、`HashSet<T>`）在上述区域之上恢复。枚举器整体放在方法帧里：`GetEnumerator` 经返回值指针写入一个临时区再整块复制到局部量，`MoveNext` 以局部量地址为 `this`，`Current` 被内联为对局部量内固定偏移的一次读取，`Dispose` 位于 finally 块（函数体为空时只剩被丢弃的操作数），析构函数唯一的捕获地址就是该局部量。恢复器把这四种形式换成一个枚举器局部量：`var e = 集合.GetEnumerator(); try { … e.MoveNext() … e.Current … } finally { e.Dispose(); }`；循环仍按原控制流生成，不改写为 `foreach` 语法，原代码没有调用 `Dispose` 时 finally 块为空。依据逐项核对：`GetEnumerator` 的 MethodInfo 是闭合泛型类的无参实例方法且返回值类型，被调函数或其转发链登记为该 MethodSpec 的实现（转发函数须原样传递实参，只有被调方不读取的 MethodInfo 实参可被替换）；`MoveNext`、`Dispose` 属于同一个闭合枚举器类型，同样核对实现与 WASM 签名；每一处读取须对应枚举器类型上唯一一个函数体恰为“返回 this 的该偏移”的可访问无参访问器，值的类型取自其闭合返回类型；集合表达式的静态类型须就是该闭合集合类型，或经引用可赋值证明后加显式转换。局部量与返回值临时区的帧字节只能属于枚举器：除上述四种形式外，方法中只允许对它们清零（局部量的默认初始化），其他读取、写入，或其地址被传给调用、存入内存、跨控制流保留在局部量中，都使该区域保持原样。一个方法中的多个枚举器逐个改写；先后的循环常复用同一段帧字节，因此在全部改写后统一核对剩余代码不再触及任何枚举器的字节，不满足的区域单独放弃后其余重做。

`Current` 为值类型时（`Dictionary<K,V>` 的键值对），读取分两步证明：枚举器上的访问器函数体恰为把 `this` 的一段连续字节复制到返回位置（可经一个 64 位临时量合并两个 32 位字），读取偏移落在该段之内；再由该值类型上唯一的“返回 this 该偏移”访问器确定成员，写作 `e.Current.Key`、`e.Current.Value`。键值对常先经一个 64 位临时量整体写入帧槽，再整块复制、逐字读取：该临时量没有其他读取时拆成两次单字复制；从直接由枚举器读取写入的帧字出发、沿整块复制传递得到的帧字，在全部使用都属于“由枚举器读取写入、整块复制、32 位读取、清零”且其地址未传出时改为局部量，否则保持帧槽（循环仍改写，后续提升可能受阻）。

原生辅助函数处理较大的枚举器时，须验证辅助函数的读写范围、返回指针与原始帧的边界。对于只读取键值对中一个 32 位字的循环，恢复器沿整个快照的复制链核对每个字的用途，保留源循环前置语句的顺序。分段 WASM 中多个登记共用一个属性时，会核对延迟转发函数和有效实现，并在访问器回执中记录登记槽。

返回值未经复制直接写入局部量（无法确定所占字节数）、键值对整体作为实参传给调用、`LinkedList<T>`（其 `GetEnumerator` 实现未能对上）以及非泛型集合的枚举器保留缺口。回执为 `enumerator-begin`（集合与枚举器类型、帧偏移与大小、实现身份）、`enumerator-move-next`、`enumerator-current`、`enumerator-dispose`。

编译器有时把枚举器的帧地址用作另一处调用的末尾实参。若地址表达式只有帧指针和常量偏移，且被调函数的原始 WASM 在所有路径都未读取传入值，GREA 可恢复枚举器并保留这次调用。枚举器回执的 `source.unusedFrameArguments` 记录帧偏移、被调函数、原始摘要和参数位置。

多个枚举器可以复用同一段隐藏返回内存。恢复器核对各个工厂写入的字节范围，沿复制链追踪实际读取的 32 位或 64 位成员，并检查每个分支上最后一次写入。单条原生加载指令构成的访问器可按被调函数的签名、原始字节和偏移绑定。`enumerator-begin` 的 `source.nativeFrameAccessors` 记录访问宽度、帧与成员偏移、元数据地址以及被调函数的身份。

同一清理调用前的循环可以有多个正常出口。若外层块按顺序进入，各出口只通过局部赋值汇合，恢复器保留原分支目标和赋值顺序，再进入共同的 `finally`。`finally-region.nestedExitBlocks` 记录保留的原始块数。

受保护的调用有时把早先的异常标志传给下一个调用。若末尾参数是 `i32`、读取的标志只有一个到达定义，且常量函数槽唯一绑定的原始实现沿所有路径均未读取该参数的传入值，恢复器可在正常路径上以零填充这项实参。原始抛出路径及清理调用仍逐条核对。`finally-region.unusedFlagArguments` 记录函数槽、函数体摘要、类型及参数索引。

状态字段布局超过单类型 1024 字段预算时，记录 `fieldGaps` 并将该布局保留为不透明类型；访问其未知字段的方法仍有缺口，不放大预算或推断偏移，也不阻断同批无关宿主的生成。

### 将恢复的脚本装回原 Unity 场景

`grea project assemble-unity-runtime --request assembly.json --expected-request REQUEST_SHA256 --editor UNITY_EXECUTABLE --out NEW_DIRECTORY` 接收已封存的 Unity 候选和一次成功的 WASM 代码重放。候选的序列化布局证据须同时指向原资源 SHA-256 和同一 IL2CPP metadata。输入示例如下。

```json
{
  "schemaVersion": 1,
  "project": "editable/UnityProject",
  "manifestSha256": "CANDIDATE_MANIFEST_SHA256",
  "inputs": {"path": "frozen/replay-inputs.json", "sha256": "INPUTS_SHA256"},
  "replay": {"path": "run-a/replay.json", "sha256": "REPLAY_SHA256"},
  "sourceRoots": {"Assembly-CSharp": "Assets/Game/Scripts/Assembly-CSharp"},
  "bindings": [
    {"path": "Assets/Game/Scripts/Assembly-CSharp/Boot/Entry.cs", "type": "Boot.Entry", "methods": ["Start"]},
    {"path": "Assets/Game/Scripts/Assembly-CSharp/UI/Dialog.cs", "type": "UI.Dialog", "methods": ["Show"],
     "members": ["onClose", "Show(string,System.Action)"]}
  ],
  "runtimeReferences": []
}
```

装配后的 Unity Editor 会从 `bindings[].methods` 读取已编译程序集的 IL。可用 `dependencyRoots` 补充业务入口，例如 `[{"assembly":"Assembly-CSharp","type":"Game.Startup","method":"Initialize","parameters":[]}]`。重载方法用 `parameters` 指定反射参数类型。回执 `Analysis/Readback/unity-runtime-assembly.json` 的 `runtimeDependencies.findings` 记录入口到占位或部分方法体的路径，包括字段初始化、隐式基类构造、闭合的 `GameObject.AddComponent<T>()` 和委托目标。结果为 `known_gaps`、`no_known_gaps` 或 `incomplete`。外部调用和动态分派另有计数，实际走过的分支须经 Player 验证。

- `sourceRoots` 将重放中的程序集映射到已有源码目录。命名程序集沿用原 asmdef。其余已编译程序集以固定字节写入 Plugins，报告逐项标明仅声明的 DLL。`runtimeReferences` 可列出需要随工程交付的目标运行库名称，文件来自该输入锁的编译引用。
- `bindings` 选择原场景实际挂载的脚本。`methods` 填该类型中名称唯一且有完整来源片段的方法。工具核对原元数据索引、WASM 函数体及方法台账，另在 Editor 中读取组件的程序集、脚本 GUID 和 localID。未列出 `members` 的条目使用整个恢复类型。给出 `members` 时，Roslyn 只向原声明追加指定字段和方法，保留其他已有生命周期行为。字段按名称选择，方法按生成源码中的名称和参数类型选择。传入方法所需的私有字段和辅助方法也须纳入。
- 已有且未选中的字段声明继续由原脚本提供。新依赖使用确定性 GUID。默认构建场景的顺序、原组件的实例身份、已有序列化属性和对象引用，在独立的装配前后两次 Editor 启动中逐项比对。
- 成功时打开 `NEW_DIRECTORY/UnityProject`，原生回读见 `Analysis/Readback/unity-runtime-assembly.json`。Player 冷启动另行按默认 Build Settings 构建，在同一 Player 观察入口调用、场景切换和资源消费。自动工具可用 MCP `run_tool` 选择 `project` 模块和同名动作。默认原生检查预算为 1200 秒，可通过 `--budget-seconds` 调整。

### 把全部程序集作为源码装进转换工程

全量重构需要把每个恢复程序集都作为可编辑源码放进工程，而不是只绑定少数场景脚本、其余以 DLL 交付。`grea project assemble-unity-sources --request sources.json --expected-request REQUEST_SHA256 --output NEW_DIRECTORY [--editor UNITY_EXECUTABLE]` 接收 `source convert --source-family unity` 产出的已封存工程和一次状态为 `ok` 的全范围重放。

```json
{
  "schemaVersion": 1,
  "project": "Convert/UnityProject",
  "manifestSha256": "CANDIDATE_MANIFEST_SHA256",
  "inputs": {"path": "kit/replay-inputs.json", "sha256": "INPUTS_SHA256"},
  "replay": {"path": "replay/replay.json", "sha256": "REPLAY_SHA256"},
  "scriptsRoot": "Assets/Game/Scripts",
  "providers": ["YooAsset", "spine-csharp", "spine-unity"],
  "replacedRoots": ["Assets/Game/Scripts/Spine"]
}
```

- 每个程序集写入 `scriptsRoot/<程序集>/`：候选源码保持原相对路径，支持源码在 `Support/`，声明闭包在 `DeclarationClosure/`，共享辅助源码在 `GreaRuntime/`。非预定义程序集使用重放生成的 asmdef；预定义程序集（如 `Assembly-CSharp`）不建 asmdef，需要 unsafe 时只改 PlayerSettings 中唯一的 `allowUnsafeCode`。
- 转换时被隔离的原脚本槽位（`Analysis/Code/unity-code-quarantine.json` 的 `Assets/Scripts/<程序集>/…`）按同一程序集和相对路径匹配恢复源码，并带回原 `.meta`，资源中对该脚本的引用不需重映射。已在工程中的字段声明脚本保留自己的 `.meta`，内容换为恢复源码；声明闭包中与已有脚本同名的类型保留原文件。占位文件不是生成声明、嵌套 asmdef、预定义程序集位于其他程序集内时一律拒绝。
- `scriptsRoot` 必须与 `unity-relocation.json` 中脚本迁移的目标一致。`providers` 列出要随工程交付的目标引用（输入锁中的固定 DLL），写入 `Assets/GreaRecoveredRuntime/Plugins`。`replacedRoots` 是被提供方程序集取代的生成声明目录（例如 Spine 的字段声明），只能含生成声明，整体移到 `SourceRecovery/Code/ReplacedByProvider/`，避免与提供方类型重名。
- 第三方程序集的隔离槽位（UGUI、TextMeshPro、Spine 等）没有源码，资源中对它们的脚本引用改指目标工程实际提供的脚本：类型在固定版本 `com.unity.ugui` 的包脚本目录中时，用包脚本 GUID 与 `fileID: 11500000`；类型由唯一一个交付的提供方 DLL 声明时，用该 DLL 的 GUID 与 Unity 的插件脚本 fileID（MD4("s\0\0\0" + 命名空间 + 类名) 前 4 字节，小端有符号）。交付的 DLL 在导入前写入确定性 GUID 的 `.meta`。工程中 `com.unity.ugui` 版本与目录不一致、没有提供方或提供方不唯一的类型保持原引用，在回执 `thirdPartyScripts.unmapped` 列出。只改写文本资源里的 `m_Script` 与动画曲线 `script` 引用。
- UGUI 的 `UIBehaviour.OnValidate()`、`Reset()` 只在 `UNITY_EDITOR` 下声明。恢复源码中对它们的 `protected override` 在 Editor 里能编译，构建 Player 时报 CS0115，因此装配时用 `#if UNITY_EDITOR` 包住这些方法，回执 `editorOnlyOverrides` 逐项列出。恢复源码自己声明了同名虚方法时，这类重写可能是运行时行为，保持不变。
- 回执 `Analysis/Readback/unity-source-assembly.json` 记录各程序集的文件数、替换的生成声明、恢复的槽位数、保留的声明、asmdef 来源、移出的目录与交付的 DLL；`recovery-manifest.json` 随之更新，父工程中除上述位置外的文件不得改变。
- 提供 `--editor` 时，在 `NEW_DIRECTORY/Import` 的写时复制副本上批处理导入，从日志读取编译错误、警告分类、已产出的程序集，以及导入期间执行到的 `GreaGapException` 根因（序列化类型的构造函数会在导入时运行）。全部程序集产出且无错误时 `editor` 为 `compiled`，否则为 `compile_errors` 并以退出码 1 返回。导入通过不代表 Player 或业务行为已验证。

#### 按原 WASM 证据修补提供方 DLL

`assemble-unity-sources` 请求可加 `providerPatches`，值为 `[{ "path": "patches/provider.json", "sha256": "PATCH_MANIFEST_SHA256" }]`。清单路径相对于请求文件，每份清单只对应一个 `providers` 中的程序集，输入仍来自重放锁的固定引用。比如下列清单指定在一个方法中以 `ldc.i4.1` 替换 `ldc.i4.0`。

```json
{
  "schemaVersion": 1,
  "assembly": "Provider",
  "inputSha256": "ORIGINAL_DLL_SHA256",
  "outputSha256": "REVIEWED_DLL_SHA256",
  "methods": [
    {
      "signature": { "type": "Demo.Widget", "name": "Lookup", "blobHex": "0001080e" },
      "wasm": {
        "methodIndex": 9,
        "functionIndex": 5,
        "moduleSha256": "ORIGINAL_WASM_MODULE_SHA256",
        "body": { "path": "wasm/9.bin", "sha256": "ORIGINAL_WASM_FUNCTION_BODY_SHA256" }
      },
      "semantics": "字符串重载返回 1。",
      "edit": { "ilOffset": 0, "beforeHex": "16", "afterHex": "17" }
    }
  ]
}
```

- `signature` 使用完整 TypeDef 名称、MethodDef 名称和 CLI 方法签名 blob 的小写十六进制。用 `+` 表示嵌套类型。签名须唯一命中一个带独立 IL 正文的方法。每个方法可声明一段等长字节替换，`ilOffset` 从首条 IL 的位置算起。先核对完整输入 DLL、原字节和编辑范围，再核对完整输出 DLL。共享正文、带额外数据段的目标方法、有签名及非纯 IL 的程序集会被拒绝。
- `wasm.body.path` 相对于清单，文件包含原函数体字节。装配校验体文件指纹，并把方法号、函数号、源段 SHA-256 和审阅后的语义写入回执。拟定清单时需依据原 metadata 和 WASM 核对归属、控制流和目标运行行为。
- 在候选副本中写入同等长度的 IL 字节，程序集和类型元数据保持原样。已有 DLL 必须匹配旧或新哈希，沿用原路径及已有 `.meta` 的完整字节。首次写入时继续使用装配原有的按程序集名生成 GUID 的规则。提供方脚本 fileID 仍从命名空间和类型名计算。回执 `libraries[].patch` 记录清单与输入、输出哈希、MethodDef token、IL 位置、编辑前后字节哈希及已有 `.meta` 的 GUID 和哈希。

### 运行前预测会遇到的缺口

`grea project forecast-unity-gaps --project IMPORTED_PROJECT --output NEW_DIRECTORY [--focus focus.json]` 在 `assemble-unity-sources` 产出并已在 Unity 中导入过的工程上运行（需要 `Library/ScriptAssemblies`）。它用 .NET 自带的 `System.Reflection.Metadata` 读取恢复程序集的 IL，不执行任何代码，建立调用图后列出每个阶段会到达的缺口方法。

- 缺口方法：调用 `GreaGap` 的部分方法体（`root: …` 字符串即根因）、`GREA unrecovered source method` 的未恢复方法体、`Declaration closure` 的仅声明成员；GREA 自身的辅助类型不计。
- 阶段与根：`load` 为资源引用的脚本类型及其可序列化字段类型（`[Serializable]` 类或值类型，公开或带 `SerializeField` 的实例字段）的无参构造、静态构造与 `OnAfterDeserialize` 等；`lifecycle` 为组件的 `Awake`/`OnEnable`/`Start` 等、重写引擎虚方法的方法和实现引擎接口的方法；`frame` 为 `Update`/`LateUpdate`/`FixedUpdate` 等；`--focus` 为 `[{label, type, method}]` 指定的业务入口，每个 `label` 一个阶段。
- 调用边包括 `call`、`newobj`、委托（`ldftn`/`ldvirtftn`）、访问静态字段触发的静态构造和泛型实参中的类型；虚调用按已实例化类型求解（快速类型分析）。
- 输出 `gap-forecast.json`（每个缺口在各阶段的深度、根和最短调用路径；路径上先遇到的另一个缺口记为 `blockedBy`）、`near-gaps.json`（深度不超过 3 且路径上没有其他缺口的项，是一次运行最先遇到的部分）与 `summary.json`。深处的路径会经框架的虚分派扩散到大量类型，只作参考。
- 预测是静态的上界：会列出某些实际不走的分支，平台宿主、网络、资源与着色器问题不在其中，仍需 Player 验证。
