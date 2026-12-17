"""Declaration-only projections of registered v29 runtime methods."""

import re

from .components import projected_type_definitions
from .image import RuntimeFunctions
from .layout import ByReference, Gap, Pointer, method_name
from .runtime_allocations import declared_methods


def provider(method):
    impl = method.get("implementationFlags", 0)
    if impl & 0x1000:
        return "InternalCall"
    if method["flags"] & 0x2000:
        return "PInvokeImpl"
    if impl & 3 == 3 and method["name"] in (".ctor", "Invoke", "BeginInvoke", "EndInvoke"):
        return "Runtime"
    return None


def literal(elf, address, length=None):
    try:
        name = elf.name(address)
        size = len(name.encode())
        if (name and (length is None or length == size) and not elf.unread_relocations
                and elf.constant(address, size + 1) is not None):
            return name
    except ValueError:
        pass
    raise Gap("native binding needs a complete immutable name")


def internal_name(layout, method, code):
    """Direct VM entries need no name. A dynamic thunk must supply its own literal."""
    indirect = any(op in ("br", "blr") for _, op, _ in code)
    names = []
    for pos, (pc, op, text) in enumerate(code):
        if op not in ("bl", "b"):
            continue
        for j in range(pos - 1, max(-1, pos - 12), -1):
            _, previous, args = code[j]
            if ((previous in ("stp", "str") and args.endswith("]") and "[sp" in args)
                    or (previous == "mov" and not args.startswith(("w0,", "x0,")))):
                continue
            if previous == "adr" and args.startswith("x0, #"):
                address = int(args[5:], 0)
            elif j and previous == "add" and (add := re.fullmatch(r"x0, (x\d+), #(\w+)", args)):
                page, source = code[j-1][1:]
                if page != "adrp" or not source.startswith(add[1] + ", #"):
                    break
                address = int(source.split("#")[1], 0) + int(add[2], 0)
            else:
                break
            name = literal(layout.elf, address)
            namespace, owner = layout.names[method["declaringType"]]
            expected = ".".join(filter(None, (namespace, owner.replace(".", "/")))) + "::" + method["name"]
            if name.split("(", 1)[0] != expected:
                raise Gap("InternalCall name differs from registered MethodDef")
            names.append(dict(name=name, nameRva=address, resolver=int(text[1:], 0), callPc=pc))
            break
    if indirect and (len(names) != 1 or sum(op == "bl" for _, op, _ in code) != 1):
        raise Gap("unproven InternalCall resolver name")
    return dict(resolutions=names) if names else {}


def signature(layout, method):
    result = layout.signature_kind(method["returnTypeIndex"])
    args = tuple(layout.parameters(method, layout.signature_kind))
    if (isinstance(result, ByReference) or any(kind == "void" for kind, _ in args)
            or len({name for _, name in args}) != len(args)):
        raise Gap("unsupported runtime declaration signature")
    return result, args


def delegate(layout, owner):
    t = layout.types[owner]
    members = declared_methods(layout, owner)
    methods = {m["name"]: m for m in members}
    if (not t["flags"] & 0x100 or t["fieldCount"] or len(methods) != len(members)
            or t["methodCount"] != len(members)
            or set(methods) not in ({".ctor", "Invoke"}, {".ctor", "Invoke", "BeginInvoke", "EndInvoke"})
            or any(m["declaringType"] != owner or m["implementationFlags"] != 3
                   or m["genericContainerIndex"] >= 0 or m["flags"] & 0x2410 for m in members)
            or layout.signature_registration.delegate_invoke(owner) != methods["Invoke"]["index"]):
        raise Gap("unproven runtime delegate family")
    ctor = methods[".ctor"]
    if (ctor["flags"] & 0x1807 != 0x1806 or layout.kind(ctor["returnTypeIndex"]) != "void"
            or tuple(k for k, _ in layout.parameters(ctor)) != ("object", "nint")):
        raise Gap("unproven runtime delegate constructor")
    invoke = methods["Invoke"]
    result, args = signature(layout, invoke)
    if "BeginInvoke" in methods:
        begin, end = methods["BeginInvoke"], methods["EndInvoke"]
        async_result, inputs = signature(layout, begin)
        output, outputs = signature(layout, end)
        kinds = tuple(k for k, _ in args)
        callback = inputs[-2][0] if len(inputs) >= 2 else None
        if (any(m["flags"] & 0x47 != 0x46 for m in (begin, end))
                or not isinstance(async_result, int) or not isinstance(callback, int)
                or any(layout.assembly[k] != "mscorlib" or layout.names[k] != ("System", name)
                       for k, name in ((async_result, "IAsyncResult"), (callback, "AsyncCallback")))
                or tuple(k for k, _ in inputs) != (*kinds, callback, "object") or output != result
                or tuple(k for k, _ in outputs) != (*(k for k in kinds if isinstance(k, ByReference)), async_result)):
            raise Gap("unproven asynchronous delegate signatures")
    return result, args, dict(invokeMethod=invoke["index"])


def declaration(layout, method, targets, code):
    kind = provider(method)
    owner, mid = method["declaringType"], method["index"]
    definition = layout.types[owner]
    impl, flags = method["implementationFlags"], method["flags"]
    if (not code or targets.get(code[0][0]) is not method or layout.methods[mid] is not method
            or layout.method_address(method) != code[0][0]
            or not definition["methodStart"] <= mid < definition["methodStart"] + definition["methodCount"]
            or method["genericContainerIndex"] >= 0 or definition["genericContainerIndex"] >= 0
            or definition["flags"] & 0x20 or flags & 0x400 or impl & 4
            or (impl & 0x1003, bool(flags & 0x2000)) != {
                "InternalCall": (0x1000, False), "Runtime": (3, False), "PInvokeImpl": (0, True)}[kind]):
        raise Gap("ambiguous runtime MethodDef registration or flags")
    if kind == "Runtime":
        result, args, proof = delegate(layout, owner)
        name = layout.type_name(owner)
        prefix = "public delegate "
    else:
        result, args = signature(layout, method)
        name = method_name(method)
        if kind == "InternalCall":
            proof = internal_name(layout, method, code)
            ns = "global::System.Runtime.CompilerServices."
            attribute = f"[{ns}MethodImpl({ns}MethodImplOptions.InternalCall)]"
        else:
            if not flags & 16 or not impl & 0x80:
                raise Gap("unsupported PInvokeImpl declaration flags")
            proof = pinvoke(layout.elf, code)
            attribute = ('[global::System.Runtime.InteropServices.DllImport("'
                         + proof["library"] + '", EntryPoint = "' + proof["entry"] + '")]')
        prefix = attribute + " public " + ("static " if flags & 16 else "") + "extern "
    if any(isinstance(k, Pointer) for k in (result, *(k for k, _ in args))):
        # The registered signature itself is unsafe C#.
        prefix = prefix.replace("public ", "public unsafe ", 1)
    types = {tid for k in (result, *(k for k, _ in args)) for tid in projected_type_definitions(k)}
    for tid in types:
        if layout.bits[tid] & 2 and layout.scalar(tid) not in (
                "sbyte", "byte", "short", "ushort", "int", "uint", "long", "ulong"):
            raise Gap("invalid runtime declaration enum")
    params = ", ".join(f"{layout.type_name(k)} @{n}" for k, n in args)
    text = f"{prefix}{layout.type_name(result)} {name}({params});"
    return dict(provider=kind, flags=flags, implementationFlags=impl, declaration=text,
                signatureTypes=sorted(types), **proof)


def import_arguments(elf, instructions):
    """Replay just the register constants and the two StringViews passed in x0."""
    words, regs = {}, {}
    for _, op, text in instructions:
        parts = text.split(", ")
        reg = parts[0]
        if op == "adrp" and re.fullmatch(r"x\d+, #\w+", text):
            regs[reg] = int(parts[1][1:], 0)
        elif op == "mov" and re.fullmatch(r"w\d+, #\w+", text):
            regs["x" + reg[1:]] = int(parts[1][1:], 0)
        elif op == "add" and re.fullmatch(r"x\d+, x\d+, #\w+", text) and type(regs.get(parts[1])) is int:
            regs[reg] = regs[parts[1]] + int(parts[2][1:], 0)
        elif (op, text) == ("mov", "x0, sp"):
            regs["x0"] = "sp"
        elif op == "stp" and re.fullmatch(r"x\d+, x\d+, \[sp(?:, #0x10)?\]", text):
            words[16 if "#0x10" in text else 0] = regs.get(reg), regs.get(parts[1])
        elif (op == "ldr" and re.fullmatch(r"d0, \[x\d+(?:, #\w+)?\]", text)
              or op == "str" and re.fullmatch(r"(?:d0, \[sp, #0x20\]|w(?:zr|\d+), \[sp, #0x28\])", text)
              or op == "strb" and re.fullmatch(r"w(?:zr|\d+), \[sp, #0x2c\]", text)):
            continue
        else:
            raise Gap("unknown PInvoke resolver argument setup")
    if (regs.get("x0") != "sp" or set(words) != {0, 16}
            or any(type(x) is not int for pair in words.values() for x in pair)):
        raise Gap("incomplete PInvoke resolver arguments")
    library, entry = (literal(elf, *words[k]) for k in (0, 16))
    if not all(re.fullmatch(r"[a-zA-Z0-9_.@+$-]+", s) for s in (library, entry)):
        raise Gap("unsupported native import name")
    return dict(library=library, entry=entry, libraryRva=words[0][0], entryRva=words[16][0])


def pinvoke(elf, code):
    """Recognize the v29 cached trampoline and the resolver consuming its name pair."""
    runtime = RuntimeFunctions(elf)
    for j, (_, op, args) in enumerate(code):
        if op != "cbnz" or not args.startswith("x"):
            continue
        register, skip = args.split(", ")
        end = (int(skip[1:], 0) - code[0][0]) // 4
        if not j + 3 < end < len(code) or code[end-1][1] != "str" or not code[end-1][2].startswith("x0, ["):
            continue
        slot = code[end-1][2][4:]
        if not any((o, a) == ("ldr", f"{register}, {slot}") for _, o, a in code[:j]):
            continue
        call = end - 2 - (code[end-2][1:] == ("mov", register + ", x0"))
        if code[call][1] != "bl":
            continue
        resolver = int(code[call][2][1:], 0)
        thunk = runtime.instructions(resolver)
        if len(thunk) != 1 or thunk[0][0] != "b":
            continue
        target = int(thunk[0][1][1:], 0)
        entry = runtime.instructions(target, 4096)
        if (len(entry) < 10 or tuple(op for op, _ in entry[:5]) != ("sub", "str", "stp", "stp", "stp")
                or entry[5:9] != (("ldr", "w2, [x0, #0x24]"), ("add", "x20, x0, #0x10"),
                                  ("mov", "x1, x20"), ("mov", "x19, x0"))
                or entry[9][0] != "bl" or ("ldp", "x0, x1, [x19]") not in entry):
            continue
        return dict(resolver=resolver, resolverBody=target, callPc=code[call][0],
                    **import_arguments(elf, code[j+1:call]))
    raise Gap("PInvokeImpl lacks proven library and entry arguments")
