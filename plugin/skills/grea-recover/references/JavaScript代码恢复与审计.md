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
| `grea code extract-js-methods` | 模块命令 | Extract byte-verified assigned JavaScript methods from indexed Cocos modules. |
| `grea code prepare-draft-validation` | 模块命令 | Stage every audited C# draft in an isolated Unity diagnostic project; never adopt into the template. |

适用于已授权的完整 JS 来源代码恢复。先一次性生成范围内的完整候选，再按全量问题的影响范围修复生成器、重新生成并复验。代表性测试用于验证共性转换规则，不替代完整分母；不以小批逐方法采用作为全量生成的前置条件。

## 全工程原生重构导出

每次执行前说明输出的绝对路径和本轮验证目的。可运行交付使用 `--runtime-project` 指定已采用的完整 Unity 客户端。打开输出下的 `Unity/` 即可编辑代码和场景。`AgentSource/` 保存输入指纹、完整原始脚本、C# 草稿、启动和调用证据，供后续重构查阅。

```sh
grea code export-refactor-project --candidate "$CANDIDATE" --expected-candidate "$MANIFEST_SHA256" --runtime-project "$PLAYABLE_UNITY_PROJECT" --output "$EXPORT_DIRECTORY" --purpose "$VERIFICATION_PURPOSE"
```

可运行模式保留客户端的 `Assets`、`Packages`、`ProjectSettings`、场景、资源 GUID、业务代码及仍然在用的兼容实现。先在输入工程中准备目标平台运行所需的本地服务载荷。导出保留文件执行权限，并拒绝指向工程外的本地包依赖。回执记录输入工程路径、逐文件清单摘要和启用场景。要验收独立运行，将 `Unity/` 单独放到隔离目录，使用工程指定的 Editor 构建目标 Player，再从真实入口验证业务结果。

仅需原生视图脚手架时显式使用 `--scaffold-only`。此模式生成能确定类型的视图绑定，启动和业务流程仍待实现。两种模式均核对全量来源函数、草稿路径及文件身份。回执的 sourceBindingInventory 统计归一化组件逐实例清单。exactSourceBindings 只表示与唯一来源代码区域匹配。无匹配（可含 SDK 内置组件）和多候选保留在 component-code-bindings.json 的 unmatched；旧候选没有该分母时相关数量为 null。runtimeCallersVerified 为 null、nativeAdoption 为 not_verified 表示尚未核验实际调用和原生接管。导出回执和实际游戏运行的验收结果分别记录。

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

## 从已导出包绑定原方法

`grea code extract-js-methods --package <转换所得UnityProject> --selection <方法选择.json> --out <新目录>` 从代码索引定位模块，用 Acorn 提取唯一的成员函数赋值。可用 `--expected-index` 固定代码索引的 SHA256。选择文件按希望输出的顺序列出模块、成员、工厂名和工厂参数。

```json
{"schemaVersion":1,"methods":[{"module":"chunks:///_virtual/Example.ts","member":"onReady","name":"BindOnReady","parameters":["events"]}]}
```

生成的 `methods.js` 保留函数表达式的原始字节，把宿主传入的词法依赖声明为外层工厂参数。`source-methods.json` 记录原文件、模块、原文件中的 UTF-8 起点、字节数、模块和方法摘要。对于同模块多个同名成员，命令报出歧义。将输出 JS 和回执的 `sourceSha256` 交给 `grea code draft`，编译生成物并从真实入口验证宿主绑定。通过 MCP 使用 `run_tool`，选择 `tool_id=code` 并传入同一动作和参数。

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

Creator 3 的 `System.register` 工厂若包含生成器，转换器可使用已安装的 Cocos Creator 3.8.8 附带的 Babel 工具链做静态降级；其他安装位置可用绝对目录 `GREA_BABEL_MODULES` 指向包含 `@babel/core`、`@babel/plugin-transform-regenerator`、`@babel/runtime`、`regenerator-transform` 和 `regenerator-runtime` 及许可的 `node_modules`。生成候选保存输入、变换结果、source map、提供者版本与文件哈希，以及实际使用的运行时源码和许可。未找到完整工具链时，该模块保留为待处理；生成和编译记录不等于游戏行为已验证。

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

超过 8 MiB 的整包 JS 使用独立的大脚本解析预算。来源身份已固定的包模块初始化片段采用有界的一百万节点生成预算，使大型嵌套表达式中的词法绑定冲突仍可在生成前识别；超过预算的片段保留诊断，不能据此认定编译或行为通过。`grea code draft` 和整包转换共用生成器；可按源文件比对 `functionRecordsInGraph`、`functionsMapped` 和 `methodsNotEmitted`，类工厂与外层容器另有计数。编译结果与运行绑定分别验收。

全量导出对原先因 AST 规模被展开的大模块尝试分段生成：静态解析器按固定函数 ID 输出模块自身绑定、父模块、逐条原始语句及字节哈希，选中的子模块以引用传递。生成器为每次调用创建独立 CLR 环境，父子闭包共享准确绑定的存储；先初始化提升的函数声明，再依原顺序执行语句。初始化方法按文件分块，整组环境作为一个再生成单元；已在环境内生成的函数和字段赋值不重复写入独立类文件，源类身份和诊断仍保留。报告的 moduleEnvironments 指向固定哈希的分段、环境和排除证据。

跨排除边界只拆分可证明连续求值的表达式逗号链和 var 声明，保留各业务片段的原顺序；未知混合控制流在原位置明确抛错，不复制被排除的函数正文。异步/生成器、块级声明、非末尾返回、不明确存储及跨未选择父函数的闭包拒绝环境生成，原完整候选仍保留并记录 module_environment_unresolved。共享状态、this/arguments、独立调用、父子闭包、构造和异常中断须分别验证；分块文件、静态覆盖或规则通过不等于外部 API 已适配、真实游戏模块可运行或正式采用。

共享对象运行时提供 `Object.prototype.__proto__` 的非枚举、可配置访问器。普通来源对象、函数和 Promise 可读取原型或按来源规则设置已支持的对象／函数原型；自身同名属性、空原型、无效原始值、循环和不可扩展对象分别处理。数组等特殊对象的原型写入和原生宿主对象仍须单独验证。

未遮蔽的全局 `Object` 生成有稳定身份的 CLR 函数值，支持普通源对象/函数的 `create`、`defineProperty/defineProperties`、描述符读取、键/值/项枚举、`assign`、原型读取与设置、`is/hasOwn` 和冻结/封闭状态。数据与访问器描述符保留标志，继承的 getter/setter 收到实际接收者；不可配置/不可写变更执行相应检查，`defineProperties` 先验证全部描述符再写入。对象字面量定义自身属性，不能误触发原型 setter；`assign` 则按读取、写入顺序调用 getter/setter。规则依据 [ECMAScript Object 合同](https://tc39.es/ecma262/multipage/fundamental-objects.html#sec-object-objects)，只执行生成的 CLR 方法，不求值原 JS。

工厂调用、条件或逗号表达式返回的构造器通过同一构造合同执行，保留工厂、参数、构造正文的副作用顺序；局部及模块构造值的 `instanceof` 按实际原型链判断，包括 null 原型。原始值一元正负号使用 binary64 转换并保留负零；描述符不变性与 `Object.is` 区分正负零并正确处理 NaN。对对象的数值强制转换、Symbol/BigInt、特殊数组/原生对象描述符及原型变更、非严格写入失败、完整装箱对象行为仍有未闭合合同；适配器明确拒绝不支持的操作，不能用编译错误减少代替这些行为验收。普通源对象的描述符支持也不自动扩展前述静态 C# 属性提升规则。

原始值的 `~`、`&/|/^`、`<</>>/>>>` 经过 32 位取模转换及移位量屏蔽，保留左右求值顺序、符号及无符号结果；复合赋值和对象强制转换仍按各自未闭合合同处理。已有 `cc.v2(x,y)`、`cc.v3(x,y,z)` 数值转换显式缩窄为 Unity 的 float 分量，按原顺序求值一次；参数缺省、向量拷贝重载及其他引擎接口仍单独报告，不能从数值构造通过外推节点或组件恢复。

源对象的点属性名如果不能直接作为同名 C# 标识符（例如含 `$`），共享适配器保留原始属性键；读取、赋值、自增和复合赋值不会与规范化后的其他键合并。方法调用先各求值一次接收者和属性，再按来源顺序求值参数，并将原接收者作为 `this`。已明确映射到原生类型的成员仍按其宿主合同处理；该规则不代表任意平台 API 已实现。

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

已知偏差须逐项验收，不能由编译或差分夹具外推：Map、Set 及其 `keys/values/entries` 支持可持续调用的迭代器和 `Symbol.iterator`，迭代期间能观察追加与删除。数组和数值类型化数组的 `keys/values/entries` 每次调用 `next()` 时读取当前元素。内建类型的源子类化不保留特殊实例；模式语法转换到 CLR 引擎，粘性匹配与后行断言细节可能不同；区域相关格式使用固定格式；字符串按下标读取经 `Index` 得到单字符字符串，直接对 CLR 字符串做动态下标仍得到 `char`。差分夹具只证明所列用例与 Node 一致。

`Array.prototype.sort` 可借给普通对象，按接收者的 `length` 和实际存在的索引排序。缺少 `length` 的对象按空集合处理。稀疏索引、继承索引和不可删除属性遵循排序时的读取、写回和删除顺序。

`Object.freeze` 可冻结来源数组，保留数组身份、空槽、浅层引用及只读属性描述符；通过数组写入或变更方法修改会被拒绝。严格模式下对不可删除数组元素的 `delete` 抛错仍需单独恢复，特殊数组的完整描述符操作也不由此推定通过。

九种固定长度数值类型化数组共享 `%TypedArray%` 原型和 `from/of` 工厂。默认 `sort` 就地按数值稳定排序，`NaN` 排在末尾，负零排在正零前面。`toSorted` 返回同元素类型的新视图，`subarray` 共享字节缓冲区，`copyWithin` 保留重叠区间的原始字节。BigInt、Float16 和可变长度或可分离缓冲区另需验证。

仓库维护时运行 `python -m pytest -q tests/recovery/code/js/test_typed_array_test262.py`。固定版本的 Test262 原文及 harness 随测试提供，每个用例在普通和严格模式下各交给 Node 和生成的 C# 执行一次。设置 `GREA_TEST262_JINT=1` 可以用 Jint 4.18.0 再核对同一批断言，需要 .NET 8 和 NuGet 包。

### 宿主接口面清单

每次 `grea code draft` 在候选里写出 `Analysis/Code/Drafts/<来源>/host-surface.json`，并在 `csharp-drafts.json` 的 `hostSurface` 给出摘要。它统计范围内代码对“未声明标识符”的全部引用，按成员路径（最多四段，如 `engineNamespace.director.getScene`）和用法（`read`／`call`／`new`／`write`／`typeof`）计数；经 `window`、`self`、`global`、`globalThis` 访问的成员按同名全局计。支持文件已安装的语言库名称标为 `languageLibrary`，其余即宿主必须登记的名称：

- `totals.hostNames`／`hostPaths`／`hostReferences` 给出宿主绑定的规模，`excludedReferences` 是排除范围内被略过的引用数。
- `globals[].members` 逐路径列出引用数与用法（每个名称最多 2,000 条），用来决定宿主适配先做哪些接口、哪些可以整体登记为一个 CLR 对象。

清单是静态计数：计算成员（`host["name"]`）、存入变量后的别名和通过返回值继续调用的成员不展开，因此它是宿主接口的下限而不是完整合同。它不判断某个接口在目标引擎里应如何实现，也不证明登记后行为一致。

### 在 Unity Mono 中加载 Creator 2.4 注册代码

`grea code draft --source <源JS> --expected-source <SHA256> --host-profile cocos-2.4-registration --out <新目录>` 会随 C# 候选生成注册宿主。未指定该参数时沿用通用草稿入口。通过 MCP 调用 `run_tool` 时选择 `tool_id=code`，把 `draft` 和同一组参数传入 `arguments`。

常规 `grea source convert --source-family cocos --target unity6` 从启动场景定位所属 bundle，在其目录中寻找带有顶层工厂和末尾字面量 `require` 的脚本。唯一匹配的来源会写入候选清单的 `sourceStartup`，其中包含入口的字节区间、SHA-256、工厂和场景身份。Unity 工程内的 `Assets/Game/Scripts/SourcePackage` 包含可编辑的完整 C# 和独立程序集。默认桌面 Player 在首场景激活前安装宿主、打开应用存档并执行该入口。Player 日志记录入口、注册数、返回或中断原因，以及实际首场景。

常规原生导入保存整个候选。需要先运行首场景时，在同一完整候选的独立副本上用 Unity `-batchmode -projectPath <副本> -executeMethod Grea.GreaRecoveryImporter.ImportLaunchSceneBatch`，让 Editor 保存并重开启动场景，写入默认构建列表。该入口要求清单提供 `sourceStartup.launchImportPlan`，只处理启动图和它引用的资源，产物记录在 `Analysis/Readback/launch-scene-readback.json`。

Creator 2.4 和 3.8 整包 Unity 桌面宿主支持异步 `XMLHttpRequest`，包括请求头、响应状态、超时、取消和文本／JSON／ArrayBuffer 响应。2.4 的 `cc.loader.getXMLHttpRequest()` 使用同一构造器。可通过 `GREA_RECOVERY_HTTP_ORIGIN` 为 Player 设置一个实际允许的 HTTP 或 HTTPS 来源，或由应用在启动前调用 `CreatorHttpRequests.SetApplicationTransport` 接入自有服务。请求没有对应传输时会触发 `error` 和 `loadend`。直连不会自动跟随重定向。

两个桌面宿主也提供 `WebSocket`，支持子协议、状态常量、文本和二进制消息、事件监听及关闭握手。按 Creator 原生宿主的约定，二进制消息的 `event.data` 为 `ArrayBuffer`。使用 `GREA_RECOVERY_WEBSOCKET_ORIGIN` 指定允许直连的单个 WS 或 WSS 来源，也可以在启动时调用 `CreatorWebSockets.SetApplicationTransport` 接入应用自己的 WebSocket 服务。缺少对应传输时依序触发 `error` 和 `close`。

Creator 2.4 和 3.8 桌面启动宿主提供 `cc.sys` 的平台、语言、网络、电量、系统时间、安全区和对象有效性接口。3.8 模块可直接导入 `sys`，并使用其枚举和与 `window.localStorage` 共用的持久存储。安全区使用当前窗口及来源视口的坐标。

世界空间 Canvas 的投影相机会跟随 Canvas。来源 Widget 在首帧更新位置后，视口中心和已实例化的 UI 仍保持对齐。

Widget 以 Creator 场景为目标时使用来源视口的边界。嵌套 Widget 首次对齐和窗口尺寸变化时先更新父级布局。整包启动场景保存并重开 Unity EventSystem，旧导出可以在启动时补建。`cc.Button` 以按钮节点的矩形接收点击，视觉过渡仍可指定其他节点。验收以真实指针输入触发来源回调为准。[Creator 2.4 Button](https://docs.cocos.com/creator/2.4/api/en/classes/Button.html)

Creator 2.4 的 `cc.systemEvent` 和 3.8 的 `input` 通过 Unity Input Manager 派发键盘事件。按版本提供 `EventKeyboard`、按键值和事件类型，3.8 另有按住事件。常规 Unity 导出默认启用 Input Manager，为场景的 uGUI 输入模块提供相同的输入来源。

两个版本的 `Vec2` 和 `Vec3` 都提供常用算术、点积和叉积、插值、比较、长度及归一化。2.4 的 `sub`、`mul`、`scale` 等方法返回新值或写入指定 `out`。3.8 的对应实例方法按该版本约定更新接收对象，诸如 `length()` 的调用保留原始接收对象。

桌面宿主在 Unity 帧循环推进 Creator Tween 的 `to`、`by`、`set`、`delay` 和 `call`，支持数值与向量通道、命名和自定义缓动、属性级覆盖、`progress` 与 `onUpdate`。3.8 另外支持该版本的 `onStart` 和 `onComplete`。

Creator 2.4 的 `cc.director.getCollisionManager()` 使用 Unity Collider2D 计算盒形、圆形和多边形的重叠。启用后按原始分组矩阵派发进入、持续和退出回调，并发布碰撞器的世界几何。3.8 保留用于物理系统的 Collider2D 类型入口。

Creator 2.4 的 `cc.audioEngine` 用 Unity AudioSource 播放恢复的音频资产。宿主提供音乐和音效的音量、暂停与继续、循环、跳转播放位置、结束回调和资源实例上限。Creator 3.8 通过该版本的 `AudioSource` 组件接入。

使用 Spine 4.3 运行时提供方时，两个版本的 `sp.Skeleton` 都从加载的骨骼资源查询动画名称和时长。spine-unity 4.3 把渲染（`SkeletonGraphic`）和动画（`SkeletonAnimation`）拆成两个组件，驱动在同一节点上配套创建，源码时钟通过手动更新推进。`findAnimation` 和播放轨道引用同一个动画对象，`setMix` 的过渡时长仅作用于当前骨骼实例。

整包导入的 Spine 骨骼按 `SkeletonGraphic` 的 Canvas 像素单位转换。默认 Canvas 的每单位参考像素是 100，导入比例为 0.01。已有 `.creatorspine` 资产在导入器版本更新后自动重导。画面验收记录实际网格尺寸和 Player 帧。[Spine 4.3 SkeletonGraphic 实现](https://github.com/EsotericSoftware/spine-runtimes/blob/4.3/spine-unity/Assets/Spine/Runtime/spine-unity/Components/SkeletonGraphic.cs)

来源 `sp.Skeleton.premultipliedAlpha` 为 `false` 时，运行端选择直通 Alpha 贴图的材质变体。该材质在混合前乘入贴图 Alpha，并让 CanvasGroup 的透明度同时作用于颜色。整包导入保存可供 Player 构建收集的材质引用。[Spine CanvasGroup 材质与顶点颜色](https://esotericsoftware.com/spine-unity-main-components#CanvasGroup-alpha)

`cc.Sprite.spriteFrame` 为空时保留来源组件的启用状态，并暂停原生图形绘制。赋值后由实际资源和组件状态决定显示。Creator 2.4 的 Label 子类可以使用来源 Label 的渲染生命周期，并通过序列化字体字段恢复位图字形。

在 `csharp-drafts.json` 中读取 `namespace`、`expressionAdapters[0].path` 的类名和 `hostProfile.targetClass`。同一源文件中，每个可恢复的顶层字面量 `define("路径", function (...) {...})` 都在 `hostProfile.rootFactories` 列出来源包名 `packageId`、函数身份 `sourceId` 和生成类 `targetClass`。运行端编译该候选的所有 C# 后先登记这些工厂，再加载目标包。下例的三个类名对应报告中的类，包名取自对应行。

```csharp
var profile = Registration.InstallForSource(development: false, debug: false, isBrowser: false);
Values.DefineModule("pkg/value.js", ValueFactory.Create());
Values.DefineModule("pkg/main.js", MainFactory.Create());
object exports = Values.RequireModule("pkg/main.js", null);
profile.Finish();
```

编译标志取自来源启动脚本，平台取自实际目标。省略标志会保留调用方已有的配置。运行端可通过 `Values.BindHostPath("cc.sys.platform", platformId)` 等入口提供设备值，确认目标带有 Spine 时可传 `includeSpine: true`。每份来源候选拥有自己的模块缓存。相对路径按发起调用的包解析，循环依赖可以看到正在初始化的 exports，成功加载后再次 require 返回同一份 exports。失败的工厂会在下次 require 时重新运行，已发生的全局写入和事件订阅遵循来源代码的副作用。

`profile.Scripts` 保存实际注册到的类、类名、基类、属性和装饰器元数据。组件的 `Uuid` 可与解码后场景或 Prefab 的 `__type__` 对照，再通过 `cc.js._getClassById` 查回实际类。`Module` 只取来源模块显式提供的 `id`。脚本中的 `cc.game.on` 和 `once` 可以登记监听，目标宿主实际发出对应的 `emit` 才会执行回调。`cc.Assembler.register` 保留组件与 assembler 的关联。

默认 Player 在 `BeforeSceneLoad` 加载来源主包。来源场景就绪后，宿主按注册 UUID 构造组件，接回已保存的字段，再派发 `cc.Director.EVENT_BEFORE_SCENE_LAUNCH`。监听器收到与 Unity 场景根节点绑定的 `cc.Scene`。随后 `cc.director.getScene()` 返回同一实例，宿主激活根节点，并在激活结束后派发 `EVENT_AFTER_SCENE_LAUNCH`。原始节点、跨组件字段和 `getComponent` 返回值共享实例身份。

来源 `cc.Canvas` 在运行时创建时也需要 Unity 的图形射线组件，才能让来源节点和按钮进入普通 EventSystem 输入路径。组件绑定会保留已有射线组件及其启用状态，仅在缺失时补齐；已有场景和动态创建场景均须在实际 Player 中验证命中及虚拟输入。射线命中或按钮收到点击不代表来源回调、平台服务或游戏业务已经完成。

激活时，`__preload` 按来源节点及组件顺序执行。`onLoad` 和 `onEnable` 分批按执行优先级派发。活动节点上的停用组件可以完成加载，启用后才进入帧调度。`start` 每个实例执行一次。每帧按 `update`、动作和组件计时器、`lateUpdate` 推进。停用会触发 `onDisable` 并暂停计时器，重新启用恢复调度。已加载的组件在销毁时接收一次 `onDestroy`。运行日志保留组件身份、出错的回调与来源异常。验收时同时核对回调顺序、节点启停、事件订阅和原生文字或几何变化。[Creator 2.4 生命周期回调](https://docs.cocos.com/creator/2.4/manual/zh/scripting/life-cycle-callbacks.html)

Creator 3 的 `cc.Director.instance` 与 `cc.director` 指向同一实例，`getScheduler()` 返回帧调度器。已接入按优先级执行的 `scheduleUpdate`／`unscheduleUpdate`、定时回调的 `schedule`／`unschedule`、目标暂停和恢复、目标内全部取消、查询与时间缩放；在组件 `update` 与 `lateUpdate` 之间推进。来源目标须有 `uuid` 或 `id`，也可调用 `Scheduler.enableForTarget`。定时器首帧初始化，重复次数、延迟与回调接收者按来源行为处理。批量暂停全部目标等其他 Scheduler API 仍需单独实现和验证；该适配不表示游戏已经运行通过。

Creator 3 来源中，`cc.internal.SpineSkeleton` 和 `cc.internal.SpineSkeletonData` 分别与 `cc.sp.Skeleton` 和 `cc.sp.SkeletonData` 共用类型身份，使继承内部组件类型的来源脚本仍能接到同一原生 Spine 适配器。类型身份与组件挂接不代表骨骼资源和动画播放已验收。

来源脚本可直接调用或保存 `cc.misc.clampf(value, lower, upper)` 和 `cc.misc.lerp(start, end, ratio)`。前者按 JavaScript 比较规则交换颠倒的上下界，并返回相应的原始参数。后者计算 `start + (end - start) * ratio`，保留 JavaScript 运算顺序和区间外插值。

常规整包导出将主包直接引用的 `cc` 成员写入 `Analysis/Code/creator-engine-api.json`。每条记录包含完整成员名、使用方式、静态引用次数和实现来源。来源定义附原引擎文件哈希、字节范围及该范围的哈希。这份主包直接引用统计沿用 `host-surface.json` 的口径。整包的多层表达式另见 `Analysis/Code/Creator/package-members.json`。

整包扫描逐份核对脚本 SHA-256，并在 `Analysis/Code/Creator/Sources` 保留每次访问的 UTF-8 字节起止位置、读写或调用方式及别名来源。统计按完整成员表达式去重，深度和路径数量按实际代码保留。扫描处理固定别名、字面量方括号、解构、构造实例、调用结果和词法遮蔽。运行时键保留为 `[*]`，可能改指向的别名单列候选。对能从原函数所有返回分支证明的值类工厂，可继续定位实际原型方法。缺少可启动主包的工程也会产出扫描清单，解析失败的文件保留身份和原因。

导出器把具有 Cocos 发布赋值的原始模块表及其加载器编进主包使用的 C# 程序集。依赖映射、闭包、循环引用和缓存沿用原加载器。可独立发布的命名空间按首次访问加载，可从原始赋值独立恢复的标量及方法按字节证据成批接入。跨表写入冲突、依赖引擎状态的发布与动态访问可在 `module-library.json` 和整包成员清单中定位。每个模块的代码生成、成员安装与 Player 中实际执行分别验收。

成员清单中的 `source_member_projection` 表示宿主已安装来源成员，`source_module_lookup` 表示可以从已链接的原始模块取值。遇到 `provider_requires_runtime` 时，查看同条记录的 `provider`、`factories` 和 `reason`，可追到已有宿主绑定、条件写入或运行依赖。`no_static_provider` 表示当前输入尚未定位可静态关联的提供方。

导出器静态识别 Creator 引擎模块中的独立对象池和缓动函数、宏初值、类静态枚举、跨模块枚举别名和标量数学函数。通过依赖检查的定义共用现有 JavaScript 转 C# 编译器与主包值运行时，生成的 C# 位于 `Assets/Game/Scripts/SourcePackage/Engine`。主包入口执行前安装这些定义，别名保留同一对象。出现来源冲突、依赖缺失或需要原生服务时，可据清单选取下一组适配和 Player 验例。

引擎启动工厂、导出构造函数和 Creator 类的 `statics` 中有明确赋值的标量常量也会一起编译。版本字符串、事件名和事件阶段值均取自原始赋值表达式。用 `--reuse-source-stages` 重跑时，导出器按清单逐文件校验并保留每份来源的审计记录，便于从 Player 读回值后追溯到原始定义。

当依赖表能定位到原始 `ValueType`、类注册函数和所需的数学函数时，整包导出会将 `cc.Color`、`cc.Size` 连同工厂、原型、属性描述符和静态预设编译到主包使用的 C# 运行时。可在 `creator-engine-api.json` 的 `linkedSources` 查到各依赖的字节范围与哈希。如果主包从常量 getter 取得实例再调用方法，清单的 `prototypeMember` 会给出实际实现，例如 `cc.Color.WHITE.clone` 对应 `cc.Color.prototype.clone`。

颜色验收宜让来源业务方法读取自己的样式表，再核对它实际写入的 RGBA、描边宽度和返回对象。另取带透明度的十六进制字符串、越界通道，以及同名预设的两次读取，对照原始引擎检查打包数值、截断规则和对象身份。`cc.Size` 可用克隆和带输出参数的插值核对相同的继承与注册链路。

整包导出能从同版引擎接续 `cc.internal.inputManager.getTouchesByEvent`、触点历史和 `cc.Touch`，并编译它们用到的 `Vec2`、`Rect` 和视口转换方法。默认 Unity Player 提供实际窗口宽高与屏幕 Canvas，初始视口按帧缓冲像素工作。普通窗口改尺寸会更新默认视口，来源设置的偏移、旋转和自定义缩放仍参与原方法的坐标计算。验收时由主包已经包装过的入口接收 `changedTouches`，分别核对标识、当前位置、前一位置和位移。场景节点命中、触摸分发与控件处理函数另有各自的运行验例。

`cc.tween(target).to(seconds, properties).start()` 支持数值属性的线性过渡、连续的 `to`、重新启动、`stop()` 和 `cc.Tween.stopAllByTarget(target)`。单段过渡在 `start()` 时读取目标属性，收到的第一帧写入起点，随后按帧时长插值。默认 Unity Player 在脚本 Update 之后、LateUpdate 之前推进同一时钟。单独验收生成的 C# 时，可按采集到的秒数调用 `profile.AdvanceTweens(deltaSeconds)`。非数值属性、自定义 easing、progress 和 onUpdate 会给出具体的待接入路径。

Unity 宿主将来源 Prefab 和场景节点分别通过 `SourceEngineNodes.BindPrefab(asset)` 和 `BindNode(instance)` 绑定到原生对象。`cc.instantiate` 使用 Unity 的实例化过程保留子树、重映射实例内的序列化引用并共享资产。新节点和脱离父级的节点保存在不激活的原生层级下，来源仍能读取它们的局部激活状态。原引擎的 `NodePool` 调用这些节点的设父级、脱离和销毁接口，普通对象池可按空池、重复归还、后进先出、清空和下一帧销毁来验收。克隆节点在脱离状态下完成组件构造和字段绑定，进入活动层级后接收生命周期回调。带动作清理的脱离以及任意 JavaScript 对象的克隆仍需单独接入。

从已保存的来源字段取到 uGUI 填充 Image 后，`Grea.SourcePackageStartup.BindFilledSprite(image)` 返回对应的来源 Sprite 对象。对同一 Image 重复绑定会得到同一对象，写入 `fillRange` 会更新原生 Image。支持导入器已映射的左起水平、底起垂直和顶起居中径向填充。验收时可比较来源方法每帧写入的值、Image.fillAmount 和实际渲染宽度。

`new cc.RenderTexture()` 可以在包初始化时创建未分配显存的纹理。动态图集可直接读取 `_getHash()`。默认 RGBA8888、线性过滤和边缘钳位得到 `111622000`。每个实例分别缓存哈希，调用 `update(options)` 修改采样参数后，下次读取会重新计算。该入口支持尚无图像或 GPU 载荷时的采样与尺寸选项。上传图像、通过 `initWithSize` 分配帧缓冲以及绘制仍需图形宿主。[Creator 2.4 渲染纹理接口](https://docs.cocos.com/creator/2.4/api/en/classes/RenderTexture.html)

`hostProfile.boundPaths` 列出配置提供的接口。其余观察到的引擎类可供继承或反射，调用已声明但未接入的方法会抛出带路径的 `HostNotBoundError`。加载中断后可检查 `Pushes`、`Pops` 和已登记的类，调用 `Finish()` 核对压栈与出栈是否成对。[Creator 2.4 平台接口](https://docs.cocos.com/creator/2.4/api/en/classes/sys.html)

小游戏来源的本地存储可在加载来源包之前绑定。调用 `profile.OpenMiniGameStorage(directory, missingValue)`，传入该应用独占的绝对存档目录，以及来源平台读取缺键时返回的值。直接访问 `localStorage`、`window.localStorage`、`GameGlobal.localStorage` 或 `cc.sys.localStorage` 都得到同一个对象，提供 `getItem`、`setItem`、`removeItem`、`clear`、`key` 和 `length`。小游戏适配器支持字符串、布尔值、数值和 JSON 可序列化的数组、对象。键名保存在文件内容中，清理只作用于该目录中的小游戏存储。

验收时让来源包实际读取一个会影响分支的键。在第一次 Player 退出前写入该键，再用相同存档目录冷启动第二个 Player，核对来源读取的值和分支结果。

桌面启动宿主用 Unity 的屏幕尺寸调用 `OpenMiniGameCanvas(width, height)`。`window.canvas` 与 `GameGlobal.screencanvas` 指向同一个屏幕对象，它的构造器是 `HTMLCanvasElement`。通过 `document.createElement("canvas")` 创建的离屏对象有独立位图，并共享同一原型。来源脚本可用 `Object.setPrototypeOf` 为普通对象设置该原型，再通过 `instanceof` 判别。位图方法校验接收对象确有像素缓冲。

当前 2D 像素操作支持 `createImageData`、`getImageData`、`putImageData` 和整数像素矩形的 `clearRect`。像素通道使用 `Uint8ClampedArray`，同一 Canvas 重取 2D 上下文会返回同一对象，重设宽高会清空像素。验证来源贴图分类时，可以执行来源包安装的检查函数，观察它使用的临时图像及调用后恢复的原始图像。[HTML Canvas 位图与上下文规范](https://html.spec.whatwg.org/multipage/canvas.html#the-canvas-element)

## 外部依赖与链接

| 名称 | 用途 | 链接 |
| --- | --- | --- |
| Unity 编辑器与运行时 | 目标引擎 | <https://unity.com/> |
| Roslyn | C# 编译与语义分析 | <https://github.com/dotnet/roslyn> |
| .NET SDK | C# 构建与辅助工具运行 | <https://dotnet.microsoft.com/download> |

外部程序的固定版本、许可与安装方式见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。

## 从原始输入核对整包去向

Creator 2.4.15 整包离线导出后，可运行 `grea code audit-source-inventory --export-root <含InputTree和UnityProject的导出目录> --expected-candidate <UnityProject/manifest.json的SHA256> --output <新的独立清单目录> --purpose <验证目的>`。保留 Structured/inspect、InputTree 和 UnityProject 的同版产物。命令按原始 JS 的语法树枚举函数和显式调用，按原序列化对象枚举组件与资源消费字段，再连接候选的草稿、组件计划和资源路径。用 inventory.json 中的文件名、行数和 SHA-256 复算各 JSONL 明细。动态调用保留源文件及字节范围，序列化事件可在 callbacks.jsonl 查到。缺失目标、歧义和无法解析的源资料分别记录；原生运行与行为通过需要另外的证据。

Unity 候选的自有 C# 统一使用根命名空间 `Grea`。导出时在主包编译路径内按原始函数的字节位置匹配可转换的常量返回、严格比较和分支。生成的强类型方法在 `Assets/Game/Scripts/Domain/<模块>/Rules`，实际调用、原始位置和保留的动态分支见 `Analysis/Code/native-decisions.json`。异步步骤在原调用函数内改为 C# 分支，单独计数。核验时分别记录编译后的直接调用、与来源对照的返回值、通过注册组件实际触发的回调和玩家实操结果。

### 启动注册和组件回调

在 Creator 2.4 主包候选中，查阅 `Analysis/Code/component-callbacks.json`。它按来源 SHA-256 和字节区间列出上一批判断改写之外的每个源函数。每行包含角色、语法模式、可观察的副作用及实际去向。已生成具名方法的函数列出业务类型、方法和改写的调用文件。Unity 编译、程序集直接调用和 Play 行为须提供各自的回执。未覆盖的函数标明下一条规则需要推断的契约。空方法、固定返回、接收对象操作和原宿主承接的方法分别计数。

来源名及 UUID 都能确定的注册调用写入 `Assets/Game/Scripts/Bootstrap/Registration/ScriptCatalog.cs`，沿原求值顺序执行。来源在运行时覆盖注册方法时保留覆盖行为。能确定读写类型、布尔短路和成员调用顺序的回调生成在 `Assets/Game/Scripts/<分层>/<模块>/Events`。业务方法使用具名接口，跨入仍可被替换的来源成员时，由 `SourcePackage/Callbacks` 下的适配器解析当前实例。这些方法经接口回到宿主，在原生计数中记为回传宿主。事件和定时器保留原函数身份供去重与解除订阅。生命周期每次派发时读取当前实例上的方法。

验收时从真实注册入口比对脚本顺序、UUID、类名与继承关系。将具名注册调用点、直达宿主次数和经过来源重写的注册次数分别计数。若源脚本在注册时挂接延迟任务或向全局对象发布导出，核对这些副作用。通过组件实际启用、禁用、再次启用和销毁核对回调，覆盖重复订阅、单次订阅和取消定时器。对编译后的业务方法分别喂入真假条件及可抛异常的成员操作，和来源的读写顺序、结果及异常中止位置对照。


Cocos 2.4 主包导出把能证明来源和职责的脚本写入 Unity 工程的 `Assets/Game/Scripts`。启动放在 Bootstrap，纯规则放在 Domain，玩法用例放在 Gameplay，界面交互放在 Presentation，外部依赖及适配器放在 Services。业务子目录采用来源模块，缺少业务目录时可用已注册的组件类名定位。SourcePackage 保留仍需来源执行模型的部分，以及执行它们所需的值模型和动态成员绑定。归属报告逐项注明用途。跨目录使用 asmref 保留原程序集和脚本 GUID。

导出器按字节位置分析整个函数的分支、转调、局部值和副作用，但默认不生成委托骨架，也不改写宿主调用点。骨架把每次成员读写、真值判断和类型转换交给调用方注入的委托，对象、状态和语义仍由宿主持有，所以不算原生代码。分析结果留在 `component-callbacks.json`：状态为 `delegate_skeleton_withheld` 的函数带 `operationLeaves` 和 `operationSignature`，前者列出读、写、调用的成员名及接收者是否为 `this`。这份叶子清单用于排序先给哪些成员定型。需要研究骨架时由工具维护者显式开启生成，输出只在 `SourcePackage/Operations`，状态为 `delegate_skeleton_emitted`。

审核导出时读取 `Analysis/Code/script-layout.json` 核对每个脚本的实际路径与归属证据，读取 `Analysis/Code/component-callbacks.json` 核对原函数字节位置、目标方法与调用点。

### 原生计数

每次导出在 `Analysis/Code/native-code-metrics.json` 报告原生化程度。一个源方法同时满足以下条件才计为原生：签名不含代表来源对象模型的类型参数或委托；接收者状态在生成的 C# 类型上，或方法没有状态；宿主函数体已替换；所属程序集不引用 SourcePackage。转换率是原生方法数除以源函数总数。回传宿主的回调、委托骨架、只改写部分表达式的函数和宿主持有的函数分别计数，都不计入转换率。

报告还列出已退出宿主的类、状态已归原生的类、挂在原生组件上的实例数、SourcePackage 的行数与 `dynamic` 出现次数、各业务程序集中的泛型或委托方法数，以及叶子清单汇总。比较两次导出时看这些数字的变化。不在任何注册帧内的函数单独计数，它们来自打包时没有注册帧的模块。

### 类形状与字段类型

运行 `grea code audit-class-shapes --export-root <导出目录> --expected-candidate <UnityProject/manifest.json的SHA256> --output <新的独立目录> --purpose <验证目的>`。命令按语法读取主包中每个类的基类链、字段、方法、访问器和静态成员，不执行源码。字段类型的证据有四类：属性声明，规范化 IR 中全部 Prefab 和场景实例的序列化值，构造函数初值，类自身方法中的字面量写入。序列化实例按继承链归到声明该字段的类。

每个字段得到一种状态：

| 状态 | 含义 |
| --- | --- |
| `typed` | 证据给出同一个具体类型 |
| `typed_open_writes` | 类型一致，但另有未知类型的写入，需追踪值流 |
| `partial` | 只知道容器、组件、资源或回调的大类 |
| `conflict` | 证据互相矛盾，两方都保留 |
| `untyped` | 没有可用证据 |

`shapes.json` 是汇总，`classes.jsonl`、`fields.jsonl`、`gaps.jsonl` 是明细，可用汇总里的行数和 SHA-256 复算。汇总按三组报告字段：注册帧内由 Creator 按脚本 UUID 绑定的组件类；同一帧内的其他类；不在任何注册帧内的打包模块，其中的游戏代码和第三方库无法从打包结果区分。gaps 列出没有类语法的帧、找不到已恢复类的实例、未声明却被序列化的字段和无法解析的基类。原生类型生成和实例迁移从字段已全部定型、直接绑定的组件类开始。

### 由原生组件持有字段

Creator 2.4 整包导出时，Unity 规划阶段用同一套类形状分析挑选注册组件类：整条继承链的字段都已定型，且只有数值、布尔、字符串、节点引用和引擎组件引用。节点字段在组件上是 `GameObject`；`cc.Sprite` 是 `Image`，`cc.Label` 与 `cc.RichText` 是 `Graphic`，`cc.Button`、`cc.Toggle` 是同名 uGUI 组件，`cc.Animation`、`sp.Skeleton`、`cc.ProgressBar` 等其余引擎组件是 `Component`；用到 uGUI 类型时组件程序集引用 `UnityEngine.UI`。每个入选类生成一个可读组件 `Assets/Game/Scripts/Presentation/Components/<脚本名>.cs`，属于程序集 `Grea.Presentation.Components`。字段名与源字段相同，初值取构造函数中的字面量。Prefab 和场景实例的序列化值写到这个组件上，不再使用哈希命名的字段载体。某个实例的字段与组件类型不符时，只有这个实例退回载体，并记录 `NATIVE_COMPONENT_FIELD_MISMATCH`。入选的类及实例数记在 `Analysis/Code/native-class-owners.json`；嵌套 Prefab 的实例副本另外复制绑定，不计入该数。

组件无法定型的字段留在源对象上，`storage` 记为 `source`，类本身照常入选。这包括数组、资源引用、事件处理器、对象，以及没有任何实例序列化过的装饰字段。组件只为这类序列化字段声明一个 `__source_<字段名>` 成员，类型与原载体相同，记在字段的 `carrier`；导入把序列化值写到这个成员上，场景恢复时再写回源对象。没有实例序列化过的字段不声明成员，取构造函数的值。转换后的代码经源对象读写这些字段，构造函数也经源对象写入它们的初值。各实例对同一字段的存储形式不一致时，类不入选，`excluded` 记 `field_without_storage`。这类字段不占用原型上的名称，与方法同名时不影响入选。没有序列化实例的注册组件类同样入选，例如只由代码 `addComponent` 添加的类：它照常生成组件脚本并写入回执，`instances` 为 0；运行时添加该组件时，源对象构造完成后由 `NativeFieldOwners` 在节点上创建组件。

运行时 `Assets/Game/Scripts/Bootstrap/Lifecycle/NativeFieldOwners.cs` 在源类原型上为每个字段安装访问器。构造函数、方法和反序列化的写入都落到组件上，读取也从组件取值，源对象不再保存副本。组件绑定之前的构造写入先暂存，绑定后补写未序列化的字段，序列化字段由组件上的值覆盖。运行时 `addComponent` 创建的对象会自动添加组件。引用字段读取时返回源节点或该 Unity 组件绑定的源组件，写入时接受源节点、源组件或 `null`。组件放不下的值（例如数值字段收到字符串、节点字段收到其他对象）留在源对象上，记入 `NativeFieldOwners.Detachments`。这些字段不再是源对象的自有属性，`Object.keys` 和 `hasOwnProperty` 的结果因此改变；入选前要确认类代码不枚举自有属性。

验收分三步：组件出现在 Prefab 的对应节点上，源组件绑定指向它，字段值等于源快照；Play 中源对象读到组件的值；源对象写入改变组件，组件上的修改对源对象可见。

### 方法转到原生组件

入选类的方法与存取器逐个转换。只有每个叶子都能解析时才转换：类自身已定型的字段、局部变量、字面量、`Math` 的 max、min、abs、floor、ceil、sqrt，节点的 width、height、scale、opacity 及 `setScale`，以及 `cc.view.getVisibleSize()` 的宽高。数值参数只在 JavaScript 本身会转成数值的位置使用（数值属性赋值、减乘除、比较和 `Math` 参数），转发时统一按源运行时规则转换。有闭包、异步、其他模块、字符串拼接或混合类型的方法留在宿主，`native-class-owners.json` 的 `hostMethods` 记下第一个无法解析的叶子。直接父类已入选时，子类组件派生自父类组件；父类组件已持有其上方未入选类的字段，因此再往上的祖先是否入选不影响派生。子类组件不派生自它的类（两者之间有未入选的类）整体留在宿主——子类的组件无法执行它转换后的成员；属性的 get 和 set 必须一起转换且类型相同；成员名不能与 C# 关键字或 MonoBehaviour 成员重名。

转换后的方法写在组件类中，保留源名称。组件经 `Grea.Presentation.Components.SourceNodes` 访问节点，该接口由源运行时实现，节点改动仍经过源节点，尺寸、缩放等事件照常触发。宿主草稿中该方法的函数体换成对 `Assets/Game/Scripts/SourcePackage/Unity/NativeMethodForwards.cs` 中转发的一次调用，`NativeFieldOwners` 安装时把转发指向接收者的组件。`Analysis/Code/native-code-metrics.json` 把这些方法计入 `nativeStateful`，转发单列为 `forwardsFromHost`；方法全部转换的类记在 `methodsNativeScripts`，宿主仍有转发时不计入 `exitedHost`。

满足以下全部条件的类退出宿主：成员与构造函数全部转换，不继承其他源类也不被继承，没有静态方法（字面量或构造出来的静态值随类外壳留在宿主），转换后的函数体不经源对象按名称或计算键取本类的方法（源对象本身作为值传递、读取引擎成员和字段不受影响），并且类外没有可能到达其实例的引用。序列化数据按名称调用的方法（按钮事件的 handler、动画事件的 function）记在 `native-class-owners.json` 的 `dispatched`；类退出后，`NativeFieldOwners` 安装时把这些方法的共享函数写回原型，引擎仍按名称找到它们。退出后，宿主只保留场景数据实例化所需的类外壳，原型方法从草稿中删除，存取器的属性描述符里也不再有函数；生命周期直接调用组件，构造函数对组件字段的写入在组件挂接时执行；对源对象持有字段的写入在构造时、基类构造之后执行，预制体模板不挂接也有这些初值，克隆照样复制。这类字段的初值需要运行源代码（如 `new cc.Vec2(1, 2)`、`cc.Color.WHITE`、模块常量）时，只要不引用正在构造的对象，就单独转换成表达式在构造时求值；引用了它的构造函数留在宿主，原因记为 `constructor computes a field the source object keeps`。

类外按名称读写的属性，若 get、set 都已转换，不阻止类退出：这些名字记在 `sharedAccessors`，类退出后属性描述符保留转发到组件属性的函数，其余属性仍不带函数。类外引用除本类成员外只有类名本身（如 `getComponent("名称")`）时，全部非生命周期方法与访问器都按此共享，类同样可以退出；引用类的绑定时仍不退出。

判断类外引用时，先按接收者类型排除以下几种，它们都不是本类实例：
- 另一个类原型方法或构造函数里的 `this`，包括其中的箭头函数和 TypeScript 异步辅助函数的回调；
- `getComponent(另一个类)` 或 `getComponent(引擎组件)` 的结果；
- 装饰为其他组件类型、且从未写入的字段；
- 函数值和 `X.prototype`。

有一种方法调用不算阻碍：接收者经 `getComponent(本类)`、装饰为本类的字段，或只被赋予这些值的局部变量，被证明是本类实例。代码阶段在草稿里把这种调用写成带 `/* source-call:<uuid>.<方法>@<字节偏移> */` 标记的 `InvokeMember`。类退出后，导出把它改为调用 `NativeMethodForwards` 中该方法的转发，由接收者的组件执行；接收者为 null 或 undefined 时，与源码一样抛出 TypeError。已转换函数里的这类调用生成 `SourceServices.Current.Direct(<uuid>, "<方法>", 接收者, 参数)`：该类退出后，经 `NativeMethodForwards.Directs` 找到组件转发；未退出时按 JavaScript 成员调用执行。这些调用位置在 `directCalls` 中标为 `converted`，不要求草稿里出现。

getter 已由类型化决策整体转为原生、setter 已转换的属性，setter 成为组件方法 `__set_<名>`，属性描述符的 set 转发到它，读写都经源对象。get 和 set 都已转换且类型一致的属性，是组件自己的 C# 属性：本类转换后的代码直接读写它，自增等需要 `ref` 的写法仍经源对象。转换后的函数体把本类的原型方法当作值读取（回调、`this.m.bind(this)`、`schedule`/`unschedule`、`on`/`off`）时，生成 `SourceNodes.Current.Method(<uuid>, "m")`。类未退出时它返回原型上的函数；类退出后，它返回 `NativeFieldOwners` 为该方法创建的共享函数，被调用时在接收者的组件上执行方法。两种情况下，每次读取得到的都是同一个函数，`off` 和 `unschedule` 照常配对。实例上写过同名属性、或有同名字段或静态成员的方法不按此处理。这些方法记在 `native-class-owners.json` 的 `methodValues`。

`native-class-owners.json` 的 `directCalls` 列出这些调用位置；草稿缺少任一位置时导出报错。仍可能到达本类实例的引用，按成员名记在 `exitBlocked`；前 20 处的源码字节偏移记在 `exitReferences`。`Analysis/Tasks/native-work.json` 的工作包带上这些位置及其所在源码（`SourceRecovery/Code/Source/<摘要>/Source.js`）；对已退出的类，还列出它的直达调用、方法值和按名称调用。`native-code-metrics.json` 用 `exitedHost` 统计退出的类，用 `directCalls` 统计直达调用。

以下写法同样转换：
- `switch` 先按顺序以 `===` 逐个比较 case 求出分支下标，都不相等时落到 `default`，没有 `break` 的分支用 `goto case` 贯穿到下一个；case 中有声明的留在宿主。
- 作为值的复合赋值 `a op= b` 改写为 `a = a op b`，前提是目标求值不运行源代码：名称，或名称与 `this` 的具名成员。更长的成员链会把内层成员读两次，留在宿主。
- 语句中的复合赋值 `x.k op= b`，x 为更长的成员链或调用时，先把 x 求值一次存入临时变量，再读取 k、求值 b、写回 k，与 JavaScript 的顺序相同。目标为计算成员 `x[k]` 的留在宿主。
- Babel 的 `typeof` 辅助函数（`require(".../@babel/runtime/helpers/typeof")`）按 `typeof` 运算符处理。
- 字符串、数值、布尔值自身的方法（模板字符串编译出的 `"…".concat(x)`、`"\t".repeat(n)`）经源运行时的成员调用执行，参数转换与源码一致。
- TypeScript 编译出的异步函数中，带 `finally` 的 try 区域（`trys.push([try, catch, finally, end])`，catch 可以没有）对应 C# 的 `try/catch/finally`：从 try 或 catch 跳到区域外、或 `await` 恢复时到达 finally 的起点，都改为跳到 `end`，由 C# 在离开 try 时执行 finally；finally 区域的 `[7]` 不生成代码。finally 中有 `return` 或跳出 finally 的，留在宿主。
- TypeScript 的剩余参数 `(...r)` 编译为函数体开头的 `for (var r = [], i = K; i < arguments.length; i++) r[i - K] = arguments[i]`，K 为声明的形参个数。C# 方法在末尾多一个 `object[] __rest`，转发传入第 K 个之后的实参；r 是由它们构成的源数组，i 取循环结束时的值 K 加剩余个数。本类代码调用这类方法时，多出的实参组成数组传入。非箭头闭包开头的同样循环取自闭包自己的参数数组，下标为 `max(K, 实参个数)`。其他读取 `arguments` 的写法仍留在宿主。
- 方法体中途启动的 TypeScript 异步函数 `__awaiter(this, void 0, void 0, function(){…})`（不是整个方法体，可以在语句、表达式或闭包里）同样转成 C# 异步体，值为它返回的源 Promise；没有被等待时，方法继续执行，与源码一致。接收者必须是组件本身或它的别名。
- 无初值的 `var x;` 在整个函数内有效：编译出的代码常在这一行之前就给 x 赋值（降级的 `for…of`），因此进入方法、闭包或异步体时先把这类名称声明为局部变量，初值为 undefined，到达声明行时不再重复声明。
- 带初值的 `var` 同样在函数开头声明。只有它的全部引用都在声明之后、并且在声明所在的同一块或 `switch` 分支内（`for` 头部的声明算作该循环所在的块）时，才使用初值的 C# 类型；否则它在某条路径上可能未经声明就被读取，按源值处理，初值为 undefined。`switch` 分支中的 `var` 按此规则转换，分支中的 `let`/`const` 与函数声明仍留在宿主。
- 成员赋值用作值时，写入后得到所赋的值：组件持有的字段是 C# 赋值表达式，源值的具名成员经 `SourceServices.Current.Assign`，计算成员（`return t[i] = e`、`o[e] || (o[e] = [])`）依次求对象、键、值后经 `AssignKey`；构造函数中的计算成员写法留在宿主。
- 本类已转换方法的调用，实参个数相符（缺少的数字参数为 NaN，源值参数为 undefined）时是 C# 调用；实参多于形参时经源对象调用，由转发转换实参。
- 源值成员的自增、自减：具名成员经 `IncrementMember`，计算成员（`a[i]++`）经 `IncrementKey`，对象与键只求值一次；语句位置的计算成员复合赋值（`a[i] += v`）先把对象与键各求值一次，作为值使用时经 `UpdateMember`/`UpdateKey`：对象与键各求值一次，读出成员后再求右值、运算并写回，表达式的值为写回的结果。
- 方法名中的 `$` 在 C# 成员与转发名中写成 `_S`（`$e` 为 `_Se`）；写成的名称与本类其他成员重名时留在宿主；组件的实例方法与属性还不能与 Unity 成员同名（`tag`、`print` 除外，它们以 `new` 隐藏基类成员），普通类与静态方法只需避开 `object` 自身的成员，原因都记为 `member name is not a free C# identifier`。
- 命名函数表达式在自身体内用自己的名称（`function e(t){ ... e(t) ... }`）时，函数留在宿主，原因记为 `function expression name`：局部变量按名称维护，外层同名的变量会顶替它。`var a = function a(){ ... a ... }` 且 a 不再被写入时，内部的 a 即该局部变量。局部变量与参数登记时记下各自的源绑定；同名标识符解析到另一个绑定时，函数留在宿主，原因记为 `name bound elsewhere`。
- 一元 `+x` 按 ToNumber 转换；对象字面量的数字键按 JavaScript 转成字符串键（`{1: a}` 的键为 `"1"`）。
- 异步状态机单个分支内的 `for...in` 照常转成 `foreach`：TypeScript 已把含 `await` 的循环拆进多个分支。
- 类包装函数以装饰语句结尾、没有 `return` 时（`i = s = n([...], i);`），链上的名称同样是类自身，前提是链尾为包装函数声明的构造函数。
- 正则字面量每次求值得到新的模式对象（`lastIndex` 从 0 开始），经 `SourceServices.Current.RegExp(源码, 标志)` 由值适配器创建，与草稿相同。
- `for (k in o)` 遍历源运行时枚举的键，即 `for…in` 的键（自有和继承的可枚举字符串键），每轮先赋给 k 再执行循环体。

装饰在方法上的装饰器（TypeScript 以 `null` 传入方法的描述符）包装的是原型函数，不算字段。方法装饰器拿到的是原型本身，可能把原型上的函数换掉：被装饰的方法，或者为了订阅事件而包装的生命周期方法（如在 `onLoad`/`onDestroy` 或 `onEnable`/`onDisable` 中注册、注销监听）。因此，类只要有方法装饰器，它的被装饰方法和全部生命周期方法都记入 `native-class-owners.json` 的 `replaced`：
- 本类代码调用这些名字时经源对象调用；
- 子类的 super 调用遇到这些名字时，改调基类原型上的函数，不再调用 C# 的 `base`；
- 生命周期不再直接调用组件方法，而是先执行原型上的包装函数，再由它转发到组件；
- 类可以整体离开宿主，但这些名字在原型上保留转发到组件的函数，装饰器包装的正是它们：生命周期对这些名字调用原型上的函数，证明了接收者的调用也不绕过原型直接调用组件；其余方法照常离开原型。被装饰的是访问器时，类留在宿主，原因记为 `a method decorator wraps an accessor`。

模块绑定只取代码阶段模块环境函数的直接声明：宿主从模块字段读取它们。嵌套函数中的外层绑定没有模块字段，用到它的方法留在宿主，原因记为 `outer binding without a module slot`。

方法中引用的自由名称按词法作用域解析到其声明，同名的不同绑定互不混用。只由命名空间体写入、其余位置只经成员链读取的绑定视为常量命名空间（TypeScript 的 enum 与 namespace，包括压缩器用局部别名改写的形式），方法用到的值生成到组件程序集的 `Constants` 嵌套静态类中，以绑定名加草稿身份后缀命名。在其他位置写入、删除、调用或作为值传出的命名空间不算常量。对其余模块级绑定的语句调用 `X.m(参数)`，参数为数值、布尔或字符串时生成 `ISourceServices` 门面方法；`Assets/Game/Scripts/SourcePackage/Unity/SourceHostServices.cs` 在调用时从该模块的草稿字段读取绑定并调用同名成员，模块类为此记录唯一的调用实例，被调用多次时门面直接报错。对模块绑定本身的赋值经 `Set_<绑定>` 服务写进模块槽位，草稿从同一槽位读取。

以下类不由组件持有字段：源码用 `new` 直接构造的类（类的绑定、包装函数内的类函数、只被赋值为它们的别名，或经其他模块导出的 `X.脚本名`），这类实例没有节点，原因记为 `constructed_without_a_node`，带第一处 `new` 的字节偏移；继承链上没有任何引擎类的注册类，它不是组件（`not_a_component`），改按下文的普通类转换；没有序列化实例、且派生自 `cc.Component` 以外引擎组件（如 `cc.Label`）的类，场景仍可能经该引擎类自身状态的载体字段反序列化它。被装饰、但构造函数不初始化或初始化为 undefined 的序列化字段留在源对象上：运行时添加的组件上它是 undefined，类型化成员表示不了。`cc.Widget` 引用同样留在源对象上：导入不为它绑定 Unity 组件。某个序列化实例的字段与组件对不上（如声明之外的字段、引擎父类自身的状态）时，整个类不进组件计划，原因记为 `instance_fields_do_not_fit`：否则该实例会得到单独的载体，而生命周期从组件恢复它。引用另一个源组件类、而那个类最终不在计划内（留在宿主）的字段同样留在源对象上：那个类在 Unity 里没有组件可供导入绑定；字段没有可用载体时整个类不进计划，原因记为 `reference_to_unowned_component`。计划的选择会反复进行到不再变化，因为一个类退出会影响引用它的类。字段类型推断把异步方法体里的写入也算作实例写入：TypeScript 的 `__awaiter(this, …, function () {…})` 和 `__generator(this, function (t) {…})` 以 `this` 调用末尾的函数，其中写入参数等未知值时字段不按初值定型。子类对基类声明的字段的写入也计入基类字段的定型；`+=` 只有加的是数字时才算数字写入，否则可能是字符串拼接，按未知值计。

普通类（不是组件的类，如管理器、模型）的实例方法转成静态 C# 方法，规则如下：
- **范围。** 普通类可以继承另一个普通类，也可以被继承：每个类分别转换自己的方法，原型链照常选择方法；某个子类重写了的方法，本类代码经源对象调用。继承引擎类、继承注册组件或基类未解析的普通类留在宿主。对基类的调用 `e.prototype.m.call(this, …)`：基类也是转换的普通类、且 m 已转换时，直接调用基类的静态方法 `基类.m(__source, …)`；m 留在基类宿主时，从类包装函数实参所在的模块绑定读出基类，调用时取其原型上的 m；读不出时留在宿主，原因记为 `super call without the class identity`。
- **代码位置与形式。** 每个类生成一个静态类，放在 `Assets/Game/Scripts/Presentation/Components/Records/<类名>.cs`。方法的第一个参数是源对象 `__source`，源对象保留全部字段；字段经门面读写，本类已转换的方法直接静态调用。
- **宿主一侧。** 原型方法的函数体改为转发到这个静态方法。模块代码在加载时就可能调用普通类的方法，所以这些转发和 `SourceServices`、`SourceNodes` 在源码包运行之前设置（`NativeFieldOwners.Prepare`，由 `SourceSceneLifecycle.Install` 调用）；组件的转发仍在第一个组件构造时安装。
- **不转换的内容。** 普通类没有节点，`this.node` 只是源对象上的一个字段。存取器留在宿主。需要组件成员的函数体也留在宿主，原因记为 `component member in a plain class`。
- **静态方法。** 普通类与组件类的静态方法都转成嵌套静态类 `Statics` 中的 C# 静态方法，第一个参数 `__source` 是调用时的 `this`，即类本身；转发名带 `_static` 后缀。同类的静态调用在本类静态方法之间直接解析，子类重新定义的静态名称经源对象调用。组件类的静态方法同样没有组件：`this.node` 是类的成员，需要组件或基类调用的函数体留在宿主。这些转发不需要注册的类，在源码包运行之前设置。类退出宿主后，已转换的静态方法以转发留在类外壳上，不再阻止退出。
- **命名。** 压缩代码里的普通类没有名字。按词法绑定查找程序保存它的位置（`X.Name = C`、`{Name: C}`、`var Name = C`），只有一个大写开头的名称、且不与组件或生成代码已用的类型重名时，用该名称；否则记为 `Plain_<绑定名>_<偏移>`，并写进工作包，由 Agent 改名。
- **回执与计数。** 回执中这些类的 `kind` 为 `record`，`state` 为 `record`；它们的方法计入 `nativeStateless`。

验收时在同一来源的转换前后两次导入中运行相同的 Play 探针，逐个比较受影响 Prefab 的节点结果；再经源类读写属性，核对组件与节点一致。

以下两段是骨架分析的规则，显式生成时同样适用。

对包含参数缺省、局部重赋值、算术、下标和对象构造的函数，先核对完整函数体。已有类型能确定时直接使用 C# 类型，混合类型的短路表达式和返回路径要保留原选择值及 undefined。独立核对数值加法、字符串拼接、索引读取、对象和数组的构造顺序。无状态的成员绑定按签名和实现复用，捕获来源变量的读取留在原词法作用域。统计增量时，用同一源码摘要及函数起止字节对齐上次候选，在编译后的程序集和冷启动对照中分别核验直接调用与实际触发的样本。

嵌套函数按源字节位置从内向外核对。只有内层回调已绑定到完整的业务实现、闭包引用能对应原声明时，才替换外层调用。每次求值创建新的回调，捕获的可变变量在执行回调时读取，继续由原接收者决定何时调用。函数回执中的 `nativeClosures` 记录内层源位置、创建或传递方式，以及父级变量的声明位置。分别统计优先组里的外层函数和为其转换的内层函数。用两次注册、延迟执行、重复调用、作用域遮蔽及提前抛错核对身份和顺序；在独立 Unity 进程中从已注册成员进入，另查编译后程序集的直接调用。
