# Spine 数据升级与运行时许可

> **用途**：GREA 的 Spine 标准是 **Spine 4.3**。本文说明把 Spine 3.8 二进制骨骼数据升级为 4.3 数据的两个方案、所用工具、限制、验证方式与许可事实。  
> **何时阅读**：为 Unity 工程准备 Spine 骨骼（原生 Unity 工程、开发阶段迁移或接入 spine-unity），需要批量转换 `.skel` / `.skel.bytes` 时。  
> **所属技能**：`grea-develop`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 标准

| 项目 | 标准 |
| --- | --- |
| 骨骼数据 | Spine 4.3（JSON 或二进制，`skeleton.spine` 为 `4.3.x`） |
| Unity 运行时 | 官方 spine-csharp 4.3 / spine-unity 4.3（UPM 依赖固定到同一提交，例如 spine-csharp 4.3.45 与 spine-unity 4.3.124） |
| 官方编辑器版本 | 4.3.26 或更高的 4.3.x |

- 依据：spine-unity 4.2 在 Unity 6000.6 上无法编译（`SkeletonMecanim` 调用了已禁用的 `GetInstanceID`），4.3 可以；数据与运行时主次版本必须一致，所以数据也以 4.3 为准。
- atlas 与 png 不随骨骼版本变化，继续沿用；骨骼换成 4.3 数据后，在 Unity 中由 spine-unity 4.3 生成 SkeletonDataAsset 与 SpineAtlasAsset。
- 恢复阶段为了复现原版行为，可以按原版数据版本使用对应运行时（例如 3.8 数据配 3.8 运行时，见恢复技能的 Spine 说明）；这不改变目标工程的 4.3 标准。
- 4.2 只作为旧工程兼容选项保留：两个工具都可以显式指定 4.2 版本，新工程不再使用。

## 查看其他版本的骨架

`grea asset export-spine --source DIR --output NEW_DIR` 读 3.6、3.8、4.1 和 4.2 的 `.skel`，写成同版本的 JSON，切出图集部件，并画出默认姿势。它不升级版本：升级目前只支持 3.8，其他版本需要用授权的 Spine 编辑器。3.7、4.0 和 4.3 的二进制读不了。预览不算约束、裁剪和混合模式，不能当作画面验收。

## 两个方案

| 方案 | 命令 | 适用 | 输出 |
| --- | --- | --- | --- |
| 方案一：官方编辑器 | `grea asset spine-upgrade-official` | 本机有授权的 Spine 编辑器（启动器支持 `-u <版本>`），需要官方导出结果或 4.3 二进制 | 4.3 JSON 和/或二进制 |
| 方案二：无编辑器转换 | `grea asset spine-upgrade` | 没有编辑器的机器、CI 或快速批量重转 | 4.3 JSON |

两个方案的结果在语义上一致（见[验证](#验证)）。需要发布官方导出物或二进制时用方案一；需要可重复、无外部依赖的转换时用方案二。两条结果分别报告，不互相冒充。

## 方案一：官方编辑器

```text
grea asset spine-upgrade-official --editor <Spine 启动器可执行文件> \
  [--from 3.8.99] [--to 4.3.26] --input <源目录或单个文件> --output <输出目录> \
  --format json|binary|both [--jobs 4] [--batch 16] [--list <相对路径清单>] [--timeout 600] [--keep-work]
```

- `--to` 默认 `4.3.26`。3.8 项目可以由 4.3 编辑器直接导出，不需要先经 4.2。
- 每个编辑器步骤的超时为 `--timeout` 加每个文件 60 秒；超时时结束整个编辑器进程组（启动器会另起版本化的编辑器进程），该批未完成的文件记为失败，续跑时补做。
- 每批文件先用 `-u <from>` 依次导入（`-i <name>.skel -o <name>.spine -r`，二进制导入必须用导出它的同一编辑器版本，输入扩展名需为 `.skel`，命令会复制成该名字），再用 `-u <to>` 依次导出（`-i <name>.spine -o <暂存目录> -e json|binary`）。同一批文件共用一次编辑器启动；`--batch 1` 退回每个文件单独启动。
- 每个文件在 `<输出>/work/batch-<序号>/<序号>/` 独立目录中处理：编辑器会把与当前目录下某个目录同名的 `-e` 参数当作设置文件路径，独立目录避免这种误判。整批成功后删除工作目录，`--keep-work` 保留。
- 结果写到 `<输出>/json/<相对目录>/<名>.json` 与 `<输出>/binary/<相对目录>/<名>.skel`，先导出到暂存目录再移入，避免半成品。每个文件一行追加到 `results.jsonl`（含批次日志路径）；汇总回执为 `spine-upgrade-official.json`（来源数、跳过、尝试、失败、批次大小及日志路径）。
- 续跑：已记录成功且输出文件齐全的文件跳过；失败或输出缺失的文件重新执行。
- 输出目录必须在输入目录之外；命令内不含任何项目路径。编辑器启动占大部分时间，分批后平均每个骨骼十几秒；并行数按机器负载选择。
- 编辑器找不到 `images` 路径时只给警告，导出照常：4.3 导出此时把找不到图片的 mesh/linkedmesh 写成 32×32 的占位 `width/height`（及 mesh `edges`），这些是编辑器用的非必要数据。3.8 数据中 `audio` 为空时，编辑器会写入导入时的工作目录。
- **已知编辑器行为**：4.3 编辑器读入 3.8 项目时，会丢弃"所有通道的装配 mix 与关键帧 mix 都为 0"的变换约束，连同它的时间线一起丢弃；把这类数据先导出为 4.2 JSON 再导入 4.3 则直接失败（`Transform constraint not found`）。这类约束本身不驱动任何通道，丢弃不改变姿势，但会让引用它的代码找不到约束；需要保留时用方案二。

## 方案二：无编辑器转换

```text
grea asset spine-upgrade --input <源目录或单个文件> --output <输出目录> [--format json] [--list <相对路径清单>] [--target-version 4.3.26]
```

- 读取 Spine 3.8 二进制骨骼（`.skel` / `.skel.bytes`）或 3.8 JSON（版本字符串以 `3.8` 开头）。目录扫描只取二进制；JSON 需直接作为 `--input` 或写进 `--list`。写出 `<输出>/<相对目录>/<名>.json`（默认 Spine 4.3 JSON）及回执 `spine-upgrade.json`（每个文件的源/输出 SHA-256、附件与时间线计数、失败原因）。只做数据转换，不读写图片；输出目录须在输入目录之外，已存在的同名输出被覆盖。只写 JSON，spine-unity 直接读取；需要二进制时用方案一。`--target-version` 接受 4.3.x（默认）或旧工程兼容用的 4.2.x。
- 覆盖骨骼、插槽（含双色）、IK/变换/路径约束、皮肤（含皮肤骨骼与约束）、region、mesh（含权重）、linkedmesh、boundingbox、path、point、clipping 附件、事件，以及全部 3.8 时间线：attachment、color→`rgba`、twoColor→`rgba2`、rotate/translate/scale/shear、IK、变换、路径 position/spacing/mix、deform（移到 `attachments.<皮肤>.<插槽>.<附件>.deform`）、drawOrder、events。
- 3.8 → 4.x 的共同变化：3.8 归一化贝塞尔曲线按通道拆成绝对时间/数值的控制点；旋转关键帧按 3.8 的最短路径解包（首帧归入 (-180, 180]）；同一目标重复出现的同类时间线按顺序合并为一条；约束混合拆成 `mixRotate/mixX/mixY/mixScaleX/mixScaleY/mixShearY`；`transform`→`inherit`，linkedmesh `deform`→`timelines`；路径 `lengths` 按装配姿势世界坐标重新计算；零权重骨骼影响删除并同步 deform 下标；约束列表与皮肤的骨骼/约束列表按编辑器的自然名称顺序排列；单骨 IK 才写 compress/uniform、双骨 IK 才写弯曲方向；变换约束的旋转/切变偏移写为 [-180, 180)；相邻两帧数值相同时曲线写为 stepped。
- 4.3 的变化（按官方 4.3 导出对照实现）：
  - IK、变换、路径约束合为一个 `constraints` 列表，每项以 `type` 开头，按原 `order` 排序，`order` 不再写出；皮肤里的约束名单合为 `constraints`。
  - 变换约束以 `source` 指源骨骼（原 `target`），用 `properties` 列出驱动的通道：`rotate`、`x`/`y`、`scaleX`/`scaleY`、`shearY`，各自映射到同名通道。通道的装配 mix 或任一关键帧 mix 不为 0（关键帧省略的 mix 按 1 计）才列出；未列出通道的偏移与 mix 不写；一个通道都不驱动的约束与其时间线不写（与方案一的编辑器行为一致）。
  - 变换约束关键帧显式写 `mixScaleY`，不写未列出通道的 mix。
  - 路径约束以 `slot` 指路径插槽（原 `target`）；linkedmesh 以 `source` 指源网格（原 `parent`）。
  - 插槽名不含 `/`：改为 `-`，所有引用（皮肤、动画、drawOrder、路径约束、clipping `end`）同步改名；改名后与已有插槽重名时报错。骨骼名与附件名不变。
  - IK 目标骨骼写编辑器的 IK 目标色 `ff3f00ff`，clipping 附件写编辑器颜色 `3a3acdff`。
  - 两个关键帧之间正好半圈的旋转按负方向（4.2 为正方向）。
  - 附件关键帧引用的附件若没有任何皮肤为该插槽定义，按无名称写出（运行时同样不显示）。
  - 数值写 32 位浮点的最短文本；按 4.2 的字段位数舍入后等于默认值（或仅差浮点误差的整数）时照旧省略或写成整数；曲线控制点不做省略，保留 32 位值。
- 已知差异（语义不变或低于一像素）：权重顶点内各骨骼影响的顺序、网格三角形顺序和 drawOrder 偏移的写法沿用 3.8 数据，编辑器导入后可能换成等价写法；4.3 编辑器按它自己的影响顺序裁掉权重网格 deform 首尾小于 0.01 的偏移，转换器保留这些值；编辑器导入时合并坐标与 UV 都相同的重复网格顶点（顶点数与 deform 下标随之改变），转换器保留源顶点，避免两个顶点 deform 不同时改变动画；找不到图片时编辑器写入的占位 `width/height/edges` 不写。默认皮肤中键名与附件名不同的附件按附件名存储，引用它的时间线同步改名（官方编辑器导入后会丢失这类时间线引用）。3.8 数据 `audio` 为空时照写空串（编辑器写入导入时的工作目录）；含四字节 UTF-8 字符（如表情符号）的路径按原文写出（编辑器导入会写成乱码）。
- 实现依据：只参考 Esoteric Software 公开的数据格式文档（<https://esotericsoftware.com/spine-binary-format>，3.8 版存档 <https://web.archive.org/web/20200628193159/http://esotericsoftware.com/spine-binary-format>；<https://esotericsoftware.com/spine-json-format>）与对授权编辑器导出结果的结构比对，未阅读、复制或改写 spine-runtimes 源代码。

## 验证

- 方法：用方案一导出同一批源文件，逐文件结构化比较方案二的输出（数值相对容差 1e-3、忽略 `skeleton.hash`/`images`/`audio`、键序无关；一侧省略的数值按默认值比较；三角形与权重影响按集合比较，deform 按各自影响顺序展开到完整数组后比较）。比较脚本与报告属于项目证据，放在项目自己的构建目录。
- 覆盖：一个 Creator 3.4.1 样本的全部 771 个 3.8 骨骼（覆盖 region、mesh、linkedmesh、path、clipping 附件，IK、变换、路径约束，以及全部 3.8 时间线类型）与 4.3.26 编辑器导出逐文件对照：除上面列出的已知差异外逐项一致；deform 数值差异最大 0.0096，全部属于权重网格首尾裁剪；重复顶点合并见于 3 个网格。

## 许可事实

- Spine 编辑器与 Spine Runtimes 是 Esoteric Software 的产品。Spine Runtimes License 要求：把 Spine 运行时集成进软件时，该软件的每个使用者（开发、修改该集成的人员）自己持有有效的 Spine 编辑器授权。
- `spine-upgrade-official` 调用的是用户本机已授权的编辑器，导出数据按用户自己的 Spine 授权使用。
- `spine-upgrade` 只是数据格式转换：它不包含、不分发 Spine 运行时代码，也不改变运行时的许可要求；转换结果用于 spine-unity 等 Spine 运行时时，上述运行时许可要求照常适用。
- spine-unity 以 UPM 依赖引用官方仓库的固定提交，不把运行时源码或二进制提交进 GREA。
- 以上为事实说明，不构成法律意见；具体义务以 Esoteric Software 公布的许可文本为准（<https://esotericsoftware.com/spine-runtimes-license>、<https://esotericsoftware.com/spine-editor-license>）。
