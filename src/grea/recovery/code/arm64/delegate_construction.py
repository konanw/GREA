"""Keep a fresh delegate opaque and bind its runtime constructor to a MethodDef."""

import re

from .delegate_dispatch import delegate_signature
from .layout import ClosedReference, Gap
from .lowering import clobber_call_registers, read_reg
from .open_closure import Boundary
from .runtime_allocations import declared_methods


def delegate_entry(layout, kind, method):
    """Select the registered entry for the exact class or its canonical shared body."""
    if isinstance(kind, int):
        address = layout.method_address(method)
    else:
        registration = layout.signature_registration
        canonical = registration.canonical_arguments(kind.arguments)
        exact, shared = set(), set()
        for entry in registration.implementations(method["index"]):
            for _, (mid, instance, args) in registration.bodies[entry]:
                if mid != method["index"] or args != -1:
                    continue
                try:
                    arguments = registration.instance_arguments(instance)
                except Gap:
                    continue
                if arguments == kind.arguments:
                    exact.add(entry)
                elif arguments == canonical:
                    shared.add(entry)
        choices = exact or shared
        if len(choices) != 1:
            raise Gap("Delegate needs a unique registered method entry")
        address, = choices
    if address not in layout.elf.extents:
        raise Gap("Delegate has no registered method extent")
    return address


def constructor(layout, kind, address):
    owner = getattr(kind, "definition", kind)
    methods = declared_methods(layout, owner)
    ctors = [m for m in methods if m["name"] == ".ctor"]
    if (len(ctors) != 1 or layout.types[owner]["fieldCount"] or layout.types[owner]["flags"] & 0x10A0
            or any(m["name"] in (".cctor", "Finalize") for m in methods)):
        raise Gap("unproven delegate allocation or class initialization")
    ctor, = ctors
    if (ctor["declaringType"] != owner or ctor["flags"] & 0x1C10 != 0x1800
            or ctor["implementationFlags"] & 3 != 3 or ctor["genericContainerIndex"] >= 0
            or layout.kind(ctor["returnTypeIndex"]) != "void"
            or tuple(k for k, _ in layout.parameters(ctor)) != ("object", "nint")
            or delegate_entry(layout, kind, ctor) != address):
        raise Gap("unproven runtime delegate constructor")
    return ctor


def allocation_site(lower, pc, klass):
    kind = klass.address
    layout = lower.layout
    if (not getattr(lower.bindings, "open_closure", False) or klass.kind != "metadata-class"
            or not isinstance(kind, (int, ClosedReference)) or not layout.is_ref(kind)
            or not layout.types[getattr(kind, "definition", kind)]["flags"] & 0x100
            or layout.signature_registration.delegate_invoke(kind) is None):
        return None
    slot, tag, index = layout.globals.direct_slot(klass.literal_slot)
    if tag != 1 or slot != klass.literal_slot or layout.signature_kind(index) != kind:
        raise Gap("unproven delegate class slot")
    sites = sorted(constructor_sites(lower, pc, kind))
    return dict(delegateCtorPc=sites[0], signatureTypeIndex=index,
                **({"otherCtorPcs": sites[1:]} if len(sites) > 1 else {}))


def constructor_sites(lower, pc, kind):
    """Every normal edge must reach the registered ctor with the fresh object in x0."""
    layout = lower.layout
    pending = [(lower.pc[pc] + 1, frozenset({"x0"}), frozenset())]
    seen, sites = set(), set()
    while pending:
        pos, saved, path = pending.pop()
        if pos in path:
            raise Gap("unproven delegate constructor sequence")
        path = path | {pos}
        if (pos, saved) in seen:
            continue
        if len(seen) >= 64 or pos >= len(lower.code):
            raise Gap("unproven delegate constructor sequence")
        seen.add((pos, saved))
        aliases = set(saved)
        site, op, text = lower.code[pos]
        if op == "bl":
            address = int(text[1:], 0)
            ctor = constructor(layout, kind, address)
            if ("x0" not in aliases or address in lower.noops or (isinstance(kind, int) and lower.targets.get(address) != ctor)
                    or isinstance(kind, ClosedReference) and address in lower.targets):
                raise Gap("ambiguous delegate constructor entry")
            sites.add(site)
            continue
        if op == "b":
            dest = lower.pc.get(int(text[1:], 0))
            # A shared suffix may precede this allocation. The ordinary
            # branch proof still checks that this cannot form a loop.
            if dest is None or dest == pos or dest == lower.pc[pc]:
                raise Gap("unproven delegate constructor sequence")
            pending.append((dest, saved, path))
            continue
        if op in ("cbz", "cbnz", "tbz", "tbnz", "b.eq", "b.ne"):
            # A CBZ on the allocation cannot branch, even to an earlier throw block.
            if op != "cbz" or text.split(", ")[0] not in aliases:
                jump = lower.pc.get(int(text.split(", ")[-1][1:], 0))
                if jump is None:
                    raise Gap("unproven delegate constructor sequence")
                _, branch, operand = lower.code[jump]
                if not (branch == "bl" and lower.null_helper and int(operand[1:], 0) not in lower.targets
                        and lower.null_helper(int(operand[1:], 0))):
                    if jump <= pos:
                        raise Gap("unproven delegate constructor sequence")
                    pending.append((jump, saved, path))
        elif (op in ("cmp", "fcmp", "fcsel") or op in ("fmov", "fadd", "scvtf") and re.match(r"[sd]\d+, ", text)
              or op == "ldr" and re.fullmatch(r"[sd]\d+, \[(?:x\d+|sp)(?:, #(?:0x[\da-f]+|\d+))?\]", text)):
            pass  # Lowered separately. No GPR result or publication.
        elif op in ("mov", "movk", "cset", "and", "lsr", "csel") and re.match(r"w[1-9]\d*, ", text):
            aliases.discard("x" + text[1:].split(",", 1)[0])
        elif op == "mov" and text.split(", ")[1] in aliases and text.startswith("x"):
            aliases.add(text.split(", ")[0])
        elif (op in ("adrp", "ldr", "mov", "add", "and", "lsr", "csel") and re.match(r"x[1-9]\d*, ", text)
              and (op != "ldr" or re.fullmatch(r"x\d+, \[(?:x\d+|sp)(?:, #(?:0x[\da-f]+|\d+))?\]", text))):
            aliases.discard(text.split(", ")[0])
        else:
            raise Gap("unproven delegate constructor sequence")
        pending.append((pos + 1, frozenset(aliases), path))
    if not sites:
        raise Gap("unproven delegate constructor sequence")
    return sites


def constructor_at(binding, pc):
    return binding.get("delegateCtorPc") == pc or pc in binding.get("otherCtorPcs", ())


def checked_callback(layout, kind, slot, callback):
    if layout.globals.direct_slot(slot) != (slot, 3, callback):
        raise Gap("unproven delegate MethodDef slot")
    return callback_signature(layout, kind, layout.methods[callback])


def virtual_callback(layout, kind, owner, slot):
    """Bind the declared slot, leaving override selection to the host at construction."""
    from .indirect_dispatch import dispatch_ancestry

    method = layout.signature_registration.virtual_method(owner, slot)
    if (method["flags"] & 0x470 == 0x440 and method["declaringType"] == owner
            and layout.is_ref(owner) and layout.types[owner]["flags"] & 0x1a0 == 0x80
            and layout.signature_registration.virtual_word(owner, slot) == 1
            and method["slot"] == slot and not layout.method_address(method)):
        # The slot declaration is unique but has no body. Only the host
        # can bind the actual override on the supplied runtime instance.
        return callback_signature(layout, kind, method, abstract_slot=True)
    if (not layout.is_ref(owner) or layout.types[owner]["flags"] & 0x20
            or method["flags"] & 0x450 != 0x40 or method["slot"] != slot
            or layout.method_address(method) not in layout.elf.extents):
        raise Gap("unproven delegate callback or hidden context")
    if method["declaringType"] != owner:
        dispatch_ancestry(layout, owner, method, slot)
        if layout.signature_registration.virtual_method(method["declaringType"], slot) != method:
            raise Gap("unproven delegate callback or hidden context")
    return callback_signature(layout, kind, method)


def callback_signature(layout, kind, method, *, abstract_slot=False):
    _, parameters, result = delegate_signature(layout, kind)
    owner = method["declaringType"]
    if (method["genericContainerIndex"] >= 0 or layout.types[owner]["genericContainerIndex"] >= 0
            or method["name"] in (".ctor", ".cctor") or not abstract_slot and not layout.method_address(method)
            or layout.signature_kind(method["returnTypeIndex"]) != result
            or tuple(k for k, _ in layout.parameters(method, layout.signature_kind)) != tuple(k for k, _ in parameters)):
        raise Gap("unproven delegate callback signature")
    if not abstract_slot:
        layout.elf.offset(layout.method_address(method), 4, executable=True)
    return method


def emit_constructor(lower, pc, address, regs, lines):
    receiver = regs.get("g0")
    if receiver is None or receiver.allocation is None:
        return False
    site = next((b for b in reversed(lower.call_bindings)
                 if b.get("pc") == receiver.allocation and constructor_at(b, pc)), None)
    if site is None:
        return False
    layout, kind = lower.layout, receiver.kind
    ctor = constructor(layout, kind, address)
    target, handle = read_reg(regs, "x1"), read_reg(regs, "x2")
    from .indirect_dispatch import VirtualEntry

    virtual = isinstance(handle.kind, VirtualEntry)
    if virtual:
        entry = handle.kind
        if (not entry.context or not (target.receiver or target.nonnull)
                or (target.kind, target.text) != (entry.receiver.kind, entry.receiver.reference)):
            raise Gap("unproven delegate callback or hidden context")
        callback = virtual_callback(layout, kind, target.kind, entry.slot)
        proof = dict(receiverType=target.kind, callbackSlot=entry.slot)
    elif handle.kind == "method-handle" and handle.literal_slot is not None:
        callback = checked_callback(layout, kind, handle.literal_slot, handle.address)
        proof = dict(metadataSlot=handle.literal_slot)
    else:
        raise Gap("unproven delegate callback or hidden context")
    if "g3" not in regs:
        from .player_constructors import unread_delegate_context

        nonnull = target.receiver or target.nonnull
        if not unread_delegate_context(layout, address, nonnull, strict=True):
            raise Gap("unproven delegate callback or hidden context")
        proof.update(unobservedMethodInfo=True, nonnullTarget=nonnull)
    elif read_reg(regs, "x3").immediate != 0:
        raise Gap("unproven delegate callback or hidden context")
    if callback["flags"] & 16:
        if target.immediate != 0:
            raise Gap("unproven static delegate target")
        argument = "null"
    else:
        if not layout.is_ref(target.kind) or not layout.is_ref(callback["declaringType"]):
            raise Gap("unproven instance delegate target")
        argument = lower.convert(target, callback["declaringType"])
    boundary = Boundary(ctor["index"], delegate=site["signatureTypeIndex"], callback=callback["index"], virtual=virtual)
    lower.open_specs[boundary] = ("void", ((kind, "arg0"), ("object", "arg1")))
    lines.append(f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({receiver.text}, {argument});")
    lower.call_bindings.append(dict(pc=pc, target=address, method=ctor["index"], dispatch="delegate-ctor",
                                    signatureTypeIndex=boundary.delegate, callback=callback["index"],
                                    allocationPc=receiver.allocation,
                                    contextRegister="x2", openBoundary=boundary.key, **proof))
    clobber_call_registers(regs)
    return True
