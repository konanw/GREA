"""Stage semantic codec extraction and canonical numeric implementations for layer-move."""
from collections import defaultdict
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from grea.kernel.errors import fail
from grea.kernel.io import sha, write_json

from . import layer_plan

BOM = b"\xef\xbb\xbf"


def options(path, rules):
    data = layer_plan.read_json(path)
    if not isinstance(data, dict) or set(data) - {"codecs", "numeric", "shareValues", "numericAssembly"}:
        fail("LAYER_TRANSFORMS", path, "Expected codecs, numeric, shareValues, or numericAssembly")
    codecs = data.get("codecs", [])
    numeric = data.get("numeric", [])
    if (not isinstance(codecs, list) or any(
            not isinstance(row, dict) or set(row) != {"interface", "typePattern"}
            or any(not isinstance(value, str) or not value for value in row.values())
            or "::" not in row["interface"] for row in codecs)
            or not isinstance(numeric, list) or any(not isinstance(name, str) or not name for name in numeric)
            or not isinstance(data.get("shareValues", False), bool)):
        fail("LAYER_TRANSFORMS", path, "Use assembly-qualified interface IDs, full type patterns, and numeric metadata names")
    domain = rules.layers.get("Domain")
    host = data.get("numericAssembly", domain)
    if data.get("shareValues") and not domain:
        fail("LAYER_TRANSFORMS", path, "Shared values require a Domain layer")
    hosts = (rules.sources - layer_plan.PREDEFINED) | ({domain} if domain else set())
    if numeric and (not isinstance(host, str) or host not in hosts):
        fail("LAYER_TRANSFORMS", path, "Choose Domain or a configured source asmdef to host the numeric implementation")
    return dict(codecs=codecs, numeric=sorted(set(numeric)), sources=sorted(rules.sources),
                shareValues=data.get("shareValues", False), numericAssembly=host)


def _edit(start, end, text=""):
    return dict(start=start, end=end, text=text, order=0)


def _apply(text, edits, start=0, end=None):
    """Roslyn spans are UTF-16 code-unit ranges. Compose insertions at shared boundaries."""
    end = len(text) // 2 if end is None else end
    cursor = start
    spans = []
    for edit in sorted(edits, key=lambda row: (row["start"], row["end"], row["order"])):
        left, right = edit["start"], edit["end"]
        if not cursor <= left <= right <= end:
            raise ValueError(f"Overlapping or invalid source edit at {left}:{right}")
        spans.append(text[cursor * 2:left * 2])
        spans.append(edit["text"].encode("utf-16-le"))
        cursor = right
    spans.append(text[cursor * 2:end * 2])
    return b"".join(spans).decode("utf-16-le")


def _inside(edit, span):
    return span["start"] <= edit["start"] < span["end"] and edit["end"] <= span["end"]


def _source(project, path, digest):
    data = (project / path).read_bytes()
    if sha(data) != digest:
        fail("LAYER_INPUT_CHANGED", path, "Source differs from Roslyn transform evidence")
    bom = BOM if data.startswith(BOM) else b""
    return bom, data[len(bom):].decode("utf-8").encode("utf-16-le")


def _write_source(project, path, data, *, guid_seed=None, occupied=None):
    file = project / path
    if guid_seed is not None:
        meta = Path(str(file) + ".meta")
        guid = sha256(guid_seed.encode()).hexdigest()[:32]
        if file.exists() or meta.exists() or guid in occupied:
            fail("LAYER_TRANSFORMS", path, "Generated script path or GUID already exists")
        meta.write_text(f"fileFormatVersion: 2\nguid: {guid}\n", encoding="utf-8", newline="\n")
        occupied.add(guid)
    file.write_bytes(data)


def _codec_rewrites(project, proofs, layout, profiles, protected, occupied):
    declarations = [{row["key"]: row for row in proof["codecs"]} for proof in proofs]
    holds = defaultdict(set)
    sites = defaultdict(list)
    for proof in proofs:
        for row in proof["holds"]:
            holds[row["key"]].add((row["path"], row["reason"]))
        calls = defaultdict(list)
        for row in proof["calls"]:
            calls[row["key"]].append(row)
        for key, rows in calls.items():
            rows.sort(key=lambda row: (row["path"], row["edits"][0]["start"], row["edits"][0]["order"]))
            sites[key].append(rows)

    selected = {}
    for key in sorted(set().union(*(table.keys() for table in declarations)) | holds.keys()):
        left, right = (table.get(key) for table in declarations)
        item = left or right
        if left != right:
            holds[key].add((item["path"], "codec_profiles_differ"))
        if not item:
            continue
        # A script referenced by Unity has an independent type/assembly identity.
        if item["path"] in protected:
            holds[key].add((item["path"], "script_identity_in_use"))
        rows = sites[key]
        if rows and (len(rows) != 2 or rows[0] != rows[1]):
            holds[key].add((item["path"], "codec_call_profiles_differ"))
        path = Path(item["path"])
        target = path.with_name(path.stem + "Codec.cs").as_posix()
        if (project / target).exists() or (project / (target + ".meta")).exists() or layout.owner(target) != item["assembly"]:
            holds[key].add((target, "codec_path_collision"))
        if not holds[key]:
            selected[key] = dict(item, target=target)

    edits_by_file = defaultdict(list)
    for key in selected:
        for call in (sites[key][0] if sites[key] else ()):
            edits_by_file[call["path"]].append(call)
    by_file = {row["path"]: row for row in selected.values()}
    rows = []
    for path in sorted(by_file.keys() | edits_by_file.keys()):
        item = by_file.get(path)
        calls = edits_by_file[path]
        hashes = {row["sha256"] for row in calls}
        if item:
            hashes.add(item["sha256"])
        if len(hashes) != 1:
            fail("LAYER_INPUT_CHANGED", path, "Conflicting source hashes for codec edits")
        bom, text = _source(project, path, hashes.pop())
        edits = [edit for call in calls for edit in call["edits"]]
        if item:
            methods = item["methods"]
            method_code = [_apply(text, [*method["edits"], *(edit for edit in edits if _inside(edit, method))],
                                  method["start"], method["end"]) for method in methods]
            newline = "\r\n" if b"\r\x00\n\x00" in text else "\n"
            body = item["header"] + newline + "{" + newline + newline.join(method_code) + newline + "}"
            codec = _apply(text, [_edit(item["classStart"], item["classEnd"], body)])
            _write_source(project, item["target"], bom + codec.encode(), guid_seed=item["key"] + ":codec",
                          occupied=occupied)
            edits = [edit for edit in edits if not any(_inside(edit, method) for method in methods)]
            edits.extend(_edit(method["start"], method["end"]) for method in methods)
            edits.append(_edit(item["baseStart"], item["baseEnd"]))
            for profile in profiles.values():
                profile[item["assembly"]]["files"].append(dict(logical=item["target"], path=str(project / item["target"])))
            rows.append(dict(id=item["key"], path=path, codec=item["codec"], codecPath=item["target"],
                             methods=[method["name"] for method in methods], decision="split",
                             callSites=len(sites[item["key"]][0]) if sites[item["key"]] else 0))
        _write_source(project, path, bom + _apply(text, edits).encode())
    rows.extend(dict(id=key, decision="retain", reasons=[dict(path=path, reason=reason)
                     for path, reason in sorted(reasons)]) for key, reasons in sorted(holds.items()) if reasons)
    return rows, sorted(by_file)


def _numeric_rewrites(project, proofs, layout, rules, profiles, config, by_path, by_guid, used):
    if not config["numeric"]:
        return [], set()
    host = config["numericAssembly"]
    directory, definition = layout.definitions[host]
    by_name = [{name: sorted((row for row in proof["numeric"] if row["name"] == name), key=lambda row: row["key"])
                for name in config["numeric"]} for proof in proofs]
    uses = defaultdict(set)
    for proof in proofs:
        for row in proof["numericUses"]:
            uses[row["key"]].add(row["assembly"])

    changes, references = [], set()
    for name in config["numeric"]:
        copies = by_name[0][name]
        keys = {row["key"] for row in copies}
        consumers = set().union(*(uses[key] for key in keys))
        canonical = min(copies, key=lambda row: (row["assembly"] != host, row["key"])) if copies else None
        reason = next((row["reason"] for row in copies if row["reason"]), None)
        if not reason and (copies != by_name[1][name] or len(copies) < 2):
            reason = "numeric_profiles_or_copies_differ"
        if not reason and len({(row["sha256"], row["bindings"]) for row in copies}) != 1:
            reason = "numeric_implementations_differ"
        if not reason and any(row["key"] in rules.overrides for row in copies):
            reason = "review_override"
        if not reason and any(not by_path.get(row["path"]) or used[by_path[row["path"]]]
                              or by_guid[by_path[row["path"]]] != [row["path"]] for row in copies):
            reason = "numeric_script_identity_in_use_or_unverified"
        for profile in profiles.values():
            if reason:
                break
            if host not in profile:
                reason = "numeric_host_inactive"
                break
            compatibility = ("checkOverflow", "languageVersion", "nullable", "optimize")
            if any(tuple(profile[row["assembly"]][key] for key in compatibility)
                   != tuple(profile[host][key] for key in compatibility) for row in copies):
                reason = "numeric_compiler_options_differ"
        if not reason and any(owner in rules.allow and host not in rules.allow[owner] and owner != host
                              for owner in consumers):
            reason = "numeric_host_reference_forbidden"
        if not reason and consumers & layer_plan.PREDEFINED and not definition.get("autoReferenced", True):
            reason = "numeric_host_not_auto_referenced"

        target = ""
        if not reason:
            original = canonical["path"]
            if canonical["assembly"] == host:
                target = original
            else:
                target = (directory.parent / "_LayerMove" / Path(original).relative_to("Assets")).as_posix()
                if layout.owner(target) != host or (project / target).exists() or (project / (target + ".meta")).exists():
                    reason = "numeric_path_collision"
        if reason:
            changes.append(dict(name=name, decision="retain", reason=reason,
                                types=sorted(keys | {row["key"] for row in by_name[1][name]})))
            continue

        (project / target).parent.mkdir(parents=True, exist_ok=True)
        bom, text = _source(project, canonical["path"], canonical["sha256"])
        for row in copies:
            if row["path"] != canonical["path"]:
                _source(project, row["path"], row["sha256"])
        _write_source(project, target, bom + _apply(text, canonical["edits"]).encode())
        if target != canonical["path"]:
            (project / (canonical["path"] + ".meta")).rename(project / (target + ".meta"))
        remove = {row["path"] for row in copies}
        for path in sorted(remove - {target}):
            (project / path).unlink()
            if path != canonical["path"]:
                (project / (path + ".meta")).unlink()
        for profile in profiles.values():
            for owner in {row["assembly"] for row in copies}:
                profile[owner]["files"] = [source for source in profile[owner]["files"] if source["logical"] not in remove]
            profile[host]["files"].append(dict(path=str(project / target), logical=target))
        references.update((owner, host) for owner in consumers if owner != host)
        changes.append(dict(name=name, decision="merge", assembly=host, destination=target,
                            canonical=canonical["key"], fromTypes=[dict(id=row["key"], path=row["path"], lines=row["lines"],
                            sha256=row["sha256"], guid=by_path[row["path"]]) for row in copies],
                            lines=canonical["lines"], consumers=sorted(consumers),
                            outputSha256=sha((project / target).read_bytes())))
    return changes, references


def stage(project, proofs, layout, rules, profiles, config, by_path, by_guid, used):
    active = deepcopy(profiles)
    for profile in active.values():
        for row in profile.values():
            for source in row["files"]:
                if source["logical"] is not None:
                    source["path"] = str(project / source["logical"])
    protected = {path for path, guid in by_path.items() if used[guid]}
    codecs, split_files = _codec_rewrites(project, proofs, layout, active, protected, set(by_guid))
    numeric, references = _numeric_rewrites(project, proofs, layout, rules, active, config, by_path, by_guid, used)
    for owner, dependency in sorted(references):
        if owner not in layer_plan.PREDEFINED and dependency not in layout.graph[owner]:
            path, original = layout.definitions[owner]
            definition = deepcopy(original)
            values = definition.setdefault("references", [])
            guid = next((guid for guid, name in layout.by_guid.items() if name == dependency), None)
            values.append("GUID:" + guid if guid and any(ref.startswith("GUID:") for ref in values) else dependency)
            write_json(project / path, definition)
        for profile in active.values():
            if owner in profile and dependency in profile and dependency not in profile[owner]["projects"]:
                profile[owner]["projects"].append(dependency)
    return active, split_files, dict(codecs=codecs, numeric=numeric,
                                    references=[dict(assembly=owner, reference=dep) for owner, dep in sorted(references)])


def manifest(path, active, framework):
    assemblies = []
    for row in active.values():
        sources = [source["logical"] or source["path"] for source in row["files"]]
        options = {key: value for key, value in row.items() if key not in {"files", "projects", "external"}}
        assemblies.append(dict(options, sourceFiles=sources, projectReferences=row["projects"]))
    write_json(path, dict(assemblies=assemblies, frameworkReferences=framework))
