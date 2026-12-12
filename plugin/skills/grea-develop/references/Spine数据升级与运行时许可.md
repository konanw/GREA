# Spine 数据升级与运行时许可

> **用途**：把 Spine 3.8 二进制骨骼数据升级为 4.2 数据，供官方 spine-unity 4.2 运行时使用；说明两种工具的用法、限制与许可事实。  
> **何时阅读**：工程从旧版 Spine 运行时迁到 spine-unity 4.2（例如改用 Unity 6 后旧运行时不再受支持），需要批量转换 `.skel` / `.skel.bytes` 时。  
> **所属技能**：`grea-develop`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

## 路线选择

Spine 二进制数据与运行时主次版本绑定：3.8 导出的 `.skel` 只能由 3.8 运行时读取，spine-unity 4.2 需要 4.2 数据。Esoteric Software 的官方路线是用对应版本的 Spine 编辑器重新导出。

| 情况 | 使用 |
| --- | --- |
| 本机有授权的 Spine 编辑器（启动器支持 `-u <版本>`） | `grea asset spine-upgrade-official`，结果即官方导出 |
| 只需数据格式转换，或要在没有编辑器的机器上快速批量重转 | `grea asset spine-upgrade`（[无编辑器转换器](#无编辑器转换器)） |

atlas 与 png 不随骨骼版本变化，继续沿用；骨骼数据换成 4.2 JSON 或二进制后，在 Unity 中用 spine-unity 4.2 重新生成 SkeletonDataAsset。

## 官方编辑器批量升级

```text
grea asset spine-upgrade-official --editor <Spine 启动器可执行文件> \
  --from 3.8.99 --to 4.2.43 --input <源目录或单个文件> --output <输出目录> \
  --format json|binary|both --jobs 8 [--list <相对路径清单>] [--timeout 600] [--keep-work]
```

- 每个源文件依次执行 `-u <from> -i <name>.skel -o <name>.spine -r`（二进制导入必须用导出它的同一编辑器版本，输入扩展名需为 `.skel`，命令会复制成该名字）和 `-u <to> -i <name>.spine -o <暂存目录> -e json|binary`。
- 每个文件在 `<输出>/work/<相对目录>/<名>/` 独立工作目录中运行：编辑器会把与当前目录下某个目录同名的 `-e` 参数当作设置文件路径，独立目录避免这种误判。成功后删除工作目录，`--keep-work` 保留。
- 结果写到 `<输出>/json/<相对目录>/<名>.json` 与 `<输出>/binary/<相对目录>/<名>.skel`，先导出到暂存目录再移入，避免半成品。每个文件一行追加到 `results.jsonl`；汇总回执为 `spine-upgrade-official.json`（来源数、跳过、尝试、失败及日志路径）。
- 续跑：已记录成功且输出文件齐全的文件跳过；失败或输出缺失的文件重新执行。
- 输出目录必须在输入目录之外；命令内不含任何项目路径。单个骨骼约十几秒到几十秒（编辑器启动为主），并行数按机器负载选择。
- 编辑器找不到 `images` 路径时只给警告，导出照常；4.2 导出此时省略 `skeleton` 的 `x/y/width/height`。3.8 数据中 `audio` 为空时，编辑器会写入导入时的工作目录。

## 无编辑器转换器

```text
grea asset spine-upgrade --input <源目录或单个文件> --output <输出目录> [--format json] [--list <相对路径清单>] [--target-version 4.2.43]
```

- 读取 Spine 3.8 二进制骨骼（`.skel` / `.skel.bytes`，版本字符串须为 3.8.x），写出 `<输出>/<相对目录>/<名>.json`（Spine 4.2 JSON）及回执 `spine-upgrade.json`（每个文件的源/输出 SHA-256、附件与时间线计数、失败原因）。只做数据转换，不读写图片；输出目录须在输入目录之外，已存在的同名输出被覆盖。当前只写 JSON，spine-unity 4.2 直接读取；需要 4.2 二进制时用官方编辑器路线。
- 覆盖骨骼、插槽（含双色）、IK/变换/路径约束、皮肤（含皮肤骨骼与约束）、region、mesh（含权重）、linkedmesh、boundingbox、path、point、clipping 附件、事件，以及全部 3.8 时间线：attachment、color→`rgba`、twoColor→`rgba2`、rotate/translate/scale/shear、IK、变换、路径 position/spacing/mix、deform（移到 `attachments.<皮肤>.<插槽>.<附件>.deform`）、drawOrder、events。
- 4.x 变化按官方导出对照实现：3.8 归一化贝塞尔曲线按通道拆成绝对时间/数值的控制点；旋转关键帧按 3.8 的最短路径解包（首帧归入 (-180, 180]）；同一目标重复出现的同类时间线按顺序合并为一条；约束混合拆成 `mixRotate/mixX/mixY/mixScaleX/mixScaleY/mixShearY`；`transform`→`inherit`，linkedmesh `deform`→`timelines`；路径 `lengths` 按装配姿势世界坐标重新计算；零权重骨骼影响删除并同步 deform 下标；约束列表与皮肤的骨骼/约束列表按编辑器的自然名称顺序排列；单骨 IK 才写 compress/uniform、双骨 IK 才写弯曲方向；变换约束的旋转/切变偏移写为 [-180, 180)；相邻两帧数值相同时曲线写为 stepped；数值位数与 32 位浮点舍入与编辑器导出一致。
- 已知差异（语义不变）：权重顶点内各骨骼影响的顺序、网格三角形顺序和 drawOrder 偏移的写法沿用 3.8 数据，编辑器导入后可能换成等价写法；极少数曲线控制点恰在舍入边界时末位相差一个单位（时间 0.001、数值 0.01）。默认皮肤中键名与附件名不同的附件按附件名存储，引用它的时间线同步改名（官方编辑器导入后会丢失这类时间线引用）。3.8 数据 `audio` 为空时照写空串（编辑器写入导入时的工作目录）；含四字节 UTF-8 字符（如表情符号）的路径按原文写出（编辑器导入会写成乱码）。
- 实现依据：只参考 Esoteric Software 公开的数据格式文档（<https://esotericsoftware.com/spine-binary-format>，3.8 版存档 <https://web.archive.org/web/20200628193159/http://esotericsoftware.com/spine-binary-format>；<https://esotericsoftware.com/spine-json-format>）与对授权编辑器导出结果的结构比对，未阅读、复制或改写 spine-runtimes 源代码。
- 验证方式：用官方编辑器路线导出同一批源文件，逐文件结构化比较（数值容差 1e-4、忽略 `skeleton.hash`、键序无关；权重影响顺序与三角形顺序按集合比较）；比较脚本与报告属于项目证据，放在项目自己的构建目录。

## 许可事实

- Spine 编辑器与 Spine Runtimes 是 Esoteric Software 的产品。Spine Runtimes License 要求：把 Spine 运行时集成进软件时，该软件的每个使用者（开发、修改该集成的人员）自己持有有效的 Spine 编辑器授权。
- `spine-upgrade-official` 调用的是用户本机已授权的编辑器，导出数据按用户自己的 Spine 授权使用。
- `spine-upgrade` 只是数据格式转换：它不包含、不分发 Spine 运行时代码，也不改变运行时的许可要求；转换结果用于 spine-unity 等 Spine 运行时时，上述运行时许可要求照常适用。
- 以上为事实说明，不构成法律意见；具体义务以 Esoteric Software 公布的许可文本为准（<https://esotericsoftware.com/spine-runtimes-license>、<https://esotericsoftware.com/spine-editor-license>）。
