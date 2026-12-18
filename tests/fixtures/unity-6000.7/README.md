# Unity 6000.7 资源包夹具

两个文件都由 Unity 6000.7.1f1 从自制的最小工程打出（WebGL，LZ4 分块压缩），里面只有测试代码画出来的图：

- `pictures.bundle`（13,232 字节）：带类型树。容器是 UnityFS 格式 9，序列化文件是格式 26，类型树是格式 33；
- `pictures-no-type-trees.bundle`（8,096 字节）：同样的内容，不带类型树，和 Player 数据文件的写法相同。

图由 `tests/features/art/samples.py` 的 `draw` 画出，名字和尺寸如下：

| 资源 | `draw` 的名字 | 尺寸 | 打包后 |
| --- | --- | --- | --- |
| `plain.png` | `fixture plain` | 32×32 | 未压缩 |
| `astc.png` | `fixture astc` | 48×48 | ASTC 6×6 |
| `small.png` | `fixture small` | 96×80 | 缩到 64×53，ASTC 6×6 |
| `Atlas/one.png`、`Atlas/two.png` | `fixture Atlas/one`、`fixture Atlas/two` | 40×40 | 图集 `Pack`，ASTC 6×6 |

重新生成：新建空工程，`Packages/manifest.json` 声明 `com.unity.modules.assetbundle` 和 `com.unity.modules.imageconversion`，把图放进 `Assets/Fixture/`，把 `BuildFixture.cs.txt` 改名为 `Assets/Editor/BuildFixture.cs`，然后运行

```bash
Unity -batchmode -nographics -quit -projectPath <工程> -buildTarget WebGL -executeMethod BuildFixture.Build -logFile <日志>
```

取 `Bundles/trees/fixture.bundle` 和 `Bundles/no-trees/fixture.bundle`。仓库默认不收二进制文件，这两个包按自制文件登记在 `scripts/self-made-images.json`，重新生成后要同时更新那里的 SHA-256。
