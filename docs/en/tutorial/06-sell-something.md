# 6. Sell something

English | [简体中文](../../教程/06-卖东西.md)

In this chapter you change a price and then see the five ways a payment can end. No real channel is connected, so nothing costs money.

## Change a price

Open `outputs/my-ferry/Assets/Game/Content/Config/store.json` and find the bag of pearls:

```json
{"id": "pearls.330", "picture": "pearls-2", "price": 3000, "once": false, "rewards": [{"kind": "pearls", "count": 330}], "instead": []}
```

The price is in cents: 3000 is 30 yuan. Prices are whole numbers because fractions are not exact in a computer, and after a few additions a cent is missing. Change it to 2500 and check:

```sh
uv run python examples/firefly-ferry/config.py --project outputs/my-ferry
```

Press Play and open the Treasures page of the market. The price is ¥25.

## Five ways to end a payment

Press the price, and the window "Test channel" appears. In a released game this would be the payment screen of the store. In the editor, you decide how it ends.

![The product page, the test channel, and a payment without a result](../../images/tutorial/store.jpg)

Try them one after the other and watch the pearls at the top:

| You choose | You see | Pearls |
| --- | --- | --- |
| It succeeds | The reward window | Added once |
| The same order is paid twice | The same | Still added only once |
| Cancel | "Cancelled, nothing was charged" | Unchanged |
| Paid, then offline | "Still checking. The goods come once the payment is confirmed" | Unchanged for now |
| No answer at all | The same | Unchanged for now |

"Paid, then offline" is the most interesting. When you see the message, stop playing, as if the player had closed the game. Press Play again and do nothing: after a few seconds the pearls arrive, once.

## Where the code is

Delivering takes a few lines in `Scripts/Gameplay/GameSession.Store.cs`. It is written like the gift in chapter 4: the order number and the goods go into the same `Do`.

```csharp
public List<Reward> Deliver(string order, string product)
{
    if (Delivered(order)) return null;
    var one = Tables.Product(product);
    var rewards = one.Once && Owns(product) ? one.Instead : one.Rewards;
    Do(() => { State.receipts.Add(order); if (one.Once && !Owns(product)) State.owned.Add(product); Grant(rewards); });
    return rewards;
}
```

The order number is in the save, so however often an order is reported, the second time returns at once. For the reasons, and for what a server has to do, see the topic [Payments](../topics/payment.md).

## Test payments automatically

Trying lost connections and time limits by hand is slow. The repository has automatic tests for them, which take about five minutes including the build:

```sh
uv run python examples/firefly-ferry/acceptance.py --output outputs/ferry-purchase --only purchase
```

One of the steps looks like this. The channel answers "paid", then the network goes away, and the message and the account are checked:

```json
{"root": "ShopWindow", "label": "付款成功后马上断网", "click": "Product4/BuyButton", "platform": {"results": {"payment.pay": [{"status": "ok", "network": "offline"}]}}, "observe": "Toast", "assertSeconds": 15, "text": ["付款结果还在确认"], "player": {"pearls": 345, "orders": 4, "waiting": 1}}
```

## Use a real channel

There is one place: where `Scripts/Bootstrap/FerryBootstrap.cs` creates `SimulatedPlatform`. Put the `IPlatform` you wrote for your channel there. No other code changes.

Until then a release shows neither these products nor advertisement buttons, so nobody can pay in a store that nobody serves. With a real channel, a server must confirm every payment; the word of the client is not enough. The next chapter connects a server.

GREA has no implementation for any real channel. The interface is described in [the platform SDK layer](../../../plugin/skills/grea-develop/references/平台SDK适配层.md) (Chinese).

Next: [Go online](07-go-online.md).
