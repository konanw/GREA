# 7. Go online

English | [简体中文](../../教程/07-联网.md)

So far progress is on one device only, and a new phone starts from nothing. In this chapter you start the sample's server, put the save in the cloud, and see what happens when two devices both have new progress.

You need Go 1.26, and the network for the first run. The project must have been made with `--online` in chapter 1.

## Start the server

```sh
uv run python examples/firefly-ferry/serve.py --project outputs/my-ferry
```

```text
The server runs at http://127.0.0.1:59283. Press Play in Unity and go online with the cloud on the main screen. Ctrl+C ends the server.
```

The port is different each time; you need not remember it. The program writes the address into `LocalServer.json` of the project, where the game looks when it starts, and removes the file when it ends. Leave it running and use another terminal for other work.

## Switch on the cloud

Press Play. There is a new Cloud button on the right of the main screen. Open it and press the button Go online. After a few seconds it says "In sync".

![The cloud window, a choice between two saves, and the ranking](../../images/tutorial/online.jpg)

Try it without a network: end the server with Ctrl+C and go on playing. The game works as before, and the Cloud button shows a red dot. Start the server again and press Play, and your progress is uploaded by itself.

Going online is optional in this game. It is much easier to add a server to a game that can be finished without one than the other way round.

## Two devices

When one account is used on two devices, there are two cases:

- **Only one has new progress.** The other follows the next time it starts. The player notices nothing.
- **Both have new progress.** No algorithm can decide for the player which one to keep. The game shows the levels, stars and time of both and lets the player choose. The other one is kept as a backup.

Merging automatically sounds cleverer and is dangerous: if the coins of both are added up, players soon learn to make money with two phones.

One thing is not part of the choice: what was bought. The server records every order, and whatever is missing in the chosen save is delivered.

This goes through all of it with a real server, including lost connections, restarts, a payment made twice and the ranking:

```sh
uv run python examples/firefly-ferry/acceptance.py --output outputs/ferry-online-test --only online
```

## What is in the server

The code is in `examples/firefly-ferry/Server`. What every game needs, such as sign-in, orders and safe retries, comes from GREA's Go framework. The sample itself has only three files:

| File | Content |
| --- | --- |
| `api/ferry/v1/ferry.proto` | The messages between client and server |
| `internal/game/module.go` | Storing and reading the save, and matching products with orders |
| `internal/game/ranking.go` | The ranking |

Its rules can be tested without the game:

```sh
cd examples/firefly-ferry/Server && go test ./...
```

## Before a release

- Sign-in and payment are answered by a simulated platform. Connect a real channel and check both on the server.
- Data is in files on this computer. For a release use MySQL and Redis; see [Set up a Go server](../guide.md#set-up-a-go-server).
- **It does not stop cheating.** Battles run on the phone and the client reports the save and the results; the server only checks their form and range. That is acceptable for a game people play alone. If players fight or trade with each other, the server has to compute the rules.

Next: [Build for Android](08-build-for-android.md).
