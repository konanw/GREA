"""Validate a native provider Mixer against serialized source topology and levels.

Only the no-plugin-effect, no-exposed-parameter subset is currently supported.
The original provider YAML is copied, never synthesized or patched.
"""
import argparse
import hashlib
import math
import re

from grea.kernel.io import safe, new_output, write_json
from grea.recovery.layout import LayoutPlanner
from grea.recovery.unity.unity_saved_meta import parse_yaml
from grea.recovery.unity.unity_source_formats import load as load_unity_source


def unity_hash(value):
    return ''.join(f'{value[f"data[{i}]"]:08x}'[::-1] for i in range(4))


def audit(source, raw):
    sections = re.split(r'^--- !u!\d+ &(-?\d+)\r?\n', raw.decode('utf-8'), flags=re.M)
    native = {}
    for i in range(1, len(sections), 2):
        document = parse_yaml(sections[i+1].encode(), 'MIXER_YAML_INVALID')
        kind, value = next(iter(document.items()))
        key = int(sections[i])
        if key in native:
            raise ValueError('Duplicate native Mixer fileID')
        native[key] = (kind, value)
    sources = {int(row['id']): row['data'] for row in source}
    controllers = [row for row in source if row['kind'] == 'AudioMixerController']
    exports = [(key, row) for key, (kind, row) in native.items() if kind == 'AudioMixerController']
    if len(controllers) != 1 or len(exports) != 1:
        raise ValueError('Exactly one source and native Mixer required')
    controller = controllers[0]['data']
    native_id, exported = exports[0]
    constants = controller['m_MixerConstant']
    if constants['effects'] or constants['exposedParameterNames']:
        raise ValueError('Plugin effects and exposed parameters require additional source validation')
    for key in ('m_Name', 'm_SuspendThreshold', 'm_EnableSuspend', 'm_UpdateMode'):
        if controller[key] != exported[key]:
            raise ValueError('Mixer controller property differs: ' + key)
    if controller['m_OutputGroup']['m_PathID'] or exported['m_OutputGroup']['fileID']:
        raise ValueError('External Mixer routing is not supported')
    groups = {row['m_GroupID']: (key, row) for key, (kind, row) in native.items() if kind == 'AudioMixerGroupController'}
    source_groups = [row for row in source if row['kind'] == 'AudioMixerGroupController']
    if len(groups) != len(source_groups) or set(groups) != {unity_hash(row['data']['m_GroupID']) for row in source_groups}:
        raise ValueError('Mixer group identity set differs')
    if exported['m_ExposedParameters']:
        raise ValueError('Unexpected exposed parameters')
    result = []
    for row in source_groups:
        group = row['data']
        group_id = unity_hash(group['m_GroupID'])
        file_id, converted = groups[group_id]
        source_children = [unity_hash(sources[int(ref['m_PathID'])]['m_GroupID']) for ref in group['m_Children']]
        native_children = [native[int(ref['fileID'])][1]['m_GroupID'] for ref in converted['m_Children']]
        if group['m_Name'] != converted['m_Name'] or source_children != native_children or converted['m_AudioMixer']['fileID'] != native_id:
            raise ValueError('Mixer hierarchy/name/owner differs')
        effects = [native[ref['fileID']][1] for ref in converted['m_Effects']]
        if len(effects) != 1 or effects[0]['m_EffectName'] != 'Attenuation':
            raise ValueError('Unexpected native Mixer effect')
        index = [unity_hash(value) for value in constants['groupGUIDs']].index(group_id)
        settings = constants['groups'][index]
        for key, native_key in (('mute','m_Mute'), ('solo','m_Solo'), ('bypassEffects','m_BypassEffects')):
            if settings[key] != converted[native_key]:
                raise ValueError('Mixer group flag differs')
        result.append(dict(sourceId=str(row['id']), groupId=group_id, fileId=file_id, name=group['m_Name'], children=source_children))
    master = unity_hash(sources[int(controller['m_MasterGroup']['m_PathID'])]['m_GroupID'])
    if exported['m_MasterGroup']['fileID'] != groups[master][0]:
        raise ValueError('Mixer master differs')
    snapshots = {row['m_SnapshotID']: (key, row) for key, (kind, row) in native.items() if kind == 'AudioMixerSnapshotController'}
    if set(snapshots) != {unity_hash(value) for value in constants['snapshotGUIDs']}:
        raise ValueError('Snapshot identity set differs')
    for index, guid in enumerate(constants['snapshotGUIDs']):
        converted = snapshots[unity_hash(guid)][1]
        source_snapshot = sources[int(controller['m_Snapshots'][index]['m_PathID'])]
        values = constants['snapshots'][index]
        if values['transitionIndices'] or converted['m_TransitionOverrides']:
            raise ValueError('Transition overrides require additional source validation')
        if converted['m_Name'] != source_snapshot['m_Name'] or converted['m_AudioMixer']['fileID'] != native_id:
            raise ValueError('Snapshot name/owner differs')
        for group_index, guid in enumerate(constants['groupGUIDs']):
            group = groups[unity_hash(guid)][1]
            settings = constants['groups'][group_index]
            for key, native_key in (('volumeIndex','m_Volume'), ('pitchIndex','m_Pitch')):
                expected = values['values'][settings[key]]
                actual = converted['m_FloatValues'][group[native_key]]
                if not math.isclose(actual, expected, rel_tol=1e-6, abs_tol=1e-7):
                    raise ValueError('Mixer snapshot volume/pitch differs')
    start = unity_hash(sources[int(controller['m_StartSnapshot']['m_PathID'])]['m_SnapshotID'])
    if exported['m_StartSnapshot']['fileID'] != snapshots[start][0]:
        raise ValueError('Start snapshot differs')
    return dict(groups=result, snapshots=len(snapshots), name=controller['m_Name'])


def prepare(args):
    import UnityPy
    bundle, asset = safe(args.bundle), safe(args.asset)
    if bundle.stat().st_size > 128 * 1024**2 or asset.stat().st_size > 8 * 1024**2:
        raise ValueError('Mixer input budget exceeded')
    raw, exported = bundle.read_bytes(), asset.read_bytes()
    if hashlib.sha256(raw).hexdigest() != args.expected_bundle or hashlib.sha256(exported).hexdigest() != args.expected_asset:
        raise ValueError('Mixer source or provider asset identity changed')
    source = [dict(id=str(obj.path_id), file=obj.assets_file.name, kind=obj.type.name, data=obj.read_typetree())
              for obj in load_unity_source(raw).objects if obj.type.name in ('AudioMixerController','AudioMixerGroupController','AudioMixerSnapshotController')]
    result = audit(source, exported)
    controller = next(row for row in source if row['kind'] == 'AudioMixerController')
    identity = controller['file'].lower() + ':' + controller['id']
    target = LayoutPlanner('unity').path(identity, 'AudioMixer', '.mixer', metadata={'sourceName':result['name']})
    out = new_output(args.output, [bundle, asset])
    destination = out / target
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(exported)
    report = dict(schemaVersion=1, identity=identity, sourceBundleSha256=args.expected_bundle,
        providerAssetSha256=args.expected_asset, target=target, sha256=args.expected_asset, source=source,
        verified=result, native='not_run', runtimeRouting='not_verified')
    write_json(out / 'mixer-plan.json', report)
    return dict(status='prepared', report=str(out / 'mixer-plan.json'), target=target, groups=len(result['groups']), native='not_run')


def command():
    from grea.contracts.command import Command, structured
    from grea.development.result import development_result
    parser = argparse.ArgumentParser()
    for flag in ('bundle', 'expected-bundle', 'asset', 'expected-asset', 'output'):
        parser.add_argument('--' + flag, required=True)
    return Command('asset', 'prepare-unity-mixer', (), parser,
        {'command':'asset', 'action':'prepare-unity-mixer'},
        'Validate a pinned provider Mixer against source group topology and snapshot levels.',
        structured(lambda args: development_result(args, operation=prepare)))
