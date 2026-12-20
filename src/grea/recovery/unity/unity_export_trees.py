"""Supply proven release TypeTrees to the native project exporter on a derived container."""
import json
import subprocess
import struct
import sys
from pathlib import Path

if not __package__:
    sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from grea.recovery.io import read, sha, write_json
from grea.recovery.sources.compiled import fail
from grea.recovery.unity.unity_events import schema_for
from grea.recovery.unity.unity_payloads import load_typed
from grea.recovery.unity.unity_stripped_layouts import read_verified_layout, type_tree
from grea.recovery.unity.unity_source_formats import load as load_unity_source


def complete_node(tree):
    for index, node in enumerate(tree.traverse()):
        if node.m_Index is None:
            node.m_Index = index
        if node.m_RefTypeHash is None:
            node.m_RefTypeHash = 0
        if node.m_TypeFlags is None:
            node.m_TypeFlags = int(node.m_Type == 'Array')
    return tree


def file_trees(asset, rows, document):
    from UnityPy.helpers.Tpk import get_typetree_node
    from grea.recovery.sources.unity_worker import portable, type_identity

    # Enabling TypeTrees is a file-wide change, so a script type without a proven layout needs a tree too. It gets the
    # fields of every component only, and the exporter keeps the component without its own fields, as it does today.
    if asset.header.version != 22 or asset.ref_types:
        raise ValueError('Unsupported serialized file version or managed reference type table')
    nodes, verified, unknown = {}, [], {}
    for obj in asset.objects.values():
        if obj.class_id != 114:
            continue
        row = rows.get((asset.name, str(obj.path_id)), {})
        key, shape = schema_for(document, row)
        if shape is None:
            unknown.setdefault(id(obj.serialized_type), []).append(str(obj.path_id))
            continue
        if tuple(row.get('schemaProvenance', {}).get('identity', ())) != type_identity(asset, obj.serialized_type):
            raise ValueError(f'No exact layout for serialized object {obj.path_id}')
        if sha(obj.get_raw_data()) != row.get('rawSha256'):
            raise ValueError(f'Component bytes changed at {obj.path_id}')
        idx = id(obj.serialized_type)
        if idx in nodes and nodes[idx][0] != key:
            raise ValueError('Conflicting layouts for one serialized type')
        if idx not in nodes:
            nodes[idx] = key, complete_node(type_tree(shape))
        data, _ = read_verified_layout(obj, shape, nodes[idx][1], document['parseLimits']['objectValues'])
        if portable(data, [], max_values=document['parseLimits']['objectValues']) != row['data']:
            raise ValueError(f'Decoded field values differ at {obj.path_id}')
        verified.append(str(obj.path_id))
    # One object that the layout of its type does not fit makes the layout of that type unproven.
    partly = {str(obj.path_id) for obj in asset.objects.values() if obj.class_id == 114 and id(obj.serialized_type) in unknown}
    if not verified:
        raise ValueError('No script component of this file has a proven layout')
    trees = []
    for typ in asset.types:
        if typ.class_id == 114:
            known = id(typ) in nodes and id(typ) not in unknown
            tree = nodes[id(typ)][1] if known else complete_node(get_typetree_node(114, asset.version))
        else:
            tree = complete_node(get_typetree_node(typ.class_id, asset.version))
        trees.append(tree)
    return trees, [path_id for path_id in verified if path_id not in partly], sorted(partly | {i for ids in unknown.values() for i in ids}, key=int)


def inventory(env):
    from UnityPy.files import SerializedFile
    result = {}

    def visit(file, location):
        if isinstance(file, SerializedFile):
            key = ('serialized', file.name)
            if key in result:
                raise ValueError('Ambiguous serialized file name')
            result[key] = (location, file.header.version, str(file.version),
                           [(e.path, e.guid, e.type) for e in file.externals],
                           {obj.path_id: (obj.class_id, sha(obj.get_raw_data())) for obj in file.objects.values()})
        elif hasattr(file, 'files'):
            for name, member in file.files.items():
                visit(member, (*location, name))
        else:
            result['stream', location] = sha(file.bytes)

    visit(env.file, ())
    return result


def materialize(source, snapshot, expected, directory):
    import UnityPy

    if sha(read(snapshot, max_bytes=256 * 1024**2)) != expected:
        raise ValueError('Typed source changed before export')
    document = load_typed(snapshot)
    files = {f['id']: f['name'] for f in document['files']}
    rows = {(files[o['file']], o['pathId']): o for o in document['objects'] if o['type'] == 'MonoBehaviour'}
    raw = read(source, max_bytes=128 * 1024**2)
    env = load_unity_source(raw)
    before = inventory(env)
    restored, gaps = {}, []
    for asset in env.assets:
        if asset._enable_type_tree or not any(o.class_id == 114 for o in asset.objects.values()):
            continue
        try:
            nodes, verified, without = file_trees(asset, rows, document)
        except (ValueError, KeyError, AttributeError, TypeError, NotImplementedError, struct.error) as error:
            gaps.append(dict(file=asset.name, reason=str(error)[:360]))
            continue
        for typ, tree in zip(asset.types, nodes, strict=True):
            typ.node = tree
            typ.type_dependencies = []
        asset._enable_type_tree = True
        asset.mark_changed()
        restored[asset.name] = verified
        if without:
            gaps.append(dict(file=asset.name, reason='No layout for these components; they keep no fields of their own', objects=without))
    report = dict(sourceSha256=sha(raw), typedSha256=expected, files=restored, gaps=gaps,
                  objectsWithLayout=sum(map(len, restored.values())))
    if restored:
        encoded = env.file.save(packer='none' if raw.startswith(b'UnityWebData1.0') else 'lz4')
        reopened = UnityPy.load(encoded)
        if inventory(reopened) != before:
            raise ValueError('Serialized identities, objects or resource streams changed when embedding export TypeTrees')
        from grea.recovery.sources.unity_worker import portable
        for asset in reopened.assets:
            for path_id in restored.get(asset.name, ()):
                obj = asset.objects[int(path_id)]
                data = obj.read_typetree(check_read=True)
                if portable(data, [], max_values=document['parseLimits']['objectValues']) != rows[asset.name, path_id]['data']:
                    raise ValueError('Embedded TypeTree failed independent re-read')
        target = directory / 'input' / source.name
        target.parent.mkdir()
        target.write_bytes(encoded)
        report.update(derived='input/' + source.name, derivedSha256=sha(encoded))
    write_json(directory / 'export-trees.json', report)


def prepare(source, snapshot, expected, python, directory, timeout):
    directory.mkdir()
    worker = [str(python), '-I', '-B', '-X', 'utf8', str(Path(__file__).resolve()), str(source), str(snapshot), expected, str(directory)]
    log = directory / 'tree-provider.log'
    try:
        with log.open('w', newline="\n") as stream:
            subprocess.run(worker, check=True, timeout=timeout, stdout=stream, stderr=subprocess.STDOUT)
    except (OSError, subprocess.SubprocessError) as error:
        fail('UNITY_FIELD_EXPORT_FAILED', str(log), 'Release TypeTree projection failed: ' + str(error))
    result = json.loads((directory / 'export-trees.json').read_bytes())
    return (directory / result['derived'] if 'derived' in result else source), result


if __name__ == '__main__':
    materialize(Path(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], Path(sys.argv[4]))
