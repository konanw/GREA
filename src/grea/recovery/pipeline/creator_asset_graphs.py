"""Serialize source object trees as conversion inputs.

Graphs live in SourceRecovery/Graphs, outside Assets: Unity neither imports nor ships them. The native prefab or scene
made by the full import is the only content; a graph stays the conversion record of its source tree.
"""
import json
import re

from grea.recovery.io import sha
from grea.recovery.normalize import component_ir, node_ir
from grea.recovery.layout.standard import RECOVERY
from grea.recovery.sources.creator_component_state import SORT_QUEUE24, TYPES24, TYPES38, authored_fields

GRAPHS = RECOVERY['graphs'] + '/'


def index_playback_motions(plan):
    clips_by_owner = {}
    for motion in plan.get('animations', []):
        if motion.get('convertible'):
            owner = motion['id'].rpartition('@')[2]
            clips_by_owner.setdefault(owner, []).append(motion)

    # Sync Prefab bindings are emitted after their template's own bindings.
    for binding in plan.get('syncPrefabBindings', []):
        nodes = {row['templateSourceId']: row['instanceSourceId'] for row in binding['origins']}
        for row in binding['componentOrigins']:
            inherited = clips_by_owner.get(row['templateSourceId'])
            if not inherited:
                continue
            component = row['instanceSourceId']
            clips = clips_by_owner.setdefault(component, [])
            existing = {motion['id'] for motion in clips}
            for motion in inherited:
                source = motion['id'].rpartition('@')[0]
                clip_id = source + '@' + component
                if clip_id in existing:
                    continue
                tracks = [dict(track, node=nodes[track['node']]) for track in motion['tracks']]
                clips.append(dict(motion, id=clip_id, root=nodes[motion['root']], tracks=tracks))
    return clips_by_owner


def _source_hierarchy(asset, converted=None):
    """Recover an intact source hierarchy and attach components at their serialized identities."""
    doc = asset.get('document') or {}
    instances = doc.get('instances') or []
    if not instances:
        return None, [], []
    sid = asset['sourceId']
    field = 'scene' if asset['kind'] == 'cc.SceneAsset' else 'data'
    pointer = instances[doc['root']].get(field)
    if not isinstance(pointer, dict) or not isinstance(pointer.get('__id__'), int):
        return None, [], []
    nodes, attached = {}, []
    def visit(index, obj, parent):
        key = sid+'#'+str(index)
        if key in nodes or not isinstance(obj, dict) or obj.get('__type__') not in ('cc.Scene', 'cc.Node'):
            raise ValueError('Invalid node in Creator hierarchy')
        projected = {k:v for k,v in obj.items() if k not in ('_parent', '_children', '_components', '_prefab')}
        node, _ = node_ir(sid, index, projected)
        nodes[key] = node
        node['parent'] = parent
        for k, source, axes in [('position', '_lpos', 'xyz'), ('rotation', '_lrot', 'xyzw'), ('scale', '_lscale', 'xyz')]:
            v = obj.get(source)
            if isinstance(v, dict):
                values = v.get('values') or [v.get(a) for a in axes]
                if len(values) == len(axes) and all(isinstance(a, (int, float)) for a in values):
                    node[k] = values
        for ordinal, link in enumerate(obj.get('_components', [])):
            if not isinstance(link, dict):
                continue
            if isinstance(link.get('__type__'), str):
                component = link
                index_in_table = str(index)+'/components/'+str(ordinal)
            elif type(link.get('__id__')) is int and 0 <= link['__id__'] < len(instances):
                index_in_table = link['__id__']
                component = instances[index_in_table]
            else:
                continue
            if not isinstance(component, dict):
                continue
            component_type = component.get('__type__')
            cid = sid+'#'+str(index_in_table)
            row = (converted or {}).get(cid)
            if row is None and (component_type in TYPES24 | TYPES38 or component_type in SORT_QUEUE24):
                # Widget margins, playback clips and other normalized attributes use the same decoder.
                row, _ = component_ir(sid,index_in_table,component,source_objects=instances)
                fields = authored_fields(component,sid,instances)
                if fields:
                    row['nativeSourceFields'] = fields
            if row is None:
                continue
            node['components'].append(cid)
            attached.append(dict(row, node=key))
        for ordinal, child in enumerate(obj.get('_children', [])):
            if not isinstance(child, dict):
                raise ValueError('Invalid Creator child')
            child_index = child.get('__id__')
            if isinstance(child_index, int) and 0 <= child_index < len(instances):
                child = instances[child_index]
            else:
                child_index = str(index)+'/children/'+str(ordinal)
            node['children'].append(visit(child_index, child, key))
        return key
    index = pointer['__id__']
    if not 0 <= index < len(instances):
        return None, [], []
    try:
        root = visit(index, instances[index], None)
    except ValueError:
        return None, [], []
    return root, list(nodes.values()), attached


def mask_material(project, spec):
    """Publish the same threshold material used by the full native mask importer."""
    shader = project/spec['unityMaskShaderPath']
    target = project/spec['unityMaskMaterialPath']
    if target.is_file():
        return
    if sha(shader.read_bytes()) != spec['unityMaskShaderSha256']:
        raise ValueError('Creator mask shader differs from its import plan')
    shader_guid = next(line.split()[1] for line in shader.with_suffix('.shader.meta').read_text().splitlines()
                       if line.startswith('guid: '))
    target.write_text(
        "%YAML 1.1\n%TAG !u! tag:unity3d.com,2011:\n--- !u!21 &2100000\nMaterial:\n"
        "  serializedVersion: 8\n  m_ObjectHideFlags: 0\n"
        f"  m_Name: {target.stem}\n  m_Shader: {{fileID: 4800000, guid: {shader_guid}, type: 3}}\n"
        "  m_CustomRenderQueue: -1\n  m_SavedProperties:\n    serializedVersion: 3\n"
        "    m_TexEnvs: []\n    m_Ints: []\n    m_Floats:\n"
        f"    - _AlphaThreshold: {spec['alphaThreshold']}\n    m_Colors: []\n", encoding='utf-8', newline='\n')
    target.with_suffix('.mat.meta').write_text("fileFormatVersion: 2\nguid: "+spec['unityMaskMaterialGuid']+"\n",
                                              encoding='utf-8', newline='\n')


def graph_masks(project, attached, contract, masks, frames, queues):
    rows = [masks[c['sourceId']] for c in attached if c['sourceId'] in masks]
    if not rows:
        return {}
    ids = {m['sourceId'] for m in rows}
    defaults = [dict(d, sourceIds=[i for i in d['sourceIds'] if i in ids])
                for d in contract.get('sourceDefaults', [])]
    textures = {}
    for mask in rows:
        if mask['maskType'] == 2:
            mask_material(project, mask)
            key = mask.get('resolvedSpriteFrameId')
            if not key:
                matches = [k for k in frames if k.endswith(':'+mask['spriteFrameUuid'])]
                if len(matches) == 1:
                    key = matches[0]
            if key in frames:
                textures[key] = frames[key]
    selected = [dict(masks=[m for m in q.get('masks', []) if m['sourceId'] in ids]) for q in queues]
    return dict(staticMasks=dict(contract, masks=rows, sourceDefaults=[d for d in defaults if d['sourceIds']]),
                staticMasksPresent=True, textures=list(textures.values()),
                staticSortQueue=[q for q in selected if q['masks']],
                sourceManifestSha256=contract.get('sourceManifestSha256'))


def write_graph(project, asset, plan, nodes, components, mask_context, clips_by_owner, published_clips, redirects, source_profile):
    if plan and plan['root'] in nodes:
        root = plan['root']
        selected = [nodes[i] for i in plan['nodes']]
        attached = [components[k] for node in selected for k in node.get('components', ()) if k in components]
    else:
        root, selected, attached = _source_hierarchy(asset, components)
    ids = {n['sourceId'] for n in selected}
    if root not in ids or any(child not in ids for n in selected for child in n['children']):
        return None
    name = sha(asset['sourceId'].encode())[:32]
    root_name = next(n['name'] for n in selected if n['sourceId'] == root)
    filename = re.sub(r'[<>:"/\\|?*\x00-\x1f]', '_', root_name).strip('. ')[:80] or 'Node'
    path = GRAPHS+name+'/'+filename+'.creatorgraph'
    dest = project/path
    dest.parent.mkdir(parents=True, exist_ok=True)
    graph = dict(root=root, nodes=selected, components=attached, **graph_masks(project, attached, *mask_context))
    if source_profile:
        graph['sourceProfile'] = source_profile
    if 'staticMasksPresent' not in graph and any(c['type'] == 'cc.Mask' for c in attached):
        graph['declaredMasks'] = True
    motions = [m for c in attached if c['type']=='cc.Animation' for m in clips_by_owner.get(c['sourceId'], [])]
    if published_clips:
        existing={m['id'] for m in motions}
        for c in attached:
            if c['type'] != 'cc.Animation':
                continue
            for sid in dict.fromkeys([*c.get('clips', []),c.get('defaultClip')]):
                key=redirects.get(sid,sid)
                if key in published_clips and sid+'@'+c['sourceId'] not in existing:
                    motions.append(dict(published_clips[key],id=sid+'@'+c['sourceId']))
    if motions:
        graph['animations'] = motions
    dest.write_text(json.dumps(graph,
                              ensure_ascii=False, separators=(',', ':'), allow_nan=False), encoding='utf-8', newline='\n')
    return path


def authored_asset_slots(value, path=()):
    if isinstance(value, list):
        for index, child in enumerate(value):
            yield from authored_asset_slots(child, (*path, index))
    elif isinstance(value, dict):
        if isinstance(value.get('assetId'), str) and value['assetId']:
            yield path, value['assetId']
        else:
            for key, child in value.items():
                yield from authored_asset_slots(child, (*path, key))


def link_authored_assets(project, entries, redirects, pending=None):
    """Index authored field destinations; an explicit redirect owns its full resolution."""
    by_id = {}
    by_uuid = {}
    for entry in entries:
        key = entry['bundle'] + ':' + entry['uuid']
        if key in by_id:
            raise ValueError('Duplicate authored asset identity: ' + key)
        by_id[key] = entry
        by_uuid.setdefault(entry['uuid'], []).append(key)

    def resolve(raw):
        key, seen = raw, set()
        while key in redirects:
            if key in seen:
                return None, 'redirect_cycle'
            seen.add(key)
            key = redirects[key]
        if key in by_id:
            return by_id[key], None
        if pending and key in pending:
            return None, pending[key]
        if seen:
            return None, 'redirect_target_missing'
        candidates = by_uuid.get(raw.partition(':')[2], [])
        if len(candidates) == 1:
            return by_id[candidates[0]], None
        return None, 'ambiguous_uuid' if candidates else 'unknown_asset'

    slots = []
    for owner in entries:
        if not owner.get('graph'):
            continue
        path = project / owner['graph']
        graph = json.loads(path.read_bytes())
        links = {}
        for component in graph['components']:
            values = json.loads(component.get('nativeSourceFields') or '{}')
            for field, raw in authored_asset_slots(values):
                entry, issue = resolve(raw)
                if entry:
                    if entry['kind'] not in ('cc.SpriteFrame', 'cc.AudioClip', 'sp.SkeletonData', 'cc.Mesh', 'cc.TTFFont', 'cc.BitmapFont'):
                        issue = 'unsupported_native_type'
                    elif not entry.get('path') or not (project / entry['path']).is_file():
                        issue = 'target_file_missing'
                    else:
                        links[raw] = dict(id=raw, path=entry['path'], kind=entry['kind'], border=entry.get('border') or [])
                slots.append(dict(graph=owner['graph'], component=component.get('sourceId'), field=list(field),
                                  assetId=raw, target=entry.get('path') if entry else None,
                                  status=issue or 'import_planned'))
        if links or 'nativeAssets' in graph:
            graph['nativeAssets'] = [links[key] for key in sorted(links)]
            path.write_text(json.dumps(graph,ensure_ascii=False,separators=(',', ':'),allow_nan=False),encoding='utf-8', newline='\n')
    return slots
