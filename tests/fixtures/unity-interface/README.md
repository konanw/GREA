# 带界面文字、图集和配置的 Unity 资源包

用 Unity 6000.7.1f1 从一个自制工程打出，用来核对 `grea analyze gameplay-evidence` 读出的界面文字、图片和配置：

- `typed.bundle`：带类型信息，有完整的资源路径；
- `stripped.bundle`：内容相同，资源地址缩成一两个字符，并且不写引擎版本；
- `untyped.bundle`：只有 `ShopWindow.prefab`，不带类型信息；
- `scene.bundle`：只有场景 `Start.unity`。

里面只有自制内容：

- `ShopWindow.prefab`：三处文字，分别用 uGUI 的 `Text`、从它派生的 `FixtureLabel` 和 TextMeshPro，另有一张图标；
- `shop.spriteatlas`：由 `gem.png`（24×16）和 `coin.png`（16×20）组成的图集；
- `Burst.prefab`：粒子，材质使用 `spark.png`（8×8）；`bump.png` 是法线贴图，不应计入图片；
- `item.csv`、`level.json`、十二个按编号命名的 `wave*.bytes`、`RechargeTable.asset` 和三个 `FixtureHero` 资源。

重新生成：新建空工程，`Packages/manifest.json` 声明 `com.unity.ugui`、`com.unity.2d.sprite` 和 `com.unity.modules.assetbundle`、`particlesystem`、`imageconversion`、`ui`；三个 `Fixture*.cs.txt` 去掉 `.txt` 放进 `Assets/Scripts/`，`BuildInterface.cs.txt` 放进 `Assets/Editor/`；新建 `Assets/Fixture/`，然后运行

```bash
Unity -batchmode -nographics -quit -projectPath <工程> -executeMethod BuildInterface.Build -logFile <日志>
```

取 `Bundles/<名称>/<名称>.bundle`。图片和数据文件由脚本生成。

仓库默认不收二进制文件，这四个包按自制文件登记在 `scripts/self-made-images.json`。
