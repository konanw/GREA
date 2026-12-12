"""Unity assembly ownership and conservative Roslyn-driven layer planning."""
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from graphlib import CycleError, TopologicalSorter
from pathlib import Path
import json
import re

from grea.kernel.errors import fail

from .assemblies import _guid

PREDEFINED = {"Assembly-CSharp", "Assembly-CSharp-Editor",
              "Assembly-CSharp-firstpass", "Assembly-CSharp-Editor-firstpass"}
ENGINE = re.compile(r"^Unity(?:Engine|Editor)(?:\.|$)")
SCHEMA = "grea-rewrite-layer-plan/1"
UNITY_BASES = {"UnityEngine.MonoBehaviour", "UnityEngine.ScriptableObject"}
SERVICE_SUFFIXES = {
    "Services.Network": ("NetMgr", "NetClient", "WebSocket"),
    "Services.GameContent": ("ResourceMgr", "AssetBundleLoader", "AssetBundlePool"),
    "Services.LocalizationAudio": ("AudioMgr", "LocalizationMgr"),
}


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8-sig"))


def components(graph):
    """Iterative Kosaraju traversal for deep source dependencies."""
    seen, order = set(), []
    reverse = {node: set() for node in graph}
    for node, edges in graph.items():
        for edge in edges:
            reverse[edge].add(node)
    for node in graph:
        if node in seen:
            continue
        seen.add(node)
        stack = [(node, iter(sorted(graph[node])))]
        while stack:
            current, edges = stack[-1]
            neighbor = next(edges, None)
            if neighbor is None:
                order.append(current)
                stack.pop()
            elif neighbor not in seen:
                seen.add(neighbor)
                stack.append((neighbor, iter(sorted(graph[neighbor]))))
    seen.clear()
    for node in reversed(order):
        if node in seen:
            continue
        group, stack = [], [node]
        seen.add(node)
        while stack:
            current = stack.pop()
            group.append(current)
            unseen = reverse[current] - seen
            seen.update(unseen)
            stack.extend(sorted(unseen, reverse=True))
        yield tuple(sorted(group))


class Layout:
    def __init__(self, root):
        self.root = root
        self.roots = [root / "Assets"]
        self.roots.extend(sorted(path.parent for path in (root / "Packages").glob("*/package.json")))
        embedded = {read_json(path / "package.json")["name"] for path in self.roots[1:]}
        lock = root / "Packages/packages-lock.json"
        for name in sorted(set(read_json(lock)["dependencies"]) - embedded) if lock.is_file() else ():
            cache = root / "Library/PackageCache"
            versions = [path for path in (cache / name, *sorted(cache.glob(name + "@*")))
                        if (path / "package.json").is_file()]
            if len(versions) > 1:
                fail("LAYER_PACKAGE", name, "More than one cached package matches the lock")
            self.roots.extend(versions)

        self.definitions, self.scopes, self.by_guid, self.problems = {}, {}, {}, []
        for directory in self.roots:
            for path in sorted(directory.rglob("*.asmdef")):
                path = path.relative_to(root)
                data = read_json(root / path)
                name = data["name"]
                if name in self.definitions or name in PREDEFINED:
                    fail("LAYER_ASSEMBLY", path, f"Duplicate assembly {name}")
                self.add_scope(path, name)
                self.definitions[name] = (path, data)
                guid = _guid(root / path)
                if guid:
                    if guid in self.by_guid:
                        fail("LAYER_ASSEMBLY", path, f"Duplicate assembly GUID {guid}")
                    self.by_guid[guid] = name

        for directory in self.roots:
            for path in sorted(directory.rglob("*.asmref")):
                path = path.relative_to(root)
                name = self.resolve(read_json(root / path)["reference"])
                self.add_scope(path, name)
                if name not in self.definitions:
                    self.problems.append(f"{path}: unresolved assembly reference")
        self.graph = {name: {self.resolve(ref) for ref in data.get("references", [])}
                      for name, (_, data) in self.definitions.items()}
        for name in PREDEFINED:
            self.graph[name] = set()

    def add_scope(self, path, name):
        if path.parent in self.scopes:
            fail("LAYER_ASSEMBLY", path, "Multiple assembly declarations in the same directory")
        self.scopes[path.parent] = name

    def resolve(self, reference):
        return self.by_guid.get(reference[5:].lower(), reference) if reference.startswith("GUID:") else reference

    def owner(self, path):
        path = Path(path)
        for parent in path.parents:
            if parent in self.scopes:
                return self.scopes[parent]
        if not path.is_relative_to("Assets"):
            return None
        firstpass = len(path.parts) > 2 and path.parts[1] in {"Plugins", "Standard Assets", "Pro Standard Assets"}
        return "Assembly-CSharp" + ("-Editor" if "Editor" in path.parts[:-1] else "") + ("-firstpass" if firstpass else "")

    def editor_only(self, name):
        return "Editor" in name if name in PREDEFINED else self.definitions[name][1].get("includePlatforms") == ["Editor"]


@dataclass
class Rules:
    sources: set
    layers: dict
    allow: dict
    matches: list
    ui_bases: set
    overrides: dict

    @classmethod
    def load(cls, config, overrides, layout):
        data = read_json(config)
        if set(data) - {"sourceAssemblies", "layers", "rules", "uiBaseTypes"}:
            fail("LAYER_RULES", config, "Unknown layer configuration fields")
        sources = set(data["sourceAssemblies"])
        entries = data["layers"]
        layers = {label: entry["assembly"] for label, entry in entries.items()}
        if not sources or sources - layout.graph.keys() or not layers or len(set(layers.values())) != len(layers):
            fail("LAYER_RULES", config, "Supply distinct target assemblies and known source assemblies")
        for assembly in layers.values():
            definition = layout.definitions.get(assembly)
            if not definition or not definition[0].is_relative_to("Assets") or assembly in sources:
                fail("LAYER_RULES", assembly, "Each target must be an existing non-source Assets asmdef")
        allow = {layers[label]: set(entry["allowReferences"]) for label, entry in entries.items()}
        matches = []
        for rule in data.get("rules", []):
            label = rule["layer"]
            if label not in layers or not set(rule) <= {"layer", "namePattern", "baseTypes"}:
                fail("LAYER_RULES", config, f"Invalid rule {rule}")
            pattern, bases = rule.get("namePattern"), set(rule.get("baseTypes", []))
            if not pattern and not bases:
                fail("LAYER_RULES", config, f"Rule for {label} needs a name pattern or base types")
            try:
                matches.append((label, re.compile(pattern) if pattern else None, bases))
            except re.error as error:
                fail("LAYER_RULES", config, str(error))
        changes = read_json(overrides) if overrides else {}
        overrides = changes.get("overrides", {})
        if any(layer is not None and layer not in layers for layer in overrides.values()):
            fail("LAYER_RULES", config, "Every override must name a configured layer or null")
        return cls(sources, layers, allow, matches, set(data.get("uiBaseTypes", [])), overrides)

    def classify(self, row, engine):
        if row["key"] in self.overrides:
            return self.overrides[row["key"]], "review_override"
        bases = set(row["bases"])
        if "Presentation" in self.layers and bases & (UNITY_BASES | self.ui_bases):
            return "Presentation", "presentation_base"
        for label, name, parents in self.matches:
            if (name is None or name.fullmatch(row["name"])) and (not parents or bases & parents):
                return label, "configured_rule"
        for label, suffixes in SERVICE_SUFFIXES.items():
            if label in self.layers and row["name"].endswith(suffixes):
                return label, "service_name"
        if "Gameplay" in self.layers and row["name"].endswith("Mgr"):
            return "Gameplay", "manager"
        if "Domain" in self.layers and not engine:
            return "Domain", "engine_free"
        return None, "unclassified"


@dataclass
class Script:
    path: str
    owner: str
    profiles: dict = field(default_factory=dict)
    declarations: dict = field(default_factory=dict)
    candidates: dict = field(default_factory=dict)
    group: tuple = ()
    destination: str = ""
    target: str = ""
    reason: str = ""
    detail: str = ""


def inventory(results):
    scripts, by_type = {}, defaultdict(set)
    for profile, result in results.items():
        for assembly in result["assemblies"]:
            for row in assembly["files"]:
                path = row["path"]
                script = scripts.setdefault(path, Script(path, assembly["name"]))
                if script.owner != assembly["name"]:
                    fail("LAYER_OWNERSHIP", path, "Assembly ownership differs across profiles")
                script.profiles[profile] = row
                for declaration in row["types"]:
                    key = declaration["key"]
                    parts = script.declarations.setdefault(key, {})
                    parts[profile] = declaration
                    by_type[key].add(path)

    graph = {path: set() for path in scripts}
    edges = {}
    for path, script in scripts.items():
        for profile, evidence in script.profiles.items():
            uses = []
            for use in evidence["uses"]:
                key = f'{use["assembly"]}::{use["type"]}'
                dependencies = by_type.get(key, ()) if use["type"] is not None else ()
                for dependency in sorted(dependencies):
                    graph[path].add(dependency)
                uses.extend((use, dep) for dep in sorted(dependencies) if dep != path)
                if not dependencies:
                    uses.append((use, None))
            edges[profile, path] = uses
    for paths in by_type.values():
        first = min(paths)
        for path in paths - {first}:
            graph[path].add(first)
            graph[first].add(path)
    groups = {}
    for group in components(graph):
        for path in group:
            scripts[path].group = group
        groups[group[0]] = group
    return scripts, by_type, edges, groups


def shared_values(scripts, declarations, edges, rules):
    eligible = {key for key, paths in declarations.items() if key not in rules.overrides
                and all(scripts[path].owner in rules.sources and all(
                    row["sharedValue"] for row in scripts[path].declarations[key].values()) for path in paths)}
    assemblies, layers, closure = defaultdict(set), defaultdict(set), defaultdict(set)
    for (_, path), uses in edges.items():
        source = scripts[path]
        for use, target in uses:
            identity = f'{use["assembly"]}::{use["type"]}'
            if not target or identity not in eligible:
                continue
            assemblies[identity].add(source.owner)
            layers[identity].update(rules.layers.get(label, source.owner) for label, _ in source.candidates.values())
            for caller in source.declarations.keys() & eligible:
                closure[caller].add(identity)
    shared = {key for key in eligible if max(len(assemblies[key]), len(layers[key])) > 1}
    pending = list(shared)
    while pending:
        additions = closure[pending.pop()] - shared
        shared.update(additions)
        pending.extend(additions)
    return shared


def choose(script, layout, rules, profiles, guid, unique_guid, referenced, global_using, shared=()):
    script.candidates.clear()
    for key, parts in script.declarations.items():
        if not any(row["topLevel"] for row in parts.values()) and key not in rules.overrides:
            continue
        votes = {("Domain", "shared_value") if key in shared else
                 rules.classify(parts[profile], any(ENGINE.match(use["assembly"]) for use in row["uses"]))
                 for profile, row in script.profiles.items() if profile in parts}
        labels = {vote[0] for vote in votes}
        label = next(iter(labels)) if len(labels) == 1 else None
        script.candidates[key] = (label, ", ".join(sorted({vote[1] for vote in votes})))
    labels = {label for label, _ in script.candidates.values()}
    if not labels or labels == {None}:
        return "unclassified", ""
    if len(labels) != 1:
        return "conflicting_type_layers", ", ".join(sorted(label or "retain" for label in labels))
    label = next(iter(labels))
    assembly = rules.layers[label]
    path = Path(script.path)
    if not path.is_relative_to("Assets"):
        return "external_source", script.path
    for profile, active in profiles.items():
        if assembly in active and profile not in script.profiles:
            return "profile_membership_changes", f"{assembly} would compile this file in {profile}"
    for profile, row in script.profiles.items():
        source = profiles[profile][script.owner]
        target = profiles[profile].get(assembly)
        if target is None:
            return "target_inactive", f"{assembly} is absent in {profile}"
        if source["checkOverflow"] != target["checkOverflow"]:
            return "compiler_options_differ", f"{profile}: checked arithmetic"
        if row["barriers"]:
            return row["barriers"][0], profile
        differences = (set(source["defines"]) ^ set(target["defines"])) & set(row["conditionalSymbols"])
        if differences:
            return "compiler_symbols_differ", f"{profile}: {', '.join(sorted(differences))}"
        if script.owner in global_using[profile] or assembly in global_using[profile]:
            return "global_using", profile
    if not guid:
        return "missing_script_meta", script.path
    if not unique_guid:
        return "ambiguous_script_guid", guid
    declarations = [item for row in script.profiles.values() for item in row["types"]]
    if (layout.definitions[assembly][1].get("noEngineReferences")
            and any(item["serializable"] for item in declarations)
            and not any(item["unityObject"] for item in declarations)):
        return "serialization_requires_engine", f"{assembly} cannot use Unity MovedFrom"
    if any(item["alreadyMoved"] for item in declarations):
        return "existing_serialization_redirect", script.path
    if referenced and any(sum(t["attachable"] for t in row["types"]) != 1 for row in script.profiles.values()):
        return "unverified_monoscript_class", script.path
    directory = layout.definitions[assembly][0].parent
    relative = Path(script.path).relative_to("Assets")
    # Keep the filename intact. The origin path distinguishes same-name scripts from different scopes.
    destination = directory / "_LayerMove" / relative
    if layout.owner(destination) != assembly:
        return "destination_ownership", destination.as_posix()
    if (layout.root / destination).exists() or (layout.root / destination.with_suffix(".cs.meta")).exists():
        return "destination_exists", destination.as_posix()
    script.target, script.destination = assembly, destination.as_posix()
    return "", ""


def edge_reason(left, right, use, layout, rules, active):
    if left == right:
        return ""
    name = use["type"] or right
    if use["restricted"] and right in active:
        return f"assembly-internal symbol {name} in {right}"
    if left in rules.allow:
        if layout.definitions[left][1].get("noEngineReferences") and ENGINE.match(right):
            return f"{left} references engine symbol {name} ({right})"
        if right in layout.graph and right not in rules.allow[left]:
            return f"{left} may not reference {right} ({name})"
        if (layout.definitions[left][1].get("noEngineReferences") and right in layout.definitions
                and not layout.definitions[right][1].get("noEngineReferences")):
            return f"{left} references engine-dependent {right} ({name})"
    if use["type"] is None and ENGINE.match(right):
        # Roslyn reports namespace imports without a single owning assembly.
        if any(ENGINE.match(name) and name.split(".")[0] == right
               for name in active[left]["external"] | set(active[left]["projects"])):
            return ""
    if right in active:
        if right in PREDEFINED:
            return f"Unity asmdef cannot reference {right} ({name})"
        if layout.editor_only(right) and not layout.editor_only(left):
            return f"{left} references Editor-only {right} ({name})"
        if left in PREDEFINED and not layout.definitions[right][1].get("autoReferenced", True):
            return f"{left} cannot reference non-autoReferenced {right} ({name})"
    elif right not in active[left]["external"]:
        return f"{left} has no compiler reference for {right} ({name})"
    return ""


def resolve_moves(scripts, groups, edges, profiles, layout, rules, *, preserve_dependencies=False, preferred=()):
    """Revert whole file/SCC groups until the resulting dependency graph is admissible."""
    base = {name: set(refs) for name, refs in layout.graph.items()}
    for active in profiles.values():
        for name, row in active.items():
            base.setdefault(name, set()).update(row["projects"])
    while True:
        rejected = {}
        graph = {name: set(refs) & base.keys() for name, refs in base.items()}
        additions = defaultdict(set)
        for (profile, path), uses in edges.items():
            left = scripts[path]
            owner = left.target or left.owner
            for use, dep in uses:
                right = scripts[dep] if dep else None
                dependency = (right.target or right.owner) if right else use["assembly"]
                if not (left.target or (right and right.target)):
                    continue
                if owner == dependency:
                    continue
                reason = edge_reason(owner, dependency, use, layout, rules, profiles[profile])
                changed = [item for item in (left, right) if item and item.target]
                if reason:
                    if (len(changed) == 2 and left.group != right.group
                            and (preserve_dependencies or right.path in preferred)):
                        # Retaining the caller can leave its dependency free to move (for example, a shared enum).
                        # If the inverse is the only admissible split, retain the dependency instead.
                        if not edge_reason(left.owner, dependency, use, layout, rules, profiles[profile]):
                            changed = [left]
                        elif not edge_reason(owner, right.owner, use, layout, rules, profiles[profile]):
                            changed = [right]
                    code = "engine_dependency" if "references engine symbol" in reason else "dependency_violation"
                    for item in changed:
                        rejected.setdefault(item.group[0], (code, f"{profile}: {reason}"))
                elif dependency in profiles[profile] and dependency not in profiles[profile][owner]["projects"]:
                    graph[owner].add(dependency)
                    additions[owner, dependency].update(item.group[0] for item in changed)
        if not rejected:
            for cycle in components(graph):
                if len(cycle) == 1 and cycle[0] not in graph[cycle[0]]:
                    continue
                members = set(cycle)
                for (left, right), implicated in additions.items():
                    if left in members and right in members:
                        for group in implicated:
                            rejected[group] = ("assembly_cycle", ", ".join(cycle))
        if not rejected:
            return graph, sorted(additions)
        for key, (reason, detail) in rejected.items():
            for path in groups[key]:
                script = scripts[path]
                script.target = script.destination = ""
                script.reason, script.detail = reason, detail


def graph_problems(graph, layout, rules):
    problems = list(layout.problems)
    try:
        tuple(TopologicalSorter(graph).static_order())
    except CycleError as error:
        problems.append("assembly cycle: " + " -> ".join(error.args[1]))
    for name, refs in rules.allow.items():
        for dependency in sorted(layout.graph[name] - refs):
            problems.append(f"{name} may not reference {dependency}")
        if layout.definitions[name][1].get("noEngineReferences"):
            remaining = list(graph[name])
            seen = {name}
            while remaining:
                dependency = remaining.pop()
                if dependency in seen:
                    continue
                seen.add(dependency)
                definition = layout.definitions.get(dependency)
                if definition and not definition[1].get("noEngineReferences"):
                    problems.append(f"{name} reaches engine-dependent assembly {dependency}")
                remaining.extend(graph.get(dependency, ()))
    return problems


def type_receipt(scripts, by_type, rules):
    rows = []
    layers = {assembly: label for label, assembly in rules.layers.items()}
    counts = defaultdict(lambda: Counter(types=0, lines=0, movedTypes=0, movedLines=0))
    reasons = Counter()
    for key, paths in sorted(by_type.items()):
        parts = [scripts[path] for path in sorted(paths)]
        script = parts[0]
        label, classification = script.candidates.get(key, (None, "follows_declaring_file"))
        moved = bool(script.target)
        lines = sum(max(row["lines"] for row in part.declarations[key].values()) for part in parts)
        assembly = script.target or script.owner
        layer = layers.get(assembly)
        reason = "migrated" if moved else script.reason or "outside_source_assemblies"
        status = "move" if moved else "retain"
        if layer:
            counts[layer].update(types=1, lines=lines, movedTypes=int(moved), movedLines=lines if moved else 0)
        if script.owner in rules.sources and not moved:
            reasons[reason] += 1
        rows.append(dict(id=key, fromAssembly=script.owner, assembly=assembly, layer=layer,
                         classification=classification, candidate=label, decision=status, reason=reason,
                         detail=script.detail, lines=lines, files=[p.path for p in parts],
                         destinations=[p.destination for p in parts] if moved else [],
                         group=script.group[0] if script.owner in rules.sources else None))
    return rows, dict(layers={label: dict(counts[label]) for label in rules.layers},
                      retainedTypes=sum(reasons.values()), retainedReasons=dict(sorted(reasons.items())),
                      movedTypes=sum(count["movedTypes"] for count in counts.values()))
