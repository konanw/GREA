"""Normalize proved accesses to a shared method's declaring class context."""

from .wasm_record_structures import tree


CONTEXT_VALUE, CONTEXT_CALL = 0x103, 0x104


def _definitions(code):
    from .wasm_state_ir import local_webs

    uses, defs, webs = local_webs(tree(code))
    writes = {}
    for index, row in enumerate(code):
        site = id(row)
        if site in defs:
            writes[webs[defs[site]]['writes'][site]] = index

    def reaching(row):
        site = id(row)
        if site not in uses:
            raise ValueError('Unreachable shared-context operand')
        return {writes.get(d, -1) for d in webs[uses[site]]['reads'][site]}

    return reaching


def _exit_paths(code):
    blocks, jumps, end = [], {}, {}
    for i, row in enumerate(code):
        if row[0] in (2, 3, 4):
            blocks.append(i)
        elif row[0] == 0x0C and row[1] < len(blocks):
            jumps[i] = blocks[-1 - row[1]]
        elif row[0] == 0x0B and blocks:
            end[blocks.pop()] = i + 1
    return {i: end[start] for i, start in jumps.items() if code[start][0] != 3}


def _return_load(code, frame, reaching, zero, proof):
    """Move a terminal reference load to its incoming private-zero/static addresses.

    Between each definition and the original read only unconditional block exits
    may execute. Neither address nor its local may have any other consumer.
    """
    end = len(code) - 1
    if end and code[end - 1] == (0x0F,):
        end -= 1
    if end >= 2 and code[end - 2][0] == 0x21 and code[end - 1] == (0x20, code[end - 2][1]):
        end -= 2
    if not frame or end < 2 or code[end - 2][0] != 0x20 or code[end - 1] != (0x28, 2, 0):
        return code
    at = end - 2
    definitions = reaching(code[at])
    if len(definitions) < 2 or -1 in definitions:
        return code
    jumps = _exit_paths(code)
    edits = {at + 1: (1, [])}
    frame_get = (0x20, frame['local'])
    frame_reads = set()
    effects = []
    for i in definitions:
        if code[i][0] != 0x21:
            return code
        j = i + 1
        while j < at:
            if code[j] == (0x0B,):
                j += 1
            elif j in jumps and jumps[j] > j:
                j = jumps[j]
            else:
                return code
        if j != at:
            return code
        # Both fp+offset occurrences must be the same, and the clear must have
        # no behavior beyond writing the four bytes returned along this exit.
        if (
            i >= 8
            and code[i - 8] == frame_get
            and code[i - 7][0] == 0x41
            and code[i - 6] == (0x6A,)
            and code[i - 5] == (0x41, 4)
            and code[i - 4][0] == 0x10
            and code[i - 3 : i] == code[i - 8 : i - 5]
        ):
            offset = code[i - 7][1]
            effect = (
                zero(('direct', code[i - 4][1], 0), offset, 4)
                if 0 <= offset <= frame['size'] - 4 and offset % 4 == 0
                else None
            )
            if not effect:
                raise ValueError('Shared reference default requires a proven bounded zero fill')
            edits[i - 8] = (8, [(CONTEXT_VALUE, 'default')])
            frame_reads.update((i - 8, i - 3))
            effects.append(dict(kind='shared-default-return', offset=offset, source=effect))
        elif (
            i >= 3
            and code[i - 3] == (0x28, 2, 92)
            and code[i - 2][0] == 0x41
            and code[i - 1] == (0x6A,)
            and code[i - 2][1] >= 0
        ):
            edits[i - 2] = (2, [(0x28, 2, code[i - 2][1])])
        else:
            return code
    for i, row in enumerate(code):
        if row[0] == 0x20 and row[1] == code[at][1] and i != at and reaching(row) & definitions:
            raise ValueError('Terminal shared address has another consumer')
        if row == frame_get and i not in frame_reads:
            if not (
                i + 2 < len(code)
                and code[i + 1] == (0x41, 0)
                and code[i + 2][:2] == (0x36, 2)
                and code[i + 2][2] + 4 <= frame['size']
            ):
                raise ValueError('Shared default frame address escapes')
    out = []
    i = 0
    while i < len(code):
        n, rows = edits.get(i, (1, [code[i]]))
        out.extend(rows)
        i += n
    proof.extend(effects)
    return out


class OpenContext:
    def __init__(self, value, method, check_class, lookup_class, zero, signatures, default_value):
        self.value = value
        self.method = method
        self.check_class = check_class
        self.lookup_class = lookup_class
        self.zero = zero
        self.signatures = signatures
        self.default_value = default_value
        self.values = {}
        self.calls = {}
        self.proof = []

    def rewrite(self, code, frame, method_info):
        # Each strict / local-typing retry starts from the original source.
        self.values.clear()
        self.calls.clear()
        self.proof.clear()
        if self.default_value is not None and frame:
            self.values['default'] = self.default_value
            code = _return_load(code, frame, _definitions(code), self.zero, self.proof)
        reaching = _definitions(code)

        def header(i):
            if not (
                i + 4 <= len(code)
                and code[i] == (0x20, method_info)
                and code[i + 1] == (0x28, 2, 16)
                and code[i + 2][0] == 0x10
                and code[i + 3] == (0x28, 2, 96)
            ):
                return False
            if reaching(code[i]) != {-1}:
                raise ValueError('Shared MethodInfo is overwritten on this path')
            self.check_class(code[i + 2][1])
            return True

        def indexed(i):
            return (
                header(i)
                and i + 9 <= len(code)
                and code[i + 4][0] == 0x20
                and code[i + 5 : i + 9] == [(0x41, 2), (0x74,), (0x6A,), (0x28, 2, 0)]
            )

        out = []
        i = 0
        while i < len(code):
            if not header(i):
                out.append(code[i])
                i += 1
                continue
            j = i + 4
            if j + 1 < len(code) and code[j][0] == 0x41 and code[j + 1][0] == 0x10:
                idx = code[j][1]
                lookup = self.lookup_class(code[j + 1][1], code[i + 2][1])
                value, ev = self.value(idx, 'declaring-class')
                self.proof.append(dict(kind='shared-owner-class', lookup=lookup, **ev))
                i = j + 2
            elif (
                j + 2 < len(code)
                and code[j][:2] == (0x28, 2)
                and code[j][2] % 4 == 0
                and code[j + 1] == (0x28, 2, 4)
                and code[j + 2][0] == 0x21
            ):
                # The arguments precede a second read of the very same MethodInfo and its saved pointer.
                idx = code[j][2] // 4
                ptr = j + 2
                k = j + 3
                operands = []
                while k < len(code) and code[k][0] == 0x20 and not header(k):
                    operands.append(code[k])
                    k += 1
                if not header(k) or code[k + 4 : k + 6] != [code[j], (0x20, code[ptr][1])]:
                    raise ValueError('Shared method pointer and MethodInfo dispatch differ')
                call = k + 6
                if code[call : call + 2] == [(0x24, 3), (0x23, 3)]:
                    call += 2
                if call >= len(code) or code[call][0] != 0x11 or code[call][2] != 0:
                    raise ValueError('Shared method pointer and MethodInfo dispatch differ')
                if reaching(code[k + 5]) != {ptr} or any(
                    n != k + 5 and row[0] == 0x20 and row[1] == code[ptr][1] and ptr in reaching(row)
                    for n, row in enumerate(code)
                ):
                    raise ValueError('Shared method pointer escapes its single dispatch')
                target, ev = self.method(idx, static=True)
                from .wasm_value_abi import wasm_type
                parameters = target['parameters']
                result = target['result']
                signature = dict(params=[wasm_type(p) for p in parameters]+[0x7F],
                                 results=[] if result['storage'] == 'void' else [wasm_type(result)])
                if len(operands) != len(parameters) or self.signatures.get(code[call][1]) != signature:
                    raise ValueError('Unsupported shared static method call ABI')
                self.calls[idx] = target
                self.proof.append(
                    dict(
                        kind='shared-context-static-method',
                        classInitialization=self.check_class(code[i + 2][1]),
                        **ev,
                    )
                )
                out.extend(operands)
                out.append((CONTEXT_CALL, idx))
                i = call + 1
                continue
            elif j < len(code) and code[j][:2] == (0x28, 2) and code[j][2] % 4 == 0:
                idx = code[j][2] // 4
                value, ev = self.value(idx, 'type')
                self.proof.append(
                    dict(kind='shared-type-token', classInitialization=self.check_class(code[i + 2][1]), **ev)
                )
                i = j + 1
            elif indexed(i):
                # ptr = context[k]->virtualMethodPointer; obj, context[k], ptr;
                # call_indirect. A bounded set of reaching constants selects the
                # original method. Preserve the caller's single receiver evaluation.
                j = i + 9
                if (
                    j + 14 >= len(code)
                    or code[j] != (0x28, 2, 4)
                    or code[j + 1][0] != 0x21
                    or code[j + 2][0] != 0x20
                    or not indexed(j + 3)
                    or code[i + 4] != code[j + 7]
                    or code[j + 12] != (0x20, code[j + 1][1])
                    or code[j + 13][0] != 0x11
                    or code[j + 13][2] != 0
                    or code[j + 14][0] != 0x21
                ):
                    raise ValueError('Shared method pointer and MethodInfo dispatch differ')
                ptr = j + 1
                if reaching(code[j + 12]) != {ptr} or any(
                    n != j + 12 and row[0] == 0x20 and row[1] == code[ptr][1] and ptr in reaching(row)
                    for n, row in enumerate(code)
                ):
                    raise ValueError('Shared method pointer escapes its single dispatch')
                sources = reaching(code[i + 4])
                if (
                    sources != reaching(code[j + 7])
                    or not sources
                    or any(d <= 0 or code[d - 1][0] != 0x41 for d in sources)
                ):
                    raise ValueError('Shared method selector lacks definite constant values')
                choices = sorted({code[d - 1][1] for d in sources})
                sig = self.signatures.get(code[j + 13][1])
                if len(choices) > 2 or sig != dict(params=[0x7F, 0x7F], results=[0x7F]):
                    raise ValueError('Unsupported shared method selector or call ABI')
                for n, idx in enumerate(choices):
                    target, ev = self.method(idx)
                    self.calls[idx] = target
                    self.proof.append(
                        dict(
                            kind='shared-context-method',
                            classInitialization=self.check_class(code[i + 2][1]),
                            **ev,
                        )
                    )
                    if n == 0 and len(choices) == 2:
                        out.extend([code[i + 4], (0x41, idx), (0x46,), (0x04,)])
                    elif n:
                        out.append((0x05,))
                    # New instruction objects keep independent def/use identities.
                    out.extend([(0x20, code[j + 2][1]), (CONTEXT_CALL, idx), (0x21, code[j + 14][1])])
                if len(choices) == 2:
                    out.append((0x0B,))
                i = j + 15
                continue
            else:
                raise ValueError('Shared context access has an unsupported source shape')
            self.values[idx] = value
            out.append((CONTEXT_VALUE, idx))
        return out
