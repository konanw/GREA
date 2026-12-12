"""Normalize a reference-shared generic method's uses of its own method context.

IL2CPP compiles `R M<T>(...)` once for every reference `T`. That body learns what `T` is from the
hidden MethodInfo argument: `methodInfo->rgctx_data[k]` is a method specification to call, a class
or a type token, each written in the source in terms of `T`. The entries are resolved from the
method's own context table, so the rewritten body names them the way the source did:

    method   args, ctx[k], ctx[k]->methodPointer, call_indirect       ->  one call of that specification
    class    lookup(ctx, k)                                           ->  the class, as a metadata usage
    type     ctx[k]                                                   ->  the type token, as a metadata usage

Classes and type tokens become loads from negative pseudo-addresses that `usage()` resolves, so the
lowering handles them exactly like the constant metadata usages of ordinary methods.

`default(T)` of a reference `T` is compiled as a zero fill of a frame slot followed by a read of that
slot; with a proven zero fill the read is the constant zero.

Every read of the MethodInfo argument must be one of these forms; anything else is refused.
"""

from .wasm_open_context import CONTEXT_CALL, _definitions


class MethodContext:
    def __init__(self, entry, method, lookup_class, zero, signatures, interface_constraints=None, table_lookup=None,
                 value_usage=None, enumerator=None):
        self.entry = entry                # (slot, kind) -> (type or method specification, evidence)
        self.method = method              # (method specification, call signature) -> call target
        self.lookup_class = lookup_class  # function index -> evidence, or raise
        self.table_lookup = table_lookup
        self.value_usage = value_usage
        self.enumerator = enumerator      # source binding of a protected frame enumerator
        self.zero = zero                  # (callee key, frame offset, bytes) -> evidence or None
        self.signatures = signatures
        self.interface_constraints = interface_constraints or {}
        self.values = {}
        self.calls = {}
        self.proof = []
        self.usages = {}

    def usage(self, address):
        return self.usages.get(address)

    def _usage(self, slot, usage):
        address = -(1 + slot)
        if self.usages.setdefault(address, usage) != usage:
            raise ValueError('Generic method context slot is used as two different kinds')
        return [(0x41, address), (0x28, 2, 0)]

    def rewrite(self, code, frame, method_info):
        # Each strict / local-typing retry starts from the original source.
        self.values.clear()
        self.calls.clear()
        self.proof.clear()
        self.usages.clear()
        code = self._defaults([tuple(list(row)) if row[0] in (0x20,0x21,0x22) else row for row in code], frame)
        reaching = _definitions(code)

        # Only a load of the entry MethodInfo's table can supply a cached pointer.
        saved = {}
        for i in range(len(code)-2):
            if (code[i] == (0x20, method_info) and code[i+1] == (0x28, 2, 28) and
                    code[i+2][0] == 0x21 and reaching(code[i]) == {-1}):
                saved[i+2] = code[i+2][1]
        saved_locals = set(saved.values())
        reads = {}

        def header(i):
            """Number of instructions that supply the registered context table at this use."""
            if i >= len(code) or code[i][0] != 0x20:
                return 0
            row = code[i]
            if row[1] == method_info and -1 in (sources := reaching(row)):
                if sources != {-1}:
                    raise ValueError('Generic method MethodInfo is overwritten on this path')
                if code[i+1:i+2] != [(0x28,2,28)]:
                    raise ValueError('Generic method context access has an unsupported source shape')
                return 2
            if row[1] in saved_locals:
                sources = reaching(row)
                if sources & saved.keys():
                    if not sources <= saved.keys():
                        raise ValueError('Generic method context table merges with an ordinary value')
                    reads[i] = sorted(sources)
                    return 1
            return 0

        def slot_at(i):
            width = header(i)
            index = i + width
            if width and index < len(code) and code[index][:2] == (0x28,2) and code[index][2] % 4 == 0:
                return code[index][2] // 4, index+1
            # A far entry is addressed as `table - (-offset)` (or `table + offset`) before a plain load.
            if (width and index+2 < len(code) and code[index][0] == 0x41 and code[index+1] in ((0x6b,),(0x6a,))
                    and code[index+2] == (0x28,2,0)):
                offset = -code[index][1] if code[index+1] == (0x6b,) else code[index][1]
                if offset > 0 and offset % 4 == 0:
                    return offset // 4, index+3
            return None, index

        out = []
        i = 0
        while i < len(code):
            if i+2 in saved:
                i += 3
                continue
            width = header(i)
            if not width:
                out.append(code[i])
                i += 1
                continue
            first = i + width
            if first+1 < len(code) and code[first][0]==0x41 and code[first+1][0]==0x10:
                slot = code[first][1]
                lookup = self.lookup_class(code[first+1][1])
                after = first+2
            elif (self.table_lookup and first+2 < len(code) and code[first][0] == code[first+1][0] == 0x41
                    and code[first+2][0] == 0x11 and code[first+2][2] == 0
                    and self.signatures.get(code[first+2][1]) == dict(params=[127,127],results=[127])):
                slot = code[first][1]
                lookup = self.table_lookup(code[first+1][1],code[first+2][1])
                after = first+3
            else:
                after = None
            if after is not None:
                described, evidence = self.entry(slot, 'class')
                out.extend(self._usage(slot, dict(kind='type-info', type=described)))
                self.proof.append(dict(kind='method-context-class', lookup=lookup, **evidence))
                i = after
                continue
            slot, j = slot_at(i)
            if slot is None:
                raise ValueError('Generic method context access has an unsupported source shape')
            other, pointer = slot_at(j)
            if other==slot and code[pointer:pointer+1]==[(0x28,2,4)]:
                call = pointer+1
                if code[call:call + 2] == [(0x24, 3), (0x23, 3)]:
                    call += 2
                if call >= len(code) or code[call][0] != 0x11 or code[call][2] != 0:
                    raise ValueError('Generic method context pointer and MethodInfo dispatch differ')
                specification, evidence = self.entry(slot, 'method')
                target = self.method(specification, self.signatures.get(code[call][1]))
                if self.calls.setdefault(slot, target) is not target and self.calls[slot] != target:
                    raise ValueError('Generic method context slot binds two call targets')
                self.proof.append(dict(kind='method-context-call', metadataMethodIndex=target['metadataMethodIndex'], **evidence))
                out.append((CONTEXT_CALL, slot))
                i = call + 1
                continue
            try:
                if self.value_usage:
                    usage, evidence = self.value_usage(slot)
                else:
                    described, evidence = self.entry(slot, 'type')
                    usage = dict(kind='il2cpp-type',type=described)
            except ValueError:
                # A constrained-call entry can be loaded and dropped at once (the remains of a call the
                # compiler resolved another way): there is no use to describe.
                if code[j:j+1] != [(0x1a,)]:
                    raise
                try:
                    _, evidence = self.entry(slot, 'constrained-method')
                except ValueError:
                    evidence = None
                if evidence is None:
                    raise
                self.proof.append(dict(kind='method-context-unused-constrained-entry', **evidence))
                i = j + 1
                continue
            out.extend(self._usage(slot, usage))
            proof_kind = 'method-context-method-handle' if usage['kind']=='generic-method' else 'method-context-type'
            self.proof.append(dict(kind=proof_kind, **evidence))
            i = j
        if saved:
            self.proof.append(dict(kind='method-context-table-local', definitions=[dict(instruction=n, local=saved[n]) for n in sorted(saved)],
                                   reads=[dict(instruction=n, definitions=reads[n]) for n in sorted(reads)]))
        return out

    def _defaults(self, code, frame):
        """zero(fp + at, 4); load32(fp + at)  ->  0, when the fill is proven and the slot has no other reader."""
        if not frame:
            return code
        pointer = (0x20, frame['local'])
        fills = {}
        i = 0
        while i + 6 < len(code):
            if (code[i] == pointer and code[i + 1][0] == 0x41 and code[i + 2] == (0x6A,) and code[i + 3] == (0x41, 4)
                    and code[i + 4][0] == 0x10 and code[i + 5] == pointer and code[i + 6] == (0x28, 2, code[i + 1][1])):
                at = code[i + 1][1]
                effect = (self.zero(('direct', code[i + 4][1], 0), at, 4)
                          if 0 <= at <= frame['size'] - 4 and at % 4 == 0 else None)
                if effect:
                    fills[i] = (at, effect)
                    i += 7
                    continue
            i += 1
        if not fills:
            return code
        # The read directly follows its fill, so its value is zero whatever else touches the slot. Dropping
        # the fill is only safe when nothing else reads the slot or takes its address afterwards.
        slots = {at for at, _ in fills.values()}
        covered = {n for start in fills for n in range(start, start + 7)}
        for n, row in enumerate(code):
            if n in covered or row != pointer or n + 1 >= len(code):
                continue
            following = code[n + 1]
            reads = following[0] in (0x28, 0x29, 0x2A, 0x2B, 0x2C, 0x2D, 0x2E, 0x2F) and following[2] in slots
            address = following[0] == 0x41 and following[1] in slots and code[n + 2:n + 3] == [(0x6A,)]
            if reads or address:
                raise ValueError('Generic default frame slot has another use')
        out = []
        i = 0
        while i < len(code):
            if i in fills:
                at, effect = fills[i]
                self.proof.append(dict(kind='method-default-value', offset=at, source=effect))
                out.append((0x41, 0))
                i += 7
            else:
                out.append(code[i])
                i += 1
        return out
