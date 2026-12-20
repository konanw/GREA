"""Mini game containers, made from a self-made bundle, become plain Unity files."""
import io
import struct
from pathlib import Path

import pytest

pytest.importorskip('UnityPy')

from grea.recovery.unity import unity_edition_layouts as editions  # noqa: E402
from grea.recovery.unity import unity_source_preparation as preparation  # noqa: E402
from grea.recovery.unity.unity_source_formats import load  # noqa: E402

BUNDLE = Path(__file__).resolve().parents[2] / 'fixtures/unity-content/unity-6000.6.bundle'
KEY = 'picture.0123abcd'


def filled(node):
    """A value of a layout with every number zero and every list empty."""
    if node.m_Type == 'string':
        return ''
    if len(node.m_Children) == 1 and node.m_Children[0].m_Type == 'Array':
        return []
    return {child.m_Name: filled(child) for child in node.m_Children} if node.m_Children else 0


def widened(value, own, edition):
    """A value of Unity's layout in the layout of an edition, with the added fields empty."""
    names = {child.m_Name: child for child in own.m_Children}
    result = {}
    for child in edition.m_Children:
        if child.m_Name not in names:
            result[child.m_Name] = filled(child)
        elif isinstance(value[child.m_Name], dict):
            result[child.m_Name] = widened(value[child.m_Name], names[child.m_Name], child)
        else:
            result[child.m_Name] = value[child.m_Name]
    return result


def edition_bundle(name=None, *, version='6000.6.2t1', pixels=None):
    """The self-made bundle as Tuanjie would have written it, without type information."""
    env = load(BUNDLE.read_bytes())
    asset, = env.assets
    for obj in asset.objects.values():
        own, others = editions.layouts(obj.class_id, tuple(asset.version))
        if obj.class_id not in (1, 28, 74):
            continue
        value = obj.read_typetree()
        if obj.class_id == 28 and pixels is not None:
            value.update({'image data': pixels, 'm_CompleteImageSize': len(pixels), 'm_StreamData': dict(offset=0, size=0, path='')})
        obj.set_raw_data(editions.encode(obj, widened(value, own, others[-1 if obj.class_id == 28 else 0]), others[-1 if obj.class_id == 28 else 0]))
    asset.set_version(version)
    asset._enable_type_tree = False
    asset.mark_changed()
    if name:
        env.file.files = {name: value for value in env.file.files.values() if value is asset} | {
            key: value for key, value in env.file.files.items() if value is not asset}
    env.file.version_engine = version
    return env.file.save(packer='lz4')


def token(key=KEY):
    raw = key.encode()
    return bytes([len(raw)]) + raw


def astc(width, height, block=8):
    size = lambda value: value.to_bytes(3, 'little')
    count = ((width + block - 1) // block) * ((height + block - 1) // block)
    return b'\x13\xab\xa1\x5c' + bytes([block, block, 1]) + size(width) + size(height) + size(1) + bytes(range(16)) * count


def run(tmp_path, blobs, pictures=None):
    rows = []
    (tmp_path / 'out').mkdir(exist_ok=True)
    for index, blob in enumerate(blobs):
        path = tmp_path / f'in-{index}'
        path.write_bytes(blob)
        rows.append(dict(path=str(path), output=str(tmp_path / 'out' / str(index))))
    return preparation.prepare(rows, pictures or {})


def objects(path):
    return {obj.path_id: obj for obj in load(Path(path).read_bytes()).objects}


def test_edition_objects_become_unity_objects_with_the_same_values(tmp_path):
    raw = edition_bundle()
    before, plain = {o.path_id: o for o in load(raw).objects}, {o.path_id: o for o in load(BUNDLE.read_bytes()).objects}
    texture = next(o for o in before.values() if o.class_id == 28)
    with pytest.raises(Exception):  # noqa: B017 - what every reader that assumes Unity's layout meets
        texture.read_typetree(check_read=True)
    result = run(tmp_path, [raw])
    row, = result['containers']
    assert (row['status'], row['unread'], result['unityVersion']) == ('prepared', {}, '6000.6.2t1')
    after = objects(row['output'])
    assert after.keys() == plain.keys() and {str(o.assets_file.unity_version) for o in after.values()} == {'6000.6.2f1'}
    for path_id, obj in after.items():
        if obj.class_id in (1, 28, 74):
            assert obj.read_typetree(check_read=True) == plain[path_id].read_typetree()
        else:
            assert obj.get_raw_data() == plain[path_id].get_raw_data()


def test_a_layout_that_does_not_fit_leaves_the_object_out_instead_of_misreading_it(tmp_path):
    env = load(edition_bundle())
    asset, = env.assets
    texture = next(o for o in asset.objects.values() if o.class_id == 28)
    texture.set_raw_data(texture.get_raw_data() + bytes(4))
    asset.mark_changed()
    row, = run(tmp_path, [env.file.save(packer='lz4')])['containers']
    assert row['unread'] == {'Texture2D': 1}
    assert not [o for o in objects(row['output']).values() if o.class_id == 28]


def test_lengths_are_checked_before_anything_is_allocated():
    from UnityPy.helpers.TypeTreeNode import TypeTreeNode

    element = TypeTreeNode(2, 'int', 'data', 4, 1, m_MetaFlag=0)
    array = TypeTreeNode(1, 'Array', 'Array', -1, 1, m_MetaFlag=0, m_Children=[TypeTreeNode(2, 'int', 'size', 4, 1, m_MetaFlag=0), element])
    step, size = editions._measure(TypeTreeNode(0, 'vector', 'numbers', -1, 1, m_MetaFlag=0, m_Children=[array]), '<')
    assert size is None and step(struct.pack('<3i', 2, 7, 8), 0) == 12
    for count in (-1, 2 ** 30):
        with pytest.raises(ValueError):
            step(struct.pack('<2i', count, 0), 0)


def test_pictures_return_and_missing_ones_become_gray_and_are_named(tmp_path):
    picture = tmp_path / 'picture'
    picture.write_bytes(astc(32, 32))
    row, = run(tmp_path, [edition_bundle(pixels=token())], {KEY: str(picture)})['containers']
    value = next(o for o in objects(row['output']).values() if o.class_id == 28).read_typetree()
    assert (row['texturesRestored'], row['missing'], value['m_TextureFormat']) == (1, [], 51)
    assert bytes(value['image data']) == bytes(range(16)) * 16
    row, = run(tmp_path, [edition_bundle(pixels=token())])['containers']
    value = next(o for o in objects(row['output']).values() if o.class_id == 28)
    assert row['missing'] == [dict(texture='picture', file=KEY, width=32, height=32, reason='not given')]
    assert value.read().image.convert('RGB').getextrema() == ((128, 128),) * 3
    picture.write_bytes(astc(16, 16))
    row, = run(tmp_path, [edition_bundle(pixels=token())], {KEY: str(picture)})['containers']
    assert row['missing'][0]['reason'] == 'size differs'


def test_a_png_stands_in_for_pixels_too():
    from PIL import Image

    stream = io.BytesIO()
    Image.new('RGBA', (4, 2), (1, 2, 3, 4)).save(stream, 'PNG')
    assert preparation.picture(stream.getvalue(), 4, 2) == (4, bytes((1, 2, 3, 4)) * 8)
    assert preparation.picture(stream.getvalue(), 2, 4) is None and preparation.picture(b'neither', 4, 2) is None


def test_older_copies_and_damaged_bundles_do_not_stop_the_others(tmp_path):
    raw = edition_bundle()
    result = run(tmp_path, [raw, raw, raw[:400], BUNDLE.read_bytes()[:20]])
    assert [row['status'] for row in result['containers']] == ['prepared', 'superseded', 'unreadable', 'unreadable']
    assert 'in-0' in result['containers'][1]['reason'] and all(row['reason'] for row in result['containers'][2:])


def test_a_bundle_without_its_version_takes_the_one_of_the_game(tmp_path):
    nameless = edition_bundle('CAB-other', version='0.0.0')
    result = run(tmp_path, [edition_bundle(), nameless])
    assert [row['status'] for row in result['containers']] == ['prepared', 'prepared']
    assert {str(o.assets_file.unity_version) for o in objects(result['containers'][1]['output']).values()} == {'6000.6.2f1'}


def test_webgl_data_keeps_its_other_files_and_gets_unity_names(tmp_path):
    rows = [('data.tj3d', edition_bundle()), ('boot.config', b'a=1')]
    blob = preparation.web_data(rows).replace(b'UnityWebData1.0\0', b'TuanjieWebData1.0\0', 1)
    # The longer signature moves every offset.
    head = bytearray(blob)
    at = len(b'TuanjieWebData1.0\0')
    end = struct.unpack_from('<I', head, at)[0] + 2
    struct.pack_into('<I', head, at, end)
    at += 4
    while at < end:
        offset, size, length = struct.unpack_from('<III', head, at)
        struct.pack_into('<I', head, at, offset + 2)
        at += 12 + length
    assert [name for name, _ in preparation.web_files(bytes(head))] == ['data.tj3d', 'boot.config']
    row, = run(tmp_path, [bytes(head)])['containers']
    files = preparation.web_files(Path(row['output']).read_bytes())
    assert [name for name, _ in files] == ['data.unity3d', 'boot.config'] and files[1][1] == b'a=1'


def test_sprites_are_tied_to_the_one_atlas_that_holds_their_key():
    class Obj:
        def __init__(self, kind, value):
            self.type, self.value, self.saved = type('T', (), dict(name=kind)), value, None

        def read_typetree(self):
            return self.value

        def save_typetree(self, value):
            self.saved = value

    key = lambda number: (dict(a=number, b=2), 21300000)
    empty = dict(m_FileID=0, m_PathID=0)
    sprite = lambda number: Obj('Sprite', dict(m_SpriteAtlas=dict(empty), m_RD=dict(texture=dict(empty)), m_RenderDataKey=key(number)))
    master, variant = (Obj('SpriteAtlas', dict(m_IsVariant=kind, m_RenderDataMap=[(key(1), {})])) for kind in (False, True))
    master.path_id, variant.path_id = 7, 8
    atlas = type('A', (), dict(name='CAB-atlas', objects={7: master, 8: variant}, externals=[]))
    entries = {name: ('CAB-atlas', path_id) for name, path_id in preparation.atlas_entries(atlas)}
    assert list(entries.values()) == [('CAB-atlas', 7)]
    found, lost = sprite(1), sprite(2)
    user = type('A', (), dict(name='CAB-user', objects={1: found, 2: lost}, externals=[], mark_changed=lambda self: None))()
    report = dict(spritesBound=0, spritesWithoutAtlas=0)
    preparation.bind_atlases(user, entries, report)
    assert found.saved['m_SpriteAtlas'] == dict(m_FileID=1, m_PathID=7) and lost.saved is None
    assert user.externals[0].path == 'archive:/CAB-atlas/CAB-atlas' and report == dict(spritesBound=1, spritesWithoutAtlas=1)
