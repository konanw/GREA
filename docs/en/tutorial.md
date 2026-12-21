# Tutorial: the whole journey with Firefly Ferry

English | [简体中文](../教程.md)

> **The text is not written yet.** The sound and effects of the sample game are being finished; the chapters below follow after that. Until then, read [the sample's own notes](../../examples/firefly-ferry/README.md) (Chinese); every step in them works.

Firefly Ferry is the small portrait game in this repository: you escort a ferry across a river at night. It has ten battles, progression, a shop and an endless mode. Everything in it was made for this example and nothing comes from a real game, so you can change whatever you like; [its description](../../examples/firefly-ferry/README.md#素材) (in Chinese) says how the sound files may be used. The tutorial uses it to answer one question: once you have a Unity project, how do you turn it into a game that you can release, update and investigate when something goes wrong?

## What you need

- Unity 6000.7.1f1 and [uv](https://docs.astral.sh/uv/getting-started/installation/)
- Go 1.26 for the online chapter
- Unity's Android module for the Android chapter

## Outline

Every chapter starts from something that runs and ends with a result you can see.

| Chapter | What you do | What you see | Read now |
| --- | --- | --- | --- |
| 1. Open it and play | Create the project, find your way around the folders and the five code layers | The first level won in the editor | [Opening it](../../examples/firefly-ferry/README.md#打开) |
| 2. Change a table | Raise a crew member's attack, check the table, compute the difficulty before you play | The win rate moves with the number | [Change a table](../../examples/firefly-ferry/README.md#改一张表看到变化) |
| 3. Add a window | Make a Prefab and a script and connect them to the home screen | A button opens your own window | [Where the code is](../../examples/firefly-ferry/README.md#代码在哪里) |
| 4. Save progress | How one action is saved, undone when saving fails, and how old saves are upgraded | Old progress survives a new save format | Same as above |
| 5. Let it test itself | Write click steps, run them in the background, take pictures and check them | The game plays itself without using your mouse | [Test a game automatically](guide.md#test-a-game-automatically) |
| 6. Sell something | Products, a test channel, delivery after a lost connection | Paid, cut off, restarted, delivered once | [Payments](topics/payment.md) |
| 7. Go online | Start the Go server, sign in, save to the cloud, rank players | Two devices show the same progress | [Online play](../../examples/firefly-ferry/README.md#联网) |
| 8. Build for Android | Build, check the size, start it on a device | An APK you can install | [Build for Android and iOS](guide.md#build-for-android-and-ios) |
| 9. Update without a new package | Send it to 5% of the players, then to all, or take it back | An old package shows new content | [Update the assets of a released game](guide.md#update-the-assets-of-a-released-game) |

## What it leaves out

- Recovering a project from an original package. That is a different road; see the [user guide](guide.md#convert-a-cocos-package-to-unity).
- Sign-in, payment and advertising with a real channel. The sample simulates the channel; the text will show where a real one goes.
