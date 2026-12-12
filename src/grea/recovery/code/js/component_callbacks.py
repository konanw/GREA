"""Compile closed component callback bodies, keeping late-bound member access at the receiver boundary."""

from bisect import bisect_right
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import re
import subprocess

from grea.host.provider_tools import node_executable
from grea.recovery.io import encoded, sha
from .typed_decisions import MODULES, TOKEN, cs_literal, identifier

REPORT = 'Analysis/Code/component-callbacks.json'
CALLBACKS = 'Assets/Game/Scripts/Gameplay/Callbacks/'
BRIDGES = 'Assets/Game/Scripts/SourcePackage/Callbacks/'
ASSEMBLY = 'Grea.Gameplay.Callbacks'
NS = 'Grea.Gameplay.Callbacks'
BRIDGE_NS = 'Grea.Runtime.Callbacks'
HEADER = re.compile(
    r'\(\(dynamic\)new (\w+Function)\((\d+), \(dynamic (\w+), object\[\] (\w+), \w+Function \w+\) => \{$'
)
TAIL = re.compile(r', (true|false)\)\)')


def facts(raw):
    script = Path(__file__).parents[2] / 'sources/component-callbacks.cjs'
    proc = subprocess.run(
        [node_executable(), script],
        input=raw,
        capture_output=True,
        timeout=240,
        env={k: v for k, v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')},
    )
    if proc.returncode:
        raise ValueError('Component callback analysis failed: ' + proc.stderr.decode(errors='replace')[-1000:])
    return json.loads(proc.stdout)


def typ(value):
    return {str: 'string', bool: 'bool', int: 'int'}[type(value)]


def unique(name, identity, used):
    if name in used and used[name] != identity:
        name += 'At' + sha(str(identity).encode())[:12]
    used[name] = identity
    return name


class CallbackGroup:
    def __init__(self, name):
        self.name = name
        self.members = {}
        self.calls = {}
        self.methods = []
        self.names = {}

    def member(self, op, key, types=()):
        symbol = unique(
            {'read': 'IsTruthy', 'call': 'Call', 'write': 'Set'}[op] + identifier(key), (op, key), self.members
        )
        self.calls[symbol, tuple(types)] = (op, key)
        return symbol

    def condition(self, rule):
        op = rule['op']
        if op == 'read':
            return 'self.' + self.member('read', rule['key']) + '()'
        if op == 'not':
            return '!(' + self.condition(rule['value']) + ')'
        return '(' + self.condition(rule['left']) + ' ' + op + ' ' + self.condition(rule['right']) + ')'

    def statements(self, rows, pad):
        lines = []
        for row in rows:
            op = row['op']
            if op == 'if':
                lines += [pad + 'if (' + self.condition(row['cond']) + ')', pad + '{']
                lines += self.statements(row['body'], pad + '    ') + [pad + '}']
                if row['otherwise']:
                    lines += (
                        [pad + 'else', pad + '{'] + self.statements(row['otherwise'], pad + '    ') + [pad + '}']
                    )
            elif op in ('return', 'exit'):
                lines.append(pad + ('return ' + cs_literal(row['value']) if op == 'return' else 'return') + ';')
            else:
                values = [row['value']] if op == 'write' else row['args']
                member = self.member(op, row['key'], [typ(v) for v in values])
                lines.append(pad + 'self.' + member + '(' + ', '.join(map(cs_literal, values)) + ');')
        return lines

    def method(self, row):
        name = unique(
            identifier(row['name'] or row['role'])
            + ('Method' if identifier(row['name']) == self.name + 'Callbacks' else ''),
            row['start'],
            self.names,
        )
        statements = self.statements(row['body'], '            ')
        uses_receiver = any(op['op'] in ('call', 'if', 'write') for op in row['body'])
        ret = typ(row['body'][0]['value']) if row['body'] and row['body'][0]['op'] == 'return' else 'void'
        params = f'<T>(T self) where T : I{self.name}Actions' if uses_receiver else '()'
        self.methods.extend([f'        public static {ret} {name}{params}', '        {', *statements, '        }'])
        return name, ret, uses_receiver

    def emit(self, writes, host):
        lines, bridge = [], []
        for (symbol, types), (op, key) in sorted(self.calls.items()):
            args = [f'value{i + 1}' for i in range(len(types))]
            signature = (
                ('bool' if op == 'read' else 'void')
                + ' '
                + symbol
                + '('
                + ', '.join(t + ' ' + a for t, a in zip(types, args))
                + ')'
            )
            lines.append('        ' + signature + ';')
            key = cs_literal(key)
            if op == 'call':
                expression = (
                    'V.InvokeMember(receiver, '
                    + key
                    + ', '
                    + ('new object[] { ' + ', '.join(args) + ' }' if args else 'System.Array.Empty<object>()')
                    + ')'
                )
            elif op == 'read':
                expression = 'V.Truth((object)V.ReadProperty(receiver, ' + key + '))'
            else:
                expression = 'V.WriteProperty(receiver, ' + key + ', value1)'
            bridge.append('        public ' + signature + ' => ' + expression + ';')
        body = [f'namespace {NS}', '{']
        if lines:
            body += [f'    public interface I{self.name}Actions', '    {', *lines, '    }', '']
            source = [
                f'using V = {host["namespace"]}.{host["valueAdapter"]};',
                f'namespace {BRIDGE_NS}',
                '{',
                f'    internal readonly struct {self.name}Actions : global::{NS}.I{self.name}Actions',
                '    {',
                '        readonly object receiver;',
                f'        internal {self.name}Actions(object receiver) => this.receiver = receiver;',
                *bridge,
                '    }',
                '}',
            ]
            writes[BRIDGES + self.name + 'Actions.cs'] = ('\n'.join(source) + '\n').encode()
        body += [f'    public static class {self.name}Callbacks', '    {', *self.methods, '    }', '}']
        writes[CALLBACKS + self.name + 'Callbacks.cs'] = ('\n'.join(body) + '\n').encode()


def registration_ranges(registrations):
    stacks, intervals = defaultdict(list), []
    for reg in registrations:
        stack = stacks[reg['owner']]
        if reg['op'] == 'push':
            stack.append(reg)
        elif stack:
            begin = stack.pop()
            if not stack and isinstance(begin.get('name'), str):
                intervals.append((begin['start'], reg['start'], begin['name']))
    return sorted(intervals)


def callback_edits(text, marks, rows, ranges, starts, groups, path):
    stack, edits = [], []
    for token in TOKEN.finditer(text):
        if token['marker']:
            marker = token['marker']
            offset = marks.get(marker, int(marker.split('@')[1]) if marker.startswith('function@') else None)
            row = rows.get(offset)
            stack.append((token, row) if row is not None and row['body'] is not None else None)
        elif token[0] == '{':
            stack.append(None)
        elif token[0] == '}':
            active = stack.pop()
            if not active:
                continue
            opener, row = active
            head = HEADER.search(opener[0])
            tail = TAIL.match(text, token.end())
            if head is None or tail is None:
                continue
            # A function can be emitted at multiple injection sites. Reuse its symbol and keep every caller.
            method = row.get('method')
            if method is None:
                i = bisect_right(starts, row['start']) - 1
                script = ranges[i][2] if i >= 0 and row['end'] <= ranges[i][1] else 'Package'
                group = groups.setdefault(identifier(script), CallbackGroup(identifier(script)))
                method, ret, receiver = group.method(row)
                row.update(module=group.name, method=method, returns=ret, usesReceiver=receiver, callers=[])
            row['callers'].append(path)
            name = row['module']
            args = f'new global::{BRIDGE_NS}.{name}Actions(receiver)' if row['usesReceiver'] else ''
            call = f'global::{NS}.{name}Callbacks.{method}({args})'
            callback = f'{{ {call}; return {head[1][:-8]}.Undefined; }}' if row['returns'] == 'void' else call
            replacement = (
                f'((dynamic){head[1]}.FromNative({head[2]}, (receiver, arguments) => {callback}, {tail[1]}))'
            )
            edits.append((opener.start() + head.start(), tail.end(), replacement))
    if stack:
        raise ValueError('Unbalanced generated callback body: ' + path)
    return edits


def lower(writes, raw, host, report, previous, *, placement=None, emit_operations=False, converted=frozenset()):
    parsed = facts(raw)
    prior = {r['owner'] for r in previous['callSites']}
    # Functions the method conversion moved onto their class's component keep only a forward; none is lowered here.
    rows = {r['start']: r for r in parsed['rows'] if r['start'] not in prior and r['start'] not in converted}
    moved = [r for r in parsed['rows'] if r['start'] not in prior and r['start'] in converted]
    marks = {
        r['methodId']: r['functionBytes']['start'] for r in report.get('functions', []) if r.get('functionBytes')
    }
    ranges = registration_ranges(parsed['registrations'])
    starts = [r[0] for r in ranges]
    groups = {}
    for path in sorted(writes):
        if path.startswith(MODULES) and path.endswith('.cs'):
            text = writes[path].decode()
            if 'source-function:' not in text:
                continue
            edits = callback_edits(text, marks, rows, ranges, starts, groups, path)
            if edits:
                pieces, cursor = [], 0
                for start, end, value in sorted(edits):
                    if cursor > start:
                        raise ValueError('Overlapping compiled callback edits: ' + path)
                    pieces.extend([text[cursor:start], value])
                    cursor = end
                writes[path] = (''.join(pieces) + text[cursor:]).encode()
    if groups:
        writes[CALLBACKS + ASSEMBLY + '.asmdef'] = encoded(dict(name=ASSEMBLY, noEngineReferences=True))
        asm = MODULES.removesuffix('Generated/') + 'GreaRecovery.SourcePackage.asmdef'
        spec = json.loads(writes[asm])
        spec['references'] = list(dict.fromkeys([*spec.get('references', []), ASSEMBLY]))
        writes[asm] = encoded(spec)
        for group in groups.values():
            group.emit(writes, host)
    from .script_registration import bind

    from . import operation_flows
    operation_flows.lower(writes, rows, report, ranges, host, placement, emit=emit_operations)
    registration = bind(writes, host, parsed['registrations'])
    for r in rows.values():
        body = r.pop('body')
        flow = r.pop('flow', None)
        if 'operationMethod' in r:
            # Delegate skeleton in the SourcePackage: the host still supplies every member operation.
            r['status'] = 'delegate_skeleton_emitted'
            continue
        if 'operationPreview' in r:
            r['status'] = 'delegate_skeleton_withheld'
            continue
        if flow and 'flowGap' not in r:
            r['flowGap'] = 'missing_emitted_caller'
        r['status'] = (
            'typed_body_emitted'
            if 'method' in r
            else ('missing_emitted_body' if body is not None else 'requires_contract')
        )
    result = dict(
        sourceSha256=sha(raw),
        sourceFunctions=len(parsed['rows']),
        previouslyTouched=len(prior),
        classified=len(rows),
        patterns=Counter(r['pattern'] for r in rows.values()),
        status=Counter(r['status'] for r in rows.values()),
        functions=[*rows.values(), *({k: v for k, v in r.items() if k not in ('body', 'flow')} | {'status': 'converted_to_component'}
                                     for r in moved)],
        registration=registration,
    )
    writes[REPORT] = encoded(result)
    return {k: v for k, v in result.items() if k not in ('functions', 'registration')} | {
        'registrationCalls': len(registration['calls'])
    }
