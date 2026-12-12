"""Batch 4: source data tables as typed C# records.

A data table is a compiled class a published namespace exports (`window.config = ns`, `ns.Item = v`) whose static
``decode`` fills it from data: a keyed table keeps ``list`` and ``map`` and answers lookups such as ``getById``
from the map (records grouped by sheet as well keep the sheet groups in the host); a single-record table keeps one
instance in ``config``. Each becomes a C# class with the same name, the declared
fields typed from their constructor initializers, and the same static members, in a namespace named after the
global. A keyed C# table keeps its records in the framework's ``KeyedTable`` (``Table``): ``list`` is its records
in order and the lookups read it; the source ``map`` has no C# member.
Fields whose initializer is not a number or a string stay source values until data proves their type.
Tables of other shapes are reported with the reason and stay in the host.
"""
import json
import os
from pathlib import Path
import re
import subprocess

from grea.host.provider_tools import node_executable
from grea.recovery.code.js import class_shapes
from grea.recovery.code.js.native_methods import CS_KEYWORDS, IDENTIFIER

SCANNER = Path(__file__).parents[2] / 'sources/data-tables.cjs'
DATA_PREFIX = 'Assets/Game/Scripts/Gameplay/Data/'
DATA_ASSEMBLY = 'Grea.Gameplay.Data'
TYPES = {'number': 'double', 'string': 'string'}
CS = {'double': 'double', 'string': 'string', 'value': 'object'}
KEYED_MEMBERS = ('list', 'map')
# The framework table a keyed C# table keeps its records in (com.grea.framework), and the assembly that defines it.
KEYED_TABLE = 'Table'
FRAMEWORK_ASSEMBLY = 'Grea.Game.Contracts'
LOOKUP = re.compile(r'^function\s*\w*\((\w+)\)\{return (\w+)\.map\.get\(\1\);\}$')
MAP_SET = re.compile(r'\.map\.set\((\w+)\.(\w+),\1\)')
SINGLE = re.compile(r'\b(\w+)\.config=new \1\(\)')


def exports(source_path):
    env = {k: v for k, v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')}
    run = subprocess.run([node_executable(), '--stack-size=60000', str(SCANNER), str(source_path)],
                         capture_output=True, text=True, timeout=600, env=env)
    if run.returncode:
        raise ValueError('Data table scan failed: ' + run.stderr[-1500:])
    return [json.loads(line) for line in run.stdout.splitlines() if line]


def tables(source_path, rows=None, found=None):
    """Data tables of the published namespaces, and the exported classes that are not tables, with reasons."""
    if rows is None:
        rows = class_shapes.scan(source_path)[1]
    data = Path(source_path).read_bytes()
    found = exports(source_path) if found is None else found
    published = {(g['namespace'], g['namespaceStart']): g['global'] for g in found if 'global' in g}
    by_start = {row['start']: row for row in rows}
    out, gaps = [], []
    for item in (e for e in found if 'export' in e):
        name = published.get((item['namespace'], item['namespaceStart']))
        if name is None:
            continue
        table, reason = shape(item['export'], by_start.get(item['classStart']), data)
        if reason:
            gaps.append(dict(namespace=name, name=item['export'], reason=reason, classStart=item['classStart']))
        else:
            out.append(dict(table, namespace=name, classStart=item['classStart']))
    return out, gaps


def shape(name, row, data):
    if row is None:
        return None, 'class shape not found'
    if not IDENTIFIER.fullmatch(name) or name in CS_KEYWORDS:
        return None, 'table name is not a C# identifier'
    statics = {s['name']: s for s in row['statics']}
    decode = statics.get('decode')
    if not decode or decode.get('kind') != 'static_method':
        return None, 'no static decode'
    body = data[decode['start']:decode['end']].decode()
    fields = []
    for field in row['fields']:
        init = field.get('init') or {}
        kind = TYPES.get(init.get('kind'), 'value')
        if not IDENTIFIER.fullmatch(field['name']) or field['name'] == name:
            return None, 'field name is not a free C# identifier: ' + field['name']
        entry = dict(name=field['name'], type=kind, initial=init.get('value') if kind != 'value' else None)
        if kind == 'value' and init:
            entry['valueInit'] = dict(kind=init.get('kind'), detail=init.get('detail'), text=initializer(data, row, field['name']))
        fields.append(entry)
    names = {f['name'] for f in fields}
    key = MAP_SET.search(body)
    if key:
        lookups = sorted(n for n, s in statics.items() if s.get('kind') == 'static_method' and s.get('start') is not None
                         and LOOKUP.match(data[s['start']:s['end']].decode()))
        if not all(m in statics for m in KEYED_MEMBERS) or not lookups:
            return None, 'keyed decode without list, map and a map lookup'
        if not all(IDENTIFIER.fullmatch(n) and n not in CS_KEYWORDS for n in lookups):
            return None, 'lookup name is not a C# identifier'
        key_field = next((f for f in fields if f['name'] == key[2]), None)
        if key_field is None or key_field['type'] not in ('double', 'string'):
            return None, 'key field is not a declared number or string'
        if names & {*KEYED_MEMBERS, KEYED_TABLE, *lookups}:
            return None, 'field shadows a table member'
        table = dict(name=name, kind='keyed', key=key[2], lookups=lookups, fields=fields, writers=writers(statics, lookups),
                     sheets='sheetMap' in body or 'sheetList' in body)
        return dict(table, **fill_of(table, body)), None
    if SINGLE.search(body):
        if 'config' in names:
            return None, 'field shadows a table member'
        table = dict(name=name, kind='single', fields=fields, writers=writers(statics, []))
        return dict(table, **fill_of(table, body)), None
    return None, 'decode shape not recognized'


# The decode templates the framework's ConfigTables can read a table with (see fill_of). `{id}` is a JavaScript name.
_ID = r'[\w$]+'
FILL_FORMS = {form: re.compile(pattern.replace('{id}', _ID), re.S) for form, pattern in (
    ('flat',
     r'function\((?P<doc>{id}),(?P<merge>{id})\)\{for\(var (?P<n>{id}) in (?P=merge)\|\|\((?P<cls>{id})\.list\.length=0,'
     r'(?P=cls)\.map\.clear\(\)\),(?P=doc)\)\{var (?P<item>{id})=(?P=doc)\[(?P=n)\],(?P<old>{id})=(?P=cls)\.map\.get\('
     r'(?P=item)\.(?P<key>{id})\),(?P<rec>{id})=(?P=old)\|\|new (?P=cls)\(\);Object\.assign\((?P=rec),(?P=item)\),'
     r'(?P<steps>.*)(?P=old)\|\|\((?P=cls)\.list\.push\((?P=rec)\),(?P=cls)\.map\.set\((?P=rec)\.(?P=key),(?P=rec)\)\);\}\}$'),
    ('sheets',
     r'function\((?P<doc>{id}),(?P<merge>{id})\)\{for\(var (?P<n>{id}) in (?P=merge)\|\|\((?P<cls>{id})\.list\.length=0,'
     r'(?P=cls)\.map\.clear\(\),(?P=cls)\.sheetMap\.clear\(\),(?P=cls)\.sheetList\.clear\(\)\),(?P=doc)\)\{'
     r'var (?P<sheet>{id})=(?P=n),(?P<slist>{id})=(?P=cls)\.sheetList\.get\((?P=sheet)\)\|\|\[\],(?P<smap>{id})='
     r'(?P=cls)\.sheetMap\.get\((?P=sheet)\)\|\|new Map\(\);for\(var (?P<s>{id}) in (?P=cls)\.sheetList\.set\((?P=sheet),'
     r'(?P=slist)\),(?P=cls)\.sheetMap\.set\((?P=sheet),(?P=smap)\),(?P=doc)\[(?P=n)\]\)\{var (?P<item>{id})='
     r'(?P=doc)\[(?P=n)\]\[(?P=s)\],(?P<old>{id})=(?P=cls)\.map\.get\((?P=item)\.(?P<key>{id})\),(?P<rec>{id})='
     r'(?P=old)\|\|new (?P=cls)\(\);Object\.assign\((?P=rec),(?P=item)\),(?P<steps>.*)(?P=old)\|\|\((?P=cls)\.list\.push\('
     r'(?P=rec)\),(?P=cls)\.map\.set\((?P=rec)\.(?P=key),(?P=rec)\),(?P=slist)\.push\((?P=rec)\),(?P=smap)\.set\('
     r'(?P=rec)\.(?P=key),(?P=rec)\)\);\}\}\}$'),
    ('single',
     r'function\((?P<doc>{id}),(?P<merge>{id})\)\{for\(var (?P<n>{id}) in!(?P=merge)&&\((?P<cls>{id})\.config=new '
     r'(?P=cls)\(\)\),(?P=doc)\)(?P=cls)\.config\[(?P=n)\]=(?P=doc)\[(?P=n)\];\}$'),
)}


def _transforms(steps, item, rec):
    """`item.f&&(rec.f=expression),` steps after Object.assign: [(field, expression)], or None for anything else."""
    head = re.compile(re.escape(item) + r'\.(' + _ID + r')&&\(' + re.escape(rec) + r'\.\1=')
    out, at = [], 0
    while at < len(steps):
        match = head.match(steps, at)
        if not match:
            return None
        depth, quote, cursor = 1, None, match.end()
        while cursor < len(steps) and depth:
            c = steps[cursor]
            if quote:
                quote = None if c == quote and steps[cursor - 1] != '\\' else quote
            elif c in '"\'':
                quote = c
            elif c == '(':
                depth += 1
            elif c == ')':
                depth -= 1
            cursor += 1
        if depth or steps[cursor:cursor + 1] != ',':
            return None
        out.append((match[1], steps[match.end():cursor - 1]))
        at = cursor + 1
    return out


def initializer(data, row, name):
    """The source text a constructor assigns a field (`this.name = text`), or None."""
    ctor = row.get('constructor') or {}
    if ctor.get('start') is None:
        return None
    body = data[ctor['start']:ctor['end']]
    match = re.search(rb'this\.' + re.escape(name.encode()) + rb'\s*=(?!=)', body)
    if not match:
        return None
    depth, cursor = 0, match.end()
    while cursor < len(body):
        c = body[cursor:cursor + 1]
        if c in b'([{':
            depth += 1
        elif c in b')]}':
            if depth == 0:
                break
            depth -= 1
        elif c in b',;' and depth == 0:
            break
        cursor += 1
    return body[match.end():cursor].decode('utf-8', 'replace').strip() or None


def fill_of(table, body):
    """How the framework reads this table: {'fill': {form, keyField, transforms}} when the source decode is one of the
    FILL_FORMS, else {'fillGap': reason}. Each form assigns every item onto the record its key finds (a new record for
    a new key), as ConfigTables.Keyed with a fill does; `merge` keeps the records already loaded."""
    for form, pattern in FILL_FORMS.items():
        match = pattern.match(body)
        if not match:
            continue
        if (form == 'single') != (table['kind'] == 'single') or (form == 'sheets') != bool(table.get('sheets')):
            return dict(fillGap='decode form does not match the table kind')
        transforms = _transforms(match['steps'], match['item'], match['rec']) if form != 'single' else []
        if transforms is None:
            return dict(fillGap='decode step after Object.assign not recognized')
        if form != 'single' and match['key'] != table['key']:
            return dict(fillGap='decode looks records up by another field than its map')
        types = {f['name']: f['type'] for f in table['fields']}
        for field, _ in transforms:
            if types.get(field) != 'value':
                return dict(fillGap='decode converts a field that is not a source value: ' + field)
        return dict(fill=dict(form=form, keyField=match['key'] if form != 'single' else None,
                              transforms=[dict(field=f, expression=e) for f, e in transforms]))
    return dict(fillGap='decode is not a template ConfigTables reads')


def dispatch(found, tables_out, gaps, data):
    """The source functions that hand each member of a decoded document to the table its key names
    (`"Key" === i && Table.decode(doc[i], merge)`), with each key's table, by published namespace."""
    published = {(g['namespace'], g['namespaceStart']): g['global'] for g in found if 'global' in g}
    by_start = {t['classStart']: t for t in tables_out}
    gap_by = {g['classStart']: g for g in gaps if 'classStart' in g}
    out = {}
    for row in (r for r in found if 'dispatch' in r):
        name = published.get((row['namespace'], row['namespaceStart'])) if row['namespace'] else None
        if name is None or not row['dispatcher']:
            continue
        group = out.setdefault(row['functionStart'], dict(namespace=name, dispatcher=row['dispatcher'], functionStart=row['functionStart'],
                                                          keys=[], after=[]))
        table, reason = by_start.get(row['classStart']), None
        if table is None:
            gap = gap_by.get(row['classStart'])
            reason = 'table stays in the host: ' + gap['reason'] if gap else 'dispatched to a class that is not a data table'
        elif table['namespace'] != name:
            reason = 'table of another namespace'
        elif row['method'] != 'decode':
            reason = 'dispatched to ' + row['method'] + ', not decode'
        elif not row['merge']:
            reason = 'dispatch does not pass the merge flag'
        elif 'fill' not in table:
            reason = table['fillGap']
        if any(k['key'] == row['dispatch'] for k in group['keys']):
            reason = 'key dispatched twice'
            for k in group['keys']:
                if k['key'] == row['dispatch']:
                    k.update(table=None, reason=reason)
        group['keys'].append(dict(key=row['dispatch'], table=None if reason else table['name'], reason=reason,
                                  className=(table or gap_by.get(row['classStart']) or {}).get('name')))
    for row in (r for r in found if 'after' in r):
        group = out.get(row['functionStart'])
        if group is not None:
            table = by_start.get(row['classStart']) or gap_by.get(row['classStart']) or {}
            group['after'].append(dict(method=row['after'], className=table.get('name'), table=row['classStart'] in by_start))
    # One dispatcher per namespace gets a spec; others are reported.
    groups = sorted(out.values(), key=lambda g: g['functionStart'])
    seen = set()
    for group in groups:
        group['spec'] = group['namespace'] not in seen
        seen.add(group['namespace'])
        calls = re.compile(rb'(?<![\w$.])' + re.escape(group['namespace'].encode()) + rb'\.' + re.escape(group['dispatcher'].encode()) + rb'\(')
        group['callSites'] = [dict(offset=m.start(), argument=_argument(data, m.end()),
                                   text=data[max(0, m.start() - 240):m.end() + 120].decode('utf-8', 'replace'))
                              for m in calls.finditer(data)]
    return groups


def _argument(data, at):
    """The first argument of a call whose `(` ends at `at`, up to 80 bytes: how the caller decoded the document."""
    depth, cursor = 0, at
    while cursor < len(data) and cursor - at < 80:
        c = data[cursor:cursor + 1]
        if c in b'([{':
            depth += 1
        elif c in b')]}':
            if depth == 0:
                break
            depth -= 1
        elif c == b',' and depth == 0:
            break
        cursor += 1
    return data[at:cursor].decode('utf-8', 'replace')


def pending_initials(found, group):
    """Fields of the dispatched tables whose constructor value the spec leaves to an Initial_ method:
    {"ns.Table.field": source text}."""
    by_name = {t['name']: t for t in found if t['namespace'] == group['namespace']}
    out = {}
    for name in dict.fromkeys(k['table'] for k in group['keys'] if k['table']):
        for field in by_name[name]['fields']:
            init = field.get('valueInit')
            if field['type'] == 'value' and init and not (init['kind'] == 'array' and init.get('detail') == 'empty'):
                out[f'{group["namespace"]}.{name}.{field["name"]}'] = init.get('text') or init['kind']
    return out


def transform_kinds(found, group):
    """The source conversions the dispatched tables' decodes apply, with the field read as X: {expression: count}."""
    kinds = {}
    by_name = {t['name']: t for t in found if t['namespace'] == group['namespace']}
    for key in group['keys']:
        for t in by_name[key['table']]['fill']['transforms'] if key['table'] else ():
            kind = re.sub(r'(?<![\w$.])[\w$]+\.' + re.escape(t['field']) + r'(?![\w$])', 'X', t['expression'])
            kinds[kind] = kinds.get(kind, 0) + 1
    return dict(sorted(kinds.items(), key=lambda kv: -kv[1]))


def spec_class(group, names):
    base = group['dispatcher'][:1].upper() + group['dispatcher'][1:] + 'Tables'
    return base if base not in names and IDENTIFIER.fullmatch(base) else base + 'Spec'


def spec_script(group, found):
    """The framework registrations for one dispatcher: each key's table with a fill shaped like its source decode."""
    ns = group['namespace']
    by_name = {t['name']: t for t in found if t['namespace'] == ns}
    cls = spec_class(group, set(by_name))
    keys = [k for k in group['keys'] if k['table']]
    where = lambda table, field: json.dumps(f'{ns}.{table}.{field}', ensure_ascii=False)
    lines = ['using System;', 'using System.Collections.Generic;', 'using Grea.Game.Contracts;', '',
             'namespace ' + namespace_of(ns), '{',
             f'    // The tables the source {ns}.{group["dispatcher"]} hands each member of a decoded document to, registered',
             '    // with the framework\'s ConfigTables under the same keys: Register(tables), then',
             '    // tables.LoadDocuments(key => member of the decoded document, merge) where the source dispatches.',
             '    // Each fill assigns the members an item has onto its record, as the source decode\'s Object.assign does',
             '    // for the declared fields: numbers and strings where the value has that type (another type keeps the',
             '    // record\'s value and is listed in Mismatches), other fields through Values. A field the source decode',
             '    // converts further goes through its Transform_ partial method; until one is written the value stays as',
             '    // read and the field is named in Untransformed.',
             f'    public static partial class {cls}', '    {',
             '        // The source function these registrations stand for.',
             f'        public const string Dispatcher = {json.dumps(ns + "." + group["dispatcher"], ensure_ascii=False)};',
             '        // Turns a document value (the form Json.Parse returns) into what the field holds; by default the value.',
             '        public static Func<object, string, object> Values = (value, where) => value;',
             '        public static readonly List<string> Mismatches = new List<string>();',
             '        // Fields whose Transform_ method is not written yet, once each.',
             '        public static readonly HashSet<string> Untransformed = new HashSet<string>(StringComparer.Ordinal);',
             '        // Keys the source dispatches to tables that stay in the host; their documents are not read here.',
             '        public static readonly string[] HostKeys = { ' + ', '.join(json.dumps(k['key'], ensure_ascii=False)
                                                                      for k in group['keys'] if not k['table']) + ' };',
             '        // What the source runs after each dispatch; a project runs its own after ConfigTables.DocumentsLoaded.',
             '        public static readonly string[] After = { ' + ', '.join(json.dumps(f'{ns}.{a["className"]}.{a["method"]}', ensure_ascii=False)
                                                                   for a in group['after']) + ' };']
    sheets = []
    for k in keys:
        table = by_name[k['table']]
        if table['fill']['form'] == 'sheets':
            key = CS[next(f['type'] for f in table['fields'] if f['name'] == table['key'])]
            sheets.append(k['table'])
            lines.append(f'        public static readonly SheetGroups<{key}, {k["table"]}> {k["table"]}Sheets = new SheetGroups<{key}, {k["table"]}>();')
    lines += ['', '        public static ConfigTables Register(ConfigTables tables)', '        {']
    for k in keys:
        table = by_name[k['table']]
        key = json.dumps(k['key'], ensure_ascii=False)
        if table['kind'] == 'keyed':
            extra = f', {k["table"]}Sheets' if table['fill']['form'] == 'sheets' else ''
            lines.append(f'            tables.Keyed({key}, {k["table"]}.{KEYED_TABLE}, {json.dumps(table["fill"]["keyField"])}, Fill_{k["table"]}{extra});')
        else:
            lines.append(f'            tables.Single<{k["table"]}>({key}, () => {k["table"]}.config, value => {k["table"]}.config = value, Fill_{k["table"]});')
    lines += ['            return tables;', '        }']
    partials, initials = [], []
    for name in dict.fromkeys(k['table'] for k in keys):
        table = by_name[name]
        transforms = {t['field']: t['expression'] for t in table['fill']['transforms']}
        lines += ['', f'        static {name} Fill_{name}(JsonObject item, {name} record)', '        {',
                  '            if (record == null)', '            {', f'                record = new {name}();']
        # A new record starts with the source constructor's values: an empty array as an empty list, others
        # through an Initial_ partial method.
        for field in table['fields']:
            init = field.get('valueInit')
            if field['type'] != 'value' or not init:
                continue
            target = 'record.' + member(field['name'])
            if init['kind'] == 'array' and init.get('detail') == 'empty':
                lines.append(f'                {target} = Values(new List<object>(), {where(name, field["name"])});')
            else:
                method = f'Initial_{name}_{field["name"]}'
                lines.append(f'                {method}(ref {target});')
                initials.append((method, init.get('text') or init['kind'], f'{ns}.{name}.{field["name"]}'))
        lines += ['            }', '            object value;']
        for field in table['fields']:
            target = 'record.' + member(field['name'])
            read = f'            if (item.TryGet({json.dumps(field["name"], ensure_ascii=False)}, out value)) '
            if field['type'] == 'value':
                if field['name'] in transforms:
                    method = f'Transform_{name}_{field["name"]}'
                    lines.append(read + '{')
                    lines.append(f'                {target} = Values(value, {where(name, field["name"])});')
                    lines.append(f'                if (Truthy(value)) {{ bool done = false; {method}(ref {target}, ref done); '
                                 f'if (!done) Untransformed.Add({where(name, field["name"])}); }}')
                    lines.append('            }')
                    partials.append((method, transforms[field['name']]))
                else:
                    lines.append(read + f'{target} = Values(value, {where(name, field["name"])});')
            else:
                kind = 'Number' if field['type'] == 'double' else 'Text'
                lines.append(read + f'{target} = {kind}(value, {target}, {where(name, field["name"])});')
        lines += ['            return record;', '        }']
    if partials or initials:
        lines.append('')
    for method, expression in partials:
        lines.append(f'        // Source: {expression.replace("*/", "* /")}')
        lines.append(f'        static partial void {method}(ref object value, ref bool done);')
    for method, text, _ in initials:
        lines.append(f'        // Source constructor: {text}')
        lines.append(f'        static partial void {method}(ref object value);')
    # Fields a new record takes from an Initial_ method: null until the project writes it.
    marker = lines.index('        public static ConfigTables Register(ConfigTables tables)') - 1
    lines[marker:marker] = ['        // Fields whose starting value comes from an Initial_ partial method (null until one is written).',
                            '        public static readonly string[] Initials = { ' +
                            ', '.join(json.dumps(w, ensure_ascii=False) for _, _, w in initials) + ' };']
    lines += ['', '        static double Number(object value, double fallback, string where)', '        {',
              '            if (value is double number) return number;',
              '            Mismatches.Add(where + ": " + (value == null ? "null" : value.GetType().Name));',
              '            return fallback;', '        }', '',
              '        static string Text(object value, string fallback, string where)', '        {',
              '            if (value is string text) return text;',
              '            Mismatches.Add(where + ": " + (value == null ? "null" : value.GetType().Name));',
              '            return fallback;', '        }', '',
              '        // JavaScript truthiness of a document value.',
              '        static bool Truthy(object value) => value != null && !(value is bool b && !b) && !(value is double d && (d == 0 || double.IsNaN(d))) &&',
              '                                            !(value is string s && s.Length == 0);',
              '    }', '}', '']
    return cls, '\n'.join(lines)


def member(name):
    """A C# member name for a source name; keywords become verbatim identifiers (`@lock`)."""
    return '@' + name if name in CS_KEYWORDS else name


def converter_tables(found):
    """What the method converter needs to read the C# tables: kind, key type, lookups and field types."""
    out = {}
    for table in found:
        row = dict(kind=table['kind'], fields={f['name']: dict(type=f['type'], cs=member(f['name'])) for f in table['fields']})
        if table['kind'] == 'keyed':
            row.update(key=next(f['type'] for f in table['fields'] if f['name'] == table['key']), lookups=table['lookups'])
        out.setdefault(table['namespace'], {})[table['name']] = row
    return out


def writers(statics, lookups):
    """Static methods after which the C# table is rebuilt: decode, and any other that may change records, such as
    a link step that replaces reference ids with the records they name. Map lookups only read."""
    return sorted((s['name'], s['start']) for s in statics.values()
                  if s.get('kind') == 'static_method' and s.get('start') is not None and s['name'] not in lookups)


def literal(field):
    if field['type'] == 'string':
        return json.dumps(field['initial'], ensure_ascii=False)
    value = float(field['initial'])
    return repr(value) if value == value and abs(value) != float('inf') else None


def namespace_of(name):
    return DATA_ASSEMBLY + '.' + name


def script(namespace, table):
    """One table's C# class, shaped like the source class."""
    name = table['name']
    lines = ['using System.Collections.Generic;', 'using Grea.Game.Contracts;', '', 'namespace ' + namespace_of(namespace), '{']
    what = f'records keyed by {table["key"]}' if table['kind'] == 'keyed' else 'one record'
    lines += [f'    // Source data table {namespace}.{name}: {what}.', f'    public sealed class {name}', '    {']
    for field in table['fields']:
        if field['type'] == 'value':
            lines.append(f'        // A source value until data proves its type.')
            lines.append(f'        public object {member(field["name"])};')
            continue
        initial = literal(field)
        lines.append(f'        public {CS[field["type"]]} {member(field["name"])}' + (f' = {initial};' if initial is not None else ';'))
    lines.append('')
    if table['kind'] == 'keyed':
        key = CS[next(f['type'] for f in table['fields'] if f['name'] == table['key'])]
        where = json.dumps(namespace + '.' + name, ensure_ascii=False)
        # The source decode sets each record in its map in turn, so a repeated key finds the last record.
        lines += [f'        public static readonly KeyedTable<{key}, {name}> {KEYED_TABLE} =',
                  f'            new KeyedTable<{key}, {name}>({where}, record => record.{member(table["key"])}, DuplicateKeys.KeepLast);',
                  '        // The records in decode order, as the source list.',
                  f'        public static readonly IReadOnlyList<{name}> list = {KEYED_TABLE}.Records;',
                  *[f'        public static {name} {lookup}({key} id) => {KEYED_TABLE}.Get(id);' for lookup in table['lookups']]]
        # A source value as the key: the source Map finds a record only for a key of the same type.
        match = ('id is double d ? {0}(d) : id is int i ? {0}((double)i) : id is long l ? {0}((double)l) : '
                 'id is float f ? {0}((double)f) : null') if key == 'double' else 'id is string s ? {0}(s) : null'
        lines += [f'        public static {name} {lookup}(object id) => ' + match.format(lookup) + ';' for lookup in table['lookups']]
    else:
        lines.append(f'        public static {name} config;')
    lines += ['    }', '}', '']
    return '\n'.join(lines)


def files(found, groups=()):
    """Project files for the found tables: one script per table, the framework registrations of each dispatcher
    (``spec`` groups) and the assembly definition."""
    writes = {}
    for table in found:
        writes[DATA_PREFIX + table['namespace'] + '/' + table['name'] + '.cs'] = script(table['namespace'], table).encode()
    for group in groups:
        if group['spec'] and any(k['table'] for k in group['keys']):
            cls, text = spec_script(group, found)
            group['script'] = DATA_PREFIX + group['namespace'] + '/' + cls + '.cs'
            writes[group['script']] = text.encode()
    if writes:
        asmdef = dict(name=DATA_ASSEMBLY, rootNamespace=DATA_ASSEMBLY, references=[FRAMEWORK_ASSEMBLY], autoReferenced=True)
        writes[DATA_PREFIX + DATA_ASSEMBLY + '.asmdef'] = (json.dumps(asmdef, indent=2) + '\n').encode()
    return writes


MIRROR = 'Assets/Game/Scripts/SourcePackage/Unity/DataTableMirror.cs'
REPORT = 'Analysis/Code/data-tables.json'


def report(found, gaps, groups=()):
    """What moved: each table with its kind, key and field types, the classes that stayed, with reasons, and the
    dispatchers with the framework registrations generated for them."""
    rows = [dict(namespace=t['namespace'], name=t['name'], kind=t['kind'], key=t.get('key'), lookups=t.get('lookups', []),
                 sheetsInHost=bool(t.get('sheets')), script=DATA_PREFIX + t['namespace'] + '/' + t['name'] + '.cs',
                 fields={f['name']: f['type'] for f in t['fields']},
                 **({'fill': t['fill']} if 'fill' in t else {'fillGap': t.get('fillGap')})) for t in found]
    typed = sum(f['type'] != 'value' for t in found for f in t['fields'])
    dispatchers = [dict(namespace=g['namespace'], dispatcher=g['dispatcher'], spec=g.get('script'), keys=g['keys'], after=g['after'],
                        callSites=g['callSites'], transformKinds=transform_kinds(found, g),
                        initials=pending_initials(found, g), counts=dict(keys=len(g['keys']), registered=sum(bool(k['table']) for k in g['keys']),
                                                              transforms=sum(len(next(t for t in found if t['name'] == k['table'] and
                                                                                     t['namespace'] == g['namespace'])['fill']['transforms'])
                                                                             for k in g['keys'] if k['table'])))
                   for g in groups]
    for row in dispatchers:
        row['counts']['initials'] = len(row['initials'])
    return dict(schemaVersion=1, assembly=DATA_ASSEMBLY, tables=rows, gaps=[{k: v for k, v in g.items() if k != 'classStart'} for g in gaps],
                dispatchers=dispatchers,
                counts=dict(tables=len(found), gaps=len(gaps), fields=sum(len(t['fields']) for t in found), typedFields=typed,
                            fills=sum('fill' in t for t in found)))
SOURCE_ASSEMBLY = 'Assets/Game/Scripts/SourcePackage/GreaRecovery.SourcePackage.asmdef'
ASSIGNED = rb'(\w+)\s*\.\s*%s\s*=\s*$'


def mirror_name(table):
    return table['namespace'] + '_' + table['name']


def decode_markers(raw, found):
    """Draft markers of the static methods that change each table: the assignment `e.decode = function`, as the
    drafts mark methods."""
    markers = {}
    for table in found:
        for name, start in table['writers']:
            head = re.search(ASSIGNED % re.escape(name.encode()), raw[max(0, start - 128):start])
            if not head:
                raise ValueError('Data table method is not an assignment: ' + table['namespace'] + '.' + table['name'] + '.' + name)
            markers[start - len(head[0])] = table
    return markers


def mirror_script(found, adapter):
    """Host code that copies each decoded source table into its C# class, field by field with type checks."""
    lines = ['using System;', 'using System.Collections.Generic;', '', 'namespace Grea', '{',
             '    // After a source data table decodes, its records are copied into the C# table: numbers and strings',
             '    // where the value has that type, any other declared field as the source value. A value of another',
             '    // type keeps the C# default and is listed in Mismatches.',
             '    public static class DataTableMirror', '    {',
             '        public static readonly List<string> Mismatches = new List<string>();',
             '        // The source record each C# record copies: what source code receives when converted code passes it on.',
             '        static readonly System.Runtime.CompilerServices.ConditionalWeakTable<object, object> sources =',
             '            new System.Runtime.CompilerServices.ConditionalWeakTable<object, object>();',
             '        public static object SourceOf(object record) => record != null && sources.TryGetValue(record, out var source) ? source : null;',
             '        public static int Copies;', '']
    for table in found:
        cls = 'global::' + namespace_of(table['namespace']) + '.' + table['name']
        where = table['namespace'] + '.' + table['name']
        copy = [f'            var record = new {cls}();', '            sources.AddOrUpdate(record, source);']
        for field in table['fields']:
            name, target = field['name'], 'record.' + member(field['name'])
            if field['type'] == 'value':
                copy.append(f'            {target} = (object){adapter}.Index(source, "{name}");')
            else:
                kind = 'Number' if field['type'] == 'double' else 'Text'
                copy.append(f'            {target} = {kind}({adapter}.Index(source, "{name}"), {target}, "{where}.{name}");')
        lines.append(f'        // {where}')
        lines.append(f'        public static void {mirror_name(table)}(object table)')
        lines.append('        {')
        if table['kind'] == 'keyed':
            lines += [f'            {cls}.{KEYED_TABLE}.Clear();',
                      f'            object list = {adapter}.Index(table, "list");',
                      f'            if (!(list is System.Collections.IList)) {{ Mismatches.Add("{where}: decode receiver has no list"); return; }}',
                      f'            int count = (int){adapter}.ToNumber({adapter}.Length(list));',
                      '            for (int i = 0; i < count; i++)', '            {',
                      f'                {cls}.{KEYED_TABLE}.Add(Copy_{mirror_name(table)}((object){adapter}.Index(list, i)));', '            }']
        else:
            lines += [f'            object source = {adapter}.Index(table, "config");',
                      f'            {cls}.config = {adapter}.IsNullish(source) ? null : Copy_{mirror_name(table)}(source);']
        lines += ['            Copies++;', '        }', '',
                  f'        static {cls} Copy_{mirror_name(table)}(object source)', '        {', *copy, '            return record;', '        }', '']
    lines += ['        static double Number(object value, double fallback, string where)', '        {',
              '            if (value is double || value is int || value is long || value is float) return Convert.ToDouble(value);',
              f'            if (!{adapter}.IsUndefined(value)) Mismatches.Add(where + ": " + ({adapter}.IsNullish(value) ? "null" : value.GetType().Name));',
              '            return fallback;', '        }', '',
              '        static string Text(object value, string fallback, string where)', '        {',
              '            if (value is string text) return text;',
              f'            if (!{adapter}.IsUndefined(value)) Mismatches.Add(where + ": " + ({adapter}.IsNullish(value) ? "null" : value.GetType().Name));',
              '            return fallback;', '        }', '    }', '}', '']
    return '\n'.join(lines)


def lower(writes, raw, adapter):
    """Wrap each data table's decode in the drafts so the C# table is rebuilt after it; returns the tables, the
    classes that stayed and the dispatchers."""
    import tempfile
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / 'source.js'
        path.write_bytes(raw)
        scanned = exports(path)
        found, gaps = tables(path, found=scanned)
    groups = dispatch(scanned, found, gaps, raw)
    if not found:
        return [], gaps, groups
    from grea.recovery.code.js.native_methods import MARKER, closing
    markers = decode_markers(raw, found)
    wrapped = set()
    for path in sorted(p for p in writes if p.endswith('.cs') and '/SourcePackage/Generated/' in p):
        text = writes[path].decode()
        if 'source-function:' not in text:
            continue
        edits = []
        for match in MARKER.finditer(text):
            table = markers.get(int(match['offset']))
            if table is None:
                continue
            end = closing(text, match.end())
            edits.append((match.end(), end, table, match['receiver']))
            wrapped.add(int(match['offset']))
        if edits:
            parts, cursor = [], 0
            for begin, end, table, receiver in sorted(edits, key=lambda e: e[0]):
                parts += [text[cursor:begin], '\ntry {', text[begin:end],
                          f'}} finally {{ global::Grea.DataTableMirror.{mirror_name(table)}({receiver}); }}\n']
                cursor = end
            writes[path] = (''.join(parts) + text[cursor:]).encode()
    missing = sorted(set(markers) - wrapped)
    if missing:
        raise ValueError('Generated drafts lack the decode or another changing method of data tables: ' +
                         ', '.join(mirror_name(markers[m]) for m in missing))
    writes[MIRROR] = mirror_script(found, adapter).encode()
    if SOURCE_ASSEMBLY in writes:
        spec = json.loads(writes[SOURCE_ASSEMBLY])
        # The mirror fills the tables' KeyedTable, so the host assembly references the framework type directly.
        spec['references'] = list(dict.fromkeys([*spec.get('references', []), DATA_ASSEMBLY, FRAMEWORK_ASSEMBLY]))
        writes[SOURCE_ASSEMBLY] = (json.dumps(spec, indent=2) + '\n').encode()
    return found, gaps, groups
