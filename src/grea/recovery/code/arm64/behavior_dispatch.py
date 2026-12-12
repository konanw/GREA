"""Bind fixture vtables to the registered targets in the recovery ledger."""

from .indirect_dispatch import ENTRY_WIDTH, VTABLE_OFFSET
from .layout import Gap
from .registered_fields import class_ancestry


def checked_dispatch(cases, entry):
    """Rebind the exact target and its table offset from pinned metadata."""
    layout = cases.layout
    owner, target_mid, slot = entry["receiverType"], entry["method"], entry["slot"]
    target = layout.signature_registration.virtual_method(owner, slot)
    address = layout.method_address(target)
    declaring = target["declaringType"]
    if (target["index"] != target_mid or address != entry["target"]
            or not (layout.types[owner]["flags"] & 0x100 or target["flags"] & 0x20)
            or not (owner == declaring or any(parent == declaring for _, parent in class_ancestry(layout, owner)))):
        raise Gap("Differential vtable fixture differs from the registered exact implementation")
    offset = VTABLE_OFFSET + slot * ENTRY_WIDTH
    if not VTABLE_OFFSET <= offset <= 4096 - ENTRY_WIDTH:
        raise Gap("Differential vtable slot is outside the fixture class page")
    return owner, target_mid, offset, address


def fixture_dispatch(cases, mid, objects, tables):
    root = cases.rows[mid]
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
            tables.setdefault(name, {})[str(offset)] = address
