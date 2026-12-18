"""Keep the layout sizes a converted interface had before ugui 2.6 added a maximum size.

In com.unity.ugui 2.6 a layout group reports the sum of its children as its maximum, and that cuts the preferred size
of every other layout element on the same object. A row with a background Image whose children are all hidden gets
height 0, so rows overlap, without an error. Interfaces made for an older ugui never set a maximum, so reporting none
restores the old calculation for the whole project.

ugui 2.7 (Unity 6000.7) reports no maximum for a group without visible children, so the row keeps its Image's height
without this component. Measured on 6000.7.1f1 and 6000.7.1f1 with rows whose children are all hidden, partly shown or
absent; the component changes nothing there and may stay. Nested groups and authored maximums were not measured."""
import json
from pathlib import Path
import re

PACKAGE = "com.unity.ugui"
SINCE = (2, 6)
UNTIL = (2, 7)
GROUPS = {
    "30649d3a9faa99c48a7b1166b86bf2a0": "HorizontalLayoutGroup",
    "59f8146938fff824cb5fd77236b75775": "VerticalLayoutGroup",
    "8a8695521f0d02e499659fee002a26c2": "GridLayoutGroup",
}
# Elements whose own preferred size the group's maximum now cuts.
SIZED = {
    "fe87c0e1cc204ed48ad3b37840f39efc": "Image",
    "5f7201a12d95ffc409449d95f23cf332": "Text",
    "306cc8c2b49d7114eaa3623786fc2126": "LayoutElement",
    "f4688fdb7df04437aeb418b961361dc5": "TextMeshProUGUI",
}
SOURCE = "GreaLayoutSizeLimits.cs.txt"
DESTINATION = "Assets/GreaCompatibility/GreaLayoutSizeLimits.cs"
_SCRIPT = re.compile(r"^  m_GameObject: \{fileID: (-?\d+)\}|^  m_Script: \{fileID: -?\d+, guid: ([0-9a-f]{32})", re.M)
_HAS_GROUP = re.compile("|".join(GROUPS).encode())
_AUTHORED = re.compile(rb"^  m_Max(?:Width|Height): (?!-)", re.M)


def package_version(project):
    """(version text, parsed version) of ugui in the project, or None."""
    resolved = sorted([*project.glob(f"Library/PackageCache/{PACKAGE}@*/package.json"),
                       *project.glob(f"Packages/{PACKAGE}/package.json")])
    if resolved:
        text = json.loads(resolved[0].read_text(encoding="utf-8"))["version"]
    else:
        manifest = project / "Packages/manifest.json"
        if not manifest.is_file():
            return None
        text = json.loads(manifest.read_text(encoding="utf-8")).get("dependencies", {}).get(PACKAGE, "")
    match = re.match(r"(\d+)\.(\d+)", text)
    return (text, (int(match[1]), int(match[2]))) if match else None


def _scripts(project):
    for root in ("Assets", "Packages"):
        for path in sorted((project / root).rglob("*.cs")):
            if path.is_file():
                yield path


def examine(project):
    """What the maximum size does to this project: {version, handledBy, authored, objects: {path: count}}."""
    found = package_version(project)
    result = dict(version=found and found[0], applies=bool(found and SINCE <= found[1] < UNTIL), handledBy=None, authored=[], objects={})
    if not result["applies"]:
        return result
    for path in _scripts(project):
        # The limit can only be turned off through this private field.
        if b"k_GetMaxWidth" in path.read_bytes():
            result["handledBy"] = path.relative_to(project).as_posix()
            return result
    for path in sorted((project / "Assets").rglob("*")):
        if path.suffix not in (".prefab", ".unity") or not path.is_file():
            continue
        raw = path.read_bytes()
        relative = path.relative_to(project).as_posix()
        if _AUTHORED.search(raw):
            result["authored"].append(relative)
        if not _HAS_GROUP.search(raw):
            continue
        kinds = {}
        for block in re.split(r"^--- ", raw.decode("utf-8", "replace"), flags=re.M):
            if not block.startswith("!u!114 "):
                continue
            owner = script = None
            for match in _SCRIPT.finditer(block):
                owner, script = match[1] or owner, match[2] or script
            kinds.setdefault(owner, set()).add("group" if script in GROUPS else "sized" if script in SIZED else "")
        if count := sum(1 for kind in kinds.values() if {"group", "sized"} <= kind):
            result["objects"][relative] = count
    return result


def keep_sizes(changes, destination=DESTINATION):
    """Add the component that reports no maximum. Nothing is written when the project does not need it."""
    state = examine(changes.project)
    reason = None
    if not state["applies"]:
        reason = (f"{PACKAGE} {state['version'] or 'is not resolved'}: only 2.6 cuts the size of a group "
                  "without visible children")
    elif state["handledBy"]:
        reason = f"already handled by {state['handledBy']}"
    elif state["authored"]:
        reason = "some layout elements set a maximum on purpose"
    elif not state["objects"]:
        reason = "no object combines a layout group with another sized element"
    records = []
    if reason is None:
        target = changes.project / destination
        if target.exists():
            raise ValueError(f"{destination} already exists")
        if changes.write:
            target.parent.mkdir(parents=True, exist_ok=True)
        records.append(changes.replace(target, None, Path(__file__).with_name(SOURCE).read_bytes()))
    return dict(counts=dict(files=len(records), objects=sum(state["objects"].values()), assets=len(state["objects"])),
                records=records, skipped=reason, ugui=state["version"], authored=state["authored"][:20],
                objects=[dict(path=path, objects=count)
                         for path, count in sorted(state["objects"].items(), key=lambda r: (-r[1], r[0]))])
