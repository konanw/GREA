"""Extract exact assigned function expressions from indexed Cocos factories for the JS draft compiler."""
import json
import os
from pathlib import Path
import re
import subprocess

from grea.host.provider_tools import node_executable
from grea.recovery.byte_budgets import GENERATED_DOCUMENT_NODES, PACKAGE_FILE
from grea.recovery.io import inside, load, new_output, read, safe, sha, write_json
from grea.recovery.sources.compiled import fail


_IDENTIFIER = re.compile(r'[A-Za-z_$][A-Za-z_$0-9]*\Z')
_PARSER = Path(__file__).resolve().parents[2] / 'sources/assigned-method-ranges.cjs'


def _selectors(raw):
    spec = load(raw)
    rows = spec.get('methods') if isinstance(spec, dict) and spec.get('schemaVersion') == 1 else None
    if not isinstance(rows, list) or not rows:
        fail('INVALID_METHOD_SELECTION', 'methods', 'Expected schemaVersion 1 and a non-empty methods array')
    names = set()
    for row in rows:
        if not isinstance(row, dict) or any(not isinstance(row.get(k), str) or not row[k] for k in ('module', 'member', 'name')):
            fail('INVALID_METHOD_SELECTION', 'methods', 'Expected module, member and factory name')
        args = row.get('parameters')
        if not isinstance(args, list) or not all(isinstance(a, str) and _IDENTIFIER.fullmatch(a) for a in args):
            fail('INVALID_METHOD_SELECTION', row['name'], 'Parameters must be JavaScript identifiers')
        if not _IDENTIFIER.fullmatch(row['name']) or row['name'] in names or len(set(args)) != len(args):
            fail('INVALID_METHOD_SELECTION', row['name'], 'Invalid or duplicate factory/parameter name')
        names.add(row['name'])
    return rows


def _ranges(node, source, selections):
    env = {k: v for k, v in os.environ.items() if k not in ('NODE_PATH', 'NODE_OPTIONS')}
    result = subprocess.run([node, _PARSER], input=json.dumps({'source': source, 'selectors': selections}).encode(),
                            capture_output=True, env=env, timeout=120)
    if result.returncode:
        fail('METHOD_PARSE_FAILED', selections[0]['module'], result.stderr.decode(errors='replace')[:2000])
    return json.loads(result.stdout)


def extract(package, selection, output, expected_index=None):
    root = safe(package)
    index_path = inside(root, 'Analysis/Code/code-index.json')
    index_raw = read(index_path, max_bytes=PACKAGE_FILE)
    if expected_index and sha(index_raw) != expected_index:
        fail('CODE_INDEX_CHANGED', str(index_path), 'Index SHA256 differs')
    spec_raw = read(selection)
    selectors = _selectors(spec_raw)
    groups = {}
    for selector in selectors:
        groups.setdefault(selector['module'], []).append(selector)
    modules = load(index_raw, max_nodes=GENERATED_DOCUMENT_NODES)['modules']
    node = node_executable()
    if not node:
        fail('DEPENDENCY_MISSING', 'Node', 'The static Acorn parser needs Node')
    functions = {}
    for name, rows in groups.items():
        records = [r for r in modules if r.get('name') == name]
        if len(records) != 1:
            fail('MODULE_IDENTITY_AMBIGUOUS', name, f'Expected one indexed factory, found {len(records)}')
        record = records[0]
        raw = read(inside(root, record['sourceEvidence']))
        span = record['source_bytes']
        start, end = span['start'], span['end']
        if not isinstance(start, int) or not isinstance(end, int) or start < 0 or end-start != len(raw) or sha(raw) != record['sha256']:
            fail('FACTORY_BYTES_CHANGED', name, 'Indexed length, offset or SHA256 differs')
        ranges = _ranges(node, raw.decode('utf-8'), rows)
        for row, (first, last) in zip(rows, ranges, strict=True):
            body = raw[first:last]
            wrapper = ('function ' + row['name'] + '(' + ','.join(row['parameters']) + ') { return ').encode() + body + b'; }'
            evidence = dict(name=row['name'], module=name, member=row['member'], factorySha256=record['sha256'],
                            start=start+first, length=len(body), bodySha256=sha(body), sourceFile=record['sourceFile'])
            functions[row['name']] = wrapper, evidence
    ordered = [functions[s['name']] for s in selectors]
    source = b'\n'.join(w for w, _ in ordered) + b'\n'
    dest = new_output(output, (root, selection))
    try:
        (dest/'methods.js').write_bytes(source)
        write_json(dest/'source-methods.json', [e for _, e in ordered])
    except OSError:
        for path in (dest/'methods.js', dest/'source-methods.json'):
            path.unlink(missing_ok=True)
        dest.rmdir()
        raise
    return dict(status='methods_extracted', methods=len(ordered), sourceSha256=sha(source),
                indexSha256=sha(index_raw), selectionSha256=sha(spec_raw), output=str(dest))
