# Layers for a large project

English | [简体中文](../../专题/大工程分层.md)

When a game is young, it does not matter where code goes. Half a year later, changing the damage of a skill means opening the script of the battle window. To test how a battle is settled you have to start the game and win one. Another way of saving touches forty files.

Layers are there to avoid this. They are often made to sound mysterious, but they answer a single question: **what is a piece of code allowed to know?** The example is Firefly Ferry, the sample game in this repository, a complete small game of about 4,700 lines without the framework and generated code.

## Five layers, one job each

| Layer | What it is for | Example in Firefly Ferry | Lines | May use Unity |
| --- | --- | --- | --- | --- |
| Rules (Domain) | How the world works | How a mist moves, how much a lamp's hit takes | 747 | No |
| Use cases (Gameplay) | What a player can do | Upgrade the lamp: is there enough money, take it, add a level, save | 500 | No |
| Services | Dealing with the outside | Save files, sounds, where assets come from | 385 | Yes |
| Interface (Presentation) | Showing and listening | Windows, buttons, the battle picture, effects | 2,854 | Yes |
| Composition (Bootstrap) | Connecting the others | At the start, make the save, the session and the main screen | About 200 | Yes |

(Without generated code. Content updates and online play are two optional parts besides.)

Rules and use cases are the easiest to confuse. The rules do not know that there is a "player" or a "save"; they only care about one battle. A use case takes care of an action from beginning to end, but does not know what the button looks like.

## Arrows point one way

```mermaid
flowchart TD
    B[Composition] --> P[Interface]
    B --> S[Services]
    P --> S
    P --> G[Use cases]
    S --> G
    G --> D[Rules]
    P --> D
```

The interface may call a use case, but not the other way round. Then how does a use case make the number of coins jump after an upgrade? It does not care. It only announces that the account has changed, and whoever is interested refreshes itself.

Another common puzzle: a use case has to save, but files belong to the services, and the arrow points the wrong way. The use case declares what it needs, and the service provides it:

```csharp
public interface IPlayerStore { PlayerState Load(); void Save(PlayerState state); }
```

The use case only knows this interface. In the real game the composition hands it one that writes a file. In a test it gets one that writes to memory, and can also pretend that the disk is full.

## Let the compiler guard it

Layers that only exist in a document last three months. Somebody is always in a hurry and adds a log line to the rules, or opens a window from a use case.

With Unity's assembly definitions the rule becomes a compiler error. Each layer is an assembly that names the ones it may refer to, and the rules and use cases also have "no engine references" switched on. We made two mistakes on purpose to see what happens.

Calling Unity's log from the rules:

```text
Assets/Game/Scripts/Domain/Battle/FerryGame.cs(9,56): error CS0103: The name 'UnityEngine' does not exist in the current context
```

Referring to the interface from a use case:

```text
Assets/Game/Scripts/Gameplay/GameSession.cs(6,13): error CS0234: The type or namespace name 'Presentation' does not exist in the namespace 'Ferry' (are you missing an assembly reference?)
```

No reviewer has to point it out, and nobody has to be the strict one. Whoever writes it knows within seconds.

Languages without assemblies can do something similar. [Tide Toys](https://github.com/konanw/GREA/tree/v2.9.0/examples/tide-toys), another sample game of ours, is written in TypeScript and has no such mechanism, so an automatic test fails when a file in `core` or `app` refers to the engine.

## What you get for it

Layers have no value in themselves. Their value is that the 1,247 lines that do not know Unity can run without it:

- **Fast tests.** The rules are tested without starting the game.
- **Simulation.** 25,000 battles take about 4 seconds, see [Tuning difficulty by simulation](tuning-by-simulation.md).
- **Replays.** When a player meets something strange, take the record and compute it again on your own computer, step by step.
- **Exchanging what is outside.** The local save became a cloud save without a change in rules or use cases.

The other way round: if your game needs none of these, you do not have to pay for layers.

## Where does this code go?

When in doubt, ask in this order:

1. Would it still be needed with a completely different interface? If not, it belongs to the interface.
2. Does it read files, use the network or look at the clock? Then it belongs to the services, behind an interface that the use case declares.
3. Does it change the player's account? Then it is a use case.
4. What remains is a rule.

Some common misunderstandings:

- **Whether a damage number is red or yellow is interface; whether it was a critical hit is a rule.** The rules say that it was critical, and the interface picks the colour.
- **Whether a button can be pressed** is answered by the use case; the interface only turns it grey. If the interface decides, the next entrance to the same action forgets the check.
- **What is in a table belongs to the rules; reading the file belongs to the services.**

## How fine

Finer is not better. Firefly Ferry has no assembly for each feature, and its use cases are only 7 files. Every assembly adds references to maintain and time to compile.

A sensible order: first separate what knows the engine from what does not; this cut brings the most. Then separate the composition. Split a layer by feature only when it is so large that two people keep changing the same files.

A small game by one or two people over a few weeks needs two layers: the rules, and everything else.

## When it is already a mess

Do not stop everything to rewrite it. Whenever you change a feature, move the rules of that feature out:

1. Write a few tests for what it does now, even if they need the game to run.
2. Move the computing part into a function that does not know the engine, and let the interface call it.
3. Add tests for it that need no game.
4. When enough has been moved, make an assembly and switch on "no engine references". From then on it only goes forward.

Settling battles, upgrades and the shop are the easiest to begin with, because they have little to do with the picture. Leave real-time battles for last.

## Limits

- Assemblies stop references, not misplacement. The compiler does not mind a rule inside the interface; that still takes a review.
- Reflection can get around it.
- Passing data back and forth takes more code. Watch the cost of anything that is called thousands of times per frame.
- The line counts and errors come from Firefly Ferry alone, which is not large. Larger projects also have to divide modules from each other, which this topic does not cover.

## Read on

- Add a feature and get a feeling for where code goes: [Save progress](../tutorial/04-save-progress.md)
- Where each layer is in the sample: [the code of Firefly Ferry](../../../examples/firefly-ferry/README.md#代码在哪里) (Chinese)
- The complete rules, including lifetimes and scenes: [layers and contracts](../../../plugin/skills/grea-develop/references/Unity代码分层与生成契约.md) (Chinese)
- Bringing layers into a converted project: [layers for an exported project](../../../plugin/skills/grea-develop/references/整包导出工程的分层架构.md) (Chinese)
