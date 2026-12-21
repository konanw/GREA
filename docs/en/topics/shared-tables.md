# Tables: define once, use on both sides

English | [简体中文](../../专题/配置表两端共用.md)

The shop shows a price of 6, and the payment asks for 60. After a long search it turns out that client and server each have a price table, and last week only one of them was changed.

Problems like this are not difficult, but they keep coming back, and are usually found after release. This topic shows how to make them impossible: one table, one definition of its format, and the code that reads it generated for both sides. The example is Firefly Ferry, the sample game in this repository, which has nine tables.

## Three things to keep apart

A table really consists of three things that are often mixed:

| | What it is | Who changes it |
| --- | --- | --- |
| Data | The attack of the lampkeeper is 26 | Designers, every day |
| Format | The attack is a whole number, at least 1, and required | Programmers, now and then |
| Reading code | Turns the file into objects of the program | Nobody; it is generated |

In many projects the format only exists inside the reading code, written twice, once on each side. Then there is no single answer to "may the attack be a fraction?" The client reads a fraction, the server a whole number, and the difference shows up when a battle is settled.

Write the format into a file of its own, and the other two have something to rely on: data is checked against it, and code is generated from it.

```mermaid
flowchart LR
    S[Format] --> C[Check the data]
    D[Tables, JSON] --> C
    S --> CS[Generated C# code]
    S --> GO[Generated Go code]
    D --> CL[Client]
    D --> SV[Server]
    CS --> CL
    GO --> SV
```

## What goes into the format

The smallest example is a shop whose prices must be at least 1:

```json
"price": {"type": "integer", "minimum": 1}
```

Beside types and ranges, two other rules are the most useful:

- **Only these values.** The attack pattern must be `beam`, `net`, `arrows` or another known one; `arrow` is wrong.
- **It must refer to something that exists.** Every enemy that appears in a level must be in the table of enemies.

The second deserves the most attention. References between tables are what people get wrong most easily and see least.

## What the check catches

We made six deliberate mistakes in the tables of Firefly Ferry and ran the check:

```sh
uv run python examples/firefly-ferry/config.py --project PROJECT
```

```text
/crew/0/attack REQUIRED_MISSING Required property is missing
/crew/0/atack UNKNOWN_FIELD Unknown property is not allowed
/crew/1/attack TYPE_MISMATCH Value has the wrong JSON type
/crew/2/pattern ENUM_VALUE Value is outside the declared enum
/levels/1/power NUMBER_RANGE Number violates minimum
/levels/0/waves/0/mist FOREIGN_KEY_MISSING Reference does not resolve
```

The first two lines are the same mistake: `attack` was written `atack`. So it caught five of six: a misspelled field, a number written as text, an attack pattern that does not exist, a health of 0, and an enemy that does not exist. The whole check takes less than a second.

The one it missed is a price changed from 180 to 18. That is a valid number within the range, and no check of the format can know that it is wrong. For mistakes like this you need other means: reading the changes, or [running a simulation](tuning-by-simulation.md) to see whether difficulty or income jumps.

Look at how a mistake is reported. `/levels/0/waves/0/mist` says directly that it is the enemy of the first wave in the first level. A designer can correct it without asking a programmer.

## Why a misspelled field must be an error

Many libraries ignore fields they do not know. Then `atack` is ignored, `attack` gets the default value 0, and the lampkeeper never does any damage again, without a word.

So turn the rule around: **an unknown field is an error, and so is a missing one.** If a default is needed, write it into the format. Do not let the reading code fill it in silently.

## Generate the code instead of writing it

```sh
uv run grea config schema-generate --schema examples/config/shop.schema.json --output outputs/shop-config
```

This writes both C# and Go:

```csharp
public sealed class ShopConfig_itemsItem {
    public int Id { get; set; }
    public string Name { get; set; }
    public int Price { get; set; }
}
```

```go
type ShopConfig_itemsItem struct {
	Id int32 `json:"id"`
	Name string `json:"name"`
	Price int32 `json:"price"`
}
```

(The attributes of the C# version are left out here.) The gain is more than a few lines saved:

- When the format changes and the code does not follow, compiling fails, not running.
- The editor points at a misspelled field at once.
- Both sides agree on the width of numbers, required fields and ranges. When the generated Go code reads a table with a price of 0, it refuses and names the place, with the same conclusion as the check.

Do not edit generated files. Say so at their beginning, and let an automatic test compare them with the format. Firefly Ferry does this every time `config.py` runs.

## Both sides really read the same data

Even with one format, two copies of the data drift apart. So keep one copy. The table of products in Firefly Ferry, `store.json`, goes into the client's package, and the server takes the same file when it starts. There is no second one to forget.

One difference remains after release: the server has the new table, and the player still has the old package. The solution is a version number computed from the tables, which the client sends with every action. If it does not match, the server tells the client to update first instead of settling with two price lists.

## Data players must not see

Players can open every table in the package. Odds, hidden events and the beginnings of redeem codes do not belong there.

Mark them in the format as "server only" and let the build make two versions: a complete one for the server, and one without these fields for the client. Do not keep two tables by hand; that leads back to the beginning.

We tried it with a table of two chests, with the chance of something rare marked as server only. We built it three times and compared the versions:

| Change | Client version | Server version |
| --- | --- | --- |
| Original | 85365c4e | 75696d8b |
| Only the chance | 85365c4e (the same) | efb61531 |
| Then the price | 3e894ff6 | 6e798d52 |

When only the chance changed, the client's file did not change by a single byte. Players need no update and cannot tell that you changed anything. This uses another way to write the format (protobuf), with the command `grea server config-build`. It suits games with a real server.

## What to edit with

- **JSON in the repository**: you see line by line who changed what, and can merge and go back. Designers are not used to it.
- **Excel**: convenient, but two people cannot change it at the same time, and changes are invisible.

A good compromise is to use Excel only as an editor: export from JSON, edit, import again, and keep nothing but JSON in the repository. The protobuf way above has such an export and import.

## Trade-offs

- **One more step.** A new field begins with the format. For a small project with a single table this is slower than writing code. With more than five tables, or with a server, it soon pays off.
- **The stricter the check, the more often the format changes.** Do not make ranges too tight. "At least 1" is enough for an attack; "1 to 100" has to be changed next month.
- **Designers must be able to run the check themselves.** If only programmers can, it will be skipped.

## Limits

- The check of the format covers shapes and references, not whether numbers make sense.
- It only checks references that the format names. A number hidden in a text, such as "unlocks level 12", is not found.
- The JSON way does not split off server-only fields; use the protobuf way for that.
- The generated C# needs Newtonsoft Json by default. Projects with the GREA framework can do without it.

## Read on

- Change a table step by step: [Change a table](../tutorial/02-change-a-table.md)
- Commands and options: [Manage configuration tables](../guide.md#manage-configuration-tables)
- A complete format: [`game.schema.json`](../../../examples/firefly-ferry/Project/Tools/Config/game.schema.json)
- Server-only fields, Excel, and comparing versions: [configuration for server and client](../../../plugin/skills/grea-develop/references/服务器与客户端配置表.md) (Chinese)
