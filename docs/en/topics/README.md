# Topics

English | [简体中文](../../专题/README.md)

Each topic explains one problem: what makes it hard, the idea behind the solution, the trade-offs and what cannot be done. For exact options see the [user guide](../guide.md) and the command reference. The complete rules that Codex and Claude work with are in [`plugin/skills/`](../../../plugin/skills) (Chinese).

## You have an old game

- [Taking over an old project without documents](taking-over-a-project.md): what to look at first, how to estimate the work, and when rewriting is cheaper than repairing
- [Recovering a package: what comes back and what does not](recover-a-package.md): our own game as the answer sheet, compared item by item
- [How Cocos maps to Unity](cocos-to-unity.md): positions and components are easy; text, animation and order of execution are not
- [Recovering C# from IL2CPP and WebAssembly: what works and what cannot](code-recovery.md): what is left in machine code, and how to know that the result is right
- [How to know that a conversion is right](verify-a-conversion.md): a project that opens is not yet correct; which defects report nothing, and in which order to look for them
- [Skeleton animation and effects after a conversion](animation-and-effects.md): why Spine data must be upgraded, why particles can only be approximated, and how to compare without being fooled
- [Reskinning: replace every asset without breaking the interface](reskinning.md): listing assets, keeping sizes and borders, and finding originals that were missed

## A game you can maintain

- [Layers for a large project](layers.md): what rules, use cases, services, interface and composition are each for, and how assemblies stop wrong references
- [Tables: define once, use on both sides](shared-tables.md): checking tables against a format and generating the C# and Go code that reads them
- [Saves that are not lost, can be upgraded and can be synchronised](saves.md): power cuts, old versions, and two devices with new progress
- [Tuning difficulty by simulation instead of feel](tuning-by-simulation.md): with rules separated from the picture, thousands of battles take seconds
- [Testing a game without touching your mouse](background-testing.md): a virtual pointer, pictures rendered in the background, and steps and checks that do not break easily

## Release and operation

- [First download and loading of a mini-game](first-download.md): what belongs in the first package, what loads during play, and how to measure size and time
- [Updating content without a new package](content-updates.md): splitting and versioning assets, releasing to a share of the players, and stepping back from broken content
- [Payments: never too little, never twice](payment.md): connections lost after paying, repeated notifications, paying twice
- [How a server makes a request count once](exactly-once.md): operation numbers, receipts, versions and transactions; why a retry does not charge or give twice

If you miss a subject, say so in an [issue](https://github.com/konanw/GREA/issues).
