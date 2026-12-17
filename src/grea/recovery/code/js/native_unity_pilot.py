"""Measure how much of a Creator 3.x package lowers directly to native, compiling Unity C#.

``run`` lowers a selection of modules with ``native_unity_lowering`` and compiles the result against the
Unity editor's engine assemblies and the project's UGUI/TMP assemblies with the local Roslyn compiler. A
method that the rules lowered but whose body does not compile is downgraded to ``agent`` with the compiler
message, and the class is compiled again until the whole selection builds. The report counts methods by
status, first hole kind and source bytes, separately for the selection and (rules only, no compile) for every
class of the package, which is an estimate rather than a measurement.

The source JavaScript is evidence only: it is parsed, never shipped, and runs only in ``oracle`` checks.
"""
import collections
import json
import re
import subprocess
from pathlib import Path

from . import native_config_records as config_records
from .native_unity_classes import ClassIndex, scan
from .native_unity_lowering import ClassLowering, ENGINE_TYPES, lower_class

USINGS = ('System', 'System.Collections.Generic', 'System.Linq', 'UnityEngine', 'UnityEngine.UI', 'TMPro', 'Grea.Native')
SUPPORT = ('NativeGameSupport.cs', 'NativeGameValues.cs', 'NativeProgressBar.cs')
ERROR = re.compile(r'^(?P<file>.+?)\((?P<line>\d+),(?P<col>\d+)\): error (?P<code>CS\d+): (?P<message>.*)$')


def pascal(text):
    return ''.join(part[:1].upper() + part[1:] for part in re.split(r'[^A-Za-z0-9]+', text) if part)


def config_sheets(mapping, project_root):
    """(table, sheet) -> typed sheet for every exported JSON configuration table."""
    sheets = {}
    for pack in mapping.get('packs', []):
        for table in pack.get('tables', []):
            path = Path(project_root) / table['path']
            if not path.is_file():
                continue
            data = json.loads(path.read_text(encoding='utf-8'))
            if not isinstance(data, dict):
                continue
            nested = data and all(isinstance(v, dict) and v and all(isinstance(r, dict) for r in v.values()) for v in data.values())
            groups = data.items() if nested else [('', data)]
            for sheet, rows in groups:
                # A sheet whose rows are themselves keyed rows is grouped: type the inner rows.
                grouped = rows and all(isinstance(r, dict) and r and all(isinstance(v, dict) for v in r.values()) for r in rows.values())
                inner = {f'{g}/{k}': v for g, r in rows.items() for k, v in r.items()} if grouped else rows
                typed = config_records.type_sheet(inner, pascal(table['key']) + (('Sheet' + pascal(sheet)) if sheet else '') + 'Row')
                typed.update(source=table['key'], sheet=sheet or '-', path=table['path'], grouped=bool(grouped))
                sheets[(table['key'], str(sheet))] = typed
    return sheets


def name_config_rows(index, sheets, modules):
    """Name a sheet's row class after the accessor that reads it (``get shopConfig`` -> ``ShopConfigRow``)."""
    def visit(node, fn):
        if isinstance(node, dict):
            fn(node)
            for value in node.values():
                visit(value, fn)
        elif isinstance(node, list):
            for value in node:
                visit(value, fn)
    names = collections.defaultdict(set)
    for module in modules:
        for cls in module['classes']:
            for method in cls['methods']:
                if method['kind'] != 'get':
                    continue
                def found(node):
                    if (node.get('type') == 'CallExpression' and node['callee'].get('type') == 'MemberExpression'
                            and node['callee']['property'].get('name') == 'getConfig' and len(node['arguments']) == 2
                            and all(a['type'] == 'Literal' for a in node['arguments'])):
                        names[(node['arguments'][0]['value'], str(node['arguments'][1]['value']))].add(method['name'])
                visit(method['body'], found)
    used = set()
    for key, accessors in names.items():
        if key in sheets and len(accessors) == 1:
            name = pascal(next(iter(accessors))) + 'Row'
            if name not in used:
                sheets[key]['className'] = name
                used.add(name)


def prefab_field_types(ir, index, script):
    """Field -> C# type proven by serialized references of every instance of ``script``; conflicts drop out."""
    cache = ir.setdefault('__fieldEvidenceCache', {})
    if not cache:
        cache['components'] = {c['sourceId']: c for c in ir['components']}
        cache['nodes'] = {n['sourceId'] for n in ir['nodes']}
        cache['byType'] = collections.defaultdict(list)
        for c in ir['components']:
            cache['byType'][c['type']].append(c)
    components, nodes = cache['components'], cache['nodes']
    classes = index.script_classes()
    seen = collections.defaultdict(set)
    for c in cache['byType'].get(script, []):
        namespace = c['sourceId'].split('#', 1)[0]
        for key, value in (c.get('sourceData') or {}).items():
            if not isinstance(value, dict) or set(value) != {'__id__'}:
                continue
            target = namespace + '#' + str(value['__id__'])
            if target in nodes:
                seen[key].add('GameObject')
            elif target in components:
                typ = components[target]['type']
                if typ.startswith('cc.'):
                    seen[key].add(ENGINE_TYPES.get(typ[3:]))
                elif typ in classes:
                    seen[key].add(index.type_name(classes[typ][1]))
    return {k: v.pop() for k, v in seen.items() if len(v) == 1 and None not in v}


def compile_csharp(files, references, toolchain, out_dir):
    """Compile ``files`` into a library; returns (ok, [errors])."""
    out_dir.mkdir(parents=True, exist_ok=True)
    args = [toolchain['dotnet'], toolchain['compiler'], '-nologo', '-target:library', '-nostdlib+', '-noconfig',
            '-langversion:9.0', '-nullable:disable', '-warn:0', f'-out:{out_dir / "NativePilot.dll"}']
    args += [f'-r:{r}' for r in references]
    args += [str(f) for f in files]
    run = subprocess.run(args, capture_output=True, text=True, timeout=600)
    errors = []
    for line in (run.stdout + run.stderr).splitlines():
        match = ERROR.match(line.strip())
        if match:
            errors.append(dict(file=match['file'], line=int(match['line']), code=match['code'], message=match['message']))
    return run.returncode == 0, errors


def unity_references(editor_contents, assemblies):
    scripting = Path(editor_contents) / 'Resources/Scripting'
    # The netfx facade forwards mscorlib types for editor and UGUI/TMP
    # assemblies that the Editor compiled against the .NET Framework profile.
    refs = [scripting / 'NetStandard/ref/2.1.0/netstandard.dll', scripting / 'NetStandard/compat/2.1.0/shims/netfx/mscorlib.dll']
    refs += sorted((scripting / 'Managed/UnityEngine').glob('UnityEngine*.dll'))
    refs += [Path(a) for a in assemblies]
    return [str(r) for r in refs if r.is_file()]


def lower_selection(index, modules, selection, ir, sheets, downgraded):
    """Lower the selected modules' classes; returns (files, records, spans, lowerings)."""
    from importlib.resources import files as package_files
    type_names = {}
    outputs, records, lowerings = {}, [], []
    classes = index.script_classes()
    by_uuid = {module.get('uuid'): module for module in modules}
    for module in selection:
        for cls in module['classes']:
            evidence = prefab_field_types(ir, index, module['uuid']) if module.get('uuid') in classes else {}
            owner = ClassLowering(index, module, cls, field_evidence=evidence, configs=sheets, type_names=type_names)
            text, rows = lower_class(owner, downgraded.get(owner.name, {}))
            header = [f'// Generated by GREA native-unity lowering from source module {module["moduleName"]}.'] + \
                     [f'using {u};' for u in USINGS] + ['', 'namespace Grea.Game.Native', '{']
            offset = len(header)
            for row in rows:
                row['class'] = owner.name
                row['module'] = module['moduleName']
                row['file'] = owner.name + '.cs'
                row['lines'] = [row['lines'][0] + offset + 1, row['lines'][1] + offset + 1]
            outputs[owner.name + '.cs'] = '\n'.join(header + text.splitlines() + ['}', ''])
            records += rows
            lowerings.append(owner)
    used = {key: sheet for owner in lowerings for key, sheet in owner.config_rows.items()}
    record_text = ['using System.Collections.Generic;', '', 'namespace Grea.Game.Native', '{']
    record_text += [config_records.emit(sheet, 'Grea.Game.Native') for sheet in used.values()]
    record_text += ['}', '']
    outputs['ConfigRows.cs'] = '\n'.join(record_text)
    for name in SUPPORT:
        outputs[name] = package_files('grea.recovery.targets').joinpath(name).read_text(encoding='utf-8')
    return outputs, records, lowerings, used


def placeholder_types(outputs, records, lowerings, index):
    """Declarations of what the selection uses from modules outside it, so the compile isolates the bodies.

    These are boundary contracts: types, inherited members and called functions whose real definitions come
    from lowering those other modules. They are listed in the report and carry no behavior.
    """
    text = '\n'.join(outputs.values())
    named = set(re.findall(r'\b(?:class|struct) (\w+)', text))
    defined = {o.name for o in lowerings}
    classes = collections.defaultdict(lambda: dict(base=None, fields={}, methods={}, statics={}, virtuals={}))
    def simple(t):
        return t and t[0].isupper() and t not in ENGINE_UNITY and '<' not in t and t not in defined
    for owner in lowerings:
        for t in list(owner.fields.values()) + [owner.base_type]:
            if simple(t) and t not in named:
                classes[t]
        if owner.base_type and owner.base_type not in defined and owner.base_type not in ENGINE_UNITY:
            base = classes[owner.base_type]
            for name, t in owner.inherited.items():
                base['fields'][name] = t
            for name, (_, params, returns) in owner.inherited_methods.items():
                base['methods'][name] = (params, returns)
            base.setdefault('virtuals', {})
            for row in records:
                if row['class'] == owner.name and row['name'] in owner.overridden:
                    kind = row['kind']
                    t = row['returns'] if kind != 'set' else (row['params'][0][1] if row['params'] else None)
                    base['virtuals'][row['name']] = (kind, t or 'object', [pt or 'object' for _, pt in row['params']])
        for contract in owner.contracts.values():
            classes[contract['owner']]['statics'][contract['member']] = (contract['params'], contract['returns'])
    from .native_unity_lowering import csharp_name, member_name
    lines = ['using System.Collections.Generic;', 'using UnityEngine;', 'using UnityEngine.UI;', 'using TMPro;',
             'namespace Grea.Game.Native', '{',
             '    // Boundary declarations for modules outside the selection; their own lowering defines them.']
    for t in sorted(classes):
        spec = classes[t]
        exported = index.exports.get(t[:1].lower() + t[1:], []) + index.exports.get(t, [])
        root = index.root_base(*exported[0]) if exported else None
        derives = 'TMPro.TextMeshProUGUI' if root == 'cc.Label' else 'MonoBehaviour' if root and root != 'none' else None
        static = t == 'ModuleFunctions'
        lines.append(f'    public {"static " if static else ""}partial class {t}' + (f' : {derives}' if derives and not static else ''))
        lines.append('    {')
        for name, ft in sorted(spec['fields'].items()):
            lines.append(f'        protected {ft} {csharp_name(name)};')
        for name, kind in sorted(spec.get('virtuals', {}).items()):
            lines.append(f'        public virtual {kind[1]} {csharp_name(member_name(name))}' +
                         (' { get => default; set { } }' if kind[0] in ('get', 'set') else '(' + ', '.join(f'{pt} a{i}' for i, pt in enumerate(kind[2])) + ') ' + ('{ }' if kind[1] == 'void' else '=> default;')))
        for name, (params, returns) in sorted(spec['methods'].items()):
            ps = ', '.join(f'{pt} a{i}' for i, pt in enumerate(params))
            body = '{ }' if returns == 'void' else '=> default;'
            lines.append(f'        protected {returns} {csharp_name(member_name(name))}({ps}) {body}')
        for name, (params, returns) in sorted(spec['statics'].items()):
            ps = ', '.join(f'{pt} a{i}' for i, pt in enumerate(params))
            body = '{ }' if returns == 'void' else '=> default;'
            lines.append(f'        public static {returns} {csharp_name(member_name(name))}({ps}) {body}')
        lines.append('    }')
    lines.append('}')
    return '\n'.join(lines) + '\n', sorted(classes)


def constant_classes(lowerings, index):
    """Static classes of constants for every imported enum/namespace the selection reads."""
    from .native_unity_lowering import csharp_name
    used = sorted({name for owner in lowerings for name in owner.constants_used})
    def body(members, depth):
        out = []
        for key, item in members.items():
            pad = '    ' * depth
            if 'literal' in item:
                value = item['literal']
                if isinstance(value, bool):
                    out.append(f'{pad}public const bool {csharp_name(key)} = {"true" if value else "false"};')
                elif isinstance(value, int) and abs(value) < 2**31:
                    out.append(f'{pad}public const int {csharp_name(key)} = {value};')
                elif isinstance(value, (int, float)):
                    out.append(f'{pad}public const double {csharp_name(key)} = {float(value)!r};')
                elif isinstance(value, str):
                    out.append(f'{pad}public const string {csharp_name(key)} = {json.dumps(value, ensure_ascii=False)};')
            elif item.get('members'):
                out.append(f'{pad}public static class {csharp_name(key)}')
                out.append(pad + '{')
                out += body(item['members'], depth + 1)
                out.append(pad + '}')
        return out
    lines = ['namespace Grea.Game.Native', '{']
    for name in used:
        lines += [f'    public static class {csharp_name(name)}', '    {'] + body(index.namespaces[name], 2) + ['    }']
    return '\n'.join(lines + ['}', '']), used


ENGINE_UNITY = {'GameObject', 'Image', 'TMP_Text', 'RectTransform', 'ScrollRect', 'CanvasGroup', 'LayoutGroup', 'Vector3',
                'Vector2', 'Sprite', 'Color', 'Button', 'Toggle', 'MonoBehaviour', 'SpriteAtlas', 'TMP_InputField',
                'NativeProgressBar', 'RectMask2D', 'Dictionary', 'List'}


def run(modules_dir, ir_path, project_root, selection_names, out, *, editor_contents, assemblies, toolchain=None,
        scan_rows=None, max_rounds=8):
    from grea.host.roslyn import resolve_toolchain
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    paths = sorted(Path(modules_dir).glob('*.js'))
    modules = scan_rows if scan_rows is not None else scan(paths)
    index = ClassIndex(modules)
    ir = json.loads(Path(ir_path).read_text(encoding='utf-8'))
    mapping = json.loads((Path(project_root) / 'Analysis/Mappings/config.json').read_text(encoding='utf-8'))
    sheets = config_sheets(mapping, project_root)
    name_config_rows(index, sheets, index.modules)
    selection = [m for m in index.modules if m.get('moduleName') in selection_names]
    toolchain = toolchain or resolve_toolchain()
    references = unity_references(editor_contents, assemblies)
    downgraded = collections.defaultdict(dict)
    rounds = []
    for round_number in range(max_rounds):
        outputs, records, lowerings, used = lower_selection(index, modules, selection, ir, sheets, downgraded)
        boundary, boundary_types = placeholder_types(outputs, records, lowerings, index)
        outputs['BoundaryTypes.cs'] = boundary
        outputs['Constants.cs'], constants = constant_classes(lowerings, index)
        source_dir = out / 'CSharp'
        if source_dir.exists():
            for old in source_dir.glob('*.cs'):
                old.unlink()
        source_dir.mkdir(parents=True, exist_ok=True)
        for name, text in outputs.items():
            (source_dir / name).write_text(text, encoding='utf-8', newline='\n')
        ok, errors = compile_csharp(sorted(source_dir.glob('*.cs')), references, toolchain, out / 'build')
        rounds.append(dict(round=round_number + 1, ok=ok, errors=len(errors)))
        if ok:
            break
        changed = False
        for error in errors:
            name = Path(error['file']).name
            row = next((r for r in records if r['file'] == name and r['lines'][0] <= error['line'] <= r['lines'][1]
                        and r['status'] == 'native'), None)
            if row:
                downgraded[row['class']].setdefault(row['key'], error['code'] + ' ' + error['message'][:160])
                changed = True
        if not changed:
            break
    report = dict(schema='grea-native-unity-pilot/1', selection=sorted(selection_names), compiled=rounds[-1]['ok'],
                  rounds=rounds, references=[Path(r).name for r in references], boundaryTypes=boundary_types, constants=constants,
                  methods=summarize(records), classes=[class_report(o) for o in lowerings],
                  configSheets=config_records.summary(list(used.values())), records=records,
                  lastErrors=errors[:40] if not rounds[-1]['ok'] else [])
    (out / 'pilot-report.json').write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding='utf-8', newline='\n')
    return report


def summarize(records):
    by_status = collections.Counter(r['status'] for r in records)
    by_bytes = collections.Counter()
    for r in records:
        by_bytes[r['status']] += r.get('sourceBytes') or 0
    first = collections.Counter(r['holes'][0]['kind'] for r in records if r['holes'])
    with_contracts = sum(1 for r in records if r['status'] == 'native' and r['contracts'])
    return dict(total=len(records), byStatus=dict(by_status), sourceBytesByStatus=dict(by_bytes),
                firstHoleKinds=dict(first.most_common()), nativeWithContracts=with_contracts)


def class_report(owner):
    return dict(name=owner.name, base=owner.base_type, root=owner.root,
                fields={k: dict(type=v, evidence=owner.field_sources.get(k)) for k, v in owner.fields.items()},
                contracts=sorted(owner.contracts), configRows=sorted({s['className'] for s in owner.config_rows.values()}))


def estimate(modules, ir=None, sheets=None, *, limit=None, only=None):
    """Rules-only lowering of every class of the package (no compile): an estimate, not a measurement.

    ``only`` (module files) restricts the count to part of the package; bases still resolve package-wide.
    """
    index = ClassIndex(modules)
    records = []
    for module in index.modules[:limit]:
        if only is not None and module['file'] not in only:
            continue
        for cls in module['classes']:
            try:
                owner = ClassLowering(index, module, cls, configs=sheets or {},
                                      field_evidence=prefab_field_types(ir, index, module['uuid']) if ir and module.get('uuid') else None)
                _, rows = lower_class(owner)
            except RecursionError:
                continue
            for row in rows:
                row['class'] = owner.name
                row['root'] = owner.root
            records += rows
    return dict(methods=summarize(records), byRoot=_by_root(records))


def _by_root(records):
    out = collections.defaultdict(collections.Counter)
    for r in records:
        out[r['root']][r['status']] += 1
    return {k: dict(v) for k, v in sorted(out.items(), key=lambda kv: -sum(kv[1].values()))[:12]}
