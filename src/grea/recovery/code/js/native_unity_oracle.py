"""Differential check of lowered value semantics: the source JavaScript is the oracle, never the product.

The rule lowering turns JavaScript coercions on typed data into C# (``x || 0`` on an ``int?`` column becomes
``GreaValues.Or(x, 0)``; ``Number(s)`` becomes ``GreaValues.ToNumber(s)`` ...). This module runs both sides on
the same actual values, the JavaScript expression in node on the raw source value and the C# helper on the
typed value the record holds, and lists every disagreement. ``cases`` builds the inputs from typed sheets.
"""
import json
import subprocess

from grea.host.provider_tools import node_executable

# op -> (JavaScript over the raw value v, C# over the typed value; "{v}" is the typed C# expression)
OPS = {
    'or-zero': ('v || 0', 'GreaValues.Or({v}, 0)'),
    'truthy': ('!!v', '{truth}'),
    'number': ('Number(v)', 'GreaValues.ToNumber({v})'),
    'parse-int-or-zero': ('parseInt(v) || 0', 'GreaValues.ParseInt({v})'),
    'replace-first': ('v.replace("%%", "X")', 'GreaValues.ReplaceFirst({v}, "%%", "X")'),
}

JS = r'''
'use strict';
const fs = require('node:fs');
const out = [];
for (const line of fs.readFileSync(0, 'utf8').split('\n')) {
    if (!line.trim()) continue;
    const c = JSON.parse(line);
    const v = c.raw;
    let r;
    switch (c.op) {
        case 'or-zero': r = v || 0; break;
        case 'truthy': r = !!v; break;
        case 'number': r = Number(v); break;
        case 'parse-int-or-zero': r = parseInt(v) || 0; break;
        case 'replace-first': r = v.replace('%%', 'X'); break;
    }
    out.push(typeof r === 'number' ? (Number.isNaN(r) ? 'NaN' : String(r)) : typeof r === 'boolean' ? String(r) : JSON.stringify(r));
}
process.stdout.write(out.join('\n') + '\n');
'''

CS = r'''
using System;
using System.Globalization;
using System.Text.Json;
using Grea.Native;

public static class Program
{
    static string Num(double d) => double.IsNaN(d) ? "NaN" : d == Math.Floor(d) && Math.Abs(d) < 1e15 ? ((long)d).ToString(CultureInfo.InvariantCulture) : d.ToString("R", CultureInfo.InvariantCulture);
    public static int Main()
    {
        string line;
        while ((line = Console.ReadLine()) != null)
        {
            if (line.Trim().Length == 0) continue;
            using var doc = JsonDocument.Parse(line);
            var c = doc.RootElement;
            var op = c.GetProperty("op").GetString();
            var type = c.GetProperty("type").GetString();
            var typed = c.GetProperty("typed");
            int? n = type == "int?" ? (typed.ValueKind == JsonValueKind.Null ? (int?)null : typed.GetInt32()) : (int?)null;
            string s = type == "string" ? (typed.ValueKind == JsonValueKind.Null ? null : typed.GetString()) : null;
            string r;
            switch (op)
            {
                case "or-zero": r = Num(GreaValues.Or(n, 0)); break;
                case "truthy": r = type == "int?" ? ((n ?? 0) != 0 ? "true" : "false") : (!string.IsNullOrEmpty(s) ? "true" : "false"); break;
                case "number": r = Num(GreaValues.ToNumber(s)); break;
                case "parse-int-or-zero": r = Num(GreaValues.ParseInt(s)); break;
                case "replace-first": r = JsonSerializer.Serialize(GreaValues.ReplaceFirst(s, "%%", "X")); break;
                default: r = "?"; break;
            }
            Console.WriteLine(r);
        }
        return 0;
    }
}
'''


def typed_value(raw, csharp_type):
    """The value a typed record holds for a raw source value (absent-as-empty numbers become null)."""
    if csharp_type == 'int?':
        return None if raw in ('', None) else int(raw)
    return raw


def cases(sheets, rows_by_sheet, *, per_column=200):
    """Cases for every int? and string column of the given sheets, over their actual values."""
    out = []
    for key, sheet in sheets.items():
        rows = rows_by_sheet[key]
        for column, spec in sheet['columns'].items():
            if spec['type'] not in ('int?', 'string') or spec['decision'] == 'union':
                continue
            values = []
            for row in rows.values():
                if isinstance(row, dict) and column in row and row[column] not in values:
                    values.append(row[column])
                if len(values) >= per_column:
                    break
            ops = ('or-zero', 'truthy') if spec['type'] == 'int?' else ('truthy', 'number', 'parse-int-or-zero', 'replace-first')
            for raw in values:
                if spec['type'] == 'string' and not isinstance(raw, str):
                    continue
                for op in ops:
                    out.append(dict(op=op, type=spec['type'], raw=raw, typed=typed_value(raw, spec['type']),
                                    sheet='/'.join(key), column=column))
    return out


def run_js(rows):
    run = subprocess.run([node_executable(), '-e', JS], input=''.join(json.dumps(dict(op=r['op'], raw=r['raw'])) + '\n' for r in rows),
                         capture_output=True, text=True, timeout=300)
    if run.returncode != 0:
        raise ValueError('JavaScript oracle failed: ' + run.stderr[-1000:])
    return run.stdout.splitlines()


def run_csharp(rows, values_source, toolchain=None):
    from grea.host.roslyn import build_helper, resolve_toolchain
    toolchain = toolchain or resolve_toolchain()
    temp, dll, identity = build_helper(toolchain, CS, 'Program.cs', additional_sources={'NativeGameValues.cs': values_source})
    try:
        run = subprocess.run([toolchain['dotnet'], str(dll)],
                             input=''.join(json.dumps(dict(op=r['op'], type=r['type'], typed=r['typed'])) + '\n' for r in rows),
                             capture_output=True, text=True, timeout=300)
        if run.returncode != 0:
            raise ValueError('C# side failed: ' + run.stderr[-1000:])
        return run.stdout.splitlines(), identity
    finally:
        temp.cleanup()


def compare(rows, values_source, toolchain=None):
    # String results are compared as values: the two JSON encoders escape differently.
    canon = lambda text: json.loads(text) if text.startswith('"') else text
    js = [canon(x) for x in run_js(rows)]
    cs, identity = run_csharp(rows, values_source, toolchain)
    cs = [canon(x) for x in cs]
    mismatches = [dict(r, js=a, cs=b) for r, a, b in zip(rows, js, cs) if a != b]
    by_op = {}
    for r, a, b in zip(rows, js, cs):
        entry = by_op.setdefault(r['op'], dict(cases=0, mismatches=0))
        entry['cases'] += 1
        entry['mismatches'] += a != b
    return dict(cases=len(rows), agree=len(rows) - len(mismatches), byOp=by_op, mismatches=mismatches[:50],
                compiler=dict(sdk=identity.get('sdkVersion')), lengthsMatch=len(js) == len(cs) == len(rows))
