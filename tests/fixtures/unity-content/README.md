# 同一份内容的两版 Unity 资源包

用 Unity 6000.6.2f1 和 6000.7.1f1 从同一个自制工程打出，内容相同，用来核对两种格式读出的结果一致：

- `unity-6000.6.bundle`（14,111 字节）：UnityFS 8、序列化格式 23，LZ4；
- `unity-6000.7.bundle`（13,232 字节）：UnityFS 9、序列化格式 26、类型树格式 33，LZ4；
- `unity-6000.7-lzma.bundle`（9,942 字节）：同上，LZMA。

里面只有自制内容：

- `Table.asset`：嵌套结构、列表、数组、曲线、渐变、枚举和长整数，`Cost` 在类型树里出现多次，6000.7 会把它抽成共用类型；
- `Effects.asset`、`NoEffects.asset`：`[SerializeReference]` 字段，含空引用、空列表、引用里再套引用、同一对象被引用两次、带命名空间的类和以布尔值结尾的类；
- `Box.prefab`：两层物体，挂 `FixtureView`、`FixtureCaster` 和一段动画；
- `Open.anim`、`note.txt`、`picture.png`（32×32）、`tone.wav`（800 个采样）。

6000.7 改变了 `[SerializeReference]` 数据的位置：从对象末尾移到最前面，类型名集中写一次，类型树里只留一个标记。读取时换回旧的写法，见 `src/grea/kernel/unity_serialized_layout.py`。

重新生成：新建空工程，`Packages/manifest.json` 声明 `com.unity.modules.assetbundle`、`animation`、`audio` 和 `imageconversion`；四个 `Fixture*.cs.txt` 去掉 `.txt` 放进 `Assets/Scripts/`，`BuildFixture.cs.txt` 放进 `Assets/Editor/`；`note.txt`、`picture.png` 和 `tone.wav` 放进 `Assets/Fixture/`，然后用两个版本分别运行

```bash
Unity -batchmode -nographics -quit -projectPath <工程> -executeMethod BuildFixture.Build -logFile <日志>
```

取 `Bundles/lz4/fixture.bundle` 和 `Bundles/lzma/fixture.bundle`。`note.txt` 是两行文本，图片和声音可以这样生成：

```python
import math, struct, wave, zlib
pixels = b"".join(b"\0" + b"".join(bytes((x * 8, y * 8, (x ^ y) * 8, 255)) for x in range(32)) for y in range(32))
chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
open("picture.png", "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 32, 32, 8, 6, 0, 0, 0))
                                + chunk(b"IDAT", zlib.compress(pixels, 9)) + chunk(b"IEND", b""))
with wave.open("tone.wav", "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
    w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / 8000))) for i in range(800)))
```

仓库默认不收二进制文件，这三个包按自制文件登记在 `scripts/self-made-images.json`。
