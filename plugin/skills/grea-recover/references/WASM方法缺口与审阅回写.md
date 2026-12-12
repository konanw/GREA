# WASM 方法缺口与审阅回写

候选语料的 `methods.jsonl` 记录源方法号、声明类型、WASM 身份、候选文件哈希和恢复状态。工作包使用 `partial_body` 或 `unrestored_body` 条目。每条命令接受 `--manifest`、该 JSON 原始字节的 SHA-256（`--expected-manifest`）和新目录（`--output`）。文件引用用 `{"path":"相对或绝对路径","sha256":"64 位小写十六进制"}`，相对路径从所在请求的目录解析。回写目标和候选账本中的目标使用各自源码根下的相对路径。

| 命令 | 请求主体，均有 `schemaVersion: 1` | 主要输出 |
| --- | --- | --- |
| `grea code gap-families` | `methods` 固定方法账本 | `summary.json` 和每族的原因、方法原因对数、样本 |
| `grea code gap-packages` | `methods`、`corpusRoot`、`sourceRequest`、`methodIndices`（1–128 个方法号） | `packages.json` 和每个方法的独立目录 |
| `grea code apply-reviewed-bodies` | `methods`、`scriptsRoot`、`reviews` | `Scripts/` 中按原相对路径排布的替换文件，`applied.json` 中记录前后哈希及成员 |
| `grea code collect-reviewed` | `methods`、`sourceRequest`、`reviews`、可选 `recipe` | `source.json`、`reviewed/`、`collected.json`，提供配套配方时另输出 `export.json` 和 `recipe.json` |
| `grea code export-scoped-corpus` | 现有全量 corpus 导出请求，重复传 `--type-index` | `request.json`、`source.json`、`corpus/` 和所选类型的 `summary.json` |

`gap-families` 优先取 `typed-object-ir` 部分体的根缺口，或该尝试的整方法失败原因。方法可能有多个根因，因此同时报告缺口方法数和方法原因对数。范围导出按源元数据保留所选类型的审阅条目，移除其他类型的条目。生成器对照使用 `--drop-reviews`，它移除全部审阅条目。嵌套类型选择沿用候选导出对外层类型的要求。归档成员例外随范围请求移除，并在摘要中记录；需要归档成员时使用语料导出入口。

## 生成和审阅工作包

```bash
grea code gap-packages --manifest request.json --expected-manifest "$REQUEST_SHA" --output packages
```

最小请求形状如下，哈希替换成实际文件的 SHA-256。

```json
{
  "schemaVersion": 1,
  "methods": {"path":"corpus/methods.jsonl","sha256":"METHODS_SHA256"},
  "corpusRoot": "corpus",
  "sourceRequest": {"path":"kit/source.json","sha256":"SOURCE_SHA256"},
  "methodIndices": [42]
}
```

每个方法目录含 `task.md`、`current.cs`、`owner.cs`、`dump.cs`、`body.wat.txt` 和身份文件 `package.json`。工作包需要本机 .NET SDK 和 WABT 的 `wasm2wat`。指令列表来自固定的函数字节，调用名和元数据用途是供核对的注释。独立函数缺失时，按 TypeDef、方法序号和 `GenericInstMethod` 注释找到首个具名实例，再解析该 RVA 的表项。记录实例、模块、函数号与体哈希。无法唯一定位时保留缺失原因。共享实例证据的覆盖范围是所列实例。

作者按 `task.md` 提供 `body.cs.txt`、`evidence.md` 以及需要复核的 `initializer.txt` 或 `blocked.md`。审阅者按指令号、字段偏移、调用实例和目标成员核对，随后显式列出批准采用的结果文件及哈希。仍有阻塞的方法留在审阅清单之外。

## 回写或收录到配方

扁平格式的 `reviews` 项提供 `metadataMethodIndex`、`body` 及非空的 `evidence` 文件引用数组。回写还需要 `target`，例如 `{"path":"Module/Example/Owner.cs","sha256":"OWNER_SHA256"}` 绑定已装配源码的确切版本。提供 `declaration` 可精确指定重载，例如 `public int Read(Example.Key value)`。可从工作包回执的 `currentDeclaration` 取得生成签名，与当前目标核对后使用。回写根据源类型与生成占位标记或声明选定唯一成员。出现重载歧义时必须给出完整生成声明头。对属性或索引器的访问器使用属性头加 `{ get` 或 `{ set`。

`initializer` 是可选的固定文件引用。文件内容为 `: base(...)`、`: this(...)` 或空文件（移除显式初始化器）。构造函数证据表第一列的反引号内可放完整字段声明，例如 `` `[FieldAttr] private int count = 7;` ``。回写只修改匹配字段的初始化表达式，保留现有声明及属性。已有不同初始化值会报冲突。普通回写保留原声明头和源文件换行。需要复现单行构造函数版式时可为该项传 `compact: true`。

回写会先对所有源文件进行 C# 语法检查，再输出替换文件。采用替换前根据 `beforeSha256` 核对目标。回执覆盖 C# 语法和实际替换范围。编译、源语义和运行验收需要各自的证据。

收录接受 `declaration`、`initializer` 和 `compact`，字段初始化仍取自固定的 Markdown 证据表。收录固定原 WASM 模块、函数号和体哈希，复制审阅体、证据和构造初始化器文件。语料导出在生成的完整 C# 文件中用与回写共用的 Roslyn 编辑器定位成员和字段，需要本机 .NET 8 SDK。目标成员必须唯一。已有字段初始化值或非占位构造初始化器与审阅表达式不一致时，重放拒绝该批。

收录也接受目录格式。用采用清单显式选择方法号，并列出批准的包内文件及其 SHA-256。目录末级名称须与方法号相同。仅将清单里固定过的文件读入配方。

```json
{
  "metadataMethodIndex": 42,
  "package": {
    "path": "packages/42",
    "files": {
      "body.cs.txt": "BODY_SHA256",
      "evidence.md": "EVIDENCE_SHA256",
      "shared-body.wat.txt": "WAT_SHA256"
    }
  }
}
```

可以另外固定 `initializer.txt` 或 `initializer.cs.txt`、生成的 `package.json`、显式绑定 `source-binding.json`、`body.wat.txt` 和 `shared-body.wat.txt`。生成的身份文件须与固定账本的方法号及声明身份一致。收录可读取编号 WAT、`wasm-objdump` 函数头，以及在 Markdown 引言中给出完整哈希的共享实例证据。共享 WAT 头若只有模块前缀、函数号和 RVA，收录使用同包身份文件、固定账本或 Markdown 引言提供完整体哈希，并核对前缀唯一性。只有账本体身份和编号 WAT、开放声明无独立地址时，固定 dump 须能给出唯一共享实例。已声明的不同函数号、体哈希、模块或槽冲突会使收录失败。

审阅体继续引用原部分体的生成辅助成员时，重放复用原部分体已证实的调用辅助类、字段访问桥或查表入口。作用域核对时可显式选取同一 owner 的嵌套 TypeDef，以复现候选中的嵌套声明。

没有独立地址的声明可显式提交 `sourceBinding`，字段为 `moduleSha256`、`functionIndex`、`bodySha256`、`slot` 和 `instance`。其中 `slot` 是原 WASM 槽的整数值，`instance` 是固定 dump 中该方法的 `GenericInstMethod` 实例全名。收录和重放均按源方法归属、实例、模块元素表和函数字节复核。共享槽必须唯一映射到一个本地函数。有账本体身份时，补证还须和账本一致。共享实现只为所列实例提供来源证据。没有可校验绑定的条目在 `collected.json` 标为未收录。

已有审阅条目继续固定。显式修订已有审阅时，传 `replaceExistingBodySha256` 固定当前审阅体，沿用原 WASM 绑定。只补构造调用时，同时传 `initializerOnly: true`、原内联审阅体的相同字节，以及独立的构造初始化器文件。重放保留已生成的构造函数体文本，更新构造调用。收录回执的 `added` 与 `replaced` 分别记录新增和修订的方法号。

提供的 `recipe` 必须引用同一份源请求。用输出的 `recipe.json` 执行 `grea code prepare-corpus-replay`，可将审阅及其文件一起固定到新的重放包。

## 查看已被取代的审阅

语料导出校验 `reviewedMethods` 的方法范围、原模块、原 WASM 函数体、C# 审阅体和证据。校验通过后，完整自动恢复体优先，部分恢复或占位仍使用审阅体。

各批的 `receipt.json` 通过 `supersededReviews` 逐条列出 `metadataMethodIndex`、`reviewedBodySha256`（审阅文件）和 `generatedBodySha256`（UTF-8 生成片段，与方法账本的 `fragmentSha256` 对应）。导出结果 `corpus.json` 和重放结果 `replay.json` 的 `supersededReviewedMethods` 汇总条数。可用方法号和审阅哈希定位源请求中的条目，核对候选后手动移除并重新固定请求。
