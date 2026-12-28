# 网页搭 3D 场景再搬进 Unity

> **用途**：先在网页里用 three.js 搭场景，给人看过点头，再用两条命令做成 Unity 场景。  
> **何时阅读**：要新做 3D 场景、关卡或环境样品，或手上已有 three.js 页面要搬进 Unity 时阅读。  
> **所属技能**：`grea-develop`；共同规则见[执行规则与术语](../../grea/references/执行规则与术语.md)。

网页改一处，刷新就能看，手机也能直接打开，适合反复改样子。定稿以后不用在 Unity 里重摆：命令把网页画的东西读出来，网格、位置、贴图、灯和材质代码都带过去，再从同样的位置各拍一张比。

## 先后

1. **先定要求，再搭。** 写清能走的地方、进出口、主要物件、颜色、面数上限和不要什么。搭的人不自己加减大件。
2. **网页定稿。** 用 `grea evidence gallery-put` 放进[样品查看页](../../grea-remake/references/对照方法.md#把样品放在一个网址里看)，给人在手机上看，点头了再往下。
3. **读网页，搬进工程，看并排图。** 见下。
4. **查开销。** `grea project scene-check` 按预算查，见[3D 场景体检和画面预算](3D场景体检和画面预算.md)。帧率和发热要在手机上量。

以后要改样子，改网页，再跑一遍两条命令。资源的 GUID 不变，引用它们的地方不会断。

## 两条命令

```sh
grea asset web-scene-read --site /absolute/garden --output /absolute/new-read
grea asset web-scene-import --read /absolute/new-read --project /absolute/UnityProject --name Garden --unity-editor /absolute/Unity --output /absolute/new-import
```

第一条在看不见的浏览器里打开网页，不需要 Unity。第二条要关着的工程，会开一次 Unity，结果在 `Assets/WebScenes/Garden/`。看 `new-import/compare/index.html`：左边网页，右边 Unity。

| 结果 | 意思 |
| --- | --- |
| `problems` 不为空，退出码 1 | 有搬过去会变样的东西，每条写了是哪个材质或物件、怎么改。改网页再读，不能带着往下走 |
| `notes` | 留在网页里没有带的：角色、光点、文字、线、后期效果。逐条看要不要在 Unity 里另做 |
| `views` 里 `look` 为真，退出码 1 | 已经导入，但这一处和网页差得多，看并排图找原因 |
| `WEB_SCENE_EDITED` | 上次导入以后有人在 Unity 里改过这些文件。把改动挪到自己的场景或 Prefab；确定不要了才加 `--replace-edited`，原来的留在输出目录 |

导入失败时，工程恢复成原来的样子。

## 网页怎么写

全部加载完以后，设一个对象：

```js
window.greaScene = {
  THREE, scene, camera, renderer,
  step: seconds => { time.value += seconds; },   // 可选：把网页的时间往前推。不给，进了 Unity 就全是静止的
  views: [{ name: 'gate', position: [0, 9, 24], target: [0, 1, 0], fov: 40 }],   // 可选：从哪几处拍照比
};
```

改不了的网页，把这段写在单独的文件里用 `--setup` 传，它在页面加载后运行，最后一句可以是 Promise。

- three.js 152 以上，`WebGLRenderer`，一个单位一米。用到的文件全放在 `--site` 的目录里，包括 three.js；页面不能连别的电脑。
- 材质用 `MeshBasicMaterial`、`MeshLambertMaterial`、`MeshStandardMaterial`、`MeshPhysicalMaterial`、`ShaderMaterial`。前两种可以用 `onBeforeCompile` 加自己的代码，会翻译成 Unity 的着色器。
- 自己的代码里不能用：数组形式的 uniform、自己的 `struct`、带参数的 `#define`、`RawShaderMaterial`。
- 会变的数只认两种：随时间均匀增加的，和镜头的位置。动画从一个时间数算出来，不要每帧改好几个数。
- `renderer.toneMapping` 用 `NoToneMapping`，调色在定稿前就定好。
- 大量重复的草、石头用 `InstancedMesh`。64 件以内搬过去还是单个物件，能在 Unity 里挪；更多的拼成大块，画得省，不能单个挪。
- 一片地形一个网格，开 `receiveShadow`。太阳的影子会拍成一张图铺在朝上的面上；墙和小物件上没有影子。
- 网页自己把看不见的部分收起来不画的，读以前要关掉，不然只搬到画着的那些。报告里会写 `PART_OF_A_MESH`。

## 进了 Unity 以后

- 场景是普通的 `.unity`，网格、材质、贴图和着色器都是单独的资源，可以自己建 Prefab 引用。
- Basic、Lambert 和自己写的材质，光照照网页的算好写死了，画面和网页一样，但不受 Unity 的灯影响，也不往别的物体上投实时影子。只有 Standard 和 Physical 用 Unity 的灯。角色站进来，要另外给角色配灯。
- 颜色和强弱这些数在材质上能看到、能试着调。定下来以后写回网页，不然下次导入会停下来问。
- 场景的根放在原点不要移：灯和影子图是按原来的位置算的。
- 能走的格子、出生点、怪、传送点这类玩法数据不在网页的画面里，按项目自己的格式另外带。

## 验证过什么

自制的小茶园，九种材质，带摇动的草、水面、天空、雾和点光源：内置管线加 Gamma、URP 加 Linear 两种工程，三处镜头和网页逐点平均差 0.3 到 1.2 级（满分 255）。另外两个十几万面的场景差 0.9 和 1.6 级。都在 macOS 的 Metal 上比的。

没有验证：Windows、手机和小游戏上的画面，HDRP，帧率和内存。

## 相关文档

- [3D 场景体检和画面预算](3D场景体检和画面预算.md)
- [Unity 性能分析与配置表现预检](Unity性能分析与配置表现预检.md)
