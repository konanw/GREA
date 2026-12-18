"""Built-in Unity modules a project uses but may not declare.

com.unity.ugui 2.6 (Unity 6000.6) depended on the physics, physics2d and audio modules, so every project with uGUI had
them. ugui 2.7 (Unity 6000.7) depends only on ui and imgui. A project that relied on ugui for these modules loses them
when it moves to 6000.7: scripts that use them stop compiling and saved components of those types are dropped. Measured
with GREA's example on 6000.6.2f1 and 6000.7.1f1: the resolved packages lose physics, physics2d and physicscore2d, and
the web build no longer contains PhysX.
"""
import json
import re
from pathlib import Path

PHYSICS, PHYSICS_2D, AUDIO = "com.unity.modules.physics", "com.unity.modules.physics2d", "com.unity.modules.audio"
FROM_UGUI_2_6 = (PHYSICS, PHYSICS_2D, AUDIO)
"""Modules that ugui 2.6 brought in and ugui 2.7 no longer does."""

# Serialized class IDs of components each module owns. The 2D physics IDs and Rigidbody match
# grea.recovery.unity.unity_field_defaults.CLASS_IDS (tests check this); other IDs are Unity's YAML class ID reference.
CLASS_IDS = {
    PHYSICS_2D: {"Rigidbody2D": 50, "CircleCollider2D": 58, "PolygonCollider2D": 60, "BoxCollider2D": 61,
                 "PhysicsMaterial2D": 62, "CompositeCollider2D": 66, "EdgeCollider2D": 68, "CapsuleCollider2D": 70,
                 "SpringJoint2D": 231, "DistanceJoint2D": 232, "HingeJoint2D": 233, "SliderJoint2D": 234,
                 "WheelJoint2D": 235, "RelativeJoint2D": 254, "FixedJoint2D": 255, "FrictionJoint2D": 256,
                 "TargetJoint2D": 257, "TilemapCollider2D": 19719996, "CustomCollider2D": 893571522},
    PHYSICS: {"Rigidbody": 54, "MeshCollider": 64, "BoxCollider": 65, "SphereCollider": 135, "CapsuleCollider": 136},
    AUDIO: {"AudioListener": 81, "AudioSource": 82},
}
_YAML = re.compile(rb"^--- !u!(\d+) &", re.M)
_CODE = {
    PHYSICS_2D: re.compile(r"\b(?:Physics2D|Rigidbody2D|\w*Collider2D|\w*Joint2D|\w*Effector2D|PhysicsMaterial2D|"
                           r"ContactFilter2D|RaycastHit2D|Collision2D|Physics2DRaycaster)\b"),
    PHYSICS: re.compile(r"\b(?:Physics\.|Rigidbody\b|(?:Box|Sphere|Capsule|Mesh)Collider\b|RaycastHit\b|"
                        r"CharacterController\b|PhysicsRaycaster\b|Collision\b|ContactPoint\b)"),
    AUDIO: re.compile(r"\b(?:AudioSource|AudioClip|AudioListener|AudioMixer\w*|AudioSettings|AudioConfiguration)\b"),
}
_SCENES = (".prefab", ".unity", ".asset")
_LIMIT = 64 * 1024 * 1024


def _files(project, suffixes):
    for root in ("Assets", "Packages"):
        for path in sorted((project / root).rglob("*")):
            if path.suffix in suffixes and path.is_file() and not path.is_symlink() and path.stat().st_size <= _LIMIT:
                yield path


def used(project):
    """{module: first file that needs it} for the modules in FROM_UGUI_2_6 that scripts or saved objects use."""
    project, found = Path(project), {}
    for path in _files(project, (".cs",)):
        text = path.read_text(encoding="utf-8", errors="replace")
        for module, pattern in _CODE.items():
            if module not in found and pattern.search(text):
                found[module] = path.relative_to(project).as_posix()
    for path in _files(project, _SCENES):
        if len(found) == len(CLASS_IDS):
            break
        classes = {int(match) for match in _YAML.findall(path.read_bytes())}
        for module, ids in CLASS_IDS.items():
            if module not in found and classes.intersection(ids.values()):
                found[module] = path.relative_to(project).as_posix()
    return found


def resolved(project):
    """Modules the project has: the resolved packages when Unity has written them, else the declared ones."""
    project = Path(project)
    for name in ("Packages/packages-lock.json", "Packages/manifest.json"):
        path = project / name
        if path.is_file():
            return set(json.loads(path.read_text(encoding="utf-8")).get("dependencies", {}))
    return set()


def declared(project):
    """Modules named by the project's manifest or by a package embedded in Packages/."""
    names = set()
    for path in [Path(project) / "Packages/manifest.json", *sorted(Path(project).glob("Packages/*/package.json"))]:
        if path.is_file():
            names.update(json.loads(path.read_text(encoding="utf-8")).get("dependencies", {}))
    return names


def undeclared(project):
    """{module: file} for modules the project uses but does not name in its own manifest.

    These come only from ugui 2.6 today and are gone after a move to ugui 2.7.
    """
    names = declared(project)
    return {module: file for module, file in used(project).items() if module not in names}


def declare(project, modules):
    """Add ``modules`` to the project's manifest; returns the names that were added."""
    path = Path(project) / "Packages/manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    dependencies = manifest.setdefault("dependencies", {})
    added = sorted(module for module in modules if module not in dependencies)
    for module in added:
        dependencies[module] = "1.0.0"
    if added:
        manifest["dependencies"] = dict(sorted(dependencies.items()))
        path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8", newline="\n")
    return added
