# Payments: never too little, never twice

English | [简体中文](../../专题/支付与补单.md)

A player who paid and received nothing loses trust like after no other fault. Goods delivered twice for one payment are the fault that is exploited first. Both usually come from the same place: a payment involves the game, the payment channel and the server, and the connection between any two of them can break.

This topic describes a method that avoids both. It does not depend on a particular channel, or on GREA.

## What goes wrong

| What happens | What naive code does |
| --- | --- |
| The payment succeeds and the phone goes offline | The client hears nothing and reports a failure: **too little** |
| The player switches away while paying and the system closes the game | After a restart nobody remembers the purchase: **too little** |
| The channel gets no answer from the server and sends its notification again | Every notification delivers: **twice** |
| The answer to creating the order is lost and the client tries again | Two orders exist; the player may pay twice |
| The player pays on two devices | One order receives two payments |
| Somebody changes the client and calls "deliver" directly | Goods without a payment |

They have one thing in common: **no answer does not mean that nothing happened.** At the moment the connection breaks, the client cannot know whether the payment succeeded.

## Four rules

### 1. The client's word does not count

"Success" from the payment window only decides what to show. Only what the channel tells the server can decide on delivery, after the signature is verified and amount and currency are compared with the order.

So the client has four results, not two: delivered, cancelled, failed and **waiting**. The last needs its own message, such as "the payment is still being confirmed". If you call it a failure, the player pays again.

### 2. Write it down, then pay

After "Buy" is pressed, first make an intent number and write it into the local save. Then create the order on the server. Only then open the payment window.

- If the answer to creating the order is lost, try again with the same intent number. The server returns the same order, not a second one.
- If the game is closed during payment, the intent number is still in the save after a restart, and the game can ask again.
- On another device there is no local record, so the game asks the server for "my unfinished orders". The server's list is the truth; the local record is a cache.

### 3. Learn the result from three directions

If there is only one way and it breaks, you deliver too little:

- **The channel notifies the server**: the fastest, but it can be lost or repeated.
- **The server asks the channel**: if there is no conclusion one minute after the order, it asks, then again after 1, 2 and 4 minutes, at most an hour apart.
- **The client asks for confirmation**: when the player returns to the game or presses "Check", the server asks the channel once more.

Conclusions from all three go through the same settlement code, so their order and number do not matter.

### 4. Save the goods and "already delivered" together

This is what prevents delivering twice. The order number and the goods must be written in the same save. If they are written separately and the power fails in between, you have either delivered without a record or recorded without delivering.

This is the part of Firefly Ferry that delivers:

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

`Do` is one save: its changes are either all written or all undone. With it, a notification can safely be repeated until the other side confirms. In one sentence: **the sender may send twice, because the receiver recognises what it already has.**

One more detail: if a player really pays a second time for a product that can be owned only once, they receive a substitute (`one.Instead`), because the money was taken.

## How an order changes

```mermaid
stateDiagram-v2
    [*] --> pending: created
    pending --> paid: channel confirms, amount matches
    paid --> granted: game confirms delivery
    pending --> cancelled: channel reports cancel or failure
    pending --> expired: no conclusion in 24 hours
    cancelled --> paid: money arrived later
    expired --> paid: money arrived later
```

The last two are forgotten most often. The player pressed cancel, but the channel may already have taken the money; and a notification can arrive after the order expired. **If the money really arrived, deliver.** Do not refuse because your own record says "cancelled".

In two more cases the money arrived but nothing can be delivered. Record a refund that is due and let a person handle it:

- a second payment for the same order;
- an amount or currency that differs from the order.

Answer "received" to the channel in both cases, or it will keep sending. Do not refund automatically: a wrong refund costs more than a day of waiting.

## How to test a lost connection

The difficulty is that everyday testing never meets these cases. Replace the channel with a stand-in whose answers are decided by the test steps:

```json
{"root": "ShopWindow", "label": "重新购买，付款成功后断网", "click": "BuyButton",
 "platform": {"results": {"payment.pay": [{"status": "ok", "network": "offline"}]}},
 "text": ["待确认", "金币 0"], "captureViewport": true}
```

The step says: press Buy; the channel answers that the payment succeeded, and then the network goes away. The window should now show "waiting" (待确认) and still 0 coins (金币 0). First check that the steps are written correctly:

```sh
uv run grea qa steps-check --scenarios tools/unity/fixtures/platform-purchase/scenarios/buy-cut.json
```

The repository has a small game that sells one product and comes with a real local server. It runs the whole story. It needs macOS, Unity 6000.7.1f1 and Go 1.26, and took about two minutes on an Apple M5 Pro:

```sh
uv run python tools/unity/fixtures/platform-purchase/run.py --out outputs/purchase
```

It cancels once, buys again, loses the network after paying, and closes the game. While the game is closed, a script plays the channel and sends the server three notifications: the same one twice, and then a new payment. After the game opens again you should see:

- the coins added only once;
- on the server, one unpaid order left from the cancelled purchase and one delivered order;
- the second payment recorded as a refund that is due.

In your own tests, cover at least these five: cancel; lost answer to creating the order; offline after paying, then restart; no result for a long time; one order paid twice.

## Trade-offs

- **"Waiting" makes the player wait.** In return, no player takes it for a failure and pays again. How long to wait and what to say deserve careful wording.
- **Every order leaves a record.** Do not delete it after delivery, or you cannot recognise a late repeat. Records are small.
- **Without a server you cannot stop people who change the client.** A game without a server can use the method to avoid losing and repeating deliveries, but only a server can confirm that the channel really received the money.

## Limits

- GREA has no implementation for any real channel; the tests above use simulated ones. For a real channel you write signature verification and the query yourself, and test again in the channel's own test environment.
- Refunds are recorded, not started.
- When the amount differs, the player sees "waiting" and in the end an expired order. The game has to tell them to contact support.

## Read on

- In a complete game: [payments and advertisements in Firefly Ferry](../../../examples/firefly-ferry/README.md#支付和广告) (Chinese)
- Setting up a server: [Set up a Go server](../guide.md#set-up-a-go-server)
- The client interface and everything the simulated channel can do: [Platform SDK layer](../../../plugin/skills/grea-develop/references/平台SDK适配层.md) (Chinese)
- All rules for orders on the server, with default times: [Commands, transactions and receipts](../../../plugin/skills/grea-develop/references/服务器命令事务与回执.md#订单与支付回调) (Chinese)
- About the test game: [Purchase acceptance in a Player](../../../tools/unity/fixtures/platform-purchase/README.md) (Chinese)
