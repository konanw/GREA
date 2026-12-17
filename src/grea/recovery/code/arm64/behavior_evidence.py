"""Recover omitted hot-path evidence and resolve private call ABI types."""

from .layout import ByReference, ClosedReference, Gap


def metadata_guards(cases, row):
    """Some closed MethodDefs omit the guard table. Reprove it from the pinned ELF."""
    if "metadataGuards" in row or "metadata-init-guard" not in row.get("features", ()):
        return row.get("metadataGuards", {})
    from .corpus import scan

    if not hasattr(cases, "_replayed_guards"):
        cases._replayed_guards = {}
    cache = cases._replayed_guards
    mid = row["methodIndex"]
    if mid not in cache:
        layout = cases.layout
        # Replay only the missing definitions, once per verified input.
        omitted = {m for m, item in cases.rows.items() if "metadataGuards" not in item
                   and "metadata-init-guard" in item.get("features", ())}
        scope = {cases.rows[m]["assembly"] for m in omitted}
        rows, bodies, _ = scan(layout, layout.elf, scope, omitted, open_closure=True)
        for actual in rows:
            index = actual["methodIndex"]
            expected = cases.rows[index]
            if index in bodies and all(expected.get(k) == actual.get(k) for k in (
                    "typeIndex", "rva", "byteLength", "bodySha256", "token")):
                cache[index] = bodies[index].metadata_guards
            else:
                cache[index] = None
    if not cache.get(mid):
        raise Gap("Missing native proof of a metadata publication guard")
    return cache[mid]


def call_kinds(cases, row):
    """Only registered arguments and results can explain a private value or closed receiver."""
    layout = cases.layout
    seen = set()
    for call in row.get("callBindings", ()):
        if "method" not in call or "target" not in call or call.get("runtime"):
            continue
        mid, addr, spec = call["method"], call["target"], call.get("methodSpec")
        key = mid, addr, spec
        if key in seen:
            continue
        seen.add(key)
        if spec is not None:
            from .behavior_boundary import BoundaryCases

            bindings = BoundaryCases(cases).bindings
            signature = bindings.shared.signature(addr, spec)
            if signature is None or bindings.registration.specification(spec)[0] != mid:
                continue
            yield signature.result
            yield from signature.boundary_parameters(layout)
        else:
            method = layout.methods[mid]
            if not addr or layout.method_address(method) != addr:
                continue
            if call.get("stackReceiver"):
                continue  # Checked separately, including staticness.
            try:
                yield layout.signature_kind(method["returnTypeIndex"])
                yield from (kind for kind, _ in layout.parameters(method, layout.signature_kind))
            except Gap:
                continue  # Unresolved signatures supply no additional evidence.


def record_members(cases, kinds):
    layout = cases.layout
    indices = set()
    for kind in kinds:
        if isinstance(kind, ByReference):
            kind = kind.element
        owner = kind.definition if isinstance(kind, ClosedReference) else kind
        if not isinstance(owner, int) or layout.bits[owner] & 3 != 1:
            continue
        try:
            record = layout.value_record(kind)
        except Gap:
            continue
        members = {field.index for leaf in record.leaves for field in leaf.path}
        if members <= cases.projected_fields:
            indices.update(members)
    return indices
