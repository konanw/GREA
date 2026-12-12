# WASM 数值方法差分

> **用途**：在代码改写前后，以原 IL2CPP WASM 和候选 C# 在同一组输入上的数值输出建立可重放的差分证据。  
> **何时阅读**：领域逻辑、定点数或值类型方法需要逐位对照时。  
> **所属技能**：`grea-develop`；一般玩法对照见[玩法规则与随机一致性](玩法规则与随机一致性.md)。

## 命令

```bash
grea code wasm-method-diff \
  --wasm /evidence/original.wasm --metadata /evidence/methods.jsonl \
  --method-id 42 --vectors /evidence/vectors.json \
  --assembly /build/Domain.dll --output /evidence/rewrite-42
```

- `--wasm`、`--method-id`、`--assembly`、`--reference` 可重复。前两项分别给出有序的源模块和目标 IL2CPP 元数据方法号。命令从元数据行取得源模块 SHA-256、函数号与函数体 SHA-256，并按实际 WASM 签名校验 ABI。
- `--metadata` 接收 GREA 语料的 `methods.jsonl`，每行用 `metadataMethodIndex`、`type`、`name`、`assembly` 指认 IL2CPP 成员，`sourceBody` 包含 `segmentSha256`、`functionIndex`、`sha256`。外部库等没有回填函数位置的条目可加 `--source-request`，指向同源语料 kit 的 `source.json`。有地址的 v29 方法由固定的 `global-metadata.dat`、dump 与有序模块函数表解析。
- 现场编译时改用 `--source /work/Domain --assembly-name Domain`。目录内的 C# 编译成单个程序集，可重复传入 `--reference` 指定编译与运行引用。多程序集工程可逐程序集编译后传入 DLL。改写迁移过的程序集、类型或成员可以在向量项中用 `target.assembly`、`target.type`、`target.method` 明确绑定。
- `--output` 使用新目录。WABT 1.0.41、Clang 和 .NET SDK 8 或更高版本见[外部工具与第三方依赖](../../grea/references/外部工具与第三方依赖.md)。

## 向量与 ABI

```json
{
  "schemaVersion": 1,
  "seed": 321713,
  "types": {
    "Example.Fixed64": {
      "size": 8,
      "fields": [{"name": "Raw", "offset": 0, "type": "i64"}]
    }
  },
  "methods": {
    "42": {
      "target": {"assembly": "Domain", "type": "Example.Fixed64", "method": "Add"},
      "parameters": [{"type": "Example.Fixed64"}, {"type": "Example.Fixed64"}],
      "return": {"type": "Example.Fixed64"},
      "methodInfo": 0,
      "samples": [[{"Raw": 4294967296}, {"Raw": -1}]],
      "generate": {
        "count": 64,
        "rules": [{"Raw": {"min": -8589934592, "max": 8589934592}},
                  {"Raw": {"values": [-1, 0, 1, 4294967296]}}]
      }
    }
  }
}
```

- 原始整数支持 `bool`、`i8/u8`、`i16/u16`、`i32/u32`、`i64/u64`。定点结构使用原始整数值，字段名、偏移与类型来自已核对的 WASM 布局。嵌套结构按字段递归。结构字段之外的填充字节跳过比较。
- 参数默认 `mode: "value"`、`wasm: "scalar"`。4 或 8 字节且字段填满的值类型可通过整数槽按值传入，也可显式用 `wasm: "pointer"` 传递独立副本。设置 `mode: "ref" | "out" | "in"` 时使用指针。结构体隐藏返回用 `return.wasm: "sret"`，返回地址放首位。无返回值时省略 `return`。
- 值类型实例方法用 `receiver` 指定接收者布局，样本或生成规则第一项对应 `this`。其余项按参数顺序，`out` 位置用 `null`。包含 `methodInfo` 时把其值作为最后一个 i32 参数传入。方法级 `seed` 可覆盖顶层种子。显式样本先执行，生成样本随后执行。
- `hosts` 以模块 SHA-256 为键。可设置 `stackGlobal`、`scratchAddress`、`scratchBytes`、数值导入全局 `globals: [{"index":0,"module":"env","name":"base","value":128}]`。栈全局会指向本次的有界临时空间顶端。导入内存通过 `memorySource: {"sha256":"…","export":"memory"}` 指向本次提供的内存定义模块。
- 已初始化的只读对象、数组或静态字段通过定址字节提供。使用源 WASM 的 active data，或明确提供 `staticMemory: [{"address":128,"hex":"01000000"}]`。可用 `useActiveData: false` 只使用明示区域。对象头、数组长度和字段偏移来自已核对的源布局。已确认的分配器、冷初始化或引擎入口可用 `blockedFunctions: [{"functionIndex":12,"sha256":"…","reason":"IL2CPP object allocation"}]` 绑定，命中时报告原因并终止该样本。

## 读回与改写门禁

WABT 从原模块中生成直接调用闭包的 C，Clang 编译该闭包及宿主。每例重建 WASM 和候选程序集的静态状态。WASM 未绑定的导入、间接调用、内存越界、未初始化读取、静态区写入和循环超额会留下首个受影响的输入。对象和数组不能作为托管方法的参数或返回值，宿主也不会构造 CLR 对象图。每个按引用槽独立分配，别名场景需要单独的原生验收。

输出目录的 `wasm-method-diff.json` 保留 `sampleCount`、`comparedCount`、`matchingCount`、`firstDifference` 和 `firstError`。差异中的字段值用小端十六进制，带原始输入和样本编号。退出码 0 表示所有选择的方法和样本比较一致，1 表示出现差异或未获完整证据，工具链或编译错误返回 2。改写项检查可以执行命令，或调用 `grea.development.wasm_diff.compare.compare_methods`，传入已解析的 `bindings` 后用 `report["status"] == "matched"` 判定，通过条件包含样本覆盖。方法号、二进制身份、静态区证据、种子及首个差异随改写项归档。

此结果覆盖固定源模块、宿主状态和输入下的方法级数值输出。目标 Player 上的完整玩法、持久化和长轨迹仍按项目验收合同执行。
