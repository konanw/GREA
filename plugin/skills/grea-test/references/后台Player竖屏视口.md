# 后台 Player 竖屏视口

macOS 的批处理 Player（`-batchmode`，打包为 `LSBackgroundOnly`）不论传入 `-screen-width/-screen-height`、`-force-metal -screen-fullscreen 0`，还是运行时调用 `Screen.SetResolution` 或 `Display.SetRenderingResolution`，`Screen.width/height` 都固定为 640 × 480。Unity 6000.6 实测确认，Player 中也没有 Editor 设备模拟器的屏幕替换接口。竖屏项目因此按横屏排版：控件可能被遮住，读取 `Screen` 的业务代码也会算出横屏数值。需要按设计视口验收时，用本页的两步处理：先把运行时程序集编入测试构建，再从构建好的 Player 复制一份测试副本。

## 1. 编入运行时程序集

```sh
grea qa viewport-stage --project ./MyUnityProject --output ./viewport-stage
```

产物 `Assets/GreaViewport/` 中包含 `GreaDevelopmentViewport.cs` 和独立程序集 `GreaViewport.asmdef`，另有 `apply.json` 记录路径与 SHA256。目标位置已有不同内容的同名文件时，命令拒绝写出；升级 GREA 后先删掉工程里旧的 `Assets/GreaViewport/`，再重新暂存。审阅后把文件放入工程，正常构建 Mac Player。没有环境变量 `GREA_VIEWPORT` 时，该程序集不创建任何对象，`GreaViewportScreen` 原样返回真实 `Screen`。

设置 `GREA_VIEWPORT=750x1334` 后，运行时在首个场景加载前创建一张该尺寸的离屏纹理，此后每帧处理两件事：

- 未指定渲染目标的相机都改为渲染到这张纹理。
- 根 Overlay 画布，以及没有相机的 ScreenSpaceCamera 画布，都交给最高深度的视口相机绘制，排序层与排序值保持不变。URP 工程里，视口相机叠在场景最上面那台相机的相机栈里，不然界面会把场景盖掉。画布放在 UI 层，不要和场景共用 Default 层，否则场景会被画两遍。

带刘海的屏幕另设 `GREA_VIEWPORT_SAFE=0,88,0,68`，依次是安全区离左、上、右、下边的像素，游戏读到的 `Screen.safeArea` 随之变化；不设时安全区是整个屏幕。运行中可以用 `GreaViewportScreen.Set(宽, 高, 安全区)` 换一种屏幕，[三种屏幕一次拍完](Player自动化验收与虚拟输入.md#三种屏幕一次拍完)就是这样做的。

于是画布的 `pixelRect`、`CanvasScaler` 和 uGUI 射线都按请求的尺寸工作。日志中的 `GREA-VIEWPORT {...}` 一行记录请求尺寸、宿主 `Screen` 尺寸、DPI、纹理尺寸，以及被改道的相机数和画布数。`GreaDevelopmentPlayInput.Render` 和 `ViewSize` 会自动读取这张纹理。

## 2. 生成测试 Player 副本

```sh
grea qa viewport-player --app ./Build/Game.app --output ./viewport-player --viewport 750x1334
```

命令按以下步骤处理：

1. 检查 `LSBackgroundOnly` 和 `GreaViewport.dll` 都存在。
2. 用 `cp -c` 复制应用。
3. 在副本的游戏程序集中，把 `UnityEngine.Screen.get_width/get_height/get_safeArea` 的 `call` 改为调用 `GreaViewportScreen` 的同签名 getter。改写工具为 `assembly-retarget`，基于 Mono.Cecil 0.11.6，按需构建。
4. 用 ad-hoc 签名重新签名副本。

`GreaViewport` 程序集同时带 `GreaDevelopmentAudioTrace`：设置 `GREA_AUDIO_TRACE=<目录>` 后，每个 Player 进程（含冷读）写入各自的 `run-N/`：`clips.jsonl` 每 50 ms 采样记录 AudioSource 开始播放的片段、循环、音量、音高与 Mixer 分组，`mix.wav` 录下 AudioListener 的 16 位混音输出，游戏声音照常输出；`GREA_AUDIO_TRACE_FRAMES=<秒>` 另按同一时钟保存 `frames/<秒>.jpg`，用于按界面对照声音。工程没有启用 `com.unity.modules.audio` 时不编译该组件；没有启用 `com.unity.modules.screencapture` 时仍可编译，但只能保存 `GREA_VIEWPORT` 的视口画面，未设视口时 `clips.jsonl` 记一条 `frames-unavailable`；没有启用 `com.unity.modules.imageconversion` 时同样能编译，但不保存画面，`frames-unavailable` 的 `reason` 会写明要启用的模块。这是游戏启动和渲染了哪些声音的证据，不代表扬声器听感。数每个声音一分钟响几次、连着响几次，用 `grea qa sound-check --trace <目录>`，见[声音体检](声音体检.md)。

前台观看时复制该副本，把 `LSBackgroundOnly` 改为 `false` 后重新签名；非批处理 Player 会把视口纹理按比例绘制到窗口，布局与截图仍为请求尺寸。

原应用不改。以下程序集不改写，保留真实 `Screen`：`UnityEngine*`、`Unity.*`、`System*`、`mscorlib`、`Mono.*`、`netstandard`、`Microsoft.*`、`Newtonsoft.*`，以及 `GreaViewport` 本身。

回执 `viewport.json` 记录以下内容：

- 每个程序集改写前后的 SHA256 和逐个 getter 的改写次数；
- 运行时需要的环境变量；
- 已知限制。

运行副本时，把回执中的 `environment` 加入 Player 环境。

## 边界

- 只模拟 `width`、`height`、`safeArea`。`currentResolution`、`dpi`、方向保持宿主值，回执中有记录。
- 代码自行创建、带 `targetTexture` 的相机保持原样。
- 被改道的 Overlay 画布变为相机画布。按 `null` 相机换算屏幕坐标的代码，应改用画布实际的 `worldCamera`。
- 这是测试副本上的模拟，不改变产品构建。正式运行与桌面窗口的显示适配见 [Unity 桌面窗口与显示适配](../../grea-develop/references/Unity桌面窗口与显示适配.md)，输入与验收口径见 [Mac App 无窗口后台验收](Player自动化验收与虚拟输入.md#mac-app-无窗口后台验收)。
