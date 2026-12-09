# JavaScript 代码恢复与审计

> **用途**：说明 JavaScript 来源的全量候选生成、审计口径、宿主与作用域恢复、诊断工程和模块结构合同。  
> **何时阅读**：恢复 JavaScript（含 Cocos Creator 脚本）代码时阅读。  
> **所属技能**：`grea-recover`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 命令与工具

本页涉及的 GREA 入口如下。“说明”列摘自命令帮助、核心操作合同与工具登记（保留英文原文）；参数以 `grea commands <模块> <动作>` 或 `grea system describe-tool` 的实际输出为准。

| 入口 | 类型 | 说明 |
| --- | --- | --- |
| `grea code audit-drafts` | 模块命令 | Audit complete pinned JS-to-C# draft corpora and rank gaps by unique source methods. |
| `grea code draft` | 模块命令 | Export every available source method/function as best-effort C# drafts; type/syntax/API gaps do not gate export |
| `grea code prepare-draft-validation` | 模块命令 | Stage every audited C# draft in an isolated Unity diagnostic project; never adopt into the template. |

适用于已授权的完整 JS 来源代码恢复。先一次性生成范围内的完整候选，再按全量问题的影响范围修复生成器、重新生成并复验。代表性测试用于验证共性转换规则，不替代完整分母；不以小批逐方法采用作为全量生成的前置条件。

## 固定来源和排除范围

`grea code draft --source <源JS> --expected-source <SHA256> --out <新候选目录>` 保留整个源文件，生成完整函数记录及 C# 候选。退出码 1/partial 表示候选仍有待验证内容，不等于执行崩溃或可正式采用。

可选 `--scope-manifest <JSON>` 显式排除已确认的标准库、平台或小游戏代码。结构如下：

```json
{
  "schemaVersion": 1,
  "sourceSha256": "完整源文件SHA256",
  "excludedSpans": [
    {
      "sourceBytes": {"start": 0, "end": 100},
      "sha256": "该UTF8字节区间SHA256",
      "reason": "已核实的标准库模块及其来源证据"
    }
  ]
}
```

区间必须互不重叠且与原字节精确匹配，最多 10,000 段。禁止依据压缩类名、目录猜测或最近的模块标签排除未知业务。完整包裹已排除模块的外层函数不再重复导出，其独立子函数仍逐项核对；排除切穿声明或业务方法包含排除区间时拒绝。报告保留原始总量、范围内总量、排除身份与原因；原 JS 不删除、不执行。与旧 `code-draft` 入口共用实现。

## 全量候选审计

`grea code audit-drafts --manifest <审计请求JSON> --expected-manifest <请求SHA256> --output <新报告目录>` 接受最多 64 个不同来源的完整候选。请求结构：

```json
{
  "schemaVersion": 1,
  "candidates": [
    {"path": "/绝对路径/完整候选", "manifestSha256": "候选manifest.json的SHA256"}
  ],
  "compiler": {
    "references": [
      {"path": "/绝对路径/本地引用程序集.dll", "sha256": "程序集SHA256"}
    ]
  }
}
```

`compiler` 整段可省略。启用时使用本机 .NET SDK/Roslyn，缺失时自动准备固定的 SDK。调用方提供 1–1,024 份固定哈希的项目引用程序集。目标 Unity 的引擎、框架和第三方引用须明确提供，缺引用造成的诊断不能全部归因于业务代码。审计不导入 Unity、不创建假实现来填平编译错误。

审计核对候选拥有的每个文件哈希、唯一来源/函数身份、全量覆盖及“导出 + 排除 = 原始方法总量”。`draft-audit.json` 按不同源方法统计问题 Top 10，同一方法的重复诊断只算一次；不同问题类别间允许重叠。源方法、辅助函数、已证实的类与未知归属文件分别计数。

可选 Roslyn 检查把全部候选放入聚合检查上下文，返回每文件语法诊断及全量语义错误计数；每类最多保留三个示例，计数不截断。该上下文不是已恢复的原程序集划分，不产生通过验收的 DLL。零诊断候选、生成的 `dynamic` 方法、回调委托、undefined→null 近似均不能算方法体行为恢复；Unity 导入、运行、对照和正式采用分别验收。

`compiler.topTen` 单独按编译错误条数、影响文件数和错误码排序，`compiler.summary.totalErrors` 给出全部编译错误总数；CLI 回执对应 `compilerTopTen`、`compilerTotalErrors`。每类还汇总最多十个高频报错 token 及其错误条数/文件数，用于定位共性根因，token 相同不表示源绑定相同。它与顶层按源方法去重的转换诊断 `topTen` 不同：一条源问题可能引出多条编译错误，不能把错误下降数当作恢复方法数；语法错误已包含在编译总数中，不再重复相加。

`compiler.response.semanticFiles` 记录每个报错文件的总量、逐错误码计数和一个定位示例，支持相同来源/引用下逐文件比较增量；全部计数闭合总数，示例限额不减少统计覆盖。

当错误数量下降放缓时，可在同一审计请求中设置 `compiler.profile: true`，复用固定候选，无须重新导出。`compiler.response.diagnosticProfile` 按实际C#语法节点记录错误角色、this接收者、类型/方法符号角色、函数内联标记和生成方法。只统计真实注释标记，源字符串中的相似文本不算标记；无法关联语法节点的标记另计 `unboundMarkerOccurrences`。最多输出50,000组方法/标记诊断，其余条数在 `otherFrameErrors`；每错误码保留200组符号，其余计入 `otherErrors`。这些维度互相重叠，不可相加估计收益。

复盘必须将源函数记录与实际发射位置交叉核对：外围工厂中内联的索引方法可能又作为独立方法生成，导致重复正文及错误this宿主。源记录一条不等于物理正文只有一份。优先恢复模块初始化、构造器/原型/装饰器角色、宿主和闭包环境，再统一发射；不能删除外围工厂及其初始化、副作用，或单纯扣除重复诊断来宣称恢复。以同源全量分母、正确宿主、初始化/闭包行为和原生验收衡量进展，错误码Top10只辅助定位。

每次共性修复后保留旧候选、生成新的完整候选和审计请求。比较同一来源/排除范围/编译引用下的总量与错误变化；记录未解决项，不能靠减少分母、空方法、吞异常或默认返回成功增加采用量。

## 宿主声明和局部变量

生成器根据已证实接收者上的直接赋值恢复字段声明，保留赋值的原方法和执行顺序，不将运行时写入提升到类初始化器。支持字面构造器、原型方法和词法箭头 this；不可变 `var self = this` 别名须具有唯一绑定、无后续重新赋值且引用位于初始化之后。普通嵌套函数的 this、只有读取没有写入的字段、参数遮蔽和重新赋值后的别名都不用于猜测声明。

带原型方法的构造函数与同一绑定的宿主分组共置，未证实继承仍保持未知。`var` 的已知绑定在各自函数入口声明，初始化保留在原分支/循环中；嵌套函数独立处理，不将 `let`/`const` 或未知绑定按 `var` 提升。undefined→null 的近似继续诊断。这些规则只证明声明/作用域有依据，不自动证明整个宿主可用。

同一函数内重复 `var` 共享源绑定；同名参数的 `var` 不重建或清空参数。重复初始化仍作为写入参与可变性判断，不能误当不可变 this 别名。源类型作为静态成员接收者时生成 `Type.Member`，成员尚未恢复的诊断继续保留，不据此创造成员或把构造器值转换为类型值。

声明标识符保留声明时的作用域绑定，函数体引用按函数内作用域解析；例如 `function e(e)` 的构造器 `e` 与参数 `e` 必须是两个绑定，不能让参数遮蔽导致构造器字段失去宿主。this 别名上的未知成员保持实例接收者，不改为类型接收者。

构造器变量被装饰器或后续赋值改写，不影响已证实实例 `this`／不可变别名上的唯一成员拼写映射；外部构造器变量引用、静态 this 和重复成员仍保留不确定性。此规则不表示装饰器、继承或构造调用行为已恢复。`instanceof` 的字面限定名称去掉 C# 类型位置不允许的接收者括号；计算属性与调用表达式不改写成静态类型，目标类型缺失及原型链语义差异仍须验证。

不同词法绑定即使原拼写相同，也可能违反 C# 的嵌套作用域命名规则；局部变量、回调参数和 catch 变量按源绑定 ID 确定性改名，所有引用同步。未知绑定或冲突的显式目标继续诊断，不按文本替换；生成的异常临时变量也避开已有名称和嵌套 catch。

支持在程序级或已证实类工厂内，由未遮蔽 `Object.defineProperty` 定义的唯一字面属性：固定属性名、普通 get/set 函数、固定布尔描述标志。保持原 getter/setter 的函数 ID、正文和源字节哈希，并生成调用原方法的 C# 属性；属性写入不额外推断同名字段。动态安装、重复定义、混合 value 描述、未知闭包和未证实继承继续阻断；enumerable/configurable 与原型语义仍待后续验证。此支持不等于复刻 JS 对象运行时。

## 回调接收者、自由函数与缺省参数

在固定来源内按绑定分析辅助函数的参数引用：回调只经 `call/apply` 使用同一不可变接收者参数调用时，将字面回调中的 this 归属到调用点已证实的宿主，支持嵌套传递及窄形态的迭代器结果回写。回调逃逸、接收者修改、多接收者、arguments/eval 间接访问和未知绑定保持未知。`callbackReceiverContracts` 保留辅助函数源区间、SHA 与参数位置；这只证明接收者关系，不代表异步/Promise/生成器方法已恢复。完整候选中的普通函数值携带独立接收者和参数数组；直接字面函数 `.call(this, ...)` 按已证实合同显式传入接收者，原函数身份继续保留。单方法旧调用未提供共享适配器时保留原近似及诊断。

不使用 this、不捕获数据的顶层函数声明，可生成静态方法并将直接调用按函数绑定连接到目标方法；允许同类自由函数的闭合调用依赖和互递归。该直接静态调用规则不自动填充捕获参数或缺失依赖；嵌套函数值由下述词法闭包规则独立处理。原函数正文仍由同一生成器转换，缺失目标 API 和语义继续报错，不能把调用解析成功称为完整方法可用。

对于函数开头连续的 `void 0 === parameter && (parameter = literal)` 严格缺省判断，只将可证明的末尾参数常量默认值写入 C# 标准 Optional/DefaultParameterValue 元数据，保留原正文与参数类型；不将 dynamic 强行收窄为默认值的类型。不跨越其他副作用、不计算动态默认值、不处理 arguments/eval 敏感函数或新增捕获参数的签名。显式 undefined/null 与 JS 强制转换的旧候选限制仍须验证，不能用补默认返回代替方法体。

## 源函数正常结束

非空函数在源控制流可以正常结束时，JS 产生隐式 `undefined`。生成器只对已分析的块、表达式、变量声明、函数声明、if、return、throw、try/catch/finally 推导结束路径；嵌套函数的返回不属于外层。存在正文遗漏、表达式不支持、恢复异常或未知控制流时不补出口；循环、switch、标签及生成器继续待恢复。

通过该检查的正常结束路径在完整已生成副作用之后显式返回 null，并记录 `source_normal_completion_undefined` 与既有 undefined→null 近似；显式返回值、抛出异常和 finally 路径保持原位。这不是补业务成功值，不会把缺失方法体变成可用实现，也不改变正式采用状态。回归需对照合成 JS 与生成 C# 的副作用、分支返回、异常及 finally，不能仅以 CS0161 减少验收。

## Unity 全量诊断工程

全局且未被局部绑定遮蔽的 `console.log/info/debug/warn/error` 与 `cc.log/warn/error` 可映射到 Unity Debug 对应级别。全部参数先按源顺序各求值一次，再写一条日志；零参数写空消息，单参数保留对象，多参数以空格连接 .NET 文本。日志可用于表达式，其 undefined 返回沿用 null 候选近似。浏览器 printf 占位、对象检查视图和平台全局被运行时改写的行为不等价，记录 `platform_log_arguments_approximation`；未知方法或遮蔽绑定不映射。适配规则的单元日志接收器不是 Unity 验收，需另用真实 Unity Debug API 验证级别、求值顺序和消息。

`grea code prepare-draft-validation --audit <draft-audit.json> --expected-audit <报告SHA256> --template-project <现有Unity工程> --output <新目录>` 将审计中的全部 C# 按哈希放入新的 `UnityProject/Assets/Game/Scripts/Domain/RecoveredCandidates`，复制模板的 Packages/ProjectSettings，并增加一个独立 Editor 编译结束探针。源项目不写入，不复制场景、Prefab、存档或业务资源；不存在靠宏排除候选或自动填充 API 空壳。模板含嵌入包或 `file:` 依赖时需要先明确依赖搬迁，工具拒绝猜测。

准备命令不启动 Editor，也不报告测试通过。使用模板固定版本的 Unity，显式指定输出的 `UnityProject`，通过 `-executeMethod Grea.Validation.DraftCompilationGate.Run` 执行原生编译探针。需要同时保留 Unity 退出码、Editor 日志和项目根的 `native-result.json`；没有原生成功回执不能因进程退出或目录存在报告通过。该探针不运行原游戏方法，编译通过也不能替代 Play Mode、业务行为及正式工程集成测试。

若实际 Editor 编译缺少 dynamic 绑定器，可显式加 `--dynamic-binder`：全部候选仍原样保留，放入 `Grea.Recovery.Candidates` 程序集，仅在该程序集目录生成 `csc.rsp` 的 `-r:Microsoft.CSharp.dll`。不复制二进制、不更改 API 兼容级别、不向 Assets 根目录写全局 rsp；全局引用可能与包/Editor 自有的程序集版本冲突。需要其他 Unity 包程序集时，以可重复的 `--assembly-reference Unity.ugui` 等真实程序集名明确提供，最多64个且不能重复；不用文件路径或自动猜依赖。旧调用默认保持原程序集模式。使用前参照 [Unity 额外程序集引用说明](https://docs.unity3d.com/cn/6000.0/Manual/dotnet-profile-assemblies.html)，并在对应 Editor 实际复验；这不证明 Player/IL2CPP/AOT 支持 dynamic。

即使 Roslyn 仍有错误，也可创建该独立诊断工程核实 Unity 的真实失败；这不属于正式采用。正式工程只接收通过适用编译和行为门的代码，保留完整候选分母与未通过项，不能将部分采用冒充全量接入。

## 模块结构、函数值与构造合同

完整导出附带 `moduleRecoveryPlan`，指向按源 SHA 固定的 `module-recovery-plan.json`。清单覆盖原始函数角色、模块、词法环境、按原顺序排列的初始化、依赖组、计划生成位置和渲染器记录的位置。被排除或跨排除边界的记录仍保留范围状态；跨边界初始化不可直接采用。角色/依赖清单不是编译或运行回执，渲染器位置数也不等于实际正文副本数：表达式重复展开须用 `compiler.profile: true` 的真实 C# 语法标记复核。

普通函数值使用共享 CLR 调用适配器，保存创建时的词法捕获、独立 this、参数数组和函数对象身份；函数声明在同一函数入口先建立全部槽位，再初始化正文，支持前向调用与互递归。箭头保留外层 this/arguments；命名函数表达式保留自身引用。`call/apply/bind` 的参数按原数组传递，不借用 C# params 自动展开语义。简单对象的数据属性使用共享存储，点访问和索引访问一致，对象方法调用传入原接收者，用户属性不能意外访问 CLR 的 Count/Keys/ToString 等实现成员。已恢复的数据属性可沿显式构造原型查找；原生引擎继承、非严格全局 this 及未证实的目标 API 仍是独立缺口；不把这些适配器当作完整 JS 引擎。

已证实由不可变绑定初始化的普通对象，其索引方法若已在词法宿主内生成，可只保留该处正文及原初始化顺序，记录 `indexedObjectMembersEmbedded`；不会另复制为静态 C# 类方法。其他类工厂、继承与未知宿主不套用此规则。零参数且只返回 this/原始值的源构造器可生成调用原正文的原生构造入口；有参数、返回替换对象、捕获依赖或正文缺口的开放合同保留阻断，不能留下 C# 隐式空构造器伪装实现。原始构造正文、失败原因和生成入口分别记录。

真假值与逻辑短路共用语义适配，保留原操作数、求值次数和右侧惰性求值；不通过 CLR 的自定义 bool/相等运算符判断对象真假。辅助源码单独列在 `expressionAdapters`，恢复源函数计数为零；不是新增游戏方法。规则验收至少覆盖合成 JS/C# 行为差分、完整源身份与副本核查、全量编译及隔离 Unity Play Mode。合成规则通过不代表原游戏、Player/AOT 或整个候选可正式采用。

完整候选中，普通标识符形参的声明和已映射调用共享显式参数数组合同，保留缺省/额外参数及“数组作为一个参数”。只有实际读取隐式 arguments 的函数才建立参数对象；箭头读取计入外层，普通函数另建帧，length 不可枚举。未适配的普通函数不能借用外层 this/arguments，其访问明确阻断。参数与 arguments 的非严格别名、callee/caller 仍未闭合。

当构造器及原型成员完整保留在同一词法正文中，支持的普通标识符参数函数可生成带源接收者的 CLR 函数值，保持共享捕获和工厂初始化顺序；new 创建独立对象，执行原构造正文，并遵守返回对象替换实例、返回原始值保留实例的规则。原型数据属性沿原对象链查找，写入实例自身；源构造函数与原型函数正文仍各保留源 ID。对应索引成员不再复制成另一份 C# 方法，分别记录 indexedLexicalConstructorMembersEmbedded 和 emissionContract；未知构造形态不套用唯一正文结论。此处是词法构造合同，不是 Unity 原生组件继承，也不消除未闭合的装饰器、模块入口、外部捕获或描述符依赖。

compiler.profile 开启时，审计还将固定的源函数映射与真实 C# 方法声明、语法注释标记逐一连接，输出 compiler.sourceEmission：重复函数、额外正文、缺失正文、未知标记和未绑定标记均可见。新候选的独立方法也携带源标记；旧候选按固定文件、宿主和方法声明核对。正文唯一不代表无遗漏或可运行，降级抛错的正文继续保留其原质量状态。

源命名空间参数和局部对象上的方法赋值保留为值操作，不改成静态 CLR 类；同一词法正文中已经生成的索引函数只保留一份，计入 indexedLexicalValueMembersEmbedded。普通嵌套函数的 this 不会让外层纯辅助函数误失去静态调用资格；箭头仍计入外层。动态 switch 使用一次判别值、按源顺序求值的严格匹配和带标签的 CLR 块，保持默认分支位置、贯穿执行、内层循环 break 与外层 continue。严格相等保留原始值类型与对象身份，不调用 CLR 自定义相等操作符。

同一候选的共享适配器用独立值区分 undefined 与 null，覆盖缺省参数、缺失数据属性、未初始化 var、裸 return、正常结束和 void 的结果；typeof 保留原始值与函数的源类型标签，求值一次。宽松相等支持 nullish、布尔和十进制数值/字符串比较。对象到原始值、非十进制字符串转换、目标数字溢出未获验证时明确抛错；跨候选适配器的值互通、数组空位、Symbol/BigInt、未知全局 typeof 与其他算术转换仍未闭合。旧的无共享适配器调用保留既有 null 近似诊断。规则测试的 JSON 比较仅在测试边界按源 JSON 的数组 null/对象省略规则归一化，不改变生成代码的值身份。

不可变类绑定的直接标识符别名按绑定 ID 追踪到同一宿主，成员访问与已证明构造器的实例成员共用名称合同。别名链的声明字节及 SHA 保留在 draftSymbols.classAliases 和模块计划的 bindingAliases；变更过的绑定、前向数据初始化、循环和未定来源不按类合并，词法正文内的别名仍是原值与原赋值。普通值传递不改写成 CLR 类型。类工厂的结果绑定也进入依赖图；这些身份边只连接候选，initializationStatus 仍为 source_assignment_not_adopted，不能代替模块入口顺序或构造行为验收。

全量导出对原先因 AST 规模被展开的大模块尝试分段生成：静态解析器按固定函数 ID 输出模块自身绑定、父模块、逐条原始语句及字节哈希，选中的子模块以引用传递。生成器为每次调用创建独立 CLR 环境，父子闭包共享准确绑定的存储；先初始化提升的函数声明，再依原顺序执行语句。初始化方法按文件分块，整组环境作为一个再生成单元；已在环境内生成的函数和字段赋值不重复写入独立类文件，源类身份和诊断仍保留。报告的 moduleEnvironments 指向固定哈希的分段、环境和排除证据。

跨排除边界只拆分可证明连续求值的表达式逗号链和 var 声明，保留各业务片段的原顺序；未知混合控制流在原位置明确抛错，不复制被排除的函数正文。异步/生成器、块级声明、非末尾返回、不明确存储及跨未选择父函数的闭包拒绝环境生成，原完整候选仍保留并记录 module_environment_unresolved。共享状态、this/arguments、独立调用、父子闭包、构造和异常中断须分别验证；分块文件、静态覆盖或规则通过不等于外部 API 已适配、真实游戏模块可运行或正式采用。

未遮蔽的全局 `Object` 生成有稳定身份的 CLR 函数值，支持普通源对象/函数的 `create`、`defineProperty/defineProperties`、描述符读取、键/值/项枚举、`assign`、原型读取与设置、`is/hasOwn` 和冻结/封闭状态。数据与访问器描述符保留标志，继承的 getter/setter 收到实际接收者；不可配置/不可写变更执行相应检查，`defineProperties` 先验证全部描述符再写入。对象字面量定义自身属性，不能误触发原型 setter；`assign` 则按读取、写入顺序调用 getter/setter。规则依据 [ECMAScript Object 合同](https://tc39.es/ecma262/multipage/fundamental-objects.html#sec-object-objects)，只执行生成的 CLR 方法，不求值原 JS。

工厂调用、条件或逗号表达式返回的构造器通过同一构造合同执行，保留工厂、参数、构造正文的副作用顺序；局部及模块构造值的 `instanceof` 按实际原型链判断，包括 null 原型。原始值一元正负号使用 binary64 转换并保留负零；描述符不变性与 `Object.is` 区分正负零并正确处理 NaN。对对象的数值强制转换、Symbol/BigInt、特殊数组/原生对象描述符及原型变更、非严格写入失败、完整装箱对象行为仍有未闭合合同；适配器明确拒绝不支持的操作，不能用编译错误减少代替这些行为验收。普通源对象的描述符支持也不自动扩展前述静态 C# 属性提升规则。

原始值的 `~`、`&/|/^`、`<</>>/>>>` 经过 32 位取模转换及移位量屏蔽，保留左右求值顺序、符号及无符号结果；复合赋值和对象强制转换仍按各自未闭合合同处理。已有 `cc.v2(x,y)`、`cc.v3(x,y,z)` 数值转换显式缩窄为 Unity 的 float 分量，按原顺序求值一次；参数缺省、向量拷贝重载及其他引擎接口仍单独报告，不能从数值构造通过外推节点或组件恢复。

## 全局环境、语言内建与宿主对象

未声明的源标识符在运行时查找全局对象。`typeof <名称>` 在名称缺失时得到 `"undefined"`，其余读取抛出源 `ReferenceError`。严格模式下给缺失名称赋值同样抛出 `ReferenceError`，非严格模式下赋值可以创建全局属性。严格性来自当前脚本、函数的指令序言或类体，可由嵌套函数继承。脚本顶层的 `var`／函数声明解析为全局对象属性。位于排除范围内的模块级 `var` 保留初值为 `undefined` 的存储槽。

数组空位和显式写入的 `undefined` 具有不同的属性身份。`Object.keys` 和 `forEach` 跳过空位，`map` 在结果里保留空位。`find`、`findIndex`、`findLast`、`findLastIndex` 按调用开始时的长度访问每个索引，在每次回调前读取当时的值。Promise 执行器的第一次 `resolve` 或 `reject` 决定结果，即使第一次 `resolve` 需要等待另一个 Promise 或 thenable，后续调用或执行器抛错也不会改变该结果。

支持文件内置语言库的 CLR 实现，不执行源文本：`Array`、`String`、`Number`、`Boolean`、`Symbol`、`Math`、`JSON`、`Date`、`RegExp`、`Promise`、`Map`／`Set`／`WeakMap`／`WeakSet`、`ArrayBuffer`／类型化数组／`DataView`、`Error` 及其子类、`Reflect`、`console`、`parseInt`／`parseFloat`／`isNaN`／`isFinite`、URI 编解码和定时器。数组字面量生成 `<运行时>Array`（继承 `List<dynamic>`，成员、下标和调用走源原型链）；`+ - * / %` 与关系比较经运行时按源数值与字符串规则求值，32 位整数溢出提升为 binary64；`throw` 保留被抛值身份，`catch` 取回原值，CLR 异常以源 `Error` 对象呈现；带标签的 `break`／`continue` 以唯一 CLR 标签落地；对象字面量的访问器、计算键和展开按源顺序定义。

引擎与平台对象（引擎命名空间、小游戏接口、SDK）不属于语言库。宿主在进入生成代码前登记：

```csharp
Values.DefineGlobal("engineNamespace", hostObject);           // 任意 CLR 对象或源对象
Values.DefineGlobal("nativeCall", Values.HostFunction(1, (receiver, args) => result));
```

可用 `new` 构造的宿主类实现 `I<运行时>Constructor`（`Construct` 与 `HasInstance`）。未登记的名称在运行期抛出源 `ReferenceError`，不生成空实现；登记了多少宿主接口、每个接口是否与来源一致，属于采用与原生验收，不由编译通过证明。

Promise 反应和定时器由宿主推进：`Values.RunJobs()` 清空 Promise 作业队列，`Values.Tick(毫秒)` 推进宿主时间并按到期顺序执行定时器。Unity 中挂接一次支持文件内的 `<运行时>Driver` 组件，它每帧调用 `Tick` 并把 `console` 输出接到 `UnityEngine.Debug`。`Math.random` 与当前时间可分别由 `RandomSource`、`ClockSource` 注入，用于确定性验收。生成代码依赖 `dynamic`，目标 Player 须使用 Mono 脚本后端。

已知偏差须逐项验收，不能由编译或差分夹具外推：迭代器协议以数组快照近似（`keys/values/entries` 返回数组，`for-of` 支持数组、字符串、Map、Set 与类数组）；内建类型的源子类化不保留特殊实例；模式语法转换到 CLR 引擎，粘性匹配与后行断言细节可能不同；区域相关格式使用固定格式；字符串按下标读取经 `Index` 得到单字符字符串，直接对 CLR 字符串做动态下标仍得到 `char`。差分夹具只证明所列用例与 Node 一致。

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| Roslyn | C# 编译与语义分析 | <https://github.com/dotnet/roslyn> |
| .NET SDK | C# 构建与辅助工具运行 | <https://dotnet.microsoft.com/download> |

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。
