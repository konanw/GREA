# C# 基础范围复核与历史方法回挂

> **用途**：说明 C# 基础范围复核、来源资源键到 Unity 资产引用、平台接口与历史方法回挂。  
> **何时阅读**：复核 C# 候选基础范围或回挂历史方法前。  
> **所属技能**：`grea-recover`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。


`grea code audit-foundation` 使用 `--manifest`、`--expected-manifest`、当前 `--project` 和全新 `--output`。schemaVersion 1 清单包含固定 path/sha256 的 metadata（IL2CPP v29）、dump、history 数组及 hostSchemas，另有 assemblies（本批范围）和 gameAssemblies（全部游戏程序集）。按源方法编号去重历史声明，列出当前脚本 SHA、外部程序集及直接挂载类型。历史记录只检查元数据身份和记录之间的一致性；此命令不重新认证 WASM 体或 C# 语义，文件哈希相同也不能代替本工程原生验收。

`grea code inventory-unity-methods` 额外保留 methodFlags、implementationFlags、abstract、external 和 genericDeclaration。没有独立地址的抽象或泛型声明不能直接计为丢失实现；泛型标记不证明已经恢复共享方法体。

`grea code rebase-method-overlay` 使用 `--manifest`、`--expected-manifest`、当前 `--project` 和全新 `--output`。schemaVersion 1 请求包含按恢复顺序排列的 history（path/sha256）及 1–256 项 mappings；每项指定 type/typeIndex、source（历史最终 C# 的 path/sha256）与 targets（asset/guid/before）。source 必须匹配该类型最后一条固定历史脚本的 after，历史输入的 metadata/dump/有序 segments 必须完全一致。工具合并方法编号，重新检查声明、槽位、WASM 体哈希及目标原文/GUID，整批通过后生成 overlay.json、candidate/、before/、translations/ 及 expected-method-signatures.json，不修改当前工程。签名目录逐个目标 GUID 固定源方法编号、参数类型、ref/out 方向与返回类型，可由原生 UnityRuntimeMethodHosts.VerifyMethodSignatures 核对当前编译结果；同名类型的不同程序集载体分别验证，不把按名称找到一个类当作全部载体通过。C# 翻译仍沿用历史人工审阅，不声明自动完成语义证明。

候选编译与运行验证通过后，资源采用使用 project adopt-plan/adopt-apply（已有采用状态沿用保存的 generation，不用局部 before/ 替换既有基线）。已有脚本的方法恢复可用 code apply-unity-method-overlay：逐项固定当前原文、目标 GUID 与来源方法体，更新 .cs 及显式指定的支持文件或程序集定义；before/ 保留复原证据，随后必须在当前工程重新编译和运行。它不更新资源采用 generation，也不把资源事务的冲突标成通过。继续原生核对受影响 Prefab 的脚本类型、原节点和 GUID，进入 Play Mode 测试受影响行为；保留失败记录与尚未验证的原业务、平台及 Player 边界。不要用同名类型搜索替代显式 target GUID，也不要将重复程序集载体重复计入唯一源方法数。

`apply-unity-method-overlay` 可显式提供最多32项 `assemblyDefinitions`。每项固定 `sourceAssembly`（dump Image 名去掉.dll）、`asset`、`guid`、`before`（新建为null）、`after`、`translation`、`metaTranslation`、`metaSha256`。目标仅限 `Assets/Game/Scripts/Recovered.<12位小写十六进制身份>.<源程序集>/` 内的.asmdef；原Assembly-CSharp使用Main别名。JSON仅接受name、references、autoReferenced（布尔值，可省略）、rootNamespace；不接受新增编译开关、二进制引用或约束。工具核对所覆盖的已审阅脚本/方法TypeDef属于该源Image、名称无重复、没有嵌套asmdef或同目录/下级目录asmref转移编译归属，并在任何源码写入前检查全部指纹和GUID。可按before修改已有定义，.meta保持一致；也可令before与after相同，固定既有程序集而不修改内容，确保新增脚本属于原源Image。未提供assemblyDefinitions时不声明已完成这项源程序集归属检查；不更新源采用generation，也不声称跨文件原子写入。在显式固定的程序集目录内，新建普通非泛型、非嵌套、非partial类型还会核对其他C#文件中的完整类型名，包含不同文件名的支持类；使用本次scripts/companions的预期最终内容，因此允许通过固定before/after的支持文件修订清退旧简化实现。不同命名空间和下级独立程序集不混算；条件编译、partial、泛型及嵌套类型仍由原生编译验证，不宣称静态检查覆盖全部C#语法。引用是否可用、是否成环、实际程序集与方法绑定仍须Unity编译和原生回读验证。

方法盘点与 `apply-unity-method-overlay` 的来源清单可提供最多4096项 `genericInstances`，每项为 `typeIndex`、`methodOrdinal`（该类型内零起始声明序号）、`slot`（整数槽位）、`instance`（dump中该条GenericInstMethod的完整显示名称）。每个声明只能选一个实例；必须属于所选泛型TypeDef或泛型方法，原声明为RVA -1且不是抽象方法。工具按元数据顺序核对所属声明、实例名称及槽位，再固定实际模块、函数索引和体哈希，不从邻近方法或同名实例猜测。输出方法行保留 `genericInstance`，采用时必须一致；这类方法始终需要人工语义审阅，禁止套用普通字段自动提升。源泛型类型名保留反引号元数，C#文件名使用不含元数的类名。原生签名验证遇到MonoScript无法返回开放泛型类时，只在Unity实际为该GUID文件编译的程序集内查找精确类型，并校验文件名及泛型定义。已选共享方法体不代表所有泛型参数均已验证；约束、实例行为及调用业务须另外测试。泛型实例清单目前不经历史rebase入口自动合并，历史迁移仍需显式重新固定来源。

方法盘点还从固定的 v29 元数据读取 `genericContract.typeParameters` 与 `genericContract.methodParameters`，逐项保留 name、position、flags 和 constraintTypeIndices；未找到函数槽位的泛型声明也保留该合同。dump 可能省略 `where T : UnityEngine.Object` 等约束，不能据此当作无约束类型。参数归属、顺序、flags 或表范围异常直接拒绝；constraintTypeIndices 是原始注册类型索引，复杂约束须用已固定的注册表继续解析，不猜名称，也不把盘点输出当作目标代码已经满足约束。Unity 验证须反射核对实际类型/方法约束，并测试合法实例。

`grea code compare-serialized-fields` 对比原生读取的字段快照，要求固定 `--before`/`--expected-before`、`--after`/`--expected-after` 和全新 `--output`。每份 UTF-8 TSV 不超过 2 GiB，逐行五列：Assets 资产路径、非零持久 localID、propertyPath、SerializedPropertyType、值。每个组件的行必须连续、属性路径唯一且按序排列；字符串值由采集器编码，ObjectReference 值必须是 `GUID:localID`、`null` 或 `missing`。比较器不执行 Editor，也不把两份相等快照当作完整业务验收。

Unity 的 SerializedProperty 迭代器可能在引用父属性下继续暴露临时内部字段。原生采集应在 ObjectReference 后使用 `Next(false)`，引用父行记录持久 GUID/localID。对于已有完整快照，比较器仅剔除已有 ObjectReference 父行之下的内部子行，保留引用父行及所有普通字段；普通的 `m_FileID` 数值字段仍参与比较。输出 `equal`/`different`、原始/有效行数、剔除计数与前20处差异，引用值或真实字段变化不会被过滤。不同快照返回数据中的 `equal: false`，调用者必须检查，不能只看进程退出码。

历史方法依赖额外运行时源码时，`rebase-method-overlay` 可接受 `companions`（最多 128 项）。每项明确 source 与 meta 的 path/sha256、目标 asset、guid，以及 role 为 `reviewed-runtime-support`（仅 .cs）或 `license`（仅 .txt）。支持文件与方法计数分开，不因为运行时支持文件可编译就计作源方法恢复。工具保留许可、固定文件和 metadata，拒绝占用路径、GUID 冲突和符号链接；已有同内容文件可复用，异内容文件不能覆盖。`apply-unity-method-overlay` 在主脚本写入前验证整批支持文件，写入支持文件后再进入原生编译；中断后可按相同指纹接续，但不宣称跨文件原子事务。采用开始及完整来源/GUID检查后、第一次写入前均复查 Editor 状态；后一次检查会拒绝验证期间已打开的工程。该检查只是进程状态观察，不是排他 OS 锁，调用方仍须等采用命令成功退出再启动 Editor。正式脚本、候选和支持依赖都要在当前工程验证。

`apply-unity-method-overlay` 的 `reviewed-runtime-support` 项也可显式提供 `before`（64位小写SHA256）来修订已有支持源码。目标源码及.meta必须已存在；源码必须匹配before或after，.meta字节和GUID保持固定，未知本地改动仍拒绝。省略before时沿用仅新增/同字节复用规则，license不接受修订。原生失败后的修订应保留旧翻译、旧清单、失败回执和修订依据，再对候选与正式工程复验；提供before并不等于语义已获自动证明。

若已审阅的 C# 翻译将源编译器匿名方法改为具名辅助方法，可在 mapping 的 `nativeMethods` 中按源 metadataMethodIndex 显式指定 owner/name/isStatic。只允许源名称含编译器生成标记、目标仍在所选组件类型内；不允许借此改变普通参数或返回类型、跨组件匹配或跳过源体校验。生成签名保留 sourceOwner/sourceName，分别报告来源身份与实际编译入口。

`code audit-foundation` 可用 `excludedTypes` 固定当前不恢复的模块：每项明确 `typeIndex`、完整 `type`、`disposition:"archive-only"`、非空 `reason` 和 `evidence:[{path,sha256}]`。工具核对原元数据身份、来源程序集和范围裁定指纹，拒绝重复或未绑定的排除；不按关键词自动跳过类型，也不隐式排除子类型或公共依赖。报告保留原 `scopeDeclarations` / `historicalUniqueMethods`，另列 `activeScopeDeclarations`、`excludedScopeDeclarations`、`activeHistoricalUniqueMethods`、`excludedHistoricalUniqueMethods` 及逐方法排除表。范围排除不计恢复完成；该动作不删除、搬迁或修改工程资产，已编译/已采用的旧产物仍须单独检查实际入口与引用。

用户明确要求小游戏仅保留资料时，独立子包与主游戏内活动小玩法分别登记。先固定原件、证据和已有回执，再停止相关恢复、采用和运行接入；共享平台接口、资源SDK、公共数学/协议等仅依据主游戏的实际依赖保留。小游戏渠道平台能力不等于内嵌小游戏模块，不可仅因名称含 MiniGame 就排除主游戏平台层。原统计、当前有效范围和用户排除三套数字分别报告，不能借范围调整使未知剩余项自动验收。

`code audit-foundation` 同时输出 `expected-provider-api.json`：逐一对齐外部直接挂载类型的 dump 声明顺序、元数据索引和参数数目，保留抽象/无独立地址的方法，无法解析的声明单列；普通泛型参数保留名称与元数，不能从分母删除。可信原生验证器 `UnityRuntimeMethodHosts.AuditProviderApi(evidenceDirectory)` 可在目标 Editor 中读取此文件，只反射已加载的目标程序集，不加载来源 DLL、不调用提供者方法；输出 `provider-api.json`，记录每个目标程序集路径及 SHA、声明签名匹配、继承提供、新增可选尾参数及默认值、访问/虚方法标志变化、缺失或歧义。

泛型方法约束从原始 v29 元数据读取容器归属、参数名称/顺序、flags 和约束类型；当前支持直接指向非嵌套、非泛型 TypeDef 的约束，最多16个参数、每参数64个约束。目标原生输出独立的 `genericConstraintStatus`（match、mismatch、source_unknown 或尚未匹配），记录实际约束；方法签名形状匹配不能掩盖约束不同。复杂注册类型或不完整元数据保留未知原因，不假定无约束。平台接口验证也核对明确给出的约束。此检查尚不证明字段布局、方法行为或完整业务等价。必须保留未匹配行，并在项目内固定输入与原生输出身份；审计执行成功不代表兼容全部通过。

历史翻译发现错误时，`rebase-method-overlay` 的单个 mapping 可增加 `correction`：`source` 为修订 C# 的 path/sha256，`methodIds` 为此次复审的历史方法编号，`reason` 写明修正依据，`evidence` 为1–64份静态指令/复审证据的 path/sha256。原 mapping.source 仍须匹配最后一份历史脚本，不能用修订内容冒充历史版本。工具校验修订前后身份、编号归属和证据哈希，重新核对全部原方法体，输出 `reviewed-corrections.json` 并在 overlay 保留修订记录；不修改历史文件，也不自动证明修订语义。原生签名、数值边界和受影响行为须重新测试。原包自身的缺陷与翻译错误分别记录，不能把改过的游戏规则称为原样恢复。

字段比较也单列同一资产/localID/propertyPath上 Integer↔Enum 且完全相同 int32 数值的类型恢复：`integerEnumTypeChanges` 记录数量、`storedValuesPreserved` 只表示这些迁移以外没有值或身份变化。`equal` 仍为 false、原始差异仍保留，不能静默把类型迁移标为完全相同。采用方须结合来源枚举定义核对；改值、改引用、其他类型变化或超出int32范围不会被归入此类。

## 来源资源键与当前 Unity 资产引用

`grea asset prepare-resource-bindings` 使用 `--project`、`--manifest`、`--expected-manifest`、全新 `--output`。schemaVersion 1 清单包含 1–10000 项 bindings，每项为 key、当前规范目录下 asset、guid、sha256、metaSha256；evidence 为 1–64 项来源 path/sha256。可选 consumers 固定需加入运行时引用的 `Assets/Game/Scripts/` 下 asmdef 的 asset/sha256。键规范化只转换 ASCII 大小写和路径分隔符，拒绝空段、`.`、`..`、冒号及超过1024字符的键；归一后重复键拒绝，别名需显式列出。工具固定源资产及 metadata，生成独立候选和 `resource-bindings.json`，不搬动原资产、不改原 GUID。

`grea asset apply-resource-binding-sources` 使用同四个参数，manifest 指向上一步生成的计划并固定其 SHA。Editor 须关闭。工具重新检查来源证据、资产/meta、目标源码和 asmdef，只写运行时加载器及程序集引用；已有相同内容可接续，漂移或孤立 meta 拒绝。回执 `code_staged`、`native=not_run` 和 `resourceAssetsCreated=0` 明确表示尚未生成 Unity 原生引用资产；多文件写入不是原子事务。

随后将候选中的受控 Editor helper `ResourceBindingWriter.cs` 临时放入工程 Editor 目录，通过原生 Unity 调用 `ResourceBindingWriter.Build(planPath, expectedSha256, outputTsv)`。它在写入前全量核对计划哈希、规范路径、键、原资产 SHA/GUID 和目标占用，再用 AssetDatabase.CreateAsset 创建原生 ScriptableObject 引用。目标为 `Assets/Game/Content/Config/ResourceBindings/Resources/Grea/AssetBindings/<规范键SHA256>.asset`，已有一致引用可复用，身份冲突拒绝。每个源键一个引用资产，运行时 `Grea.Runtime.Assets.GreaAssetLoader.Load<T>(key)` 按键延迟加载，缺键和类型不匹配返回 null，键身份异常抛出；不把所有 Prefab 放进一个会整体加载的目录对象。

采用前必须核对原生引用读回、当前程序集编译、Play Mode 的真实资源键加载、原资产/meta SHA 和受影响原节点字段，清理本次临时 Editor helper。原始资源键必须有来源证明，不能由显示名称猜测。此能力是当前工程资源适配，不是原游戏资源管理器或业务恢复；同名组件来自不同程序集时仍为不同 CLR 类型，不能静默换类丢字段。

字段比较同时单列 `integerBooleanTypeChanges`：仅在资产/localID/属性路径相同、值严格为相同的 `0` 或 `1` 时，报告 Integer 与 Boolean 的模式变化，仍保留 `equal=false` 与完整差异。不将非零整数自动折算为 true，不掩盖数值变化；是否符合原字段定义还须核对来源元数据。


源局部函数的参数包含不可直接书写的 `组件.<>c__DisplayClassN_M` 时，单项 `nativeMethods` 可附 `parameterTypes` 显式映射到同一组件的具名嵌套类型。只接受出现在该源签名中的编译器闭包类型，拒绝普通类型、跨组件类型、无使用项及改变 ref/out/in；输出额外保留 sourceParameters 和 explicitClosureTypes，当前编译签名仍精确核对。闭包字段结构、捕获状态及方法行为需另外复审和原生验证，名称映射不证明布局或语义等价。

原生辅助方法 `UnityRuntimeMethodHosts.SerializedLeafValue` 提供字段快照的稳定叶值编码：字符串为 UTF-8 Base64，浮点使用 invariant round-trip，ObjectReference 使用持久 GUID/localID。Gradient 单列插值 mode、目标引擎可用的 colorSpace、全部颜色键（time/RGBA）与透明度键（time/alpha）；未支持的叶类型明确失败，不用 ToString 摘要吞掉内容。采集器仍负责逐叶遍历和跳过引用内部子属性；对比结果不是整页视觉验收。

来源资源引用候选同时提供 `GreaMaterialInstance.cs`。这是目标工程的材质所有权适配，`Acquire(Material)` 创建或复用独立运行副本，`Source` 保留原引用；传入已拥有的副本不重复克隆，传入 null 或 `Dispose()` 释放本实例所有权，释放操作可重复。Play Mode 使用延迟 Destroy，编辑模式使用 DestroyImmediate；不对源材质写入。按控件变化的灰化、描边、贴图参数或渲染队列应先取得其独立副本，不能直接改资源资产或公共缓存；固定不变的缓存变体仍可共享。方法恢复候选须分别验证源材质序列化内容/dirty 状态未变，以及两个控件之间的状态隔离。生成或采用源码不等于这些运行验证已经完成。

资源绑定清单可显式添加 `runtimeFeatures: ["asset-request"]`，生成 `Assets/Game/Scripts/Services/Resources/GreaAssetRequest.cs`；不指定时保持原候选文件集合。未知或重复能力名拒绝。`GreaAssetRequest<T>` 是目标资源提供者，使用 Unity `Resources.LoadAsync<GreaAssetBinding>` 读取已有键绑定，通过 `LoadAsync(string, Action<T>)` 返回原资产引用。`Cancel()` 解除旧完成回调、废弃请求代次；`Destroy()`／`Dispose()` 另清空持有引用并设置 IsDestroyed，后续新请求可重用句柄。缺失绑定或类型不符回调 null；绑定内部键不匹配抛出错误，绝不伪造成功资源。该适配器不取消 Unity 底层磁盘读取，不销毁或卸载共享资产；调用方须在释放控件时释放句柄。实际采用必须在 Unity Play Mode 验证换请求、取消、释放后重用、缺失资源及资产身份；不能将其计为原游戏 ResHandle／资源管理器源码恢复。


`inventory-unity-methods` 与 `apply-unity-method-overlay` 支持 `integer-constant`：仅接受无局部变量、完整的 i32.const 后直接结束或 return/end 的函数体，返回类型限定 bool/int/uint；bool 只允许0/1，uint 保留32位位模式。拒绝越界LEB128、out参数、额外指令、枚举/对象/浮点返回。该识别说明原方法是常量返回，不能据此推断平台功能已实现；候选计数与挂回工程并原生验收的方法计数分开。

`inventory-unity-methods` 与 `apply-unity-method-overlay` 识别普通及 readonly 实例字段（含编译器属性后备字段），排除 static/const，按原始字段偏移恢复；readonly 不等于可写，也不代表依赖类型已完整恢复。`numeric-accessor` 同时支持来源字段类型严格相同的 uint 属性；setter 参数必须为 value。`uint-state` 只识别完整的实例 uint 字段自增一或与单个 uint 参数相等比较：核对字段偏移、加载/存储对齐、WASM 返回类型及全部指令，拒绝其他算术、不同字段、静态方法和多余指令。自增生成显式 unchecked，保持 uint.MaxValue 回绕为零；不猜测零代表取消，也不把该识别当完整异步生命周期恢复。

恢复源码、翻译模板、批次清单和验收回执不是 Unity 缓存。新批次把这些资料及原件引用保存在对应游戏项目内，固定源码哈希与原元数据/有序WASM段身份；不要把唯一证据放在工具仓库的 `.private` 目录。退役工具目录前核对在用清单的依赖闭包，并在项目内保存仍被引用的资料。历史资料已丢失时，保留旧清单的原身份与缺失记录；从现存原件重新核验并生成新候选，不伪造旧模板或把新源码冒充旧哈希文件。当前已采用源码可独立按原方法体身份、源码哈希与原生回执复核。


`grea code prepare-method-fragments --manifest request.json --expected-manifest SHA256 --output new-output` 用于尚未恢复完整原类型的常量方法。请求 schemaVersion=1，固定 metadata、dump、有序 segments 的 path/sha256，methods 为1–1024个不重复的元数据方法编号。工具重新核对完整原方法体，只处理 integer-constant 可证明的 bool/int/uint 返回；参数限定 bool/int/uint/string/byte[]/UnityEngine.Object。输出 fragments/*.cs.txt 原成员片段、method-fragments.json 和 GreaRecoveredMethodBodies.cs 独立验证类，不创建原宿主类型、不猜基类或接口、不修改工程。原dump里的可选默认值保留到 optionalDefaults；片段和验证类显式要求全部实参，避免默认值后仍有必填参数的非法C#顺序。验证类即使通过Unity，也只能证明该方法体的执行，不计为原类型或工程已接入。

同一 `prepare-method-fragments` 命令也接受 `profile: "instance-state-v1"`，保留上述 source pins、schemaVersion 与 methods，另要求 `metadataRegistrationAddress`。此模式输出**方法体片段**而非完整类：支持有序构造字段赋值/空构造、严格类型的实例访问器、int32枚举状态比较、Vector2/3/4、Quaternion、Color 的完整位拷贝。字段偏移同时核对原metadata、dump及注册表；参数/返回身份和原WASM ABI须一致。引用复制保留身份，不执行Unity对象相等运算；泛型引用只在证明其为引用类且字段/签名共享同一原始generic-class身份时接受，报告 `genericArgumentsExpanded: false`，不猜缺失的泛型参数布局。缺失字段证据记入 `fieldGaps`，需要它的方法保留在 `blockedMethods`，默认不补缺字节；只有下述静态内存初始化合同能够证明的省略零字节才可读取。部分匹配返回 partial，不代表整批完成。

状态片段还支持返回同一实例的链式赋值、按原位模式生成的f32常量、严格匹配的原始空操作/常量返回/参数原样返回。空操作只有完整原方法体确实无操作时才生成，不能拿空壳补未知逻辑。静态快速模式接受已证明的空操作、常量或参数原样返回，其他组合可进入下述类型化IR；不据此推断静态字段或类型初始化。`nestedStateTypes` 可列最多64个原类型编号，开放一层嵌套引用写入；嵌套字段仍核注册偏移/类型。跨宿主私有后备字段只在原public setter的签名及完整单赋值体都可证明时改用属性访问，保留null异常及赋值顺序。数组引用仅支持可证明的非泛型、非嵌套元素身份。

精确快速模式未匹配时，`typed-state-ir` 可组合字段读写、引用身份/整数比较、int32回绕算术/位运算/有符号与无符号右移、select、f32比较/加减乘除/整数转换、无栈携带的结构化if/else及返回。支持最多32个i32/f32源局部变量及同类型参数重赋值；局部读取、字段读取和调用结果在原顺序物化，保持读写别名和异常顺序。i32局部不得擦除引用类型；重写this/MethodInfo、i64/引用局部、循环、全局内存、任意指针/结构体ABI和异常处理仍拒绝。浮点算术通过内置GreaWasmFloat32保持每步binary32舍入；requiredRuntimeSupport与runtime-support文件单列，采用时须在消费程序集固定对应builtin companion；不承诺NaN载荷身份。

调用转换按原metadata方法、原表槽/模块函数、WASM参数返回ABI绑定：支持唯一的非泛型非虚普通方法；同宿主实例调用只允许this，跨宿主只开放原public static方法。跨模块间接调用还核对消费模块typeIndex对应的完整ABI。共享函数体不能挑选一个原名字；未知导入、虚调用、构造/属性/操作符、含生成标识符的宿主均保留缺口。MethodInfo必须为null或精确原方法定义使用点。输出stateIR的call操作固定被调用源码身份，并列dependenciesNotClaimedRestored；生成调用不等于被调方法已恢复/可采用。若delegateBindings已提供经固定审阅的metadata initializer，可剥离只含已解析类型/方法使用点的完整初始化保护块；有额外效果的保护块拒绝。

可选 `staticMemoryInitialization` 用于原WASM确实省略零字节的静态初始镜像。必须含 `definitionSegmentSha256`（有序segments的第一段）、`bindings:[{segmentSha256,importModule,importName,exportName}]` 和 `reviewedEvidence:{path,sha256}`。审阅须包含原加载器固定身份及共享内存关系。GREA复核主模块定义唯一、非共享wasm32内存，每个后续段只导入同一内存、导入导出名称/索引/limits相容，无start节，全部active data在初始内存边界内。仅在此合同成立后，按模块定义的初始页数读取未被active data覆盖的零字节；默认严格读取不变，未知宿主内存和边界外不补零。输出static-memory-initialization.json记录合同、初始大小和实际读取的零字节位置；这是数据初始化前提下的静态初始镜像，不是运行时快照，不执行原WASM。

写入范围检查追踪标量存储、`memory.init`、`memory.copy` 和 `memory.fill` 的目标地址与字节数。闭合且未导出的内存允许已证与表区间不相交的有界写入，分支合流后失去证明的地址仍保留缺口。共享同一内存的分片可检查固定加载器里直接绑定的 `Uint8Array.copyWithin` 导入、原样传参的有条件转发，以及堆视图显式写点。调用点回执记录 WASM 字节偏移、目标区间和复制来源区间。相交候选仍须证明在读表前可达，未知地址、间接宿主效果和未覆盖的别名须继续追踪。

已固定原读指令和调用目标时，可从读点回溯函数入口、调用者和能够正常返回的被调方法。分析按 `br`、循环回边、条件块及返回截取先于首个已识别读点的路径。带明确槽号、表身份及匹配 ABI 的间接调用按原活动元素提供候选；可变宿主表、分割加载时序和运行期槽值仍需独立证明。跨函数没有合上的调用边、启动前其他宿主回调及未解析的写地址须在回执保留。

有界查表可记录初始镜像各字的来源，包括零初始化位置、活动段编号、原文件偏移、覆盖范围及摘要。若运行期写入无法排除，工具可把精确匹配的内联载入恢复为唯一原读表方法的调用，保留读表时点和原有越界分支。跨程序集的内部读表方法通过 `requiredLookupReaders` 装入原声明程序集。原方法仍列入依赖闭包，调用者正文、读表实现和实际运行分别验收。

`typed-object-ir` 在同一入口继续处理有原布局证据的对象和结构体：目前仅展平1–16个连续、公开float实例字段，核对v29 wasm32注册表中的8字节装箱头与dump未装箱偏移；隐藏返回指针必须在每个返回路径写全。支持源类型使用点对应的静态字段区（IL2CPP类指针偏移92）、保留引用身份的局部别名、标量分支合并，以及单个可证明的block退出转为if/else。静态字段指针和返回区别名保持编译期地址身份，不生成对象副本；未证明的属性读取不能借用仅验证过的setter。

结构体调用和临时栈帧仅处理完整平衡的编译器分配/归还序列：固定16字节对齐、最多1024字节，禁止中途重写帧指针/全局或提前返回。访问限定有界、4字节对齐且类型已证明的字，读取前须有确定写入；输出为普通C#局部及Vector等值，不向项目植入线性内存或解释器。原调用仍核对方法/表槽/ABI；允许精确引用类型接收者上的public实例调用，getter/setter另核对v29 property表归属。已证明的公开float记录返回值写入类型化暂存区，结构体参数由已初始化的完整记录构建。对象IR支持i64 load/store、左右移/或、i32无符号扩展和截断，把相邻已证明的32位字拆成类型化字段或局部，float位拷贝保留位模式；不把任意数值解释为引用，仅常量证明为零时可写null。任意指针、循环和一般状态机控制流仍拒绝。

原编译器生成的同宿主零参void回调，可在原注册方法完整匹配两次委托分配/绑定/存储的情况下输出 `native` 映射与 `registrationBinding`。映射名固定为 `GreaSourceMethod<metadataMethodIndex>`，不是游戏原名；原签名、token、方法使用点、注册字段与原注册体SHA保留。`integrationSources` 只替换该原宿主、原注册方法中唯一的零参块lambda注册，接到新增的具名私有回调，并保留其他注册和方法。拒绝捕获参数、歧义注册、名字碰撞或缺失原backing字段；不自动采用未恢复的另一回调，也不把局部替换声称为整段注册方法恢复。完整成对注册可输出fluent-delegate-pair，只有两个被调回调均被本次显式选中时才允许整体集成。已映射的具名私有回调可按唯一签名更新；重复、歧义或没有源绑定的函数拒绝。每次仍固定宿主基线和SHA，不猜二次补丁。

零参委托调用须证明原System.Delegate的invoke_impl/method/method_code字段、同一引用来源及完整间接调用ABI；仅接受紧邻dispatch的global3写读暂存。生成普通C#委托调用，保留null时序、异常和多播顺序；原运行时Invoke列为依赖，不计源业务恢复。

生成状态机候选目前只接受最多16项、连续0起始的嵌套block/br_table分派，各非末尾分支须返回，不能任意跳转或贯穿。原状态/当前值/捕获字段按metadataFieldIndex映射，参数映射保留原名；捕获接收者的父类调用须由原继承链证明，字符串须来自原元数据字面量。此能力仅生成受限候选，不表示完整MoveNext、循环、异常、分配及被调依赖已恢复；仍须完整宿主编译和独立行为验证。

`delegateBindings` 可列最多16个不同原模块/构造方法组合的显式运行时ABI（同模块的initializer/allocator必须一致）：每项 `moduleSha256`、`constructorMethodIndex`、`reviewedEvidence:{path,sha256}`，以及 `initializer`/`allocator`/`constructor` 三个 `{kind:"direct"|"indirect",index,typeIndex}`（direct的typeIndex须为0）。只匹配完整的枚举状态写入、元数据初始化、分配原委托、绑定当前实例方法并返回自身；工具核对原MulticastDelegate定义、运行时构造方法的原表槽/函数与完整WASM ABI、字段类型、method-definition使用点及Invoke签名。helper语义仍依赖固定审阅，不从形状宣称运行时helper已经反编译。绑定目标列入 `dependenciesNotClaimedRestored`，恢复注册方法不等于恢复目标回调算法。

可选 `integrationSources:[{typeIndex,path,sha256,methods}]` 固定最多64份已有原宿主源码及本次要合入的已匹配方法。按token和精确宿主/重载定位，只替换完整普通方法体、精确匹配的现有属性访问器，或有成对源访问器证据的自动属性；注释、其他成员、既有提供者及null/bool字面默认值保持。输出 `integrated/` 候选及哈希，不写工程；不支持的声明、重复目标、歧义或未匹配方法拒绝。编译和项目采用仍走原生验证与overlay。`blockedMethods.attempts` 保留各识别器失败原因，避免最后一个失败模式掩盖整批的真正缺口。

资源替换/释放另需显式 `stateBindings`，每项含 `metadataMethodIndex`、原模块 `moduleSha256`、虚调用helper的 `functionIndex`/`sha256`、目标 `virtualMethodIndex`、`fieldOffset`，以及人工核对虚调用语义的 `reviewedEvidence: {path, sha256}`；释放最终状态再给 `stateOffset`/`stateValue`。工具校验完整控制流、原虚槽、无参void签名和字段宿主类型，但helper语义仍依赖上述固定审阅，不能单凭函数名推断。输出保留同引用不释放、dispose-before-clear、异常与回调重入顺序；未匹配的时间/业务分支继续审阅，不猜成功路径。

状态模式另输出 `state-validation-plan.json` 和 `GreaStateValidation.cs`。将验证支持临时放入原宿主程序集，调用 `CheckAccessor(owner, property, field, values, getter, setter, check)`；调用方提供至少两个独立且符合类型的值及断言回调。验证器直接写后备字段核对getter、直接读后备字段核对setter，并检查其他字段未改变，避免getter/setter同时写错仍互相自洽。引用按身份比较，Unity向量/颜色/四元数按浮点位比较；生命周期须另提供重复释放、异常、取消和重入场景。测试代码不计为源方法；等待Editor退出再移除，原宿主编译、签名与Play Mode验证通过后才能正式采用。

`GreaStateValidation.CheckMutation` 接受原实例、MethodInfo、实参、调用方独立给出的字段期望字典、期望返回/异常类型、显式嵌套引用字段名及断言回调。验证直接观测所有实例字段及指定的一层嵌套字段，检查未指定状态不变，并在完成后恢复测试状态。`DelegateBinding {Target,Method}` 专门检查单播委托的目标与方法身份；普通回调实参仍按引用身份核对。不可把生成的赋值列表直接当独立行为期望。

`grea code plan-method-batches --manifest request.json --expected-manifest SHA256 --output new-output` 固定完整待办分母。请求只含 `schemaVersion:1`、`inventory:{path,sha256}`、`metadata:{path,sha256}`、`batchCount`（1–64）、`minimumMethods`、`priorityTypeIndices`（可为空）。inventory须含methods，每项metadataMethodIndex/typeIndex/token/name按原v29元数据复核；最多262144项，拒绝重复ID或不足每批最低量。按宿主和原方法序排列、均衡分批，跨批宿主记录sharedOwners，后续生成仍须保留完整声明及依赖。输出固定batch清单、SHA256和method-batches.json；源方法体、抽象声明单列。计划计数不是生成或采用计数；同一源码体的多个原ID保留，重复回执不得重复加数。只有固定批次每个选中ID都有独立原生证据与精确工程采用回执，整批才可通过，未支持和验证失败项不能以占位实现冲抵最低量。

固定批次覆盖检查复用code模块的 `method_batches.audit_coverage` 与 `UnityRuntimeMethodHosts.AuditProviderApi`。前者要求每个固定ID都有且只有一行原生检查结果，逐项核对生成源身份、完整宿主声明、生成/依赖/行为/采用状态，拒绝遗漏、重复、跨批冒算和未验证采用；调用者固定输入回执的SHA。后者读取 `expected-provider-api.json` 的methods（index、owner、name、result、parameters、isStatic、preparation、sourceFlags，及可选targetAssembly），输出逐项缺类型、缺签名、flags变化、精确匹配等结果；显式targetAssembly时只查该已加载目标程序集，嵌套类型用原声明链的“+”，不加载源DLL、不执行待审方法。签名存在不等于逻辑恢复；全批扫描完成也不等于整批验收。行为回执和正式采用必须独立提供，未生成宿主也保留在覆盖分母中。

`grea code prepare-owner-candidates --manifest request.json --expected-manifest SHA256 --output new-output` 按完整原宿主批量生成候选。请求 schemaVersion=1，固定 metadata、dump、有序 segments 的 path/sha256 及 metadataRegistrationAddress；typeIndices 为1–1024个不重复原类型编号，总原成员不超过32768。内部按1024成员分块复用 instance-state-v1，不需逐方法调用。输出 owners/<typeIndex>/source.txt、可渲染声明的 *.cs.txt、分块片段和 owner-candidates.json；declaredMethods 包含无独立地址的原成员，不因 abstract 或泛型缺槽而丢失。保留原类名、继承、字段及方法；支持普通/静态/抽象类、结构体、接口、C#整数底层类型枚举和经原泛型表核对的类型/方法参数。泛型 class/struct/new() 约束保留；注册类型约束按固定metadata/WASM解析；协变/逆变暂留 renderBlocked。属性按 v29 property 表核对原getter/setter归属，支持只写属性和Item索引器；未恢复泛型方法显式抛错，不从某个具体实例推断所有类型参数行为。原字段 ThreadStatic、NonSerialized、SerializeField 和类型 Serializable 标记保留；其他属性未声明完整恢复。

整批语义编译可复用 `grea code csharp-inspect --project candidate-sources --toolchain compile-inputs.json --out new-report`，显式提供来源程序集的参考DLL、defines及候选源码。隔离聚合编译只用于收集共性声明/依赖诊断，不等于原程序集身份验证或Play Mode。生成器按每个原字段/参数/返回的注册类型单独限定dump中的Object，避免System.Object与UnityEngine.Object歧义；不能使用全文件别名把两者混为一类。原extern声明留在declaredMethods，候选移除extern并保留显式未恢复体，编号记在managedExternCandidates；不连接原SDK、不计为平台功能恢复。

普通具名嵌套类/结构体/枚举和原MulticastDelegate可输出 memberFragment，并记录 declaringTypeIndex；声明仍属于原父类，不另造同名顶层类。父类在同批且可生成时，把成员嵌入完整父候选并记录 embeddedTypeIndices/embeddedIn。原委托构造/Invoke由C#编译器生成，runtimeDelegate 单列，不计为原方法体恢复。编译器生成状态机/闭包名、泛型嵌套、操作符和未支持的显式接口继续保留证据。生成量须分 renderedOwners（完整宿主文本）与 nestedMemberCandidates（嵌套成员片段），不能相加冒称可独立编译的类型数。

可选 `dependencyClosure:{assemblies:["Assembly-CSharp","GameBase"],maxTypes:4096,maxMethods:32768,includeTypes:[]}` 先从原metadata/注册类型追踪父类、父宿主、嵌套类型、接口、字段、方法签名、泛型参数及约束依赖。assemblies须为dump中明确的源程序集名称；根类型须在允许集合内。maxTypes 为整个闭包的1–4096类型上限（不低于根数量），maxMethods为1–32768；可选includeTypes显式纳入不超过类型预算的不同外部TypeDef，不因此放开其整个程序集。达到上限或缺字节时保留gaps；外部程序集类型单列externalTypes，不生成框架替身。依原类型命名空间补导入，嵌套枚举保留原父宿主。输出declaration-closure.json区分rootTypeIndices与dependencyTypeIndices；complete只说明这层声明依赖扫描无缺口，不代表被调用方法的传递逻辑闭包、可编译或可采用，依赖成员不计入固定批次新增恢复数。

候选声明逐字段、参数、返回值、父类和接口绑定原注册类型的完整名字，避免同短名命名空间误绑定；缺失注册数据保留qualificationGaps。匿名参数使用确定的greaArg序号；bool常量输出合法C#，指针声明保留unsafe。事件依原v29 event表核对add/remove，未恢复访问器抛错；同名事件字段使用明确的recoveredEvent名称并记录原声明。普通嵌套泛型、委托命名空间及嵌套导入保留；编译器DisplayClass按原TypeDef生成GreaSourceType编号，生成方法按原MethodDef生成GreaSourceMethod编号，非公开生成方法的候选访问性为private，映射只用于候选，不声称原ABI或状态机已恢复。一般状态机/显式接口仍可阻塞。运算符按原声明转换；原包裁剪导致缺少C#强制配对成员时，保留op_方法名，不凭空补出配对逻辑。

未知派生构造在基类仅有带参构造时可生成先抛错的base参数表达式，标记unavailableBaseInitializers；它不猜测原实参、不执行未知基类，也不算已恢复构造。类型解析可缓存固定源地址结果，返回独立副本并在数据段改变后失效；递归、读取和不同类型展开预算仍有效。遇到未支持的结构体成员时保留不透明类型/缺口，不使整个批次中止。

`declarationsOnly:true` 仅输出准确依赖声明，跳过方法体恢复；不能同时提供非空的 bodyMethodIndices、reviewedMethods 或 externalMethodSurfaces。原成员仍保留，未实现体明确抛错，matchedMethods 与 ownersWithAllBodies 均不计恢复。适用于已排除模块的主业务编译依赖，不改变排除范围。dependencyClosure 可加 `providedTypeIndices`（不重复的原 TypeDef，数量不超过原类型表），在已有提供者处停止扩展，同时保留依赖边和 externalTypes；不能与根或 includeTypes 重叠。

捕获字段 `CS$<>8__localsN`、委托缓存及已知状态字段按 FieldDef 编号命名；未知生成名称继续拒收。普通非泛型显式接口方法须核对原接口表、private/final/virtual 标志和完整参数/返回身份，再保留显式接口声明。迭代器的私有 `<>m__FinallyN` 可单独声明，未知实现抛错，不推断 finally 行为。

静态值字段的 getter 改写要求原 property 归属和逐位复制证明；成员布局及原注册大小一致，副作用、错位或歧义 getter 均拒绝。闭合泛型转换保留实参，沿原父类/接口表及协变/逆变标志验证；接口标志本身不构成任意引用转换证明。只读写入仅限正确声明者的实例或静态构造；跨程序集的 internal 声明类型不能仅凭 public 方法标志直接调用。

来源请求或固定 sourceAdapter.bindings 可提供 `targetApiBindings:{methods:[],fields:[]}`，两组各最多64项，单独表示目标 SDK 兼容适配，不新增恢复方法数。方法项为 metadataMethodIndex、declaringTypeIndex、name、parameters（原完整类型列表）、result、expression、evidence；字段项为 metadataFieldIndex、declaringTypeIndex、name、type、targetMember、evidence。每项 evidence 为1–16个 `{path,sha256}`，固定非空审查及目标 SDK/源码制品（各≤128MiB）。方法必须是未在本次输出实现的非泛型依赖，核对原签名，不接受 ref/out；expression 为≤2048字符的单一表达式，可用 `{receiver}` 和 `{arg0}` 等占位符，不允许重复或重排原参数。字段只映射到单一合法成员名，对声明者自身不改名。生成 IR 记录 target-api-call/target-api-field 及 compatibilityOnly；适配是否符合目标语义须由固定审查证明，编译通过不代替运行验证。

`targetApiBindings` 还可提供 `sources:[{path,sha256}]`（1–256份不同的 C# 文件，各≤4MiB），列出项目以自有源码完整提供的依赖类型（如裁剪或改写过的第三方库）。这些文件合起来就是目标中该类型的全部定义（`partial` 声明跨文件合并）：按声明读取每个类型的方法、构造函数、属性与索引器、事件、运算符和字段名称，不看方法体，不区分重载。恢复体依赖的原方法（调用、构造、内联访问器等）若属于这样的类型而源码未声明对应成员，就在使用它的那条指令处拒绝，原因为 `Target source for <类型> does not declare <成员>`：完整体因此保持未恢复并在 blockers 中列出该指令；部分体只把这一处变成显式缺口，其余语句保留。不经逐指令提升得到的恢复形态（空体、迭代器工厂、读取器等）在写入结果前按同一规则复查。原访问器对应同名属性或字段，`op_*` 对应运算符，值类型的无参构造视为存在，显式接口实现不检查，已有 `methods` 适配的原方法不检查。类型在目标中改由基类继承的成员按未声明处理。每份文件至少定义一个原类型，类型全名在原元数据中必须唯一，且不能是本次输出的类型；语法无法跟随（括号、字符串或注释不闭合）的文件直接拒绝。`prepare-corpus-replay` 要求这些文件同时列在 `compilation.supportSources` 中，保证判断依据就是实际编译的源码。未提供 `sources` 时行为不变：缺失成员只会在候选集编译时以错误出现。

可选bodyMethodIndices限定候选中实际输出实现的方法编号（0–32768个不同、已选择的原方法）。未选实现仍保留原声明并明确抛错；matchedMethods保留自动匹配盘点，emittedBodyMethodIndices、missingMethods区分实际候选体。该选项供逐步采用使用，不能把全量匹配数当作采用数。可选externalMethodSurfaces最多64项，每项typeIndex、methods、purpose:"platform-basic"及evidence:{path,sha256}（非空、最多1MiB）。仅允许本次依赖中无字段的非根类型，methods为1–1024个不同的原public static成员；其他成员仍留在declaredMethods及omittedMethods，选中入口显式抛PlatformNotSupportedException。它是获准平台基本接口边界，sourceRestored:false且allBodiesPresent:false，不是游戏业务依赖替身或恢复计数。

可选 usingNamespaces（最多64个命名空间）统一添加依赖导入；ownerImports:[{typeIndex,namespaces}] 对指定宿主补导入，原类型索引须在本批且不重复。它们不自动安装依赖或改变程序集。可选 reviewedMethods（最多4096个）回填自动恢复仍有缺口的成员。每项 metadataMethodIndex、moduleSha256、bodySha256 固定原模块和方法体，body:{path,sha256} 固定不超过1MiB的 C# 方法体，evidence:[{path,sha256}] 固定1–64份非空证据（每份最多8MiB）。重复、未选或身份不符的条目仍会被拒绝。全部校验通过且自动恢复已有完整体时，优先使用自动生成的体。可在[审阅回执](WASM方法缺口与审阅回写.md#查看已被取代的审阅)查找可移除的条目。

可选 compatibilitySources:[{typeIndex,path,sha256}] 固定已有原宿主源码（每份最多8MiB），保留其 SerializeField 标记；类型、字段名和类型须一致。未匹配体明确抛出带原方法编号的 NotSupportedException；allBodiesPresent 只表示存在候选体或合法抽象声明，不能证明编译/依赖/行为通过。所有候选 adoptable=false，不写Unity工程；可选默认值在原声明中保留，生成接口/方法显式要求实参。采用前独立核对依赖、程序集、基类、浮点边界及异常/重入行为。

`apply-unity-method-overlay` 的 scripts 可单列 abstractDeclarations，允许 methods 为空而 abstractDeclarations 非空。每项固定 metadataMethodIndex、token、signature 和所属原宿主；原metadata必须有abstract标记，原dump须为同序号同签名的分号声明。不得把具体方法用此通道绕过方法体审阅。回执将 abstractDeclarations 与 methods 分开；原生签名记录 checkAbstract，Unity 验证实际方法仍为abstract。MonoScript.GetClass为空的结构体、接口和普通/泛型类，仅在Unity实际为该文件编译的程序集内解析精确原类型，并核对文件名；不跨程序集找同名类型。临时验证器必须等待Editor退出后再清退。


`apply-unity-method-overlay` 对已有的普通非泛型共享源码文件可显式标记 `sharedSource: true`，保留文件名、GUID与许可。必须固定before，不能用于create；原文件和新文件都须存在所选原类型，且普通类型声明集合不变，不接受条件编译或类型拆分推断。原生签名回执保留该标记，仅在Unity实际为该GUID文件编译的程序集内查找精确owner，避免把同名其他程序集类型误认为已恢复。其他文件继续要求类名与文件名匹配。

`apply-unity-method-overlay` 对确实不存在的源类型脚本支持显式 `create: true` 与 `before: null`，另固定 metaTranslation/metaSha256 和 guid。仍核对全部原元数据、WASM体与最终源码哈希；拒绝路径占用、异内容meta、全工程GUID冲突、与支持文件冲突及符号链接。相同源码/meta可重试，部分写入后也可按原清单补齐；已有脚本不隐式转新增。创建源码前先验证整批输入，新增后继续原生编译及当前类型/接口验证；非挂载类型不能冒称已有Prefab原节点绑定已通过。

原 WASM 的每一步 `f32` 运算需要二进制32位舍入，目标 C# 运行时可能保留更宽的中间值。需要精确边界时，overlay 的 companions 可选择 `builtin: "wasm-float32"`，省略 translation，仍固定 after（当前工具内置源码SHA256）、guid、metaTranslation/metaSha256 与 `role: "reviewed-runtime-support"`；目标必须为 `Assets/Game/Scripts/` 下对应消费程序集内的 `GreaWasmFloat32.cs`。GREA 拒绝未知内置名、同列外部translation、旧哈希或目标冲突。内置 `Grea.Recovery.Numerics.GreaWasmFloat32` 提供 Round、Divide、Multiply、Add、Subtract，用显式无分配float32存取边界限制中间精度；由经审阅的方法显式调用，不批量改写所有浮点表达式，不声称完整WASM模拟。采用前仍须独立位级参考向量、原生边界/异常值和分配验证；NaN载荷身份及未列出的算术操作不在此能力声明中。 特别是源 `f32.mul` 后立即提升到 `f64` 再取整的颜色或量化计算，C# 局部 float 声明与显式 double 转换不足以保证乘法先舍入；应在提升前调用 Multiply，并测试半整数两侧与 NaN/Infinity。不能通过改为向上取整或放宽颜色误差掩盖差异。

## 平台接口与基础实现

`grea code prepare-platform-framework --manifest request.json --expected-manifest SHA256 --output new-output` 从固定元数据、dump 和有序 WASM 段生成平台框架候选。它不执行原包，不接入登录、支付、广告或远端服务，也不直接修改 Unity 工程。平台范围须明确写为 `interfaces-and-basic-implementation`。

请求 `schemaVersion=1`，`metadata`、`dump`、`segments` 均沿用 path/sha256 固定输入。`types` 为1–64个原类型，每项包含 `type`、`typeIndex`、`asset`、`guid`、`targetAssembly`；asset 必须在 `Assets/Game/Scripts/` 下，以原类型名命名 `.cs`，GUID须唯一。`usingNamespaces` 显式列出导入命名空间。目标程序集映射由调用者指定，采用前须核对工程已有 asmdef 引用；工具不会重组程序集。

当前支持非嵌套、非泛型、无字段的普通类、接口，以及 byte/int 枚举；保留原全局或具名命名空间。接口只读属性须逐项核对原 v29 property 表的归属、名称、getter 相对序号、token 和方法 SpecialName 标记；不将普通同名方法猜作属性。类只允许 Object 基类；类或接口可引用同批选中的接口。请求可显式设置 `frameworkInterfaces: ["System.IDisposable"]`，工具核对原框架接口身份及 Dispose 声明后复用目标框架，不生成同名替代类型；未知或未使用的框架绑定拒绝。工具将 dump 的接口继承列表与原始 v29 interfaces 表核对，并检查类型身份、原方法顺序、静态标记和参数数量。字段、有状态 SDK 适配、类属性、接口 setter、事件、操作符、其他复杂继承和泛型类型不得通过删成员伪装为完整基础类型；这些情况明确拒绝，另走专门恢复。

允许保留无约束的泛型方法签名：逐项核对 v29 genericContainer 的方法归属、参数数量，以及 genericParameter 的归属、名称、顺序、约束数量和 flags；最多16个参数。有约束的方法明确拒绝。接口保留泛型声明；具体类的泛型方法必须显式列入 `unsupportedMethods`，生成异常并排除在已恢复方法数之外，不猜共享函数实现。原生 API 预期保留泛型元数，目标工程还须反射核对约束并实例化验证不可用分支。结构参考 [IL2CPP 元数据泛型声明](https://github.com/Perfare/Il2CppDumper/blob/master/Il2CppDumper/Il2Cpp/MetadataClass.cs)。

每个原方法都必须具备明确处置：完整函数体可自动证明的 `integer-constant`、`void-noop`、`null-reference`、`out-int-defaults`；无字段 Object 子类的已证空构造；或调用者提供的固定审阅实现；否则失败。`reviewedMethods` 每项固定 `metadataMethodIndex`、原方法体 `sha256`、`implementation: {path, sha256}`（只包含C#方法体）和 `evidence: {path, sha256}`。它们标记为 `caller-reviewed`，工具核对身份与证据完整性，不把人工语义审阅冒称自动反编译证明。 默认 `implementationKind=source-reconstruction`；用户允许平台基本实现时，可显式使用 `implementationKind=target-basic-adapter`，仍要求原方法体、实现及审阅证据指纹。此类实现写入候选并进入完整 API 验证清单，但只计入 `targetBasicMethods`，不进入已恢复方法 overlay 或 `sourceMethods`。具体实现仍须保留源构造等至少一个已证原方法；纯接口批次可独立作为固定源码及 meta 的 companions 采用，不计入源方法数。所有调用目标还须由独立候选编译和行为验证。

`unsupportedMethods` 是明确不接入的平台方法编号。工具保留原调用签名，生成 `NotSupportedException`，并单独统计，不补固定成功或奖励，不计为已恢复方法。不能只导出一整类异常占位作为恢复完成。原版已证的 false、null、空字符串和无操作行为仍原样保留；它们与“尚未接入”分开记录。可选默认值保存在报告中，输出签名使用显式参数，避免 dump 中可选参数后接必填参数造成非法C#。

输出 `templates/` 源码与meta、`overlay.json`、`expected-method-signatures.json`、`expected-platform-api.json`、`platform-framework.json`。报告分别列出原类型、已恢复方法、抽象接口声明、人工审阅实现、未接入方法及限制。通过 `grea code apply-unity-method-overlay --project CANDIDATE --manifest new-output/overlay.json` 接入独立候选；正式采用仍使用已验同身份候选。必须在 Unity 编译、核对精确签名、验证接口分派和相关基本行为；生成成功不等于SDK可用。生成源码、审阅实现和回执留在游戏项目，通用生产器留在GREA。

`null-reference` 仅自动识别完整 i32 零返回，且源签名明确为 string 或 byte[]；不猜枚举、结构体、Object 或泛型含义。`out-int-defaults` 仅识别对全部 out int 参数按源顺序写入零，然后返回 void 或 bool 的完整函数体；校验实例/静态参数下标、i32存储对齐、偏移和末尾，拒绝漏写、重复写入及额外指令。两个识别器均核对 WASM 返回类型，在 inventory 和 overlay 应用链共享使用。

平台候选的 `expected-platform-api.json` 覆盖完整类、接口和枚举，包括未接入入口的签名。原生辅助方法 `UnityRuntimeMethodHosts.VerifyPlatformContracts(directory)` 读取已编译程序集，核对源文件GUID、目标程序集映射、类型可见性、Object基类、全部接口、声明/字段数量、枚举底层类型与每个枚举值、方法参数/返回值及访问/静态/虚拟/抽象/SpecialName 标志，写出 `platform-api-saved.tsv`。此方法不调用任何平台服务方法；Play Mode 的基本行为仍单独验证。
