# Recovering C# from IL2CPP and WebAssembly: what works and what cannot

English | [简体中文](../../专题/恢复CSharp代码.md)

The project is lost and only an installation package is left. Can you get the code back? You can get C# that people can read and whose behaviour can be checked method by method. You cannot get the original source. This topic explains the difference, and how to judge whether the result is right.

Use this only for games that you own or that their owner has allowed you to use.

## First see what form the code has

All of these are Unity games, but the difficulty is very different:

| In the package | Usually found in | Difficulty |
| --- | --- | --- |
| `Assembly-CSharp.dll` | Packages with the Mono backend | Low. The intermediate code keeps almost all structure; open it with ILSpy |
| `libil2cpp.so` and `global-metadata.dat` | Android packages with IL2CPP | High. The C# has become ARM64 machine code |
| `.wasm` and metadata | Web builds and mini-games | High. Like the previous one, with WebAssembly instructions |

The last two are the same road. Unity translates C# to C++ and gives it to an optimising C++ compiler. Every step loses something, and nothing records what was lost.

## What is left and what is gone

IL2CPP has to support reflection, so names are not lost. They are in the metadata file:

| Still there | Gone |
| --- | --- |
| Names of classes, methods, fields and parameters | Names of local variables, comments |
| Types and positions of fields, inheritance | How an `if` or a `for` was written |
| The contents of strings | Small methods that the compiler merged into their callers |
| The entry address of every method | Methods that were unused and stripped |

With the left column, recovery is not guesswork. Machine code says "read 4 bytes at offset 24 of this object"; the field table says that is `this.hp`. Most of the work is finding such a reason for every address and every register.

## An example you can check yourself

The three functions below were written for this topic, compiled to ARM64 with a C compiler that optimises for size, and given to GREA's translator. They have no metadata, so the parameters appear as `p0` and `p1`; in a real package they have their original names.

**Damage, at least 1:**

```c
int Damage(int attack, int defense) { int d = attack - defense; if (d < 1) d = 1; return d; }
```

```csharp
return (int)((((@p0 - @p1) > 1) ? (uint)((@p0 - @p1)) : (0u + 1u)));
```

The meaning is the same and the form has changed. The compiler replaced the `if` with one select instruction. The name `d` is gone. And `1` became `0u + 1u`, because that is what the instruction does: zero plus one.

**Pay, unless there is too little money:**

```c
int Pay(int coins, int price, int count) {
    int cost = price * count;
    if (coins < cost) return coins;
    return coins - cost;
}
```

```csharp
return (int)((uint)((uint)(@p0) - ((@p0 < (@p2 * @p1)) ? 0u : (uint)((@p2 * @p1)))));
```

Two `return` statements became one: "subtract the total, or subtract 0 if there is too little". The reader has to work out that this checks a balance.

**Divisible by 3:**

The source says `i % 3 == 0`. The machine code has no division. The compiler multiplies by 2863311531 and shifts right by 33 bits, because multiplication is much faster. The recovered code has the same multiplication:

```csharp
(uint)((ulong)((ulong)((ulong)(v4) * (ulong)(2863311531u)) >> (int)(33UL)))
```

The result is correct, but nobody wants to maintain it. To turn it back into `/ 3`, somebody has to recognise the number.

The machine code and the results are in a test of the repository, which you can run:

```sh
uv run python -m pytest -q tests/repository/test_topic_examples.py
```

## Why a gap is better than a guess

Each method can end in three ways: it is recovered; it is not, and you know why; or something plausible was written. The third is the worst. It compiles, it runs, and it is wrong where you will not look.

GREA's rule is that every read, write and call needs a reason. Without one it stops there and says why. Common reasons are:

- the target of a call is decided at run time, and static analysis cannot tell which method it is;
- the type of a piece of memory matches no registered field;
- an instruction or a form of loop is not supported yet.

This makes the coverage look worse, but an empty method tells you plainly that a person has to write it. For WebAssembly, recovery can also write a method body that lacks only a few instructions. The missing places throw an exception; they are never skipped in silence.

## How to know that it is right

Compiling proves nothing. A useful check gives both sides the same exercise:

```mermaid
flowchart LR
    I[The same input] --> A[Original machine code<br/>run in an emulator]
    I --> B[Recovered C#<br/>compiled and run]
    A --> C{Return value and written fields<br/>equal bit for bit?}
    B --> C
    C -->|yes| Y[Equal for this input]
    C -->|no| N[Find the first difference, correct the rule]
```

"Bit for bit" matters. A last-digit difference in a floating-point number is invisible on screen, but battle replays and checks on the server go apart from there.

The check has limits. It covers only the inputs that were tried; branches that were not reached remain unknown. The emulator has no Unity in it, so for calls into the engine it can compare what was passed, not what the engine did with it.

## How to read coverage

In one test package (Unity 2021.3, ARM64) GREA recovered 94.73% of the methods. The number stands for that package only. It also counts methods, not importance: a one-line method that reads a field and a battle loop of several hundred lines each count as one.

Better questions about your own result are:

1. Which methods are missing on the way through start, sign-in, battle and result?
2. Which kinds of reason come up most? One kind often blocks a large number of methods.
3. How many missing methods belong to third-party libraries? Use the original library instead of recovering them.

## What to do afterwards

Treat the result as a manual, not as the code of the new project. There are two sensible uses:

- **Put it back into the project**: connect the original windows and scripts first, get it running, then replace missing methods one by one.
- **Rewrite from it**: understand the rules feature by feature, write them with your own layers and names, and compare numbers against the recovered code.

The second is slower at first and less work in the long run. Either way, do not add features directly to recovered code. Later you could not tell the original behaviour from your own.

## What cannot be done

- **The source cannot be restored.** Comments, local names, the division into files and stripped methods are not in the package.
- **Only version 29 metadata is supported**, which is Unity 2021.3 and its neighbours; newer versions fail at the first step. For Unity mini-games, assets and script fields can be recovered, but not method bodies.
- **Protection is not bypassed.** If metadata was altered or encrypted, GREA does not try to break it.
- **The server is not included.** Its code is not in the client.
- Only the three examples above were run for this topic. The whole process needs your own package; the steps are linked below.
- Cocos games are written in JavaScript and are a different case: the code is readable already, and the difficulty lies in rules and numbers. See [How Cocos maps to Unity](cocos-to-unity.md#the-hidden-part-order-and-numbers).

## Read on

- Step by step: [Recover C# code](../guide.md#recover-c-code)
- All rules for ARM64 and how results are compared: [IL2CPP method bodies to C#](../../../plugin/skills/grea-recover/references/IL2CPP方法体转CSharp.md) (Chinese)
- WebAssembly: [Exporting and compiling every candidate](../../../plugin/skills/grea-recover/references/WASM全范围候选与全量编译.md) and [Gaps and reviewed bodies](../../../plugin/skills/grea-recover/references/WASM方法缺口与审阅回写.md) (Chinese)
