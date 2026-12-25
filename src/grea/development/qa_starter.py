"""The first test of a project, made from what its Player showed at startup.

The test only looks: it waits until the button that was there longest is on screen and takes a picture. It proves that
the runner, the background Player and the suite work together, and gives the project two small files to go on from.
"""

from pathlib import Path

from grea.contracts.qa_progression import CONTRACT
from grea.kernel.io import load, read, write_json

OUTLINE = "grea-steps-outline/1"
SCENARIO, SUITE = "first.json", "suite.json"
WAIT_SECONDS = 60
SHOWN = 12
SAVE_BYTES = 16 * 1024 * 1024
UNKNOWN_SAVE = "Library/Application Support/unknown/save.json"


def outline(path):
    """What the Player's screen offered, or None when nothing on it has a name."""
    if path is None or not Path(path).is_file():
        return None
    document = load(read(Path(path)))
    return document if isinstance(document, dict) and document.get("contract") == OUTLINE and document.get("roots") else None


def _save(home):
    """The one JSON or grea-save file the game wrote at startup. None when there is no such file, or several."""
    found = []
    for path in sorted((Path(home) / "Library").rglob("*")) if home else ():
        if not path.is_file() or path.is_symlink() or not 0 < path.stat().st_size <= SAVE_BYTES:
            continue
        # Unity and its services keep their own files next to the game's.
        if {"Unity", "Caches", "Preferences"}.intersection(path.relative_to(home).parts):
            continue
        try:
            raw = read(path).decode("utf-8")
            kind = "grea-save" if raw.startswith("grea-save:1\n") else "json"
            if isinstance(load((raw.split("\n", 2)[2] if kind == "grea-save" else raw).encode()), dict):
                found.append(dict(file=path.relative_to(home).as_posix(), format=kind))
        except (OSError, ValueError, IndexError):
            continue
    return found[0] if len(found) == 1 else None


def write(folder, seen, player, viewport, home=None):
    """Write the scenario and the suite; files that are there already belong to the project and stay."""
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    reachable = [row for row in seen.get("buttons", ()) if row["reachable"]]
    steady = min(reachable, key=lambda row: row["since"], default=None)
    root = steady["root"] if steady else seen["roots"][0]
    step = dict(root=root, label="游戏启动后出现界面", **({"visible": [steady["name"]]} if steady else {}),
                timeout=WAIT_SECONDS, assertSeconds=WAIT_SECONDS, captureViewport=True)
    save = _save(home)
    suite = dict(schemaVersion=1, contract=CONTRACT, profiles=dict(local="."),
                 runner=dict(app=str(player), save=save or dict(file=UNKNOWN_SAVE), player=dict(scenarioEnv="GREA_STEPS_SCENARIO"),
                             env=dict(GREA_VIEWPORT=viewport, GREA_STEPS_CAPTURE_DIR="{run}/captures", GREA_STEPS_RESULT="{run}/steps.json")),
                 cases=[dict(id="first", profile="local", seed="fresh", scenario=SCENARIO)])
    for name, document in ((SCENARIO, dict(id="first", steps=[step])), (SUITE, suite)):
        if not (folder / name).exists():
            write_json(folder / name, document)
        elif name == SUITE and (kept := load(read(folder / name))).get("runner", {}).get("app") != str(player):
            kept.setdefault("runner", {})["app"] = str(player)  # The Player was built again.
            write_json(folder / name, kept)
    names = [f"{row['name']}（{row['text']}）" if row["text"] else row["name"] for row in reachable]
    return dict(suite=str(folder / SUITE), buttons=list(dict.fromkeys(names))[:SHOWN], root=root, save=save)
