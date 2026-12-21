# GREA documentation

English | [简体中文](../README.md)

Turn a game package you are entitled to use into a Unity project you can keep developing, then develop, test and release it.

## Where to start

| What you want to do | Read this |
| --- | --- |
| Try it, about ten minutes | [Quick start](../../README.md#quick-start) |
| See whether it fits the package you have | [Supported sources](../../README.md#supported-sources), [What it cannot do](../../README.md#what-it-cannot-do) |
| Install it as a Codex or Claude plugin, or use it offline | [Installation and platforms](installation.md) |
| Do one particular job: convert, reskin, test, build | [User guide](guide.md) |
| Fix an error | [Troubleshooting](troubleshooting.md) |

## Understand the reasons

The topics explain what the problem is, why we solve it this way, what it costs and where it stops. They are useful without GREA too:

- [How Cocos maps to Unity](topics/cocos-to-unity.md)
- [Recovering C# from IL2CPP and WebAssembly: what works and what cannot](topics/code-recovery.md)
- [Recovering a package: what comes back and what does not](topics/recover-a-package.md)
- [Payments: never too little, never twice](topics/payment.md)
- [How to know that a conversion is right](topics/verify-a-conversion.md)
- [Testing a game without touching your mouse](topics/background-testing.md)
- [Updating content without a new package](topics/content-updates.md)
- [Saves that are not lost, can be upgraded and can be synchronised](topics/saves.md)

The [list of topics](topics/README.md) also shows what is planned.

## Build a complete game

![The main screen, the dock and a battle of Firefly Ferry](../images/tutorial/game-en.jpg)

The [tutorial](tutorial.md) goes the whole way with Firefly Ferry, the small game in this repository: change numbers, add a window, save progress, test automatically, sell something, go online, build and update. With Unity 6000.7.1f1 installed, one command in the folder of the GREA source makes its project. Open it in Unity and play:

```sh
uv run python examples/firefly-ferry/create.py --output outputs/firefly-ferry
```

## Reference and contributing

- [Interface and results](../接口与证据说明.md) (Chinese): for scripts and other programs
- [Roadmap](../路线图.md) and [Maintenance and releases](../维护与发布.md) (Chinese)
- [Contributing](../../CONTRIBUTING.md) and [Issues](https://github.com/konanw/GREA/issues)

Use GREA only with games and assets that you own or that their owner has allowed you to use. Every example and picture in this documentation was made for it.
