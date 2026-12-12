# 窗口画面示例

框架 uGUI 窗口的画面核对：依次打开单开窗口、第二个单开窗口、叠加窗口，经事件系统点击遮罩，再打开整屏窗口并关闭。每一步把相机与 UI 的合成画面渲染到 750×1334 的离屏 `RenderTexture`，读回 PNG，并记录打开的窗口、遮罩的透明度、遮罩上方的节点和几处像素。

用法：
1. `python3 scripts/testing/prepare-unity-framework.py --output <新目录> --packages-only`，在该工程的 `Packages/manifest.json` 中加入 `com.unity.modules.imageconversion`；
2. 把本目录复制为工程的 `Assets/WindowVisual`，`run-visual.sh` 放在工程根目录；
3. 构建：`GREA_WINDOW_VISUAL_BUILD=<工程>/Build/GreaWindowVisual.app Unity -batchmode -nographics -projectPath <工程> -executeMethod WindowVisual.BuildWindowVisual.Build`；
4. 运行：`bash <工程>/run-visual.sh`。它给 App 加上 `LSBackgroundOnly` 并重新做临时签名，以 `-batchmode -force-metal` 启动，不打开窗口；运行期间每 0.5 秒采样一次系统前台进程，输出目录里有各帧 PNG、`window-visual.json` 与 `front.txt`。

`window-visual.json` 中的 `graphicsDevice` 必须是 `Metal`；`-nographics` 或 Null 设备下读回的画面不算视觉证据。
