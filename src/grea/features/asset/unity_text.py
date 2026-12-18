"""Lossless TextAsset extraction and conservative content classification."""
import argparse
import hashlib
import json
from collections import Counter

from grea.kernel.io import new_output, write_json
from grea.recovery.layout import LayoutPlanner
from .pinned_bundles import pinned_bundles
from grea.recovery.unity.unity_source_formats import load as load_unity_source


def classify(payload):
    if not payload:
        return 'empty', '.bytes', None
    try:
        text = payload.decode('utf-8-sig')
    except UnicodeDecodeError:
        return 'binary', '.bytes', None
    if '\x00' in text:
        return 'binary', '.bytes', None
    if not text.strip():
        return 'whitespace', '.txt', None
    try:
        value = json.loads(text)
    except (ValueError, RecursionError):
        return 'utf8-text', '.txt', None
    if value == {} or value == []:
        return 'empty-json', '.json', 0
    return 'json', '.json', len(value) if isinstance(value, (list, dict)) else None


def text_payload(obj):
    item=obj.read();payload=item.m_Script
    if isinstance(payload,str):payload=payload.encode('utf-8',errors='surrogateescape')
    if not isinstance(payload,bytes):raise ValueError('Unsupported TextAsset payload')
    if len(payload)>128*1024**2:raise ValueError('TextAsset payload budget exceeded')
    return item,payload


def extract(args):
    import UnityPy
    manifest, sources = pinned_bundles(args.manifest, args.expected_manifest)
    out = new_output(args.output, [manifest, *(p for p, _ in sources)])
    planner = LayoutPlanner('unity')
    records, seen, failures, aliases = [], {}, [], []
    payloads, total = {}, 0
    for path, source in sources:
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != source['sha256']:
            raise ValueError('TextAsset source changed during extraction')
        environment = load_unity_source(raw)
        addresses = {}
        # Environment.container eagerly dereferences every preload dependency and
        # can scan unrelated directories. Read only serialized address declarations.
        for serialized in environment.assets:
            for address, info in serialized.container.container:
                pointer = info.asset
                if pointer.m_FileID == 0:
                    file_name = serialized.name
                else:
                    external = serialized.externals[pointer.m_FileID - 1]
                    file_name = external.path.replace('\\', '/').rsplit('/', 1)[-1]
                identity = file_name.lower() + ':' + str(pointer.path_id)
                addresses.setdefault(identity, []).append(address)
        count = 0
        for obj in environment.objects:
            if obj.type.name != 'TextAsset':
                continue
            count += 1
            identity = obj.assets_file.name.lower() + ':' + str(obj.path_id)
            object_sha = hashlib.sha256(obj.get_raw_data()).hexdigest()
            if identity in seen:
                if seen[identity] != object_sha:
                    raise ValueError('Conflicting TextAsset identity')
                aliases.append(dict(identity=identity, sourceBundleSha256=source['sha256'], addresses=addresses.get(identity, [])))
                continue
            seen[identity] = object_sha
            try:
                item,payload = text_payload(obj)
                total += len(payload)
                if len(payload) > 128 * 1024**2 or total > 2 * 1024**3:
                    raise ValueError('TextAsset output budget exceeded')
                kind, suffix, entries = classify(payload)
                target = planner.path(identity, 'cc.TextAsset', suffix, metadata={'sourceName': item.m_Name})
                dest = out / target
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(payload)
                payload_sha = hashlib.sha256(payload).hexdigest()
                duplicate = payloads.get(payload_sha)
                payloads.setdefault(payload_sha, identity)
                records.append(dict(identity=identity, sourceBundleSha256=source['sha256'], sourceObjectSha256=object_sha,
                    name=item.m_Name, addresses=sorted(addresses.get(identity, [])), target=target,
                    sha256=payload_sha, bytes=len(payload), classification=kind, entries=entries, samePayloadAs=duplicate))
            except (ValueError, RuntimeError, NotImplementedError) as error:
                failures.append(dict(identity=identity, reason=str(error)))
        if not count:
            failures.append(dict(sourceBundleSha256=source['sha256'], reason='No TextAsset in requested bundle'))
    report = dict(schemaVersion=1, sourceManifestSha256=args.expected_manifest,
        status='partial' if failures else 'extracted', records=records, aliases=aliases, failures=failures,
        objects=len(seen), exported=len(records), uniquePayloads=len(payloads), bytes=total,
        classifications=dict(Counter(row['classification'] for row in records)), native='not_run', runtime='not_verified')
    write_json(out / 'text-extraction.json', report)
    return dict(status=report['status'], report=str(out / 'text-extraction.json'), exported=len(records),
        failures=len(failures), uniquePayloads=len(payloads), classifications=report['classifications'], native='not_run')


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser = argparse.ArgumentParser()
    for flag in ('manifest', 'expected-manifest', 'output'):
        parser.add_argument('--' + flag, required=True)
    return Command('asset', 'extract-unity-text', (), parser,
        {'command':'asset', 'action':'extract-unity-text'},
        'Extract pinned TextAssets byte-for-byte with source addresses and content classifications.',
        structured(lambda args: development_result(args, operation=extract)))
