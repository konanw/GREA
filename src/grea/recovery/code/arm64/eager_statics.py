"""Bind startup-only immutable storage to the v29 eager constructor walk."""

from dataclasses import dataclass
from hashlib import sha256
import re
import struct

from .image import RuntimeFunctions
from .layout import Gap
from .startup_storage import StartupLowerer
from .player_calls import ScalarCallBindings
from .runtime_class_init import class_initializer, is_init_wrapper


def startup_walk(runtime, address):
    """Assembly -> image -> codegen module -> zero-terminated TypeDef indices."""
    code = runtime.instructions(address)
    if len(code) != 32:
        return False
    first, second, init = (runtime.destination(i, "bl") for i in code[19:22])
    if not first or not second or not init or not is_init_wrapper(runtime, init):
        return False
    get = runtime.instructions(first)
    resolve = runtime.instructions(second)
    # The pair converts an index to a v29 TypeDef (88 bytes) and back
    # before indexing the TypeDef class cache. Match the same table base.
    if (len(get) != 13 or len(resolve) != 12 or get[:2] != (
            ("cmn", "w0, #1"), ("b.eq", f"#{first + 44:#x}"))
            or get[2][0] != "adrp" or not get[2][1].startswith("x8, #")
            or get[3][0] != "ldr" or not get[3][1].startswith("x8, [x8, #")
            or get[4][0] != "adrp" or not get[4][1].startswith("x9, #")
            or get[5][0] != "ldr" or not get[5][1].startswith("x9, [x9, #")
            or get[2:8] != resolve[:6] or get[6:11] != (
                ("ldrsw", "x8, [x8, #0x34]"), ("add", "x8, x9, x8"),
                ("mov", "w9, #0x58"), ("smaddl", "x0, w0, w9, x8"), ("ret", ""))
            or resolve[6:11] != (("sub", "x8, x0, x8"), ("mov", "w9, #0x8ba3"),
                                  ("lsr", "x8, x8, #3"), ("movk", "w9, #0xba2e, lsl #16"),
                                  ("mul", "w0, w8, w9"))):
        return False
    lookup = runtime.destination(resolve[-1], "b")
    if not lookup or ("ldr", "x0, [x8, w0, sxtw #3]") not in runtime.instructions(lookup, 4096):
        return False
    return (code[:3] == (("stp", "x23, x22, [sp, #-0x30]!"), ("stp", "x21, x20, [sp, #0x10]"),
                         ("stp", "x19, x30, [sp, #0x20]"))
            and code[3][0] == code[8][0] == "adrp" and code[3][1].startswith("x19, #")
            and code[8][1].startswith("x21, #")
            and code[4][0] == "ldr" and re.fullmatch(r"w8, \[x19(?:, #[0-9a-fx]+)?\]", code[4][1])
            and code[5:8] == (("cmp", "w8, #1"), ("b.lt", f"#{address + 112:#x}"), ("mov", "x20, xzr"))
            and code[9] == ("mov", "w22, #0x58") and code[10][0] == "ldr"
            and re.fullmatch(r"x9, \[x21(?:, #[0-9a-fx]+)?\]", code[10][1])
            and code[11:19] == (
                ("mul", "x10, x20, x22"), ("ldr", "x9, [x9, x10]"), ("ldr", "x9, [x9, #0x38]"),
                ("ldr", "x9, [x9, #0x70]"), ("cbz", f"x9, #{address + 100:#x}"),
                ("ldr", "w0, [x9]"), ("cbz", f"w0, #{address + 100:#x}"), ("add", "x23, x9, #4"))
            and code[22:] == (
                ("ldr", "w0, [x23], #4"), ("cbnz", f"w0, #{address + 76:#x}"), code[4],
                ("add", "x20, x20, #1"), ("cmp", "x20, w8, sxtw"), ("b.lt", f"#{address + 40:#x}"),
                ("ldp", "x19, x30, [sp, #0x20]"), ("ldp", "x21, x20, [sp, #0x10]"),
                ("ldp", "x23, x22, [sp], #0x30"), ("ret", "")))


def startup(runtime):
    """Require the walk on the first successful runtime initialization path."""
    api = runtime.instructions(runtime.api("init"))
    if (len(api) != 11 or [op for op, _ in api[:6]] != ["stp", "adrp", "mov", "add", "mov", "bl"]
            or api[6] != ("mov", "x0, x19") or api[8:] != (
            ("and", "w0, w0, #1"), ("ldp", "x19, x30, [sp], #0x10"), ("ret", ""))):
        return None
    entry = runtime.destination(api[7], "bl")
    code = runtime.instructions(entry, 8192)
    # The warm entry returns success immediately. The cold entry follows
    # the shared epilogue and can only bypass the walk on registration failure.
    if (not entry or len(code) < 65 or code[46] != ("cmp", "w9, #0")
            or not re.fullmatch(r"w8, \[x20, #[0-9a-fx]+\]", code[47][1])
            or code[47][0] != "str" or code[47][1].replace("w8,", "w9,") != code[43][1]
            or code[43][0] != "ldr" or code[45] != ("add", "w8, w9, #1")
            or code[48:50] != (("b.le", f"#{entry + 232:#x}"), ("mov", "w19, #1"))
            or code[52] != ("mov", "w0, w19") or code[57] != ("ret", "")):
        return None
    # No early edge may enter the success epilogue or skip the cold test.
    for op, text in code[:48]:
        if op in ("ret", "br"):
            return None
        if op == "b" or op.startswith("b.") or op in ("cbnz", "cbz", "tbz", "tbnz"):
            dest = (int(text.split("#")[-1], 0) - entry) // 4
            if not 0 <= dest < len(code):
                return None
            if dest >= 48 and code[dest:dest+3] != (
                    ("ldr", code[44][1]), ("add", "w8, w8, #1"),
                    ("b", f"#{entry + 168:#x}")):
                return None
    jumps = []
    for i in range(58, len(code) - 6):
        op, text = code[i]
        if op == "bl":
            target = runtime.destination(code[i], "bl")
            if target and startup_walk(runtime, target):
                if (all(d <= i for d in jumps)
                        and code[i+1][0] == "bl" and code[i+3] == ("tbz", f"w8, #0, #{entry + 196:#x}")
                        and code[i+5][0] == "bl" and code[i+6] == ("b", f"#{entry + 196:#x}")):
                    return target
                return None
        if op in ("ret", "br", "b"):
            return None
        if op.startswith("b.") or op in ("cbnz", "cbz", "tbz", "tbnz"):
            dest = (int(text.split("#")[-1], 0) - entry) // 4
            if not i < dest < len(code):
                return None
            if (code[dest] == ("ldr", code[47][1]) and code[dest+1:dest+5] == (
                    ("mov", "w19, wzr"), ("sub", "w8, w8, #1"), code[47], ("b", f"#{entry + 200:#x}"))):
                continue
            jumps.append(dest)
    return None


def registrations(layout):
    """Treat this as registration data, never a foldable runtime data load."""
    elf = layout.elf
    tables = []
    for module, address in layout.module_addresses.items():
        table = elf.pointer(address + 0x70)
        if not table:
            continue
        if not elf.readonly_pointer(address + 0x70) or table % 4:
            return ()
        owners = []
        for i in range(256):
            at = table + 4*i
            if any(pos in elf.relocations for pos in range(at - 7, at + 4)):
                return ()
            owner, = struct.unpack_from("<I", elf.data, elf.offset(at, 4))
            if not owner:
                break
            if (layout.module.get(owner) != module or owner in owners or not layout.bits[owner] & 8
                    or layout.types[owner]["genericContainerIndex"] >= 0 or not class_initializer(layout, owner)):
                return ()
            owners.append(owner)
        else:
            return ()
        tables.append((table, owners))
    # Do not assume assembly ordering between independent eager tables.
    return tables[0] if len(tables) == 1 else ()


def isolated_calls(layout, runtime, address, targets):
    """Earlier entries may not call back into consumers before the walk completes."""
    code = layout.globals.runtime.body(address, 4096)
    if not code or code[-1] != ("ret", "") or any(op == "ret" for op, _ in code[:-1]):
        return False
    for op, text in code:
        if op == "bl":
            target = int(text[1:], 0)
            if target not in targets and layout.globals.runtime.entry(target):
                continue
            leaf = runtime.instructions(target)
            if len(leaf) == 1 and leaf[0][0] == "b":
                target = runtime.destination(leaf[0], "b")
                leaf = runtime.instructions(target)
            if leaf != (("dmb", "ish"), ("ret", "")) and not atomic_leaf(leaf, target):
                return False
        elif op in ("tbnz", "cbnz"):
            if not address < int(text.split("#")[-1], 0) < address + 4*len(code):
                return False
        elif op not in ("str", "strb", "stp", "stur", "ldr", "ldrb", "ldp", "ldur", "adrp", "add",
                        "cmp", "csel", "mov", "movk", "movi", "fmov", "mvni", "dup", "fcmp", "cset", "ret"):
            return False
    return True


def atomic_leaf(code, target):
    # A previous eager entry can use a leaf interlocked operation. No
    # calls or transfers outside the leaf are allowed.
    return (len(code) == 12 and code[:4] == (
        ("fmov", "w9, s1"), ("fmov", "w10, s0"), ("ldaxr", "w8, [x0]"), ("cmp", "w8, w9"))
        and code[5] == ("stlxr", "w11, w10, [x0]")
        and code[8:] == (("clrex", ""), ("dmb", "ish"), ("fmov", "s0, w8"), ("ret", ""))
        and code[4] == ("b.ne", f"#{target+32:#x}") and code[6] == ("cbnz", f"w11, #{target+8:#x}")
        and code[7] == ("b", f"#{target+36:#x}"))


@dataclass(frozen=True)
class Initializer:
    evidence: dict
    statements: list
    fields: set
    fp_ops: set


def project(layout, owner, ctor, address, targets, bindings, walk, table, ordinal, predecessors):
    if layout.bits[owner] & 3 != 1 or targets.get(address) != ctor:
        raise Gap("Eager initializer has no unique value type body")
    code = [(address + 4*i, op, text) for i, (op, text) in enumerate(layout.globals.runtime.body(address, 4096))]
    lower = StartupLowerer(layout, owner, ctor, code, targets, (), bindings)
    lower.predecessors = predecessors
    lower.global_memory.checking_startup = True
    body = lower.lower()
    if (lower.open_specs or lower.class_inits
            or any(b.get("runtime") != "memoryBarrier" for b in lower.call_bindings)):
        raise Gap("Eager initialization may access unrelated storage")
    if (lower.dependencies
            or not lower.initializer_fields
            or not lower.features <= {"runtime-call", "startup-compare-exchange", "condition",
                                      "static-field-byref", "displaced-static-address", "startup-field-selection",
                                      "static-field-read", "metadata-class", "metadata-init-guard", "own-static-initializer-storage",
                                      "static-field-write", "static-record-storage", "packed-value-memory-transfer",
                                      "field-bitcast", "bitwise-field-transfer", "simd-immediate", "simd-dup",
                                      "simd-fmov", "simd-mvni", "read-only-literal", "read-only-vector-literal",
                                      "paired-zero-register"}):
        return None
    size, members = layout.globals.static_layout(owner)
    mutable = any(not flags & 0x20 for _, _, flags in members)
    if (not 0 < size <= 32768 or not members or mutable and "startup-compare-exchange" not in lower.features
            or any(layout.is_ref(field.kind) or field.kind in ("nint", "nuint") for field in lower.fields)
            or {idx for _, idx, _ in lower.initializer_fields} != {f["index"] for _, f, _ in members}):
        return None
    slots = {slot for slot, _, _ in lower.initializer_fields}
    prior = set()
    reads = set()
    for slot, index, offset in lower.global_memory.static_fields:
        field = next(f for f in lower.fields if f.index == index)
        item = predecessors.get(field.owner)
        if (item is None or field not in item.fields or slot not in item.evidence["slots"]
                or field.offset != offset or "startup-field-selection" not in lower.features):
            raise Gap("unproven startup predecessor field")
        prior.add(field.owner)
        prior.update(item.evidence.get("predecessors", ()))
        reads.add(slot)
    if (len(lower.metadata_guards) != 1 or next(iter(lower.metadata_guards.values())) != slots | reads
            or any(layout.globals.direct_slot(s) != (s, 1, layout.types[owner]["byvalTypeIndex"]) for s in slots)):
        return None
    off, size = layout.elf.extents[address]
    evidence = dict(typeIndex=owner, methodIndex=ctor["index"], rva=address, walk=walk, table=table,
                    ordinal=ordinal, bodySha256=sha256(layout.elf.data[off:off+size]).hexdigest(),
                    flag=next(iter(lower.metadata_guards)), slots=sorted(slots))
    if mutable:
        evidence["dependencyOnly"] = True
    if prior:
        evidence["predecessors"] = sorted(prior)
    return Initializer(evidence, body, {f for f in lower.fields if not f.static or f.owner == owner}, lower.fp_ops)


def discover(layout):
    from .corpus import call_targets

    if not hasattr(layout, "module_addresses") or not hasattr(layout.elf, "function_exports"):
        return {}
    runtime = RuntimeFunctions(layout.elf)
    result = {}
    try:
        walk = startup(runtime)
        if not walk or not (registered := registrations(layout)):
            return {}
        table, owners = registered
        targets, _ = call_targets(layout, layout.elf)
        bindings = ScalarCallBindings(layout)
        for ordinal, owner in enumerate(owners):
            ctor = class_initializer(layout, owner)
            address = layout.method_address(ctor)
            if not isolated_calls(layout, runtime, address, targets):
                break
            if item := project(layout, owner, ctor, address, targets, bindings, walk, table, ordinal, result):
                result[owner] = item
    except ValueError:
        # An unproven earlier callback could enter any later consumer.
        return result
    return result
