"""Source-only v29 metadata, wasm32 registration, and a real stripped v22 file."""
import hashlib
import json
import struct

import pytest

from grea.recovery.sources.unity_worker import inspect_bytes
from grea.recovery.unity.unity_events import schema_for
from grea.recovery.unity.unity_schemas import frozen_pool
from grea.recovery.unity.unity_stripped_layouts import wire_values
from recovery.test_wasm_code_sources import section, uleb


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def sources(root, *, reference=False, native=None):
    strings = bytearray()

    def text(value):
        offset = len(strings)
        strings.extend(value.encode() + bytes(1))
        return offset

    # Definition, registered type index, parent, first field and field count.
    defs = [('System','Object',-1,0,0), ('System','Enum',0,0,0),
            ('System.Collections.Generic','List`1',0,0,0),
            ('UnityEngine','Object',0,0,0), ('UnityEngine','MonoBehaviour',3,0,0),
            ('UnityEngine','SerializeField',0,0,0), ('UnityEngine','SerializeReference',0,0,0),
            ('Sample','Parent',4,0,1), ('Sample','Carrier',7,1,4), ('Sample','Mode',1,5,1)]
    if native:
        defs[6] = ('UnityEngine',native,0,0,0)
    types = bytearray()
    for i,(ns,name,parent,first,count) in enumerate(defs):
        types.extend(struct.pack('<IIiiiiiI8i8HII',text(name),text(ns),i,-1,parent,-1,-1,1,
                                 first,0,0,0,0,0,0,0,0,0,count,0,0,0,0,0,0,0x02000001+i))
    fields = b''.join(struct.pack('<IiI',text(name),typ,0x04000001+i)
                      for i,(name,typ) in enumerate([('inherited',10),('labels',11),('mode',12),
                                                      ('transient',13),('staticField',14),('value__',15)]))
    methods = b''.join(struct.pack('<IiiiiI4H',text('.ctor'),i,-1,0,-1,0x06000001+j,6,0,65535,0)
                       for j,i in enumerate([5,6]))
    images, assemblies = bytearray(), bytearray()
    for i,(asm,start,count) in enumerate([('mscorlib',0,3),('UnityEngine.CoreModule',3,4),('Example',7,3)]):
        images.extend(struct.pack('<IiIIIIIIII',text(asm+'.dll'),i,start,count,0,0,0,1,0,int(i==2)))
        asmdef = bytearray(64)
        struct.pack_into('<iI',asmdef,0,i,0x20000001)
        struct.pack_into('<I',asmdef,16,text(asm))
        assemblies.extend(asmdef)
    raw = bytearray(8+31*8)
    struct.pack_into('<II',raw,0,0xfab11baf,29)
    for table,content in [(2,strings),(5,methods),(11,fields),(19,types),(20,images),(21,assemblies),
                          (24,struct.pack('<Bi',1,int(reference))),(25,struct.pack('<4I',0x04000002,0,0,5))]:
        struct.pack_into('<II',raw,8+table*8,len(raw),len(content))
        raw.extend(content)
    memory = bytearray(1024)
    struct.pack_into('<II',memory,32+24,17,128)
    entries = [(i,18,0) for i in range(10)] + [
        (0,8,6), (800,21,1), (9,17,6), (0,8,0x86), (0,8,0x16), (0,5,6), (0,14,0)]
    if native:
        entries[12] = (6, 18 if native == 'RectOffset' else 17, 6)
    for i,(data,kind,flags) in enumerate(entries):
        address = 256+i*8
        struct.pack_into('<I',memory,128+i*4,address)
        struct.pack_into('<II',memory,address,data,kind<<16 | flags)
    struct.pack_into('<II',memory,800,256+2*8,832)  # List<string>
    struct.pack_into('<II',memory,832,1,864)
    struct.pack_into('<I',memory,864,256+16*8)
    wasm = b'\0asm\x01\0\0\0'+section(11,b'\x01\x00\x41\x00\x0b'+uleb(len(memory))+memory)

    def pin(name,content):
        (root/name).write_bytes(content)
        return dict(path=name,sha256=sha(content))
    return dict(metadata=pin('metadata',raw),segments=[pin('code.wasm',wasm)],metadataRegistrationAddress=32)


@pytest.mark.parametrize("reference,attribute", [(False, "SerializeField"), (True, "SerializeReference")])
def test_shared_field_attributes_are_resolved_in_the_declaring_image(tmp_path, reference, attribute):
    from grea.recovery.code.il2cpp_attributes import AttributeTypes
    from grea.recovery.code.wasm.il2cpp_images import images
    from grea.recovery.code.wasm.unity_method_overlay import owner_names
    from grea.recovery.code.wasm.wasm_code_sources import _metadata_v29

    sources(tmp_path, reference=reference)
    raw = (tmp_path / "metadata").read_bytes()
    metadata = _metadata_v29(raw)
    types = metadata["types"]
    owners = {i: assembly for assembly, indices, _, _ in images(raw, len(types)) for i in indices}
    attributes = AttributeTypes(raw, metadata["methods"], owners, owner_names(types, range(len(types))))
    labels = metadata["fields"][1]
    assert attributes.annotations(8, labels) == {("UnityEngine.CoreModule", "UnityEngine." + attribute)}
    assert attributes.annotations(4, labels) == set()


def container(*, bad_hash=False, extra=b'', bad_padding=False, assembly='Example.dll', native_bytes=None, stranger=False):
    def string(value):
        encoded = value.encode()
        return struct.pack('<i',len(encoded)) + encoded + bytes(-len(encoded)%4)
    version = b'2021.3.30f1\0'
    layout_hash = bytes(range(16))
    script = (string('Carrier') + bytes(4) + (bytes(16) if bad_hash else layout_hash) +
              string('Carrier') + string('Sample') + string(assembly))
    prefix = struct.pack('<iqB3xiq',0,55,1,0,42) + string('instance')
    fields = struct.pack('<ii',-130,2) + string('A') + string('数据')
    fields += bytes([253, int(bad_padding), 0, 0]) if native_bytes is None else native_bytes
    body = prefix + fields + extra
    types = struct.pack('<i?h',114,True,-1) + b's'*16 + layout_hash + struct.pack('<i?h',115,False,-1) + bytes(16)
    rows = [(-9007199254740993,0,body),(42,1,script)]
    if stranger:  # a second script type, for which nothing proves a layout
        types += struct.pack('<i?h',114,True,-1) + b't'*16 + b'u'*16
        rows.append((77,2,struct.pack('<iqB3xiq',0,55,1,0,43) + string('other') + bytes(8)))
    meta = bytearray(version+struct.pack('<i?i',20,False,len(rows))+types+struct.pack('<i',len(rows)))
    data = bytearray()
    for path_id,typ,blob in rows:
        meta.extend(bytes(-len(meta)%4))
        data.extend(bytes(-len(data)%8))
        meta.extend(struct.pack('<qqIi',path_id,len(data),len(blob),typ))
        data.extend(blob)
    meta.extend(bytes(13))  # no script references, externals, ref types, or user string
    start = (48+len(meta)+15) & ~15
    header = struct.pack('>4I4xI3q',0,0,22,0,len(meta),start+len(data),start,0)
    return header+meta+bytes(start-48-len(meta))+data


def inspection(tmp_path, raw, *, reference=False, scope=None, native=None):
    inputs = sources(tmp_path, reference=reference, native=native)
    spec = dict(**inputs,resourceSha256=[scope or sha(raw)])
    manifest = tmp_path/'schema.json'
    manifest.write_text(json.dumps(dict(schemaVersion=1,files=[],il2cppLayouts=spec)))
    job = frozen_pool(manifest,with_layouts=True)
    return inspect_bytes(raw,job)


def test_stripped_file_reconstructs_private_list_inheritance_and_byte_enum(tmp_path):
    raw = container()
    before = inspect_bytes(raw)
    assert before['objects'][0]['error']['code']=='MISSING_EXACT_MONOBEHAVIOUR_SCHEMA'
    doc = inspection(tmp_path,raw)
    row = doc['objects'][0]
    assert doc['summary']['il2cppLayoutParsed']==1 and doc['summary']['unparsed']==0
    assert row['pathId']=='-9007199254740993' and row['rawSha256']==before['objects'][0]['rawSha256']
    assert row['data']==dict(m_GameObject={'$type':'UnityPPtr','fileId':'0','pathId':'55'},m_Enabled=1,
                             m_Script={'$type':'UnityPPtr','fileId':'0','pathId':'42'},m_Name='instance',
                             inherited=-130,labels=['A','数据'],mode=253)
    assert row['semanticValidation']['byteIdenticalRoundtrip'] and not row['semanticValidation']['writable']
    proof = doc['il2cppLayoutEvidence'][row['schemaProvenance']['declarationId']]
    assert [(f['name'], f['inclusion']) for f in proof['fields']]==[
        ('inherited','public'),('labels','SerializeField'),('mode','public')]
    assert schema_for(doc,row)[0] == ('il2cpp-field-metadata',row['reconstructedSchemaId'])
    assert sum(r['bytes'] for r in row['fieldByteRanges'])==row['bytes']
    assert row['fieldByteRanges'][-1]['bytes']==4
    assert [r['pathId'] for r in row['references']]==['55','42']
    assert doc['objects'][1]['data']==before['objects'][1]['data']
    assert inspection(tmp_path,raw)==doc


@pytest.mark.parametrize('options,reference,stage', [
    ({'bad_hash':True},False,'script-identity'), ({'assembly':'Different.dll'},False,'managed-declarations'),
    ({},True,'managed-declarations'), ({'extra':b'\0\0\0\0'},False,'wire-layout'),
    ({'bad_padding':True},False,'byte-roundtrip')])
def test_stripped_file_preserves_unparsed_body_and_failure_stage(tmp_path,options,reference,stage):
    doc = inspection(tmp_path,container(**options),reference=reference)
    row = doc['objects'][0]
    assert row['status']=='unparsed' and 'data' not in row and 'reconstructedSchemaId' not in row
    assert row['layoutFailure']['stage']==stage and row['nativePrefix']['status']=='prefix-only'
    assert doc['summary']['il2cppLayoutFailureStages']=={stage:1}


def test_unpinned_container_and_changed_code_never_supply_a_layout(tmp_path):
    raw = container()
    assert inspection(tmp_path,raw,scope='f'*64)['objects'][0]['status']=='unparsed'
    (tmp_path/'code.wasm').write_bytes(b'changed')
    with pytest.raises(ValueError,match='fingerprint'):
        frozen_pool(tmp_path/'schema.json',with_layouts=True)


def test_bounded_cursor_checks_collection_size_before_allocation():
    from grea.recovery.code.wasm.il2cpp_serialization import node, sequence
    shape = node('Base','Root',[sequence('numbers','vector',node('data','int'))])
    for count in (-1,2**30):
        with pytest.raises(ValueError,match='remaining value budget'):
            wire_values(shape,struct.pack('<i',count),'<',40)


def test_wrong_native_pointer_identity_is_rejected_even_when_all_bytes_roundtrip(tmp_path):
    import UnityPy
    from UnityPy.helpers.TypeTreeHelper import write_typetree
    from UnityPy.streams import EndianBinaryWriter
    from grea.recovery.unity.unity_stripped_layouts import LayoutReadError, read_verified_layout, type_tree
    raw = container()
    doc = inspection(tmp_path,raw)
    shape, = doc['reconstructedSchemas'].values()
    fields = {f['name']:f for f in shape['children']}
    fields['m_Script']['name'], fields['m_GameObject']['name'] = 'm_GameObject', 'm_Script'
    env = UnityPy.load(raw)
    obj = env.assets[0].objects[-9007199254740993]
    tree = type_tree(shape)
    data = obj.read_typetree(nodes=tree,check_read=True)
    writer = EndianBinaryWriter(endian='<')
    write_typetree(data,tree,writer,obj.assets_file)
    assert writer.bytes == obj.get_raw_data()
    with pytest.raises(LayoutReadError,match='header identity') as error:
        read_verified_layout(obj,shape,tree,100)
    assert error.value.stage=='native-prefix'


def test_wrong_registration_leaves_existing_results_and_reports_the_stage(tmp_path):
    raw = container()
    inputs = sources(tmp_path)
    inputs['metadataRegistrationAddress'] = 2560
    manifest = tmp_path/'schema.json'
    manifest.write_text(json.dumps(dict(schemaVersion=1,files=[],il2cppLayouts=dict(**inputs,resourceSha256=[sha(raw)]))))
    doc = inspect_bytes(raw,frozen_pool(manifest,with_layouts=True))
    assert doc['objects'][0]['layoutFailure']['stage']=='metadata-registration'
    assert doc['objects'][1]['status']=='parsed'


@pytest.mark.parametrize('name,raw,expected', [
    ('RectOffset', struct.pack('<4i',-1,14,5,-20), dict(m_Left=-1,m_Right=14,m_Top=5,m_Bottom=-20)),
    ('LayerMask', struct.pack('<I',0xf0000001), dict(m_Bits=0xf0000001))])
def test_native_value_serializers_match_their_wire_members(tmp_path,name,raw,expected):
    doc = inspection(tmp_path,container(native_bytes=raw),native=name)
    row = doc['objects'][0]
    assert row['data']['mode'] == expected
    assert row['fieldByteRanges'][-1]['bytes'] == len(raw)


# -- builds the reader finds by itself ---------------------------------------------------------------------------


def newer_metadata(raw):
    """The same metadata as version 31 writes it: every method also names the token of its return parameter."""
    raw = bytearray(raw)
    offset, size = struct.unpack_from('<II', raw, 8 + 5*8)
    rows = b''.join(raw[at:at + 12] + struct.pack('<I', 0x08000001) + raw[at + 12:at + 32] for at in range(offset, offset + size, 32))
    struct.pack_into('<I', raw, 4, 31)
    struct.pack_into('<II', raw, 8 + 5*8, len(raw), len(rows))
    return bytes(raw + rows)


def test_version_31_metadata_gives_the_same_fields(tmp_path):
    raw = container()
    expected = inspection(tmp_path, raw)['objects'][0]['data']
    newer = newer_metadata((tmp_path/'metadata').read_bytes())
    (tmp_path/'metadata').write_bytes(newer)
    manifest = json.loads((tmp_path/'schema.json').read_text())
    manifest['il2cppLayouts']['metadata']['sha256'] = sha(newer)
    (tmp_path/'schema.json').write_text(json.dumps(manifest))
    assert inspect_bytes(raw, frozen_pool(tmp_path/'schema.json', with_layouts=True))['objects'][0]['data'] == expected


def test_metadata_versions_are_told_apart_and_altered_files_are_not_read():
    from grea.recovery.code.wasm import metadata_registration as found

    head = struct.pack('<II', 0xfab11baf, 24) + bytes(31*8)
    assert found.version(head) == 24 and found.version(b'\0' + head[1:]) is None and found.version(b'short') is None
    with pytest.raises(ValueError, match='version is not supported: 24'):
        found.as_v29(head)


def test_the_registration_is_found_by_the_number_of_types_and_only_for_the_same_build():
    from grea.recovery.code.wasm.metadata_registration import registration

    def module(address, words, types=77):
        memory = bytearray(4096)
        struct.pack_into('<2I', memory, 8, types, 99)  # the number alone proves nothing
        struct.pack_into('<16I', memory, address, *words)
        return b'\0asm\x01\0\0\0' + section(11, b'\x01\x00\x41\x00\x0b' + uleb(len(memory)) + memory)

    words = [3, 64, 4, 128, 5, 192, 6, 256, 7, 320, 77, 384, 77, 448, 0, 0]
    assert registration([module(512, words)], 77) == 512
    assert registration([module(512, words)], 78) is None
    assert registration([module(512, [0, *words[1:]])], 77) is None  # an empty table is not a registration
    assert registration([b'\0asm\x01\0\0\0'], 77) is None


def package_table(tmp_path, digest=bytes(range(16)).hex()):
    from grea.recovery.code.wasm.il2cpp_serialization import node, sequence

    fields = [node('inherited', 'int'), sequence('labels', 'vector', sequence('data', 'string', node('data', 'char'))), node('mode', 'UInt8', aligned=True)]
    table = tmp_path/'table.json'
    table.write_text(json.dumps(dict(layouts=[dict(assembly='Example', namespace='Sample', name='Carrier', hash=digest, fields=fields)])))
    manifest = tmp_path/'packages.json'
    manifest.write_text(json.dumps(dict(schemaVersion=1, files=[], packageLayouts=dict(path='table.json', sha256=sha(table.read_bytes())))))
    return frozen_pool(manifest, with_layouts=True)


def test_a_public_package_class_is_read_by_its_properties_hash_without_metadata(tmp_path):
    raw = container()
    doc = inspect_bytes(raw, package_table(tmp_path))
    row = doc['objects'][0]
    assert (row['typeTreeSource'], row['data']['inherited'], row['data']['labels'], row['data']['mode']) == (
        'package-layout-table', -130, ['A', '数据'], 253)
    assert schema_for(doc, row)[0] == ('package-layout-table', row['reconstructedSchemaId'])
    other = inspect_bytes(raw, package_table(tmp_path, 'ff'*16))
    assert other['objects'][0]['status'] == 'unparsed' and 'properties hash' in other['objects'][0]['layoutFailure']['detail']


def test_the_shipped_package_table_is_sound():
    from pathlib import Path
    from grea.recovery.unity import unity_stripped_layouts

    path = Path(unity_stripped_layouts.__file__).with_name('package-layouts.json')
    table = json.loads(path.read_text(encoding='utf-8'))
    keys = [(row['assembly'], row['name'], row['hash']) for row in table['layouts']]
    assert len(set(keys)) == len(keys) and {row['assembly'] for row in table['layouts']} == {'UnityEngine.UI', 'Unity.TextMeshPro'}
    names = [name for _, name, _ in keys]
    # The classes whose fields changed are there twice: as the Editor has them and as the older package had them.
    assert all(names.count(name) == 2 for name in ('LayoutElement', 'StandaloneInputModule', 'TextMeshProUGUI', 'TMP_Settings', 'TMP_FontAsset'))
    assert {'Image', 'Text', 'Button', 'ScrollRect', 'Mask'} <= set(names)


def test_a_script_without_a_layout_does_not_take_the_fields_of_the_others(tmp_path):
    from grea.recovery.unity.unity_export_trees import file_trees
    from grea.recovery.unity.unity_source_formats import load

    raw = container(stranger=True)
    doc = inspect_bytes(raw, package_table(tmp_path))
    asset, = load(raw).assets
    rows = {(asset.name, row['pathId']): row for row in doc['objects']}
    trees, verified, without = file_trees(asset, rows, doc)
    assert (verified, without) == (['-9007199254740993'], ['77'])
    names = [[child.m_Name for child in tree.m_Children] for tree, typ in zip(trees, asset.types) if typ.class_id == 114]
    assert names[0][-3:] == ['inherited', 'labels', 'mode'] and names[1][-1] == 'm_Name'
    with pytest.raises(ValueError, match='proven layout'):
        file_trees(asset, {}, doc)


def test_an_inspection_over_its_limit_is_written_without_the_large_values(tmp_path, monkeypatch):
    from grea.recovery.sources import unity_worker
    from grea.recovery.unity import unity_payloads

    parsed = lambda kind, size, **extra: dict(type=kind, status='parsed', data=dict(m_Name='n', m_Script=1, table='x'*size), **extra)
    rows = lambda: dict(summary={}, objects=[parsed('MonoBehaviour', 100_000), parsed('MonoBehaviour', 100_000, reconstructedSchemaId='a'),
                                             parsed('MonoBehaviour', 10), parsed('Mesh', 10)])
    small = rows()
    unity_worker.write_inspection(tmp_path/'whole.json', small)
    assert 'valuesOmitted' not in small['summary']
    monkeypatch.setattr(unity_payloads, 'MAX_DOCUMENT_BYTES', 150_000)
    large = rows()
    unity_worker.write_inspection(tmp_path/'cut.json', large)
    written = json.loads((tmp_path/'cut.json').read_text(encoding='utf-8'))
    assert written['summary']['valuesOmitted'] == 2
    assert [sorted(row['data']) for row in written['objects']] == [
        ['m_Name', 'm_Script'], ['m_Name', 'm_Script', 'table'], ['m_Name', 'm_Script', 'table'], ['m_Name', 'm_Script']]
