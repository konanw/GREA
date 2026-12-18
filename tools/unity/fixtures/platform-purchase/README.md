# 购买流程的 Player 验收

一个只有一件商品的游戏，装在模板工程（`tools/unity/templates/counter-composition`）里，用来在真实的后台 Player 中验收平台适配层、步骤场景的 `platform` 段、`com.grea.server-client` 的订单后端和服务端的补单。

需要 macOS、Unity 6000.6.2f1 和 Go 1.26。在仓库根目录运行，输出目录必须是新的：

```sh
uv run python tools/unity/fixtures/platform-purchase/run.py --out <输出目录>
```

`run.py` 依次执行以下步骤，`--only` 可以只运行其中几步：

| 步骤 | 内容 |
| --- | --- |
| `project` | 准备模板工程，放入本目录的 `Assets`、步骤执行器、视口组件和服务端客户端包 |
| `tests` | 在这个工程里运行框架包的 EditMode 测试 |
| `server` | 用脚手架生成服务端并构建；沙箱支付不自动付款，等渠道回调 |
| `player` | 构建后台 Player，视口 750×1334 |
| `suite` | 用 `qa progression-suite` 连接真实的本地服务端运行下面的主场景和冷启动场景 |
| `alone` | 不用服务端，在 `SimulatedOrderBackend` 上再运行一遍，并运行 `outcomes.json` |

主场景 `buy-cut.json`：取消支付 → 重新购买 → 付款成功后断网，显示“待确认”。冷启动之前，`channel.py` 以渠道的身份向服务端发送签名回调：同一条发两次，再发一个新的交易号。冷启动场景 `restart-granted.json`：补单到账，金币只加一次，再次补单没有剩余。服务端应有一条取消的待付订单、一条已发货订单和一条待退款记录。

`outcomes.json` 依次覆盖：付款成功、没有脚本、下单应答丢失、支付超时后由服务端确认、查单断网、完全断网后恢复。
