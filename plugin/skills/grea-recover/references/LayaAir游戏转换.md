# LayaAir 游戏转换

> **用途**：把 LayaAir 2.x 游戏的界面、模型、材质、动画、粒子、地图、图片、声音和配置转成一个原生 Unity 工程。  
> **何时阅读**：引擎识别为 LayaAir，来源里有 `.lh`、`.ls`、`.lm`、`.lani`、`.lmat` 文件，或代码里出现 `Laya.Sprite3D`、`Laya.Scene3D` 时阅读。  
> **所属技能**：`grea-recover`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)，目标形态见[跨引擎原生转换规范](跨引擎原生转换规范.md)。界面的转换规则见 [FairyGUI 界面包转换](FairyGUI界面包转换.md)。

## 转换整个游戏

主包和分包放进一个只有 wxapkg 的目录，下载缓存用 `--remote` 给出：

```sh
grea workflow to-project --source ./packages --remote ./gamecaches --output ./game
```

流程先把包和下载按游戏里的路径拼到一起，再转换、在 Unity 里生成并重新打开核对。路径从代码里引用的文件名推断；同一文件有多个版本时用最新的。用 Brotli 压缩的文件会自动解开。

| 来源 | 结果 |
| --- | --- |
| FairyGUI 界面包 | uGUI Prefab |
| `.lh`、`.ls`、`.lm`、`.lmat`、`.lani` | Prefab、场景、网格、材质和动画 |
| LayaAir 图集（`.atlas` 里是 JSON） | `Content/Sprites/Atlas` 下的单张图片，保留裁掉的透明边 |
| 其他图片、声音 | `Content/Images/Runtime`、`Content/Audio` |
| Spine 3.8 | 升级到 4.3 的数据和图集，在 `Content/Spine`。运行库按许可另行安装 |
| JSON 配置 | `Content/Config/Tables` |

要指定界面字体或游戏自己的着色器时，分两步运行：

```sh
grea source convert-laya-game --source ./packages --remote ./gamecaches --materials MATERIALS.json --font FONT.ttf --output ./converted
grea project import-laya-game --candidate ./converted/UnityProject --output ./imported
```

没有转换的内容按来源写在 `UnityProject/Analysis` 的 `interface-gaps.json`、`world-gaps.json` 和 `loose-gaps.json`。

游戏把资源打进自己的文件时（后缀不是上面这些，内容也不是 FairyGUI 包），先用项目自己的脚本拆开，把 `.lh`、`.ls`、`.lmat` 写成 JSON，再以拆好的目录作来源。

## 只转三维内容

1. 准备来源目录。引用可以相对文件自身（引擎的标准导出），也可以从这个目录写起。
2. 先选一张地图和一个带动作的角色试转：

```sh
grea source convert-laya --source UNPACKED_DIR --name MAP --name CHARACTER --output NEW_PROJECT --unity-editor UNITY_EXECUTABLE
```

3. 看 `Analysis/world-gaps.json`。`material-type` 是游戏自己的材质，按下一节补着色器；`missing-file` 多半是运行后才下载的文件。
4. 渲染几张图与原版截图对照，再去掉 `--name` 转全部。

## 游戏自己的材质

用 `--materials` 给一份 JSON：

| 键 | 内容 |
| --- | --- |
| `shader`、`includes`、`name` | 着色器文件、它引用的文件（相对这份 JSON）和着色器名称。只写 `name` 时用已有的着色器 |
| `properties` | 来源属性名到 Unity 属性名；写 `null` 表示不需要。没有列出的属性在原名前加下划线 |
| `modes` | 每个 `renderMode` 的渲染队列和混合参数 |
| `present`、`defines` | 材质带有某张贴图、某个数值或某个宏时要设置的参数 |
| `animated` | 动画里用的旧属性名到 Unity 属性名 |

没有给出着色器的类型按参数名取主贴图、颜色和平铺，带灯光参数的用受光材质，并记为 `material-type`。

着色器源码常以 GLSL 字符串的形式留在引擎代码里，照着移植，不要凭画面猜公式。

## 坐标约定

- LayaAir 导出时翻转了 X 轴，贴图的 V 从上往下数。转换后模型、骨骼、动画和点位都回到 Unity 的左手坐标，三角形顺序不变。
- 相机和平行光在 LayaAir 里朝 -Z，在 Unity 里朝 +Z，转换时已经转向。
- 游戏配置里的坐标可能是任一种。用一个已知点核对：把点位和地面高度比较，再决定要不要翻转。

## 没有覆盖的内容

- LayaAir 3.x 的文件；LayaAir 自带的界面（`.scene`）和骨骼动画（`.sk`）；玩法代码。
- 约束、像素线和地形组件。物理材质只保留颜色和主贴图。
- 烘焙在贴图里的骨骼动画（`.lanit.ls`）：保留网格和骨骼，没有动作。
- 粒子的自定义数据和随机翻转方向。
- 角色和地图的摆放规则、镜头和玩法，它们在游戏代码里。
