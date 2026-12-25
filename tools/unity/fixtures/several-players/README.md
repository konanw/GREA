# Several players fixture

A meadow with three players, for end-to-end checks of `GreaStepPlayers.cs`: Mia is the Unity Player with a picture, Ben
and Cleo are `meadow/guest.py`, a small client of the game's own protocol. `meadow/server.py` is the server; it takes a
free port and keeps its database in the folder of the case. `MeadowSteps` is the project side: who this player is, and
which figures the game really shows. Self-made, like everything here.

Build with Unity 6000.7.1f1 like [player-walk](../player-walk/README.md), from this folder and with `Meadow.app` as the
name; also copy `meadow/` beside `suite.json`. Then:

```sh
grea qa viewport-player --app "$E/Build/Meadow.app" --out "$E/Build/vp" --viewport 750x1334
grea qa progression-suite --manifest "$E/suite.json" --out "$E/results"
```

Expected: the three `sound/` cases pass, and run at the same time without meeting each other; every `faulty/` case fails.

| Case | What happens | What is reported |
| --- | --- | --- |
| `sound/first`, `sound/second` | everybody comes, Mia waves once both see her, both wave back | nothing |
| `sound/walk` | Mia only follows the guide; the walk ends when both have waved | nothing |
| `faulty/unseen` | the server does not tell Ben that Cleo is there | ben never saw cleo |
| `faulty/quits` | Cleo's program ends after half a second | cleo ended with code 3; Mia's step stops at once instead of waiting |
| `faulty/mute` | Ben never waves | Mia's step: waiting for player ben to do waved, and what ben did last |
| `faulty/away` | Cleo never enters | cleo never wrote that it is in the game |
