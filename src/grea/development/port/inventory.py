"""List what each system of the original consists of, from its modules. Nothing of the original is executed.

Names of messages, tables and prefabs look different in every game, so the caller gives the patterns. What no system
claims is listed with its size: that is where a forgotten part of the game hides.
"""

import json
import posixpath
import re
from collections import Counter, defaultdict

from grea.contracts.port import FACTS, INVENTORY, PLAN, RULES_DOCUMENT
from grea.kernel.errors import fail
from grea.kernel.io import new_output, write_json
from .plan import document, matches


def rules(path):
    value = document(path, RULES_DOCUMENT, "PORT_RULES")
    compiled = {}
    for name in FACTS:
        compiled[name] = []
        for pattern in value.get("patterns", {}).get(name, []):
            try:
                compiled[name].append(re.compile(pattern))
            except re.error as error:
                fail("PORT_RULES", f"patterns.{name}", f"{pattern}: {error}")
            if compiled[name][-1].groups != 1:
                fail("PORT_RULES", f"patterns.{name}", f"{pattern}: exactly one group is needed, the name")
    return value, compiled


def _resolve(name, wanted, known):
    """The module an import means: as written, or relative to the importing module, with or without an ending."""
    folder = posixpath.dirname(name.split("://", 1)[-1])
    joined = posixpath.normpath(posixpath.join(folder, wanted))
    prefix = name.split("://", 1)[0] + "://" if "://" in name else ""
    for candidate in (wanted, prefix + joined, joined):
        for ending in ("", ".ts", ".js"):
            if candidate + ending in known:
                return candidate + ending
    return None


def build(modules, rules_path, output, project="."):
    """modules: rows with file, name, source and dependencies (names)."""
    wanted, patterns = rules(rules_path)
    groups = wanted.get("systems", {})
    rows, ignored = {}, 0
    for module in modules:
        name = module["name"]
        if matches(name, wanted.get("ignore", [])):
            ignored += 1
            continue
        if name in rows:
            fail("PORT_MODULES", name, "The same module was found twice; give each file of the package once")
        owners = [system for system, group in groups.items() if matches(name, group["modules"])]
        if len(owners) > 1:
            fail("PORT_RULES", name, "Claimed by more than one system: " + ", ".join(owners))
        rows[name] = dict(name=name, file=module["file"], characters=len(module["source"]), imports=module["dependencies"],
                          system=owners[0] if owners else None,
                          **{fact: sorted({found[1] for pattern in patterns[fact] for found in pattern.finditer(module["source"])})
                             for fact in FACTS})
    if not rows:
        fail("PORT_MODULES", str(rules_path), "No module is left to list")
    unused = [f"{system}: {pattern}" for system, group in groups.items() for pattern in group["modules"]
              if not any(matches(name, [pattern]) for name in rows)]
    users, edges = defaultdict(set), defaultdict(Counter)
    for row in rows.values():
        found = [_resolve(row["name"], name, rows) for name in row.pop("imports")]
        row["uses"] = sorted({name for name in found if name and name != row["name"]})
        for name in row["uses"]:
            users[name].add(row["system"])
            if row["system"] and rows[name]["system"] and rows[name]["system"] != row["system"]:
                edges[row["system"]][rows[name]["system"]] += 1

    systems = {}
    for system, group in groups.items():
        own = [row for row in rows.values() if row["system"] == system]
        systems[system] = dict(title=group["title"], modules=sorted(row["name"] for row in own),
                               characters=sum(row["characters"] for row in own), uses=dict(edges[system]),
                               **{fact: sorted({name for row in own for name in row[fact]}) for fact in FACTS})
    # A message has one owner. When several systems name it, a person decides; the draft leaves it out.
    named = Counter(name for system in systems.values() for name in system["messages"])
    contested = {name: sorted(key for key, system in systems.items() if name in system["messages"])
                 for name, count in named.items() if count > 1}
    free = [row for row in rows.values() if row["system"] is None]
    result = dict(
        contract=INVENTORY, status="ok", modules=len(rows), ignored=ignored, characters=sum(row["characters"] for row in rows.values()),
        systems=systems, contestedMessages=contested, patternsWithoutModule=unused,
        shared=sorted((dict(name=row["name"], characters=row["characters"], systems=sorted(filter(None, users[row["name"]])))
                       for row in free if len(set(filter(None, users[row["name"]]))) > 1), key=lambda row: (-len(row["systems"]), row["name"])),
        unassigned=sorted((dict(name=row["name"], characters=row["characters"], messages=len(row["messages"])) for row in free),
                          key=lambda row: (-row["characters"], row["name"])),
    )
    out = new_output(output, [rules_path])
    write_json(out / "inventory.json", dict(result, moduleRows=sorted(rows.values(), key=lambda row: row["name"])))
    summary = dict(contract=INVENTORY, status="ok", report=str(out / "inventory.json"), modules=len(rows), ignored=ignored,
                   systems={key: dict(modules=len(row["modules"]), characters=row["characters"], **{fact: len(row[fact]) for fact in FACTS})
                            for key, row in systems.items()},
                   contestedMessages=len(contested), shared=len(result["shared"]), unassigned=len(free),
                   unassignedCharacters=sum(row["characters"] for row in free), patternsWithoutModule=unused)
    if len(systems) >= 2:
        # Smallest and largest system that talk to the server: a first proposal, not a decision.
        order = sorted((key for key, row in systems.items() if row["modules"]), key=lambda key: (not systems[key]["messages"], systems[key]["characters"]))
        talking = [key for key in order if systems[key]["messages"]] or order
        pilots = list(dict.fromkeys((talking[0], talking[-1], *order)))[:2]
        if len(pilots) == 2:
            draft = dict(contract=PLAN, project=project, pilots=pilots, systems={
                key: dict(title=row["title"], phase=1, original=row["modules"], characters=row["characters"],
                          messages=[name for name in row["messages"] if name not in contested], config=row["config"],
                          code=[], prefabs={}, spec=f"specs/{key}.md", scenarios=[], dependsOn=[])
                for key, row in systems.items()})
            (out / "port.json").write_text(json.dumps(draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8", newline="\n")
            summary.update(draft=str(out / "port.json"), proposedPilots=pilots)
    return summary
