"""Lower isolated startup dependencies in registration order."""

from .layout import Gap
from .lowering import Lowerer, ManagedAddress, Value, clobber_call_registers, read_reg
from .runtime_class_init import ready_key
from .scalar_addressing import rebase


class StartupLowerer(Lowerer):
    """Only earlier, completely projected entries are available to this initializer."""

    def path(self, pos, regs, flags, depth, frame, *, stop=None):
        if pos == 0:
            frame.initialized |= {ready_key(owner) for owner in self.predecessors}
        return super().path(pos, regs, flags, depth, frame, stop=stop)

    def direct_call(self, pc, addr, regs, lines, frame, *, allow_address=True):
        from .eager_statics import atomic_leaf

        runtime = self.bindings.runtime
        code = runtime.instructions(addr)
        target = runtime.destination(code[0], "b") if len(code) == 1 else addr
        if not target or not atomic_leaf(runtime.instructions(target), target):
            return super().direct_call(pc, addr, regs, lines, frame, allow_address=allow_address)
        elf = self.layout.elf
        for start in {addr, target}:
            size = elf.extents[start][1]
            if (elf.unread_relocations or start in elf.exception_tables
                    or any(at in elf.relocations for at in range(start - 7, start + size))):
                raise Gap("unproven startup atomic body")
        storage, offset = rebase(read_reg(regs, "x0"), 0)
        if not allow_address or storage.kind != "static-storage" or storage.address != self.owner or offset % 4:
            raise Gap("unproven startup atomic destination")
        field = self.global_memory.field_argument(storage, offset, frame.initialized)
        if field.kind != ManagedAddress("float", "ref"):
            raise Gap("unproven startup atomic field")
        value, comparand = read_reg(regs, "s0"), read_reg(regs, "s1")
        self.locals += 1
        name = f"{self.local_prefix}{self.locals}"
        lines.append(f"var {name} = global::System.Threading.Interlocked.CompareExchange("
                     f"ref {field.text}, {value.text}, {comparand.text});")
        clobber_call_registers(regs)
        regs["v0"] = Value("float", name, 32, cleared_upper_lane=True)
        self.features.add("startup-compare-exchange")

    def select_static(self, yes, no, test, frame, lines):
        left, a = rebase(yes, 0)
        right, b = rebase(no, 0)
        if left.kind != "static-storage" or left != right or left.address not in self.predecessors:
            return None
        # Select a managed location. The actual load is still checked at
        # its original instruction and cannot write through this alias.
        fields = []
        for offset in (a, b):
            field, _, own = self.global_memory.checked_field(left, offset, frame.initialized, read=True)
            if own or field.offset != offset or field.kind != "float" or offset % 4:
                raise Gap("unproven startup conditional field")
            self.global_memory.record_static_field(left, field, own)
            fields.append(f"{self.layout.type_name(field.owner)}.@{field.name}")
        self.locals += 1
        name = f"{self.local_prefix}{self.locals}"
        lines.append(f"ref readonly float {name} = ref ({test} ? ref {fields[0]} : ref {fields[1]});")
        self.features.add("startup-field-selection")
        return Value(ManagedAddress("float", "in"), name, 64)


def emit_startup(layout, eager, methods, fields, fp_ops, types):
    if not eager:
        return
    entries = layout.globals.eager_initializers
    ordered = sorted(eager, key=lambda t: entries[t].evidence["ordinal"])
    # The compiler is free to choose module initializer order. Use one
    # dispatcher if there is any ordering edge between projected entries.
    grouped = any(entries[t].evidence.get("predecessors") for t in ordered)
    attribute = "[global::System.Runtime.CompilerServices.ModuleInitializer] "
    for owner in ordered:
        startup = entries[owner]
        fields.update(startup.fields)
        fp_ops.update(startup.fp_ops)
        types.add(owner)
        signature = "internal static void GreaEagerInit()"
        methods[owner].append((signature if grouped else attribute + signature, startup.statements,
                               f"Eager static initialization, MethodDef {startup.evidence['methodIndex']}"))
    if grouped:
        calls = [f"{layout.type_name(t)}.GreaEagerInit();" for t in ordered]
        methods[ordered[0]].append((attribute + "internal static void GreaStartup()", calls,
                                    "Registered eager initialization order"))
