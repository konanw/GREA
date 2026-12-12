"""Read staged C# lookup literals and verify them against their proven Unity receivers."""
from bisect import bisect_left
from collections import defaultdict

from grea.development.references import _csharp_tokens
from .rename_assets import CLONE, lookup
from .rename_code import decoded
from .rename_runtime import projected_root


def literals(text):
    for token in _csharp_tokens(text):
        if token[0] in {"opaque", "string"}:
            value = decoded(token)
            if value is not None:
                yield token[2], token[3], value


class StagedOffsets:
    def __init__(self, edits):
        self.starts, self.ends, self.lengths, self.shifts = [], [], [], []
        shift = 0
        for start, end, _, after in sorted(set(edits)):
            self.starts.append(start)
            self.ends.append(end)
            self.lengths.append(len(after))
            shift += len(after) - (end - start)
            self.shifts.append(shift)

    def at(self, position):
        index = bisect_left(self.starts, position)
        if index and self.ends[index - 1] > position:
            return None
        shift = self.shifts[index - 1] if index else 0
        if index < len(self.starts) and self.starts[index] == position == self.ends[index]:
            shift += self.lengths[index]
        return position + shift


def resolve(asset, anchor, value, *, global_lookup, runtime_name=None):
    if value is None:
        return None
    if global_lookup:
        head, _, value = value.lstrip("/").partition("/")
        expected = runtime_name if runtime_name is not None else anchor.name
        if head.removesuffix(CLONE) != expected.removesuffix(CLONE):
            return None
        if not value:
            return anchor
    return lookup(asset, anchor, value)


def literal_value(text, parsed, offset):
    if offset in parsed:
        return parsed[offset]
    if offset is not None and text[offset:offset + 1] in {'"', '@'}:
        # The lexical scanner treats an interpolated string as opaque.
        # Roslyn can identify a path literal inside one of its expressions.
        relative, _, value = next(literals(text[offset:]), (None, None, None))
        if relative == 0:
            return value
    return None


def verify(inventory, assets, payload, edits):
    calls = defaultdict(list)
    for row in inventory.references:
        if row["kind"] in {"nodePath", "globalObject"} and row.get("old") is not None and "span" in row:
            calls[row["sourceFile"]].append(row)

    windows = {window["id"]: window for window in inventory.windows.values()}
    checked = 0
    regressions, preexisting, unresolved = [], [], []
    for path, rows in sorted(calls.items()):
        baseline = inventory.read(path).decode("utf-8-sig")
        baseline_values = {start: value for start, _, value in literals(baseline)}
        text = payload[path][1].decode("utf-8-sig") if path in edits else baseline
        output = {start: value for start, _, value in literals(text)} if path in edits else baseline_values
        positions = StagedOffsets(edits.get(path, ()))
        for row in rows:
            start = row["span"][0]
            before = literal_value(baseline, baseline_values, start)
            after = literal_value(text, output, positions.at(start))
            site = dict(path=path, line=row["line"], old=before, api=row["api"], sink=row.get("sink"))
            if before != row["old"]:
                regressions.append(dict(site, code="RENAME_BASELINE_LITERAL_MISMATCH", expected=row["old"]))
                continue
            anchors = row.get("receiverAnchors", ())
            if not anchors:
                unresolved.append(dict(site, reason="receiver has no proven asset identity"))
            if (not anchors or row["needsReview"] or row.get("verification") == "lookup outside prefab rename scope") and before != after:
                regressions.append(dict(site, code="RENAME_UNPROVEN_RECEIVER_EDIT", new=after))
                continue
            runtime_window = windows.get(row.get("runtimeWindowId"))
            runtime_name = projected_root(runtime_window, inventory.runtime_name_rule) if runtime_window else None
            for anchor in anchors:
                asset_path, file_id = anchor["assetPath"], anchor["gameObjectFileId"]
                original, staged = inventory.assets[asset_path], assets[asset_path]
                is_global = row["kind"] == "globalObject"
                old_node = resolve(original, original.nodes[file_id], before, global_lookup=is_global)
                new_node = resolve(staged, staged.nodes[file_id], after, global_lookup=is_global, runtime_name=runtime_name)
                identity = dict(assetPath=asset_path, assetGuid=original.guid, receiverFileId=file_id)
                if old_node is None:
                    preexisting.append(dict(site, **identity, reason="baseline path missing under this receiver"))
                    if before != after:
                        regressions.append(dict(site, **identity, code="RENAME_UNPROVEN_RECEIVER_EDIT", new=after))
                    continue
                checked += 1
                if new_node is None or new_node.file_id != old_node.file_id:
                    regressions.append(dict(site, **identity, code="RENAME_INTRODUCED_LITERAL_MISMATCH",
                                            new=after, gameObjectFileId=old_node.file_id))
    return dict(checkedLiterals=checked, introducedMismatches=len(regressions),
                baselineMismatches=len(preexisting), baselineUnresolved=preexisting,
                unresolvedReceivers=len(unresolved), receiverUnresolved=unresolved), regressions
