# 战斗模拟与重放的示例和核对

一场自制的三人小队战斗：规则在 `Assets/BattleFixture/Rules`，不引用 Unity；画面在 `View`，只按固定步长推进并显示。第 17 关故意设得过难，用来检验难度突变。

不需要 Unity 就能模拟：

```sh
uv run grea qa battle-simulate --project tools/unity/fixtures/battle-simulation --spec Tools/Battle/battle.json --output outputs/battle
```

`run.py` 核对游戏里和模拟里是同一场战斗，需要 macOS 和 GREA 支持的 Unity，输出目录必须是新的：

```sh
uv run python tools/unity/fixtures/battle-simulation/run.py --out <输出目录>
uv run python tools/unity/fixtures/battle-simulation/run.py --out <输出目录> --il2cpp
```

它先用模拟得到会输的种子，再让后台 Player 以 20 倍速实时打这些战斗并保存记录，最后逐条用 `qa battle-replay` 重放，全部一致才算通过。Player 因为输了战斗以 3 退出，这是预期的。
