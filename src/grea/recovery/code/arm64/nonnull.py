"""Prove reference receivers from registered types and executable call targets."""

from functools import cache
import re

from .frame import Frame
from .layout import Gap, ReferenceVector, VECTOR_TYPES


class ReceiverEvidence:
    def __init__(self, bindings, targets, noops, null_helper, image=None):
        from .image import RuntimeFunctions

        self.layout = bindings.registration.layout
        self.registration = bindings.registration
        self.image = bindings.runtime.image if image is None else image
        self.runtime = bindings.runtime if self.image is bindings.runtime.image else RuntimeFunctions(self.image)
        self.targets = targets
        self.noops = noops
        self.null_helper = null_helper
        self.ancestors = cache(self._ancestors)
        self.noop_path = cache(self._noop_path)
        self.null_target = cache(self._null_target)

    def _ancestors(self, kind):
        """Return the exact chain of projectable reference-class TypeDefs."""
        layout = self.layout
        parents = []
        current = kind
        while isinstance(current, int) and layout.is_ref(current):
            definition = layout.types[current]
            index = definition["parentTypeIndex"]
            if index < 0 or definition["flags"] & 32:
                break
            try:
                parent = layout.kind(index)
            except Gap:
                break
            if parent == "object":
                break
            if (not isinstance(parent, int) or not layout.is_ref(parent)
                    or parent == kind or parent in parents or len(parents) >= 64):
                raise Gap("unproven receiver ancestry")
            if layout.types[parent]["flags"] & 32:
                break
            parents.append(parent)
            current = parent
        return tuple(parents)

    def _noop_path(self, entry):
        """Prove a void chain of register-only tail thunks ending in an exact RET."""
        visited = []
        while entry not in self.noops:
            method = self.targets.get(entry)
            if (method is None or entry in visited or len(visited) >= 32
                    or entry in getattr(self.image, "exception_tables", ())):
                return ()
            try:
                if self.layout.kind(method["returnTypeIndex"]) != "void":
                    return ()
            except Gap:
                return ()
            code = self.runtime.instructions(entry, limit=16)
            if (not code or code[-1][0] != "b"
                    or any(op != "nop" and not (op == "mov" and re.fullmatch(
                        r"(?:x(?:[0-9]|1[0-7]), xzr|w(?:[0-9]|1[0-7]), wzr)", operand))
                           for op, operand in code[:-1])):
                return ()
            visited.append(entry)
            entry = int(code[-1][1][1:], 0)
        return (*visited, entry)

    def _null_target(self, entry):
        """Follow the zero receiver through a private prologue to an exact throw."""
        from .lowering import integer, reg_key, reg_width

        if entry in getattr(self.image, "exception_tables", ()):
            return None
        code = self.runtime.instructions(entry, limit=64)
        registers = {"g0": integer(0, 64)}
        frame = Frame()
        seen = set()
        pc = 0
        flags_zero = False
        while 0 <= pc < len(code) and pc not in seen:
            seen.add(pc)
            op, operand = code[pc]
            args = operand.split(", ")
            if op in ("str", "stp") and ", [sp" in operand:
                try:
                    frame.access(op, operand, registers, reg_key, reg_width)
                except Gap:
                    return None
            elif op == "sub" and args[:2] == ["sp", "sp"] and len(args) == 3:
                try:
                    frame.adjust(-int(args[-1][1:], 0))
                except (Gap, ValueError):
                    return None
            elif op == "mov" and len(args) == 2 and re.fullmatch(r"x(?:[0-9]|1[0-9]|2[0-8])", args[0]):
                source = registers.get(reg_key(args[1])) if args[1].startswith("x") else None
                if source is None:
                    registers.pop(reg_key(args[0]), None)
                else:
                    registers[reg_key(args[0])] = source
            elif op == "cmp" and len(args) == 2 and args[0].startswith("x") and args[1] in ("#0", "#0x0", "xzr"):
                flags_zero = reg_key(args[0]) in registers
            elif op in ("cbz", "cbnz", "b.eq", "b.ne"):
                if op in ("cbz", "cbnz"):
                    if not args[0].startswith("x") or reg_key(args[0]) not in registers:
                        return None
                elif not flags_zero:
                    return None
                if op in ("cbz", "b.eq"):
                    pc = (int(args[-1][1:], 0) - entry) // 4
                    continue
            elif op in ("bl", "b"):
                target = int(operand[1:], 0)
                if op == "b" and entry <= target < entry + len(code) * 4:
                    pc = (target - entry) // 4
                    continue
                if target not in self.targets and (
                        self.runtime.role(target) == "NullReferenceException" or self.null_helper(target)):
                    return target
                return None
            elif op != "nop":
                return None
            pc += 1
        return None

    def receiver(self, lower, value, owner, pc, entry, lines):
        if not value.text:
            raise Gap("unproven non-null call receiver")
        expression = value.text
        parents = ()
        if value.kind != owner:
            if not isinstance(value.kind, int) or not self.layout.is_ref(value.kind):
                raise Gap("unproven non-null call receiver")
            ancestors = self.ancestors(value.kind)
            if owner not in ancestors:
                raise Gap("unproven non-null call receiver")
            parents = ancestors[:ancestors.index(owner) + 1]
            expression = f"(({self.layout.type_name(owner)})({expression}))"
        if not (value.receiver or value.nonnull):
            if not self.layout.is_ref(value.kind):
                raise Gap("unproven non-null call receiver")
            target = self.null_target(entry)
            if target is None:
                raise Gap("unproven non-null call receiver")
            lines.append(f"if (object.ReferenceEquals({value.text}, null)) throw new global::System.NullReferenceException();")
            lower.features.add("callee-null-check")
            lower.call_bindings.append(dict(pc=pc, target=target, runtime="NullReferenceException", via=entry))
        if parents:
            lower.receiver_bases.update(zip((value.kind, *parents[:-1]), parents, strict=True))
            lower.features.add("ancestor-call-receiver")
        return expression

    def length(self, lower, value, op, register, offset, registers, lines):
        """Project a proven-live ARM64 IL2CPP string or SZARRAY length slot."""
        from .lowering import Value, reg_key, reg_width

        if not (value.receiver or value.nonnull) or not value.text:
            return False
        if value.kind == "string" and register.startswith("w"):
            try:
                matches = offset == self.registration.string_length_offset
            except Gap:
                matches = False
            if not matches:
                return False
            feature = "nonnull-string-length"
        elif ((isinstance(value.kind, ReferenceVector) and value.kind.rank == 1 or value.kind in VECTOR_TYPES)
              and offset == 0x18 and register.startswith(("w", "x"))):
            feature = "nonnull-vector-length"
        else:
            return False
        if op not in ("ldr", "ldur") or register.endswith("zr"):
            return False
        width = reg_width(register)
        lower.locals += 1
        name = f"{lower.local_prefix}{lower.locals}"
        member = "Length" if width == 32 else "LongLength"
        lines.append(f"var {name} = ({value.text}).{member};")
        registers[reg_key(register)] = Value("int" if width == 32 else "long", name, width)
        lower.features.add(feature)
        return True
