# Android ARM64 IL2CPP 方法体转 C#

> **用途**：说明 Android ARM64 IL2CPP 方法体转写为 C# 的输入、身份与验收边界。  
> **何时阅读**：处理 ARM64 IL2CPP 方法体前。  
> **所属技能**：`grea-recover`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。


## 独立恢复流水线

`grea code recover-arm64-methods` 从 AArch64 小端 ELF、同一包的标准 v29 metadata 和注册表地址批量生成 C#。与 WASM 共用方法、类型及程序集归属解析器，并沿直接调用核对候选集合的依赖。

独立恢复支持由密封类或 final 方法固定目标的虚表调用。工具核对对象类指针、同一槽的函数指针和隐藏 `MethodInfo` 参数、异常覆盖区及被调方法闭包。账本的 `callBindings` 记录指令 RVA、接收者 TypeDef、虚表槽和目标 MethodDef。目标仍依赖运行时分派的虚表、接口和委托调用会保留阻断。

独立恢复还支持有无符号上界保护的字节和半字相对跳转表。索引须与保护分支比较的值一致，表项须位于 ELF 不可变数据中，且每个目标均为同一方法范围内已解码的前向指令。生成的 C# 使用 `switch`，回执以 `relative-switch-8` 或 `relative-switch-16` 标记。

结构体中的枚举成员按登记的基础整数位宽转写。完整对齐的引用槽保留为托管引用，支持嵌套成员，并拒绝把引用当整数或 SIMD 数据使用、跨越引用成员的打包访存和未经证明的填充位。

1. `grea code extract-android-il2cpp --package app.apk --expected-package "$PACKAGE_SHA" --abi arm64-v8a --output extract`。支持 APK 的根级成员、AAB 的模块成员及 XAPK 内的 APK 分包。所选 ABI 的 SO 和 metadata 各须有唯一成员。 `android.json` 记录原包与两份载荷的 SHA-256、字节数和归档成员，XAPK 另记内层 APK 名。
2. `grea code normalize-il2cpp-metadata --metadata extract/global-metadata.dat --expected-metadata "$RAW_SHA" --output normalized`。校验标准 v29 的表边界、行格式与元数据归属，原样保留输入字节。遇到已核实的 XXTEA 尾部目录和 XOR 字符串封装时，附上 `--recipe`、`--expected-recipe`、`--binary`、`--expected-binary`。配置见下文。结果写到 `metadata-v29.dat` 与 `metadata.json`。
3. `grea code locate-arm64-registrations --binary extract/libil2cpp.so --expected-binary "$SO_SHA" --metadata normalized/metadata-v29.dat --expected-metadata "$META_SHA" --output registration`。工具核对 v29 模块名、类型数、方法槽与 ELF 映射，再从附近的 AArch64 初始化指令检查传入同一次直接调用的两个表地址。边界为可识别的 AArch64 初始化跳板、支持的展开表与 v29 结构。可加 `--provider il2cppdumper` 或 `--provider cpp2il --unity-version 2021.3.30f1` 独立核对。Provider 分歧或未定位到唯一一对地址时，命令失败。成功回执提供 `requestSha256` 和使用链接时虚拟地址的 `request.json`。
4. 用同一请求与 SHA 分别调用两次 `grea code recover-arm64-methods`，选不同的新输出目录。方法有缺口时转换返回 1，读取 `recovery.json` 判断完整度。
5. `grea code publish-arm64-methods --run run-a --compare run-b --output published`。先验证两份源码树和账本身份，再比较全部相对路径及内容哈希。相同才生成按程序集连接的 `Sources/*.cs`、可确定复现的 `methods.jsonl.gz` 与 `generated.json`。指定 `--compare` 时写 `reproducibility.json`，差异退出 1。每个命令使用新输出目录。

已有同包地址时，可以直接使用以下最小请求。

```json
{
  "schemaVersion": 1,
  "binary": {"path": "libil2cpp.so", "sha256": "<64 位十六进制>"},
  "metadata": {"path": "global-metadata.dat", "sha256": "<64 位十六进制>"},
  "codeRegistration": 4096,
  "metadataRegistration": 8192
}
```

```sh
grea code recover-arm64-methods --manifest request.json --expected-manifest SHA256 --output new-output
```

### 调用闭包选项

默认使用 `--closure closed`。它保留既有消费方对调用正文闭包完整的预期，可以继续使用端到端差分。显式选择 `--closure open` 时，原生目标可唯一绑定、所有实参和返回 ABI 均可证明、且调用方其余指令已还原的调用可以跨越缺失的被调方正文。支持直接 MethodDef、已证明精确目标的虚表调用，以及签名与隐藏 MethodInfo 参数均已绑定的共享 MethodSpec。依赖被调方原生正文才能证明的接收者检查和可能截获开放调用异常的原生 landing pad 继续阻断。该选项适用于独立 MethodDef 恢复。

`methods.jsonl` 对生成行记录 `closure`。开放行的 `openCallees` 包含可达调用链上须补齐的 MethodDef 或 MethodSpec，具体调用点由 `callBindings[].openBoundary` 关联。 `callees` 保留当前产物中有正文的依赖。缺失目标生成带完整签名、调用即抛出 `NotImplementedException` 的声明。宿主消费开放产物时须为这些声明提供相符的实现。声明本身沿用原有方法状态。 `recovery.json` 和 `recover-arm64-report` 的 `generatedByClosure` 分别计数；`coverage.total` 包含两类生成正文和可证为空的直接方法，`coverage.closed` 仅计完整闭包生成正文和可证为空的直接方法。两个覆盖率的分母均为有直接正文的入选方法。运行对比还给出 `methodsNoLongerClosed`。

### v29 封装归一化配置

配置为有 SHA-256 的 JSON 文件。 `schemaVersion` 为 1，`magicHex` 为原 metadata 文件起始签名的十六进制文字。`trailerOffsetAt`、`trailerSizeAt`、`keyAt` 均为原 metadata 文件内字节偏移，依次读取小端 u64、小端 u32 和四个小端 u32。尾部须是带末项长度字的 XXTEA 目录。`tables` 使用 `metadata.json` 中的 31 个 v29 表名作为键，每个值为 `[偏移槽字节位置, 大小槽字节位置, 表对齐]`。槽位置相对解密后的目录起点。各表按标准 v29 顺序紧密排列，允许指定对齐产生的零填充。`reversedLiteralRows` 指示是否交换每行的 offset 和 count。`xorByteAt` 和 `preservedNameByteAt` 为固定 SO 中的文件偏移，依次读取 XOR 字节及保留名称字节的小端 u32。名称堆保留 NUL 和该保留值。其他封装和其他 metadata 版本需先由其所属项目准备同包的标准 v29 输入。

### Unicorn 与 .NET 按位差分

```sh
grea code verify-arm64-methods --manifest registration/request.json \
  --expected-manifest "$REQUEST_SHA" --run run-a --suite cases.json \
  --expected-suite "$CASE_SHA" --output verified
```

```json
{
  "schemaVersion": 1,
  "sequences": [{
    "objects": {"counter": {"typeIndex": 9, "fields": {"71": "7fffffff"}}},
    "steps": [
      {"method": 125, "receiver": "counter", "args": ["1"]},
      {"method": 125, "receiver": "counter", "args": ["ffffffff"]},
      {"method": 128, "args": ["80000000"]}
    ]
  }]
}
```

示例中的编号由本次 `methods.jsonl` 和同包的 metadata 取得。 `typeIndex` 为 TypeDef，`method` 为 MethodDef，`fields` 的键为 FieldDef。实例调用使用已经声明且类型一致的 `receiver`，声明该调用闭包访问的全部标量实例字段。每个序列创建冷对象，序列内保留同一对象及其写回结果。静态调用省略 `receiver`。输入以无前缀的小写十六进制记录实参或字段的位模式，适用于有符号整数的补码、枚举和 IEEE 754 值。工具在每次调用后比较返回位模式及所有观测字段。

批量标量抽样使用一个或多个 `--assembly`，同时去掉 `--suite` 和 `--expected-suite`。工具为有生成正文的可绑定叶方法构造三组确定性数据，账本记录方法覆盖和跳过原因。手写序列可覆盖可绑定的直接调用闭包和目标确定的虚表调用。差分支持寄存器标量、枚举、已证实的实例布局和私有栈。缺少运行时导入或访问声明范围外内存时会报错。

显式套件可在顶层加 `"addressFixtures": true`。引用字段与引用参数用 `{"object":"名称"}` 指向同一 sequence 的对象，空引用用 `null`。嵌套值字段用点连接 FieldDef 索引，例如 `"41.57"`。已证实的 HFA、间接传递的值类型与 byref 结构体参数也用对象名提供原始字段位，HFA 需要列全字段。byref 结构体使用各自独立的存储。对无实例字段访问的闭合泛型引用，可在对象声明中给出 `signatureTypeIndex`，同时保留表示泛型定义的 `typeIndex`。回执比较引用对象身份、标量或 HFA 返回位及声明字段的读回结果。

Unicorn 由 `grea install unicorn` 或首次执行按锁安装，另需 .NET 8 SDK 和允许 Unicorn JIT 的宿主环境。 `behavior.json` 记录输入身份、MethodDef 的 RVA 和正文哈希、两个运行环境、行数、轨迹哈希与具体失败。`arm64.jsonl`、`dotnet.jsonl` 是两边的逐调用轨迹。匹配结论覆盖已执行输入。Unity Editor 和 Player 验收另做。

显式差分套件可在 sequence 中追加 `cachedStrings`，其中 `guardFlags` 填原生初始化标志的 RVA，`stringSlots` 填字符串元数据槽位的 RVA。工具按固定 ELF 与 metadata 初始化测试缓存，比较热路径返回值的 UTF-16LE 原始字节。冷启动解码需要原运行时或独立的冷路径验证。

对象、数组分配和静态构造写入可在显式 sequence 中设置 `"typedHeap": true`。套件沿用标量输入位串和接收者声明。工具从生成账本及 ELF 注册信息建立热路径元数据、类和堆夹具，对比返回值、可见字段的原始位串、引用身份、数组长度及内容。分配边界由夹具提供，方法和生成闭包中的构造函数指令由 Unicorn 执行。回执记录命中的运行时边界。此选项与 `cachedStrings` 互斥。堆夹具可接收按值结构体实参，边界模式可组合已证实的精确虚表调用。普通堆套件拒绝虚表调用，两种模式均拒绝按值结构体返回。

引用形参和引用字段可以在显式套件中使用 `"null"`，或用 `"@对象名"` 引用同一 sequence 中登记的对象。非空值要求对象为注册引用类型或其已证实的派生类型，`object` 可引用任一已登记的引用类型对象。差分比较返回值与字段的引用身份，写入字段的已缓存字符串比较 UTF-16LE 字节。继承字段仍按 FieldDef 索引填写，差分工具用注册偏移和原声明类定位同名字段各自的存储。

显式套件里的按值结构体实参和结构体字段使用 JSON 对象，键是以点连接的成员 FieldDef 索引路径。每个路径的值沿用标量或引用格式。差分按原 AAPCS64 浮点寄存器、整数寄存器或间接缓冲区放置参数和返回值，逐字段比较可观察位与引用身份。

对于账本中带有 `tailChain` 的共享 void 调用，可在显式序列中设置 `"cachedMethodSpecs": true`。验证器从调用闭包的回执读取 MethodSpec 槽位和守卫，按固定 ELF 复核槽位身份，并在 Unicorn 中填入不可解引用的测试地址。该选项验证缓存命中的调用路径及其返回或写回。

### 开放调用边界差分

为开放产物的显式固定套件添加 `--boundary`。每个开放 MethodDef 至少提供三组输入。工具在 Unicorn 中核对调用指令、原生入口及共享 MethodInfo 槽位，在入口读出 AAPCS64 寄存器及栈参数。 .NET 8 编译同一产物的验证副本，在对应声明中插入记录桩。两端逐次比较目标、实参、调用方返回、声明的对象字段和可观察写回、异常种类。 `behavior.json` 记录按入口命中的方法和原生调用点。具名引用夹具比较对象身份，元数据字符串按 UTF-16LE 比较；支持的已知分配、精确虚表可在边界套件中组合测试。

默认返回值按给定套件 SHA 和签名确定性抽取，标量按位串，引用选取类型相符的夹具对象或空引用。单步可用 `boundaryOutcomes` 指定某个目标的连续返回、写回和异常。例如已有 `counter` 对象、FieldDef 71 和 `MethodDef_140` 的调用边界时，指定第一次调用写入字段并抛出异常。

```json
{
  "method": 125,
  "receiver": "counter",
  "args": ["1"],
  "boundaryOutcomes": {
    "MethodDef_140": [{
      "writes": [{"object": "counter", "field": "71", "value": "2"}],
      "exception": "InvalidOperationException"
    }]
  }
}
```

可用 `return` 提供原始返回位或具名引用，用 `byref` 填写按 ABI 参数次序编号的写回值，实例接收者占下标 0。支持脚本化的 `InvalidOperationException`、`NullReferenceException` 和 `IndexOutOfRangeException`。 `MethodSpec_140` 表示具体共享实例，与同号 MethodDef 独立。每个目标在每步最多支持 16 次命中。也可在套件顶层用 `observeCallees` 列出希望同时记录的 closed MethodDef，保持其真实正文执行，再与端到端轨迹核对；这些观察目标不能同时作为顶层调用。开放差分验收的是给定调用和副作用下的调用方语义，补齐缺失正文之后再做端到端验证。

## 多重阻断诊断

在 `recover-arm64-methods` 加上 `--diagnose-all-blockers`，继续扫描首个阻断后的直接控制流边。方法账本保留原首阻断，另外记录继续发现的原因、可绑定调用和分析边界。生成 C# 和状态沿用本次选定的调用闭包模式。

以该运行目录调用 `recover-arm64-report`，从 `diagnostics.json` 读取单类计数、双类组合与前 30 种原因组合，从 `method-blockers.jsonl` 查询逐方法原因（含可绑定的被调方法）和分析边界。原因计数用于估计修复收益。未知寄存器、自定义间接跳转、未知调用副作用和预算都可能掩盖后续阻断。

## Unity 组件投影

要将选定方法绑定为 Unity 的实际组件，可在同一格式的清单增加 `unityComponents`，并以新输出目录生成。它包含参数为空、返回 void 的实例入口 `entryMethods`、用于保留序列化字段的 TypeDef 数组 `layoutTypes`、以及 `runtimeHelpers`。其中 `initializeMetadata` 和 `classInit` 各提供 `rva`、4 字节跳板的 `sha256`、被跳转实现完整展开表范围的 `implementationSha256`。辅助函数的角色需在同一 SO 核定。组件模式独立选择入口，消费端按原场景 MonoScript 身份绑定生成文件。支持的形态包括同类型无参数实例尾调用，以及经过 v29 元数据初始化、类初始化和字符串槽解析后调用 Unity 静态 API 的特定 ARM64 指令序列。报告逐项区分已翻译的方法、仅用于字段反序列化的类型及会显式抛出异常的未恢复方法。Player 的真实启动路径另行验收。
组件清单还可通过 `flowMethods` 选择同一注册表中的 MethodDef，恢复入口调用的普通方法、类型初始化器及接口声明。该模式另外要求 `objectNew` 和 `nullException` 的原生证据。引用字段的原子比较交换可提供 `compareExchangeReference` 的 `rva` 和 `sha256`。转换器核对完整 LDAXR/STLXR 重试、比较失败分支和内存屏障，并生成对原字段的 `Interlocked.CompareExchange`。需要时可加入 `indexOutOfRangeException`、`memoryBarrier`、`arrayNew`、`arrayNewDimensions`、`box`、`resolveMetadata`、`isInstance`、`classAssignable`，这些角色均用 `rva`、`sha256` 和 `implementationSha256` 固定跳板与目的实现。直接实现的 `classSetup`、`interfaceLookup` 提供 `rva` 和完整正文的 `sha256`。

`arrayTypeMismatchException` 与 `raiseException` 可同时用 `rva`、`sha256` 和 `implementationSha256` 固定。转换器核对异常工厂指向的 `System.ArrayTypeMismatchException` 名称及其紧随的抛出调用，再还原相应的托管异常。

后台 Unity 验收可在 `engineBindings` 中选择 `unity-legacy-touch-provider`。生成的 `Input.touchCount`、`Input.GetTouch` 和 `Input.touches` 在应用域已有 `GREA.Unity.LegacyTouches` 时读取该 `Func<UnityEngine.Touch[]>` 提供的同帧快照。未注册提供者时调用 Unity 自带的输入 API。转换器核对 `GetTouch` 的间接返回布局及触摸字段访问，测试宿主负责提供输入数据。

投影泛型类的无参构造器时，GREA 核对每个已注册正文。对于按 RGCTX 分配两个 CLR 集合并写入字段的形态，两处字段、集合类型和构造器均须匹配，且所有实例化必须产生相同的托管赋值。回执在 `registeredConstructorBodies` 中记录字段与构造器索引。

转换器从 GOT 重定位、类型与方法注册、泛型实参、模块 RGCTX 和接口槽恢复可证明的操作。结构体按实际字段布局传值，异常分支按 ELF 展开表的调用区间和落点验证。普通类型、闭合泛型静态字段和 Unity 组件可共同投影到 Player。报告中的 `translated` 表示这个方法的本地正文已翻译，其被调用方法的状态需沿 `calls` 单独核对。`declaration` 为元数据声明。`prefix` 在未恢复分支的实际指令处抛出带 RVA 的异常，这些方法计入 `blockedMethods`。原始平台服务、场景进入、输入、业务结果及冷启动仍需在消费者项目逐项实测。

在 `flowMethods` 中选定的方法还可列入 `unityComponents.controlFlowMethods`。当结构化转换遇到循环或条件跳转时，工具按原基本块生成带类型的 C# 局部变量、分支和回边。字节与半字跳转表要求有对应的无符号上界比较、只读 ELF 表与函数范围内的目标。回执的 `basicBlocks` 是本次投影实际生成的基本块数。嵌套类型保留原声明层级。编译器生成的迭代器按原接口表、vtable 槽和所选 MethodDef 生成 `MoveNext`、`Current`、`Reset` 和 `Dispose`，供 Unity 协程调度。C# 不能直接声明的编译器成员名使用可区分的标识符，原类型名保存在 `sourceTypes`。闭合集合的构造、字典写入和枚举、组件的泛型挂载与检索，均核对原注册目标或内联代码。文件读取依据原方法的完整读取、短读、空文件和异常落点生成；无法证明的出口保留原 RVA。对编译器内联的集合字段操作，依据原泛型定义、闭合实参及已注册的本地正文恢复；消费端需在目标 Player 核验其托管运行库布局。

对于 `async void` 的结构体状态机，选择入口、原 `MoveNext` 和 `SetStateMachine`。转换器核对接口槽、栈上 builder 副本、初始状态与捕获字段，生成托管 `AsyncVoidMethodBuilder.Start`。支持已证明的 `Task<T>` 等待器和按引用注册的续体。ELF 展开表与托管异常类型匹配的空 catch 可恢复其原后续分支。尚未恢复的等待路径、结果布局与异常处理仍在各方法的 `frontiers` 中报告。

对于拥有多个具体接收类型的虚方法，可将所选虚方法的 MethodDef 加入 `unityComponents.guardedVirtualMethods`。GREA 核对已选具体类的 vtable 槽、覆盖方法和签名。生成的 C# 在调用前检查实际类型，遇到尚未恢复的类型会报告原虚方法、槽号和运行时类型。回执的 `implementations` 记录通过核对的映射，`exactReceiverGuard` 标记带此检查的调用。

泛型接口调用可在 `runtimeHelpers.genericVirtualInvokeData` 中提供跳板的 `rva`、`sha256` 和目的函数的 `implementationSha256`。GREA 从调用方的 MethodSpec 解析接口与槽号，核对接口偏移表的快速查找、后备查找和返回的函数指针与 MethodInfo。消费项目在 `sharedMethods` 选择对应的闭合实现，Player 按实际接收类型调用它。闭合泛型类的静态构造也从已选注册体生成，嵌套类沿用声明类型的泛型实参。

当 ARM64 直接调用 Unity 父类的受保护虚方法时，GREA 核对接收者为当前实例、方法由直接父类声明，并与其 vtable 槽一致。通过核对后生成 C# 的 `base` 调用。调用账本用 `engineBinding: unity-protected-base` 记录该绑定。

对内联读取的 Unity 实例字段，GREA 沿原类型层级核对字段偏移和读取宽度。公开字段可直接读取。对非公开字段，公开非虚属性的原生 getter 必须只读取该字段并返回。调用账本用 `inlinedEngineField` 记录使用的原字段索引。

ARM64 组件可按已注册的字段偏移恢复浮点向量分量、连续字段的整字复制，以及栈上传递的混合值类型。两个相邻的 32 位字段可按原地址成对写入。已证明的双字 SIMD 值按 `st1` 指定的 32 位分量写入匹配的整数字段。`bic` 的首个操作数已证明仅为 0 或 1 时，结果可按原布尔签名传参。`orn` 按目标寄存器的 32 位或 64 位宽度计算取反与按位或。按值记录要求能逐字段核对栈数据，或证明传入记录的全部分块按原次序复制。共享枚举实例按原框架枚举占位类型及底层整数宽度核对代码地址。注册委托时保留具体枚举类型和目标方法。Unity 泛型子组件查询保留原方法、是否包含停用对象的参数和具体数组元素类型。引擎内联属性写入要求公开 setter 的完整方法体与该字段写入一致。

投影 Unity 组件和可序列化类型时，ARM64 与 WASM 共用 v29 自定义特性的读取逻辑，按原程序集和字段 token 定位特性。C# 保留可表示字段的 `SerializeField`、`SerializeReference` 和自动属性后备字段的序列化标记。验证预制体时，可从目标 Player 的 AssetBundle 读回组件路径、脚本类型和字段值，与原包逐项核对。闭合泛型基类的无参构造函数依据注册正文恢复。派生类在调用基类前写入的字段，按原顺序生成 C# 字段初始值。

`flowMethods` 和 `controlFlowMethods` 各接受最多 16384 个不同的 MethodDef。`layoutTypes` 最多接受 1024 个不同的 TypeDef。已注册的闭合委托按实际接收者、方法元数据及 Invoke 签名投影。抽象虚方法保留槽位，由接收者的具体类型执行覆盖方法。非泛型具体类型可沿原父类注册调用闭合泛型基类方法；直接继承的泛型虚槽可以使用所有注册体一致的常量返回值。对于已选择的闭合类型及无参无返回值方法，也可按实际类型实参派发到对应的 MethodSpec，其他实参保留明确的未转换位置。同程序集的内部虚方法保留程序集可见性。对有派生类的接收者，只有原类树的可达实现全部入选且签名一致时，才生成具体虚调用。直接跳转到可覆盖方法的原生地址时，生成独立的非虚调用入口。通过虚表绑定委托时，接收者、槽位、可达覆盖方法和 Invoke 签名须一致。闭合接口参数按实际父类和接口的类型实参检查。闭合方法的整型枚举参数按元数据中的底层宽度传入通用寄存器；原生位域插入保留目标中未被写入的位。非泛型基类的实例字段由原类层级和偏移共同定位，生成代码显式引用声明类型。基类构造前写入不同自有字段的连续常量可按声明顺序生成，原分配和其他可观察操作保留顺序。Unity 事件的订阅和退订核对事件元数据中的声明范围、方法和委托类型。类引用的 ref 实参必须对应原类型的可写位置；不含附加效果的泛型基类构造转发可绑定到原父类的已选无参构造函数。二维数组分配需要原类型描述的秩、未指定上下界的签名、固定长度栈槽和原分配辅助函数。整型二维数组按原生字长计算行主序下标，读写检查总长度并保留两维下界。对已验证的双浮点 Unity 向量，列表元素写入、扩容和索引设置分别按原存储布局及浮点寄存器传参。对浮点分支保留无序比较语义，对原生引擎返回的引用数组保留元素类型。

原生 `RuntimeHelpers.InitializeArray` 填充二维基本类型数组时，生成的 C# 按原维数和字段字节顺序初始化同一数组实例。Unity 四元数的 `Internal_FromEulerRad(Vector3)` 映射到使用弧度的 `Quaternion.EulerRotation(Vector3)`。闭合泛型类上的静态委托目标可按具体 MethodSpec 绑定，保留原类实参与委托签名。

框架套接字的 `Socket.Shutdown(SocketShutdown)` 按原 `System` 程序集的实例方法、整型枚举签名和隐藏参数绑定，保留关闭方向与调用顺序。

对于保存字段地址的前索引加载，转换器核对原字段偏移、寄存器和存储宽度，可将布尔或整型字段作为原 `CompareTo` 的接收者。已投影为自动属性的后备字段通过同一原字段位置读取和赋值，属性位置不可作为托管引用实参。枚举数组和列表按原底层位宽读写，闭合数组只能绑定到元素类型相符的只读集合接口。原生调用省略引用参数时，须由已注册的目标函数和其全部可达路径证明该寄存器未被使用。

原生代码经 `Enum.GetValues(typeof(T))` 遍历枚举时，转换器核对元数据中的元素类型、整数宽度和装箱类型。对于唯一命名的值，C# 可还原枚举名称及反向字典。连续浮点字段的打包写入按原值类型的实际大小、公共可写字段偏移和位宽逐项展开。引用数组的索引保留元素宽度、对象头与原生符号扩展。ELF 导入表确认目标为 `memset`、填充值为零且整个区间由完整可写标量字段组成时，生成逐字段清零并保留原返回地址。泛型构造器按注册的 RGCTX 核对集合分配、空基类构造和保存实例的调用。

对于含只读跳转表的字节数组方法，转换器按原比较和数组元素宽度确定索引上界，核对表项指向原函数范围后生成 C# 分支。无符号除法保留 ARM64 除数为零时的结果，乘减、寄存器移位及字节写回保留原位宽。可在目标包的程序集上用不同索引和子区间与原函数逐字节比对。

对于完整恢复的大型叶函数，第二次控制流分析使用第一遍确认的全部跳表目标计算各块需要保留的寄存器，并再次核对目标集合。配置读取器可把数组元素按原偏移作为 `out` 参数传递，生成的地址计算保留元素宽度、对齐和边界检查。ARM64 字节数组元素作为 `ref byte` 或 `out byte` 传递时，转换器将含对象头的原偏移还原为元素下标，保留 CLR 数组的边界检查。字典构造器保留原键比较器的闭合类型，包括传入空比较器时的重载选择。`Dictionary<TKey,TValue>.Values` 的遍历按注册的枚举器返回布局和 `Current` 读取位置匹配到 CLR 类型。

ARM64 优化可能省略非虚实例方法的接收者。转换器核对该方法各分支在首次写入前对 `x0` 的读取，并检查生成的方法体。满足条件时保留原实例入口，将共享实现放在同一类型的静态方法里。账本以 `withoutReceiver` 标明这类调用。引用实参或委托构造器的隐式上下文经机器码证明未被读取时，分别记录 `unobservedArguments` 或 `unobservedMethodInfo`。构造器中的数组常量须能从已验证的分配长度、元素写入顺序和字段偏移还原。

桌面 Player 可在 `unityComponents.engineBindings` 中选择 `"unity-www-url"`。对注册到原 `UnityEngine.WWW(string)` 构造器的调用，生成的 C# 允许宿主通过 `AppDomain.CurrentDomain.SetData("GREA.Unity.WwwUrl", Func<string,string>)` 转换请求地址。例如，桌面宿主可将包内 StreamingAssets 的绝对路径转换为文件 URI。未注册回调或回调返回 null 时继续使用原地址。回执的 `engineBinding` 标记采用适配的具体调用点。

Unity 目标提供 `Object.GetEntityId().GetRawData()` 时，可在同一列表中选择 `"unity-entity-id-low32"`。它将原 `UnityEngine.Object.GetInstanceID()` 的公开无参实例调用映射为 `unchecked((int)obj.GetEntityId().GetRawData())`。目标引擎中旧接口以原始实体标识的低 32 位返回有符号整数时适用。每个采用此映射的调用点均记录 `engineBinding`。

对于元素为引用的 `List<T>`，工具依据注册的构造器、返回缓冲区和 `Current` 访问器核对 24 字节枚举器。完整的栈复制与写入迭代器字段会生成 CLR 结构体赋值，允许协程跨帧继续枚举。闭合泛型实参在 `methodArguments` 中保留 TypeDef 和实参。类初始化标志引向独立慢分支时，已选类型通过嵌套状态保存静态构造器的正常完成，保留两个分支各自的读写。

使用 `flowMethods` 时，还可在 `unityComponents.sharedMethods` 中提供 `{methodSpec,rva,sha256}` 条目。直接选择及嵌套上下文选择合计最多 4096 条。闭合泛型类可选无参数、返回引用的静态方法，也可选已解析签名的实例方法。非泛型类上的泛型方法可选实例或静态方法，支持已解析的引用参数、32 位或 64 位整数、布尔值及 `ref string`。工具核对调用约定中的 MethodInfo、共享注册项和整段机器码摘要，在原类中生成对应实例的专用方法。若方法或闭合类的 RGCTX 槽引用下一层共享实现，可另加 `{contextOf,slot,canonicalMethodSpec,rva,sha256}`。其中 `contextOf` 可以是已选直接 MethodSpec，也可以是表示已选父调用的数组 `[直接 MethodSpec, 槽号, …]`。对已选闭合类的虚方法，使用 `{contextOf,virtualSlot,canonicalMethodSpec,rva,sha256}` 指定 vtable 槽。在后续父路径中以 `{"virtualSlot": 槽号}` 表示该步。运行时按接收者的具体类型选择已核验的覆写，遇到未覆盖的类型会报告原虚调用地址。`slot` 为从该父调用的 RGCTX 读取的从零开始的槽号；工具用该槽解析具体实参，并核对规范实例的 MethodDef、引用类型共享规则和机器码。回执 `specializations` 记录闭合类型、调用和每条受阻分支的原始指令。`untranslatedManagedCalls` 记录能识别身份的待转换调用。`sourceTypes` 列出每个生成文件的原模块、类型及 Unity 脚本身份，供消费工程解析场景引用。


`grea source export-unity --source snapshot.data --managed-layouts --output new-output` 将同一来源的序列化文件和 `Managed/*.dll` 类型声明放在 UnityWebData 快照中。导出器重建临时 Player_Data 目录，以 AssetRipper Level1 读取场景内序列化的组件字段。导出目录中的声明 DLL 和脚本仅用于解码布局。可运行的方法体另由 SO 恢复。

从单个 AssetBundle 恢复跨包引用时，按来源依赖表传入一个或多个 `--dependency path/to/bundle`。提供程序在同一次导出中打开这些包，回执记录每个输入的字节数和 SHA-256。

路径按清单所在目录解析。默认扫描全部程序集的全部 MethodDef，可分别用 `assemblies` 字符串数组及 `methodIndices` 整数数组缩小范围。缩小范围时，调用方用到的已生成方法也需入选。每次使用新输出目录。

- `Sources/` 按原程序集和类型保存静态 C# 候选。类型和方法分别携带 TypeDef、MethodDef 编号，方法注释给出 token、RVA 和原始字节数。类型以独立命名空间内的类、结构或枚举呈现。浮点支持文件保留每条源指令的舍入边界。
- `methods.jsonl` 给每个入选 MethodDef 一行，记录原包地址、已确定的方法区间、SHA-256 和处置。生成项带源码路径、字段编号及直接调用依赖。支持有界标量运算、字段读写、向前分支、只读数值常量和能够绑定的直接调用。泛型专门化、运行时或间接分派、未解析的布局及其他指令保留原因。
- `global-addresses.jsonl` 记录 v29 带标签的槽位 RVA、只读重定位别名及对应的注册实体。类型记录可包含按 `Il2CppClass::static_fields` 基址解释的静态字段偏移。泛型记录包含 MethodSpec 及已解析实参，字符串记录来自归一化后的 metadata。回执中的 `globalAddresses` 固定索引哈希、分类计数、注册表地址及已识别的初始化器实现。
- 标量模式只在冷路径、热路径和初始化参数均可核对时折叠惰性 guard。生成支持已证明初始化的字符串、受支持签名的类型与方法句柄、无需静态构造器的标量静态字段，以及文件支持的只读段和 GNU RELRO 中无重定位覆盖的标量。原生地址保留为证据，运行时静态存储通过托管字段表达。
- `recovery.json` 汇总按程序集的覆盖、生成源码树及账本的哈希。源码树按相对路径排序，每项以 UTF-8 编码的“路径、NUL、内容 SHA-256、换行”计算整体 SHA-256。仅有声明的类型、运行时辅助函数和已证实的空操作分别处理。退出码 0 表示所选项均已处置，1 表示仍有缺口，2 表示请求或来源无效。
- 在目标项目编译同一批源码，再以相同的初始字段和输入分别运行原始指令与 C#，比较返回值和写回字段。完整闭包差分包含实际的被调用方法。浮点分支和舍入结果可按位比较。整包的可玩性需要独立运行验收。

### 阻断诊断与运行对比

```sh
grea code recover-arm64-report --run new-output --output diagnostics
grea code recover-arm64-report --baseline old-output --run new-output --output comparison
```

`--run` 和 `--baseline` 接受恢复目录、`recovery.json` 或单独的 JSONL／gzip 账本。提供恢复回执时校验账本哈希。比较要求 MethodDef 范围及身份一致，并核对两侧回执中均有的来源哈希。只有账本的一侧仍可统计，`sourceHashesVerified` 标明是否核验了 SO 和元数据。

`firstBlocker` 记录转换器首次遇到的阻断，含原因码、阶段以及可定位时的 RVA、助记符、原操作数和归一化指令形态。转换器先走条件跳转的跳转侧，再走顺序侧。签名、区间、解码和控制流边界可没有实际指令。本地翻译先于调用闭包检查。调用闭包阻断记录首次遇到的受阻调用点及被调用 MethodDef。额外阻断写入 `additionalBlockers`，阻断方法中已核对的直接调用写入 `observedCallees`，旧账本中缺失的原因记为 `legacy-reason-missing`。

`diagnostics.json` 给出首因、程序集、指令形态和原因迁移。收益按方法的已观察修复集计算，包含独立路径的阻断和直接调用链上必须解决的原因。同一路径在首次失败处停止，因此单因收益是后续验证的乐观估算。历史账本缺少完整首阻断点和调用证据时不出具修复集估算。
