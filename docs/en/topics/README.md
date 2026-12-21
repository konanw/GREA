# Topics

English | [简体中文](../../专题/README.md)

Each topic explains one problem: what makes it hard, the idea behind the solution, the trade-offs and what cannot be done. For exact options see the [user guide](../guide.md) and the command reference. The complete rules that Codex and Claude work with are in [`plugin/skills/`](../../../plugin/skills) (Chinese).

## Written

- [How Cocos maps to Unity](cocos-to-unity.md): positions and components are easy; text, animation and order of execution are not
- [Recovering C# from IL2CPP and WebAssembly: what works and what cannot](code-recovery.md): what is left in machine code, and how to know that the result is right
- [Recovering a package: what comes back and what does not](recover-a-package.md): our own game as the answer sheet, compared item by item
- [Payments: never too little, never twice](payment.md): connections lost after paying, repeated notifications, paying twice
- [How to know that a conversion is right](verify-a-conversion.md): a project that opens is not yet correct; which defects report nothing, and in which order to look for them
- [Testing a game without touching your mouse](background-testing.md): a virtual pointer, pictures rendered in the background, and steps and checks that do not break easily
- [Updating content without a new package](content-updates.md): splitting and versioning assets, releasing to a share of the players, and stepping back from broken content
- [Saves that are not lost, can be upgraded and can be synchronised](saves.md): power cuts, old versions, and two devices with new progress

## Planned

In order of value to readers; the first ones come first.

1. **Tuning difficulty by simulation instead of feel**: with rules separated from the picture, hundreds of battles take seconds.
2. **How a server makes a request count once**: operation numbers, receipts, versions and transactions; why a retry does not charge or give twice.
3. **Tables: define once, use on both sides**: checking tables against a schema and generating the C# and Go code that reads them.
4. **First download and loading of a mini-game**: what belongs in the first package, what loads during play, and how to measure size and time.
5. **Layers for a large project**: what rules, use cases, services, interface and composition are each for, and how assemblies stop wrong references.
6. **Reskinning: replace every asset without breaking the interface**: listing assets, keeping sizes and borders, and finding originals that were missed.
7. **Skeleton animation and effects after a conversion**: why Spine data must be upgraded, why particles can only be approximated, and how to compare with a recording.
8. **Taking over an old project without documents**: what to look at first, how to estimate the work, and when rewriting is cheaper than repairing.

If you want one of these sooner, or miss a subject, say so in an [issue](https://github.com/konanw/GREA/issues).
