# Tutorial: the whole journey with Firefly Ferry

English | [简体中文](../教程.md)

Once you have a Unity project, how do you turn it into a game that you can release, update and investigate when something goes wrong? This tutorial goes the whole way with Firefly Ferry, the small game in this repository: change numbers, add a window, save progress, test automatically, sell something, go online, build and update.

![The main screen, the dock and a battle](../images/tutorial/game-en.jpg)

Firefly Ferry is a complete small game for portrait screens. You escort a ferry across a river at night, through ten battles, with upgrades, a market and an endless mode. Its code, pictures and tables were made for this project and nothing comes from another game. The sounds have [terms of their own](../../examples/firefly-ferry/README.md#素材) (Chinese) and are not free to use elsewhere.

## What you need

| What | For |
| --- | --- |
| [Git](https://git-scm.com/) and [uv](https://docs.astral.sh/uv/getting-started/installation/) | Everything |
| Unity 6000.7.1f1 | Everything |
| .NET 8 SDK; not needed if Unity is installed | Chapter 2 |
| macOS | The background tests in chapter 5 |
| Go 1.26 | Chapter 7 |
| Unity's Android module, and a device or an emulator | Chapters 8 and 9 |

It is enough to know a little C# and to have used the Unity editor. You need not have read anything else about GREA.

## Chapters

Chapters 3 to 5 build one thing together: a window called Journal. From chapter 6 on you can pick what interests you.

1. [Open it and play](tutorial/01-open-and-play.md): make the project and find your way around
2. [Change a table](tutorial/02-change-a-table.md): compute the difficulty before you play
3. [Add a window](tutorial/03-add-a-window.md): from the Prefab to the button
4. [Save progress](tutorial/04-save-progress.md): given once, and safe when the power fails
5. [Let it test itself](tutorial/05-let-it-test-itself.md): pressing buttons in the background, pictures, a restart
6. [Sell something](tutorial/06-sell-something.md): five ways to end a payment
7. [Go online](tutorial/07-go-online.md): sign-in, cloud saves, two devices
8. [Build for Android](tutorial/08-build-for-android.md): build, size, starting it on a device
9. [Update without a new package](tutorial/09-update-content.md): to some, to all, and back

All commands run in the folder of the GREA source. They were run in this order on an Apple M5 Pro with macOS, and the times in the text only stand for that computer. Most pictures show the game in Chinese; the game itself has both languages.

## What it leaves out

- Recovering a project from an original package. That is a different road; see the [user guide](guide.md#convert-a-cocos-package-to-unity).
- Sign-in, payment and advertising with a real channel. The sample simulates one, and the tutorial shows where a real one goes.
- iOS. The sample was not checked there.
