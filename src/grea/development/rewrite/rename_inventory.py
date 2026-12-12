"""Pin and relate Unity asset, source, and progression-suite identities."""
from collections import Counter, defaultdict
from pathlib import Path
import hashlib
import json
import os
import re
import zlib

from grea.kernel.errors import fail
from .rename_assets import (ASSET_GUID, CLONE, PASCAL, WINDOW_ID, folded, guid_for, lookup, matches, node_name, pascal,
                            projected, read_asset, role_for, semantic_name, under, words)
from .rename_code import (ENUM, NAMESPACE, REGISTRY, TEMPLATE_CALL, TEXT_ENTRY, TYPE_NAME_SUFFIX, factory_methods,
                          factory_names, name_patterns, scans, script_declaration)
from .rename_scenarios import ROOT_FIELDS, ROOT_TARGETS, digest, selector_rows, steps

YAML_REFS = {".anim", ".controller", ".overridecontroller", ".mask", ".playable", ".asset"}
PATH_BINDING = re.compile(r"^[ \t]*(?:path|attributePath|m_Path):[ \t]*(\S[^\r\n]*)", re.M)
SERIALIZED_KEY = re.compile(
    r"^[ \t]*(?:- )?(m_Address|m_AssetPath|contentKey|resourceKey|windowId|m_WindowId):[ \t]*(\S[^\r\n]*)",
    re.M,
)
GENERIC_DIRECTORY = {"assets", "game", "scripts", "runtime", "presentation", "ui", "resources",
                     "content", "prefabs", "windows", "panels", "pages", "views", "widgets"}


def source_text(raw):
    return raw.decode("utf-8-sig")


def files_below(root):
    for parent, dirs, files in os.walk(root):
        dirs.sort()
        for name in dirs:
            path = Path(parent, name)
            if path.is_symlink():
                fail("RENAME_SYMLINK", path, "Asset inventory must not contain symlinks")
        for name in sorted(files):
            path = Path(parent, name)
            if path.is_symlink():
                fail("RENAME_SYMLINK", path, "Asset inventory must not contain symlinks")
            yield path


def reason(row, message):
    row.update(needsReview=True, reason=message)


def reviewed(row, previous, fields, validate):
    if not previous:
        return
    if previous.get("old") != row["old"]:
        fail("RENAME_STALE", row.get("assetPath", row.get("prefabGuid")), "Reviewed row has a different old value")
    if previous.get("needsReview") is not False or not previous.get("reviewReason", "").strip():
        return
    values = previous.get("new", previous.get("newPath"))
    proposal = validate(values)
    if proposal is None:
        fail("RENAME_NAME_INVALID", row.get("assetPath", row.get("prefabGuid")), "Reviewed name violates the naming contract")
    row.update(proposal)
    row["reviewReason"] = previous["reviewReason"]
    for field in fields:
        row.pop(field, None)


class Inventory:
    def __init__(self, project, scenario_inputs, *, prefix, default_domain, window_bases, approved=None,
                 navigation_source=None, path_sites=None):
        self.project = project
        self.prefix = prefix
        self.domain = default_domain
        self.window_bases = window_bases
        self.navigation_source = navigation_source
        self.path_sites = path_sites or {}
        self.approved = approved or {}
        self.reviewed_windows = {row["old"]["prefabPath"]: row for row in self.approved.get("windows", ())}
        self.hashes = {}
        self.issues = []
        self.paths = {}
        self.assets = {}
        self.known_keys = defaultdict(list)
        self.windows = {}
        self.declarations = defaultdict(list)
        self.script_owners = defaultdict(list)
        self.script_guids = {}
        self.script_names = {}
        self.namespaces = {}
        self.text_keys = {}
        self.dynamic_names = defaultdict(set)
        self.dynamic_patterns = defaultdict(set)
        self.type_suffix_sources = set()
        self.enum_values = set()
        self.templates = defaultdict(list)
        self.code_by_leaf = defaultdict(list)
        self.projected_leaf = defaultdict(list)
        self.dependencies = defaultdict(set)
        self.script_instances = defaultdict(list)
        self.node_refs = defaultdict(list)
        self.pinned = set()
        self.container_selectors = set()
        self.normalized_leaves = defaultdict(set)
        self.path_candidates = {}
        self.unowned_paths = 0
        self.retained_serialized_paths = 0
        self.node_name_changes = set()
        self.references = []
        self.projected_paths = {}
        self.new_names = {}
        self.nodes = []
        self.aliases = defaultdict(list)
        self.selectors = []
        self.scoped = {}
        self.steps = {}
        self.reviewed_selectors = {(row["scenarioPath"], row["pointer"]): row
                                   for row in self.approved.get("selectors", ()) if row.get("reviewReason")}
        self.yaml_paths = []
        self.serialized_refs = []
        for path, data in scenario_inputs.items():
            try:
                self.steps[path] = list(steps(data["document"]))
            except ValueError as error:
                self.issues.append(dict(code="SCENARIO_FORMAT", path=path, reason=str(error)))
        self.root_values = {step[field].strip("/").split("/", 1)[0].removesuffix(CLONE)
                            for parsed in self.steps.values() for _, step in parsed for field in ROOT_FIELDS
                            if isinstance(step.get(field), str) and step[field]}

    def read(self, path):
        full = self.project / path
        if full.resolve() != full:
            fail("RENAME_SYMLINK", path, "Expected an asset path inside the selected project")
        raw = full.read_bytes()
        sha = digest(raw)
        if self.hashes.setdefault(path, sha) != sha:
            fail("RENAME_STALE", path, "File changed during inventory")
        return raw

    def build(self, scenarios):
        assets_root = self.project / "Assets"
        all_files = list(files_below(assets_root))
        self.paths = {folded(path.relative_to(self.project).as_posix()): path.relative_to(self.project).as_posix()
                      for path in all_files}
        prefabs, source_paths = [], []
        for file in all_files:
            path = file.relative_to(self.project).as_posix()
            suffix = file.suffix.lower()
            if suffix == ".cs":
                source_paths.append(path)
            elif suffix in {".prefab", ".unity"}:
                prefabs.append(path)
                parts = file.relative_to(assets_root).with_suffix("").parts
                if suffix == ".prefab" and "Resources" in parts:
                    key = "/".join(parts[parts.index("Resources") + 1:])
                    self.known_keys[folded(key)].append(path)
            elif suffix in YAML_REFS:
                self.yaml_paths.append(path)

        factory_edges, factories, factory_sources = [], defaultdict(set), []
        self.source_paths = source_paths
        type_links = defaultdict(set)
        for path in source_paths:
            text = source_text(self.read(path))
            if path != self.navigation_source:
                sites = tuple(site for site in self.path_sites.get(path, ()) if not site.get("nameRoles") or site["global"])
                self.references.extend(scans(path, text, resource_prefix=self.prefix, sites=sites))
            for enum in ENUM.finditer(text):
                self.enum_values.update(value for value, _ in TEXT_ENTRY.findall(enum[1] + "}"))
            for pattern in name_patterns(text):
                self.dynamic_patterns[pattern].add(path)
            if TYPE_NAME_SUFFIX.search(text):
                self.type_suffix_sources.add(path)
            base = script_declaration(path, text)
            stem = Path(path).stem
            if base is not None:
                self.declarations[stem].append((path, base))
                if namespace := NAMESPACE.search(text):
                    self.namespaces[path] = namespace[1]
                type_links[stem].update(TEMPLATE_CALL.findall(text))
            if stem.lower().endswith(("textdefine", "textkeys", "localizationkeys", "labelids", "textids")):
                self.text_keys.update((value, name) for name, value in TEXT_ENTRY.findall(text))
            guid = guid_for(self.project / (path + ".meta"))
            if guid:
                self.script_guids[path] = guid
                self.script_names[guid] = stem
                self.read(path + ".meta")
            if len(text) < 500_000 and "string " in text:
                for method, position, target in factory_methods(text):
                    if target is None:
                        factories[method].add(position)
                    else:
                        factory_edges.append((method, position, target))
            if "new GameObject" in text or "nameof(" in text or re.search(r'"[A-Za-z_]\w*"\s*,', text):
                factory_sources.append(path)
        while True:
            additions = [(method, position) for method, position, (callee, arg) in factory_edges
                         if arg in factories.get(callee, ()) and position not in factories[method]]
            if not additions:
                break
            for method, position in additions:
                factories[method].add(position)
        for path in factory_sources:
            for name in factory_names(source_text(self.read(path)), factories):
                self.dynamic_names[name].add(path)

        derived = set(self.window_bases)
        while True:
            additions = {name for name, sources in self.declarations.items() if name not in derived
                         and any(base in derived for _, base in sources)}
            if not additions:
                break
            derived.update(additions)
        window_types = derived - set(self.window_bases)
        domain_prefixes = Counter(words(name)[0].casefold() for name in self.declarations if words(name))
        self.domain_prefixes = {prefix for prefix, count in domain_prefixes.items() if count >= 3}
        regs = defaultdict(set)
        lookup_roots = self.root_values | {
            ref["old"].split("/", 1)[0].removesuffix(CLONE) for ref in self.references
            if ref["kind"] == "globalObject" and ref["old"]
        }
        for ref in self.references:
            key = ref.get("registrationKey")
            if ref["kind"] == "windowId" and key and ref["old"]:
                for path in self.known_keys.get(folded(key), ()):
                    regs[path].add(ref["old"])

        receiver_guids = {self.script_guids[row["receiverSource"]] for row in self.references
                          if row.get("receiverSource") in self.script_guids}
        receiver_scripts = (re.compile(rb"^  m_Script: \{fileID: -?\d+, guid: (?:"
                                       + b"|".join(guid.encode() for guid in sorted(receiver_guids)) + rb"),", re.M | re.I)
                            if receiver_guids else None)
        receiver_resources = {path for row in self.references if row.get("receiverResource")
                              for path in self.known_keys.get(folded(row["receiverResource"]), ())}
        for path in prefabs:
            # Plan and apply must pin the same inputs even if only apply has
            # Roslyn evidence that brings an out-of-scope receiver into view.
            raw = self.read(path)
            meta = path + ".meta"
            guid = guid_for(self.project / meta)
            if guid:
                self.read(meta)
            stem = Path(path).stem
            parts = Path(path).parts
            resource = "/".join(parts[parts.index("Resources") + 1:]) if "Resources" in parts else ""
            is_ui = folded(resource).startswith(folded(self.prefix))
            if not (path.endswith(".unity") or path in regs or stem in lookup_roots
                    or is_ui or stem in self.declarations or path in receiver_resources):
                if receiver_scripts is None or not receiver_scripts.search(raw):
                    continue
            asset = read_asset(path, source_text(raw), guid)
            self.assets[path] = asset
            selected = [root for root in asset.roots if root.name in lookup_roots]
            for root in asset.roots:
                self.templates[root.name].append((asset, root))
            if path.endswith(".unity"):
                if selected:
                    self.scoped[path] = {root.file_id for root in selected}
                continue
            under_prefix = asset.resources and folded(asset.resources).startswith(folded(self.prefix))
            qa_window = any(root.name in self.root_values and root.name not in self.dynamic_names for root in selected)
            if len(asset.roots) == 1 and (path in regs or (under_prefix and (stem in window_types or qa_window))):
                root = asset.roots[0]
                self.scoped[path] = {root.file_id}
                self.add_window(asset, root, regs[path])
            elif selected:
                self.scoped[path] = {root.file_id for root in selected}
            elif is_ui and len(asset.roots) == 1:
                self.scoped[path] = {asset.roots[0].file_id}
        known_guids = defaultdict(list)
        for asset in self.assets.values():
            if asset.guid and asset.path in self.scoped:
                known_guids[asset.guid].append(asset.path)
        for guid, asset_paths in sorted(known_guids.items()):
            if len(asset_paths) > 1:
                self.issues.append(dict(code="DUPLICATE_ASSET_GUID", assetGuid=guid, paths=asset_paths))
        self.build_aliases()
        for asset in self.assets.values():
            for node in asset.nodes.values():
                self.code_by_leaf[node.name].append((asset, node))
                self.projected_paths[asset.path, node.file_id] = node.path
                self.new_names[asset.path, node.file_id] = node.name
                for guid in node.scripts:
                    self.script_owners[guid].append((asset, node))
                    if script := self.script_names.get(guid):
                        self.script_instances[script].append((asset, node))
        type_assets = defaultdict(set)
        for row in self.references:
            if row.get("old") and row["kind"] in {"resourceKey", "unclassifiedResourceKey"}:
                assets = self.known_keys.get(folded(row["old"]), ())
                if assets:
                    stem = Path(row["sourceFile"]).stem
                    type_assets[stem].update(assets)
        for stem in self.declarations:
            hosts = (*self.templates.get(stem, ()), *self.script_instances.get(stem, ()))
            if not hosts:
                continue
            pending, seen, dependencies = [stem], set(), set()
            while pending:
                name = pending.pop()
                if name in seen:
                    continue
                seen.add(name)
                dependencies.update(type_assets[name])
                dependencies.update(asset.path for asset, _ in self.templates.get(name, ()) if name != stem)
                pending.extend(type_links[name] - seen)
                pending.extend(base for _, base in self.declarations.get(name, ()) if base)
            for host, _ in hosts:
                self.dependencies[host.path].update(dependencies - {host.path})
        raw_refs = self.references
        self.bind_selectors(scenarios)
        self.references = [row.copy() for row in raw_refs]
        self.bind_code()
        self.collect_references()
        bindings = self.animation_bindings()
        input_issues = self.issues.copy()
        while True:
            self.issues = input_issues.copy()
            self.build_nodes()
            self.references = [row.copy() for row in raw_refs]
            self.selectors.clear()
            self.bind_selectors(scenarios)
            self.bind_code()
            # Name collisions can introduce disagreement between previously bound
            # lookups that share a source span or a base implementation.
            pinned = len(self.pinned)
            self.collect_references(pending_only=True)
            if len(self.pinned) == pinned:
                break
        self.serialized_refs.clear()
        self.stage_animation_bindings(bindings)
        self.audit_yaml()
        self.validate_collisions()
        return self

    def add_window(self, asset, root, aliases):
        path = Path(asset.path)
        stem = path.stem
        content_key = asset.resources or ""
        if content_key and folded(content_key).startswith(folded(self.prefix)):
            content_key = self.prefix + content_key[len(self.prefix):]
        semantics = re.sub(r"(?:Window|UI)$", "", stem)
        parts = words(semantics)
        key_parts = content_key.split("/")
        route = "-".join(word.lower() for word in parts)
        type_sources = [source for source, _ in self.declarations[stem]]
        domain = self.window_domain(parts, key_parts, type_sources)
        window_id = f"{domain or 'ui'}.{route}"
        root_name = pascal(parts) + "Window"
        old = dict(windowName=stem, rootName=root.name, prefabPath=asset.path, contentKey=content_key)
        proposed = dict(windowName=window_id, rootName=root_name,
                        prefabPath=path.with_name(root_name + ".prefab").as_posix(),
                        contentKey="/".join((*key_parts[:-1], root_name)) if content_key else "")
        if len(type_sources) == 1:
            old.update(typeName=stem, typeSource=type_sources[0])
            proposed["typeName"] = root_name
        row = dict(id=window_id, prefabGuid=asset.guid, gameObjectFileId=root.file_id, old=old, new=proposed,
                   aliases=sorted({stem, root.name, *aliases}), needsReview=False)
        if not asset.guid:
            reason(row, "Prefab meta GUID is missing")
        elif not parts or not WINDOW_ID.fullmatch(window_id):
            reason(row, "window domain or semantics require review")
        elif len(type_sources) > 1:
            reason(row, "more than one source declares the possible window type")
        elif not self.window_names(row, proposed):
            reason(row, "window is missing a conventional Resources content key")
        previous = self.reviewed_windows.get(asset.path)
        if asset.guid and len(type_sources) < 2:
            reviewed(row, previous, ("reason",), lambda new: self.window_names(row, new))
        row["needsReview"] = "reason" in row
        self.windows[asset.path] = row

    def window_domain(self, parts, key_parts, sources):
        def usable(value):
            return bool(re.fullmatch("[a-z][a-z0-9-]*", value)) and value not in GENERIC_DIRECTORY

        segments = ([key_parts[-2]] if len(key_parts) > 2 else [])
        if len(sources) == 1:
            source = sources[0]
            if source in self.namespaces:
                segments += list(reversed(self.namespaces[source].split(".")[1:]))
            segments += list(reversed(Path(source).parts[:-1]))
        candidates = ["-".join(word.lower() for word in words(segment)) for segment in segments]
        prefix = parts[0].lower() if len(parts) > 1 else ""
        derived = next((candidate for candidate in candidates if usable(candidate) and
                        (candidate == prefix or candidate.split("-")[0] == prefix)), None)
        if not derived and prefix in self.domain_prefixes:
            derived = prefix
        if not derived and len(key_parts) > 2 and candidates and usable(candidates[0]):
            derived = candidates[0]
        if not derived and len(sources) == 1:
            components = Path(sources[0]).parts[:-1]
            for i, component in enumerate(components[:-1]):
                if component.casefold() in {"presentation", "widgets", "windows", "pages"}:
                    candidate = "-".join(word.lower() for word in words(components[i + 1]))
                    if usable(candidate):
                        derived = candidate
                        break
        return self.domain or derived or "ui"

    @staticmethod
    def window_names(row, names):
        if not isinstance(names, dict):
            return None
        root = names.get("rootName", "")
        identity = names.get("windowName", "")
        if not (isinstance(root, str) and PASCAL.fullmatch(root) and root.endswith("Window")
                and isinstance(identity, str) and WINDOW_ID.fullmatch(identity)):
            return None
        old = row["old"]
        key = old["contentKey"]
        required = dict(windowName=identity, rootName=root,
                        prefabPath=Path(old["prefabPath"]).with_name(root + ".prefab").as_posix(),
                        contentKey=key.rpartition("/")[0] + "/" + root if "/" in key else root if key else "")
        if "typeName" in old:
            required["typeName"] = root
        return dict(id=identity, new=required) if key and required == names else None

    def build_aliases(self):
        for path, roots in self.scoped.items():
            asset = self.assets[path]
            for root_id in sorted(roots):
                root = asset.nodes[root_id]
                aliases = self.windows[path]["aliases"] if path in self.windows else [root.name]
                for alias in aliases:
                    self.aliases[alias].append((asset, root))

    def dynamic_evidence(self, value):
        leaf = value.rstrip("/").rsplit("/", 1)[-1].removesuffix(CLONE)
        return sorted(self.dynamic_names.get(leaf, ()))

    def business_evidence(self, value, host=None):
        for part in value.strip("/").split("/"):
            stem, _, suffix = part.rpartition("_")
            type_templates = self.templates.get(stem, ())
            linked = {asset.path for asset, _ in type_templates}
            if (suffix.isdecimal() and self.type_suffix_sources and host and
                    linked & self.dependencies[host.path] and not linked & self.windows.keys()):
                return sorted(self.type_suffix_sources)
            for (prefix, count), sources in self.dynamic_patterns.items():
                if prefix:
                    if (part.startswith(prefix) and re.fullmatch(r"[0-9]+(?:_[0-9]+){" + str(count - 1) + "}",
                                                                part[len(prefix):]) and host and
                            any(Path(path).stem == Path(host.path).stem for path in sources)):
                        return sorted(sources)
                elif count == 3:
                    first, _, tail = part.partition("_")
                    if first.isdecimal() and any(tail[:i] in self.enum_values and
                                                tail[i + 1:] in self.enum_values
                                                for i, char in enumerate(tail) if char == "_"):
                        return sorted(sources)
        return []

    def collect_references(self, *, pending_only=False):
        if not pending_only:
            for name in self.code_by_leaf:
                proposed, issue = node_name(name)
                if not issue:
                    self.normalized_leaves[proposed].add(name)
        for row in (*self.selectors, *self.references):
            hold = row.get("needsReview") or row.get("verification") in {"runtime only", "lookup outside prefab rename scope"}
            if pending_only and not hold:
                continue
            targets = row.get("targets") or row.get("candidates") or (row,)
            affected = []
            for target in targets:
                asset = self.assets.get(target.get("assetPath"))
                if asset and (node := asset.nodes.get(target.get("gameObjectFileId"))):
                    affected.append((asset, node))
            if row.get("needsReview") and not row.get("receiverAnchors") and isinstance(row.get("old"), str) and (
                    row.get("candidateCount", 0) > len(affected) or not affected):
                affected = self.lexical_candidates(row["old"])
            old = row.get("old")
            if row.get("field") == "within" and isinstance(old, str) and "/" not in old:
                self.container_selectors.add(old.removesuffix(CLONE))
            depth = len(old.strip("/").split("/")) if isinstance(old, str) else 1
            for asset, node in affected:
                self.record_path(asset, node, row, pin=hold, depth=depth, newly_pinned_only=pending_only)
            # A path can end at a dynamically generated node whose static ancestors still need their old names.
            if isinstance(old, str) and hold and not row.get("receiverAnchors"):
                parts = old.strip("/").split("/")
                for length in range(1, len(parts)):
                    for asset, node in self.lexical_candidates("/".join(parts[:length])):
                        self.record_path(asset, node, row, pin=True, depth=length, newly_pinned_only=pending_only)

    def record_path(self, asset, node, row, *, pin=False, depth=1, newly_pinned_only=False):
        for _ in range(depth):
            if node is None:
                break
            key = asset.path, node.file_id
            if not newly_pinned_only or key not in self.pinned:
                self.node_refs[key].append(row)
            if pin:
                self.pinned.add(key)
            node = asset.nodes.get(node.parent)

    def lexical_candidates(self, value):
        parts = tuple(part.removesuffix(CLONE) for part in value.strip("/").split("/"))
        if parts not in self.path_candidates:
            self.path_candidates[parts] = [(asset, node) for asset, node in self.code_by_leaf.get(parts[-1], ())
                                           if node.path[-len(parts):] == parts]
        return self.path_candidates[parts]

    def build_nodes(self):
        self.nodes.clear()
        self.projected_leaf.clear()
        self.node_name_changes.clear()
        previous = {(r.get("assetPath"), r.get("gameObjectFileId")): r for r in self.approved.get("nodes", ())}
        for path, root_ids in self.scoped.items():
            asset = self.assets[path]
            window = self.windows.get(path)
            children = defaultdict(list)
            for node in asset.nodes.values():
                children[node.parent].append(node)
            if not asset.guid:
                self.issues.append(dict(code="ASSET_GUID_MISSING", path=path))
            self.issues.extend(dict(code="ASSET_HIERARCHY", path=path, reason=issue) for issue in asset.issues)
            proposed, siblings = {}, defaultdict(list)
            for node in sorted(asset.nodes.values(), key=lambda n: len(n.path)):
                if node.parent is None and node.file_id not in root_ids:
                    continue
                if node.parent is not None and node.parent not in proposed:
                    continue
                if node.parent is None and window:
                    name = window["new"]["rootName"] if not window["needsReview"] else node.name
                    proposed[node.file_id] = name, None
                    continue
                row = self.node_mapping(asset, node, children, previous.get((path, node.file_id)))
                proposed[node.file_id] = row["proposedName"], row
                siblings[node.parent].append(node)
            for nodes in siblings.values():
                occupied = set()
                reserved = {folded(proposed[node.file_id][0]) for node in nodes
                            if (path, node.file_id) in self.pinned or proposed[node.file_id][1]["needsReview"]}
                for node in sorted(nodes, key=lambda n: (
                        (path, n.file_id) not in self.pinned and not proposed[n.file_id][1]["needsReview"],
                        not proposed[n.file_id][1]["referenced"], n.span[0])):
                    name, row = proposed[node.file_id]
                    if (path, node.file_id) not in self.pinned and not row["needsReview"]:
                        if folded(name) in occupied | reserved:
                            role = row["role"]
                            base = name if name.endswith(role) else name + role
                            name = base
                            index = 2
                            while folded(name) in occupied | reserved:
                                suffix = str(index) if not row["referenced"] else self.ordinal_suffix(index)
                                name = base + suffix
                                index += 1
                            row["collisionResolved"] = True
                    occupied.add(folded(name))
                    proposed[node.file_id] = name, row
            for file_id, (name, row) in proposed.items():
                node = asset.nodes[file_id]
                parent = self.projected_paths.get((path, node.parent), ())
                self.projected_paths[path, file_id] = (*parent, name)
                self.new_names[path, file_id] = name
                if row:
                    row["newPath"] = list(self.projected_paths[path, file_id][1:])
                    if node.parent is None:
                        row["newRootName"] = name
                    self.nodes.append(row)
                if name != node.name:
                    self.node_name_changes.add(node.name)
        for asset in self.assets.values():
            for node in asset.nodes.values():
                self.projected_leaf[asset.path, self.new_names[asset.path, node.file_id]].append(node)

    @staticmethod
    def ordinal_suffix(index):
        names = ("Zero", "One", "Two", "Three", "Four", "Five", "Six", "Seven", "Eight", "Nine")
        return "".join(names[int(digit)] for digit in str(index))

    def node_mapping(self, asset, node, children, review):
        key = asset.path, node.file_id
        role = role_for(node, self.script_names)
        referenced = bool(self.node_refs[key])
        proposed, issue = semantic_name(node, role, self.text_keys)
        if not referenced:
            if issue or node.name.startswith("m_"):
                proposed = role
            issue = None
        elif issue:
            direct_children = children[node.file_id]
            if len(direct_children) == 1 and role in {"Container", "Root"}:
                child = direct_children[0]
                child_role = role_for(child, self.script_names)
                stem, child_issue = semantic_name(child, child_role, self.text_keys)
                if not child_issue and len(words(stem)) > 1 and child_role not in {"Container", "Root"}:
                    proposed, issue = stem + "Container", None
            parent = asset.nodes.get(node.parent)
            unnamed = {"GameObject", "Node"}
            if (issue and node.name in unnamed and parent and direct_children and
                    sum(sibling.name in unnamed for sibling in children[parent.file_id]) == 1):
                stem, parent_issue = semantic_name(parent, role_for(parent, self.script_names), self.text_keys)
                if not parent_issue and len(words(stem)) > 1:
                    proposed, issue = stem + ("Content" if stem.endswith("Container") else "Container"), None
            if issue and role not in {"Container", "Root"} and parent:
                parent_role = role_for(parent, self.script_names)
                stem, parent_issue = semantic_name(parent, parent_role, self.text_keys)
                if not parent_issue and not stem.endswith(role):
                    proposed, issue = stem + ("Label" if role == "Text" else role), None
            for source in node.scripts if issue else ():
                component = self.script_names.get(source, "")
                if component and component not in {"Transform", "RectTransform", "MonoBehaviour"} and PASCAL.fullmatch(component):
                    proposed, issue = component, None
                    break
        if not issue and proposed != node.name:
            if proposed in self.container_selectors:
                proposed += "Container" if role != "Container" or not proposed.endswith("Container") else "Content"
            has_clone_reference = any(row.get("kind") == "cloneTemplateName" and
                                      isinstance(row.get("old"), str) and row["old"].endswith(CLONE)
                                      for row in self.node_refs[key])
            competing_names = self.normalized_leaves.get(proposed, set()) - {node.name}
            if node.parent is not None and has_clone_reference and (proposed in self.templates or competing_names):
                proposed += "Template"
        if review and (review.get("oldPath") != list(node.path[1:]) or
                       (node.parent is None and review.get("oldRootName") != node.name)):
            fail("RENAME_STALE", asset.path, f"Reviewed node {node.file_id} has a different old path")
        if review and review.get("needsReview") is False and review.get("reviewReason", "").strip():
            names = review.get("newPath")
            proposed = review.get("newRootName") if node.parent is None else names[-1] if isinstance(names, list) and names else None
            if not isinstance(proposed, str) or (proposed != node.name and not PASCAL.fullmatch(proposed)):
                fail("RENAME_NAME_INVALID", asset.path, f"Invalid reviewed node name for {node.file_id}")
            issue = None
        if key in self.pinned or issue:
            proposed = node.name
        row = dict(**self.identity(asset, node), oldPath=list(node.path[1:]), proposedName=proposed,
                   needsReview=bool(issue), referenced=referenced, role=role)
        if node.parent is None:
            row["oldRootName"] = node.name
        if issue:
            row["reason"] = issue
        elif review and review.get("reviewReason"):
            row["reviewReason"] = review["reviewReason"]
        return row

    @staticmethod
    def reviewed_target(review, old, candidates):
        if not review or review.get("needsReview") is not False:
            return candidates
        if review.get("old") != old:
            fail("RENAME_STALE", review["scenarioPath"], review["pointer"])
        return [(asset, node) for asset, node in candidates
                if asset.guid == review.get("assetGuid") and node.file_id == review.get("gameObjectFileId")]

    def bind_root(self, old, *, qa=True, review=None):
        absolute = old.startswith("/")
        first, sep, tail = old.lstrip("/").partition("/")
        candidates = self.aliases.get(first.removesuffix(CLONE), ())
        if not candidates and not absolute:
            candidates = self.code_by_leaf.get(first.removesuffix(CLONE), ())
        # For global Unity lookups only a real root name is a valid original target.
        if not qa:
            candidates = [(asset, node) for asset, node in candidates if node.parent is None and node.name == first.removesuffix(CLONE)]
        if sep:
            candidates = [(asset, node) for asset, root in candidates for node in matches(asset, root, tail, exact=True)]
        candidates = self.reviewed_target(review, old, candidates)
        if len(candidates) != 1:
            if qa and not candidates and (sources := self.dynamic_evidence(old)):
                return None, dict(kind="dynamicFactory", verification="runtime only", factorySources=sources)
            return None, dict(reason=f"root matches {len(candidates)} objects",
                              candidates=[self.identity(asset, node) for asset, node in candidates])
        asset, root = candidates[0]
        window = self.windows.get(asset.path)
        if window and window["needsReview"]:
            return (asset, root), dict(**self.identity(asset, root), reason="window naming requires review")
        name = self.new_names[asset.path, root.file_id]
        is_window = window and root.parent is None and not sep
        names = self.projected_paths[asset.path, root.file_id]
        result = dict(**self.identity(asset, root), new=window["id"] if is_window and qa else
                      ("/" if absolute else "") + projected(old.lstrip("/"), names),
                      kind="windowId" if is_window and qa else "sceneRoot")
        if review:
            result["reviewReason"] = review["reviewReason"]
        return (asset, root), result

    def identity(self, asset, node):
        window = self.windows.get(asset.path)
        return dict(windowId=window["id"] if window else None, assetPath=asset.path,
                    assetGuid=asset.guid, gameObjectFileId=node.file_id)

    def bind_node(self, asset, root, candidates, old, *, review=None, step=None, field=None, exact=False):
        original_asset = asset
        if step and len(candidates) > 1 and field in {"click", "waitClick", "waitClickPriority"}:
            selected = {f for f in ("matchIndex", "clickOccurrence", "occurrence", "clickText", "clickSprite",
                                    "itemText", "withinCard", "clickHidden") if step.get(f)}
            if selected and len({projected(old, self.projected_paths[asset.path, n.file_id]) for n in candidates}) == 1:
                return None, dict(kind="filteredInstances", verification="runtime only",
                                  candidates=[self.identity(asset, n) for n in candidates],
                                  filters=sorted(selected))
        if not candidates and step and (template := self.template_target(asset, root, old, exact=exact)):
            asset, root, node, name = template
            if field == "within" and step.get("itemText"):
                return (asset, node), dict(kind="business", verification="runtime only",
                                           candidates=[self.identity(asset, node)], filters=["itemText"])
            if asset.resources and root.name in old.split("/"):
                # A resource dependency proves the template, but its loader can name the instance
                # independently of the serialized root. Keep the whole selector until reviewed.
                return (asset, node), dict(**self.identity(asset, node), new=old,
                                          reason="runtime resource instance name requires review")
            return (asset, node), dict(**self.identity(asset, node), relativeToFileId=root.file_id,
                                       new=name, kind="cloneTemplateName", hostAssetPath=original_asset.path,
                                       templateSelector=old.split("/")[-1])
        if not candidates and step:
            if sources := self.dynamic_evidence(old):
                return None, dict(kind="dynamicFactory", verification="runtime only", factorySources=sources)
            if sources := self.business_evidence(old, asset):
                return None, dict(kind="business", verification="runtime only", factorySources=sources)
        candidates = [node for _, node in self.reviewed_target(review, old, [(asset, node) for node in candidates])]
        if len(candidates) != 1:
            return None, dict(reason=f"selector matches {len(candidates)} nodes",
                              candidates=[self.identity(asset, node) for node in candidates])
        node = candidates[0]
        path = self.projected_paths.get((asset.path, node.file_id), node.path)
        new = projected(old, path)
        if step and not exact and field != "within":
            new = self.unique_suffix(asset, root, node, new, path)
        result = dict(**self.identity(asset, node), relativeToFileId=root.file_id, new=new)
        if review and review.get("needsReview") is False:
            if isinstance(review.get("new"), str):
                result["new"] = review["new"]
            result["reviewReason"] = review["reviewReason"]
        return (asset, node), result

    def unique_suffix(self, asset, root, target, new, path):
        parts = tuple(part.removesuffix(CLONE) for part in new.split("/"))
        candidates = self.projected_leaf.get((asset.path, parts[-1]), ())
        relative = path[len(root.path):]
        if len(relative) <= len(parts):
            return new
        for node in candidates:
            if node.file_id == target.file_id or not under(asset, node, root):
                continue
            other = self.projected_paths[asset.path, node.file_id][len(root.path):]
            if len(other) >= len(parts) and other[-len(parts):] == parts:
                return "/".join((*relative[:-len(parts)], new))
        return new

    def template_target(self, host, anchor, old, *, exact):
        parts = old.split("/")
        linked_paths = self.dependencies[host.path]
        resolved, external = [], []
        for index, part in enumerate(parts):
            key = part.removesuffix(CLONE)
            for asset, root in self.templates.get(key, ()):
                if asset.path == host.path or (not part.endswith(CLONE) and asset.path not in linked_paths):
                    continue
                tail = "/".join(parts[index + 1:])
                for node in matches(asset, root, tail, exact=True) if tail else [root]:
                    names = self.projected_paths[asset.path, node.file_id]
                    prefix = "/".join(parts[:index])
                    if prefix:
                        ancestors = matches(host, anchor, prefix, exact=exact)
                        if len(ancestors) != 1:
                            continue
                        prefix = projected(prefix, self.projected_paths[host.path, ancestors[0].file_id]) + "/"
                    candidates = resolved if asset.path in linked_paths else external
                    candidates.append((asset, root, node, prefix + projected("/".join(parts[index:]), names)))
        if not resolved and not exact and anchor.parent is None:
            for path in sorted(linked_paths):
                if path not in self.assets:
                    continue
                asset = self.assets[path]
                for root in asset.roots:
                    for node in matches(asset, root, old):
                        names = self.projected_paths[asset.path, node.file_id]
                        resolved.append((asset, root, node, projected(old, names)))
        unique = {(asset.path, node.file_id): (asset, root, node, name)
                  for asset, root, node, name in (resolved or external)}
        return next(iter(unique.values())) if len(unique) == 1 else None

    def bind_selectors(self, sources):
        for path, parsed in self.steps.items():
            for location, step in parsed:
                def review(pointer):
                    return self.reviewed_selectors.get((path, pointer))

                for row in selector_rows(location, step, self.bind_root, self.bind_node, review=review):
                    field = row["field"]
                    root_field = field if field in ROOT_FIELDS else ROOT_TARGETS.get(field, "root")
                    context = step.get(root_field)
                    if root_field == "observe" and not context:
                        context = step.get("root")
                    self.selectors.append(dict(scenarioPath=path, caseIds=sources[path]["caseIds"],
                                               contextRoot=context, **row))

    def code_receivers(self, row):
        if key := row.get("receiverResource"):
            paths = self.known_keys.get(folded(key), ())
            if len(paths) != 1:
                return []
            asset = self.assets[paths[0]]
            owners = [(asset, root) for root in asset.roots]
        else:
            guid = self.script_guids.get(row.get("receiverSource"))
            owners = self.script_owners.get(guid, ())
        if not owners or any(asset.issues for asset, _ in owners):
            return []
        path = row.get("receiverPath")
        anchors = [(asset, lookup(asset, root, path) if path else root) for asset, root in owners]
        if any(anchor is None for _, anchor in anchors):
            return []
        return list({(asset.path, anchor.file_id): (asset, anchor) for asset, anchor in anchors}.values())

    def bind_relative_code(self, row):
        old = row["old"]
        anchors = self.code_receivers(row)
        if not anchors:
            reason(row, "lookup receiver or inherited hierarchy needs binding evidence")
            return
        row["receiverAnchors"] = [self.identity(asset, root) for asset, root in anchors]
        resolved = [dict(self.identity(asset, node), relativeToFileId=root.file_id,
                         new=projected(old, self.projected_paths[asset.path, node.file_id]))
                    for asset, root in anchors if (node := lookup(asset, root, old)) is not None]
        row["targets"] = resolved
        if row.get("receiverResource") or any(asset.path not in self.scoped or not asset.path.endswith(".prefab")
                                              for asset, _ in anchors):
            row["verification"] = "lookup outside prefab rename scope"
        elif len(resolved) != len(anchors) or len({target["new"] for target in resolved}) != 1:
            reason(row, "lookup receiver or inherited hierarchy needs binding evidence")
        else:
            row.update(resolved[0])

    def bind_code(self):
        windows_by_key = defaultdict(list)
        for path, row in self.windows.items():
            if row["old"]["contentKey"]:
                windows_by_key[folded(row["old"]["contentKey"])].append(path)
        rows = []
        for row in self.references:
            kind, old, source = row["kind"], row["old"], row["sourceFile"]
            if kind in {"resourceKey", "unclassifiedResourceKey"}:
                if old is None and not (self.prefix.casefold() in row.get("expression", "").casefold()
                                        or row["api"] in REGISTRY):
                    continue
                paths = windows_by_key.get(folded(old or ""), [])
                if old and not paths:
                    if folded(old) in self.known_keys or not folded(old).startswith(folded(self.prefix)):
                        continue
                if kind == "unclassifiedResourceKey":
                    if not paths:
                        continue
                    if len(paths) == 1:
                        window = self.windows[paths[0]]
                        row.update(new=window["new"]["contentKey"], windowId=window["id"], assetPath=paths[0],
                                   kind="resourceKey")
                    else:
                        reason(row, "resource key literal matches multiple window assets")
                elif len(paths) == 1:
                    window = self.windows[paths[0]]
                    row.update(new=window["new"]["contentKey"], windowId=window["id"], assetPath=paths[0])
                else:
                    reason(row, f"resource key matches {len(paths)} window Prefabs")
            elif kind == "windowId" and old:
                candidates = self.aliases.get(old, ())
                if row.get("registrationKey"):
                    registered = windows_by_key.get(folded(row["registrationKey"]), [])
                    candidates = [(asset, node) for asset, node in candidates if asset.path in registered]
                candidates = [(asset, node) for asset, node in candidates if asset.path in self.windows]
                if len(candidates) == 1:
                    asset, node = candidates[0]
                    row.update(self.identity(asset, node), new=self.windows[asset.path]["id"])
                else:
                    reason(row, f"window ID matches {len(candidates)} registered assets")
            elif kind == "globalObject" and old:
                root_name, sep, tail = old.lstrip("/").partition("/")
                target, result = self.bind_root(root_name, qa=False)
                result.pop("kind", None)
                if not row.get("sink"):
                    reason(row, "lookup receiver or inherited hierarchy needs binding evidence")
                elif target:
                    asset, root = target
                    row["receiverAnchors"] = [self.identity(asset, root)]
                    if sep:
                        node = lookup(asset, root, tail)
                        found, child = self.bind_node(asset, root, [node] if node else [], tail)
                        result = {**child, "new": result["new"] + "/" + child["new"]} if found and "new" in result else result if found else child
                    if "new" in result and old.startswith("/"):
                        result["new"] = "/" + result["new"]
                    if "reason" in result:
                        result["needsReview"] = True
                    if asset.path not in self.scoped or not asset.path.endswith(".prefab"):
                        result.update(new=old, verification="lookup outside prefab rename scope")
                    row.update(result)
                else:
                    row.update(result, needsReview=True)
            elif kind == "nodePath" and old:
                self.bind_relative_code(row)
            elif kind == "computedResourceKey":
                reason(row, "computed Resources key has no statically proven window target")
            elif kind == "unclassifiedNodeName":
                affected = [(asset, node) for asset, node in self.code_by_leaf.get(old.removesuffix(CLONE), ())
                            if asset.path in self.scoped]
                if not affected:
                    continue
                row["candidates"] = [self.identity(asset, node) for asset, node in affected]
                reason(row, "name assignment or comparison requires a bound runtime object")
            elif kind == "reflectionType":
                if old and any(old.split(".")[-1] == w["old"].get("typeName") for w in self.windows.values()):
                    reason(row, "reflection or component lookup requires explicit type identity")
                else:
                    continue
            elif old is None and re.fullmatch(r"(?:this\.)?[A-Za-z_]\w*", row.get("expression", "")):
                row["verification"] = "runtime value forwarded"
            else:
                reason(row, "computed lookup requires runtime binding evidence")
            if row.get("unsafeConstant") and "new" in row:
                reason(row, "constant has other uses outside the proven lookup sites")
            row.setdefault("new", old)
            row.setdefault("needsReview", False)
            if row.get("assetPath") in self.windows and self.windows[row["assetPath"]]["needsReview"]:
                reason(row, "dependent window naming requires review")
            rows.append(row)
        self.references = rows
        by_span = defaultdict(list)
        for row in self.references:
            if "span" in row:
                by_span[row["sourceFile"], *row["span"]].append(row)
        for group in by_span.values():
            if len({r["new"] for r in group}) > 1 or any(r["needsReview"] for r in group):
                for row in group:
                    if not row["needsReview"]:
                        reason(row, "source span is shared with an unresolved lookup")

    def animation_bindings(self):
        metadata, documents = {}, {}
        for path in self.yaml_paths:
            if Path(path).suffix not in {".anim", ".controller", ".overridecontroller", ".mask", ".playable"}:
                continue
            text = source_text(self.read(path))
            if not text.startswith("%YAML"):
                continue
            guid = guid_for(self.project / (path + ".meta"))
            if guid:
                self.read(path + ".meta")
                metadata[guid] = path, {value.lower() for value in ASSET_GUID.findall(text)}
            documents[path] = text

        owners = defaultdict(dict)
        for asset in self.assets.values():
            for guid, local_id in asset.animation_owners:
                if local_id not in asset.nodes:
                    continue
                pending, visited = [guid], set()
                while pending:
                    target = pending.pop()
                    if target in visited or target not in metadata:
                        continue
                    visited.add(target)
                    path, links = metadata[target]
                    owners[path][asset.path, local_id] = asset, asset.nodes[local_id]
                    pending.extend(links - visited)

        result = []
        for path, text in documents.items():
            for match in PATH_BINDING.finditer(text):
                token = match[1].rstrip()
                old = token.strip("\"'")
                if not old or old.isdecimal():
                    continue
                anchors = owners.get(path)
                if not anchors:
                    self.unowned_paths += 1
                    continue
                found = [(asset, root, node) for asset, root in anchors.values()
                         for node in matches(asset, root, old, exact=True)]
                if not any(asset.path in self.scoped for asset, _, _ in found):
                    continue
                row = dict(assetPath=path, kind="serializedPath", old=old, token=token,
                           span=[match.start(1), match.start(1) + len(token)])
                # A shared clip stores one path for all of its controller users. Keep that path
                # when ownership is shared or the input already had a missing binding.
                shared = len(anchors) != 1 or len(found) != 1
                for asset, root, node in found:
                    self.record_path(asset, node, row, pin=shared, depth=len(node.path) - len(root.path))
                if shared:
                    self.retained_serialized_paths += 1
                result.append((row, found))
        return result

    def stage_animation_bindings(self, bindings):
        hashes = defaultdict(dict)
        for row, targets in bindings:
            old = row["old"]
            names = {projected(old, self.projected_paths[asset.path, node.file_id]) for asset, _, node in targets}
            if len(names) != 1:
                self.issues.append(dict(code="SERIALIZED_PATH_CONFLICT", path=row["assetPath"], old=old,
                                        candidates=sorted(names)))
                continue
            new = names.pop()
            if new == old:
                continue
            self.serialized_refs.append(dict(row, new=new, targets=[dict(**self.identity(asset, node),
                relativeToFileId=root.file_id) for asset, root, node in targets]))
            if row["assetPath"].endswith(".anim"):
                hashes[row["assetPath"]][str(zlib.crc32(old.encode()))] = str(zlib.crc32(new.encode()))
        for path, changes in hashes.items():
            for match in PATH_BINDING.finditer(source_text(self.read(path))):
                old = match[1].strip()
                if old in changes:
                    self.serialized_refs.append(dict(assetPath=path, kind="serializedPathHash", old=old,
                        new=changes[old], token=old, span=[match.start(1), match.start(1) + len(old)]))

    def audit_yaml(self):
        keys = defaultdict(list)
        for row in self.windows.values():
            old, new = row["old"], row["new"]
            for key in ("prefabPath", "contentKey"):
                if old[key] and old[key] != new[key]:
                    keys[key, folded(old[key])].append(row)
            for alias in row["aliases"]:
                keys["windowName", alias].append(row)
        for filename in sorted(set(self.yaml_paths) | self.scoped.keys()):
            raw = self.read(filename)
            if not raw.startswith((b"%YAML", b"\xef\xbb\xbf%YAML")):
                continue
            text = source_text(raw)
            for match in SERIALIZED_KEY.finditer(text):
                field, scalar = match[1], match[2].rstrip()
                if scalar.startswith('"'):
                    try:
                        old = json.loads(scalar)
                    except ValueError:
                        continue
                else:
                    old = scalar[1:-1].replace("''", "'") if scalar.startswith("'") and scalar.endswith("'") else scalar
                if not isinstance(old, str):
                    continue
                key = "prefabPath" if field == "m_AssetPath" else "windowName" if field in {"windowId", "m_WindowId"} else "contentKey"
                candidates = keys.get((key, old if key == "windowName" else folded(old)), ())
                if not candidates:
                    continue
                if len(candidates) != 1 or candidates[0]["needsReview"]:
                    self.issues.append(dict(code="SERIALIZED_KEY_BINDING", path=filename, old=old, field=field,
                                            reason="serialized key has no unique reviewed window"))
                    continue
                row = candidates[0]
                self.serialized_refs.append(dict(assetPath=filename, field=field, old=old, new=row["new"][key],
                                                 windowId=row["id"], prefabGuid=row["prefabGuid"],
                                                 span=[match.start(2), match.start(2) + len(scalar)], token=scalar))

    def validate_collisions(self):
        def duplicates(rows, kind):
            bucket = defaultdict(list)
            for key, identity in rows:
                bucket[key].append(identity)
            self.issues.extend(dict(code=kind, value=key, objects=objects)
                               for key, objects in bucket.items() if len(objects) > 1)

        windows = list(self.windows.values())
        duplicates(((r["id"], r["old"]["prefabPath"]) for r in windows), "WINDOW_ID_COLLISION")
        duplicates(((folded(r["new"]["contentKey"]), r["old"]["prefabPath"]) for r in windows
                    if r["new"]["contentKey"]), "RESOURCE_KEY_COLLISION")
        duplicates(((folded(r["new"]["prefabPath"]), r["old"]["prefabPath"]) for r in windows), "PREFAB_PATH_COLLISION")
        for row in windows:
            old, new = row["old"], row["new"]
            for suffix in ("", ".meta"):
                target = new["prefabPath"] + suffix
                existing = self.paths.get(folded(target))
                if existing and existing != old["prefabPath"] + suffix:
                    self.issues.append(dict(code="DESTINATION_EXISTS", path=target, existing=existing))
            occupied = self.known_keys.get(folded(new["contentKey"]), ())
            if any(path != old["prefabPath"] for path in occupied):
                self.issues.append(dict(code="RESOURCE_KEY_OCCUPIED", value=new["contentKey"], paths=occupied))
        for path, roots in self.scoped.items():
            asset = self.assets[path]
            siblings = defaultdict(list)
            for node in asset.nodes.values():
                if node.file_id not in roots and (path, node.file_id) in self.new_names:
                    siblings[node.parent, folded(self.new_names[path, node.file_id])].append(node)
            for key, nodes in siblings.items():
                if len(nodes) > 1 and any(self.new_names[path, node.file_id] != node.name for node in nodes):
                    self.issues.append(dict(code="SIBLING_NAME_COLLISION", path=path, value=key[1],
                                            objects=[self.identity(asset, node) for node in nodes]))

    def review_by_window(self):
        grouped = defaultdict(dict)
        for kind, rows in (("window", self.windows.values()), ("node", self.nodes),
                           ("code", self.references), ("selector", self.selectors)):
            for row in rows:
                if not row["needsReview"]:
                    continue
                targets = row.get("targets") or row.get("candidates") or (row,)
                windows = {target["windowId"] for target in targets if target.get("windowId")}
                context = row.get("contextRoot")
                if kind == "selector" and isinstance(context, str):
                    aliases = {self.windows[asset.path]["id"] for asset, _ in self.aliases.get(context.removesuffix(CLONE), ())
                               if asset.path in self.windows}
                    window = next(iter(aliases)) if len(aliases) == 1 else context
                elif len(windows) == 1:
                    window = next(iter(windows))
                else:
                    window = row.get("assetPath") or row.get("sourceFile") or "<unbound>"
                old = row.get("old", row.get("oldPath"))
                classification = row.get("reviewClassification")
                key = (kind, str(old), row["reason"], classification,
                       row.get("gameObjectFileId") if kind == "node" else None)
                entry = grouped[window].setdefault(key, dict(kind=kind, old=old, reason=row["reason"],
                                                             classification=classification, references=[]))
                if kind == "node":
                    entry.update(assetPath=row["assetPath"], fileId=row["gameObjectFileId"], role=row["role"])
                    asset = self.assets[row["assetPath"]]
                    node = asset.nodes[row["gameObjectFileId"]]
                    entry.update(components=sorted(set(node.components + [self.script_names.get(g, g) for g in node.scripts])),
                                 callbacks=sorted(set(node.callbacks)), textKeys=sorted(set(node.text_keys)))
                    related = self.node_refs[asset.path, node.file_id]
                else:
                    related = (row,)
                for reference in related:
                    where = {k: reference[k] for k in ("sourceFile", "line", "scenarioPath", "pointer", "assetPath", "span")
                             if k in reference}
                    if where and where not in entry["references"]:
                        entry["references"].append(where)
        return {name: list(entries.values()) for name, entries in sorted(grouped.items())}

    def map(self, suite, scenarios, source_commit):
        inventory = hashlib.sha256()
        for path, sha in sorted(self.hashes.items()):
            inventory.update(f"{path}\0{sha}\n".encode())
        issue_counts = Counter(issue["code"] for issue in self.issues)
        review = Counter(w["needsReview"] for w in self.windows.values())
        counts = dict(windows=len(self.windows), nodes=len(self.nodes), stringReferences=len(self.references),
                      selectors=len(self.selectors), scenarios=len(scenarios), cases=suite["caseCount"],
                      serializedReferences=len(self.serialized_refs),
                      windowNeedsReview=review[True], nodeNeedsReview=sum(r["needsReview"] for r in self.nodes),
                      referenceNeedsReview=sum(r["needsReview"] for r in self.references),
                      selectorNeedsReview=sum(r["needsReview"] for r in self.selectors),
                      runtimeSelectors=sum(r.get("verification") == "runtime only" for r in self.selectors),
                      staticIssues=len(self.issues),
                      unreferencedNodes=sum(not row["referenced"] for row in self.nodes),
                      pinnedNodes=len(self.pinned),
                      collisionsResolved=sum(row.get("collisionResolved", False) for row in self.nodes),
                      ownerlessSerializedPaths=self.unowned_paths,
                      retainedSerializedPaths=self.retained_serialized_paths,
                      preservedCodeLookups=sum(r.get("verification") == "lookup outside prefab rename scope"
                                               for r in self.references))
        counts["needsReview"] = sum(counts[k] for k in ("windowNeedsReview", "nodeNeedsReview",
                                                       "referenceNeedsReview", "selectorNeedsReview", "staticIssues"))
        return dict(schemaVersion=1, sourceCommit=source_commit, inputsSha256=inventory.hexdigest(),
                    rules=dict(resourcePrefix=self.prefix, domain=self.domain, windowBases=self.window_bases,
                               navigationSource=self.navigation_source),
                    suite=suite, counts=counts,
                    scenarios=[dict(scenarioPath=path, sha256=row["sha256"], caseIds=row["caseIds"])
                               for path, row in scenarios.items()], windows=list(self.windows.values()),
                    nodes=self.nodes, codeReferences=self.references, selectors=self.selectors,
                    serializedReferences=self.serialized_refs, staticIssues=self.issues,
                    staticIssueCounts=dict(issue_counts))
