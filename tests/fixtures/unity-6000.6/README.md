# Unity 6000.6 资源包夹具

`fixture.bundle` 是用 Unity 6000.6.2f1 从自制的最小工程打出的 AssetBundle（StandaloneOSX，LZ4 分块压缩，2680 字节）。里面只有自制内容：

- `Assets/Fixture/note.txt`：一行文本 `GREA Unity 6000.6 bundle fixture.`；
- `Assets/Fixture/tone.wav`：脚本生成的 440 Hz 正弦波，8000 Hz 单声道 16 位，800 个采样（0.1 秒）；
- `Assets/Fixture/Box.prefab`：由 `BuildFixture.cs.txt` 生成，`Box` 下一个子物体 `Lid`，局部位置 `(0, 1, 0)`。

包内序列化文件是格式 23，类型树前多一段内容散列和长度，blob 以 `mhtt` 和格式号开头。测试用它核对读取、版本检查和给 AssetRipper 的格式 22 改写。

重新生成：新建空工程，把 `note.txt` 和 `tone.wav` 放进 `Assets/Fixture/`，把 `BuildFixture.cs.txt` 改名为 `Assets/Editor/BuildFixture.cs`，然后运行

```bash
Unity -batchmode -nographics -quit -projectPath <工程> -executeMethod BuildFixture.Build -logFile <日志>
```

产物在工程的 `Bundles/fixture`。`tone.wav` 可以这样生成：

```python
import math, struct, wave
with wave.open("tone.wav", "wb") as w:
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(8000)
    w.writeframes(b"".join(struct.pack("<h", int(8000 * math.sin(2 * math.pi * 440 * i / 8000))) for i in range(800)))
```

仓库默认不收二进制文件，这个包按自制文件登记在 `scripts/self-made-images.json`。重新生成后字节有变，要同时更新那里的 SHA-256 和测试里的对象清单。
