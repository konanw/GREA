"""Hold the facts of a project against its budget, and name for everything over it what it comes from."""
from collections import defaultdict
from fnmatch import fnmatchcase

from jsonschema import Draft202012Validator

from grea.contracts.scene_budget import CONTRACT, LIMITS, RULES, SCHEMA
from grea.kernel.errors import fail
from grea.kernel.io import load, read, safe

MB = 1024 ** 2
NAMED = 6    # contributors told for one finding


def _over(base, more):
    return {**base, **{key: _over(base[key], value) if isinstance(value, dict) and isinstance(base.get(key), dict) else value for key, value in more.items()}}


def read_budget(path=None, platform=None):
    """The budget of one platform: the general limits, then those of the platform, then those of each group."""
    document = load(read(safe(path))) if path else dict(contract=CONTRACT)
    if error := next(Draft202012Validator(SCHEMA).iter_errors(document), None):
        fail("SCENE_BUDGET", ".".join(map(str, error.absolute_path)) or "$", error.message)
    platform = platform or document.get("platform") or fail("SCENE_BUDGET", "platform", "Name the platform in the budget or with --platform; every platform has a budget of its own")
    own = document.get("platforms", {}).get(platform, {})
    limits = _over(_over(LIMITS, document.get("limits", {})), own.get("limits", {}))
    return dict(platform=platform, limits=limits, packing=own.get("packing"), scenes=document.get("scenes"), prefabs=document.get("prefabs"), exclude=document.get("exclude", []),
                groups=[dict(row, limits=_over(limits, row["limits"])) for row in document.get("groups", ())], allowed=document.get("allowed", []),
                project=document.get("project", "."), source=str(path) if path else None)


def matches(path, patterns):
    return any(fnmatchcase(path, pattern) for pattern in patterns)


class Judge:
    def __init__(self, budget, textures):
        self.budget, self.textures, self.found = budget, textures, []

    def limits(self, path):
        group = next((row for row in self.budget["groups"] if matches(path, row["match"])), self.budget)
        return group["limits"]

    def say(self, rule, subject, path, value, limit, items=(), **more):
        """Keep a finding when ``value`` is over ``limit``. ``items`` are (name, amount, extra words). The greatest are told
        first; of materials those that are used least, because they are the ones to do without."""
        if limit is None or value <= limit:
            return
        items = sorted(items, key=lambda row: (row[1] if rule == "materials" else -row[1], row[0]))
        self.found.append(dict(rule=rule, subject=subject, path=path, value=value, limit=limit, count=len(items),
                               items=[dict(name=name, amount=amount, **(dict(what=what) if what else {})) for name, amount, what in items[:NAMED]], **more))

    # ---------- scenes ----------

    def scene(self, facts, picture):
        path, parts, limit = facts["path"], facts["parts"], self.limits(facts["path"])["scene"]
        say = lambda rule, value, most, items=(), **more: self.say(rule, "scene", path, value, most, items, **more)
        say("triangles", sum(part["triangles"] for part in parts), limit["triangles"], together(parts, "triangles"))
        say("draws", sum(part["draws"] for part in parts), limit["draws"], together(parts, "draws"))
        say("materials", len(facts["materials"]), limit["materials"], [(one["name"], one["uses"], "") for one in facts["materials"]])
        rows = [self.textures[name] for name in facts["textures"] if name in self.textures]
        say("texture-memory", round(sum(row["bytes"] for row in rows) / MB, 1), limit["textureMB"],
            [(row["path"], round(row["bytes"] / MB, 2), f"{row['width']}x{row['height']} {row['format']}") for row in rows])
        say("lights", len(facts["lights"]), limit["lights"], [(row["name"], 1, "") for row in facts["lights"]])
        casters = [part for part in parts if part["casts"] and not part["clear"] and part["triangles"]]
        say("realtime-shadows", sum(row["shadows"] for row in facts["lights"]), limit["shadowLights"], together(casters, "triangles"),
            lights=[row["name"] for row in facts["lights"] if row["shadows"]], casters=len(casters), again=sum(part["triangles"] for part in casters))
        effects = [(row["effect"], 1, row["name"]) for row in facts["effects"]] + [(name, 1, "") for name in picture["features"]]
        say("effects", len(effects), limit["effects"], effects)
        say("transparent", sum(part["clear"] for part in parts), limit["transparent"], together([part for part in parts if part["clear"]], "draws"))
        say("particles", sum(part["particles"] for part in parts), limit["particles"], together([part for part in parts if part["particles"]], "particles"))
        heavy = self.limits(path)["object"]["lodFrom"]
        if heavy is not None:
            alone = [part for part in parts if part["triangles"] >= heavy and not part["simpler"]]
            say("without-lod", len(alone), limit["withoutLod"], together(alone, "triangles"), heavy=heavy)

    # ---------- Prefabs and meshes ----------

    def meshes(self, facts):
        """Single meshes over the limit, wherever they stand. Returns their triangles, so that no Prefab is blamed a second time."""
        places = defaultdict(list)
        for row in facts:
            for part in row["parts"]:
                if part["mesh"] and part["kind"] == "mesh":
                    places[part["mesh"]].append((row["path"], part))
        blamed = {}
        for mesh, rows in places.items():
            path, name, count = mesh.rsplit(":", 1)[0], rows[0][1]["name"].rsplit("/", 1)[-1], rows[0][1]["triangles"]
            most = self.limits(path)["object"]["triangles"]
            if most is not None and count > most:
                blamed[mesh] = count
                self.say("triangles", "mesh", path, count, most, [(f"{place}: {part['name']}", count, "") for place, part in rows], name=name)
        return blamed

    def prefab(self, facts, blamed):
        path, parts, limit = facts["path"], facts["parts"], self.limits(facts["path"])["object"]
        triangles = sum(part["triangles"] for part in parts)
        rest = triangles - sum(part["triangles"] for part in parts if part["mesh"] in blamed)
        if limit["triangles"] is not None and rest > limit["triangles"]:
            self.say("triangles", "prefab", path, triangles, limit["triangles"], together(parts, "triangles"))
        self.say("materials", "prefab", path, len(facts["materials"]), limit["materials"], [(one["name"], one["uses"], "") for one in facts["materials"]])
        self.say("bones", "prefab", path, max((part["bones"] for part in parts), default=0), limit["bones"], [(part["name"], part["bones"], "") for part in parts if part["bones"]])
        self.say("particles", "prefab", path, sum(part["particles"] for part in parts), limit["particles"], together([part for part in parts if part["particles"]], "particles"))

    # ---------- textures ----------

    def texture(self, row, users):
        limit, path = self.limits(row["path"])["texture"], row["path"]
        items = [(name, 1, "") for name in users]
        facts = {key: row[key] for key in ("width", "height", "source", "format", "note", "bytes")}
        self.say("texture-size", "texture", path, max(row["width"], row["height"]), limit["side"], items, **facts)
        if not row["packed"]:
            self.say("texture-unpacked", "texture", path, round(row["bytes"] / 1024), limit["unpackedKB"], items, **facts)
        if not row["mipmaps"] and not row["picture"] and limit["mipmapsFrom"] is not None and max(row["width"], row["height"]) >= limit["mipmapsFrom"]:
            self.say("texture-no-mipmaps", "texture", path, max(row["width"], row["height"]), limit["mipmapsFrom"] - 1, items, **facts)

    # ---------- what was there before ----------

    def sort(self):
        """(over the budget, known from before, entries that can be lowered or taken out)."""
        self.found.sort(key=lambda row: (RULES.index(row["rule"]), -(row["value"] / row["limit"] if row["limit"] else 1e9 + row["value"]), row["path"]))
        allowed, open_, known, seen = self.budget["allowed"], [], [], defaultdict(float)
        for row in self.found:
            fitting = [index for index, entry in enumerate(allowed) if entry["rule"] == row["rule"] and matches(row["path"], entry["match"])]
            for index in fitting:
                seen[index] = max(seen[index], row["value"])
            entry = next((allowed[index] for index in fitting if row["value"] <= allowed[index]["value"]), None)
            if entry:
                known.append(dict(row, reason=entry["reason"], allowed=entry["value"]))
            else:
                open_.append(dict(row, **(dict(allowed=max(allowed[index]["value"] for index in fitting)) if fitting else {})))
        lower = [dict(entry, now=seen.get(index, 0)) for index, entry in enumerate(allowed) if seen.get(index, 0) < entry["value"]]
        return open_, known, lower


def together(parts, key):
    """Equal meshes and particle systems in one line each: (name, sum, how many)."""
    groups = defaultdict(list)
    for part in parts:
        groups[part["mesh"] or part["name"]].append(part)
    rows = []
    for group in groups.values():
        amount = sum(part[key] for part in group)
        if amount:
            rows.append((group[0]["name"], amount, f"{len(group)} times" if len(group) > 1 else ""))
    return rows
