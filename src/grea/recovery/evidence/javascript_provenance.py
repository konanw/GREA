"""Byte-verified TypeScript namespace/config export syntax, without executing JS."""
from grea.host.provider_tools import acorn_file, node_executable
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from grea.common import package_root


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def verify_span(raw, item):
    span = item['sourceBytes']
    start, end = span['start'], span['end']
    if type(start) is not int or type(end) is not int or not 0 <= start < end <= len(raw):
        raise ValueError('Invalid JavaScript byte range')
    if digest(raw[start:end]) != item['sha256']:
        raise ValueError('JavaScript byte range/hash mismatch')


def index_source(raw, *, config_getters=()):
    if len(raw) > 32 * 1024 * 1024:
        raise ValueError('JavaScript source exceeds 32 MiB')
    node = node_executable()
    if not node:
        raise ValueError('Node and pinned tools/cocos Acorn provider are required')
    parser = package_root() / 'tools/cocos/index-config-provenance.cjs'
    env = {k: v for k, v in os.environ.items() if k not in ('NODE_OPTIONS', 'NODE_PATH')}
    env["GREA_ACORN_FILE"] = acorn_file()
    try:
        # Regular stdin avoids the host Node nonblocking pipe read failure on large sources.
        with tempfile.TemporaryFile() as stream:
            stream.write(raw)
            stream.seek(0)
            run = subprocess.run([node, '--max-old-space-size=512', str(parser), *config_getters], stdin=stream,
                                 capture_output=True, timeout=60, env=env)
        report = json.loads(run.stdout)
    except (OSError, ValueError, subprocess.TimeoutExpired) as error:
        raise ValueError('JavaScript AST provider unavailable; check locked Node/Acorn installation') from error
    if run.returncode or 'error' in report:
        raise ValueError(report.get('error', {}).get('message', 'JavaScript AST provider failed'))
    if report.get('source') != dict(sha256=digest(raw), bytes=len(raw)):
        raise ValueError('JavaScript source identity mismatch')
    for kind in ('namespaces', 'classes', 'tableDecoders', 'issues', 'modules', 'constructorScopes', 'functionScopes'):
        for row in report[kind]:
            verify_span(raw, row)
            for field in ('exportEvidence', 'registrationEvidence', 'constructorEvidence', 'contextEvidence'):
                if field in row:
                    verify_span(raw, row[field])
    if config_getters:
        for access in report['configAccesses']:
            verify_span(raw, access)
            for field in ('tableEvidence', 'partitionEvidence', 'conditionEvidence'):
                if field in access:
                    verify_span(raw, access[field])
    report['provider'] = dict(parserSha256=digest(parser.read_bytes()), acorn='8.15.0', mode='AST only; no source execution')
    return report


def source_method_containers(raw, methods, index):
    """Smallest verified lexical container; not a runtime class/type claim.

    Module registration syntax is distinct from a resolved constructor. Nested
    scopes choose the smallest containing interval; crossing intervals reject.
    """
    if index.get('source', {}).get('sha256') != digest(raw):
        raise ValueError('Source identity changed')
    groups = {key: index.get(key, []) for key in ('modules', 'constructorScopes')}
    for rows in groups.values():
        for row in rows:
            verify_span(raw, row)
            for field in ('registrationEvidence', 'constructorEvidence'):
                if field in row:
                    verify_span(raw, row[field])
    result = []
    for method in methods:
        verify_span(raw, dict(sourceBytes=method['sourceBytes'], sha256=method['sourceSha256']))
        span = method['sourceBytes']
        matches = {}
        for kind, rows in groups.items():
            containing = [r for r in rows if r['sourceBytes']['start'] <= span['start']
                          and span['end'] <= r['sourceBytes']['end']]
            containing.sort(key=lambda r: r['sourceBytes']['end'] - r['sourceBytes']['start'])
            if containing:
                first = containing[0]
                if any(r['sourceBytes']['start'] > first['sourceBytes']['start'] or
                       r['sourceBytes']['end'] < first['sourceBytes']['end'] or
                       r['sourceBytes'] == first['sourceBytes'] for r in containing[1:]):
                    raise ValueError('Ambiguous lexical containers')
                matches[kind] = first
        result.append(dict(sourceMethodId=method['id'], methodSha256=method['sourceSha256'],
                           sourceBytes=span, containers=matches,
                           boundary='Lexical containment only; original type, game/library scope and implementation require separate proof'))
    return result


def class_method_owners(raw, graph, index):
    """Associate original graph methods with exact class spans, not nearest names.

    This is source ownership only; no method is generated, compiled, or adopted.
    """
    expected = digest(raw)
    if index.get('source', {}).get('sha256') != expected or graph.get('source', {}).get('sha256') != expected:
        raise ValueError('Source identity changed')
    for row in index['classes']:
        verify_span(raw, row)
        verify_span(raw, row['exportEvidence'])
    for row in index['tableDecoders']:
        verify_span(raw, row)
    result = []
    for method in graph['methods']:
        verify_span(raw, dict(sourceBytes=method['sourceBytes'], sha256=method['sourceSha256']))
        span = method['sourceBytes']
        matches = [c for c in index['classes'] if c['sourceBytes']['start'] <= span['start']
                   and span['end'] <= c['sourceBytes']['end']]
        if len(matches) != 1:
            continue
        owner = matches[0]
        decoders = [d for d in index['tableDecoders'] if d['namespaceId'] == owner['namespaceId']
                    and d['className'] == owner['name'] and d['classSha256'] == owner['sha256']]
        result.append(dict(sourceMethodId=method['id'], method=method['name'],
                           methodSha256=method['sourceSha256'], sourceBytes=span,
                           className=owner['name'], namespaceId=owner['namespaceId'],
                           classSha256=owner['sha256'], exportEvidence=owner['exportEvidence'],
                           tables=sorted({d['table'] for d in decoders}),
                           ownership='verified_exported_class_range', methodImplementation='not_verified'))
    return result


def source_method_contexts(raw, methods, index):
    """Join exact function bytes and enclosing lexical scope in O(n log n).

    A receiver such as x.y is source syntax, not a resolved original class.
    Crossing/duplicate ranges reject; every method hash is independently checked.
    """
    if index.get('source', {}).get('sha256') != digest(raw):
        raise ValueError('Source identity changed')
    scopes = sorted(index.get('functionScopes', []),
                    key=lambda r: (r['sourceBytes']['start'], -r['sourceBytes']['end']))
    by_span = {}; by_context = {}; parents = {}; stack = []
    for row in scopes:
        verify_span(raw, row)
        verify_span(raw, row['contextEvidence'])
        span = row['sourceBytes']; key = (span['start'], span['end'])
        context = row['contextEvidence']['sourceBytes']
        if not context['start'] <= key[0] < key[1] <= context['end']:
            raise ValueError('Function context does not contain its source')
        if key in by_span:raise ValueError('Duplicate function range')
        while stack and stack[-1]['sourceBytes']['end'] <= key[0]:stack.pop()
        if stack and stack[-1]['sourceBytes']['end'] < key[1]:
            raise ValueError('Crossing function ranges')
        parents[key] = stack[-1] if stack else None
        by_span[key] = row; stack.append(row)
        context_key=(context['start'],context['end'])
        by_context.setdefault(context_key, []).append(row)
    result = []
    for method in methods:
        verify_span(raw, dict(sourceBytes=method['sourceBytes'], sha256=method['sourceSha256']))
        span = method['sourceBytes']; key = (span['start'], span['end'])
        selected=by_span.get(key)
        matches=by_context.get(key, [])
        if selected is None and len(matches)==1:selected=matches[0]
        selected_span=selected['sourceBytes'] if selected else None
        enclosing=parents.get((selected_span['start'],selected_span['end'])) if selected_span else None
        result.append(dict(sourceMethodId=method['id'], sourceBytes=span, methodSha256=method['sourceSha256'],
            functionScope=selected, enclosingFunction=enclosing,
            matchKind='function' if key in by_span else 'containing_expression' if selected else None,
            status='exact_syntax_context' if selected else 'ambiguous_context' if len(matches)>1 else 'unmatched_source_span',
            boundary='Lexical syntax only; runtime type, behavior and game/library classification are not inferred'))
    return result
