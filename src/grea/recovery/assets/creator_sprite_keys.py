"""Resolve published bundle SpriteFrame keys to one canonical native resource path."""
from collections import defaultdict
from pathlib import PurePosixPath

from grea.recovery import io


def build_index(assets, sprites):
    by_id = {a['sourceId']: a for a in assets}
    if len(by_id) != len(assets):
        raise ValueError('Duplicate source asset identity')
    native = defaultdict(set)
    for sprite in sprites:
        if sprite['identity'] != sprite['sourceId']:
            continue
        path = PurePosixPath(sprite['path'])
        if not path.parts or path.parts[0] != 'Assets' or '..' in path.parts or '\\' in str(path):
            raise ValueError('Expected a project-relative native Sprite path')
        native[sprite['sourceId']].add(str(path))
    groups = defaultdict(list)
    for asset in assets:
        logical = asset.get('logicalKey')
        if asset.get('sourceType') == 'cc.SpriteFrame' and logical:
            groups[(asset['bundle'], logical[0].removesuffix('/spriteFrame'))].append(asset)
    resolved, pending = [], []
    for (bundle, key), candidates in sorted(groups.items()):
        identities = sorted(a['sourceId'] for a in candidates)
        entry = dict(bundle=bundle, key=key, sourceIds=identities)
        destinations = set()
        reason = None
        for asset in candidates:
            current = asset
            visited = {asset['sourceId']}
            while current.get('redirectTarget'):
                target = current['redirectTarget']
                if target in visited:
                    reason = 'redirect_cycle'
                    break
                visited.add(target)
                current = by_id.get(target)
                if current is None:
                    reason = 'redirect_target_absent'
                    break
                if current['uuid'] != asset['uuid'] or current.get('sourceType') not in (None, 'cc.SpriteFrame'):
                    reason = 'redirect_identity_mismatch'
                    break
            if reason:
                break
            paths = native.get(current['sourceId'])
            if not paths:
                reason = 'canonical_sprite_absent'
                break
            destinations.update((current['sourceId'], path) for path in paths)
        if not reason and len(destinations) == 1:
            destination, path = destinations.pop()
            resolved.append(dict(entry, resolvedId=destination, path=path))
        else:
            pending.append(dict(entry, reason=reason or 'ambiguous_native_sprite'))
    return dict(resolved=resolved, pending=pending)


def export(assets_path, sprites_path, output):
    sources = io.read(assets_path, max_bytes=256*1024**2)
    sprites = io.read(sprites_path, max_bytes=128*1024**2)
    mapping = build_index(io.load(sources)['assets'], io.load(sprites))
    out = io.new_output(output, [assets_path, sprites_path])
    io.write_json(out/'sprite-keys.json', dict(contract='grea-creator-native-sprite-keys/1',
        assetsSha256=io.sha(sources), spritesSha256=io.sha(sprites), **mapping))
    return dict(report=str(out/'sprite-keys.json'), resolved=len(mapping['resolved']), pending=len(mapping['pending']))
