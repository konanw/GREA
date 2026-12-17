"""Bind fixture vtables to the registered targets in the recovery ledger."""

from .indirect_dispatch import ENTRY_WIDTH, VTABLE_OFFSET, dispatch_ancestry, string_override, virtual_target
from .layout import Gap


def checked_dispatch(cases, entry):
    """Rebind the exact target and its table offset from pinned metadata."""
    layout = cases.layout
    owner, target_mid, slot = entry["receiverType"], entry["method"], entry["slot"]
    target = layout.signature_registration.virtual_method(owner, slot)
    address = layout.method_address(target)
    dispatch_ancestry(layout, owner, target, slot)
    if (target["index"] != target_mid or address != entry["target"]
            or not (layout.types[owner]["flags"] & 0x100 or target["flags"] & 0x20)):
        raise Gap("Differential vtable fixture differs from the registered exact implementation")
    offset = VTABLE_OFFSET + slot * ENTRY_WIDTH
    if not VTABLE_OFFSET <= offset <= 4096 - ENTRY_WIDTH:
        raise Gap("Differential vtable slot is outside the fixture class page")
    return owner, target_mid, offset, address


def checked_open_dispatch(cases, entry):
    """Rebind the slot occupant for a receiver whose exact type is the static type."""
    layout = cases.layout
    owner, target_mid, slot = entry["receiverType"], entry["method"], entry["slot"]
    target, spec, address = virtual_target(layout, owner, slot, opened=True)
    if spec != entry.get("methodSpec"):
        raise Gap("Differential vtable MethodSpec differs from the registered slot")
    if spec is None:
        address = layout.method_address(target)
        dispatch_ancestry(layout, owner, target, slot)
    abstract = not address and spec is None and target["flags"] & 0x440 == 0x440 and "target" not in entry
    if target["index"] != target_mid or not abstract and (not address or address != entry.get("target")):
        raise Gap("Differential open vtable fixture differs from the registered slot occupant")
    offset = VTABLE_OFFSET + slot * ENTRY_WIDTH
    if not VTABLE_OFFSET <= offset <= 4096 - ENTRY_WIDTH:
        raise Gap("Differential vtable slot is outside the fixture class page")
    return owner, target_mid, offset, address


def concrete_entry(cases, entry, receiver, *, projected=None):
    """Bind a derived override only for the same slot and exact parameter/result ABI."""
    owner, mid, offset, address = checked_open_dispatch(cases, entry)
    if receiver == "string":
        if entry.get("objectReceiver") != owner or owner != cases.layout.signature_registration.object_type:
            raise Gap("String fixture needs an object slot")
        return offset, string_override(cases.layout, entry["slot"])
    if receiver == owner:
        return offset, address
    base = receiver if projected is None else projected
    if projected is not None:
        from .registered_fields import class_ancestry

        if not any(parent == projected for _, parent in class_ancestry(cases.layout, receiver)):
            raise Gap("Unregistered concrete fixture ancestry")
    if owner not in cases.receiver_owners(base) or "methodSpec" in entry:
        raise Gap("Virtual fixture has no proven receiver ancestry")
    layout = cases.layout
    slot = entry["slot"]
    actual = layout.signature_registration.virtual_method(receiver, slot)
    # A non-generic override can be inherited through a closed generic
    # intermediate class. Cases verifies each projected edge independently.
    declaring = actual["declaringType"]
    if declaring not in cases.receiver_owners(receiver):
        dispatch_ancestry(layout, receiver, actual, slot)
    elif layout.signature_registration.virtual_method(declaring, slot)["index"] != actual["index"]:
        raise Gap("Virtual override differs from its declaring slot")
    address = layout.method_address(actual)

    def signature(method):
        return (layout.signature_kind(method["returnTypeIndex"]),
                tuple(kind for kind, _ in layout.parameters(method, layout.signature_kind)))

    if (actual["flags"] & 0x450 != 0x40 or actual["genericContainerIndex"] >= 0
            or actual["slot"] != slot or address not in layout.elf.extents
            or signature(actual) != signature(layout.methods[mid])):
        raise Gap("Virtual fixture override differs from the registered slot ABI")
    return offset, address


def fixture_dispatch(cases, mid, objects, tables, witnesses=None):
    root = cases.rows[mid]
    for entry in root.get("callBindings", ()):
        if entry.get("dispatch") != "open-vtable":
            continue
        if not cases.boundary_mode:
            raise Gap("Open vtable calls require --boundary")
        owner, _, offset, address = checked_open_dispatch(cases, entry)
        for name, obj in objects.items():
            actual = obj.get("owner")
            if entry.get("stringReceiver"):
                if obj.get("kind") != "string":
                    continue
                actual = "string"
            elif actual is None or owner not in cases.receiver_owners(actual):
                continue
            witness = (witnesses or {}).get(actual)
            offset, address = (concrete_entry(cases, entry, actual) if witness is None else
                               concrete_entry(cases, entry, witness, projected=actual))
            if witness is not None:
                obj["dispatchWitness"] = witness
            if not address or tables.setdefault(name, {}).setdefault(str(offset), address) != address:
                raise Gap("Missing or conflicting concrete fixture vtable entry")
    bindings = [entry for entry in root.get("callBindings", ()) if entry.get("dispatch") == "exact-vtable"]
    if not bindings:
        return
    if not cases.boundary_mode and set(root["callees"]) != {entry["method"] for entry in bindings}:
        raise Gap("Differential vtable fixture requires a standalone virtual call closure")
    for entry in bindings:
        owner, target_mid, offset, address = checked_dispatch(cases, entry)
        if not cases.boundary_mode and any(call.get("dispatch") for call in cases.rows.get(target_mid, {}).get("callBindings", ())):
            raise Gap("Differential vtable fixture does not support nested indirect calls")
        targets = [name for name, obj in objects.items() if obj.get("owner") == owner]
        if not targets:
            raise Gap("Differential vtable fixture requires an object for its exact receiver type")
        fields = set() if "openBoundary" in entry else cases._closure_fields(target_mid)
        for name in targets:
            if fields - objects[name]["fields"].keys():
                raise Gap("Differential vtable receiver needs the target's instance fields")
            if tables.setdefault(name, {}).setdefault(str(offset), address) != address:
                raise Gap("Conflicting exact fixture vtable entry")


def dispatch_witnesses(cases, scope, receivers):
    """Select one registered implementation class for all slots of an abstract fixture.

    Only open calls can use this projection. The stub records the declaration;
    native execution must still enter an actual override with the very same ABI.
    """
    from .registered_fields import class_ancestry

    rows = [cases.rows[mid] for mid in scope]
    entries = [call for row in rows for call in row.get("callBindings", ())
               if call.get("dispatch") == "open-vtable"]
    if not any("target" not in call for call in entries):
        return {}
    layout = cases.layout
    witnesses = {}
    for receiver in receivers:
        if not layout.types[receiver]["flags"] & 0x80:
            continue
        owners = cases.receiver_owners(receiver)
        slots = [call for call in entries if call["receiverType"] in owners]
        if not any("target" not in call for call in slots):
            continue
        if any({"class-hierarchy-test", "exact-class-test", "open-runtime-type-test", "array-store-type-check"}
               .intersection(row.get("features", ())) for row in rows):
            raise Gap("Abstract dispatch fixture cannot substitute an observable concrete class")
        if not hasattr(cases, "_dispatch_children"):
            children = {}
            for tid, definition in enumerate(layout.types):
                if (definition["flags"] & 0xa0 or definition["genericContainerIndex"] >= 0
                        or not layout.is_ref(tid)):
                    continue
                for _, parent in class_ancestry(layout, tid):
                    if layout.types[parent]["flags"] & 0x80:
                        children.setdefault(parent, []).append(tid)
            cases._dispatch_children = children
        for candidate in cases._dispatch_children.get(receiver, ()):
            try:
                table = {}
                for entry in slots:
                    offset, address = concrete_entry(cases, entry, candidate, projected=receiver)
                    if not address or table.setdefault(offset, address) != address:
                        raise Gap("Conflicting abstract fixture slots")
            except Gap:
                continue
            witnesses[receiver] = candidate
            break
        else:
            raise Gap("No registered concrete class implements every fixture slot")
    return witnesses
