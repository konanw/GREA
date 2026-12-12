import struct
import hashlib
import pytest

from grea.recovery.code.wasm.wasm_metadata import DataImage, Resolver
from recovery.test_wasm_code_sources import section
from grea.recovery.code.wasm.wasm_inspection import leb


def data_module(address, payload):
    assert 0 <= address < 64
    return b'\0asm\x01\0\0\0'+section(11,b'\1\0\x41'+bytes([address])+b'\x0b'+leb(len(payload))+payload)


def fixture():
    raw=bytearray(256)
    def put(at,*values):
        struct.pack_into('<'+'I'*len(values),raw,at,*[v&0xffffffff for v in values])
    put(8,1,64);put(32,1,80)  # registration generic instances and method specs
    put(64,96);put(80,0,-1,0);put(96,1,112);put(112,128)
    put(128,1,18<<16);put(144,0xc0000001) # class TypeDef 1, encoded method spec 0
    image=DataImage();image.add(data_module(0,raw))
    types=[dict(index=i,name=name,namespace='Example',byvalTypeIndex=i,declaringIl2CppTypeIndex=-1,genericContainerIndex=-1)for i,name in enumerate(['Util','Outline'])]
    metadata=dict(types=types,methods=[dict(index=0,name='Add',declaringType=0,token='0x06000001',genericContainerIndex=0)])
    return image,metadata,raw,put


def test_resolves_original_generic_argument_instead_of_guessing_component():
    image,meta,_,_=fixture()
    row=Resolver(image,meta,0).usage(144)
    assert (row['owner'],row['name'],row['token'],row['metadataMethodIndex'])==('Example.Util','Add','0x06000001',0)
    assert row['classArguments']==[]
    assert row['methodArguments'][0]['name']=='Example.Outline'
    assert row['methodArguments'][0]['typeDefinitionIndex']==1


def test_registered_rectangular_arrays_keep_rank_and_nested_element_order():
    from grea.recovery.code.wasm.wasm_generic_facts import type_key
    _, metadata, raw, put = fixture()
    put(152, 168, 20 << 16)
    put(168, 128, 2, 0, 0)
    put(192, 152, 29 << 16)
    put(200, 216, 20 << 16)
    put(216, 192, 3, 0, 0)
    image = DataImage()
    image.add(data_module(0, raw))
    resolver = Resolver(image, metadata, 0)
    assert resolver.type(152)['name'] == 'Example.Outline[,]'
    assert resolver.type(192)['name'] == 'Example.Outline[][,]'
    assert resolver.type(200)['name'] == 'Example.Outline[,,][][,]'
    rank_two = resolver.type(152)
    put(168, 128, 3, 0, 0)
    image.add(data_module(0, raw))
    assert type_key(rank_two) != type_key(resolver.type(152))


@pytest.mark.parametrize('shape,sizes,lowers', [(0,0,0),(1,0,0),(33,0,0),(0x102,0,0),(2,240,0),(2,0,240)])
def test_rectangular_array_requires_supported_rank_and_unspecified_dimensions(shape, sizes, lowers):
    _, metadata, raw, put = fixture()
    put(152, 168, 20 << 16)
    put(168, 128, shape, sizes, lowers)
    image = DataImage()
    image.add(data_module(0, raw))
    with pytest.raises(ValueError, match='rank and unspecified bounds'):
        Resolver(image, metadata, 0).type(152)


@pytest.mark.parametrize('kind,label',[(1,'type-info'),(2,'il2cpp-type')])
def test_type_usage_indexes_registered_types_not_type_definitions(kind,label):
    _,meta,raw,put=fixture()
    put(24,3,160);put(160,128,128,176);put(176,0,18<<16)
    put(144,(kind<<29)|(2<<1)|1)
    image=DataImage();image.add(data_module(0,raw))
    row=Resolver(image,meta,0).usage(144)
    assert row['kind']==label and row['registeredTypeIndex']==2
    assert row['type']['name']=='Example.Util' and row['type']['typeDefinitionIndex']==0


@pytest.mark.parametrize('count,table,pointer,error',[
    (0,160,128,'type index'),(1000001,160,128,'type index'),
    (1,0,128,'pointer is null'),(1,160,0,'Null'),(1,160,4096,'not covered')])
def test_type_usage_rejects_unproven_registration(count,table,pointer,error):
    _,meta,raw,put=fixture();put(24,count,table);put(160,pointer);put(144,0x20000001)
    image=DataImage();image.add(data_module(0,raw))
    with pytest.raises(ValueError,match=error):Resolver(image,meta,0).usage(144)


def test_data_reads_preserve_order_partial_overwrites_and_unknown_bytes():
    image=DataImage();image.add(data_module(0,b'\1\2\3\4'));image.add(data_module(2,b'\xff\xfe'))
    assert image.word(0)==0xfeff0201
    assert image.word(0,True)==0xfeff0201-2**32
    with pytest.raises(ValueError,match='not covered'):image.word(4)
    with pytest.raises(ValueError,match='Invalid'):image.word(True)
    image.add(data_module(0,b'\0\0\0\0'));assert image.word(0)==0


@pytest.mark.parametrize('offset,value,error',[(144,0xc0000000,'encoded'),(144,0x60000001,'Open generic'),(144,0xc0000003,'outside registration'),(80,99,'outside metadata'),(88,8,'instance index'),(96,65,'argument count'),(128,999,'definition index'),(132,19<<16,'Unsupported'),(12,0,'pointers are null')])
def test_rejects_malformed_registration_usage_and_type(offset,value,error):
    _,meta,raw,put=fixture();put(offset,value);image=DataImage();image.add(data_module(0,raw))
    with pytest.raises(ValueError,match=error):Resolver(image,meta,0).usage(144)


def test_original_nongeneric_method_usage_keeps_token_and_owner():
    _,meta,raw,put=fixture();meta['methods'][0]['genericContainerIndex']=-1
    put(144,0x60000001);image=DataImage();image.add(data_module(0,raw))
    row=Resolver(image,meta,0).usage(144)
    assert (row['kind'],row['owner'],row['name'],row['metadataMethodIndex'],row['token'])==('method-definition','Example.Util','Add',0,'0x06000001')
    put(144,0x60000003);image=DataImage();image.add(data_module(0,raw))
    with pytest.raises(ValueError,match='outside metadata'):Resolver(image,meta,0).usage(144)


def test_rejects_cycles_and_nongeneric_method_with_type_arguments():
    _,meta,raw,put=fixture();put(128,128,29<<16);image=DataImage();image.add(data_module(0,raw))
    with pytest.raises(ValueError,match='cyclic'):Resolver(image,meta,0).usage(144)
    image,meta,_,_=fixture();meta['methods'][0]['genericContainerIndex']=-1
    with pytest.raises(ValueError,match='nongeneric'):Resolver(image,meta,0).usage(144)


def test_the_wall_clock_deadline_is_a_runaway_guard_not_a_working_limit():
    import time
    image=DataImage();image.add(data_module(0,bytes(16)))
    # A preparation of several minutes on a busy machine has to finish well inside it.
    assert image.DEADLINE_SECONDS>=3600 and image.deadline-time.monotonic()>image.DEADLINE_SECONDS-5
    assert image.word(0)==0
    image.deadline=time.monotonic()-1
    with pytest.raises(ValueError,match='read budget'):image.word(4)
    assert image.word(0)==0  # a cached word costs nothing


def test_expansion_and_read_budgets():
    image,meta,_,_=fixture();resolver=Resolver(image,meta,0);resolver.type_visits=16384
    with pytest.raises(ValueError,match='expansion'):resolver.usage(144)
    image.reads=image.READ_BUDGET
    with pytest.raises(ValueError,match='read budget'):image.word(0)


def test_rejects_passive_and_truncated_data():
    image=DataImage()
    with pytest.raises(ValueError,match='active'):image.add(b'\0asm\x01\0\0\0'+section(11,b'\1\1\0'))
    with pytest.raises(ValueError,match='Truncated'):image.add(data_module(0,b'abcd')[:-1])


def blob_fixture():
    image,meta,memory,put=fixture()
    put(24,2,160);put(160,176,184);put(176,0,18<<16);put(184,1,17<<16)
    put(144,0x80000001)
    meta['types'][0].update(fieldStart=1,fieldCount=1)
    meta['types'][1]['name']='__StaticArrayInitTypeSize=4'
    payload=b'\x4b\x06\x4c\x06'
    meta['fields']=[{},dict(name=hashlib.sha256(payload).hexdigest().upper(),typeIndex=1,token='0x04000002')]
    raw=bytearray(280)
    struct.pack_into('<II',raw,8+22*8,200,8)
    struct.pack_into('<ii',raw,200,0,0)  # owner type 0 / owner-relative field 0
    struct.pack_into('<II',raw,8+7*8,208,12)
    struct.pack_into('<iii',raw,208,1,1,2)
    struct.pack_into('<II',raw,8+8*8,220,6)
    raw[222:226]=payload
    image=DataImage();image.add(data_module(0,memory))
    return image,meta,raw,payload


def test_static_blob_uses_field_reference_owner_and_relative_index():
    image,meta,raw,payload=blob_fixture()
    row=Resolver(image,meta,0,raw).usage(144)
    assert row['kind']=='static-array-blob'
    assert row['metadataFieldIndex']==1 and row['fieldRefIndex']==0
    assert row['hex']==payload.hex() and row['bytes']==4
    assert row['sha256']==hashlib.sha256(payload).hexdigest()


def test_primitive_static_blob_checks_compiler_owner_and_exact_storage():
    from grea.recovery.code.il2cpp_arrays import field_blob

    _, meta, raw, payload = blob_fixture()
    names = [
        dict(typeDefinitionIndex=0, name='<PrivateImplementationDetails>'),
        dict(name='int', initializerStorageBytes=4),
        dict(name='long', initializerStorageBytes=8),
    ]
    def decoded():
        return field_blob(raw, meta, names.__getitem__, 144, 0x80000001, 0)

    assert decoded()['hex'] == payload.hex()

    struct.pack_into('<i', raw, 212, 2)
    with pytest.raises(ValueError, match='default type differs'):
        decoded()
    struct.pack_into('<i', raw, 212, 1)
    names[0]['name'] = 'UserData'
    with pytest.raises(ValueError, match='Only bounded compiler static-array blobs'):
        decoded()


def test_static_blob_rejects_duplicate_default_without_collecting_rows():
    image,meta,raw,payload=blob_fixture()
    struct.pack_into('<II',raw,8+7*8,208,24)
    struct.pack_into('<iii',raw,220,1,1,2)
    struct.pack_into('<II',raw,8+8*8,244,6)
    raw[246:250]=payload
    with pytest.raises(ValueError,match='ambiguous'):
        Resolver(image,meta,0,raw).usage(144)


@pytest.mark.parametrize('mutation,error',[
    ('owner','type index'),('relative','Relative field'),('payload','SHA256'),
    ('length','outside bounds'),('offset','exceeds'),('name','static-array'),
    ('hash','SHA256'),('missing','absent'),('default-type','type differs')])
def test_static_blob_rejects_unproven_layout_and_data(mutation,error):
    image,meta,raw,_=blob_fixture()
    if mutation=='owner':struct.pack_into('<i',raw,200,9)
    elif mutation=='relative':struct.pack_into('<i',raw,204,1)
    elif mutation=='payload':raw[222]^=1
    elif mutation=='length':struct.pack_into('<I',raw,8+22*8+4,9)
    elif mutation=='offset':struct.pack_into('<i',raw,216,4)
    elif mutation=='name':meta['types'][1]['name']='UserData'
    elif mutation=='hash':meta['fields'][1]['name']='NotACompilerHash'
    elif mutation=='missing':struct.pack_into('<i',raw,208,0)
    elif mutation=='default-type':struct.pack_into('<i',raw,212,0)
    with pytest.raises(ValueError,match=error):Resolver(image,meta,0,raw).usage(144)


def string_fixture(payload=b'hello'):
    _,meta,memory,put=fixture();put(144,0xa0000001)
    raw=bytearray(40)+payload
    struct.pack_into('<IIIIII',raw,0,0xFAB11BAF,29,24,16,40,len(payload))
    struct.pack_into('<IiIi',raw,24,len(payload),0,0,len(payload))
    image=DataImage();image.add(data_module(0,memory))
    return image,meta,raw


@pytest.mark.parametrize('text',['','name','前\0后','😀','"\\\n','e\u0301'])
def test_string_literals_preserve_exact_utf8_length_and_embedded_nul(text):
    payload=text.encode('utf-8');image,meta,raw=string_fixture(payload)
    row=Resolver(image,meta,0,raw).usage(144)
    assert row['kind']=='string-literal' and row['stringLiteralIndex']==0
    assert row['text']==text and row['bytes']==len(payload) and row['hex']==payload.hex()
    assert row['sha256']==hashlib.sha256(payload).hexdigest()
    empty=Resolver(image,meta,0,raw).string_literal(148,0xa0000003,1)
    assert empty['text']=='' and empty['bytes']==0


@pytest.mark.parametrize('mutation',['missing','magic','version','header','size','entries','data','length','offset','budget','utf8','index','overrun'])
def test_string_literal_rejects_wrong_layout_and_unproved_bytes(mutation):
    image,meta,raw=string_fixture()
    if mutation=='missing':raw=None
    elif mutation=='magic':struct.pack_into('<I',raw,0,0)
    elif mutation=='version':struct.pack_into('<I',raw,4,31)
    elif mutation=='header':raw=raw[:23]
    elif mutation=='size':struct.pack_into('<I',raw,12,15)
    elif mutation=='entries':struct.pack_into('<I',raw,8,len(raw))
    elif mutation=='data':struct.pack_into('<I',raw,16,len(raw))
    elif mutation=='length':struct.pack_into('<I',raw,24,6)
    elif mutation=='offset':struct.pack_into('<i',raw,28,-1)
    elif mutation=='budget':raw+=bytes(65536);struct.pack_into('<I',raw,20,65541);struct.pack_into('<I',raw,24,65537)
    elif mutation=='utf8':raw[40]=255
    elif mutation=='index':struct.pack_into('<I',raw,12,0)
    elif mutation=='overrun':struct.pack_into('<i',raw,28,1)
    with pytest.raises(ValueError):Resolver(image,meta,0,raw).usage(144)


def test_opt_in_type_cache_keeps_independent_results_and_budget_for_new_types():
    image,meta,_,_=fixture();resolver=Resolver(image,meta,0,cache_types=True)
    a=resolver.type(128);a['name']='corrupted'
    resolver.type_visits=16384
    assert resolver.type(128)['name']=='Example.Outline'
    with pytest.raises(ValueError,match='budget'):resolver.type(129)


def test_raw_generic_parameter_resolves_only_matching_container_kind_and_ordinal():
    _,meta,data,put=fixture();put(128,0,19<<16)
    raw=bytearray(320);struct.pack_into('<II',raw,0,0xfab11baf,29)
    struct.pack_into('<II',raw,8+12*8,256,16);struct.pack_into('<II',raw,8+14*8,272,16);struct.pack_into('<II',raw,8+2*8,288,2)
    struct.pack_into('<iIhhHH',raw,256,0,0,-1,0,0,0);struct.pack_into('<iiii',raw,272,0,1,0,0);raw[288:290]=b'T\0'
    image=DataImage();image.add(data_module(0,data));r=Resolver(image,meta,0,raw)
    assert r.type(128)['name']=='T'
    for offset,value in [(280,1),(284,1),(276,0),(256,99)]:
        changed=bytearray(raw);struct.pack_into('<i',changed,offset,value)
        with pytest.raises(ValueError):Resolver(image,meta,0,changed).type(128)


def test_cached_type_is_invalidated_when_pinned_source_data_changes():
    image,meta,_,_=fixture();r=Resolver(image,meta,0,cache_types=True)
    assert r.type(128)['name']=='Example.Outline'
    data=bytearray(136);struct.pack_into('<II',data,128,0,18<<16);image.add(data_module(0,data))
    assert r.type(128)['name']=='Example.Util'


def test_bulk_word_reads_match_single_reads_and_bounds():
    import struct
    image=DataImage();image.add(data_module(0,struct.pack('<4I',1,2,3,4)));image.add(data_module(4,struct.pack('<I',9)))
    assert image.words(0,4)==[image.word(i*4)for i in range(4)]==[1,9,3,4]
    with pytest.raises(ValueError,match='not covered'):image.words(8,4)
    image.initial_zero_size=64
    assert image.words(8,4)==[3,4,0,0] and {16,17,18,19}<=image.zero_reads
    for address,count in [(0,0),(-4,1),(0,(1<<20)+1)]:
        with pytest.raises(ValueError):image.words(address,count)
