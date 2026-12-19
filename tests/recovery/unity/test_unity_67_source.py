"""The same self-made content built by Unity 6000.6 and 6000.7 must read the same."""
import hashlib
import json
from pathlib import Path
import re
import struct

import pytest

from grea.recovery.unity import unity_67_source, unity_source_formats as formats

UnityPy = pytest.importorskip('UnityPy')
FOLDER = Path(__file__).resolve().parents[2] / 'fixtures/unity-content'
OLD, NEW, LZMA = (FOLDER / f'unity-{name}.bundle' for name in ('6000.6', '6000.7', '6000.7-lzma'))
# Unity computes these itself: the hash of a script's fields and the order in which a bundle loads its assets.
OWN = {'m_PropertiesHash', 'm_PreloadTable', 'preloadIndex', 'preloadSize'}


def content(env):
    """Every object as text. Ids differ between two builds: object ids are replaced by what they point to, and the ids of
    [SerializeReference] values, which count within one object, by their order of use."""
    objects = {o.path_id: (o.type.name, o.read_typetree(check_read=True)) for o in env.objects}

    def plain(value, references):
        if isinstance(value, dict):
            if set(value) == {'m_FileID', 'm_PathID'}:
                kind, target = objects.get(value['m_PathID'], (None, {}))
                return f"{value['m_FileID']} {kind} {target.get('m_Name', '')}"
            return {key: references.setdefault(item, len(references)) if key == 'rid' and item >= 0 else plain(item, references)
                    for key, item in value.items() if key not in OWN}
        if isinstance(value, (list, tuple)):
            return [plain(item, references) for item in value]
        if isinstance(value, (bytes, bytearray, memoryview)):
            return hashlib.sha256(bytes(value)).hexdigest()
        return value
    return sorted((kind, json.dumps(plain(tree, {}), ensure_ascii=False, sort_keys=True)) for kind, tree in objects.values())


def trees(env):
    """Type trees by class and fields, without the flags the Editor uses to show a field."""
    file, = env.assets
    shape = lambda node: tuple((n.m_Level, n.m_Type, n.m_Name, n.m_ByteSize, n.m_Version, n.m_TypeFlags) for n in node.traverse())
    return sorted(shape(t.node) for t in [*file.types, *file.ref_types])


@pytest.mark.parametrize('source', [NEW, LZMA], ids=['lz4', 'lzma'])
def test_both_versions_read_the_same(source):
    old, new = formats.load(OLD.read_bytes()), formats.load(source.read_bytes())
    assert content(new) == content(old)
    assert trees(new) == trees(old)


def test_polymorphic_references_are_read_with_their_types():
    env = formats.load(NEW.read_bytes())
    tables = {tree['m_Name']: tree for tree in (o.read_typetree(check_read=True) for o in env.objects if o.type.name == 'MonoBehaviour')}
    effects = tables['Effects']
    rows = {row['rid']: row for row in effects['references']['RefIds']}
    chain = rows[effects['single']['rid']]
    assert (chain['type']['ns'], chain['type']['class'], chain['data']['label']) == ('Fixture.Deep', 'Chain', 'chain')
    assert chain['data']['next']['rid'] == effects['many'][0]['rid'] and rows[effects['many'][0]['rid']]['data']['note'] == '两次'
    switches = [row['data'] for row in rows.values() if row['type']['class'] == 'Switch']
    assert sorted(row['delay'] for row in switches) == [-1, 5] and effects['nothing']['rid'] == -2
    assert [row['rid'] for row in tables['NoEffects']['references']['RefIds']] == [-2]


def members(path):
    """Name -> bytes of the files in a container."""
    from grea.features.analyze.unity_files import bundle
    raw = path.read_bytes()
    container = bundle(lambda offset, size: raw[offset:offset + size])
    return {node.path: container.node_bytes(node) for node in container.nodes}


def test_a_loose_file_is_opened_by_path_and_finds_its_streams(tmp_path):
    for name, data in members(NEW).items():
        (tmp_path / name).write_bytes(data)
        if '.' not in name:
            path = tmp_path / name
    env = formats.load(path)
    assert len(env.objects) == 19 and env.path == str(tmp_path)
    picture, = [o.read() for o in env.objects if o.type.name == 'Texture2D']
    assert picture.image.size == (32, 32)


def test_web_data_is_rewritten_with_its_other_files_untouched():
    files = [(b'data.unity3d', NEW.read_bytes()), (b'boot.config', b'key=value\n'), (b'old.unity3d', OLD.read_bytes())]
    head = 20 + sum(12 + len(name) for name, _ in files)
    table, body = b'UnityWebData1.0\0' + struct.pack('<i', head), b''
    for name, data in files:
        table += struct.pack('<iii', head + len(body), len(data), len(name)) + name
        body += data
    assert unity_67_source.needs_rewrite(table + body)
    env = formats.load(table + body)
    assert len(env.objects) == 38 and env.file.files['boot.config'].bytes == b'key=value\n'
    assert not unity_67_source.needs_rewrite(table[:-5])  # a cut table is left to the reader's own error


def test_older_files_are_not_touched():
    raw = OLD.read_bytes()
    assert unity_67_source.rewrite(raw) is raw and not unity_67_source.needs_rewrite(b'')


def test_damaged_and_newer_files_are_reported_as_unsupported():
    raw = NEW.read_bytes()
    for wrong in (raw[:-300], raw[:8] + struct.pack('>I', 10) + raw[12:], raw[:90] + bytes(8) + raw[98:]):
        with pytest.raises(formats.UnsupportedUnitySource):
            formats.load(wrong)


def test_inspection_and_exporter_input(tmp_path):
    from grea.recovery.sources.unity_worker import inspect_bytes
    old, new = inspect_bytes(OLD.read_bytes())['summary'], inspect_bytes(NEW.read_bytes())['summary']
    assert {key: new[key] for key in new if key != 'types'} == {key: old[key] for key in old if key != 'types'}
    assert new['types'] == old['types'] and new['objects'] == 19
    assert formats.needs_export_compat(NEW.read_bytes()[:256])
    formats.export_input(NEW, tmp_path)
    receipt = json.loads((tmp_path / 'provider-input.json').read_text(encoding='utf-8'))
    assert (receipt['status'], receipt['serializedFormats'], receipt['derivedSerializedFormat']) == ('derived', [26], 22)
    derived = (tmp_path / receipt['derived']).read_bytes()
    assert re.match(rb'UnityFS\0\0\0\0\x08', derived) and not unity_67_source.needs_rewrite(derived)
    assert content(formats.load(derived)) == content(formats.load(OLD.read_bytes()))
