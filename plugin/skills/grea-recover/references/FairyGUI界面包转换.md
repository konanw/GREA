# FairyGUI 界面包转换

> **用途**：识别来源里的 FairyGUI 界面包，转成 uGUI、TextMeshPro 和 AnimationClip，并处理没有覆盖的内容。  
> **何时阅读**：来源（常见于 LayaAir 和 Cocos 小游戏）里出现以 `FGUI` 开头的文件，或者内含 `package.xml` 的 zip 和 `@sprites.txt`，或代码里出现 `fgui`、`fairygui`、`UIPackage` 时阅读。  
> **所属技能**：`grea-recover`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)，目标形态见[跨引擎原生转换规范](跨引擎原生转换规范.md)。

## 步骤

1. 解开来源，列出界面包：

```sh
grea source inspect-fairygui --source UNPACKED_DIR --output NEW_DIR
```

2. 看 `packages.json`：`atlases` 里 `found` 为 `false` 的图集没有图片，`missingItems` 是引用了但包里没有的资源，`dependencies` 里 `found` 为 `false` 的包不在来源里。缺的文件多半在运行后才下载，补进来源目录再运行一次。
3. 先选一个同时有图片、文字、列表、按钮和动效的包试转，确认后再转全部：

```sh
grea source convert-fairygui --source UNPACKED_DIR --package NAME --font FONT.ttf --output NEW_PROJECT --unity-editor UNITY_EXECUTABLE
```

4. `native` 为 `completed` 表示全部 Prefab 已生成，重新打开后没有丢失脚本和引用。再逐条处理 `Analysis/interface-gaps.json`。
5. 写界面脚本打开窗口、填数据、响应点击。完成后删除 `Assets/Game/Editor/Conversion`，工程不依赖转换脚本。

早期编辑器发布的包（`packages.json` 里 `format` 为 `xml`）是一个内含 `package.xml` 的 zip，后缀可能是 `.bytes`、`.txt` 或 `.zip`。图片位置在旁边的 `<包名>@sprites.txt`，图集名为 `<包名>@atlas0.png`。从 Unity 资源包导出时，这几个文件常被分到不同目录，先放回一起。`problems` 会列出没有见过的写法，不要忽略。

透明度单独存放的图集（`atlas0!a.png`，`separateAlpha` 为 `true`）会自动合并。图标带黑底，多半是缺了这个文件。

图片文件按三种方式查找：包旁边的 `<包名>_<图集名>`；缓存索引（JSON 里键是原路径、值里有文件名）；Cocos 资源包的 `config.json`。图片可以是 PNG、JPEG、WebP、ASTC 和 KTX（ASTC、ETC）。

## 转换对应

| FairyGUI | Unity | 说明 |
| --- | --- | --- |
| 组件 | Prefab，嵌套处用嵌套 Prefab | `Assets/Game/Content/Prefabs/UI/<包名>`；来源编号与路径的对应写在 `Analysis/Mappings/interface-map.json` |
| 关联 | RectTransform 锚点 | 按原规则计算组件变大时每条边移动的比例，再换算成锚点 |
| 图片、九宫格、平铺、填充 | Image | 旋转和裁边的切片先还原；镜像使用单独的镜像图片 |
| 装载器 | Image 加 `IconSlot` | 换图用 `IconSlot.Show(sprite)`，自动处理原始大小和等比缩放 |
| 图形 | Image 或 `ShapeGraphic` | 纯色矩形用 Image，圆角、描边、椭圆和多边形用 `ShapeGraphic` |
| 文字、UBB | TextMeshPro | 行高和基线与原版一致；描边和阴影是单独的材质；图片字体转成 TMP 字体资源 |
| 控制器和齿轮 | `ViewStates` | 用 `SetPage("组名", "页名")` 切换；显示、位置、大小、外观、颜色、文字、图标、字号 |
| 按钮 | Button 或 Toggle 加 `ButtonStates` | 单选与控制器联动用 `PageToggle` |
| 进度条、滑块 | Slider 加 `ValueLabel` | 直接改 `Slider.value` |
| 列表 | ScrollRect 加布局组和 `ItemList` | `SetCount(数量, 填充回调)`，复用已有的项；很长的列表需要另接虚拟列表 |
| 遮罩、反向遮罩 | Mask，反向时加 `MaskHole` | 矩形裁剪用 RectMask2D |
| 动效 | AnimationClip 加 `ViewMotion` | `Play("名称")`；自动播放、次数和延迟保留 |
| 帧动画 | Animator 播放图片序列 | |
| 文字变长带动背景或图标 | `SizeFollowers` | |
| 变灰 | `GrayEffect` | 只作用于图片和图形，文字颜色不变 |

表中的小组件在 `Assets/Game/Scripts/Presentation/Common/Views`，是普通的工程脚本，可以改名或替换。按钮声音默认直接播放，接入自己的音频时替换 `ButtonStates.PlaySound`。

## 缺口

`Analysis/interface-gaps.json` 的 `summary` 按种类统计，`gaps` 给出每一处的包、组件和对象。常见的几种：

| 代码 | 处理 |
| --- | --- |
| `missing-picture`、`missing-item`、`missing-package` | 补齐来源后重新转换 |
| `font-default`、`font-missing` | 用 `--font 字体名=文件` 指定 |
| `list-pages`、`scroll-pages`、`scroll-snap` | 选用项目已有的翻页组件 |
| `dropdown` | 用 TMP_Dropdown 或自己的弹出列表 |
| `follows-moving-sibling` | 跟随的对象会自己移动，在界面脚本里更新，或调整层级 |
| `layout-not-expressible`、`layout-not-proportional` | 在不同屏幕比例下检查，手工改锚点 |
| `custom-data` | 编辑器里填的自定义数据，常用来标记界面类型，写界面脚本时参考 |

## 核对

- 画面：先用下面的 `compare-fairygui` 逐个组件对照，再用原版截图抽查。原版网页运行时的字体与 Unity 不同，文字粗细和字宽会有细小差别。
- 拉伸：把根节点改成目标屏幕的大小，再看锚点是否正确。
- 行为：点击、切换状态、滚动和动效要在 Play 模式里实际操作一遍。导入成功不代表界面可用。

### 逐个组件对照画面

`compare-fairygui` 用 FairyGUI 的 Unity 官方运行库画出原界面，和转换出来的 Prefab 并排，按差异大小排序：

```sh
grea source compare-fairygui --source UNPACKED_DIR --project CONVERTED_PROJECT --runtime FAIRYGUI_UNITY_DIR --output NEW_DIR
```

- 官方运行库不随 GREA 提供，要自己取得 [FairyGUI-unity](https://github.com/fairygui/FairyGUI-unity)，用 `--runtime` 给出本机目录。缺少或目录不对时命令直接报错，不会跳过。转换规则参照的版本是提交 `8cc8f214cca79685532eef13372d0a4f74acdf08`，换版本后不认识的写法会报 `FAIRYGUI_RUNTIME_VERSION`。
- 工程要先由 `convert-fairygui --unity-editor` 生成好 Prefab。Unity 在工程副本里后台运行，原工程不变，也不会留下 FairyGUI 的代码；副本默认删除，要细查时加 `--keep-project`。
- 每个组件画原始大小、拉伸后（宽 1.25 倍、高 1.15 倍）和其他状态页（最多 8 页）。
- 从上往下看 `largest-differences.png`，左边是原界面，右边是转换结果，编号对应 `comparison.json` 里 `rows` 的顺序。`share` 是明显不同的像素占画出像素的比例；两边都没画出内容时为 `null`，不能当成一致。
- 命令只测量和排序，不判断对错。文字多的组件总有少量差异；先看差异大而文字少的。
- 只比静止画面。动效、滚动和点击仍要在 Play 模式里操作。早期的 XML 包官方运行库读不了，列在 `skipped`。

Cocos 发布的图集里，旋转的图片是顺时针放的，记录的是图片本身的宽高；官方 Unity 运行库只认逆时针、记录图集区域的写法。不处理时原界面这一侧会切错区域、图片颠倒，正确的转换反而显示为差异。命令发现这种图集时，会在副本里改运行库的三个文件（报告里 `turnedClockwise` 为 `true`）：`NTexture` 的取图区域和坐标，`NGraphics` 的坐标，`UIPackage` 读取没有裁边的图片时的宽高。两种方向的包不能一次对照，用 `--package` 分开。

没有覆盖的还有：滚动条、下拉刷新、输入框的字符限制、状态切换时的过渡动画、树形列表、3D 内容。骨骼动画按 Spine 或 DragonBones 的方式另行转换。

## 相关文档

- [跨引擎原生转换规范](跨引擎原生转换规范.md)
- [Cocos Creator 到 Unity 映射](Cocos到Unity映射.md)
- [Unity 界面还原与输入交互](../../grea-develop/references/Unity界面还原与输入交互.md)
- [Unity 通用组件与 Prefab](../../grea-develop/references/Unity通用组件与Prefab.md)
