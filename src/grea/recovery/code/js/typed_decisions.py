"""Lower literal switch selection and closed literal-return methods in the active C# assembly."""
from bisect import bisect_right
from collections import Counter, defaultdict
import json
import os
from pathlib import Path
import re
import subprocess

from grea.host.provider_tools import node_executable
from grea.recovery.io import encoded, sha

NATIVE = 'Assets/Game/Scripts/Domain/Decisions/'
ASSEMBLY = 'Grea.Domain.Decisions'
NAMESPACE = 'global::Grea.Domain.Decisions.'
MODULES = 'Assets/Game/Scripts/SourcePackage/Generated/'
# Scan generated C# code lexically so nested functions, initializers and quoted JS text cannot steal a source owner.
MARKER = r'/\* source-function:(?P<marker>(?:function|method)@\d+) \*/\s*\(\(dynamic\)new \w+Function\(\d+, \(dynamic \w+, object\[\] \w+, \w+Function \w+\) => \{'
TOKEN = re.compile(MARKER + r'|"(?:\\.|[^"\\])*"|\'(?:\\.|[^\'\\])*\'|//[^\n]*|/\*[\s\S]*?\*/|[{}]')
BLOCK = re.compile(r'(?m)^(?P<pad> +)if \(\w+\.StrictEqual\((?P<value>__sourceSwitchValue\d+), .*?\n(?:^ +if \(\w+\.StrictEqual\((?P=value), .*?\n)*^ +goto (?P<default>__source(?:SwitchEnd|Case)\d+);')
CASE = re.compile(r'\s*if \(\w+\.StrictEqual\(__sourceSwitchValue\d+, \(object\)\((.*)\)\)\) goto (__sourceCase\d+);')
RETURN = re.compile(r'\n(?P<pad> +)return (?P<value>[^;\n]+);\n[ ]*return \w+\.Undefined;\n[ ]*\}, (?:true|false)\)\)')
PREDICATE = re.compile(
    r'\n(?:[ ]*dynamic __draftBinding_[^;\n]+;\n)* +return '
    r'(?P<expr>(?P<neg>!?)\w+\.StrictEqual\(\(object\)\((?P<left>[^;\n]+?)\), '
    r'\(object\)\((?P<right>[^;\n]+)\)\));\n[ ]*return \w+\.Undefined;\n[ ]*\}, (?:true|false)\)\)')
TRUTH = re.compile(r'\(!\w+\.Truth\(\(object\)\(([01])\)\)\)')
REPORT = 'Analysis/Code/native-decisions.json'


def cs_value(text):
    truth = TRUTH.fullmatch(text)
    if truth:
        return not int(truth[1])
    if text.startswith('"') or text in ('true', 'false') or re.fullmatch(r'-?\d+', text):
        try:
            return json.loads(text)
        except ValueError:
            return None
    return None


def cs_literal(value):
    return json.dumps(value, ensure_ascii=True)


def identifier(value):
    words = re.findall('[a-zA-Z0-9]+', value or '')
    name = ''.join(word[:1].upper() + word[1:] for word in words)
    return ('Value' + name if name[:1].isdigit() else name) or 'Value'


def signature(values):
    return tuple((type(v), v) for v in values)


def definitions(raw):
    parser = Path(__file__).parents[2] / 'sources/typed-decisions.cjs'
    env = {k:v for k,v in os.environ.items() if k not in ('NODE_OPTIONS','NODE_PATH')}
    proc = subprocess.run([node_executable(), parser], input=raw, capture_output=True, timeout=240, env=env)
    if proc.returncode:
        raise ValueError('Cannot analyze typed decisions: ' + proc.stderr.decode(errors='replace')[-1000:])
    return json.loads(proc.stdout)


def lower(writes, raw, source_path, report, regions):
    facts = definitions(raw)
    digest = sha(raw)
    marks = {r['methodId']:r['functionBytes']['start'] for r in report.get('functions', []) if r.get('functionBytes')}
    names = {r['functionBytes']['start']:r.get('sourceName') for r in report.get('functions', []) if r.get('functionBytes')}
    bounds = sorted((r['source_bytes']['start'], r['source_bytes']['end'], r['name'])
                    for r in regions if r.get('entryType') == 'module_candidate' and r.get('sourceFile') == source_path)
    starts = [r[0] for r in bounds]
    decisions = defaultdict(list)
    for row in facts['decisions']:
        decisions[row['owner'], signature(row['values'])].append(row)
    predicates = {row['owner']:row for row in facts['predicates']}
    bodies = {row['owner']:row for row in facts['bodies']}
    groups, records, unmatched = defaultdict(dict), [], Counter()
    used = {}
    number_type = 'NumericCaseValue'
    def location(row, offset, suffix):
        at = bisect_right(starts, offset) - 1
        domain = bounds[at][2] if at >= 0 and offset < bounds[at][1] else 'Package'
        cls = identifier(domain) + 'Decisions'
        original = names.get(row['owner'])
        if original == 'get' or not original or re.fullmatch(r'(?:Function|Method)\d+', original):
            original = row.get('name')
        name = identifier(original or row.get('selector') or 'Select') + suffix
        key = (cls, name)
        if key in used and used[key] != offset or name == cls:
            name += 'At' + str(offset)
        used[cls, name] = offset
        return cls, name

    for path in sorted(writes):
        if not path.startswith(MODULES) or not path.endswith('.cs'):
            continue
        text = writes[path].decode()
        if 'source-function:' not in text:
            continue
        blocks = list(BLOCK.finditer(text))
        block_index = 0
        scopes, edits = [], []
        owner = None
        for token in TOKEN.finditer(text):
            while block_index < len(blocks) and blocks[block_index].start() <= token.start():
                block = blocks[block_index]
                block_index += 1
                prior = text.rfind('\n', 0, block.start() - 1) + 1
                if f"object {block['value']} =" not in text[prior:block.start()]:
                    continue
                cases = [CASE.fullmatch(line) for line in block[0].splitlines()[:-1]]
                if not cases or any(c is None for c in cases):
                    continue
                values = [cs_value(c[1]) for c in cases]
                if None in values:
                    continue
                matches = decisions.get((owner, signature(values)), [])
                if len(matches) != 1:
                    unmatched['switch_without_unique_source_match'] += 1
                    continue
                row = matches[0]
                is_step = row.get('selector') == 'label' and type(values[0]) is int
                cls, name = (None, None) if is_step else location(row, row['start'], 'Case')
                typ = {int:'double?',str:'string',bool:'bool?'}[type(values[0])]
                labels = [c[2] for c in cases]
                arg = block['value'] + ' as ' + typ if typ != 'double?' else NAMESPACE + number_type + '.Read(' + block['value'] + ')'
                selection = arg if is_step else f'{NAMESPACE}{cls}.{name}({arg})'
                lines = [f"{block['pad']}switch ({selection})", block['pad'] + '{']
                lines.extend(f"{block['pad']}    case {cs_literal(values[i]) if is_step else i}: goto {label};" for i,label in enumerate(labels))
                lines.extend([f"{block['pad']}    default: goto {block['default']};", block['pad'] + '}'])
                edits.append((block.start(),block.end(),'\n'.join(lines)))
                if not is_step:
                    groups[cls][name] = ('switch',typ,values)
                records.append(dict(kind='state_machine_switch' if is_step else 'switch',sourceOffset=row['start'],owner=owner,caller=path,
                                    type=cls,method=name,removedStrictEqual=len(cases),argument=typ))
            if token['marker']:
                scopes.append(owner)
                marker = token['marker']
                owner = marks.get(marker, int(marker.split('@')[1]) if marker.startswith('function@') else None)
                rule = predicates.get(owner)
                match = PREDICATE.match(text, token.end()) if rule else None
                if match:
                    side = rule['side']
                    observed = cs_value(match[side])
                    other = match['right' if side == 'left' else 'left']
                    if (signature([observed]) == signature([rule['value']])
                            and bool(match['neg']) == (rule['op'] == '!==')):
                        typ = {int:'double?',str:'string',bool:'bool?'}[type(observed)]
                        cls, name = location(rule, owner, 'Matches')
                        arg = f'(object)({other})'
                        arg = NAMESPACE + number_type + '.Read(' + arg + ')' if typ == 'double?' else arg + ' as ' + typ
                        groups[cls][name] = ('predicate',typ,(observed,rule['op']))
                        edits.append((match.start('expr'),match.end('expr'),f'{NAMESPACE}{cls}.{name}({arg})'))
                        records.append(dict(kind='predicate',sourceOffset=owner,owner=owner,caller=path,
                                            type=cls,method=name,removedStrictEqual=1,argument=typ))
                row = bodies.get(owner)
                body = RETURN.match(text, token.end()) if row else None
                if body and signature([cs_value(body['value'])]) == signature([row['value']]):
                    value = row['value']
                    # Preserve the exact boxed CLR representation used by the source adapter.
                    typ = {bool:'bool',str:'string',int:'int'}[type(value)]
                    if typ == 'int' and not -2147483648 <= value <= 2147483647:
                        continue
                    cls, name = location(row,owner,'')
                    groups[cls][name] = ('return',typ,value)
                    edits.append((body.start('value'),body.end('value'),f'{NAMESPACE}{cls}.{name}()'))
                    records.append(dict(kind='constant_return',sourceOffset=owner,owner=owner,caller=path,type=cls,method=name))
            elif token[0] == '{':
                scopes.append(owner)
            elif token[0] == '}':
                if not scopes:
                    raise ValueError('Generated C# block nesting differs: ' + path)
                owner = scopes.pop()
        if scopes:
            raise ValueError('Generated C# block nesting differs: ' + path)
        if edits:
            parts, cursor = [], 0
            for begin,end,replacement in sorted(edits):
                if begin < cursor:
                    raise ValueError('Overlapping typed decision rewrites')
                parts.extend([text[cursor:begin], replacement])
                cursor = end
            writes[path] = (''.join(parts) + text[cursor:]).encode()

    if records:
        writes[NATIVE + ASSEMBLY + '.asmdef'] = encoded(dict(name=ASSEMBLY, noEngineReferences=True))
        asm = MODULES.removesuffix('Generated/') + 'GreaRecovery.SourcePackage.asmdef'
        spec = json.loads(writes[asm])
        spec['references'] = list(dict.fromkeys([*spec.get('references', []), ASSEMBLY]))
        writes[asm] = encoded(spec)
        for cls, methods in groups.items():
            lines = ['namespace Grea.Domain.Decisions', '{', '    public static class ' + cls, '    {']
            for name,(kind,typ,value) in sorted(methods.items()):
                if kind == 'return':
                    lines.append(f'        public static {typ} {name}() => {cs_literal(value)};')
                elif kind == 'predicate':
                    literal, operator = value
                    comparison = '==' if operator == '===' else '!='
                    lines.append(f'        public static bool {name}({typ} value) => value {comparison} {cs_literal(literal)};')
                else:
                    lines.extend([f'        public static int {name}({typ} value)', '        {', '            switch (value)', '            {'])
                    lines.extend(f'                case {cs_literal(v)}: return {i};' for i,v in enumerate(value))
                    lines.extend(['                default: return -1;', '            }', '        }'])
            writes[NATIVE + cls + '.cs'] = ('\n'.join([*lines,'    }','}', ''])).encode()
        if any(row.get('argument') == 'double?' for row in records):
            writes[NATIVE + number_type + '.cs'] = b'''namespace Grea.Domain.Decisions
{
    public static class NumericCaseValue
    {
        public static double? Read(object value)
        {
            if (value is sbyte || value is byte || value is short || value is ushort ||
                value is int || value is uint || value is long || value is ulong ||
                value is float || value is double || value is decimal)
                return System.Convert.ToDouble(value);
            return null;
        }
    }
}
'''
    result = dict(sourcePath=source_path,sourceSha256=digest,callSites=records,skipped=dict(unmatched),
                  sourceSwitchCandidates=len(facts['decisions']),sourceReturnCandidates=len(bodies),sourcePredicateCandidates=len(predicates),
                  nativeTypes=len(groups), nativeMethods=sum(len(ms) for ms in groups.values()))
    writes[REPORT] = encoded(result)
    return result
