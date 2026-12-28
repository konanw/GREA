"""Add up what stands in one scene or Prefab, and keep for every sum which things it comes from."""
from collections import Counter
from pathlib import Path

from .files import (FILTER, GAME_OBJECT, LIGHT, LODS, PARTICLE_RENDERER, PARTICLES, RENDERER, RENDERERS, SKINNED, SPRITE, TERRAIN, TRANSFORM, RECT, Project, Unreadable)
from .models import Uncounted

SUN = 1    # Unity's number for a directional light


def shown_objects(tree):
    """{ID of a GameObject: its path} of everything that is switched on together with all its parents."""
    places = {row["owner"]: ident for ident, row in tree.items() if row["kind"] in (TRANSFORM, RECT)}
    names = {}

    def name(ident, seen=()):
        if ident not in names:
            row = tree.get(ident)
            place = tree.get(places.get(ident))
            above = tree.get(place["father"]) if place and place["father"] is not None else None
            if row is None or not row["active"] or ident in seen:
                names[ident] = None
            elif above is None:
                names[ident] = row["name"]
            else:
                front = name(above["owner"], (*seen, ident))
                names[ident] = None if front is None else f"{front}/{row['name']}"
        return names[ident]

    return {ident: path for ident, row in tree.items() if row["kind"] == GAME_OBJECT and (path := name(ident)) is not None}


def _simpler(tree):
    """(renderers that only show from afar, renderers that have such a version)."""
    far, near = set(), set()
    for row in tree.values():
        if row["kind"] == LODS and row["enabled"] and len(row["levels"]) > 1:
            near.update(row["levels"][0])
            far.update(part for level in row["levels"][1:] for part in level)
    return far - near, near


def _drawn(counts, slots):
    """Triangles that are really drawn. Each material draws one part of the mesh, and those that are left over the last part again.
    Of a model file only the sum is known."""
    if isinstance(counts, int):
        return counts
    return sum(counts[min(at, len(counts) - 1)] for at, one in enumerate(slots) if one and one.get("drawn", True))


class Survey:
    def __init__(self, project: Project, look):
        self.project, self.look = project, look

    def parts(self, path, tree, shown):
        """(everything that is drawn, what could not be counted)."""
        by_owner = {}
        for row in tree.values():
            if row["kind"] in (FILTER, PARTICLES):
                by_owner[row["owner"], row["kind"]] = row
        far, near = _simpler(tree)
        found, open_ = [], Counter()
        for ident, row in tree.items():
            if row["kind"] == TERRAIN and row["enabled"] and row["owner"] in shown:
                open_["a terrain, whose surface depends on the distance"] += 1
            if row["kind"] not in RENDERERS or not row["enabled"] or row["owner"] not in shown or ident in far:
                continue
            slots = [self.look.material(link, path) if link[0] else None for link in row["materials"]]
            materials = [one for one in slots if one and one.get("drawn", True)]
            if not materials and row["kind"] in (RENDERER, SKINNED):
                continue    # without a material that draws, nothing of it is seen
            part = dict(name=shown[row["owner"]], kind="mesh", mesh=None, triangles=0, draws=max(1, len(materials)), materials=materials, bones=row.get("bones", 0),
                        casts=row["casts"] and any(one.get("throws", True) for one in materials), clear=any(one["clear"] for one in materials), simpler=ident in near, particles=0)
            if row["kind"] in (RENDERER, SKINNED):
                owner = row if row["kind"] == SKINNED else by_owner.get((row["owner"], FILTER))
                link = owner and owner.get("mesh")
                if not link:
                    open_["a mesh that is made or set by code"] += 1
                    continue
                part["mesh"] = f"{self.project.path(link[1]) if link[1] and self.project.path(link[1]) else 'unity' if link[1] else path}:{link[0]}"
                try:
                    counts, within = self.project.mesh(link, path)
                    part["triangles"] = _drawn(counts, slots)
                    part["simpler"] = part["simpler"] or within
                except (Uncounted, Unreadable, OSError) as error:
                    open_[str(error)] += 1
            elif row["kind"] == PARTICLE_RENDERER:
                system = by_owner.get((row["owner"], PARTICLES))
                part.update(kind="particles", particles=system["most"] if system else 0)
            else:
                part.update(kind="sprite" if row["kind"] == SPRITE else "line", triangles=2 if row["kind"] == SPRITE else 0, clear=True)
            found.append(part)
        return found, [dict(reason=reason, count=count) for reason, count in open_.items()]

    def lights(self, tree, shown, picture):
        """Every light that is worked out while the game runs, and whether its shadows are really drawn."""
        found = []
        for row in tree.values():
            if row["kind"] == LIGHT and row["enabled"] and row["owner"] in shown and not row["baked"] and row["intensity"] > 0:
                drawn = picture["mainShadows"] if row["light"] == SUN else picture["otherShadows"]
                found.append(dict(name=shown[row["owner"]], sun=row["light"] == SUN, wantsShadows=row["shadows"] > 0, shadows=row["shadows"] > 0 and drawn))
        return sorted(found, key=lambda row: (not row["shadows"], row["name"]))

    def survey(self, path, picture):
        """All facts of one scene, Prefab or model."""
        tree = self.project.tree(path)
        shown = shown_objects(tree)
        parts, uncounted = self.parts(path, tree, shown)
        materials = {}
        for part in parts:
            for one in part["materials"]:
                materials.setdefault(one["key"], dict(one, uses=0))["uses"] += 1
        return dict(path=path, kind="scene" if Path(path).suffix.lower() == ".unity" else "prefab", parts=parts, lights=self.lights(tree, shown, picture),
                    effects=[dict(name=name, effect=effect) for name, effect in self.look.effects(tree, shown)], materials=list(materials.values()),
                    textures=sorted({texture for one in materials.values() for texture in one["textures"]}), uncounted=uncounted,
                    hidden=sum(row["kind"] == GAME_OBJECT for row in tree.values()) - len(shown))
