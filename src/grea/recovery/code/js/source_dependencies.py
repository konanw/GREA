"""Compare decoded consumption slots with original Creator 2.4 dependency tables."""
from collections import Counter, defaultdict
import json

from grea.recovery.io import inside, sha
from grea.recovery.sources.compiled import source_asset_key


def compare(source, bundle_roots, ledger, tree, observed, emit):
    groups = defaultdict(list)
    keys = defaultdict(set)
    for asset in source['assets']:
        keys[asset['bundle']].add(asset['key'])
        if asset.get('importPath') and asset.get('document'):
            groups[asset['bundle'], asset['importPath']].append(asset)
    result = Counter()
    for (bundle, path), assets in groups.items():
        relative = bundle_roots[bundle] / path
        raw = inside(tree, relative.as_posix()).read_bytes()
        if sha(raw) != ledger[relative.as_posix()]['sha256']:
            raise ValueError('Source import changed: ' + str(relative))
        doc = json.loads(raw)
        for asset in assets:
            sid = asset['sourceId']
            if isinstance(doc, dict) and doc.get('type') == 'cc.Texture2D':
                deps = []
            else:
                ordinal = asset.get('packOrdinal')
                if ordinal is None:
                    deps = doc[10]
                else:
                    deps = doc[5][ordinal][5]
            ids = [doc[1][v] if type(v) is int else v for v in deps or ()]
            expected = Counter(bundle + ':' + source_asset_key(v, sid, keys[bundle]) for v in ids)
            found = observed.get(sid, Counter())
            result['declaredSlots'] += len(ids)
            result['decodedSlots'] += found.total()
            result['assetsCompared'] += 1
            if found != expected:
                result['assetsWithDifferences'] += 1
                emit('gaps', dict(owner=sid, status='serialized_dependency_counts_differ', importPath=str(relative),
                                  packOrdinal=asset.get('packOrdinal'), missing=dict(expected - found),
                                  additional=dict(found - expected)))
    return dict(result)
