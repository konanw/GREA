# How a server makes a request count once

English | [简体中文](../../专题/一次请求只生效一次.md)

A player presses "Upgrade". The coins are gone, but the phone reports a network error. The player presses again, and pays again.

Nobody wrote wrong code. Networks are like this: **no answer does not mean that nothing happened.** Perhaps the request was lost on its way. Perhaps the server did the work and the answer was lost on its way back. To the client both look exactly the same.

Since it cannot tell, the client has only one choice: send it again. So the question becomes how a server makes sure that something is done once, however often it arrives. This topic explains it with the Go server of Firefly Ferry; the ideas do not depend on the language.

## Give every action a number

The heart of it is simple. The client makes a random number for each action and **keeps it when sending again**. When the server is done, it stores the number together with the result. This is called a receipt. When the same number arrives again, the server does nothing and returns the stored result.

```mermaid
sequenceDiagram
    participant Phone
    participant Server
    Phone->>Server: Action 7f3a: upgrade the lamp
    Note over Server: Take coins, upgrade, store receipt 7f3a
    Server--xPhone: Done (the answer is lost)
    Phone->>Server: Action 7f3a: upgrade the lamp
    Note over Server: There is a receipt, do nothing
    Server->>Phone: Done (the same as before)
```

You can watch it. This test starts the real server and sends the same upload 50 times at once:

```sh
cd examples/firefly-ferry/Server && go test -count=1 -run OneOperation -v ./internal/game
```

```text
50 times the same upload at once: 1 carried out, 49 answered from the receipt, save number and answers map[1:50]
the same number with other content: OPERATION_CONFLICT
a new number for the old save: SAVE_CONFLICT
```

It was carried out once, 49 were answered from the receipt, and all 50 answers are the same. The phone never needs to know which one it was.

The idea fits into one sentence. These are the places where it goes wrong.

## Four places where it goes wrong

### 1. The receipt must be saved with the change

Take the coins, then write the receipt, in two steps. If the server crashes in between, the coins are gone without a receipt, and the next attempt takes them again. In the other order it claims to have done something it never did.

The only right way is one database transaction for both: either both happen or neither does. The same holds for the coins, the goods, the ledger and the messages to other systems. All belong into this one transaction.

So a receipt cannot live only in memory or in a cache. It has to be in the same database as the player's data.

### 2. Two that arrive together

Look for a receipt; there is none; carry it out. If two identical requests arrive at the same moment, both find nothing, and it is done twice.

Lock the player first, then look. Actions of one player wait for each other, and different players do not disturb one another. The test above sends its 50 requests at the same time to check exactly this.

### 3. The same number, other content

A fault in the client may give two different actions the same number. If the server only looks at the number and returns the old result, the second action vanishes silently, and the player believes it worked.

So the receipt also stores a fingerprint of the content. The same number with another fingerprint is reported as an error: the `OPERATION_CONFLICT` in the output.

### 4. Remember refusals too

There were not enough coins, and the action was refused. The answer is lost, the player collects a reward meanwhile, and the client sends the request again. Now there is enough, and the coins are taken, although the player may have given up and bought something else.

For "the same number always gives the same result" to hold, a refusal by the rules needs a receipt as well. If the player really wants to try again, that is a new action with a new number.

## Half of the work is in the client

The best server does not help if the client makes a new number for every attempt. The client has three duties:

- **Write it down, then send it.** Number and content go into the local save first. If the game is closed while it waits, it can ask again after a restart with the same number.
- **Tell two failures apart.** "Could not connect" may be sent again freely. "Sent, but no answer" may be sent again too, but only with the same number.
- **Do not decide for the player.** When the result is unknown, say "still being confirmed", not "failed".

Firefly Ferry uploads its save this way. Before sending, it stores the number and the whole content on the device, and deletes them only after a clear answer.

## Numbers against repetition, versions against stale data

One problem is not solved by the number. Two devices use the same account. Device A changes the save; device B does not know and sends a change based on old data. These are two different actions with two numbers. Both are carried out, and the later one overwrites the earlier.

The solution is another number: a version. The server adds one with every change. The client says which version it was looking at, and if that is no longer the current one, it is refused. This is the `SAVE_CONFLICT` in the last line of the output.

| | Number of the action | Version |
| --- | --- | --- |
| Prevents | Doing one thing twice | Deciding on stale data |
| Made by | The client, at random | The server, counting up |
| When it does not match | Return the earlier result | Refuse, and let the client fetch the data first |

Some actions need no version. Giving 100 coins as a reward is right however many coins the player has. Insisting on a version would only stop rewards from arriving.

## How long to keep receipts

Keep them all, and the database grows forever. Delete them too early, and a late repetition counts as a new action.

By default the framework deletes a receipt only when it is older than 7 days **and** not among the latest 128 of this player. Both conditions must hold, so players who rarely come back keep their recent receipts.

One kind of action must never rely on receipts alone: delivering what was paid for. A payment channel may send its notification much later. For these, the player's own data has to remember forever that this order was delivered. See [Payments](payment.md).

A receipt contains only the result, not the player's data, so it is small.

## How to test it

Pressing through the game normally never meets these cases. You have to create them:

1. Send the same request dozens of times at once.
2. Cut the connection after the server has done the work and before it answers.
3. Close the client after sending, start it again and send once more.
4. Use the same number for other content.
5. Let two devices change the same version.

The framework has a set of tests for this, and every kind of database has to pass the same set:

```sh
cd tools/server-go/framework && go test -count=1 -run TestCommandSuiteSQLite -v ./testkit
```

## Trade-offs

- **Every change costs one more read and one more write.** For most games this does not matter. Things that happen thousands of times a second, such as movement, should not go this way; they may be lost anyway.
- **Actions of one player wait for each other.** Do not wait for another service inside an action, or everything behind it is blocked. Ask first, then enter.
- **It does not make several systems succeed together.** A transaction only covers its own database. To tell another service, note "to be sent" in the same transaction, send it until it is confirmed, and let the receiver remove duplicates in the same way.

## Limits

- The tests above ran on one computer with SQLite. The requests were sent at the same time, but real network delays were not simulated. The same set for MySQL needs a database of your own and was not run this time.
- It prevents repetition, not cheating. A changed client can send valid actions; the server has to check the rules.
- The battles of Firefly Ferry run on the device. The server only checks the format of a save and does not compute battles again.

## Read on

- Start the server of the sample: [Go online](../tutorial/07-go-online.md)
- Make a server from nothing: [Set up a Go server](../guide.md#set-up-a-go-server)
- The saves of two devices: [Saves](saves.md#3-two-devices)
- The meaning of every result code and what the client should do: [server commands, transactions and receipts](../../../plugin/skills/grea-develop/references/服务器命令事务与回执.md) (Chinese)
