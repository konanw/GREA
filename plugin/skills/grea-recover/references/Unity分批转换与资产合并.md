# Unity 分批转换与资产合并

用于基于本地、已授权的 Unity 包体生成多个有界的转换候选，并顺序接入同一个 Unity 工程副本。以下命令只做静态处理，回执里的 Native 状态为 `not_run`。

三个命令都需要 `--manifest`、`--expected-manifest`（该 JSON 文件的 SHA-256）和 `--output`（与输入分离的新目录）。清单使用 `schemaVersion: 1`。文件身份以 `{"path":"…","bytes":123,"sha256":"…"}` 表示，路径可为绝对路径或相对于所属清单的路径。候选目录引用以所在清单为基准。

## 规划包体

运行 `grea source plan-conversion-batches`。输入最小结构如下，其中路径、字节数和哈希按实际包体填写。

```json
{
  "schemaVersion": 1,
  "maxFiles": 1900,
  "maxBytes": 536870912,
  "roots": ["content-a"],
  "bundles": [
    {"id": "content-a", "path": "a.bundle", "bytes": 123, "sha256": "<sha256>", "dependencies": ["shared"]},
    {"id": "shared", "path": "shared.bundle", "bytes": 456, "sha256": "<sha256>", "dependencies": []}
  ]
}
```

上限默认 2,000 个包、1 GiB，两项同时生效，单包最大 128 MiB。按 `roots` 声明顺序贪心装批，按依赖闭包计算上限，同一依赖在批内只计一次。独立根闭包超限、未知依赖、重复根或文件漂移均拒绝。根选择、业务排序及已采用根由消费者在清单中决定。

输出 `manifest.json` 和各 `batch-NN/bundles.json`，依赖清单可直接用于 `source convert --unity-dependency-manifest`。

## 准备纹理与执行

运行 `grea source run-conversion-batches`。清单固定 `source`（主 Unity 容器）与 `plan`（上一步的 `manifest.json`），二者均用文件身份。也可以用显式的有序 `batches` 代替 `plan`，每项包含 `id`（如 `batch-01`）和 `bundles`（冻结依赖清单）。可选 `schema` 固定 TypeTree donor 清单，`budgetSeconds` 默认 600，范围 30 至 7200。UnityPy 与 AssetRipper 沿用 `source convert` 的 provider 发现方式和 `--provider-python`、`--asset-ripper` 覆盖参数。

清单可用 `baseTextures` 固定既有 `schemaVersion: 1` 纹理池，用 `textureRoots` 声明按优先顺序排列的本地下载目录。目录含 `astc/<bucket>/<key>.txt` 或 `dds/<bucket>/<key>.txt`。扫描批次的 Texture2D TypeTree，按精确 key 查实际桶名，保留基础池，再补充每个 key 的首个适用下载。无块后缀的带哈希 key 属于 8×8 ASTC。扫描错误、未下载 key 及在基础池也没有的 key 分别记入 `texture-report.json`。显式批次也可用 `textures` 固定已准备好的纹理清单。仅备缓存时加 `--prepare-only`。

转换按序调用 `source convert`，目标 Unity 6，导出范围为 `all`。每批保留 `conversion.log`、退出码、候选回执和输出目录。续跑传 `--resume <旧输出/manifest.json>` 和 `--expected-resume <SHA-256>`，并保持输入清单字节相同。已记录终止 `exit=<code>` 的批次跳过，退出非零或没有完成候选的批次在总回执中仍为部分完成。旧作业可在显式批次中固定 `previousLog` 及可选的 `previousResult`，重跑某个已终止批次时提交省略旧记录的新请求。先读回执再决定是否纳入合并。

原包容器中具有完整 `Assets/…/Resources/…/*.bytes` 路径的本地 UTF-8 TextAsset，如果来源唯一且导出字节的 SHA-256 一致，会随原 meta 放入 `Assets/Game/Content/Data/Resources/` 并保留 Resources 键。纯运行时加载的文本因此也可以进入候选。来源冲突、跨文件 PPtr、字节不符和 `.dll.bytes` 不使用这条例外。迁移回执用 `source-text-resources-key-kept` 记录命中项。

转换中的 JPG 到 PNG 正规化若遇到同路径已有、格式和 meta 可验证的 PNG，则保留已有 PNG，在 `SourceRecovery/TextureCollisions` 归档 JPG 和 meta，并在回执记录 `UNITY_TEXTURE_OUTPUT_COLLISION`。仅凭名称无法断定两个 Sprite 的本地 fileID 可互换。不同 GUID 的留档引用在资源覆盖报告中继续显示，需单独确认。

`source convert` 在迁移目录前为可证明的 `.controller` 和 `.anim` 主对象生成稳定 GUID。它要求原包容器中的完整逻辑路径、ClassID 和对象名与导出的原生 YAML 对应，并核对 meta 中的主对象 fileID。稳定身份由原包 SHA-256、序列化文件、PathID 和 ClassID 决定。引用只改写已验证的主对象 GUID，保留 fileID 和存储类型；发现来源冲突、GUID 冲突或外部子对象引用时，保留该资产的 provider GUID。Class 221 `.overrideController` 的类型、空覆盖项和原有 clip 对保持原语义，其中指向已验证主对象的引用随转换更新。查看 `Analysis/Mappings/unity-animation-guids.json` 核对改写与拒绝记录。资源覆盖报告按扩展名大小写无关的方式扫描 Override Controller 引用。

## 合并进运行工程副本

运行 `grea project merge-conversion`。清单指定 `project` 为基线 Unity 工程目录，`batches` 是有序数组，每项 `project` 指向转换输出里的 `UnityProject`，可选 `receipt` 固定该批转换回执。

输出 `UnityProject` 包含基线的 Assets、Packages、ProjectSettings。依次把每批新增资产和 meta 加入同一副本，跳过生成脚本与文本序列化 class 48 Shader。复制的 YAML 和导入器 meta 中，同路径来源 GUID 改指副本已保留的 GUID，保持 fileID。生成脚本可绑定到相同工程脚本槽、当前嵌入、缓存或固定版本目录中的 uGUI 类型，或提供精确类型的唯一托管 DLL。DLL MonoScript fileID 使用 MD4 的前 4 字节，按小端有符号整数解释。无法证明的脚本绑定留在批次回执中。

每批 JSON 列出复制路径、跳过的 Shader、GUID 映射和改写计数。整体 `manifest.json` 汇总复制文件数（含 meta）、不同脚本绑定数、引用次数及受影响文件数。后续可用该副本作为下一轮基线；需要完整的目标编辑器、原生导入或运行核验时，另走对应工作流。
