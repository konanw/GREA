"""Prepare reviewed historical methods for existing, GUID-preserving carriers."""
import argparse
import copy
import json
import re
from pathlib import Path

from grea.kernel.io import inside, new_output, read, safe, write_json
from grea.recovery.code.wasm.unity_method_overlay import source_evidence, translate_method, digest, pinned, native_signature, validate_reviewed_corrections


def prepare(args):
    request = safe(args.manifest)
    raw = read(request)
    if digest(raw) != args.expected_manifest:
        raise ValueError('Rebase request changed')
    spec = json.loads(raw)
    if spec.get('schemaVersion') != 1 or not 1 <= len(spec['mappings']) <= 256:
        raise ValueError('Expected 1..256 explicit script mappings')
    project = safe(args.project)
    histories = []
    inputs = [request, project]
    for pin in spec['history']:
        path = safe(request.parent / pin['path'])
        doc = json.loads(pinned(path, pin['sha256']))
        for key in ('metadata', 'dump'):
            doc[key]['path'] = str(safe(path.parent / doc[key]['path']))
        for segment in doc['segments']:
            segment['path'] = str(safe(path.parent / segment['path']))
        if histories and any(doc[k] != histories[0][k] for k in ('metadata', 'dump', 'segments')):
            raise ValueError('Historical overlays use different source inputs')
        histories.append(doc)
        inputs.append(path)
    if not histories:
        raise ValueError('Pinned historical overlays required')
    result = {k: copy.deepcopy(histories[0][k]) for k in ('metadata', 'dump', 'segments')}
    pending = []
    corrections = []
    targets = set()
    guids = set()
    for mapping in spec['mappings']:
        owner = (mapping['type'], mapping['typeIndex'])
        rows = [r for h in histories for r in h['scripts'] if (r['type'], r['typeIndex']) == owner]
        source = safe(request.parent / mapping['source']['path'])
        replacement = pinned(source, mapping['source']['sha256'])
        if not rows or digest(replacement) != rows[-1]['after']:
            raise ValueError('Replacement is not the latest pinned historical script: ' + str(owner))
        methods = {}
        for row in rows:
            if not row['methods']:
                raise ValueError('Historical script has no source-bound methods')
            for method in row['methods']:
                method = copy.deepcopy(method)
                # The historical file already contains the lifted body, not tokens.
                method.pop('lift', None)
                mi = method['metadataMethodIndex']
                if mi in methods and methods[mi] != method:
                    raise ValueError('Conflicting historical method: ' + str(mi))
                methods[mi] = method
        for index, native in mapping.get('nativeMethods', {}).items():
            if not re.fullmatch(r'[0-9]+', index) or int(index) not in methods:
                raise ValueError('Native alias has no source-bound historical method')
            methods[int(index)]['native'] = copy.deepcopy(native)
        correction = mapping.get('correction')
        if correction is not None:
            ids = correction['methodIds']
            evidence = correction['evidence']
            if (not isinstance(correction['reason'], str) or not correction['reason'].strip()
                    or not isinstance(ids, list) or not ids
                    or any(type(i) is not int or i not in methods for i in ids)
                    or len(ids) != len(set(ids))
                    or not isinstance(evidence, list) or not 1 <= len(evidence) <= 64):
                raise ValueError('Reviewed correction requires historical method IDs, reason and pinned evidence')
            path = safe(request.parent / correction['source']['path'])
            revised = pinned(path, correction['source']['sha256'])
            if revised == replacement:
                raise ValueError('Reviewed correction does not change the historical translation')
            pins = []
            for pin in evidence:
                item = safe(request.parent / pin['path'])
                pinned(item, pin['sha256'])
                pins.append(dict(path=str(item), sha256=pin['sha256']))
                inputs.append(item)
            corrections.append(dict(type=owner[0], typeIndex=owner[1], methodIds=ids,
                                    historicalSource=dict(path=str(source), sha256=digest(replacement)),
                                    correctedSource=dict(path=str(path), sha256=digest(revised)),
                                    reason=correction['reason'], evidence=pins,
                                    semantics='explicitly-reviewed translation; no automatic semantic proof'))
            inputs.append(path)
            replacement = revised
        for target in mapping['targets']:
            asset = target['asset']
            path = inside(project, asset)
            if not asset.startswith('Assets/') or path.suffix != '.cs' or path.stem != owner[0].split('.')[-1] or asset in targets:
                raise ValueError('Invalid or duplicate target script')
            targets.add(asset)
            before = pinned(path, target['before'])
            meta = read(Path(str(path) + '.meta'))
            guid = target['guid']
            if guid in guids or not re.fullmatch('[a-f0-9]{32}', guid) or not re.search(rb'^guid: ' + guid.encode() + rb'\r?$', meta, re.M):
                raise ValueError('Target script GUID differs')
            guids.add(guid)
            entry = dict(type=owner[0], typeIndex=owner[1], asset=asset, guid=guid,
                         before=digest(before), after=digest(replacement),
                         translation='translations/' + guid + '.cs', methods=list(methods.values()))
            pending.append((entry, before, meta, replacement))
        inputs.append(source)
    if not pending:
        raise ValueError('At least one target script required')
    indices = {m.get('typeIndex', r['typeIndex']) for r, *_ in pending for m in r['methods']}
    metadata, declared, fields, functions = source_evidence(request.parent, result, indices)
    for row, _, _, replacement in pending:
        for method in row['methods']:
            translate_method(method, row, metadata, declared, fields, functions, replacement)
    signatures = [native_signature(row, method) for row, *_ in pending for method in row['methods']]
    validate_reviewed_corrections(request.parent, corrections, [row for row, *_ in pending])
    companions = []
    companion_payloads = {}
    for row in spec.get('companions', []):
        source = safe(request.parent / row['source']['path'])
        meta_source = safe(request.parent / row['meta']['path'])
        data = pinned(source, row['source']['sha256'])
        meta = pinned(meta_source, row['meta']['sha256'])
        item = dict(asset=row['asset'], guid=row['guid'], role=row['role'],
                    after=digest(data), metaSha256=digest(meta),
                    translation=str(source), metaTranslation=str(meta_source))
        companions.append(item)
        companion_payloads[row['asset']] = (data, meta)
        inputs.extend([source, meta_source])
    from grea.recovery.code.wasm.method_companions import validate as validate_companions
    validate_companions(project, request.parent, companions, {project / r['asset'] for r, *_ in pending})
    out = new_output(args.output, inputs)
    for row, before, meta, replacement in pending:
        for prefix, content in [('before', before), ('candidate', replacement)]:
            path = out / prefix / row['asset']
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(content)
            Path(str(path) + '.meta').write_bytes(meta)
        path = out / row['translation']
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(replacement)
    result['scripts'] = [r for r, *_ in pending]
    if corrections:
        result['reviewedCorrections'] = corrections
        write_json(out / 'reviewed-corrections.json', corrections)
    for row in companions:
        data, meta = companion_payloads[row['asset']]
        destination = out / 'candidate' / row['asset']
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_bytes(data)
        Path(str(destination) + '.meta').write_bytes(meta)
        row['translation'] = 'candidate/' + row['asset']
        row['metaTranslation'] = row['translation'] + '.meta'
    if companions:
        result['companions'] = companions
    write_json(out / 'overlay.json', result)
    write_json(out / 'expected-method-signatures.json', {'methods': signatures})
    receipt = dict(status='prepared', scripts=len(pending),
                   uniqueMethods=len({m['metadataMethodIndex'] for r, *_ in pending for m in r['methods']}),
                   overlay=str(out / 'overlay.json'), sourceBodies='verified', projectChanged=False,
                   nativeSignatures=str(out / 'expected-method-signatures.json'),
                   runtimeSupportFiles=len(companions),
                   semantics='historical-reviewed-translation; current native verification required', native='not_run')
    if corrections:
        receipt['reviewedCorrections'] = len(corrections)
    write_json(out / 'rebase.json', receipt)
    return receipt
