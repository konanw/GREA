"""Lift straight record codecs from exact WASM and source-bound buffer calls.

The finite verifier accepts only calls, result locals and structured forward
control flow. It checks every possible first nonzero result; input-dependent
branches, loops, extra arithmetic/memory writes and unknown calls are rejected.
No WASM or game code is executed.
"""
from dataclasses import dataclass

from grea.recovery.code.wasm.wasm_code_sources import _u32
from grea.recovery.code.wasm.wasm_code_semantics import _sleb


@dataclass(frozen=True)
class BufferCall:
    kind: str
    index: int
    type_index: int
    direction: str
    field_type: str
    method: str
    limit: bool = False


# Exact source field loads: alignment, width and signedness all matter.
LOADS = {'byte': (0x2d, 0), 'short': (0x2e, 1), 'ushort': (0x2f, 1),
         'int': (0x28, 2), 'uint': (0x28, 2), 'string': (0x28, 2),
         'long': (0x29, 3), 'ulong': (0x29, 3), 'float': (0x2a, 2)}


def decode(body):
    if len(body) > 65536:
        raise ValueError('Record body exceeds budget')
    count, pos = _u32(body, 0, len(body))
    if count:
        raise ValueError('Extra record locals require separate recovery')
    code = []; depth = 1
    while pos < len(body):
        op, pos = body[pos], pos + 1
        args = []
        if op == 0x41:
            value, pos = _sleb(body, pos, 5); args.append(value)
            if not -(2**31) <= value < 2**31:
                raise ValueError('Invalid i32 record constant')
        elif op in (0x10, 0x20, 0x21, 0x22, 0x0c, 0x0d):
            value, pos = _u32(body, pos, len(body)); args.append(value)
        elif op in (0x11, 0x28, 0x29, 0x2a, 0x2d, 0x2e, 0x2f):
            for _ in range(2):
                value, pos = _u32(body, pos, len(body)); args.append(value)
        elif op in (0x02, 0x04):
            if pos >= len(body) or body[pos] != 0x40:
                raise ValueError('Only void structured blocks supported')
            pos += 1
        elif op not in (0x01, 0x05, 0x0b, 0x0f, 0x45, 0x6a):
            raise ValueError('Unsupported record instruction')
        if op in (0x02,0x04):
            depth += 1
        elif op == 0x0b:
            depth -= 1
            if depth == 0 and pos != len(body):
                raise ValueError('Trailing bytes after function end')
        if op != 0x01:
            code.append((op, *args))
        if len(code) > 8192:
            raise ValueError('Record instruction count exceeds budget')
    if depth != 0:
        raise ValueError('Missing function end')
    return code


def _call_tokens(binding):
    if binding.kind == 'direct':
        return [(0x10, binding.index)]
    if binding.kind == 'indirect':
        return [(0x41, binding.index), (0x11, binding.type_index, 0)]
    raise ValueError('Unknown buffer call kind')


def collapse_calls(code, fields, calls, direction):
    """Replace complete typed field-to-buffer calls; keep original field order."""
    result, operations, pos = [], [], 0
    while pos < len(code):
        candidates = []
        if code[pos:pos+2] == [(0x20, 1), (0x20, 0)]:
            for offset, (kind, name) in fields.items():
                if kind not in LOADS:
                    continue
                access = ([(0x41, offset), (0x6a,)] if direction == 'read'
                          else [(*LOADS[kind], offset)])
                prefix = [(0x20, 1), (0x20, 0)] + access
                if code[pos:pos+len(prefix)] != prefix:
                    continue
                for binding in calls:
                    if binding.direction != direction or binding.field_type != kind:
                        continue
                    at = pos + len(prefix); limit = None
                    if binding.limit:
                        if at >= len(code) or code[at][0] != 0x41:
                            continue
                        limit = code[at][1]; at += 1
                    tail = [(0x41, 0)] + _call_tokens(binding)  # IL2CPP MethodInfo=null
                    if code[at:at+len(tail)] == tail:
                        candidates.append((at+len(tail), dict(field=name,fieldType=kind,
                            offset=offset,method=binding.method,limit=limit,direction=direction)))
        if candidates:
            # Shared signed/unsigned helper bodies must still resolve one exact field type.
            unique = {(end, tuple(row.items())) for end,row in candidates}
            if len(unique) != 1:
                raise ValueError('Ambiguous buffer operation')
            pos, row = candidates[0]
            result.append(('operation', len(operations))); operations.append(row)
            if len(operations) > 256:
                raise ValueError('Record field operation count exceeds budget')
        else:
            result.append(code[pos]); pos += 1
    return result, operations


def structured(code):
    def sequence(pos, depth):
        if depth > 32:
            raise ValueError('Record control nesting exceeds budget')
        result = []
        while pos < len(code):
            item = code[pos]; pos += 1
            if item[0] in (0x05, 0x0b):
                return result, pos, item[0]
            if item[0] in (0x02, 0x04):
                yes, pos, end = sequence(pos, depth+1)
                no = []
                if end == 0x05:
                    if item[0] != 0x04:
                        raise ValueError('Else outside if')
                    no, pos, end = sequence(pos, depth+1)
                if end != 0x0b:
                    raise ValueError('Missing structured end')
                result.append((item[0], yes, no))
            elif item[0] in ('operation',0x20,0x21,0x22,0x41,0x45,0x0c,0x0d,0x0f):
                result.append(item)
            else:
                raise ValueError('Unmapped call, memory access or arithmetic')
        raise ValueError('Missing function end')
    tree, pos, end = sequence(0, 0)
    if pos != len(code) or end != 0x0b:
        raise ValueError('Trailing or malformed record instructions')
    return tree


class _Branch(Exception):
    def __init__(self, depth):
        self.depth = depth


class _Return(Exception):
    pass


def verify_short_circuit(tree, count):
    """All result values partition into zero/nonzero under this restricted IR.

    A symbolic result identity is kept on nonzero paths: returning an unrelated
    constant, boolean or another field's error is not accepted as propagation.
    """
    for failing in range(-1, count):
        stack, locals_, trace = [], {}, []
        def pop():
            if not stack:
                raise ValueError('Record stack underflow')
            return stack.pop()
        def truth(value):
            return value != 0
        def execute(nodes):
            for op, *args in nodes:
                if op == 'operation':
                    index = args[0]; trace.append(index)
                    stack.append(('error',index) if index == failing else 0)
                elif op == 0x41:
                    stack.append(args[0])
                elif op == 0x20:
                    if args[0] not in locals_:
                        raise ValueError('Input-dependent codec control flow')
                    stack.append(locals_[args[0]])
                elif op in (0x21,0x22):
                    value = pop(); locals_[args[0]] = value
                    if op == 0x22:
                        stack.append(value)
                elif op == 0x45:
                    stack.append(int(not truth(pop())))
                elif op in (0x02,0x04):
                    branch = args[0] if op == 0x02 or truth(pop()) else args[1]
                    try:
                        execute(branch)
                    except _Branch as jump:
                        if jump.depth:
                            raise _Branch(jump.depth-1)
                elif op == 0x0c or op == 0x0d and truth(pop()):
                    if args[0] > 32:
                        raise ValueError('Branch depth exceeds budget')
                    raise _Branch(args[0])
                elif op == 0x0f:
                    raise _Return()
        try:
            execute(tree)
        except _Return:
            pass
        except _Branch as jump:
            # WASM permits br to the outer function label; only depth 0 here.
            if jump.depth:
                raise ValueError('Branch escapes function nesting')
        expected = list(range(count if failing < 0 else failing+1))
        value = 0 if failing < 0 else ('error',failing)
        if trace != expected or stack != [value]:
            raise ValueError('Codec does not propagate the first error exactly')


def lift(body, fields, calls, direction, *, error_type, buffer_name, local_name="greaResult"):
    code = decode(body)
    if any(op[0] in (0x20,0x21,0x22) and op[1] >= 5 for op in code):
        raise ValueError('Record local index outside five-parameter codec ABI')
    if len(code) in (2,3) and code[0][0] == 0x41 and code[1:] in ([(0x0b,)],[(0x0f,),(0x0b,)]):
        return dict(kind='constant',constant=code[0][1],operations=[],source=f'return ({error_type}){code[0][1]};')
    if any(op[0] in (0x21,0x22) and op[1] in (0,1) for op in code):
        raise ValueError('Record receiver or buffer parameter was reassigned')
    code, operations = collapse_calls(code, fields, calls, direction)
    if not operations:
        raise ValueError('No recognized record operations')
    verify_short_circuit(structured(code), len(operations))
    lines = [error_type+' '+local_name+';']
    for row in operations:
        arg = ('out ' if direction == 'read' else '')+'this.@'+row['field']
        if row['limit'] is not None:
            arg += ', '+str(row['limit'])
        lines += [f"{local_name} = {buffer_name}.{row['method']}({arg});",
                  f'if ((int){local_name} != 0) return {local_name};']
    lines += ['return '+local_name+';']
    return dict(kind='field-codec',operations=operations,source='\n'.join(lines))
