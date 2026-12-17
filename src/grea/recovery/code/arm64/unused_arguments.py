"""Prove dead incoming argument locations from complete native MethodDef bodies."""

from dataclasses import replace
from functools import lru_cache
import re

from .layout import ByReference, Gap, WIDTH
from .player_aggregates import abi_record, abi_registers

_SWITCH_WINDOW = 16

# Explicit operands only. A match in a source (including an address) always
# wins over a destination. In particular MOVK and BFI are not full writes.
_DEFINE = frozenset("""
    mov movn movz adr adrp add adds sub subs neg and ands orr eor bic mvn
    mul madd msub smull umull lsl lsr asr ubfx sbfx ubfiz sbfiz sxtw sxth
    sxtb uxtb uxth cset csetm csel csinc csinv csneg cinc fmov fadd fsub fmul fdiv fcsel scvtf ucvtf fcvt fabs fneg fsqrt
    ldr ldrb ldrh ldrsw ldrsb ldrsh ldur ldurb ldurh ldursw ldursb ldursh
""".split())
_OTHER = frozenset("""
    nop cmp cmn tst ccmp ccmn movk bfi bfxil str strb strh stur sturb sturh
    stp fcmp movi fmin fmax
""".split())


class UnusedArguments:
    def __init__(self, layout, targets, runtime):
        self.layout = layout
        self.targets = targets
        self.runtime = runtime
        self.proven = lru_cache(maxsize=8192)(self.proven)
        self.context = lru_cache(maxsize=8192)(self.context)
        self.shared_inputs = lru_cache(maxsize=8192)(self.shared_inputs)

    def shared_inputs(self, target):
        """Upper bounds over all registered shared ABIs, including MethodInfo."""
        from .scalar_stack import parameter_location
        from .shared_calls import SharedCalls

        registration = self.layout.signature_registration
        bodies = registration.bodies.get(target)
        if not bodies:
            return None
        calls = SharedCalls(registration, self.runtime)
        bounds = (0, 0)
        for spec, _ in bodies:
            signature = calls.signature(target, spec)
            if signature is None:
                return None
            gp, fp, stack = int(signature.receiver is not None), 0, 0
            for kind in signature.parameters:
                _, gp, fp, _, stack = parameter_location(self, kind, gp, fp, abi_record(self, kind), stack)
            bounds = max(bounds[0], gp + 1), max(bounds[1], fp)
        return bounds

    def context(self, entry):
        method = self.targets.get(entry)
        if (not method or method["genericContainerIndex"] >= 0 or method["flags"] & 0x2400
                or method.get("implementationFlags", 0) & 3
                or self.layout.types[method["declaringType"]]["genericContainerIndex"] >= 0):
            return None
        from .scalar_stack import parameter_location

        gp, fp, stack = int(not method["flags"] & 16), 0, 0
        for kind, _ in self.layout.parameters(method, self.layout.signature_kind):
            _, gp, fp, _, stack = parameter_location(self, kind, gp, fp, abi_record(self, kind), stack)
        return gp, fp, stack

    def proven(self, entry, position, depth=0, *, bank="g"):
        try:
            return self._walk(entry, position, depth, bank)
        except ValueError:
            return False

    def unused_method_info(self, entry, position):
        """Prove the separately identified hidden register, never an explicit argument."""
        try:
            return self._walk(entry, position, 0, "g", hidden=True)
        except ValueError:
            return False

    def _walk(self, entry, position, depth, bank, *, hidden=False):
        from .player_eh import protected_sites

        if depth >= 6 or bank not in ("g", "v", "stack") or position < 0 or hidden and bank != "g":
            return False
        if bank != "stack" and position >= 8:
            return False  # X8 is the indirect result register, not the next argument.
        context = self.context(entry)
        bank_index = ("g", "v", "stack").index(bank)
        if context is None or (position != context[0] if hidden else position >= context[bank_index]):
            return False
        code = self.runtime.instructions(entry, limit=16384)
        if not code:
            return False
        if bank == "stack":
            return (entry not in self.layout.elf.exception_tables and position % 8 == 0
                    and stack_unread(code, position))
        if entry in self.layout.elf.exception_tables and not isinstance(self.layout.elf.exception_tables, dict):
            return False
        sites = protected_sites(self.layout.elf, entry, len(code) * 4, include_empty=True)
        if any((lo | hi | pad) % 4 or not pad and action for lo, hi, pad, action in sites):
            return False
        result = self.layout.signature_kind(self.targets[entry]["returnTypeIndex"])
        returned = () if result == "void" else abi_registers(self, result, 0, 0, abi_record(self, result))[0]
        names = {f"{prefix}{position}" for prefix in ("xw" if bank == "g" else "bhsdqv")}
        pending, seen = [(entry, 0)], {}
        while pending:
            pc, straight = pending.pop()
            # Track the shortest uninterrupted prefix checked at this PC.
            # Revisit a table if another edge can bypass its range check.
            if seen.get(pc, _SWITCH_WINDOW + 1) <= straight:
                continue
            seen[pc] = straight
            if pc % 4 or not entry <= pc < entry + len(code) * 4:
                return False
            op, args = code[(pc - entry) // 4]
            if op == "ret":
                if args or names.intersection(returned):
                    return False
                continue
            if op in ("bl", "b"):
                target = self.runtime.destination((op, args), op)
                if target is None:
                    return False
                if op == "b" and entry <= target < entry + len(code) * 4:
                    pending.append((target, 0))
                    continue
                if entry in self.layout.elf.exception_tables:
                    site = next((s for s in sites if s[0] <= pc < s[1]), None)
                    if site is None:
                        return False
                    if site[2]:
                        # Keep the argument live even at the landing pad. An
                        # unwind or a volatile call is not a proven overwrite.
                        pending.append((site[2], 0))
                if target in self.targets:
                    # Include the implicit MethodInfo. A parameter forwarded
                    # unchanged needs its own proof; an opaque call cannot kill it.
                    nested = self.context(target)
                    if nested is None:
                        return False
                    if bank == "g" and position == nested[0]:
                        if not self._walk(target, position, depth + 1, bank, hidden=True):
                            return False
                    elif position < nested[bank_index] and not self.proven(target, position, depth + 1, bank=bank):
                        return False
                else:
                    from .runtime_class_init import is_init_wrapper

                    role = self.runtime.role(target)
                    if role in ("NullReferenceException", "IndexOutOfRangeException"):
                        continue
                    gp = {"objectNew": 1, "arrayNew": 2, "box": 2, "unbox": 1, "memoryBarrier": 0}.get(role)
                    if gp is None and (is_init_wrapper(self.runtime, target)
                                       or self.layout.globals.runtime.entry(target)):
                        gp = 1
                    if gp is None:
                        bounds = self.shared_inputs(target)
                        if bounds is None or position < bounds[bank_index]:
                            return False
                    elif bank == "g" and position < gp:
                        return False
                if op == "b":
                    if names.intersection(returned):
                        # A tail call may forward a return register only if its
                        # own all-path proof covers that very result location.
                        if (target not in self.targets or position >= nested[bank_index]
                                or self.layout.signature_kind(self.targets[target]["returnTypeIndex"]) != result):
                            return False
                    continue
            else:
                if op in ("cbz", "cbnz", "tbz", "tbnz") or op.startswith("b."):
                    pending.append((int(args.rsplit("#", 1)[1], 0), 0))
                elif op == "br":
                    if args in names:
                        return False
                    destinations = switch_successors(self.layout.elf, code, entry, pc, straight)
                    if not destinations:
                        return False
                    pending.extend((dest, 0) for dest in destinations)
                    continue
                elif op == "mrs" and re.fullmatch(r"x\d+, tpidr_el0", args):
                    if args.split(", ")[0] in names:
                        continue
                elif op not in _DEFINE and op not in _OTHER and op != "ldp":
                    return False
                count = 2 if op == "ldp" else int(op in _DEFINE)
                operands = args.split(", ", count)
                if names.intersection(re.findall(r"\b[wxvsdqbh]\d+\b", operands[-1])):
                    return False
                # A lane insertion such as MOV V0.S[1], W2 preserves
                # other lanes. Only a whole scalar or Q destination kills.
                if names.intersection(operands[:count]):
                    continue
            pending.append((pc + 4, min(_SWITCH_WINDOW, straight + 1)))
        return True


def switch_successors(elf, code, entry, pc, straight):
    """Replay only an uninterrupted unsigned bounds check and relative table.

    The caller has checked all explicit reads, including BR. A branch into
    the middle of this sequence cannot borrow an earlier path's bound.
    """
    from .lowering import Value, reg_key
    from .relative_switch import TableBranch, TableIndex, add_delta, load_delta

    at = (pc - entry) // 4
    start = max(0, at - straight)
    compare = next((i for i in range(at - 1, start - 1, -1) if code[i][0] == "cmp"), None)
    if compare is None or not hasattr(elf, "scalar_data"):
        return ()
    match = re.fullmatch(r"(w\d+), #(0x[\da-f]+|\d+)", code[compare][1])
    if not match or (limit := int(match[2], 0)) > 511:
        return ()
    # CMP Wn proves no upper bits. An immediately preceding W write or
    # a subsequent MOV Wd,Wn is needed for a 64-bit table index.
    written = (compare > start and code[compare - 1][0] in ("sub", "add", "mov", "ldr", "ldrb")
               and code[compare - 1][1].startswith(match[1] + ", "))
    selector = Value("uint", "selector", 32)
    bound = TableIndex(selector, 32, limit)
    regs = {reg_key(match[1]): replace(selector, high_unknown=not written)}
    checked = False
    for op, text in code[compare + 1:at]:
        args = text.split(", ")
        key = reg_key(args[0])
        if op == "b.hi" and not checked:
            checked = True
        elif op in ("adrp", "adr"):
            regs[key] = Value("literal-address", "", 64, address=int(args[1][1:], 0))
        elif op == "mov" and args[0].startswith("w"):
            value = regs.get(reg_key(args[1])) if re.fullmatch(r"w\d+", args[1]) else None
            if value and value.text == selector.text:
                regs[key] = selector
            else:
                regs.pop(key, None)
        elif op == "add" and len(args) == 3 and args[0].startswith("x") and args[2].startswith("#"):
            base = regs.get(reg_key(args[1]))
            if not base or base.kind != "literal-address":
                return ()
            regs[key] = replace(base, address=base.address + int(args[2][1:], 0))
        elif checked and (load_delta(elf, op, text, regs, bound) or add_delta(op, args, regs)):
            continue
        elif op == "ldr" and re.fullmatch(r"x\d+, \[x\d+(?:, #(?:0x[\da-f]+|\d+))?\]", text):
            regs.pop(key, None)
        else:
            return ()
    branch = regs.get(reg_key(code[at][1]))
    if not branch or not isinstance(branch.kind, TableBranch):
        return ()
    return {branch.kind.base + 4 * delta for delta in branch.kind.delta.entries}


def stack_unread(code, offset):
    """Leaf-only proof. Reject aliases, SP writeback and all unknown edges."""
    sp = 0
    for op, args in code:
        if op == "ret":
            return not args and sp == 0
        if op in ("add", "sub") and (adjust := re.fullmatch(r"sp, sp, #(0x[0-9a-f]+|[0-9]+)", args)):
            sp += int(adjust[1], 0) * (1 if op == "add" else -1)
            if sp > 0 or sp % 16:
                return False
        elif op in ("ldr", "ldur", "ldp", "str", "stur", "stp"):
            access = re.fullmatch(r"([wxsdq])(?:\d+|zr)(?:, (\1)(?:\d+|zr))?, "
                                  r"\[sp(?:, #(-?0x[0-9a-f]+|-?\d+))?\]", args)
            if not access or bool(access[2]) != (op in ("ldp", "stp")):
                return False
            at = sp + int(access[3] or "0", 0)
            size = dict(w=4, x=8, s=4, d=8, q=16)[access[1]] * (2 if access[2] else 1)
            if at < sp or at < offset + 8 and at + size > offset:
                return False
        elif (op not in _DEFINE and op not in _OTHER or op.startswith(("ld", "st"))
              or re.search(r"\bw?sp\b", args)):
            return False
    return False


def default_argument(lower, entry, kind, name, regs):
    """Only substitute a missing by-value scalar or reference, never an address.

    A partial W argument cannot supply a pointer, even if copied via MOV X.
    """
    bank = "v" if name[0] in "sd" else "g"
    value = regs.get(bank + name[1:])
    return (entry is not None and lower.receivers is not None and name[0] in "wxsd"
            and not isinstance(kind, ByReference)
            and (value is None or name[0] == "x" and value.width == 32 and value.high_unknown
                 and lower.layout.is_ref(kind))
            and (kind in WIDTH or lower.layout.is_ref(kind)
                 or isinstance(kind, int) and lower.layout.payload(kind) is not None)
            and lower.receivers.unused.proven(entry, int(name[1:]), bank=bank))


def self_receiver(lower, target, entry):
    """Name the current instance where the native call leaves x0 dead or unrelated.

    The callee provably never reads its receiver, so any non-null object of
    the declaring class gives the same call. `this` always exists here, and
    keeps one form when another edge reaches the same site with it in x0.
    """
    from .lowering import Value

    owner = target["declaringType"]
    if (lower.static or target["flags"] & 16 or target["name"] == ".ctor" or lower.receivers is None
            or not lower.layout.is_ref(owner) or not lower.layout.is_ref(lower.owner)
            or not lower.receivers.unused.proven(entry, 0)):
        return None
    text = "this"
    if owner != lower.owner:
        from .reference_projection import project_upcast

        if not project_upcast(lower, lower.owner, owner):
            return None
        text = f"(({lower.layout.type_name(owner)})(this))"
    lower.features.add("unread-self-receiver")
    return Value(owner, text, 64, receiver=True)


def emit_without_receiver(lower, target, pc, entry, regs, frame, lines, allow_address, *, stale=False):
    """Calling an instance method on default would introduce a CLR null check."""
    from .open_closure import Boundary

    owner = target["declaringType"]
    if (target["flags"] & 16 or target["name"] == ".ctor" or not lower.layout.is_ref(owner)
            or not (lower.receivers.unused.proven(entry, 0) if stale else
                    default_argument(lower, entry, owner, "x0", regs))):
        return False
    # One native site cannot be both this boundary and a call of the body.
    if lower.receiver_forms.setdefault(pc, "default") != "default":
        raise Gap("mixed direct receiver forms at one call site")
    boundary = Boundary(target["index"], unused_receiver=True)
    result = lower.signature_kind(target["returnTypeIndex"])
    params = tuple(lower.layout.parameters(target, lower.signature_kind))
    unused = [0]
    args = lower.call_arguments(params, regs, 1, frame=frame, lines=lines, allow_address=allow_address,
                                entry=entry, unused=unused)
    call = f"global::GreaRecovered.Arm64.OpenCalls.{boundary.key}({', '.join(['default', *args])})"
    lower.call_result(result, call, regs, lines)
    kinds = (owner, *(kind for kind, _ in params))
    lower.open_specs[boundary] = result, tuple((kind, f"arg{i}") for i, kind in enumerate(kinds))
    lower.call_bindings.append(dict(pc=pc, target=entry, method=target["index"], unusedArguments=unused,
                                    dispatch="open-unused-receiver", openBoundary=boundary.key))
    lower.features.add("unused-call-receiver")
    return True
