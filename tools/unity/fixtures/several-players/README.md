# Several players fixture

A meadow with three players, for end-to-end checks of `GreaStepPlayers.cs`: Mia is the Unity Player with a picture, Ben
and Cleo are `meadow/guest.py`, a small client of the game's own protocol. They wave, and they push a stone that falls
after six pushes and belongs to whoever pushed most. `meadow/server.py` is the server; it takes a free port and keeps its
database in the folder of the case, where `meadow/referee.py` reads what the server decided. `MeadowSteps` is the project
side: who this player is, which figures the game really shows, and what it tells about the stone and the connection.
Self-made, like everything here.

Build with Unity 6000.7.1f1 like [player-walk](../player-walk/README.md), from this folder and with `Meadow.app` as the
name; also copy `meadow/` beside `suite.json`. Then:

```sh
grea qa viewport-player --app "$E/Build/Meadow.app" --out "$E/Build/vp" --viewport 750x1334
grea qa progression-suite --manifest "$E/suite.json" --out "$E/results"
```

Expected: the seven `sound/` cases pass, and run at the same time without meeting each other; every `faulty/` case fails.

| Case | What happens | What is reported |
| --- | --- | --- |
| `sound/first`, `sound/second` | everybody comes, Mia waves once both see her, both wave back | nothing |
| `sound/walk` | Mia only follows the guide; the walk ends when both have waved | nothing |
| `sound/push`, `sound/push-again` | all three push; Cleo loses the connection in between, comes back and gets the stone | nothing |
| `sound/main-drops` | Mia, the one with the picture, loses the connection and comes back | nothing |
| `sound/no-server` | the same as `sound/push`, but nobody asks the server | passes, and says that the owner was only compared between the players |
| `faulty/unseen` | the server does not tell Ben that Cleo is there | ben never saw cleo |
| `faulty/quits` | Cleo's program ends after half a second | cleo ended with code 3; Mia's step stops at once instead of waiting |
| `faulty/mute` | Ben never waves | Mia's step: waiting for player ben to do waved, and what ben did last |
| `faulty/away` | Cleo never enters | cleo never wrote that it is in the game |
| `faulty/forgets` | pushes from before the lost connection do not count, so all three and the server say Ben | by the rules of this case the stone belongs to cleo |
| `faulty/lies` | all three are shown Mia, the server has Cleo | the wrong owner, for each of them |
| `faulty/mixes` | only Ben is shown Mia | ben was shown a wrong owner |
| `faulty/mixes-no-server` | the same, but nobody asks the server | the players were shown different owners |
| `faulty/resets` | Cleo comes back at the start and in full health | cleo came back with x 0, but the server has 6; the same for health |
| `faulty/vanishes` | whoever loses the connection is taken out at once | main and ben no longer saw cleo while it was away; it came back changed |
| `faulty/never-returns` | Cleo does not come back | cleo lost its connection and never came back |
| `faulty/idle-helper` | Ben does not push | stone-1 never fell; it was hit by cleo and main |
