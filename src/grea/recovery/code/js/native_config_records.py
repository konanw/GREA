"""Type configuration sheets from their actual values for native C# records.

A sheet is a JSON object of rows keyed by id. Every column is typed from all its values, so the decision is
made once at export time instead of by later de-union work:

- integers, optionally with the empty string the source tables use for "absent" -> ``int`` / ``int?``
  (``long`` past 32 bits); numbers with fractions -> ``double`` / ``double?``;
- only strings -> ``string``; only booleans -> ``bool``;
- objects whose values are all strings -> ``Dictionary<string, string>``;
- arrays of one element type (nested arrays included) -> ``List<T>``;
- only ``""``/null -> ``all-empty``: kept as ``string`` and listed, the data does not type it;
- numbers mixed with non-empty strings, or other mixes, -> a ``union`` column. It keeps its values as
  ``string`` and is listed, because only the code that reads it can decide what it means.

Nothing is guessed from names. ``absentAsEmpty`` records where ``""`` became ``null``; reading code that
coerces it (``x || 0``, ``+x``) must then use ``?? 0``.
"""
import re

IDENTIFIER = re.compile(r'[^A-Za-z0-9_]')


def value_kind(value):
    if isinstance(value, bool):
        return 'bool'
    if isinstance(value, int):
        return 'long' if not -2**31 <= value < 2**31 else 'int'
    if isinstance(value, float):
        return 'int' if value.is_integer() and abs(value) < 2**31 else 'double'
    if isinstance(value, str):
        return 'empty' if value == '' else 'string'
    if value is None:
        return 'null'
    if isinstance(value, dict):
        return 'string-map' if all(isinstance(v, str) for v in value.values()) else 'object'
    if isinstance(value, list):
        return 'array:' + element_type(value)
    return 'other'


def element_type(values):
    """C# element type of a JSON array: scalars of one kind, or nested arrays of one element type."""
    kinds = {value_kind(v) for v in values}
    if not kinds:
        return 'empty'
    if kinds <= {'int'}:
        return 'int'
    if kinds <= {'int', 'long'}:
        return 'long'
    if kinds <= {'int', 'long', 'double'}:
        return 'double'
    if kinds <= {'string', 'empty'}:
        return 'string'
    if len(kinds) == 1 and next(iter(kinds)).startswith('array:'):
        inner = next(iter(kinds))[len('array:'):]
        return 'List<' + inner + '>' if inner not in ('empty', 'mixed') else 'mixed'
    return 'mixed'


def column_type(kinds):
    """C# type and decision for a column from the set of its value kinds."""
    numbers = kinds & {'int', 'long', 'double'}
    rest = kinds - numbers - {'empty', 'null'}
    absent = bool(kinds & {'empty', 'null'})
    if numbers and not rest:
        base = 'double' if 'double' in numbers else 'long' if 'long' in numbers else 'int'
        return (base + '?' if absent else base), ('number-absent-as-empty' if 'empty' in kinds else 'number')
    if not numbers and not rest:
        # Every value is "" or null: the data cannot say what the column holds.
        return 'string', 'all-empty'
    if not numbers and rest == {'string'}:
        return 'string', 'string'
    if rest == {'bool'} and not numbers:
        return ('bool?' if absent else 'bool'), 'bool'
    if rest == {'string-map'} and not numbers:
        return 'Dictionary<string, string>', 'string-map'
    arrays = {k for k in rest if k.startswith('array:')}
    if arrays and arrays == rest and not numbers:
        elements = {k[len('array:'):] for k in arrays} - {'empty'}
        if len(elements) <= 1 and 'mixed' not in elements:
            element = elements.pop() if elements else 'string'
            return 'List<' + element + '>', 'array'
    return 'string', 'union'


def member_name(column):
    name = IDENTIFIER.sub('_', column)
    return ('_' + name) if not name or name[0].isdigit() else name


def type_sheet(rows, class_name):
    """Columns of one sheet: name -> dict(type, decision, kinds, rows)."""
    columns = {}
    for row in rows.values():
        if not isinstance(row, dict):
            continue
        for key, value in row.items():
            column = columns.setdefault(key, dict(kinds=set(), rows=0))
            column['kinds'].add(value_kind(value))
            column['rows'] += 1
    typed = {}
    for key, column in columns.items():
        csharp, decision = column_type(column['kinds'])
        typed[key] = dict(type=csharp, decision=decision, kinds=sorted(column['kinds']), rows=column['rows'],
                          member=member_name(key), optional=column['rows'] < len(rows))
    keys = {value_kind(k if not isinstance(k, str) or not k.lstrip('-').isdigit() else int(k)) for k in rows}
    return dict(className=class_name, rows=len(rows), keyType='int' if keys <= {'int'} else 'string', columns=typed)


def emit(sheet, namespace):
    """One C# record class for a typed sheet."""
    lines = [f'    /// <summary>Rows of {sheet["source"]} sheet {sheet["sheet"]}; column types from all {sheet["rows"]} rows.</summary>',
             '    [System.Serializable]', f'    public sealed partial class {sheet["className"]}', '    {']
    for key, column in sheet['columns'].items():
        note = ' // union: ' + ','.join(column['kinds']) if column['decision'] == 'union' else ''
        lines.append(f'        public {column["type"]} {column["member"]};{note}')
    lines.append('    }')
    return '\n'.join(lines)


def summary(sheets):
    decisions = {}
    for sheet in sheets:
        for column in sheet['columns'].values():
            decisions[column['decision']] = decisions.get(column['decision'], 0) + 1
    return dict(sheets=len(sheets), columns=sum(len(s['columns']) for s in sheets), decisions=dict(sorted(decisions.items())))
